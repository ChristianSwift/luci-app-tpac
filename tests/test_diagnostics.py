#!/usr/bin/env python3
import csv
import io
import json
import time
import unittest
from pathlib import Path

import test_radio
from test_regressions import ApiError
from tpac import diagnostics as diag, stations, client_address, capwap_control as cc, radio


class Diagnostics(unittest.TestCase):
    mac = "02:00:00:00:00:01"

    def test_candidate_air_identity_and_target_admission(self):
        from dataclasses import replace
        from types import SimpleNamespace as NS
        from tpac import wifi_profile as wp
        other = "02:00:00:00:00:02"
        for same in (True, False):
            key, n = ("a", 2) if same else ("b", 1)
            for name, change, reason in [
                    ("访客", dict(encoding="gbk"), "ssid_bytes_mismatch"),
                    ("lab", dict(encoding="gbk"), None),
                    ("lab", dict(mac_mode="deny", mac_list=(self.mac,)), "mac_denied"),
                    ("lab", dict(mac_mode="allow", mac_list=(other,)), "mac_denied"),
                    ("lab", dict(mac_mode="off", mac_list=(self.mac,)), None),
                    ("lab", dict(mac_mode="allow", mac_list=(self.mac,)), None),
                    ("lab", dict(mac_mode="deny", mac_list=(other,)), None),
                    ("lab", dict(vlan=208), "network_mismatch")]:
                with self.subTest(same=same, change=change):
                    src = wp.WifiNetwork(name, "test-only")
                    nets = {"a": {"radio1_wlan1": src}}
                    nets.setdefault(key, {})[f"radio{n}_wlan1"] = replace(src, **change)
                    dev = dict(connected=True, radio_status=[dict(radio_id=n, observed=dict(channel=1))], apply_status="confirmed")
                    c = NS(history=lambda size: dict(events=[]), _links={}, _joining={}, radios=NS(active=False, _link=lambda key: None),
                           operations=NS(devices=lambda: {k: dev for k in nets}, queue=NS(active=lambda: False)),
                           _networks_for_identity=nets.get)
                    row = dict(mac=self.mac, ap="a", slot="radio1_wlan1", online=True, radio=1, ssid=name)
                    p = dict(ap=key, radio=n, mac=self.mac, rssi=-50, busy=5, retry=1, load=5,
                             at=int(time.time()), reachable=True, capacity=32)
                    res = diag.mobility(c, [row], dict(steering=same, balancing=not same, probes=[p]))
                    target, = res["rows"][0]["candidates"]
                    self.assertEqual(target["reasons"], [reason] if reason else [])
                    self.assertEqual(target["score"], None if reason else -53.4)

    def test_bridge_membership_and_vid(self):
        import struct
        from tpac import multicast
        def attr(payload):
            return struct.pack("=HH", len(payload)+4, 1) + payload
        entry = struct.pack("=IBBH4s12x2s2x", 2, 0, 0, 208, bytes([239, 1, 2, 3]), bytes([8, 0]))
        body = struct.pack("=II", 0, 1) + attr(attr(attr(entry)))
        self.assertEqual(list(multicast.entries(body, str)),
                         [("1", dict(port="2", vlan=208, group="239.1.2.3", permanent=False))])
        with self.assertRaises(ValueError):
            list(multicast.entries(body[:-1], str))

    def test_openwrt_mdb_dump_reply_types(self):
        import struct
        from unittest.mock import patch
        from tpac import multicast
        # One anonymized IPv4 entry including a nested timer, kernel 6.6.
        body = bytes.fromhex("0000000005000000300001002c000100280001000500000000000000"
                             "efff6c1b00000000000000000000000008000000080001002a650000")
        def packet(kind, value, flags=2):
            return struct.pack("=IHHII", len(value)+16, kind, flags, 1, 101) + value
        for kind in (84, 86):
            with patch.object(multicast.socket, "socket") as factory, patch.object(
                    multicast.socket, "AF_NETLINK", 16, create=True), patch.object(
                    multicast.socket, "NETLINK_ROUTE", 0, create=True), patch.object(
                    multicast, "entries", side_effect=lambda data, fn=multicast.entries: fn(data, str)):
                sock = factory.return_value.__enter__.return_value
                sock.recvfrom.return_value = packet(kind, body)+packet(3, bytes(4)), (0, 0)
                self.assertEqual(multicast.snapshot()["5"][0]["group"], "239.255.108.27")
                sock.recvfrom.return_value = packet(kind, body)+packet(3, bytes(4), 18), (0, 0)
                self.assertIsNone(multicast.snapshot())

    def test_ipv6_never_crosses_vlan(self):
        rows = [dict(up=True, interface=k, l3_device=dev) for k, dev in
                (("lan", "br-lan"), ("lan208", "eth2"), ("wan", "eth0"))]
        lines = [f"2001:db8::{n} dev {dev} lladdr {self.mac} {state}" for n, dev, state in
                 [(1, "br-lan", "STALE"), (2, "eth2", "REACHABLE"), (3, "eth2", "FAILED"),
                  (4, "eth0", "REACHABLE"), (5, "eth2", "DELAY")]]
        addresses = client_address._ipv6("br-lan", rows, lines)
        self.assertEqual(list(addresses[0, self.mac]), ["2001:db8::1"])
        self.assertEqual(set(addresses[208, self.mac]), {"2001:db8::2", "2001:db8::5"})
        self.assertTrue(addresses[208, self.mac]["2001:db8::5"]["stale"])

    def test_activity_does_not_refresh_signal(self):
        table = stations.StationTable()
        now = 100
        table._wall = lambda: now
        event = dict(op="assoc", mac=self.mac, radio=1, wlan=1, rssi=-70)
        table.apply("a", [event])
        first = table.snapshot("a")[0]
        now = 300
        table.apply("a", [dict(op="ip", mac=self.mac, ip="192.0.2.7")])
        cur = diag.detail(dict(table.snapshot("a")[0], online=True), now)
        self.assertFalse(cur["signal_fresh"])
        self.assertEqual(cur["session"], first["session"])
        table.apply("b", [event])
        self.assertNotEqual(first["session"], table.snapshot("b")[0]["session"])
        self.assertIsNone(cur["tx_bytes"])

    def test_counter_reset(self):
        a = dict(ap="a", mac=self.mac, session="s", timestamp=100, rx_bytes=2, tx_bytes=10)
        self.assertEqual(diag.delta(a, dict(a, timestamp=105, rx_bytes=12))["rx_bytes"], 10)
        for patch in (dict(tx_bytes=1), dict(session="t"), dict(ap="b"), dict(rx_bytes=None)):
            self.assertIsNone(diag.delta(a, dict(a, timestamp=105, **patch)))

    def test_timeline_orders_and_deduplicates(self):
        events = [dict(timestamp=i, identity=self.mac, event=kind, data=dict(ap=ap, radio=band, ssid="A"))
                  for i, kind, ap, band in [(1, "client_connect", "a", 1), (2, "client_transition", "a", 2),
                                           (3, "client_roam", "b", 2), (4, "sta_disassoc", "b", 2),
                                           (5, "client_connect", "a", 1)]]
        rows = diag.timeline(list(reversed(events))+events+[dict(events[0], identity="other")], self.mac)
        self.assertEqual([r["event"] for r in rows], ["joined", "band_change", "roam", "left", "reconnected"])
        self.assertIsNone(rows[-1]["interruption_ms"])

    def test_masking_export_filters_and_quoting(self):
        row = dict(mac=self.mac, ap="private-ap", ssid=" \t=cmd,1", ip="192.0.2.1", online=True,
                   ipv6=[dict(address="2001:db8::1")], name="private-name")
        masked = json.dumps(diag.export([row], [], {}, 100))
        for value in (self.mac, row["ap"], "cmd", row["ip"], "2001:db8", row["name"]):
            self.assertNotIn(value, masked)
        data = diag.export([row], [], dict(format="csv", masked=False), 100)
        content = list(csv.DictReader(io.StringIO(data["content"])))
        self.assertTrue(content[0]["ssid"].startswith("'"))
        self.assertEqual(content[0]["ipv6"], "2001:db8::1")
        self.assertEqual(diag.export([row], [], dict(to=95), 100)["count"], 0)
        self.assertEqual(diag.export([row], [], dict(ssid="none"), 100)["count"], 0)

    def test_ssid_acl_and_accounting_simulation(self):
        result = diag.admission(dict(ssid="访客", encoding="gbk", deny=[self.mac], mode="deny",
            accounting=dict(address="192.0.2.12", port=1813, interval=120)), [dict(mac=self.mac, online=True, ssid="访客")])
        self.assertEqual((result["bytes"], result["affected"], result["private"]), (4, [self.mac], [self.mac]))
        self.assertFalse(result["accounting"]["sent"])
        for patch in (dict(ssid="😀", encoding="gbk"), dict(ssid="中"*11), dict(ssid="ok", mode="allow"),
                      dict(ssid="ok", deny=[self.mac], allow=[self.mac])):
            with self.assertRaises(ValueError):
                diag.admission(patch, [])

    def test_bias_requires_paired_observations_and_independent_validation(self):
        rows = []
        for i, bias in enumerate([4, 6, 7, 4]):
            base = dict(bssid=self.mac, band=1, at=100, point=str(i), holdout=i>=2)
            rows += [dict(base, reference=True, device="a", rssi=-60), dict(base, device="b", rssi=-60-bias)]
        r = diag.calibration(rows)["receivers"][0]
        self.assertEqual((r["correction"], r["median"], r["p90"]), (5, 1.5, 2))
        self.assertIsNone(diag.calibration(rows[:2])["receivers"][0]["p90"])
        with self.assertRaises(ValueError):
            diag.calibration(rows+[dict(rows[0], holdout=True)])

    def test_measured_station_counters_follow_only_current_session(self):
        readings = diag.StationReadings()
        data = dict(mac=self.mac, ap="a", session="x", source="station_monitor", at=90,
                    bssid="02:00:00:aa:bb:cc", rx_rate_mbps=130, tx_bytes=100, rx_bytes=60)
        peer = dict(mac=self.mac, ap="a", session="x", associated_at=88)
        devices = {"a": dict(connected=True, stations=[peer])}
        self.assertIsNone(readings.add(data, devices, 100)["delta"])
        result = readings.add(dict(data, at=100, rx_bytes=130, tx_bytes=180), devices, 100)
        self.assertEqual(result["delta"], dict(seconds=10, rx_bytes=70, tx_bytes=80))
        row = dict(peer)
        readings.enrich(row, 100)
        self.assertEqual(row["bssid"], data["bssid"])
        self.assertEqual(row["rx_rate_mbps"], 130)
        self.assertIsNone(readings.add(dict(data, at=110), devices, 110)["delta"])
        with self.assertRaisesRegex(ValueError, "session"):
            readings.add(dict(data, at=110, session="old"), devices, 111)
        readings.enrich(peer, 230)
        self.assertNotIn("bssid", peer)
        with self.assertRaises(ValueError):
            readings.add(dict(data, at=111, source="shared_port"), devices, 112)

    def test_back_and_forth_suppresses_mobility_simulation(self):
        events = [dict(event="client_roam", timestamp=at, identity=self.mac,
                       data=dict(ap=ap, previous_ap=before, previous_ssid="s", ssid="s", radio=2))
                  for at, ap, before in ((100, "b", "a"), (110, "a", "b"), (120, "b", "a"))]
        guard = diag.mobility_guard(events, self.mac, 130)
        self.assertEqual((guard["returns"], guard["cooldown"]), (1, 170))
        self.assertEqual(diag.mobility_guard(events, self.mac, 800)["returns"], 0)

    def test_first_return_and_separate_connections(self):
        def hop(t, ap, n, kind="client_roam", ssid="s", **extra):
            return dict(event=kind, timestamp=t, identity=self.mac,
                        data=dict(ap=ap, ssid=ssid, radio=n, **extra))
        start = hop(1, "a", 1, "client_connect")
        out = hop(2, "b", 1)
        back = hop(3, "a", 1)
        self.assertEqual(diag.mobility_guard([start, out, back], self.mac, 184),
                         dict(cooldown=0, transitions=2, returns=1))
        cross = [start, hop(2, "a", 2, "client_transition"), hop(3, "a", 1, "client_transition")]
        self.assertEqual(diag.mobility_guard(cross[::-1]+cross, self.mac, 4)["returns"], 1)
        for middle in ([hop(2, "b", 1, "sta_disassoc"),hop(2, "b", 1, "client_connect")],
                       [hop(2, "b", 1, ssid="guest")]):
            self.assertEqual(diag.mobility_guard([start,out]+middle+[back], self.mac, 5)["returns"], 0)
        self.assertEqual(diag.mobility_guard([start,out,back], self.mac, 602)["returns"], 0)
        self.assertEqual(diag.mobility_guard([start,out,back,hop(4,"b",1),hop(5,"a",1)], self.mac, 7)["returns"], 2)
        b1, b2 = "02:11:22:33:44:01", "02:11:22:33:44:02"
        same = [hop(1,"a",1,"client_connect",bssid=b1),hop(2,"a",1,"client_transition",bssid=b2),
                hop(2,"a",1,"client_transition",bssid=b1)]
        self.assertEqual(diag.mobility_guard(same, self.mac, 5)["returns"],1)
        contents = json.dumps(diag.export([],same,{},10))
        for b in (b1,b2):
            self.assertNotIn(b,contents)
        self.assertEqual(diag.timeline([same[0],hop(2,"a",2,"client_transition",bssid=b2)],self.mac)[-1]["event"],"band_change")

    def test_link_evidence_survives_restart_and_stays_in_session(self):
        from test_regressions import make_controller
        from unittest.mock import patch
        fixture = test_radio.RadioTrials()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        c, key = fixture.c, fixture.key
        c._client_events(key, [dict(op="assoc", radio=1, wlan=2, mac=self.mac, rssi=-55)])
        c._update_presence()
        def call(action, **params):
            return fixture.api.handle("POST", "/ISAPI/TPAC/V1/clients/measurements",
                                       json.dumps(dict(action,**params)).encode(), {})[1]
        stamp = c.history(1)["events"][-1]["timestamp"]
        station = c.operations.devices()[key]["stations"][0]
        ref = dict(ap=key, mac=self.mac, session=station["session"], source="station_monitor")
        first, second = "02:00:00:00:00:21", "02:00:00:00:00:22"
        with patch("tpac.operations.time.time", return_value=stamp+10):
            call(ref, at=stamp, bssid=first)
            with self.assertRaises(ApiError):
                call(ref, at=stamp, transition_at=stamp, interruption_ms=0, probe_interval_ms=250)
            call(ref, at=stamp+1, bssid=second, rx_bytes=200)
            extras = dict(transition_at=stamp+1, interruption_ms=414, probe_interval_ms=200)
            for bad in ({"transition_at":stamp},{"probe_interval_ms":0},{"session":"wrong"},
                        {"interruption_ms":-2},{"bssid":first}):
                with self.assertRaises(ApiError):
                    call(ref, at=stamp+2, **{**extras, **bad})
            call(ref, at=stamp+3, **extras)
            self.assertEqual(c.operations.stations.latest[self.mac]["rx_bytes"], 200)
            with self.assertRaises(ApiError):
                call(ref, at=stamp+4, **extras)
        result = diag.timeline(c.history(500)["events"], self.mac)
        self.assertEqual(len(result), 2)
        self.assertEqual(result[1]["previous_bssid"], first)
        self.assertEqual(result[1]["bssid"], second)
        self.assertEqual((result[1]["interval"], result[1]["interruption_ms"]), (1,414))
        self.assertNotIn(station["session"], (fixture.state / "tpac-events.jsonl").read_text())
        again = make_controller(fixture.state)
        self.assertEqual(diag.timeline(again.history(500)["events"],self.mac), result)

    def test_api_refuses_unverified_link_and_never_guesses_bssid(self):
        fixture = test_radio.RadioTrials()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        c, key = fixture.c, fixture.key
        c._client_events(key, [dict(op="assoc", radio=1, wlan=2, mac=self.mac, rssi=-55)])
        c._update_presence()
        def request(method, path, **params):
            return fixture.api.handle(method, "/ISAPI/TPAC/V1/clients/"+path, json.dumps(params).encode(), {})[1]
        current = request("GET", self.mac+"/sessions")["current"]
        self.assertIsNone(current["bssid"])
        for expected, session in ((diag.STALE_CLIENT, "old"), (diag.UNAVAILABLE, current["session"])):
            with self.assertRaises(ApiError) as err:
                request("POST", self.mac+"/disconnect", ap=key, session=session)
            self.assertEqual((err.exception.status, err.exception.message), (409, expected))
        self.assertTrue(request("GET", "export?format=csv")["masked"])
        self.assertFalse(fixture.s._push_queue)


