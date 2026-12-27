#!/usr/bin/env python3
"""End-to-end scheduled transactions on the same simulator as manual trials."""
import copy
import ipaddress
from pathlib import Path
import struct
import sys
import time
import unittest
from unittest.mock import patch

import test_operations
import test_radio
from test_regressions import make_controller
from tpac import capwap_control as cc, control, radio, rf_reports as rf, rf_guard, rrm, stations, tuning, wifi_profile as wp

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"tools"/"rf-probe"))
import probe


def packet(code, body, twice=False):
    elem = wp._tlv(37, cc.VENDOR_ID + struct.pack(">HHH", 0, code, len(body)) + body)
    return cc.build(cc.WTP_EVENT_REQUEST, 5, elem*2 if twice else elem)


class Reports(unittest.TestCase):
    def setUp(self):
        self.monitor = rf.Monitor()
        self.current = {1: dict(channel=6), 2: dict(channel=36)}

    def check(self, code, data):
        self.assertTrue(rf.decode(packet(code, data), self.current))
        for message in (packet(code, data, True), packet(code, data)[:-1], packet(code, data+b"\0"),
                        packet(code, data[:-1]), packet(code, b""), packet(code, data)+b"\0"):
            self.assertFalse(rf.decode(message, self.current))
        self.monitor.observe(packet(code, data), self.current)
        self.monitor.observe(packet(code, data), self.current)
        self.assertEqual(self.monitor.seen[code], len(rf.decode(packet(code, data), self.current)))

    def test_join_flags_do_not_inherit_the_controller_or_another_ap(self):
        def join(w0, w2=0):
            return cc.build(cc.JOIN_REQUEST, 1, wp._tlv(50, struct.pack(">4I", w0, 0, w2, 0)))
        old = join(0x7eaff)
        self.assertEqual(rf.advertised(old), dict(dcs=True, statistics=False, roaming=False, rrm=False, scan=False))
        modern = rf.advertised(join(0xef47eaff))
        self.assertEqual(modern, dict(dcs=True, statistics=True, roaming=True, rrm=True, scan=False))
        self.assertTrue(rf.advertised(join(0, 0x100))["scan"])
        for bad in (cc.JOIN_RESPONSE_TEMPLATE, old[:-1], old+b"x",
                    cc.build(cc.JOIN_REQUEST, 1, old[16:]*2), cc.build(cc.JOIN_REQUEST, 1, wp._tlv(50, bytes(12)))):
            self.assertEqual(rf.advertised(bad), {})
        sequence = control.ConfigSequence("192.0.2.1")
        original = list(sequence._pending)
        sequence.filter_measurements(modern)
        self.assertEqual(sequence._pending, original)
        sequence.filter_measurements(rf.advertised(old))
        self.assertEqual([m[12] for m in original if m not in sequence._pending], [15, 25])
        unknown = control.ConfigSequence("192.0.2.1")
        unknown.filter_measurements({})
        self.assertEqual(sequence._pending, unknown._pending)

    def test_current_channels_and_expiry(self):
        body = bytes([0, 89])+bytes(6)+bytes([166, 165])+bytes(6)+struct.pack(">I", 1)+bytes(14)
        self.check(0x53, body)
        self.assertEqual(self.monitor.snapshot(1, 6, {})["current"]["noise"], -90)
        self.assertEqual(self.monitor.snapshot(1, 6, {})["current"]["busy"], 0)
        self.assertEqual(self.monitor.snapshot(2, 36, {})["current"]["busy"], 89)
        self.assertFalse(self.monitor.snapshot(2, 40, {}))
        self.assertFalse(rf.parse(0x53, bytes(20), self.current))
        with patch("time.monotonic", return_value=time.monotonic()+301):
            self.assertFalse(self.monitor.snapshot(2, 36, {}))

    def test_roaming_report_is_local_and_expires(self):
        body = struct.pack(">BBbI6sBbBB6sBBB", 2, 27, -91, 1, bytes.fromhex("020000000001"), 1, -61,
                           3, 1, bytes.fromhex("020000000002"), 95, 255, 36)
        self.check(rf.TRIGGER, body)
        query = self.monitor.station_neighbors
        mac = "02:00:00:00:00:01"
        self.assertEqual(query(2, 36, mac, 1), [dict(bssid="02:00:00:00:00:02", channel=36, rcpi=95, rsni=None)])
        self.assertFalse(query(2, 36, mac, 2))
        self.assertFalse(query(2, 40, mac, 1))
        self.assertNotIn("stations", self.monitor.snapshot(2, 36, {})["current"])
        with patch("time.monotonic", return_value=time.monotonic()+31):
            self.assertFalse(query(2, 36, mac, 1))

    def test_roaming_trigger_ignores_station_list(self):
        header = struct.pack(">BBbI", 2, 27, -91, 1)
        self.check(0x58, header+bytes(9)+b"\x02"+bytes(18))
        self.assertEqual(self.monitor.snapshot(2, 36, {})["current"]["busy"], 27)
        self.assertFalse(rf.decode(packet(0x58, header+bytes(9)+b"\x0d"+bytes(117)), self.current))
        self.assertFalse(rf.decode(packet(0x58, bytes([1, 101, 166])+bytes(4)), self.current))

    def test_neighbor_primary_channel_resolved_from_peer(self):
        body = bytes.fromhex("01000001 020000000011 6601 0100c9")
        self.check(0x5d, body)
        self.assertEqual(self.monitor.snapshot(1, 6, {})["neighbors"]["values"], [dict(rssi=-55)])
        peers = {("02:00:00:00:00:11", 1): dict(identity="peer", channel=11, width=20)}
        item = self.monitor.snapshot(1, 6, peers)["neighbors"]["values"][0]
        self.assertEqual(item, dict(rssi=-55, identity="peer", channel=11, width=20))
        self.assertFalse(rf.decode(packet(0x5d, bytes.fromhex("01000021")), self.current))

    def test_scan_uses_nine_byte_records(self):
        one = struct.pack(">BBBB5x", 1, 8, 93, 0)
        other = struct.pack(">BBBB5x", 36, 2, 255, 1)
        self.check(0x9c, b"\x02"+one+other)
        self.assertEqual(self.monitor.snapshot(1, 6, {})["scan"]["channels"][0],
                         dict(channel=1, bss=8, load_raw=93, rejected=False))
        second = self.monitor.snapshot(2, 36, {})["scan"]["channels"][0]
        self.assertTrue(second["rejected"])
        self.assertEqual(second["load_raw"], 255)
        self.assertNotIn("busy", second)
        self.assertFalse(rf.decode(packet(0x9c, b"\x02"+one+one), self.current))

    def test_legacy_rssi_never_reports_utilization(self):
        s = radio.Readings()
        s.observe(cc.build(cc.WTP_EVENT_REQUEST, 1, wp._tlv(51, b"\x01"+bytes(4))))
        self.assertFalse(s.rf.seen)

    def test_radio_statistics_are_bound_to_the_reported_channel(self):
        header = bytes([1, 1, 2]) + bytes(39)
        row = struct.pack(">BB6xbBBB20x", 1, 6, -86, 18, 9, 1)
        data = header+row+bytes(28)
        self.check(0x54, data)
        report = self.monitor.snapshot(1, 6, {})["current"]
        self.assertEqual((report["busy"], report["noise"], report["retry"], report["loss"]), (18, -86, 9, 1))
        self.assertFalse(rf.parse(0x54, data, {1: dict(channel=11)}))
        self.assertFalse(rf.decode(packet(0x54, data[:2]+bytes([9])+data[3:]), self.current))
        self.assertFalse(rf.decode(packet(0x54, bytes([2])+data[1:]+row), self.current))

    def test_station_wire_increments_are_never_cumulative_totals(self):
        blob = struct.pack(">I6sBB2xbxH8xIIII", 1, bytes.fromhex("020304050607"), 1, 2, -60, 866, 200, 45, 50, 21)
        events = stations.parse(packet(0x52, blob))
        self.assertEqual(events[0]["ap_sample"], dict(negotiated_mbps=866, uplink_kbps=200,
                         downlink_kbps=45, uploaded_kbytes=50, downloaded_kbytes=21))
        self.assertFalse(stations.parse(packet(0x52, blob[:-1])))
        clock = [300]
        table = stations.StationTable(clock=lambda: clock[0])
        epoch = object()
        table.apply("ap", events, epoch)
        client, = table.snapshot("ap")
        self.assertIn("ap_sample", client)
        self.assertNotIn("rx_bytes", client)
        self.assertNotIn("ap_sample", table.export()["ap"][0])
        table.apply("ap", [dict(events[0], op="assoc")], epoch)
        self.assertNotIn("ap_sample", table.snapshot("ap")[0])
        table.apply("ap", events, epoch)
        clock[0] += 121
        self.assertNotIn("ap_sample", table.snapshot("ap")[0])

    def test_probe_station_counters_and_directions(self):
        text = " RX: 201 bytes (2 packets)\n TX: 54321 bytes (62 packets)\n tx bitrate: 80.1 MBit/s"
        self.assertEqual(probe.linux_link(text), dict(uploaded=54321, downloaded=201, uplink=80.1))
        mac = "en1 1500 <Link#14> 02:00:00:00:00:00 120 0 3210 252 0 6555 0"
        self.assertEqual(probe.mac_counters(mac, "en1"),dict(uploaded=6555, downloaded=3210))
        self.assertFalse(probe.mac_counters(mac, "en0"))

    def test_wide_neighbor_never_becomes_a_radio_setting(self):
        for ch in (40, 44, 52, 64):
            self.assertTrue(probe.overlaps_pool(2, ch, 160))
            item = dict(identity="test", number=2, at=1000, source="client_probe", window=15, count=2,
                        neighbors=[dict(channel=ch, width=160, rssi=-46)])
            self.assertEqual(tuning.sample(item, 1000, {"test"}), item)
            self.assertEqual(tuning.overlap(2, tuning.block(2, 36, 80), tuning.block(2, ch, 160)), 1)
        self.assertNotIn(160, radio.WIDTHS[2])
        self.assertNotIn(64, radio.CHANNELS[2])
        for band, ch, width in ((1, 6, 160), (2, 52, 80), (2, 100, 160), (2, 40, 320)):
            self.assertFalse(probe.overlaps_pool(band, ch, width))
            item.update(number=band, neighbors=[dict(channel=ch, width=width, rssi=-46)])
            with self.assertRaises(ValueError):
                tuning.sample(item, 1000, {"test"})

    def test_iw_contiguous_wide_neighbors(self):
        record = "BSS example\nfreq: 5220\nsignal: -51.2 dBm\nchannel width: 2 ({} MHz)\n"
        centers = "center freq segment 1: 42\ncenter freq segment 2: {}\n"
        for raw in (record.format(160), record.format(80) + centers.format(50)):
            self.assertEqual(probe.linux_scan(raw, 36), [dict(channel=44, width=160, rssi=-51)])
        for raw in (record.format("80+80"), record.format(320), record.format(80) + centers.format(106)):
            self.assertFalse(probe.linux_scan(raw, 36))

    def test_iw_delta_and_counter_reset(self):
        raw = "frequency: 2412 MHz\nnoise: -93 dBm\nchannel active time: 500 ms\nchannel busy time: 50 ms"
        old = probe.counters(raw)
        new = probe.counters(raw.replace("500 ms", "600 ms").replace(": 50 ms", ": 87 ms"))
        self.assertEqual(probe.fresh(old, new, 1, False), ({"1": 37}, {"1": -93}))
        self.assertEqual(probe.fresh(new, old, 1, False), ({}, {}))
        self.assertEqual(probe.fresh({1: 15, 6: 25}, {1: 15, 6: 0, 11: 80}, 1, True), ({"6": 0}, {}))
        scanned = probe.linux_scan("BSS a\nfreq: 2412\nsignal: -77.00 dBm\nBSS b\nfreq: 2437\nsignal: -51.2 dBm", 1)
        self.assertEqual(scanned, [dict(channel=6, width=20, rssi=-51)])


