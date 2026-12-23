#!/usr/bin/env python3
"""Isolated regression tests for TPAC fixes (no OpenWrt / AP required)."""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "tpac" / "files" / "usr" / "lib"
sys.path.insert(0, str(LIB))

from tpac import dhcp_sync as ds, firmware, upgrade, wifi_profile as wp  # noqa: E402
from tpac.controller import Controller  # noqa: E402
from tpac.isapi import ApiError, IsapiApp  # noqa: E402
from tpac.persist import atomic_write_json  # noqa: E402
from tpac import capwap_control as cc  # noqa: E402


def make_controller(state: Path, port: int = 0) -> Controller:
    sock = mock.MagicMock()
    with mock.patch("tpac.controller.socket.socket", return_value=sock), mock.patch(
        "tpac.controller.interface_ipv4", return_value=b"\x7f\x00\x00\x01"
    ), mock.patch("tpac.controller.interface_mac", return_value=b"\x00" * 6):
        return Controller(
            ac_name="TL-R470GP-AC",
            ac_firmware="1.0.0",
            certificate=state / "c.pem",
            key=state / "k.pem",
            interface="lo",
            port=port or 5246,
            state_dir=state,
        )


class BridgeActivityTests(unittest.TestCase):
    def test_native_fdb(self):
        from tpac import stations
        import io, struct
        def raw(last, port, local, ticks):
            return struct.pack("=6sBBIB3x", bytes([2,0,0,0,0,last]), port % 256, local, ticks, port >> 8)
        blob = raw(1,257,0,150) + raw(2,1,1,10) + raw(3,1,0,5) + raw(3,2,0,7)
        with mock.patch.object(Path, "open", return_value=io.BytesIO(blob)):
            self.assertEqual(stations.bridge_activity("br-lan"),
                             {"02:00:00:00:00:01": (257,1.5), "02:00:00:00:00:03": None})
        self.assertEqual(stations.bridge_activity("../bad"), {})
        with mock.patch.object(Path, "open", side_effect=FileNotFoundError):
            self.assertEqual(stations.bridge_activity("eth0"), {})

    def test_leave_grace_and_delayed_radio_events(self):
        from tpac import stations
        now = 1
        t = stations.StationTable(clock=lambda: now)
        t._wall = lambda: now
        event = dict(op="assoc", mac="aa", radio=1, wlan=1, rssi=-60)
        leave = dict(event, op="disassoc")
        t.apply("ap", [event, dict(event,radio=2), leave])
        now += 15
        self.assertFalse(t.departures())
        t.apply("ap", [dict(leave,radio=2),dict(event,op="ip",ip="192.0.2.1")])
        now += 8
        self.assertFalse(t.departures())
        t.apply("ap", [event])
        now += 4
        self.assertFalse(t.departures())
        t.apply("ap", [leave])
        now += 11
        self.assertFalse(t.departures(lambda mac:60))
        self.assertEqual(t.departures()[0]["mac"],"aa")

    def test_private_switch_needs_repeated_neighbour_failure(self):
        from tpac import client_address as ca
        import time
        now = int(time.time())
        old = dict(mac="42:01:02:03:04:05", since=now-120, slot="a", ssid="lan",
                   ip="192.168.1.2", vlan=0)
        new = dict(old, mac="da:01:02:03:04:05", since=now, slot="b", ssid="guest")
        rows = [("ap", old), ("ap", new)]
        addresses = mock.Mock()
        addresses._scopes = {0: [("br-lan", ca.ipaddress.IPv4Interface("192.168.1.1/24"))]}
        check = ca.SwitchCheck()
        check._failed = lambda: {("br-lan", "192.168.1.2")}
        check._probe = mock.Mock()
        check._probe.return_value.poll.return_value = 1
        check._probe.return_value.returncode = 1
        valid = ["192.168.1.2 0x1 0x2 42:01:02:03:04:05 * br-lan"]
        failed = ["192.168.1.2 0x1 0x0 42:01:02:03:04:05 * br-lan"]
        with mock.patch.object(ca, "_lines", side_effect=[valid, valid, valid, failed, failed]):
            self.assertFalse(check.check(rows, addresses))
            self.assertFalse(check.check(rows, addresses))
            self.assertFalse(check.pending[next(iter(check.pending))][3])
            self.assertFalse(check.check(rows, addresses))
            self.assertFalse(check.check(rows, addresses))
            self.assertEqual(check.check(rows, addresses), [("ap", old["mac"], old["since"], "a")])

    def test_inventory_activity(self):
        from tpac import stations
        now = 1
        table = stations.StationTable(clock=lambda: now)
        table._wall = lambda: now
        event = dict(op="assoc", mac="aa", radio=1, wlan=3, rssi=-60)
        table.apply("ap", [event])
        for now in range(31, 272, 30):
            table.refresh_inventory("ap", 1, {3: 1}, {"aa": "ap"}, now, 31)
            table.snapshot("ap")
            self.assertFalse(table.departures())
        now = 401
        table.snapshot("ap")
        for count, owner, changed in ((0,"ap",31), (2,"ap",31), (1,"other",31), (1,"ap",400)):
            table.refresh_inventory("ap", 1, {3: count}, {"aa": owner}, now, changed)
            self.assertFalse(table.export()["ap"])
        table.apply("ap", [dict(event, op="disassoc")])
        now += 15
        table.refresh_inventory("ap", 1, {3: 1}, {"aa": "ap"}, now, 31)
        self.assertTrue(table.departures())

    def test_silence_vs_disassociation(self):
        from tpac import stations
        now = 0
        table = stations.StationTable(clock=lambda: now)
        table._wall = lambda: now
        event = dict(op="assoc", mac="aa", radio=1, wlan=1, rssi=-63)
        table.apply("ap", [event])
        now = 130
        table.snapshot("ap")
        def refresh(port=1, age=2, owner="ap"):
            table.refresh_activity({"aa": (port,age), "base": (1,1), "other": (1,2)},
                                   {"ap":"base"}, {"aa":owner})
        refresh(2)
        refresh(age=125)
        refresh(owner="other")
        self.assertFalse(table.export()["ap"])
        refresh()
        self.assertEqual(len(table.export()["ap"]), 1)
        now = 185
        self.assertFalse(table.departures())
        now = 260
        table.snapshot("ap")
        table.apply("ap", [dict(event, op="disassoc")])
        now = 275
        refresh()
        now = 441
        self.assertEqual(table.departures()[0]["left_at"],260)
        refresh()
        self.assertFalse(table.snapshot("ap"))


class EventHistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_history_projection_rotation_restart_and_cursor(self):
        old = dict(time="2026-12-01 09:00:00", identity="aa", event="dtls_established",
                   title="not-for-ui", data={"debug": "not-for-ui"})
        (self.root / "tpac-events.jsonl.1").write_text(json.dumps(old) + "\n")
        (self.root / "tpac-events.jsonl").write_text("null\n{broken\n")
        c = make_controller(self.root)
        c.record("cc", "client_roam", "Roamed", dict(ap="bb", previous_ap="aa",
                                                    ssid="test", debug="not-for-ui"))
        c._ap_aliases.update({"aa": "前台", "bb": "会议室"})
        app = IsapiApp(c, state_dir=self.root)

        def get(query):
            return app.handle("GET", "/ISAPI/TPAC/V1/events?" + query, b"", {})[1]

        result = get("history=500")
        self.assertEqual(list(result), ["events"])
        self.assertNotIn("not-for-ui", json.dumps(result))
        first, second = result["events"]
        self.assertIsInstance(first["timestamp"], int)
        self.assertEqual(first["data"], {})
        self.assertEqual(first["ap_alias"], "前台")
        self.assertEqual(second["previous_ap_alias"], "前台")
        self.assertEqual(second["client_ap_alias"], "会议室")
        self.assertNotIn("id", second)
        self.assertEqual(get("history=1")["events"], [second])
        live = get("since=0")
        self.assertEqual(live["last"], 1)
        self.assertEqual(live["events"][0]["timestamp"], second["timestamp"])
        self.assertEqual(live["events"][0]["time"], second["time"])
        self.assertEqual(get("since=1")["events"], [])
        self.assertEqual(make_controller(self.root).history(1)["events"][0]["data"], second["data"])
        for query in ("history=0", "history=501", "history=bad", "history=1&since=0"):
            with self.subTest(query=query), self.assertRaises(ApiError):
                get(query)

    def test_only_latest_500_are_recovered(self):
        with (self.root / "tpac-events.jsonl").open("w") as stream:
            for i in range(505):
                print(json.dumps(dict(time="2026-12-01 09:00:00", identity=str(i),
                                      event="client_connect")), file=stream)
        rows = make_controller(self.root).history(500)["events"]
        self.assertEqual([r["identity"] for r in rows], list(map(str, range(5, 505))))

    def test_departure_after_roam_uses_current_owner(self):
        c = make_controller(self.root)
        for identity in ("aa", "bb"):
            c._client_events(identity, [dict(mac="cc", op="assoc", radio=1, wlan=1, rssi=-61)])
            c._update_presence()
        stale = dict(identity="aa", mac="cc", left_at=1, radio=1, wlan=1)
        with mock.patch.object(c._stations, "departures", return_value=[stale]):
            c._confirm_departures()
        self.assertTrue(c.is_connected("cc"))
        c._stations.forget_client("cc")
        c._update_presence()
        rows = c.history(5)["events"]
        self.assertEqual([r["event"] for r in rows], ["client_connect", "client_roam", "sta_disassoc"])
        self.assertEqual(rows[1]["data"]["previous_ap"], "aa")
        self.assertEqual(rows[2]["data"]["ap"], "bb")


class ApAliasTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.c = make_controller(self.root)
        self.key = "02:00:00:00:00:ab"
        self.c._devices[self.key] = dict(identity=self.key, base_mac=self.key,
                                          source_ip='192.0.2.8', model='AP model')
        self.c.adopt(self.key)
        self.app = IsapiApp(self.c, state_dir=self.root)

    def rename(self, alias):
        body = json.dumps(dict(identity=self.key.upper(), alias=alias)).encode()
        return self.app.handle('POST','/ISAPI/TPAC/V1/ap_alias',body,{})[1]

    def test_alias_survives_restart_without_device_writes(self):
        label = '二楼 <AP> & Studio'
        with mock.patch.object(self.c, '_apply') as apply:
            self.assertEqual(self.rename(' '+label+' ')['alias'], label)
            apply.assert_not_called()
        restarted = make_controller(self.root)
        restarted._devices[self.key]['source_ip'] = '192.0.2.18'
        dev, = restarted.devices(enrich=False)
        self.assertEqual((dev['alias'],dev['model'],dev['identity']), (label,'AP model',self.key))
        restarted.record(self.key,'online','Online')
        self.assertEqual(restarted.events()['events'][-1]['ap_alias'],label)
        self.assertEqual(restarted._devices[self.key]['profiles'],self.c._devices[self.key]['profiles'])
        self.assertEqual(self.rename('  ')['alias'],'')
        self.assertEqual(make_controller(self.root).devices(enrich=False)[0]['alias'],'')

    def test_ap_alias_errors_leave_state_intact(self):
        self.rename('东'*32)
        for value in ('1'*33, 'a\nb',None,[],False,'\x00','\u202e'):
            with self.assertRaises(ApiError) as ctx:
                self.rename(value)
            self.assertEqual(ctx.exception.status,400)
        with mock.patch('tpac.controller.atomic_write_json',side_effect=OSError('full')):
            with self.assertRaises(ApiError):
                self.rename('new')
        self.assertEqual(self.c.devices(enrich=False)[0]['alias'],'东'*32)
        self.assertTrue(self.c.forget(self.key))
        self.assertNotIn(self.key,self.c._ap_aliases)
        with self.assertRaises(ApiError):
            self.rename('forgotten')

    def test_ap_alias_does_not_replace_client_or_station_identity(self):
        self.rename('West')
        self.c._stations.apply(self.key,[dict(op='assoc',mac='02:00:00:00:00:01',radio=2,wlan=1,rssi=-61)])
        client, = self.app._clients()
        self.assertEqual(client['ap_alias'],'West')
        self.assertEqual(client['ap'],self.key)
        self.assertNotIn('West',json.dumps(self.app.handle('GET','/ISAPI/TPAC/V1/dashboard',b'',{})[1]))


class DashboardTests(unittest.TestCase):
    def test_counts_are_anonymous_and_deduplicated(self):
        from tpac.isapi import dashboard_tile
        devices = [dict(status='pending', model='private'),
                   dict(status='adopted', connected=True, stations=[dict(mac='AA'),dict(mac='aa')]),
                   dict(status='adopted', connected=False, stations=[dict(mac='secret')])]
        tile = dashboard_tile(devices)
        self.assertEqual((tile['v'], tile['state']), (1, 'warn'))
        self.assertEqual([i['value'] for i in tile['items']], [1, 1, 1, 1, 0, 0, 0, 0])
        self.assertNotIn('private', json.dumps(tile))
        self.assertNotIn('secret', json.dumps(tile))
        self.assertEqual(dashboard_tile(devices[2:])['state'], 'err')
        self.assertEqual(dashboard_tile(devices[1:2])['state'], 'ok')
        self.assertEqual([i['value'] for i in dashboard_tile([])['items']], [0]*8)

    def test_band_counts_and_delivery_health(self):
        from tpac.isapi import dashboard_tile
        ap = dict(status='adopted', connected=True, apply_status='confirmed', stations=[
            dict(mac='AA'), dict(mac='aa', slot='radio1_wlan3'), dict(mac='bb', radio=2),
            dict(mac='CC', radio=3), dict(mac='BB', radio=2)])
        profiles = [dict(wlans={'one': dict(enabled=False)}),
                    dict(wlans={'low': dict(ssid='private'), 'high': dict(enabled=True)})]
        tile = dashboard_tile([ap], profiles)
        self.assertEqual([i['value'] for i in tile['items']], [1, 0, 0, 3, 1, 1, 1, 1])
        self.assertEqual([i.get('max') for i in tile['items']], [1, None, None, None, 3, 3, 2, 1])
        self.assertIn('no reported band', tile['note'])
        self.assertNotIn('private', json.dumps(tile))
        for status, level in [('pending', 'warn'), ('failed', 'err'), ('timed_out', 'err')]:
            tile = dashboard_tile([dict(ap, apply_status=status)])
            self.assertEqual(tile['state'], level)
            self.assertEqual(tile['items'][-1]['value'], 0)
        self.assertEqual(dashboard_tile([dict(ap, port_vlan_status='failed')])['state'], 'err')

    def test_provider_is_read_only(self):
        base = ROOT / 'luci-app-tpac/root/usr'
        acl = json.loads((base/'share/rpcd/acl.d/vantage-tile-tpac.json').read_text())['vantage-tile-tpac']
        self.assertNotIn('write', acl)
        self.assertEqual(acl['read'], {'ubus': {'vantage.tile.tpac':['status']}})
        plugin = base/'libexec/rpcd/vantage.tile.tpac'
        self.assertEqual(json.loads(subprocess.check_output(['sh', plugin, 'list'])), {'status':{}})
        self.assertNotEqual(subprocess.run(['sh', plugin, 'call', 'reboot']).returncode, 0)


class PersistTests(unittest.TestCase):
    def test_commit_orders_data_and_directory_sync(self):
        events = []
        fsync, replace = os.fsync, os.replace

        def sync(fd):
            info = os.fstat(fd)
            if stat.S_ISDIR(info.st_mode):
                events.append("directory")
            else:
                self.assertEqual(stat.S_IMODE(info.st_mode), 0o640)
                events.append("file")
            fsync(fd)

        def rename(source, target):
            replace(source, target)
            events.append("replace")

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text("{}")
            with mock.patch("tpac.persist.os.fsync", side_effect=sync), mock.patch(
                "tpac.persist.os.replace", side_effect=rename
            ):
                atomic_write_json(path, {"pending": True}, mode=0o640)
            self.assertEqual(events, ["file", "replace", "directory"])
            self.assertEqual(json.loads(path.read_text()), {"pending": True})

    def test_atomic_write_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            atomic_write_json(path, {"ok": True})
            self.assertEqual(json.loads(path.read_text()), {"ok": True})