class DisconnectTests(unittest.TestCase):
    mac = "02:00:00:00:00:01"

    def setUp(self):
        f = self.fixture = test_radio.RadioTrials()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.c, self.s, self.key = f.c, f.s, f.key
        self.s._hardware, self.s._firmware = radio.MODEL[1:]
        self.s._ap_mac = self.c._ap_mac(self.key)
        self.s._send_control.reset_mock()
        self.event = dict(op="assoc", radio=1, wlan=2, rssi=-55, mac=self.mac)
        self.c._client_events(self.key, [self.event])
        self.c._update_presence()
        self.session = self.read()["session"]

    def call(self, method, path, **data):
        return self.fixture.api.handle(method, "/ISAPI/TPAC/V1/clients/"+self.mac+path,
                                       json.dumps(data).encode(), {})[1]

    def read(self):
        return self.call("GET", "")["diagnostics"]

    def submit(self, **patch):
        return self.call("POST", "/disconnect", **dict({"ap": self.key, "session": self.session}, **patch))

    def conflict(self, **params):
        with self.assertRaises(ApiError) as error:
            self.submit(**params)
        self.assertEqual(error.exception.status, 409)

    def send(self):
        self.assertTrue(self.read()["disconnect_available"])
        self.assertEqual(self.submit()["disconnect"]["state"], "queued")
        self.s._send_control.assert_not_called()
        self.assertTrue(self.submit()["duplicate"])
        self.c.disconnects.tick()
        self.s._send_control.assert_called_once()
        packet = self.s._send_control.call_args.args[0]
        self.assertEqual(cc.message_type(packet), 25)
        self.assertEqual(cc.elements(packet), [(18, bytes.fromhex("0106020000000001"))])
        self.assertFalse(self.s._push_queue)
        self.assertIsNone(self.s._awaiting)
        return packet[12]

    def test_result_is_not_proof_and_late_events_do_not_remove_a_reconnected_client(self):
        tx = self.send()
        ack = cc.build(26, tx, bytes.fromhex("0021000400000000"))
        for bad in (ack[:-1], ack+b"!", cc.build(26, tx+1, ack[16:]),
                    cc.build(26, tx, ack[16:]*2), cc.build(26, tx, b""), ack[:9]+b"\x33\xdd"+ack[11:]):
            self.s._answer_control(bad)
            self.assertEqual(self.read()["disconnect"]["state"], "sent")
        self.s._answer_control(ack)
        self.assertEqual(self.read()["disconnect"]["state"], "accepted")
        self.assertTrue(self.read()["online"])
        self.assertTrue(self.submit()["duplicate"])
        self.c._client_events(self.key, [dict(self.event, op="disassoc", wlan=3)])
        self.assertEqual(self.read()["disconnect"]["state"], "accepted")
        self.c._client_events(self.key, [dict(self.event, op="disassoc")])
        self.assertEqual(self.read()["disconnect"]["state"], "left")
        self.conflict()
        self.c._client_events(self.key, [self.event])
        self.assertNotEqual(self.read()["session"], self.session)
        self.conflict()
        self.assertEqual(self.read()["disconnect"]["state"], "reconnected")
        self.s._answer_control(ack)
        self.s._send_control.assert_called_once()
        logs = [r for r in self.c.history(20)["events"] if r["event"] == "client_disconnect"]
        self.assertEqual([r["data"]["state"] for r in logs], ["sent", "left", "reconnected"])
        self.assertNotIn(self.session, json.dumps(logs))

    def test_short_reconnect_keeps_presence_and_takes_terminal_evidence(self):
        from test_regressions import make_controller
        events = [dict(self.event, op="disassoc"), self.event]
        self.c._client_events(self.key, events)
        self.c._confirm_departures()
        self.c._update_presence()
        current = self.read()
        self.assertTrue(current["online"])
        self.assertNotEqual(current["session"], self.session)
        timeline = self.call("GET", "/sessions")["events"]
        self.assertEqual([e["event"] for e in timeline], ["joined", "reconnected"])
        last = timeline[-1]
        self.assertEqual((last["previous_ap"], last["ap"]), (self.key, self.key))
        self.assertIsNone(last["interruption_ms"])
        now = int(time.time())
        self.c.operations.request("station_reading", dict(mac=self.mac, ap=self.key, session=current["session"],
                                  at=now, source="station_monitor", transition_at=last["timestamp"],
                                  interruption_ms=0, probe_interval_ms=250))
        stored = make_controller(self.fixture.state).history(50)["events"]
        entry = diag.timeline(stored, self.mac)[-1]
        self.assertEqual((entry["event"], entry["interruption_ms"], entry["probe_interval_ms"]),
                         ("reconnected", 0, 250))
        self.assertNotIn(current["session"], json.dumps(stored))

    def test_replayed_assoc_stale_departure_and_other_band_are_not_quick_reconnects(self):
        self.c._client_events(self.key, [self.event, dict(self.event, op="disassoc", radio=2), self.event])
        self.c._update_presence()
        self.c._client_events(self.key, [dict(self.event, op="disassoc")])
        self.c._client_events(self.key, [dict(self.event, radio=2, wlan=1)])
        self.c._update_presence()
        events = self.call("GET", "/sessions")["events"]
        self.assertFalse(any(e["event"] == "reconnected" for e in events))
        self.assertEqual(len(events), 2)
        self.assertEqual(events[-1]["radio"], 2)

    def test_revalidate_before_send_on_roam_rejoin_and_same_ap_band_change(self):
        for action in ("roam", "band", "rejoin", "leave", "admitting", "busy", "stale"):
            with self.subTest(action=action):
                self.c._client_events(self.key, [self.event])
                self.session = self.read()["session"]
                self.submit()
                if action == "roam":
                    self.c._client_events("other", [self.event])
                elif action == "band":
                    self.c._client_events(self.key, [dict(self.event, radio=2, wlan=1)])
                elif action == "rejoin":
                    self.s.station_epoch = object()
                elif action == "leave":
                    self.c._client_events(self.key, [dict(self.event, op="disassoc")])
                elif action == "admitting":
                    self.s._associations.pending[self.mac] = (time.monotonic()+5, self.event)
                elif action == "busy":
                    self.s._verify_pair = True
                else:
                    self.c.disconnects.active[self.key].deadline = time.monotonic()-1
                self.c.disconnects.tick()
                self.assertEqual(self.c.disconnects.last[self.mac].state, "cancelled")
                self.s._send_control.assert_not_called()
                self.s._verify_pair = False
                self.s._associations.pending.clear()
                self.s.station_epoch = object()

    def test_ap_reports_departure_before_ack_and_client_reconnects_on_the_same_radio(self):
        self.s._on_stations = lambda rows: self.c._client_events(self.key, rows)
        self.submit()
        self.c._next_bridge_check = float("inf")
        self.c._maintenance()
        self.s._send_control.assert_called_once()
        tx = self.s._send_control.call_args.args[0][12]
        address = bytes.fromhex(self.mac.replace(":", ""))

        def report(kind, value):
            field = cc.VENDOR_ID + kind.to_bytes(4, "big") + len(value).to_bytes(2, "big") + value
            self.s._answer_control(cc.build(9, 45+kind, test_radio.wp._tlv(37, field)))

        client = bytes((1, 2)) + address
        report(stations.STA_DISASSOC, client)
        self.assertEqual(self.call("GET", "/sessions")["disconnect"]["state"], "left")
        self.s._answer_control(cc.build(26, tx, bytes.fromhex("0021000400000000")))
        self.assertEqual(self.read()["disconnect"]["result"], 0)
        self.assertEqual(self.read()["disconnect"]["state"], "left")
        report(stations.STA_ASSOC, client + (-54).to_bytes(4, "big", signed=True) + bytes(4))
        self.assertEqual(self.read()["disconnect"]["state"], "left")
        report(73, bytes(41) + address + bytes(54))
        self.assertEqual(self.read()["disconnect"]["state"], "reconnected")
        self.assertNotEqual(self.read()["session"], self.session)
        self.assertEqual(sum(a.args[0][11] == 25 for a in self.s._send_control.call_args_list), 1)
        self.assertEqual(self.call("GET", "/sessions")["events"][-1]["event"], "reconnected")

    def test_a_quiet_client_cannot_refresh_an_old_request_with_ip_alone(self):
        self.send()
        item = self.c.disconnects.last[self.mac]
        item.deadline = time.monotonic() - 180
        self.c.disconnects.prune_at = 0
        table = self.c._stations
        table._by_ap[self.key][self.mac]["_observed"] -= 180
        self.c._client_events(self.key, [dict(self.event, op="ip", ip="192.0.2.7")])
        self.c.disconnects.tick()
        self.conflict()
        self.c._client_events(self.key, [dict(self.event, op="signal")])
        self.assertTrue(self.submit()["duplicate"])
        self.assertEqual(self.read()["disconnect"]["state"], "unconfirmed")
        self.s._send_control.assert_called_once()

    def test_transport_errors_do_not_retry_or_escape_the_controller_loop(self):
        self.submit()
        self.s._send_control.side_effect = RuntimeError("closed")
        with self.assertLogs("tpac.client_disconnect", level="ERROR"):
            self.c.disconnects.tick()
        self.c.disconnects.tick()
        self.s._send_control.assert_called_once()
        self.assertEqual(self.read()["disconnect"]["state"], "unconfirmed")

    def test_warm_join_needs_two_consistent_inventories_and_rotates_the_token(self):
        self.s.station_epoch = object()
        self.conflict()
        now = time.monotonic()
        mac = bytes.fromhex(self.mac.replace(":", ""))
        self.fixture.survey(now-16, 51, macs=(mac,))
        self.conflict()
        self.fixture.survey(now-1, 52, macs=(mac,))
        row = self.read()
        self.assertTrue(row["disconnect_available"])
        self.assertNotEqual(row["session"], self.session)
        self.conflict()
        self.session = row["session"]
        self.submit()
        self.fixture.station_counts(time.monotonic(), (0, 0))
        self.c.disconnects.tick()
        self.assertEqual(self.read()["disconnect"]["state"], "cancelled")
        self.assertFalse(any(a.args[0][11] == 25 for a in self.s._send_control.call_args_list))

    def test_timeout_never_resends_and_rejection_does_not_mark_a_client_offline(self):
        self.send()
        self.c.disconnects.active[self.key].deadline = time.monotonic()-1
        self.c.disconnects.tick()
        self.assertEqual(self.submit()["disconnect"]["state"], "unconfirmed")
        self.c.disconnects.tick()
        self.s._send_control.assert_called_once()
        self.s._send_control.reset_mock()
        self.c._client_events(self.key, [dict(self.event, op="disassoc"), self.event])
        self.session = self.read()["session"]
        tx = self.send()
        self.s._answer_control(cc.build(26, tx, bytes.fromhex("0021000400000003")))
        status = self.read()
        self.assertTrue(status["online"])
        self.assertEqual(status["disconnect"]["state"], "rejected")
        self.assertEqual(status["disconnect"]["result"], 3)

    def test_target_is_derived_and_cannot_be_forged_or_restored(self):
        for patch in ({"ap": "other"}, {"session": "old"}, {"ap": []}, {"session": {}}):
            self.conflict(**patch)
        for patch in ({"radio": 2}, {"mac": "02:00:00:00:00:ff"}, {"force": True}):
            with self.assertRaises(ApiError) as error:
                self.submit(**patch)
            self.assertEqual(error.exception.status, 400)
        with self.assertRaises(ValueError):
            diag.dispatch(self.fixture.api, "disconnect", dict(mac=self.mac, ap=self.key, session=self.session))
        self.s._firmware = "unreviewed"
        self.conflict()
        self.s._firmware = radio.MODEL[2]
        self.c._ip_identity[self.s.remote[0]] = "another"
        self.conflict()
        self.c._ip_identity[self.s.remote[0]] = self.key
        self.s.last_seen -= 3600
        self.conflict()
        self.s.last_seen = time.monotonic()
        self.c._adopted.clear()
        self.conflict()
        self.c._adopted.add(self.key)
        saved = json.loads(json.dumps(self.c._stations.export()))
        self.c._stations.load(saved)
        self.c._client_events(self.key, [dict(self.event, op="ip", ip="192.0.2.1")])
        self.conflict()
        self.c._client_events(self.key, [self.event])
        self.assertNotEqual(self.session, self.read()["session"])
        self.conflict()
        self.s._send_control.assert_not_called()

    def test_admin_only_and_single_unicast_target(self):
        base = Path(__file__).resolve().parents[1] / "luci-app-tpac/root/usr"
        acl = json.loads((base/"share/rpcd/acl.d/luci-app-tpac.json").read_text())["luci-app-tpac"]
        self.assertNotIn("client_disconnect", acl["read"]["ubus"]["tpac"])
        self.assertIn("client_disconnect", acl["write"]["ubus"]["tpac"])
        for bad in (bytes(6), b"\xff"*6, b"\x01"+bytes(5), b"short", b"\x02"*12):
            with self.assertRaises(ValueError):
                cc.delete_station(128, 1, bad)
        with self.assertRaises(ValueError):
            cc.delete_station(128, 0, b"\x02"*6)


if __name__ == "__main__":
    unittest.main()