class LegacyAdvice(unittest.TestCase):
    def setUp(self):
        self.rows, self.devices, self.rules = [], {}, {}
        for k in ("a", "b"):
            self.rows.append(dict(identity=k, connected=True, advertised=dict(rrm=False),
                                  radios=[dict(number=1, native={})]))
            config = radio.defaults(1)
            config.update(channel=6, power=20, width=20, enabled=True)
            row = dict(radio_id=1, desired=config, observed=config.copy(), can_apply=True,
                       slots_at=99, observed_at=99, reported_clients=0, allowed=radio.VERIFIED[1])
            self.devices[k] = dict(radio_status=[row], stations=[])
            self.rules[k, 1] = dict(channel="auto", channels=[6, 11])
        self.a = self.devices["a"]["radio_status"][0]

    def advice(self, plans=None):
        rows = copy.deepcopy(self.rows)
        rrm.compatibility(rows, self.devices, self.rules, 100, plans or {})
        self.assertTrue(all(not r["radios"][0]["native"] for r in rows))
        return [d["radios"][0].get("compatibility") for d in rows]

    def test_static_capabilities_do_not_enable_control(self):
        d = dict(zip(("model", "hardware", "firmware"), radio.MODEL))
        m = rrm.mobility(d, {"roaming": False})
        self.assertEqual(m["local_kv"], "firmware")
        self.assertIsNone(m["measurement"])
        self.assertFalse(m["kv_writable"])
        self.assertEqual(rrm.mobility(dict(d, firmware="new"), {})["local_kv"], "unknown")

    def test_one_move_and_freshness(self):
        a, b = self.advice()
        self.assertEqual((a["proposed"], a["writable"], b["state"]), (11, False, "hold"))
        self.a["reported_clients"] = 1
        self.assertEqual(self.advice()[1]["proposed"], 11)
        self.a["slots_at"] = 101
        self.assertEqual([x["state"] for x in self.advice()], ["waiting", "single"])
        self.rows[1]["advertised"] = {}
        self.assertIsNone(self.advice()[1])

    def test_weak_client_and_group_boundary(self):
        for k, dbm in (("a", -84), ("b", -59)):
            self.devices[k]["stations"].append(dict(radio=1, signal_at=99, rssi=dbm))
            self.devices[k]["radio_status"][0]["reported_clients"] = 1
        a, b = self.advice()
        self.assertEqual((a["weakest"], b["proposed"]), (-84, 11))
        self.devices["b"]["group"] = "other"
        self.assertEqual([x["state"] for x in self.advice()], ["single", "single"])

    def test_limits_and_freeze(self):
        self.rules["a", 1]["frozen"] = True
        self.rules["b", 1]["channels"] = [6]
        self.assertEqual([x["state"] for x in self.advice()], ["manual", "hold"])
        self.a["desired"]["width"] = 40
        self.assertEqual(self.advice()[0]["state"], "width")

    def test_coverage_is_required_for_power(self):
        self.rules["a", 1] = dict(power="auto")
        self.rules["b", 1] = {}
        self.assertNotIn("proposed", self.advice()[0])
        plans = {("a", 1): dict(points=2, minimum=-68, edge=-55, channel=6, power=20,
                                neighbors=[dict(identity="b", rssi=-53)])}
        self.assertEqual(self.advice(plans)[0]["proposed"], 17)
        self.a["reported_clients"] = 1
        self.assertNotIn("proposed", self.advice(plans)[0])