class WifiProfileTests(unittest.TestCase):
    def test_advanced_wlan_wire_format(self):
        slot = wp.SLOT_BY_NAME['radio1_wlan2']
        for security, fields in [('open', {}), ('psk', {'password':'testpass'}),
                                 ('sae', {'password':'testpass'}),
                                 ('radius', {'password':'secret', 'radius_ip':'192.0.2.10','radius_port':1912})]:
            with self.subTest(security=security):
                net = wp.network_from_json(dict(ssid='Test', security=security, hidden=True, isolate=True,
                    max_clients=23, vlan=208, bandwidth='shared', upstream=128, downstream=1024, **fields))
                msg = wp.encode(slot, 7, net)
                self.assertEqual(wp.decode(msg), net)
                service, limits = cc.elements(msg)[1:]
                self.assertEqual(service[1][10:19], bytes([1, 2, 0, 208, 0, 23, 3, 1, wp.SECURITY_SUITE[security]]))
                self.assertEqual(limits[1][6:], bytes.fromhex('0045000b0200000010000000800102'))
        ordinary = wp.encode(slot, 1, wp.WifiNetwork('Test','testpass'))
        self.assertEqual(cc.elements(ordinary)[1][1][16:25], bytes.fromhex('030001030200015180'))
        self.assertEqual(len(cc.elements(ordinary)), 2)
        self.assertEqual(wp.decode(wp.encode(slot, 2, wp.WifiNetwork('New','testpass',rekey=30))).rekey, 30)

    def test_limit_units_and_directions_match_both_transports(self):
        from tpac import config_file
        slot = wp.SLOT_BY_NAME['radio2_wlan1']
        for label, mode in (('shared', 2), ('individual', 3)):
            for up, down in ((8000, 16000), (24000, 4000), (8, 1048576000)):
                net = wp.network_from_json(dict(ssid='Office', bandwidth=label, upstream=up, downstream=down))
                msg = wp.encode(slot, 1, net)
                raw = cc.elements(msg)[-1][1][10:]
                self.assertEqual(raw[0], mode)
                self.assertEqual(raw[9:], bytes([2, 1]))
                file = config_file.wlan_serv(slot, net)['wlan_serv_9']
                self.assertEqual(int.from_bytes(raw[1:5], 'big'), up // 8)
                self.assertEqual(int.from_bytes(raw[5:9], 'big'), down // 8)
                self.assertEqual((file['up_limit'], file['down_limit']), (str(up // 8), str(down // 8)))
                self.assertEqual(wp.decode(msg), net)

    def test_disable_limit_on_update(self):
        from tpac import control, config_file
        before = wp.WifiNetwork('Test', 'testpass', bandwidth='individual', upstream=128, downstream=240)
        after = wp.WifiNetwork('Test', 'testpass')
        slot = 'radio1_wlan2'
        cfg = config_file.wlan_serv(wp.SLOT_BY_NAME[slot], before)['wlan_serv_2']
        self.assertEqual((cfg['up_limit'], cfg['down_limit']), ('16','30'))
        updates = control.live_changes({slot:before}, {slot:after}, iter(range(10)), legacy_pair=True)
        self.assertEqual(cc.elements(updates[0][2][-1])[-1][1][10], 1)

    def test_bad_advanced_options(self):
        for fields in [dict(max_clients=0),dict(isolate='1'),dict(description='x'*51),
                       dict(security='sae',auth='wpa2'),dict(security='radius',radius_ip='bad'),
                       dict(rekey=29),dict(rekey=604801),dict(bandwidth='shared',upstream=9,downstream=40),
                       dict(bandwidth='individual'),dict(security=[]),dict(mlo=True)]:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                wp.network_from_json(dict(ssid='Lab', password='testpass', **fields))

    def test_product_lookup(self):
        from tpac import product
        product._cache.clear()
        with mock.patch.object(product, '_fetch', return_value='png') as fetch:
            self.assertEqual(product.photo('https://example.org/824'), '')
            self.assertEqual(product.photo('TL-AP1308GI-PoE V2.0'), 'png')
            self.assertEqual(product.photo('tl-ap1308gi-poe'), 'png')
            fetch.assert_called_once_with(824)
        product._cache.clear()
        self.assertEqual(product.thumbnail(b'not a product sheet'), '')
        with mock.patch.object(product, '_fetch', side_effect=TimeoutError):
            self.assertEqual(product.photo('TL-XAP1502GI-PoE'), '')
        product._cache.clear()

    def test_rejects_bad_types(self):
        with self.assertRaises(ValueError):
            wp.network_from_json({"ssid": 123})
        with self.assertRaises(ValueError):
            wp.network_from_json({"ssid": "ok", "enabled": "false"})
        with self.assertRaises(ValueError):
            wp.network_from_json({"ssid": "ok", "vlan": "abc"})

    def test_accepts_valid_network(self):
        net = wp.network_from_json(
            {
                "ssid": "Home",
                "password": "password123",
                "enabled": True,
                "security": "psk",
                "auth": "auto",
                "cipher": "aes",
            }
        )
        self.assertEqual(net.ssid, "Home")
        encoded = wp.encode(wp.SLOT_BY_NAME["radio1_wlan1"], 1, net)
        self.assertIsInstance(encoded, bytes)


class ControllerHaIndependenceTests(unittest.TestCase):
    def test_join_requires_sequence_and_wlan_ack(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctrl = make_controller(Path(tmp))
            key = "test-ap"
            net = wp.WifiNetwork(ssid="Test", enabled=True)
            ctrl._device_networks[key] = {"radio1_wlan1": net}
            ctrl._session_event(key, "joined", "Joined")
            self.assertEqual(ctrl._apply_status_locked(key), "pending")
            ctrl._mark_wlan_sent(key, "radio1_wlan1")
            ctrl._mark_wlan_confirmed(key, "radio1_wlan1")
            self.assertEqual(ctrl._apply_status_locked(key), "pending")
            ctrl._session_event(key, "config_complete", "Done")
            self.assertEqual(ctrl._apply_status_locked(key), "confirmed")
            ctrl._session_event(key, "joined", "Joined")
            ctrl._session_event(key, "config_timeout", "Timeout")
            self.assertEqual(ctrl._apply_status_locked(key), "timed_out")
            self.assertEqual(ctrl._apply_slots_locked(key)["radio1_wlan1"]["state"], "skipped")

    def test_stop_notifies_peers_before_socket_close(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctrl = make_controller(Path(tmp))
            peer = mock.Mock()
            ctrl._sessions[("192.0.2.1", 1234)] = peer
            peer.close.side_effect = lambda **kw: ctrl._socket.close.assert_not_called()
            ctrl.stop()
            ctrl.serve_forever()
            peer.close.assert_called_once_with(notify=True)
            ctrl._socket.close.assert_called_once()

    def test_adoption_and_live_assignment_are_independent_of_identification(self):
        identity = "02:00:00:10:00:01"
        for state in ("absent", "disabled", "timeout", "invalid_database", "active"):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as tmp:
                ctrl = make_controller(Path(tmp))
                addr = ("192.0.2.2", 5246)
                ctrl._devices[identity] = dict(identity=identity, base_mac=identity, source_ip=addr[0],
                                               status="discovered", model="Unlisted")
                app = IsapiApp(ctrl, state_dir=Path(tmp))
                if state != "absent":
                    app.identification.publish({"status": {"installed": True, "active": state == "active",
                                                           "error": None if state == "active" else state}})
                def post(endpoint, **fields):
                    data = json.dumps(dict(identity=identity, **fields)).encode()
                    return app.handle("POST", "/ISAPI/TPAC/V1/" + endpoint, data, {})[1]
                self.assertTrue(post("adopt")["ok"])
                self.assertIn(identity, ctrl._adopted)
                peer = ctrl._sessions[addr] = mock.Mock(established=True)
                ctrl.profiles.save("Test", {"radio1_wlan2": wp.WifiNetwork("Synthetic")})
                self.assertTrue(post("assign_profiles", names=["Test"])["ok"])
                peer.queue_push.assert_called_once()
                self.assertTrue(peer.queue_push.call_args.args[0])
                self.assertEqual(ctrl._device_networks[identity]["radio1_wlan2"].ssid, "Synthetic")
                ctrl._mark_wlan_confirmed(identity, "radio1_wlan2")
                ctrl._session_event(identity, "config_complete", "Done")
                self.assertEqual(ctrl._apply_status_locked(identity), "confirmed")

    def test_adopt_forget_do_not_import_homeassistant(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctrl = make_controller(Path(tmp))
            with self.assertRaises(ValueError):
                ctrl.adopt_or_raise("aa:bb:cc:dd:ee:ff")
            with self.assertRaises(ValueError):
                ctrl.forget_or_raise("aa:bb:cc:dd:ee:ff")
            self.assertFalse(any(name.startswith("homeassistant") for name in sys.modules))


class ImportExportTests(unittest.TestCase):
    def test_default_dual_band_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctrl = make_controller(Path(tmp))
            ctrl.profiles.merge(
                "default",
                {
                    "radio1_wlan1": wp.WifiNetwork(ssid="Same", password="password123", enabled=True),
                    "radio2_wlan2": wp.WifiNetwork(ssid="Same", password="password123", enabled=True),
                },
            )
            exported = ctrl.export_profiles()
            ctrl.profiles.merge(
                "default",
                {
                    "radio1_wlan1": wp.WifiNetwork(ssid="Other24", password="password123", enabled=False),
                    "radio2_wlan2": wp.WifiNetwork(ssid="Other5", password="password123", enabled=False),
                },
            )
            result = ctrl.import_profiles(exported)
            self.assertIn("default", result["imported"])
            again = ctrl.profiles.get("default")
            self.assertEqual(again["radio1_wlan1"].ssid, "Same")
            self.assertEqual(again["radio2_wlan2"].ssid, "Same")


class IsapiValidationTests(unittest.TestCase):
    def test_token_header_case_insensitive(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = IsapiApp(make_controller(Path(tmp)), state_dir=Path(tmp), token="secret")
            status, payload = app.handle("GET", "/ISAPI/TPAC/V1/status", b"", {"x-tpac-token": "secret"})
            self.assertEqual(status, 200)
            self.assertTrue(payload["ok"])
            with self.assertRaises(ApiError) as ctx:
                app.handle("GET", "/ISAPI/TPAC/V1/status", b"", {"x-tpac-token": "wrong"})
            self.assertEqual(ctx.exception.status, 401)

    def test_adopt_missing_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = IsapiApp(make_controller(Path(tmp)), state_dir=Path(tmp), token="secret")
            with self.assertRaises(ApiError) as ctx:
                app.handle("POST", "/ISAPI/TPAC/V1/adopt", b"{}", {"x-tpac-token": "secret"})
            self.assertEqual(ctx.exception.message, "AP identity is required")

    def test_profile_save_rejects_bad_wlan(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = IsapiApp(make_controller(Path(tmp)), state_dir=Path(tmp), token="secret")
            body = json.dumps({"name": "x", "wlans": {"radio1_wlan1": {"ssid": 1}}}).encode()
            with self.assertRaises(ApiError) as ctx:
                app.handle("POST", "/ISAPI/TPAC/V1/profiles", body, {"x-tpac-token": "secret"})
            self.assertEqual(ctx.exception.status, 400)

    def test_package_path_escape_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = IsapiApp(make_controller(Path(tmp)), state_dir=Path(tmp), token="secret")
            body = json.dumps({"identity": "aa:bb:cc:dd:ee:ff", "package": "../etc/passwd"}).encode()
            with self.assertRaises(ApiError) as ctx:
                app.handle("POST", "/ISAPI/TPAC/V1/upgrade_ap", body, {"x-tpac-token": "secret"})
            self.assertEqual(ctx.exception.status, 400)

    def test_import_rejects_non_object(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = IsapiApp(make_controller(Path(tmp)), state_dir=Path(tmp), token="secret")
            body = json.dumps({"data": "not-an-object"}).encode()
            with self.assertRaises(ApiError) as ctx:
                app.handle("POST", "/ISAPI/TPAC/V1/profiles/import", body, {"x-tpac-token": "secret"})
            self.assertEqual(ctx.exception.status, 400)


class FirmwareTests(unittest.TestCase):
    def test_short_image_verify(self):
        self.assertEqual(firmware.verify_image(b""), "image is too short")

    def test_package_meta_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            pkg = Path(tmp) / "fw.zip"
            pkg.write_bytes(b"PK")
            firmware.write_package_meta(pkg, model="EAP245", hardware="3.0", version="1.2.3")
            meta = firmware.read_package_meta(pkg)
            self.assertEqual(meta["model"], "EAP245")
            self.assertEqual(meta["hardware"], "3.0")


class UpgradeTimeoutTests(unittest.TestCase):
    def test_offer_timeout_and_rejection(self):
        clock = {"t": 0.0}

        def now():
            return clock["t"]

        upload = upgrade.Upload(b"\x00" * 10, b"record", b"\x01\x02", next_txid=lambda: 1, now=now)
        upload.start()
        clock["t"] = upgrade.OFFER_TIMEOUT + 1
        self.assertEqual(upload.on_timeout(), [])
        self.assertEqual(upload.state, "failed")

        upload = upgrade.Upload(b"\x00" * 10, b"record", b"\x01\x02", next_txid=lambda: 1, now=now)
        upload.start()
        body = upgrade.element(upgrade.ELEMENT_RESULT_CODE, (1).to_bytes(4, "big"))
        message = cc.build(upgrade.CONFIG_UPDATE_RESPONSE, 1, body)
        out = upload.on_message(message)
        self.assertEqual(out, [])
        self.assertEqual(upload.state, "failed")


class MembershipTests(unittest.TestCase):
    def options(self, **options):
        return self.app.handle('POST', '/ISAPI/TPAC/V1/profile_options',
                               json.dumps(dict(name='Staff', options=options)).encode(), {})[1]

    def test_profile_options_assignment_and_persistence(self):
        cfg = dict(description='办公室', isolate=True, rekey=1200, max_clients=16)
        result = self.options(auto_bind=True, wlans={'radio1_wlan2':cfg})
        self.assertEqual(result['push'], dict(a=True,b=True,c=True))
        self.assertNotIn('testpass', json.dumps(self.c.profile_list()))
        with self.assertRaises(ApiError):
            self.post(name='Staff', remove=['a'])
        ctrl = make_controller(self.path)
        self.assertIn('Staff', ctrl._auto_bind)
        ctrl._devices['new'] = dict(identity='new', source_ip='192.0.2.2')
        self.assertTrue(ctrl.adopt('new'))
        net = ctrl._device_networks['new']['radio1_wlan2']
        self.assertTrue(net.isolate)
        self.assertEqual(net.description, '办公室')
        self.assertEqual(net.password, 'testpass')
        self.options(auto_bind=False)
        self.post(name='Staff', remove=['a'])
        self.assertEqual(self.c._members('Staff'), ['b','c'])

    def test_advanced_preflight_and_secrets(self):
        self.c._devices['a']['radio_admin_only'] = True
        for fields in [dict(security='sae', password='testpass'),dict(security='radius',radius_ip='192.0.2.1'),
                       dict(max_clients=-2),dict(ssid=''),dict(password='bad')]:
            with self.assertRaises(ApiError):
                self.options(auto_bind=True, wlans={'radio1_wlan2': fields})
            self.assertEqual(self.c._members('Staff'), [])
            self.assertEqual(self.c.profiles.get('Staff')['radio1_wlan2'].security, 'psk')
        self.options(wlans={'radio1_wlan2':dict(security='open')})
        self.assertEqual(self.c.profiles.get('Staff')['radio1_wlan2'].password, '')
        with self.assertRaises(ApiError):
            self.options(wlans={'radio1_wlan2':dict(security='psk')})

    def test_extend_band_without_reentering_password(self):
        self.options(wlans={'radio1_wlan2':dict(extend_band=True,hidden=True,vlan=208)})
        nets = self.c.profiles.get('Staff')
        self.assertEqual(wp.dual_mode(nets), 'unified')
        self.assertEqual(nets['radio2_wlan1'].password, 'testpass')
        self.assertTrue(nets['radio2_wlan1'].hidden)
        with self.assertRaises(ApiError):
            self.options(wlans={'radio1_wlan2':dict(extend_band=True)})

    def test_advanced_split_and_export(self):
        self.c.save_bands('Both', {band:dict(ssid='Lab',password='testpass') for band in wp.BANDS})
        self.c.profile_options('Both', {'wlans':{'radio2_wlan2': {'enabled':False}}})
        data = self.c.export_profiles()
        self.c.import_profiles(data)
        nets = self.c.profiles.get('Both')
        self.assertEqual({wp.SLOT_BY_NAME[k].band: v.enabled for k,v in nets.items()},
                         {'2.4GHz': True, '5GHz':False})

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.c = make_controller(self.path)
        self.app = IsapiApp(self.c, state_dir=self.path)
        for key in ['a', 'b', 'c']:
            self.c._adopted.add(key)
            self.c._devices[key] = dict(identity=key, base_mac=key, status="adopted", source_ip="192.0.2.1")
            self.c._snapshot_device_info(key)
        for name in ('Staff', 'Guest', 'IoT'):
            self.c.profiles.save(name, {'radio1_wlan2': wp.WifiNetwork(name, "testpass")})

    def post(self, **data):
        return self.app.handle("POST", "/ISAPI/TPAC/V1/profile_members", json.dumps(data).encode(), {})[1]

    def test_guest_template_migration(self):
        path = self.path / "migrate.json"
        seeds = wp.seed_networks()
        def old(**edits):
            profiles = {"default": {k: vars(seeds[k]).copy() for k in wp.LEGACY_DEFAULT_SLOTS},
                        "guest": {"radio2_wlan1": vars(seeds["radio2_wlan1"])}}
            profiles["default"][wp.GUEST_LOW].update(edits)
            path.write_text(json.dumps({"profiles": profiles}))
            return wp.ProfileStore(path)

        for store in [wp.ProfileStore(path), old(), wp.ProfileStore(path)]:
            self.assertEqual(set(store.get("default")), set(wp.DEFAULT_SLOTS))
            self.assertEqual(set(store.get("guest")), {wp.GUEST_LOW, "radio2_wlan1"})
            self.assertEqual(store.get("guest")[wp.GUEST_LOW].vlan, 4084)
            self.assertFalse(store.get("guest")[wp.GUEST_LOW].enabled)
        for change in (dict(description="Edited"), dict(password="existing-key"), dict(ssid="Custom"),
                       dict(vlan=208), dict(enabled=True)):
            with self.subTest(change=change):
                store = old(**change)
                self.assertNotIn(wp.GUEST_LOW, store.get("guest"))
                self.assertIn(wp.GUEST_LOW, wp.ProfileStore(path).get("default"))
        self.assertTrue(old().delete("guest"))
        self.assertIsNone(wp.ProfileStore(path).get("guest"))

    def test_import_legacy_default(self):
        data = self.c.export_profiles()
        low = data["profiles"]["guest"].pop("TPAC_Guest_2.4G")
        data["profiles"]["default"]["TPAC_Guest_2.4G"] = low
        self.c.import_profiles(data)
        self.assertNotIn(wp.GUEST_LOW, self.c.profiles.get("default"))
        self.assertEqual(self.c.profiles.get("guest")[wp.GUEST_LOW].vlan, 4084)
        low["description"] = "Custom"
        self.c.import_profiles(data)
        self.assertEqual(self.c.profiles.get("default")[wp.GUEST_LOW].description, "Custom")
        self.assertIn("TPAC_Guest_2.4G", self.c.export_profiles()["profiles"]["default"])

    def test_switch_retains_only_active_subset_across_restart(self):
        a, b = wp.DEFAULT_SLOTS
        self.c.profiles.save("Mixed", {a: wp.WifiNetwork("Main", "testpass", vlan=208),
                                      b: wp.WifiNetwork("Off", "otherpass", enabled=False)})
        self.post(name="Mixed", add=["a"])
        self.c.profile_options("Mixed", {"wlans": {a: {"enabled": False}}})
        self.assertFalse(self.c._networks_for_identity("a"))
        c = make_controller(self.path)
        profile = next(p for p in c.profile_list() if p["name"] == "Mixed")
        self.assertEqual(profile["resume_slots"], [a])
        self.assertNotIn("password", profile["wlans"][a])
        c.profile_options("Mixed", {"wlans": {k: {"enabled": True} for k in profile["resume_slots"]}})
        self.assertEqual(c._members("Mixed"), ["a"])
        self.assertEqual(c.profiles.get("Mixed")[a], wp.WifiNetwork("Main", "testpass", vlan=208))
        self.assertFalse(c.profiles.get("Mixed")[b].enabled)

    def test_switch_password_and_dual_band(self):
        profiles = {p["name"]: p for p in self.c.profile_list()}
        self.assertEqual(profiles["default"]["resume_slots"], [])
        self.assertTrue(all(w["needs_password"] for w in profiles["default"]["wlans"].values()))
        with self.assertRaises(ValueError):
            self.c.profile_options("default", {"wlans":{"radio1_wlan1":{"enabled":True}}})
        self.c.save_bands("Both", {band:dict(ssid="Lab",password="testpass") for band in wp.BANDS})
        for value in (False, True):
            self.c.profile_options("Both", {"wlans": {k: {"enabled":value} for k in wp.DEFAULT_SLOTS}})
            item = next(p for p in self.c.profile_list() if p["name"] == "Both")
            self.assertEqual(set(item["resume_slots"]), set() if value else set(wp.DEFAULT_SLOTS))
            self.assertEqual(item["dual_mode"], "unified" if value else None)
        self.assertFalse(any(w.enabled for w in self.c.profiles.get("guest").values()))

    def test_deleted_examples_stay_deleted_on_restart(self):
        path = self.path / "profile-test.json"
        store = wp.ProfileStore(path)
        self.assertTrue(store.delete("iot"))
        reopened = wp.ProfileStore(path)
        self.assertIsNone(reopened.get("iot"))
        self.assertIsNotNone(reopened.get("guest"))
        self.assertIsNotNone(reopened.get("default"))

    def test_band_api_maps_per_ap_and_reloads(self):
        self.c._devices['a']['radio_admin_only'] = True
        self.c._devices['b']['radio_admin_only'] = False
        self.post(name='Staff', add=['a'])
        def write(edits, **flags):
            body = dict(name='Dual', wlans=edits, push=True, **flags)
            return self.app.handle('POST', '/ISAPI/TPAC/V1/profiles', json.dumps(body).encode(), {})[1]
        write({band: dict(ssid='Both', password='testpass', vlan=208) for band in wp.BANDS})
        self.post(name='Dual', add=['a', 'b'])
        a, b = (self.c._device_networks[k] for k in ('a', 'b'))
        self.assertEqual(a['radio1_wlan1'].ssid, 'Staff')
        self.assertEqual(a['radio1_wlan2'], a['radio2_wlan1'])
        self.assertEqual(set(b), set(wp.STANDARD_PAIR))
        self.assertEqual(wp.dual_mode(b), 'unified')
        with self.assertRaises(ApiError):
            write({'5GHz': {'ssid': 'Other'}}, edit_band=True)
        write({'2.4GHz': {'ssid': 'Low'}, '5GHz': {'ssid': 'High'}}, replace=True)
        write({'5GHz': {'ssid': 'New'}}, edit_band=True)
        self.assertEqual(wp.dual_mode(self.c.profiles.get('Dual')), 'split')
        restored = make_controller(self.path)
        for key, low, high in [('a', 'radio1_wlan2', 'radio2_wlan1'), ('b', *wp.STANDARD_PAIR)]:
            bands = restored._networks_for_identity(key)
            self.assertEqual((bands[low].ssid, bands[high].ssid), ('Low', 'New'))
            self.assertTrue(all(bands[i].vlan == 208 and bands[i].password == 'testpass' for i in (low, high)))

    def test_model_on_join_and_previous_slot_pair(self):
        self.c.profiles.save('Lab', {k: wp.WifiNetwork('Same', 'testpass') for k in wp.STANDARD_PAIR})
        self.post(name='Lab', add=['a'])
        self.c._session_event('a', 'ap_model', 'model', dict(model='TL-AP1308GI-PoE', admin_only=True))
        pair = self.c._device_networks['a']
        self.assertEqual(set(pair), {'radio1_wlan2', 'radio2_wlan1'})
        self.assertEqual(wp.dual_mode(pair), 'unified')
        self.assertEqual(set(self.c.profiles.get('Lab')), set(wp.STANDARD_PAIR))
        self.c.profiles.save('Legacy', pair)
        self.c.save_bands('Legacy', {'2.4GHz': {'ssid': 'Low'}, '5GHz': {'ssid': 'High'}})
        self.assertEqual(wp.dual_mode(self.c.profiles.get('Legacy')), 'split')

    def test_merge_requires_consistent_credentials_and_vlan(self):
        current = dict(radio1_wlan2=wp.WifiNetwork('Low', 'secret24', vlan=20),
                       radio2_wlan1=wp.WifiNetwork('High', 'password5', vlan=30))
        self.c.profiles.save('Lab', current)
        edits = {band: dict(ssid='Both') for band in wp.BANDS}
        with self.assertRaisesRegex(ValueError, 'shared password'):
            self.c.save_bands('Lab', edits)
        for edit in edits.values():
            edit.update(password='testpass')
        with self.assertRaisesRegex(ValueError, 'one VLAN'):
            self.c.save_bands('Lab', edits)
        self.assertEqual(self.c.profiles.get('Lab'), current)
        for edit in edits.values():
            edit.update(vlan=0)
        self.c.save_bands('Lab', edits)
        self.assertEqual(wp.dual_mode(self.c.profiles.get('Lab')), 'unified')
        for name in ('Staff', 'default'):
            with self.assertRaises(ValueError):
                self.c.save_bands(name, edits)
        for invalid in ({'5GHz': {'ssid':'X'}}, {'5GHz': {}, 'radio1_wlan2': {}},
                        {b: dict(ssid='X', password='short') for b in wp.BANDS}):
            with self.assertRaises(ValueError):
                self.c.save_bands('Bad', invalid)
        self.assertIsNone(self.c.profiles.get('Bad'))

    def test_vlan_only_updates_members_and_survives_slot_remap(self):
        self.post(name="Staff", add=["a", "b"])
        self.post(name="Guest", add=["a", "c"])
        result = self.app.handle("POST", "/ISAPI/TPAC/V1/profile_vlans", json.dumps(
            dict(name="Guest", vlans={"radio1_wlan2": 208})).encode(), {})[1]
        self.assertEqual(set(result["push"]), {"a", "c"})
        restored = make_controller(self.path)
        for identity in ("a", "b", "c"):
            vlans = {v.ssid: v.vlan for v in restored._networks_for_identity(identity).values()}
            self.assertEqual(vlans.get("Guest"), None if identity == "b" else 208)
            if identity != "c":
                self.assertEqual(vlans["Staff"], 0)

    def test_delta_offline_and_push(self):
        self.post(name='Staff', add=['a', 'c'])
        self.post(name='IoT', add=['b', 'a'])
        response = self.post(name='Guest', add=['a', 'b', 'b'])
        self.assertEqual(response['members'], ['a', 'b'])
        self.assertEqual(response['results'], {'a': 'next_join', 'b': 'next_join'})
        self.assertEqual(self.post(name='Guest', add=['A'])['results'], {})
        self.assertEqual(self.c._device_profile['a'], ['default', 'Staff', 'IoT', 'Guest'])
        self.assertEqual(len(self.c._device_networks['a']), 3)
        saved = self.app.handle("POST", "/ISAPI/TPAC/V1/profiles", json.dumps(
            dict(name="Guest", wlans=dict(radio1_wlan2=dict(ssid='New')), push=True)).encode(), {})[1]
        self.assertEqual(saved['push'], {'a': True, 'b': True})
        for key in ('a', 'b'):
            self.assertIn('New', [w.ssid for w in self.c._device_networks[key].values()])
        self.assertEqual(self.post(name='Guest', add=['c'], remove=['a'])['members'], ['b', 'c'])
        restored = make_controller(self.path)
        self.assertEqual(restored._device_profile['a'], ['default', 'Staff', 'IoT'])
        self.assertEqual(restored._device_profile['b'], ['default', 'IoT', 'Guest'])
        self.assertEqual(restored._device_profile['c'], ['default', 'Staff', 'Guest'])
        self.assertEqual(restored._networks_for_identity('b'), self.c._device_networks['b'])

    def test_capacity_before_any_change(self):
        self.c._devices["c"].update(model="TL-AP1308GI-PoE", hardware="2.0")
        self.c.profiles.save('Full', {s.name: wp.WifiNetwork(s.name, 'testpass') for s in wp.SLOTS if s.radio_id == 1})
        self.post(name='Full', add=['c'])
        self.post(name='Guest', add=['b'])
        with self.assertRaises(ApiError) as ex:
            self.post(name='Guest', add=['a', 'c'], remove=['b'])
        self.assertIn("no free", ex.exception.message)
        self.assertEqual(self.c._members('Guest'), ['b'])
        self.assertNotIn('a', self.c._device_profile)
        self.c.profiles.save('Off', {'radio1_wlan1': wp.WifiNetwork('Off', enabled=False)})
        self.post(name='Off', add=['c'])
        with self.assertRaises(ValueError):
            self.c.save_profile('Off', {'radio1_wlan1': wp.WifiNetwork('Off')}, push=True)
        self.assertFalse(self.c.profiles.get('Off')['radio1_wlan1'].enabled)

    def test_bad_requests_and_duplicate(self):
        for data in [dict(name='default', remove=['a']), dict(name='X', add=['a']),
                     dict(name='Staff', add='a'), dict(name='Staff', add=['a'], remove=['a']),
                     dict(name='Staff', add=['a', 'unknown'])]:
            with self.assertRaises(ApiError):
                self.post(**data)
        self.assertEqual(self.c._device_profile, {})
        self.post(name='Staff', add=['a'])
        self.c.profiles.save('Copy', self.c.profiles.get('Staff'))
        with self.assertRaises(ApiError):
            self.post(name='Copy', add=['a'])
        self.assertTrue(self.c.delete_profile('Staff'))
        self.assertEqual(self.c._device_profile['a'], ['default'])

    def test_live_extension_and_delete(self):
        from tpac import control
        pair = dict(radio1_wlan2=wp.WifiNetwork('Lab24'), radio2_wlan1=wp.WifiNetwork('Lab5'))
        self.c.profiles.save('Lab', pair)
        self.post(name='Lab', add=['a'])
        self.c._session_event('a', 'config_reused', 'Match')
        self.c._session_event('a', 'radio_check', '', control.LEGACY_EXPECTED)
        self.c._devices['a']['radio_admin_only'] = True
        session = self.c._sessions[('192.0.2.1', 1234)] = mock.Mock(updating_pair=False)
        for action in ('add', 'remove'):
            self.post(name='Staff', **{action: ['a']})
            update = session.queue_pair.call_args.args[0]
            self.assertEqual(len(update.messages), 1)
            self.assertEqual(control.wlan_request_slot(update.messages[0]), 'radio1_wlan1')
            update.sent(update.messages[0])
            update.observe(LegacySyncTests.event(37, bytes.fromhex('0106010014')))
            self.assertTrue(update.verified())
            self.c._mark_wlan_confirmed('a', 'radio1_wlan1')
            self.c._session_event('a', 'config_complete', 'OK')
            self.assertEqual(self.c._apply_status_locked('a'), 'confirmed')
        session.close.assert_not_called()
        self.assertEqual(self.c._device_networks['a'], pair)


class ClientAddressTests(unittest.TestCase):
    mac = "02:00:00:00:00:11"
    interfaces = [
        {"up": True, "interface": name, "l3_device": dev,
         "ipv4-address": [{"address": ip, "mask": 24}]}
        for name, dev, ip in (("lan", "br-lan", "192.168.1.1"),
                              ("lan208", "eth2", "192.168.208.1"),
                              ("staff", "br-lan.40", "192.168.40.1"),
                              ("wan", "eth1", "10.0.0.1"))]

    def setUp(self):
        from tpac import client_address
        self.resolver = client_address.ClientAddresses("br-lan")
        self.files = {}
        for name, mocker in (
                ("_interfaces", mock.Mock(return_value=self.interfaces)),
                ("_lines", lambda name: self.files.get(name, []))):
            p = mock.patch.object(client_address, name, mocker)
            p.start()
            self.addCleanup(p.stop)

    def lookup(self, vlan=208, ip=None):
        station = dict(mac=self.mac, vlan=vlan, ip=ip)
        self.resolver.enrich([station])
        return station["ip"], station["ip_source"]

    def test_lease_lookup_scoped_to_native_and_access_vlan(self):
        self.files["/tmp/dhcp.leases"] = [
            f"0 {self.mac.upper()} 192.168.1.11 name *",
            f"4102444800 {self.mac} 192.168.208.80 name *",
            f"0 {self.mac} 10.0.0.22 name *"]
        self.assertEqual(self.lookup(0), ("192.168.1.11", "dhcp"))
        self.assertEqual(self.lookup(208, "192.168.1.11"), ("192.168.208.80", "dhcp"))
        self.assertEqual(self.lookup(208, "192.168.208.82"), ("192.168.208.82", "ap"))
        self.assertEqual(self.lookup(209), (None, None))
        self.assertEqual(self.lookup(209, "172.16.9.50"), ("172.16.9.50", "ap"))

    def test_bad_expired_or_ambiguous_data(self):
        leases = self.files["/tmp/dhcp.leases"] = [
            "", "duid 00:01", f"1 {self.mac} 192.168.208.23 * *",
            f"0 {self.mac} not-an-ip * *", f"0 {self.mac} 192.168.208.1 * *"]
        self.assertEqual(self.lookup(ip="0.0.0.0"), (None, None))
        leases.extend(f"0 {self.mac} 192.168.208.{i} * *" for i in (32, 33))
        self.assertEqual(self.lookup(), (None, None))
        self.files["/proc/net/arp"] = [f"192.168.208.32 0x1 0x2 {self.mac} * eth2"]
        self.assertEqual(self.lookup(), ("192.168.208.32", "dhcp"))

    def test_arp_requires_complete_entry_on_right_device(self):
        arp = self.files["/proc/net/arp"] = [
            f"192.168.40.12 0x1 0x0 {self.mac} * br-lan.40",
            f"192.168.40.13 0x1 0x2 {self.mac} * eth1",
            f"192.168.1.110 0x1 0x2 {self.mac} * eth2"]
        self.assertEqual(self.lookup(40), (None, None))
        self.assertEqual(self.lookup(208), (None, None))
        arp.append(f"192.168.40.14 0x1 0x2 {self.mac} * br-lan.40")
        self.assertEqual(self.lookup(40), ("192.168.40.14", "arp"))

    def test_station_snapshot_updates_without_reassociation_or_persisting_lease(self):
        with tempfile.TemporaryDirectory() as tmp:
            c = make_controller(Path(tmp))
            c._client_addresses = self.resolver
            c._devices["ap"] = dict(identity="ap", base_mac="ap")
            c._device_networks["ap"] = {"radio1_wlan3": wp.WifiNetwork("Lab", vlan=208)}
            c._stations.apply("ap", [dict(op="assoc", mac=self.mac, radio=1, wlan=3, rssi=-53)])
            api = IsapiApp(c, state_dir=Path(tmp))
            self.assertIsNone(api._clients()[0]["ip"])
            self.files["/tmp/dhcp.leases"] = [f"0 {self.mac} 192.168.208.77 * *"]
            row, = api._clients()
            self.assertEqual((row["vlan"], row["ip"], row["ip_source"]), (208, "192.168.208.77", "dhcp"))
            self.assertIsNone(c._stations.snapshot("ap")[0]["ip"])
            self.files.clear()
            self.assertIsNone(api._clients()[0]["ip"])


class VlanTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.c = make_controller(self.path)

    def test_four_ports_on_wire(self):
        msg = cc.port_vlan_message(166, [1, 108, 4094, 0])
        self.assertEqual(msg[11:13], bytes([7, 166]))
        self.assertEqual(cc.elements(msg), [(37, bytes.fromhex("00000000 0000 0043 0008 0001 006c 0ffe 0000"))])
        self.assertEqual(cc.port_vlan_message(167, [0]*4)[-8:], bytes(8))
        for bad in (None, {}, [0]*3, [0]*5, [True]*4, [4095]*4, [-1]*4, [1.5]*4, ["1"]*4):
            with self.assertRaises(ValueError):
                cc.port_vlan_message(1, bad)

    def test_ports_restore_in_configure_response_only_after_opt_in(self):
        from tpac import control
        request = cc.build(cc.CONFIG_STATUS_REQUEST, 103, b"")
        template = control.response_for(request, legacy=True)
        self.assertEqual(template, cc.retag(cc.CONFIG_STATUS_RESPONSE_TEMPLATE, 103))
        self.assertEqual(control.response_for(request, port_vlans=[208, 0, 0, 0]), template)
        c = self.c
        c._adopted.add("a")
        c._devices["a"] = dict(model="TL-AP1308GI-PoE", hardware="2.0", firmware="1.0.2 Build 20180831")
        self.assertIsNone(c._ports_for_join("a"))
        for ports in ([208, 0, 0, 0], [0]*4):
            c._port_vlans["a"] = ports
            reply = control.response_for(request, legacy=True, port_vlans=c._ports_for_join("a"))
            self.assertTrue(control.is_well_formed(reply))
            self.assertEqual(reply[12], 103)
            self.assertEqual(cc.elements(reply), cc.elements(template) + cc.elements(cc.port_vlan_message(0, ports)))
        c._devices["a"]["hardware"] = "1.0"
        self.assertIsNone(c._ports_for_join("a"))

    def test_profile_patch_and_persistence(self):
        a, b = "radio1_wlan1", "radio2_wlan2"
        self.c.profiles.save("Lab", {k: wp.WifiNetwork("Lab", "passwordtest") for k in (a, b)})
        for bad in ({a: False}, {a: -1}, {a: 4095}, {"bad": 1}, {a: 1, b: 2}, {}, []):
            with self.assertRaises(ValueError):
                self.c.set_profile_vlans("Lab", bad)
        self.c.set_profile_vlans("Lab", {a: 3208})
        self.c.set_profile_vlans("default", {"radio1_wlan1": 77})
        ctrl = make_controller(self.path)
        self.assertEqual(ctrl.profiles.get("default")["radio1_wlan1"].vlan, 77)
        for k in (a, b):
            wlan = ctrl.profiles.get("Lab")[k]
            self.assertEqual(wlan.password, "passwordtest")
            self.assertEqual(wp.decode(wp.encode(wp.SLOT_BY_NAME[k], 1, wlan)).vlan, 3208)
        self.assertEqual(ctrl.export_profiles()["profiles"]["Lab"]["Lab"]["vlan"], 3208)

    def test_local_interfaces(self):
        from tpac.isapi import vlan_devices
        f = self.path / "vlans"
        self.assertEqual(vlan_devices(f), [])
        f.write_text("VLAN Dev name | VLAN ID | Interface\n br-lan.208 | 208 | br-lan\n")
        self.assertEqual(vlan_devices(f), [{"device": "br-lan.208", "vid": 208, "parent": "br-lan"}])

    def test_online_ports(self):
        from tpac import tls
        c, identity, remote = self.c, "a", ("192.0.2.1", 5432)
        key = mock.Mock()
        key.read_bytes.return_value = b"test"
        with mock.patch.dict(sys.modules, {"tpac.dtls": mock.Mock()}):
            s = tls.DtlsSession(remote, key, key, mock.Mock(),
                                networks_for=lambda: {"radio1_wlan2": wp.WifiNetwork("Lab24"),
                                                      "radio2_wlan1": wp.WifiNetwork("Lab5")},
                                on_event=lambda *args: c._session_event(identity, *args))
        s._send_control = mock.Mock()
        s.established = s._legacy_radio = True
        s._config.use_legacy_radio()
        s._sync = s._config.sync
        s._config.reuse()
        c._sessions[remote] = s
        c._devices[identity] = dict(model="TL-AP1308GI-PoE", hardware="2.0", firmware="other",
                                    source_ip=remote[0], radio_admin_only=True)
        c._adopted.add(identity)
        c._apply_status[identity] = dict(slots={}, pending_slots=set(), country_pending=False)
        with self.assertRaisesRegex(ValueError, "unsupported"):
            c.set_port_vlans(identity, [0]*4)
        c._devices[identity]["firmware"] = "1.0.2 Build 20180831 Rel.15"
        for result in (0, 2, None, "timeout"):
            values = [108, 9, 0, 0] if result == 0 else [0]*4
            tx = c.set_port_vlans(identity, values)["transaction"]
            s.tick()
            s._send_control.assert_called_with(cc.port_vlan_message(tx, values))
            with self.assertRaises(ValueError):
                c.set_port_vlans(identity, values)
            s._answer_control(cc.build(8, tx-1, wp._tlv(33, bytes(4))))
            self.assertEqual(c._port_status[identity], "pending")
            if result == "timeout":
                s._awaiting_tries = tls.CONFIG_RETRIES
                with mock.patch("time.monotonic", return_value=s._awaiting_at + 10):
                    s.tick()
                self.assertEqual(c._port_status[identity], "timed_out")
            else:
                data = b"" if result is None else wp._tlv(33, result.to_bytes(4, "big"))
                s._answer_control(cc.build(8, tx, data))
                self.assertEqual(c._port_status[identity], "confirmed" if result == 0 else "failed")
            self.assertEqual(c._apply_status_locked(identity), "confirmed")
            self.assertEqual(make_controller(self.path)._port_vlans[identity], [108, 9, 0, 0])
            self.assertTrue(s.can_update_pair())
        s._sync = None
        self.assertFalse(s.can_update_pair())
        self.assertTrue(s.queue_ports(cc.port_vlan_message(178, [0]*4)))


class LegacySyncTests(unittest.TestCase):
    def setUp(self):
        from tpac import control
        self.pair = {"radio1_wlan2": wp.WifiNetwork("Test24", "password24"),
                     "radio2_wlan1": wp.WifiNetwork("Test5", "password5")}
        self.seq = control.ConfigSequence(networks=self.pair)
        self.seq.use_legacy_radio()
        self.sync = self.seq.sync
        self.inventory = bytes.fromhex("0000000100000002") + b"\x01Test24".ljust(33, b"\0") + b"\x02Test5".ljust(33, b"\0")
        self.switch = self.event(64, bytes.fromhex("00000001"), 12)

    @staticmethod
    def event(kind, value, seq=11):
        payload = cc.VENDOR_ID + bytes(2) + kind.to_bytes(2, "big") + len(value).to_bytes(2, "big") + value
        return cc.build(5 if kind == 30 else 9, seq, wp._tlv(37, payload))

    def test_versioned_pair(self):
        from tpac import control
        def version():
            seq = control.ConfigSequence(networks=self.pair)
            seq.use_legacy_radio()
            return seq.sync.tag
        self.assertEqual(version(), self.sync.tag)
        self.assertEqual(len(version()), 16)
        self.pair["radio2_wlan1"] = wp.WifiNetwork("Test5", "newpassword")
        self.assertNotEqual(version(), self.sync.tag)
        self.assertIsNone(control.ConfigSequence(networks=self.pair).sync)
        del self.pair["radio2_wlan1"]
        seq = control.ConfigSequence(networks=self.pair)
        seq.use_legacy_radio()
        self.assertIsNone(seq.sync)

    def test_match_needs_inventory_and_tag(self):
        from tpac import control
        for data, tag, expected in [
            (self.inventory, self.sync.tag, 3),
            (self.inventory[:-1], self.sync.tag, 4),
            (self.inventory.replace(b"Test5", b"Other"), self.sync.tag, 4),
            (self.inventory, bytes(16), 4),
            (self.inventory, self.sync.tag[:-1], 4),
        ]:
            seq = control.ConfigSequence(networks=self.pair)
            seq.use_legacy_radio()
            sync = seq.sync
            sync.inventory(self.event(30, data))
            self.assertIsNone(sync.reply(self.event(37, bytes(5))))
            self.assertIsNone(sync.reply(self.event(64, bytes(4))))
            self.assertEqual(sync.reply(self.event(65, tag)), cc.retag(cc.WTP_EVENT_RESPONSE_SHORT, 11))
            reply = sync.reply(self.switch)
            self.assertEqual(reply[12], 12)
            self.assertEqual(cc.elements(reply), [
                (37, bytes.fromhex("00000000000000400004") + expected.to_bytes(4, "big")),
                (33, bytes(4))])
            self.assertEqual(sync.reply(self.switch), reply)
            self.assertEqual(sync.reply(cc.retag(self.switch, 13)), cc.retag(cc.WTP_EVENT_RESPONSE_SHORT, 13))

    def test_tag_after_both_reports_only(self):
        from tpac import tls, control
        messages = list(iter(self.seq.next, None))
        self.assertNotIn(44, [m[12] for m in messages])
        self.assertEqual([control.wlan_request_slot(m) for m in messages if control.wlan_request_slot(m)],
                         ["radio1_wlan2", "radio2_wlan1"])
        for mode, rejected, commit in [(7, False, False), (9, True, False), (9, False, True)]:
            session = object.__new__(tls.DtlsSession)
            session._sync = self.sync
            session.radio = tls.radio.Readings()
            self.sync.reply(self.switch)
            session._wlan_rejected = rejected
            session.remote = ("192.0.2.1", 5246)
            session._on_event, session._send_config = mock.Mock(), mock.Mock()
            session._radio_reports = {1: (6, 1)}
            session._finish_pair()
            session._send_config.assert_not_called()
            session._radio_reports[2] = (mode, 36)
            session._finish_pair()
            self.assertEqual(session._send_config.called, commit)
            if commit:
                session._on_event.assert_not_called()
                self.assertEqual(cc.elements(session._send_config.call_args.args[0]),
                                 [(37, bytes.fromhex("00000000000000410010") + self.sync.tag)])

    def test_session_handshake_is_idempotent(self):
        from tpac import tls
        for match in (True, False):
            key = mock.Mock()
            key.read_bytes.return_value = b"test"
            event = mock.Mock()
            with mock.patch.dict(sys.modules, {"tpac.dtls": mock.Mock()}):
                s = tls.DtlsSession(("192.0.2.1", 1234), key, key, mock.Mock(),
                                    networks_for=lambda: self.pair, on_event=event,
                                    hardware="2.0", firmware="1.0.2 Build 20180831")
            s._send_control = mock.Mock()
            join = cc.build(3, 2, wp._tlv(38, b"TL-AP1308GI-PoE"))
            s._answer_control(join)
            s._answer_control(join)
            self.assertEqual(s._sync.tag, self.sync.tag)
            s._answer_control(self.event(30, self.inventory))
            s._answer_control(self.event(37, bytes.fromhex("0106010014")))
            s._answer_control(self.event(65, self.sync.tag if match else bytes(16)))
            self.assertFalse(s._config.started)
            event.reset_mock()
            s._answer_control(self.switch)
            s._answer_control(self.switch)
            self.assertTrue(s._config.started)
            self.assertEqual(s._config.sent, 0 if match else 1)
            self.assertEqual(event.call_count, 1)
            self.assertEqual(event.call_args.args[0], "config_reused" if match else "joined")
            if match:
                s._answer_control(self.event(37, bytes.fromhex("0209240014"), 13))
                self.assertEqual(event.call_count, 1)
                s._answer_control(self.event(37, bytes.fromhex("0106010014"), 14))
                self.assertEqual(event.call_args.args[0], "radio_check")
                self.assertIsNone(s._awaiting)

    def test_reuse_waits_for_telemetry(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctrl = make_controller(Path(tmp))
            key = "ap"
            ctrl._adopted.add(key)
            ctrl._device_networks[key] = self.pair
            ctrl._session_event(key, "config_reused", "Match")
            self.assertEqual(ctrl._apply_status_locked(key), "pending")
            ctrl._session_event(key, "radio_check", "", {1: (6, 1), 2: (9, 36)})
            self.assertEqual(ctrl._apply_status_locked(key), "confirmed")
            self.assertEqual([v["state"] for v in ctrl._apply_status[key]["slots"].values()], ["unchanged"]*2)


    def test_edit_only_one_band(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = wp.ProfileStore(Path(tmp) / "profiles.json")
            store.save("Lab", self.pair)
            store.edit_band("Lab", {"radio1_wlan2": wp.network_from_json({"ssid": "Guest"})})
            self.assertEqual(store.get("Lab")["radio1_wlan2"].password, "password24")
            self.assertEqual(store.get("Lab")["radio2_wlan1"], self.pair["radio2_wlan1"])
            for ssid, password in [("Test5", ""), ("Guest", "short")]:
                with self.assertRaises(ValueError):
                    store.edit_band("Lab", {"radio1_wlan2": wp.WifiNetwork(ssid, password)})
            with self.assertRaises(ValueError):
                store.edit_band("Unknown", self.pair)

    def test_live_pair_preserves_session_and_retries_only_missing_add(self):
        from tpac import control
        with tempfile.TemporaryDirectory() as tmp:
            ctrl = make_controller(Path(tmp))
            key, remote = "ap", ("192.0.2.1", 1234)
            ctrl._adopted.add(key)
            ctrl._devices[key] = {"source_ip": remote[0], "radio_admin_only": True}
            peer = ctrl._sessions[remote] = mock.Mock(updating_pair=False)
            ctrl._device_networks[key] = self.pair
            ctrl.profiles.save("Lab", self.pair)
            ctrl.assign_profiles(key, ["Lab"])
            peer.queue_pair.assert_not_called()
            first, second = control.LEGACY_PAIR
            ctrl.profiles.edit_band("Lab", {first: wp.WifiNetwork("Changed")})
            ctrl.assign_profiles(key, ["Lab"])
            sent = peer.queue_pair.call_args.args[0].messages
            self.assertEqual([control.wlan_request_slot(m) for m in sent], [first, first])
            ctrl.profiles.edit_band("Lab", {second: wp.WifiNetwork("Other")})
            with self.assertRaisesRegex(ValueError, "busy"):
                ctrl.assign_profiles(key, ["Lab"])
            self.assertEqual(ctrl._device_networks[key][second].ssid, "Test5")
            ctrl.profiles.edit_band("Lab", {second: wp.WifiNetwork("Test5")})
            ctrl._mark_wlan_confirmed(key, first)
            ctrl._mark_wlan_failed(key, first, 3)
            ctrl.assign_profiles(key, ["Lab"])
            retry = peer.queue_pair.call_args.args[0].messages
            self.assertEqual(len(retry), 1)
            self.assertEqual(next(iter(cc.elements(retry[0])))[0], 1024)
            ctrl._mark_wlan_confirmed(key, first)
            self.assertEqual(ctrl._apply_status_locked(key), "pending")
            ctrl._session_event(key, "config_failed", "Configuration rejected")
            ctrl.assign_profiles(key, ["Lab"])
            self.assertEqual(ctrl._apply_status_locked(key), "pending")
            peer.close.assert_not_called()
            peer.queue_push.assert_not_called()

    def test_live_pair_acks_reports_and_tag(self):
        from tpac import control, tls
        def ack(tx, slot=None):
            payload = wp._tlv(33, bytes(4))
            if slot:
                payload += wp._tlv(37, cc.VENDOR_ID + bytes.fromhex("0000001f0006") + slot + bytes(4))
            msg = bytearray(cc.build(cc.WLAN_CONFIG_RESPONSE, tx, payload))
            msg[9:11] = cc.VENDOR_MARKER
            return bytes(msg)

        old = dict(self.pair, radio1_wlan2=wp.WifiNetwork("Before"))
        changes = control.live_changes(old, self.pair, iter(range(160, 165)), legacy_pair=True)
        modern = control.live_changes(old, self.pair, iter(range(160, 165)))
        self.assertEqual(len(modern[0][2]), 4)
        self.assertEqual(len(changes[0][2]), 2)
        for result in (0, 2):
            key, event = mock.Mock(), mock.Mock()
            key.read_bytes.return_value = b"test"
            with mock.patch.dict(sys.modules, {"tpac.dtls": mock.Mock()}):
                s = tls.DtlsSession(("192.0.2.1", 1234), key, key, mock.Mock(),
                                    networks_for=lambda: old, on_event=event)
            s._send_control = mock.Mock()
            s.established = s._legacy_radio = True
            s._config.use_legacy_radio()
            s._sync = s._config.sync
            s._config.reuse()
            update = control.LegacyUpdate(changes, self.pair, None, None, 162)
            self.assertTrue(s.can_update_pair())
            s.queue_pair(update)
            s._drain_push()
            self.assertFalse(s.can_update_pair())
            report = self.event(37, bytes.fromhex("0106010014"))
            s._answer_control(report)
            s._answer_control(ack(160))
            s._answer_control(ack(160))
            s._answer_control(ack(161, bytes([2, 1])))
            self.assertEqual(s._awaiting[12], 161)
            s._answer_control(ack(161, bytes([1, 2])))
            s._answer_control(self.event(37, bytes.fromhex("0209240014")))
            s._drain_push()
            self.assertIsNone(s._awaiting)
            s._answer_control(report)
            s._drain_push()
            self.assertEqual(s._awaiting, self.sync.commit(162))
            event.assert_not_called()
            s._answer_control(cc.build(cc.CONFIG_UPDATE_RESPONSE, 162, wp._tlv(33, result.to_bytes(4, "big"))))
            self.assertEqual(event.call_args.args[0], "config_failed" if result else "config_complete")
            self.assertTrue(s.can_update_pair())


class RadioCompatibilityTests(unittest.TestCase):
    def test_legacy_radio_fields_and_single_enable(self):
        from tpac import control
        template = list(cc.CONFIG_UPDATE_SEQUENCE)
        messages = control._build_sequence({"radio1_wlan1": wp.WifiNetwork(ssid="Test")})
        compact = {m[12]: m for m in control.legacy_radio_sequence(messages)}
        for tx, radio, channel in ((13,1,1), (14,2,36)):
            packet = compact[tx]
            self.assertTrue(control.is_well_formed(packet))
            fields = dict(cc.elements(packet))
            self.assertEqual(fields[31], bytes([radio,1]))
            self.assertEqual(len(fields[1028]), 19)
            self.assertEqual(fields[1028][:3], bytes([radio,0,channel]))
            self.assertEqual(fields[1041], bytes([radio,0,0,20]))
            vendor = {int.from_bytes(v[6:8], "big"): v[10:] for k, v in cc.elements(packet) if k == 37}
            self.assertEqual(len(vendor[8]), 20)
            self.assertEqual(vendor[8][:3], bytes([1, 6, 0] if radio == 1 else [2, 9, 3]))
            self.assertEqual(len(vendor[10]), 55)
            self.assertEqual(43 in vendor, radio == 2)
        self.assertTrue(set(compact).isdisjoint({20, 21, 22, 23}))
        self.assertEqual(control.wlan_request_slot(compact[27]), "radio1_wlan1")
        self.assertEqual(cc.CONFIG_UPDATE_SEQUENCE, template)
        self.assertEqual(len(messages[12]), 231)

    def test_no_temporary_wlan_even_during_join(self):
        from tpac import control
        pair = {"radio1_wlan2": wp.WifiNetwork("Test24", "password24"),
                "radio2_wlan1": wp.WifiNetwork("Test5", "password5")}
        seq = control.ConfigSequence(networks=pair)
        seq.use_legacy_radio()
        current = seq.start()
        commands = []
        while current:
            slot = control.wlan_request_slot(current)
            if slot:
                fields = dict(cc.elements(current))
                self.assertNotIn(1027, fields)
                self.assertEqual(fields[1024][18], 1)
                self.assertEqual(fields[1024][19:].decode(), pair[slot].ssid)
                commands.append(slot)
            current = seq.advance(current[12])
        self.assertCountEqual(commands, pair.keys())

    def test_legacy_reboot_keeps_settings(self):
        self.assertEqual(list(cc.elements(cc.reset_request(99))), [])
        msg = cc.reset_request(99, reboot_device=True)
        self.assertEqual(msg[12], 99)
        self.assertEqual(cc.message_type(msg), cc.RESET_REQUEST)
        self.assertEqual(list(cc.elements(msg)), [(37, bytes.fromhex("0000000000000023000400000001"))])
        self.assertNotEqual(msg, cc.factory_reset_request(99))

    def test_pair_waits_for_both_reports(self):
        from tpac import tls
        session = object.__new__(tls.DtlsSession)
        session._on_event = mock.Mock()
        session.remote = ("192.0.2.1", 5246)
        session._verify_pair = session._wait_radios = True
        session._sync = None
        session._radio_reports = {1: (6, 1)}
        session._finish_pair()
        session._on_event.assert_not_called()
        self.assertTrue(session._wait_radios)
        session._radio_reports[2] = (9, 36)
        session._finish_pair()
        self.assertFalse(session._wait_radios)
        self.assertFalse(session._verify_pair)
        session._on_event.assert_called_once_with("radio_check", "Radio status reported",
                                                  {1: (6, 1), 2: (9, 36)})

    def test_radio_mismatch_fails_without_reboot(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctrl = make_controller(Path(tmp))
            key, remote = "test-ap", ("192.0.2.1", 9999)
            ctrl._adopted.add(key)
            ctrl._devices[key] = {"source_ip": remote[0]}
            session = ctrl._sessions[remote] = mock.Mock()
            ctrl._device_networks[key] = {"radio1_wlan2": wp.WifiNetwork("Test24"),
                                          "radio2_wlan1": wp.WifiNetwork("Test5")}
            def join(mode):
                ctrl._session_event(key, "joined", "Joined")
                for slot in ctrl._device_networks[key]:
                    ctrl._mark_wlan_confirmed(key, slot)
                ctrl._session_event(key, "radio_check", "", {1: (6, 1), 2: (mode, 36)})
                return ctrl._apply_status_locked(key)
            self.assertEqual(join(7), "failed")
            session.reboot.assert_not_called()
            self.assertEqual(join(9), "confirmed")
            self.assertEqual(join(6), "failed")
            ctrl._upgrades[key] = {"phase": "uploading"}
            self.assertEqual(join(7), "failed")
            session.reboot.assert_not_called()

    def test_legacy_assoc_context(self):
        from tpac import control
        def request(length):
            data = bytes.fromhex("0201020304050607ffffffbc") + length.to_bytes(4, "big") + bytes(range(147))
            vendor = bytes.fromhex("1234567800000002") + len(data).to_bytes(2, "big") + data
            return cc.build(9, 67, wp._tlv(37, vendor))
        msg = request(147)
        reply = control.response_for(msg, legacy=True)
        self.assertTrue(control.is_well_formed(reply))
        self.assertEqual(reply[11:13], bytes([10,67]))
        self.assertEqual(list(cc.vendor_payloads(reply)), [(4, msg[30:38]+bytes(4)+msg[42:])])
        self.assertIsNone(control.response_for(request(148), legacy=True))
        self.assertEqual(control.response_for(msg), control.assoc_response(67, 2, 1, msg[32:38]))

    def test_legacy_presence_waits_for_station_report(self):
        from tpac import stations
        gate = stations.LegacyAssociations()
        event = {"op": "assoc", "mac": "02:03:04:05:06:07"}
        def report(mac):
            data = bytes(41) + bytes.fromhex(mac) + bytes(54)
            return cc.build(9, 11, wp._tlv(37, bytes.fromhex("12345678000000490065") + data))
        msg = report("020304050607")
        other = report("020304050608")
        self.assertFalse(gate.confirmed(other, [event], 0))
        self.assertEqual(gate.confirmed(msg, [], 1), [event])
        self.assertFalse(gate.confirmed(msg, [], 2))
        gate.confirmed(other, [event], 3)
        self.assertFalse(gate.confirmed(msg, [], 20))
        gate.confirmed(other, [event], 21)
        gate.confirmed(other, [dict(event, op="disassoc")], 22)
        self.assertFalse(gate.confirmed(msg, [], 23))

    def test_legacy_psk_initial_and_live(self):
        from tpac import control
        network = wp.WifiNetwork(ssid="Test", password="test-only-123", auth="wpa2", cipher="aes")
        seq = control.ConfigSequence(networks={"radio1_wlan1": network})
        seq.use_legacy_radio()
        initial = next(m for m in iter(seq.next, None) if control.wlan_request_slot(m))
        modern = wp.encode(wp.SLOTS[0], initial[12], network)
        expected = modern.replace(bytes.fromhex("1234567800630063"), bytes.fromhex("1234567800090009"), 1)
        self.assertNotEqual(expected, modern)
        self.assertEqual(initial, expected)
        delete = wp.encode_delete(wp.SLOTS[0], 55)
        seq.abort()
        seq.extend([delete, modern])
        self.assertEqual(seq.next(), delete)
        self.assertEqual(seq.next(), expected)
        other = control.ConfigSequence()
        other.abort()
        other.extend([modern])
        self.assertEqual(other.next(), modern)

    def test_duplicate_and_unrelated_ack(self):
        from tpac import control
        ack = cc.build(8, 13, bytes.fromhex("0021000400000000"))
        self.assertTrue(control.matches_request(cc.CONFIG_UPDATE_SEQUENCE[12], ack))
        self.assertFalse(control.matches_request(cc.CONFIG_UPDATE_SEQUENCE[13], ack))
        self.assertFalse(control.matches_request(None, ack))
        wlan = wp.encode(wp.SLOTS[0], 13, wp.WifiNetwork(ssid="Test"))
        self.assertFalse(control.matches_request(wlan, ack))
        response = ack[:8] + bytes.fromhex("0033dd02") + ack[12:]
        self.assertTrue(control.matches_request(wlan, response))
        self.assertFalse(control.matches_request(wlan, response[:-1]))


class SuiteNegotiationTests(unittest.TestCase):
    def test_client_offers(self):
        from tpac.suites import select_suite
        hello = bytes(34) + b"\x02id\x01x"
        for suites, expected in [("002f000a", 0x2f), ("002f0035", 0x35), ("0035", 0x35)]:
            data = bytes.fromhex(suites)
            self.assertEqual(select_suite(hello + bytes([0, len(data)]) + data + b"\x01\x00"), expected)
        for bad in ("0002000a0100", "0001000100", "00040035", ""):
            with self.assertRaises(ValueError):
                select_suite(hello + bytes.fromhex(bad))


class RpcdBodyExpansionTests(unittest.TestCase):
    def test_rpcd_stdin(self):
        script = ROOT / "luci-app-tpac/root/usr/libexec/rpcd/tpac"
        source = script.read_text()
        helper = source[source.index("read_input()"):source.index("http_call()")]
        for body in ('{"identity":"aa:bb"}', '{"name":"a b"}\n', '', '{\n"since": 1\n}'):
            result = subprocess.check_output(["sh", "-c", helper + "read_input"], input=body.encode())
            self.assertEqual(json.loads(result), json.loads(body or "{}"))

    def test_read_input_helper_does_not_append_brace(self):
        script = ROOT / "luci-app-tpac" / "root" / "usr" / "libexec" / "rpcd" / "tpac"
        text = script.read_text()
        self.assertNotIn('"${input:-{}}"', text)
        self.assertIn("read_input()", text)
        self.assertIn("curl -sS", text)


class AclTests(unittest.TestCase):
    def test_read_acl_is_not_wildcard(self):
        acl = json.loads(
            (ROOT / "luci-app-tpac" / "root" / "usr" / "share" / "rpcd" / "acl.d" / "luci-app-tpac.json").read_text()
        )
        read_methods = acl["luci-app-tpac"]["read"]["ubus"]["tpac"]
        write_methods = acl["luci-app-tpac"]["write"]["ubus"]["tpac"]
        self.assertNotIn("*", read_methods)
        self.assertNotIn("ap_alias", read_methods)
        self.assertIn("ap_alias", write_methods)
        self.assertNotIn("factory_reset", read_methods)
        self.assertIn("factory_reset", write_methods)
        self.assertIn("status", read_methods)


class DhcpScriptTests(unittest.TestCase):
    def setUp(self):
        self.legacy = ds.desired("network", ["lan"], "192.168.1.1", "Vendor Name")
        self.tagged = ds.desired("tag", ["lan"], "192.168.1.1", "TP-LINK")
        self.base = {"lan": [*self.legacy.values(), "6,192.168.1.2"]}
        self.rules = {"lan": [v for (s, k), v in self.tagged.items() if s == "lan"]}

    def test_default_and_tagged_migration(self):
        self.assertIn("option dhcp_scope 'network'", (ROOT / "tpac/files/etc/config/tpac").read_text())
        ops, owned = ds.plan(self.legacy, self.tagged, self.base, {}, {})
        self.assertEqual(owned, self.tagged)
        self.assertEqual(sum(op == "set" for op, arg in ops), 9)
        self.assertEqual(sum(op == "del_list" for op, arg in ops), 2)
        self.assertEqual([arg.split("=")[1] for op, arg in ops if op == "add_list"],
                         [ds.TAGS + "138,192.168.1.1", ds.TAGS + "60,TP-LINK"])
        self.assertEqual(ds.plan(owned, owned, self.rules, {}, ds.MATCHES), ([], owned))
        undo, owned = ds.plan(owned, self.legacy, self.rules, {}, ds.MATCHES)
        self.assertEqual(owned, self.legacy)
        self.assertEqual(sum(op == "delete" for op, arg in undo), 3)
        self.assertIn(("add_list", "dhcp.lan.dhcp_option=60,Vendor Name"), undo)

    def test_cleanup_and_preexisting_options(self):
        ops, owned = ds.plan({}, self.legacy, {"lan": ["60,Vendor Name"]}, {}, {})
        self.assertEqual(owned, {("lan", "138"): "138,192.168.1.1"})
        self.assertEqual(ds.plan(owned, {}, self.base, {}, {}),
                         ([("del_list", "dhcp.lan.dhcp_option=138,192.168.1.1")], {}))
        ops, owned = ds.plan(self.tagged, {}, self.rules, {}, ds.MATCHES)
        self.assertEqual(len(ops), 5)
        self.assertFalse(owned)

    def test_multiple_networks_and_move(self):
        target = ds.desired("tag", ["lan208", "guest"], "192.168.1.1", "TP-LINK")
        current = {**self.rules, "lan208": [], "guest": ["6,192.168.1.1"]}
        ops, owned = ds.plan(self.tagged, target, current, {}, ds.MATCHES)
        self.assertEqual(owned, target)
        self.assertEqual([op for op, arg in ops].count("add_list"), 4)
        self.assertEqual([op for op, arg in ops].count("del_list"), 2)

    def test_collisions(self):
        with self.assertRaisesRegex(ValueError, "foreign"):
            ds.plan({}, self.legacy, {"lan": ["138,192.168.1.2"]}, {}, {})
        for value in ("60,TP-LINK", "138,192.168.1.1", "tag:test,138,192.168.1.2", "option:capwap-ac,1.1.1.1"):
            for current, forced, extra in [([value], [], []), ([], [value], []), ([], [], [value])]:
                with self.assertRaisesRegex(ValueError, "Conflicting"):
                    ds.plan({}, self.tagged, {"lan": current}, {"lan": forced}, {}, extra)
        with self.assertRaisesRegex(ValueError, "already in use"):
            ds.plan({}, self.tagged, {"lan": []}, {}, ds.MATCHES)
        with self.assertRaisesRegex(ValueError, "already in use"):
            ds.plan(self.tagged, {}, self.rules, {}, {"tpac_vendor": "other"})

    def test_state_roundtrip_and_invalid_input(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(ds, "STATE", Path(tmp)), \
                mock.patch.object(ds, "OWNED", Path(tmp) / "managed"):
            for state in (self.legacy, self.tagged, {}):
                ds.write_owned(state)
                self.assertEqual(ds.read_owned(), state)
            ds.OWNED.write_text("@match|lan|other\n")
            with self.assertRaises(ValueError):
                ds.read_owned()
        for scope, ip, vendor in (("all", "1.1.1.1", "ok"), ("network", "::1", "ok"),
                                  ("network", "1.2.3.4", "bad,value")):
            with self.assertRaises(ValueError):
                ds.desired(scope, ["lan"], ip, vendor)

    def test_uci_list_and_private_staging(self):
        with mock.patch.object(ds.subprocess, "run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, "60,Vendor Name\n138,192.168.1.1\n")
            self.assertEqual(ds.get("dhcp.lan.dhcp_option").splitlines(), ["60,Vendor Name", "138,192.168.1.1"])
            self.assertIn("\n", run.call_args.args[0])
            ds.uci("commit", "dhcp", stage="/tmp/staging")
            self.assertIn("-t", run.call_args.args[0])
            self.assertNotIn("-P", run.call_args.args[0])


class TpacdAuthGateTests(unittest.TestCase):
    def test_non_loopback_requires_token_mentioned(self):
        source = (ROOT / "tpac" / "files" / "usr" / "sbin" / "tpacd").read_text()
        self.assertIn("requires a non-empty tpac.main.isapi_token", source)


class StateShapeTests(unittest.TestCase):
    def test_bad_state_shape_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            (state / "tpac-state.json").write_text("[]\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                make_controller(state)


if __name__ == "__main__":
    unittest.main()
