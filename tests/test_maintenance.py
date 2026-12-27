"""AP management wire, capability, persistence, and session lifecycle tests."""
import json
import time
import unittest
from unittest import mock

import test_radio
from test_regressions import ApiError, make_controller
from tpac import capwap_control as cc, control, diagnostics, maintenance, tls


class ConnectionSettings(unittest.TestCase):
    def setUp(self):
        fixture = self.fixture = test_radio.RadioTrials()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.key, self.c, self.s = fixture.key, fixture.c, fixture.s
        self.ops = self.c.operations

    def state(self):
        return self.fixture.state_of_ap()["ap_maintenance"]

    def change(self, **changes):
        payload = dict(action="ap_maintenance", payload=dict(identity=self.key, **changes))
        return self.fixture.api.handle("POST", "/ISAPI/TPAC/V1/operations", json.dumps(payload).encode(), {})[1]

    def confirm(self, **changes):
        txid = self.change(**changes)["transaction"]
        self.s.tick()
        self.s._answer_control(test_radio.ack(txid))

    def test_steering_join_live_and_reset(self):
        value = dict(enabled=False, threshold=40, difference=8, failures=0)
        element = bytes.fromhex("000000000000003a000400280800")
        self.assertEqual(cc.elements(maintenance.update(123, dict(steering=value))), [(37, element)])
        self.confirm(steering=value)
        self.assertEqual(self.state()["settings"]["steering"], value)
        reply = self.s.maintenance.configure(cc.CONFIG_STATUS_RESPONSE_TEMPLATE, maintenance.for_join(self.ops, self.key))
        self.assertIn((37, element), cc.elements(reply))
        seq = control.ConfigSequence()
        seq.override_steering(maintenance.steering(value))
        seq.use_legacy_radio()
        self.assertEqual([v for m in seq._pending for t, v in cc.elements(m)
                          if t == 37 and v[6:8].hex() == "003a"], [element])
        self.confirm(steering=None)
        self.assertNotIn("steering", self.state()["settings"])
        self.assertEqual(maintenance.steering(None)[-4:], bytes([1, 20, 4, 10]))

    def test_steering_bounds(self):
        for bad in (dict(enabled=1), dict(threshold=1), dict(threshold=41), dict(difference=0),
                    dict(difference=9), dict(failures=-1), dict(failures=101), dict(failures=True), dict(other=1)):
            with self.assertRaises(ApiError):
                self.change(steering={**maintenance.STEERING, **bad})
        self.assertIsNone(self.s.maintenance.request)

    def test_default_and_wire_layout(self):
        reply = cc.CONFIG_STATUS_RESPONSE_TEMPLATE
        conn = self.s.maintenance
        self.assertEqual(conn.configure(reply, {}), reply)
        self.assertEqual(self.state()["settings"], {})
        self.assertIsNone(self.state()["offline_management"])
        self.assertEqual(cc.elements(maintenance.update(120, dict(keepalive=20))), [(12, b"\x14\x14")])
        self.assertEqual(cc.elements(maintenance.update(121, dict(keepalive=80))), [(12, b"\x14\x50")])
        for value, flag in ((False, 0), (True, 1), (None, 0)):
            wire = maintenance.update(122, dict(offline_selfmanage=value))
            self.assertTrue(control.is_well_formed(wire))
            self.assertEqual(cc.elements(wire), [(37, bytes.fromhex("000000000000003c0018") +
                                                bytes(3) + bytes([flag, 0, 0, 0, 30]) + bytes(16))])
        self.assertEqual(cc.elements(maintenance.update(120, dict(keepalive=None))), [(12, b"\x14\x1e")])

    def test_reject_non_integer_unknown_and_unsupported(self):
        for value in (False, True, 19, 81, 0, 20.0, "30", {}, []):
            with self.assertRaises(ApiError):
                self.change(keepalive=value)
        for value in (0, 1, "on", "off", [], {}):
            with self.assertRaises(ApiError):
                self.change(offline_selfmanage=value)
        for data in ({}, {"rssi_interval": 300}, {"keepalive": 30, "client_keepalive": 1}):
            with self.assertRaises(ApiError):
                self.change(**data)
        self.assertTrue(diagnostics.capabilities(self.c)["devices"][0]["features"]["keepalive"]["writable"])
        self.c._devices[self.key]["firmware"] = "unverified"
        self.assertFalse(self.state()["supported"])
        self.assertFalse(diagnostics.capabilities(self.c)["devices"][0]["features"]["offline_mode"]["writable"])
        self.assertFalse(self.ops.measurements()["devices"][0]["keepalive_writable"])
        with self.assertRaises(ApiError):
            self.change(keepalive=40)
        self.assertIsNone(self.s.maintenance.request)

    def test_exact_ack_persistence_and_partial_clear(self):
        requested = dict(keepalive=70, offline_selfmanage=True)
        pending = self.change(**requested)
        self.assertEqual(pending["status"], "pending")
        self.assertEqual(self.state()["status"], "pending")
        self.assertFalse(self.s.reboot(1))
        self.assertFalse(self.s.factory_reset(2))
        self.assertFalse(self.s.queue_ports(b"busy"))
        self.assertFalse(self.s.can_update_pair())
        with self.assertRaises(ApiError):
            self.change(keepalive=35)
        tx = pending["transaction"]
        self.s.tick()
        self.s._send_control.assert_called_with(maintenance.update(tx, requested))
        for frame in (test_radio.ack(tx+1), test_radio.ack(tx)[:-1],
                      cc.build(8, tx, test_radio.ack(tx)[16:]*2), cc.build(10, tx, b"")):
            self.s._answer_control(frame)
            self.assertEqual(self.state()["settings"], {})
            self.assertEqual(self.state()["status"], "pending")
        self.s._answer_control(test_radio.ack(tx))
        self.assertEqual(self.state()["status"], "confirmed")
        self.assertEqual(self.state()["settings"], requested)
        self.assertIsNone(self.state()["offline_management"])
        self.assertEqual(self.c._apply_status_locked(self.key), "confirmed")
        self.assertEqual(maintenance.session_ttl(self.s, 120), 280)
        restored = make_controller(self.fixture.state)
        self.assertEqual(restored.operations.state["ap_maintenance"][self.key], requested)
        self.confirm(keepalive=None)
        self.assertEqual(self.state()["settings"], dict(offline_selfmanage=True))
        self.assertEqual(maintenance.session_ttl(self.s, 120), 120)
        self.confirm(offline_selfmanage=None)
        self.assertEqual(self.ops.state["ap_maintenance"], {})

    def test_join_keeps_ports_and_skips_unknown_firmware(self):
        self.confirm(keepalive=60, offline_selfmanage=False)
        self.s._port_vlans_for = lambda: [208, 0, 0, 0]
        self.s._maintenance_for = lambda: maintenance.for_join(self.ops, self.key)
        packet = cc.build(cc.CONFIG_STATUS_REQUEST, 34, b"")
        plain = control.response_for(packet, legacy=True, port_vlans=[208, 0, 0, 0])
        self.s._answer_control(packet)
        reply = self.s._send_control.call_args[0][0]
        self.assertTrue(control.is_well_formed(reply))
        self.assertEqual((cc.message_type(reply), cc.transaction_id(reply)), (6,34))
        expected = [(k, b"\x14\x3c" if k == 12 else v) for k, v in cc.elements(plain)]
        self.assertEqual(cc.elements(reply), expected + cc.elements(maintenance.update(34, dict(offline_selfmanage=False))))
        self.assertEqual(self.state()["status"], "sent")
        self.c._devices[self.key]["hardware"] = "9"
        self.s._answer_control(packet)
        self.s._send_control.assert_called_with(plain)

    def test_negative_missing_timeout_and_storage_failure(self):
        self.confirm(keepalive=40)
        for bad in ("negative", "missing", "timeout", "unsaved"):
            tx = self.change(keepalive=80)["transaction"]
            self.s.tick()
            if bad == "timeout":
                self.s._awaiting_tries = tls.CONFIG_RETRIES
                self.s._awaiting_at -= 100
                self.s.tick()
            elif bad == "unsaved":
                with mock.patch.object(self.c, "_save_state", side_effect=OSError("full")):
                    self.s._answer_control(test_radio.ack(tx))
            elif bad == "missing":
                self.s._answer_control(cc.build(cc.CONFIG_UPDATE_RESPONSE, tx, b""))
            else:
                self.s._answer_control(test_radio.ack(tx, 2))
            self.assertEqual(self.state()["settings"], {"keepalive": 40})
            self.assertEqual(self.state()["status"], bad if bad in ("timeout","unsaved") else "failed")
            self.assertEqual(self.c._apply_status_locked(self.key), "confirmed")
            self.assertTrue(self.s.can_update_pair())
            self.s._answer_control(test_radio.ack(tx))
            self.assertEqual(self.state()["settings"], {"keepalive": 40})

    def test_guard_session_and_rejoin(self):
        self.s._push_queue.append(b"busy")
        with self.assertRaises(ApiError):
            self.change(keepalive=45)
        self.s._push_queue.clear()
        self.s.established = False
        with self.assertRaises(ApiError):
            self.change(keepalive=45)
        self.s.established = True
        tx = self.change(keepalive=45)["transaction"]
        self.s.tick()
        self.c._sessions.pop(self.s.remote)
        self.s._answer_control(test_radio.ack(tx))
        self.assertFalse(self.ops.state["ap_maintenance"])

    def test_recent_contacts_duplicates_and_observed_intervals(self):
        with mock.patch("tpac.maintenance.time.monotonic", side_effect=[5, 35]):
            for tx in (12,12,13):
                self.s.maintenance.echo(cc.build(cc.ECHO_REQUEST, tx, b""))
        self.assertEqual(self.state()["echo_interval"], 30)
        now = int(time.time())
        for i in range(6):
            self.c.record(self.key, "dtls_established", "Control channel established", at=now-120+i)
        self.c.record(self.key, "channel_timeout", "Control channel timed out", at=now-10)
        self.c._devices[self.key]["last_report"] = now-60
        self.s.established = False
        info = self.state()
        self.assertEqual(len(info["history"]), 4)
        self.assertEqual(info["history"][0]["event"], "channel_timeout")
        self.assertEqual(info["last_contact"], now-60)
        self.assertGreaterEqual(info["since_contact"], 60)
        self.assertIsNone(info["echo_interval"])

    def test_forget_and_invalid_persistence(self):
        self.confirm(keepalive=77)
        self.c.forget(self.key)
        self.assertNotIn(self.key, self.ops.state["ap_maintenance"])
        self.ops.load(dict(self.ops.dump(), ap_maintenance={self.key: {"keepalive": 0}}))
        self.assertTrue(self.ops._error)
        self.assertEqual(maintenance.for_join(self.ops, self.key), {})


if __name__ == "__main__":
    unittest.main()