class NativePower(unittest.TestCase):
    def test_ten_levels_and_threshold_edges(self):
        self.assertEqual(rrm.limits(5, 22), (11, 22))
        self.assertEqual(rrm.limits(5, 20, 11, 19), (12, 18))
        self.assertEqual(rrm.limits(10, 10), (10, 10))
        for current, levels, expected in (
                (17, [], 18), (17, [-81], 20), (17, [-48], 17), (17, [-59, -60], 17),
                (17, [-62, -56, -58], 13), (20, [-62, -56, -58], 17),
                (20, [-40, -49, -57, -66], 12), (20, [-54, -55, -65], 20),
                (20, [-70, -72, -76], 20)):
            self.assertEqual(rrm.power_round(levels, current, (10, 20), (5, 20)), expected)
        for levels in (None, [0], [-126], [True]):
            with self.assertRaises(ValueError):
                rrm.power_round(levels, 20, (10, 20), (5, 20))

    def survey(self, reports, capable=True, age=0, power=20):
        rows, devices = [], {}
        now = int(time.time())
        mac = lambda n: bytes([2, 0, 0, 0, 0, n])
        peers = {(mac(n).hex(":"), 1): dict(identity=n, channel=6, width=20) for n in reports}
        for key, listeners in reports.items():
            monitor = rf.Monitor()
            reading = dict(channel=6, mode=6, power=power)
            if listeners is not None:
                body = struct.pack(">BBH", 1, 0, len(listeners))
                for peer, signal in listeners.items():
                    body += struct.pack(">6sBBBBb", mac(peer), 0, 1, 1, 0, signal)
                with patch("time.time", return_value=now-age):
                    monitor.observe(packet(rf.NEIGHBORS, body), {1: reading})
            item = dict(number=1, native=monitor.snapshot(1, 6, peers))
            rows.append(dict(identity=key, connected=True, advertised=dict(rrm=capable), radios=[item]))
            devices[key] = dict(radio_status=[dict(radio_id=1, desired=dict(reading, enabled=True),
                observed=reading, observed_at=now, can_apply=True, allowed=dict(power=list(range(5, 21))))])
        rrm.assess(rows, devices, now)
        return {d["identity"]: d["radios"][0]["native"]["tpc"] for d in rows}

    def test_coordinated_single_step(self):
        rows, devices, policies = [], {}, {}
        for key, other in (("a", "b"), ("b", "a")):
            native = dict(tpc=dict(state="estimate", power=20, listeners=1),
                          neighbors=dict(at=42, values=[dict(identity=other, rssi=-59)]))
            rows.append(dict(identity=key, radios=[dict(number=1, native=native)]))
            config = dict(channel=6, power=20, width=20)
            devices[key] = dict(radio_status=[dict(radio_id=1, desired=config, observed=config, allowed=radio.VERIFIED[1])])
            policies[key, 1] = dict(channel="auto", channels=[6, 11])
        def result():
            snapshot = copy.deepcopy(rows)
            rrm.coordinate(snapshot, devices, policies)
            return [d["radios"][0]["native"].get("coordination") for d in snapshot]
        self.assertEqual(result(), [dict(field="channel", current=6, proposed=11, peers=1, writable=False), None])
        policies["a", 1]["frozen"] = True
        self.assertEqual(result()[1]["proposed"], 11)
        devices["b"]["group"] = "separate"
        self.assertEqual(result(), [None, None])
        devices["b"]["group"] = None
        rows[1]["radios"][0]["native"]["neighbors"]["at"] += 11
        self.assertEqual(result(), [None, None])

    def test_rssi_is_evidence_for_transmitter(self):
        results = self.survey({1: {}, 2: {1: -58}, 3: {1: -62}, 4: {1: -56}})
        self.assertEqual(results[1]["reference"], -62)
        self.assertEqual(results[1]["power"], 17)
        self.assertEqual(results[2]["power"], 20)
        self.assertEqual(results[2]["listeners"], 0)
        self.assertFalse(any(r["actionable"] for r in results.values()))

    def test_no_report_not_zero_neighbors(self):
        self.assertEqual(self.survey({1: {}}, False)[1]["state"], "not_advertised")
        self.assertEqual(self.survey({1: {}}, None)[1]["state"], "unknown")
        self.assertEqual(self.survey({1: {}}, power=17)[1]["power"], 18)
        for reports, age in (({1: None}, 0), ({1: {}}, 90), ({1: {2: -60}}, 0),
                             ({1: {}, 2: None}, 0), ({1: {1: -59}}, 0), ({1: {2: 0}, 2: {}}, 0)):
            result = self.survey(reports, age=age)[1]
            self.assertIn(result["state"], ("no_report", "incomplete"))
            self.assertNotIn("power", result)


