#!/usr/bin/env python3
"""Controller-side admission, encoding, slot allocation and IGMP diagnostics."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tpac/files/usr/lib"))
import test_radio
from test_regressions import make_controller
from tpac import capwap_control as cc, config_file, control, diagnostics, slot_limits, wifi_profile as wp
from tpac.isapi import ApiError


def request(radio, wlan, mac, tx=23):
    context = bytes.fromhex("000000a100001234")
    raw = bytes([radio, wlan]) + bytes.fromhex(mac.replace(":", "")) + (-63).to_bytes(4, "big", signed=True)
    raw += len(context).to_bytes(4, "big") + context
    vendor = cc.VENDOR_ID + bytes.fromhex("00000002") + len(raw).to_bytes(2, "big") + raw
    return cc.build(cc.WTP_EVENT_REQUEST, tx, wp._tlv(37, vendor))


class ServiceTests(unittest.TestCase):
    def test_bytes_in_wlan_and_inventory(self):
        slot = wp.SLOT_BY_NAME["radio1_wlan8"]
        ssid = "中文" * 8
        network = wp.network_from_json(dict(ssid=ssid, encoding="gbk", password="test-pass"))
        message = wp.encode(slot, 7, network)
        raw = bytes.fromhex("d6d0cec4") * 8
        self.assertEqual(cc.elements(message)[0], (1024, slot.header + raw))
        self.assertEqual(wp.decode(message, encoding="gbk"), network)
        self.assertEqual(wp.decode(control.legacy_psk(message)), network)
        self.assertEqual(config_file.wlan_serv(slot, network)["wlan_serv_8"]["ssid_code_type"], "2")
        sync = control.LegacySync({slot.name: network}, None, None, [message])
        record = bytes.fromhex("000000010000000101") + raw
        vendor = cc.VENDOR_ID + bytes.fromhex("0000001e") + len(record).to_bytes(2, "big") + record
        sync.inventory(cc.build(cc.CONFIG_STATUS_REQUEST, 8, wp._tlv(37, vendor)))
        self.assertTrue(sync.inventory_matches)
        for invalid in (dict(ssid=ssid), dict(ssid=ssid+"a", encoding="gbk"),
                        dict(ssid="访客😀", encoding="gbk"), dict(ssid="bad", encoding="big5"),
                        dict(ssid="ab\n"), dict(ssid="\udabc")):
            with self.assertRaises(ValueError):
                wp.network_from_json(invalid)
        self.assertEqual(wp.ssid_octets("访客"), "访客".encode())
        self.assertEqual(wp.ssid_octets("访客", "gbk"), bytes.fromhex("b7c3bfcd"))

    def test_ambiguous_octets_and_same_band_conflicts(self):
        slot = wp.SLOT_BY_NAME["radio1_wlan1"]
        unicode_text = "é"
        legacy_text = unicode_text.encode().decode("gbk")
        legacy = wp.WifiNetwork(legacy_text, encoding="gbk")
        utf = wp.WifiNetwork(unicode_text)
        self.assertNotEqual(legacy.ssid, utf.ssid)
        self.assertEqual(legacy.ssid_bytes(), utf.ssid_bytes())
        packed = wp.encode(slot, 97, legacy)
        self.assertEqual(wp.decode(packed, encoding="gbk").ssid, legacy_text)
        self.assertEqual(wp.decode(packed, encoding="utf-8").ssid, unicode_text)
        with self.assertRaisesRegex(ValueError, "Duplicate SSID"):
            slot_limits.assign([("a", {slot.name: legacy}), ("b", {slot.name: utf})],
                               {"2.4": 8, "5": 8}, None, {})

    def test_capacity_reuse_and_unknown_hardware(self):
        keys = ["radio1_wlan1", "radio2_wlan2"]
        profiles = [(str(i), {k: wp.WifiNetwork(str(i)) for k in keys}) for i in range(9)]
        known = {"2.4": 8, "5": 8}
        assigned = slot_limits.assign(profiles[:8], known, control.LEGACY_PAIR, {})
        self.assertEqual(len(assigned), 16)
        self.assertEqual(slot_limits.usage(assigned, known)["1"]["free"], 0)
        self.assertTrue(all(assigned[k].ssid == "0" for k in control.LEGACY_PAIR))
        self.assertEqual(slot_limits.assign(profiles[:8][::-1], known, control.LEGACY_PAIR, assigned), assigned)
        with self.assertRaisesRegex(ValueError, "no free"):
            slot_limits.assign(profiles, known, control.LEGACY_PAIR, assigned)
        remaining = slot_limits.assign(profiles[:2] + profiles[3:8], known, control.LEGACY_PAIR, assigned)
        self.assertEqual(remaining, {k: w for k, w in assigned.items() if w.ssid != "2"})
        restored = slot_limits.assign(profiles[:2] + profiles[3:], known, control.LEGACY_PAIR, remaining)
        self.assertEqual(set(restored), set(assigned))
        self.assertTrue(all(restored[k].ssid == n.ssid for k, n in remaining.items()))
        unknown = slot_limits.limits({}, {}, 8)
        for band in slot_limits.usage({}, unknown).values():
            self.assertEqual(band["available"], list(range(1, 8)))
            self.assertEqual(band["reserved"], [8])
        single = slot_limits.limits(dict(model="TL-AP300I-PoE", hardware="1.1", max_radios=1), {}, 8)
        self.assertEqual(single, {"2.4": 4, "5": 0})
        with self.assertRaisesRegex(ValueError, "no free"):
            slot_limits.assign(profiles[:1], single, control.LEGACY_PAIR, {})

    def test_bridge_state_is_read_only_and_missing_data_is_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bridge = root / "br-test/bridge"
            bridge.mkdir(parents=True)
            (bridge / "multicast_snooping").write_text("1\n")
            (bridge / "multicast_querier").write_text("0\n")
            report = diagnostics.multicast_bridges(root)
            self.assertEqual(report, [dict(name="br-test", multicast_snooping=True,
                                           multicast_querier=False, vlan_filtering=None)])
            self.assertEqual((bridge / "multicast_snooping").read_text(), "1\n")
        self.assertFalse(wp.features(True, {"2.4":8, "5":8})["igmp"])
        with self.assertRaises(ValueError):
            wp.network_from_json(dict(ssid="test", igmp=True))

    def test_empty_duplicate_or_invalid_lists(self):
        mac = "02:00:00:00:00:0a"
        for mode, entries in (("allow", []), ("deny", []), ("allow", [mac, mac.upper()]),
                              ("deny", [None]), ("deny", ["01:00:00:00:00:01"]),
                              ("allow", ["00:00:00:00:00:00"]), ("unknown", [mac]),
                              ("allow", mac), ("deny", [mac] * 257)):
            with self.assertRaises(ValueError):
                wp.network_from_json(dict(ssid="test", mac_mode=mode, mac_list=entries))
        self.assertEqual(wp.admission_list("allow", [mac.upper()]), (mac,))
        preview = diagnostics.admission(dict(ssid="a", mode="deny", deny=[mac]),
                                        [dict(online=True, ssid="a", mac=mac.upper()),
                                         dict(online=False, ssid="a", mac=mac),
                                         dict(online=True, ssid="b", mac=mac)])
        self.assertEqual(preview["affected"], [mac.upper()])
        with self.assertRaisesRegex(ValueError, "both lists"):
            diagnostics.admission(dict(ssid="a", mode="deny", allow=[mac], deny=[mac.upper()]), [])

    def test_association_context_lengths(self):
        raw, = [data for _, data in cc.vendor_payloads(request(1, 2, "02:00:00:00:00:0a"))]
        for n in (0, 1, 2, 8, 300, 513, 514):
            data = raw[:12] + n.to_bytes(4, "big") + bytes(n)
            reply = control.legacy_association(16, data, denied=True)
            self.assertEqual(reply is not None, n not in (1, 514))
            self.assertIsNone(control.legacy_association(16, data + b"\0", denied=True))


class AdmissionTests(unittest.TestCase):
    mac = "02:00:00:00:00:0a"
    low, high = wp.STANDARD_PAIR

    def setUp(self):
        f = self.fixture = test_radio.RadioTrials()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.c, self.s, self.key = f.c, f.s, f.key
        self.s._networks_for = lambda: self.c._networks_for_identity(self.key)
        self.s._send_control.reset_mock()
        self.c.profiles.save("Lab", {k:f.pair[v] for k, v in zip(wp.STANDARD_PAIR, control.LEGACY_PAIR)})
        self.c.profiles.save("Extra", {"radio1_wlan3":f.pair["radio1_wlan3"]})
        self.c._device_profile[self.key] = ["default", "Lab", "Extra"]
        self.c._devices[self.key]["profiles"] = self.c._device_profile[self.key]

    def api(self, route, **payload):
        return self.fixture.api.handle("POST", "/ISAPI/TPAC/V1/" + route, json.dumps(payload).encode(), {})[1]

    def patch(self, **values):
        return self.api("profile_options", name="Lab", options=dict(wlans={self.high: values}))

    def check(self, radio, wlan, mac, denied):
        self.s._send_control.reset_mock()
        msg = request(radio, wlan, mac)
        self.s._answer_control(msg)
        self.s._send_control.assert_called_once()
        reply = self.s._send_control.call_args.args[0]
        self.assertTrue(control.is_well_formed(reply))
        self.assertEqual(reply[11:13], bytes([cc.WTP_EVENT_RESPONSE, 23]))
        self.assertEqual(cc.elements(reply)[0], (33, (21 if denied else 0).to_bytes(4,"big")))
        self.assertEqual(list(cc.vendor_payloads(reply)),
                         [(4, msg[30:38] + (37 if denied else 0).to_bytes(4,"big") + msg[42:])])

    def test_policy_only_edits_do_not_rebuild_wlan(self):
        original = self.c._networks_for_identity(self.key)
        self.patch(mac_mode="deny", mac_list=[self.mac])
        self.assertFalse(self.s._live_update)
        self.assertFalse(self.s._push_queue)
        self.s._send_control.assert_not_called()
        self.assertEqual(control.live_changes(original, self.c._networks_for_identity(self.key), iter([])), [])
        self.check(2, 1, self.mac, True)
        self.check(2, 1, self.mac, True)
        self.assertNotIn(self.mac, self.s._associations.pending)
        events = [e for e in self.c.history(100)["events"] if e["event"] == "client_admission_denied"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["identity"], self.mac)
        self.assertEqual(events[0]["data"]["ssid"], "Test5")
        self.check(1, 2, self.mac, False)
        self.patch(mac_mode="allow", mac_list=[self.mac])
        self.check(2, 1, self.mac, False)
        other = "02:00:00:00:00:02"
        self.check(2, 1, other, True)
        self.patch(mac_mode="off", mac_list=[])
        self.check(2, 1, other, False)

    def test_same_radio_and_vlan_still_use_per_wlan_policy(self):
        self.fixture.pair["radio1_wlan3"].vlan = 0
        self.c.profiles.save("Extra", {"radio1_wlan3":self.fixture.pair["radio1_wlan3"]})
        self.api("profile_options", name="Extra", options=dict(wlans={
            "radio1_wlan3": dict(mac_mode="deny", mac_list=[self.mac])}))
        self.s._send_control.assert_not_called()
        self.check(1, 2, self.mac, False)
        self.check(1, 3, self.mac, True)
        self.assertEqual(self.s._associations.pending[self.mac][1]["wlan"], 2)
        self.check(2, 1, self.mac, False)

    def test_persistence_band_edit_and_export(self):
        self.patch(mac_mode="deny", mac_list=[self.mac.upper()])
        restored = make_controller(self.fixture.state)
        self.assertFalse(restored._networks_for_identity(self.key)["radio2_wlan1"].permits(self.mac))
        row = restored.profiles.list()
        data = next(r["wlans"][self.high] for r in row if r["name"] == "Lab")
        self.assertEqual(data["mac_list"], [self.mac])
        self.assertNotIn("password", data)
        restored.save_bands("Lab", {"5GHz":dict(ssid="测试"*8, encoding="gbk")}, edit_band=True)
        restored.save_bands("Lab", {"5GHz":dict(ssid="访客"*8)}, edit_band=True)
        saved = restored.profiles.get("Lab")[self.high]
        self.assertEqual(len(saved.ssid_bytes()), 32)
        self.assertFalse(saved.permits(self.mac))
        exported = json.loads(json.dumps(restored.export_profiles()))
        restored.import_profiles(exported)
        high = next(w for k, w in restored.profiles.get("Lab").items() if k.startswith("radio2_"))
        self.assertEqual(high, saved)

    def test_capability_gate_and_byte_counter(self):
        cap = self.api("diagnostics", action="capabilities", payload={})["devices"][0]
        self.assertTrue(cap["features"]["mac_acl"]["writable"])
        self.assertFalse(cap["features"]["igmp"]["writable"])
        self.assertEqual(cap["slots"]["1"]["assigned"], [2,3])
        self.assertEqual(self.api("diagnostics", action="ssid_size",
                                  payload=dict(ssid="中"*16, encoding="gbk"))["bytes"], 32)
        preview = self.api("diagnostics", action="ssid_size", payload=dict(ssid="访客", encoding="gbk"))
        for name, differs, fits in (("Guest-5", False, True), ("访客验证04", True, True),
                                    ("小学", True, True), ("中"*10+"AB", True, True),
                                    ("中"*11, True, False), ("中"*16, True, False)):
            info = self.api("diagnostics", action="ssid_size", payload=dict(ssid=name, encoding="gbk"))
            self.assertEqual((info["utf8_differs"], info["utf8_fits"]), (differs, fits))
            self.assertEqual(bytes.fromhex(info["hex"]), name.encode("gbk"))
        self.assertEqual("小学".encode("gbk"), "Сѧ".encode("utf-8"))
        self.assertEqual((preview["hex"], preview["utf8_bytes"]), ("b7c3bfcd", 6))
        self.assertFalse(self.api("diagnostics", action="ssid_size",
                                  payload=dict(ssid="中"*17, encoding="gbk"))["valid"])
        with self.assertRaises(ApiError):
            self.api("diagnostics", action="igmp", payload=dict(multicast_snooping=False))
        with mock.patch.object(self.c.radios, "supported", return_value=False):
            for patch in (dict(mac_mode="allow", mac_list=[self.mac]), dict(encoding="gbk")):
                with self.assertRaises(ApiError):
                    self.patch(**patch)
        self.assertEqual(self.c.profiles.get("Lab")[self.high].mac_mode, "off")


if __name__ == "__main__":
    unittest.main()
