#!/usr/bin/env python3
import csv
import io
import json
import time
import unittest

import test_radio
from test_regressions import ApiError
from tpac import diagnostics as diag, stations, client_address


class Diagnostics(unittest.TestCase):
    mac = "02:00:00:00:00:01"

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

    def test_api_refuses_disconnect_and_never_guesses_bssid(self):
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


if __name__ == "__main__":
    unittest.main()