class Scheduled(unittest.TestCase):
    setUpFleet = test_operations.Fleet.setUp
    call = test_operations.Fleet.call
    save = test_operations.Fleet.save
    preview = test_operations.Fleet.preview
    single = test_operations.Fleet.single

    def setUp(self):
        self.setUpFleet()
        self.policy = dict(channel="auto", power="manual", interval=15, unattended=True,
                           maintenance=dict(start="00:01", stop="23:59", days=list(range(7))))
        self.save(self.single(policies={"1": self.policy}))
        self.devices = self.ops.devices
        self.mac = "02:00:00:00:00:01"
        self.net = ({208: [("eth2", ipaddress.IPv4Interface("192.0.2.1/24"))]},
                    ["0 "+self.mac+" 192.0.2.22 example *"], ["192.0.2.22 0x1 0x2 "+self.mac+" * eth2"])
        self.binding = dict(mac=self.mac, slot="radio1_wlan2", vlan=208, ssid="test")
        self.ops.state["witnesses"][self.key] = {"1": self.binding, "2": dict(self.binding, slot="radio2_wlan1")}
        self.row = dict(self.binding, radio=1, session="a", signal_at=int(time.time()), rssi=-61)
        self.clients = [self.row]
        def live():
            devices = self.devices()
            d = devices[self.key]
            d["radio_status"][0].update(reported_clients=len(self.clients), reported_wlans=2, counts_stable=True)
            d["stations"] = self.clients
            return devices
        for m in (patch.object(self.ops, "devices", live), patch.object(rf_guard, "inspect_network", return_value=self.net),
                  patch.object(rf_guard.fleet, "active", return_value=True)):
            m.start()
            self.addCleanup(m.stop)
        self.p = self.ops.probes
        self.link = rf_guard.epoch(self.ops, self.key)

    def proof(self, n):
        status = self.ops.devices()[self.key]["radio_status"][n-1]
        self.p.passed[self.key, n] = dict(start=time.monotonic(), received=time.monotonic(), at=int(time.time()),
            link=self.link, revision=self.ops.rev, binding=self.ops.state["witnesses"][self.key][str(n)],
            observed=copy.deepcopy(status["observed"]))

    def surveys(self, count=3, registered=True):
        for i in range(count):
            item = dict(identity=self.key, number=1, source="client_probe", at=int(time.time())-101+30*i,
                        count=2, window=20, neighbors=[], busy={"1": 72, "6": 10})
            meta = dict(link=self.link, mac=self.mac, registered=True, origin="mac_cca", revision=self.ops.rev)
            self.ops.ingest(item, witness=meta if registered else None)
        for n in (1, 2):
            self.proof(n)

    def challenge(self):
        return self.call("probe_begin", identity=self.key, number=1, mac=self.mac, ip="192.0.2.22",
                         gateway="192.0.2.1")["token"]

    def test_unpair_preserves_display_source_but_revokes_proof(self):
        self.surveys()
        pair = self.key, 1
        self.p.surveys[pair]["anonymous"] = True
        self.call("unpair_probes", identity=self.key)
        self.assertEqual(set(self.p.surveys[pair]), {"at", "origin", "anonymous"})
        self.assertNotIn(pair, self.ops.windows)
        self.assertFalse(self.p.status(*pair)["fresh"])
        device = next(d for d in self.ops.measurements()["devices"] if d["identity"] == self.key)
        band = next(b for b in device["radios"] if b["number"] == 1)
        self.assertTrue(band["survey"]["anonymous"])
        self.assertIn("live_survey_required", band["guard"]["reasons"])
        self.assertEqual(next(m for m in band["metrics"] if m["field"] == "busy")["source"], "mac_cca")

    def test_nonce_and_dhcp(self):
        token = self.challenge()
        result = self.call("probe_finish", token=token, sent=3, received=3, channel=1)
        self.assertTrue(result["registered"])
        with self.assertRaises(ValueError):
            self.call("probe_finish", token=token, sent=3, received=3, channel=1)
        token = self.challenge()
        self.row["session"] = "reconnected"
        with self.assertRaises(ValueError):
            self.call("probe_finish", token=token, sent=3, received=3, channel=1)
        self.assertFalse(self.p.status(self.key, 1)["fresh"])
        self.net[1].clear()
        with self.assertRaises(ValueError):
            self.challenge()

    def test_probe_rejects_wrong_interface_or_vlan(self):
        self.row["vlan"] = 0
        with self.assertRaises(ValueError):
            self.challenge()
        self.row["vlan"] = 208
        self.net[2][0] = self.net[2][0].replace("eth2", "eth3")
        with self.assertRaises(ValueError):
            self.challenge()

    def test_redacted_mac_requires_single_lease_and_one_station_on_the_band(self):
        request = dict(identity=self.key, number=1, mac=None, ip="192.0.2.22", gateway="192.0.2.1")
        nonce = self.call("probe_begin", **request)
        self.assertTrue(nonce["registered"])
        self.assertNotIn("mac", nonce)
        self.clients.append(dict(self.row))
        with self.assertRaises(ValueError):
            self.call("probe_begin", **request)
        self.clients.pop()
        self.net[1][0] = "1"+self.net[1][0][1:]
        with self.assertRaises(ValueError):
            self.call("probe_begin", **request)

    def test_invalid_survey_does_not_pair_a_station(self):
        self.ops.state["witnesses"].clear()
        with self.assertRaises(ValueError):
            self.call("probe_finish", token=self.challenge(), sent=3, received=3, channel=1, register=True,
                      survey=dict(origin="mac_cca", window=1, neighbors=[], count=1, busy={"1": 500}))
        self.assertFalse(self.ops.state["witnesses"])
        self.assertFalse(self.p.passed)
        nonce = self.challenge()
        self.p.pending[nonce]["start"] -= 76
        with self.assertRaises(ValueError):
            self.call("probe_finish", token=nonce, sent=3, received=3, channel=1, register=True)
        self.assertFalse(self.ops.state["witnesses"])

    def test_registered_counter_starts_at_pairing_and_resets_on_roam(self):
        start = int(time.time())
        def check(when, x):
            with patch("time.time", return_value=start+when):
                self.call("probe_finish", token=self.challenge(), sent=3, received=3, channel=1,
                          station=dict(uploaded=x, downloaded=x*4, uplink=150))
                client = dict(self.row, ap=self.key)
                self.ops.stations.enrich(client, start+when)
                return client
        self.assertNotIn("rx_bytes", check(0, 10000))
        second = check(5, 11000)
        self.assertEqual((second["rx_rate_mbps"], second["rx_bytes"], second["tx_bytes"]), (150, 1000, 4000))
        self.assertEqual(second["measurement"]["source"], "wireless_probe")
        self.assertEqual(check(10, 11500)["measurement"]["delta"], dict(rx_bytes=500, tx_bytes=2000, seconds=5))
        self.assertNotIn("tx_bytes", check(15, 1))
        self.row["session"] = "b"
        self.assertNotIn("tx_bytes", check(20, 5000))

    def test_incomplete_policy_never_arms_and_explains_why(self):
        self.surveys()
        device = self.ops.devices()[self.key]
        for key, value, reason in [("interval", 0, "incomplete_policy"), ("allow_width", True, "width_locked"),
                                   ("frozen", True, "frozen")]:
            guard = self.p.inspect(self.key, 1, device, dict(self.policy, **{key:value}))
            self.assertTrue(guard["requested"])
            self.assertFalse(guard["eligible"])
            self.assertIn(reason, guard["reasons"])

    def test_probe_session_must_match_the_current_control_channel(self):
        self.surveys()
        self.c.radios._link(self.key).radio.rf.epoch = object()
        self.assertFalse(self.p.status(self.key, 1)["fresh"])
        self.ops._scheduled_preview(1)
        self.assertFalse(self.ops.queue.active())

    def test_no_automatic_trial_from_manual_import(self):
        self.surveys(registered=False)
        self.ops._scheduled_preview(1)
        self.assertFalse(self.ops.queue.active())
        self.assertEqual(len(self.ops.windows[self.key, 1]), 3)
        self.assertIn("live_survey_required", self.call("measurements")["devices"][0]["radios"][0]["guard"]["reasons"])

    def test_no_automatic_trial_with_unrelated_station(self):
        self.surveys()
        self.clients.append(dict(self.row, mac="02:00:00:00:22:22"))
        self.ops._scheduled_preview(1)
        self.assertFalse(self.ops.queue.active())

    def test_two_samples_and_manual_lock(self):
        self.surveys(2)
        self.ops._scheduled_preview(1)
        self.assertFalse(self.ops.queue.active())
        self.save(self.single(policies={"1": dict(self.policy, channel="manual")}))
        self.assertFalse(self.ops.windows)
        self.ops._scheduled_preview(2)
        self.assertFalse(self.ops.queue.active())

    def launch(self):
        self.surveys()
        self.ops._scheduled_preview(1)
        job = self.ops.queue.active()
        self.assertTrue(job, self.call("measurements")["devices"][0]["radios"][0]["guard"])
        self.assertEqual(job["source"], "scheduler")
        self.fixture.answer()
        self.fixture.readback(ch=6)
        self.ops.tick()
        self.assertTrue(job.get("checking_probes"), job["state"])
        return job

    def test_needs_two_new_proofs_after_readback(self):
        job = self.launch()
        self.proof(1)
        self.ops.tick()
        self.assertEqual(job["state"], "sent")
        self.proof(2)
        self.ops.tick()
        self.assertEqual(job["state"], "committing")
        self.fixture.answer()
        self.ops.tick()
        self.assertEqual(job["state"], "completed")
        self.assertEqual(self.c.radios.config(self.key)[1]["channel"], 6)
        self.assertFalse(self.ops.windows)

    def test_silent_secondary_times_out_and_reports_the_reason(self):
        job = self.launch()
        self.proof(1)
        self.ops.tick()
        self.c.radios.active[self.key]["deadline"] = time.monotonic()-1
        self.c.radios.tick()
        self.ops.tick()
        self.fixture.answer()
        self.fixture.readback()
        self.fixture.answer()
        self.ops.tick()
        self.assertEqual(job["state"], "paused")
        self.assertEqual(job["rows"][0]["state"], "rolled_back")
        self.assertIn("Dual-band verification timed out", job["rows"][0]["reason"])
        self.assertTrue(self.ops.state["paused"])
        self.assertEqual(self.c.radios.config(self.key)[1]["channel"], 1)

    def test_failed_probe_restores_and_pauses(self):
        job = self.launch()
        self.p.failures[self.key, 2] = time.monotonic()
        self.ops.tick()
        self.fixture.answer()
        self.fixture.readback()
        self.fixture.answer()
        self.ops.tick()
        self.assertEqual(job["rows"][0]["state"], "rolled_back")
        self.assertTrue(self.ops.state["paused"])
        self.assertEqual(self.c.radios.config(self.key)[1]["channel"], 1)

    def test_edge_power_requires_headroom_and_both_postflight_proofs(self):
        self.save(self.single(policies={"1": dict(self.policy, channel="manual", power="auto")}))
        for i, uplink in enumerate((-82, -82, -82, -61, -61, -61)):
            sample = dict(identity=self.key, number=1, at=int(time.time())-170+30*i,
                          source="client_probe", window=20, count=2, busy={"1": 54},
                          neighbors=[dict(channel=2, width=20, rssi=-53)],
                          coverage=dict(points=1, edge=-57, uplink=uplink, minimum=-67, power=20, channel=1))
            self.ops.ingest(sample, witness=dict(registered=True, origin="mac_cca", anonymous=True,
                            revision=self.ops.rev, link=self.link, mac=self.mac))
            self.proof(1)
            self.proof(2)
            self.ops._scheduled_preview(1)
            if i < 5:
                self.assertIsNone(self.ops.queue.active())
        job = self.ops.queue.active()
        self.assertIsNotNone(job)
        target = max(p for p in radio.VERIFIED[1]["power"] if p < 20)
        self.assertEqual(job["rows"][0]["steps"][0]["patch"], {"power": target})
        self.fixture.answer()
        self.fixture.s._answer_control(test_radio.report(power=target))
        self.fixture.s._answer_control(test_radio.report(2, 9, 36))
        self.c.radios.tick()
        self.ops.tick()
        self.assertTrue(job["checking_probes"])
        self.proof(2)
        self.ops.tick()
        self.assertEqual(job["state"], "sent")
        self.proof(1)
        self.ops.tick()
        self.fixture.answer()
        self.ops.tick()
        self.assertEqual(job["state"], "completed")
        self.assertEqual(self.c.radios.config(self.key)[1]["power"], target)
        self.assertEqual(self.c.radios.config(self.key)[1]["channel"], 1)

    def test_scheduler_daily_limit_and_cooldown_apply_to_manual_attempts(self):
        for ago, reason in [([3600], "cooldown"), ([24000, 59000], "daily_limit")]:
            with self.subTest(reason=reason):
                self.ops.state["attempts"][self.key] = {"1": [int(time.time())-t for t in ago]}
                self.ops.samples.clear()
                self.surveys()
                self.ops._scheduled_preview(1)
                self.assertIsNone(self.ops.queue.active())
                guard = self.p.inspect(self.key, 1, self.ops.devices()[self.key], self.policy)
                self.assertIn(reason, guard["reasons"])
                self.assertFalse(guard["eligible"])

    def test_restart_fences_trial(self):
        self.launch()
        restored = make_controller(self.fixture.state)
        self.assertTrue(restored.operations.state["paused"])
        self.assertIn(self.key, restored.operations.state["blocked"])
        self.assertEqual(restored.operations.state["jobs"][0]["state"], "interrupted")

    def test_missing_second_probe_times_out_with_recovery(self):
        job = self.launch()
        self.proof(1)
        self.c.radios.active[self.key]["deadline"] = time.monotonic()-1
        self.c.radios.tick()
        self.ops.tick()
        self.fixture.answer()
        self.fixture.readback()
        self.fixture.answer()
        self.ops.tick()
        self.assertEqual(job["rows"][0]["state"], "rolled_back")
        self.assertTrue(self.ops.state["paused"])
        self.assertFalse(self.p.sessions)
        self.assertFalse(job.get("checking_probes"))
        self.assertEqual(self.c.radios.config(self.key)[1]["channel"], 1)


if __name__ == "__main__":
    unittest.main()
