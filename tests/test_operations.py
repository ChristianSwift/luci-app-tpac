#!/usr/bin/env python3
"""Fleet operations regressions, using the same simulated WTP as the radio tests."""
import copy
from datetime import datetime
import json
import time
import unittest
from unittest import mock

import test_radio
from test_regressions import make_controller, ApiError
from tpac import fleet, tuning, radio, wifi_profile as wp


class Fleet(unittest.TestCase):
    def setUp(self):
        x = self.fixture = test_radio.RadioTrials()
        x.setUp()
        self.addCleanup(x.doCleanups)
        self.key = x.key
        self.c = x.c
        self.ops = self.c.operations
        self.c._led[self.key] = "on"
        self.ops._clock_ready = lambda: True

    def call(self, action, **opts):
        return self.ops.request(action, opts)

    def api(self, method, path, **args):
        return self.fixture.api.handle(method, "/ISAPI/TPAC/V1/" + path, json.dumps(args).encode(), {})[1]

    def preview(self, *changes, **opts):
        return self.call("preview", revision=self.ops.rev, changes=list(changes), **opts)

    def group(self, **settings):
        return dict(kind="groups", id="west", value=dict(name="West", members=[self.key], settings=settings))

    def single(self, **settings):
        return dict(kind="overrides", id=self.key, value=settings)

    def save(self, *edits):
        p = self.preview(*edits)
        return self.call("save", preview=p["id"])

    def start(self, plan, request_id="start-1"):
        return self.call("start", preview=plan["id"], key=request_id)

    def test_empty_upgrade_no_commands(self):
        c = self.c
        with mock.patch.object(c, "_save_state") as save:
            status = self.call("status")
            plan = self.preview()
            self.ops.tick()
            self.assertEqual(plan["counts"], {"unchanged": 1})
            self.assertEqual(status["revision"], 0)
            self.assertFalse(self.fixture.s._push_queue)
            save.assert_not_called()
        for key in ("password24", "password5", "password208", "token"):
            self.assertNotIn(key, json.dumps([plan, status]))

    def test_templates_override_sources_and_move(self):
        model = dict(kind="templates", id="wall", value=dict(name="wall", model=radio.MODEL[0],
                     settings=dict(radios={"2": {"width": 80, "power": 18}})))
        group = self.group(radios={"2": {"width": 40}})
        single = self.single(radios={"2": {"width": 20}, "1": {"reject": 0}}, led=False)
        self.save(model, group, single)
        row = self.preview()["rows"][0]
        self.assertEqual(row["effective"]["radio/2/width"], 20)
        self.assertEqual(row["sources"]["radio/2/power"], "template/wall")
        self.assertIs(row["effective"]["led"], False)
        self.assertEqual(row["effective"]["radio/1/reject"], 0)
        row = self.preview(self.single())["rows"][0]
        self.assertEqual(row["effective"]["radio/2/width"], 40)
        other = dict(kind="groups", id="east", value=dict(name="East", members=[self.key]))
        with self.assertRaises(ValueError):
            self.preview(other)
        row = self.preview(dict(other, move=True), self.single())["rows"][0]
        self.assertEqual((row["previous_group"], row["group"]), ("west", "east"))
        self.assertEqual(row["effective"]["radio/2/width"], 80)
        self.assertEqual(fleet.member_of(self.ops.cfg, self.key), "west")
        with self.assertRaises(ValueError):
            self.preview(dict(kind="groups", id="west", remove=True))

    def test_model_conflict_and_unknown_hardware(self):
        a = dict(name="a", model=radio.MODEL[0], settings=dict(led=False))
        self.assertEqual(self.preview(*[dict(kind="templates", id=k, value=dict(a, name=k))
                                        for k in ("a", "b")])["counts"], {"conflict": 1})
        self.c._devices[self.key]["model"] = "unknown"
        self.assertEqual(self.preview(self.group())["counts"], {"unchanged": 1})
        self.assertEqual(self.preview(self.group(led=False))["counts"], {"unsupported": 1})

    def test_config_revision_and_idempotence(self):
        plan = self.preview(self.group())
        other = self.preview(self.single(led=False))
        self.call("save", preview=plan["id"])
        with self.assertRaises(ValueError):
            self.start(other)
        plan = self.preview(self.single(led=False))
        job = self.start(plan)
        self.assertEqual(job["state"], "sent")
        self.assertEqual(self.start(plan), job)
        self.assertEqual(len(self.fixture.s._push_queue), 1)
        self.assertFalse(self.c.set_led(self.key, True))
        self.assertFalse(self.c.reboot(self.key))
        with self.assertRaises(ValueError):
            self.c.forget(self.key)
        self.c._set_led(self.key, "off")
        self.ops.tick()
        self.assertEqual(self.call("job", job=job["id"])["state"], "completed")
        self.assertEqual(self.preview()["counts"], {"unchanged": 1})
        clear = self.preview(self.single())
        self.assertTrue(clear["rows"][0]["steps"][0]["after"])
        undo = self.call("rollback", revision=self.ops.rev, job=job["id"])
        self.assertEqual(undo["counts"], {"ready": 1})
        self.start(undo, "undo")
        self.c._set_led(self.key, "on")
        self.ops.tick()
        self.assertEqual(self.ops.state["jobs"][0]["state"], "completed")

    def test_stale_actual_firmware_and_expiration(self):
        plan = self.preview(self.group(led=False))
        self.c._devices[self.key]["firmware"] = "changed"
        with self.assertRaises(ValueError):
            self.start(plan)
        self.c._devices[self.key]["firmware"] = radio.MODEL[2]
        self.ops.previews[plan["id"]]["deadline"] = 0
        with self.assertRaises(ValueError):
            self.start(plan)
        self.assertEqual(self.ops.rev, 0)
        self.assertFalse(self.fixture.s._push_queue)

    def test_unrelated_edits_do_not_deploy_staged_settings(self):
        self.save(self.group(led=False))
        self.assertEqual(self.preview()["counts"], {"ready": 1})
        empty = dict(kind="groups", id="empty", value=dict(name="Other", members=[]))
        plan = self.preview(empty)
        self.assertEqual(plan["rows"], [])
        self.assertEqual(plan["labels"]["groups"]["empty"], "Other")
        with self.assertRaisesRegex(ValueError, "No applicable changes"):
            self.start(plan)
        self.assertFalse(self.fixture.s._push_queue)

    def test_no_implicit_configuration_on_reboot(self):
        plan = self.preview(self.group(led=False))
        self.start(plan)
        restored = make_controller(self.fixture.state)
        self.assertEqual(restored.operations.rev, 1)
        self.assertEqual(restored.operations.state["jobs"][0]["state"], "interrupted")
        self.assertIn(self.key, restored.operations.state["blocked"])
        with mock.patch.object(restored, "_send_led") as write:
            restored.operations.tick()
            write.assert_not_called()

    def test_radio_confirm_and_persistence(self):
        x = self.fixture
        plan = self.preview(self.group(radios={"1": {"channel": 6}}))
        job = self.start(plan)
        self.assertNotIn("token", json.dumps(job))
        x.answer()
        x.readback(ch=6)
        self.ops.tick()
        self.assertEqual(self.call("job", job=job["id"])["state"], "confirming")
        confirm = dict(job=job["id"], identity=self.key, index=0)
        with self.assertRaises(ValueError):
            self.call("confirm", **confirm)
        self.call("confirm", checked=True, **confirm)
        x.answer()
        self.ops.tick()
        self.assertEqual(self.call("job", job=job["id"])["state"], "completed")
        restored = make_controller(x.state)
        self.assertEqual(restored.radios.config(self.key)[1]["channel"], 6)
        remove = self.preview(self.group())
        self.assertEqual(remove["rows"][0]["steps"][0]["diff"]["channel"], [6, 1])

    def test_radio_cancel_restores_without_another_write(self):
        x = self.fixture
        job = self.start(self.preview(self.group(radios={"1": {"channel": 6}})))
        x.answer()
        x.readback(ch=6)
        self.ops.tick()
        self.call("cancel", job=job["id"], identity=self.key, index=0)
        x.answer()
        x.readback()
        x.answer()
        self.ops.tick()
        self.assertEqual(self.c.radios.config(self.key)[1]["channel"], 1)
        self.assertEqual(self.call("job", job=job["id"])["state"], "cancelled")

    def test_rollback_two_radios_unwinds_the_first_committed_change(self):
        x = self.fixture
        job = self.start(self.preview(self.group(radios={"1": {"channel": 6}, "2": {"channel": 44}})))
        x.answer()
        x.readback(ch=6)
        self.ops.tick()
        self.call("confirm", job=job["id"], identity=self.key, index=0, checked=True)
        x.answer()
        self.ops.tick()
        self.assertEqual(self.c.radios.config(self.key)[1]["channel"], 6)
        self.assertEqual(self.ops.queue.active()["index"], 1)
        x.answer()
        x.readback(ch=6, high=44)
        self.ops.tick()
        self.call("cancel", job=job["id"], identity=self.key, index=1)
        x.answer()
        x.readback(ch=6)
        x.answer()
        self.ops.tick()
        self.assertEqual(self.ops.queue.active()["state"], "rolling_back")
        self.assertEqual(self.ops.queue.active()["index"], 0)
        x.answer()
        x.readback()
        self.ops.tick()
        x.answer()
        self.ops.tick()
        self.assertEqual(self.call("job", job=job["id"])["state"], "cancelled")
        self.assertEqual([b["channel"] for b in self.c.radios.config(self.key).values()], [1, 36])
        self.assertFalse(self.ops.state["tracking"])

    def test_cancel_while_commit_is_in_flight(self):
        x = self.fixture
        job = self.start(self.preview(self.group(radios={"1": {"channel": 6}})))
        x.answer()
        x.readback(ch=6)
        self.ops.tick()
        self.call("confirm", job=job["id"], identity=self.key, index=0, checked=True)
        self.call("cancel", job=job["id"], identity=self.key, index=0)
        x.answer()
        self.ops.tick()
        x.answer()
        x.readback()
        self.ops.tick()
        x.answer()
        self.ops.tick()
        self.assertEqual(self.call("job", job=job["id"])["state"], "cancelled")
        self.assertEqual(self.c.radios.config(self.key)[1]["channel"], 1)

    def test_trial_never_persists_manual_led(self):
        s = dict(name="Trial", ap=self.key, on=False, days=[0], start="00:00", stop="02:00")
        self.save(dict(kind="schedules", id="test", value=s))
        plan = self.call("timer", revision=self.ops.rev, schedule="test", targets=[self.key])
        job = self.start(plan)
        self.c._set_led(self.key, "off")
        self.ops.tick()
        self.assertEqual(self.ops.queue.active()["state"], "led_trial")
        self.assertNotIn(self.key, self.c._led_desired)
        self.ops.queue.deadline = 0
        self.ops.tick()
        self.c._set_led(self.key, "on")
        self.ops.tick()
        self.assertEqual(self.call("job", job=job["id"])["state"], "completed")
        self.assertNotIn(self.key, self.c._led_desired)
        self.assertEqual(len(self.fixture.s._push_queue), 2)

    def test_clock_and_restart_preserve_only_timer_baseline(self):
        s = dict(name="Night", ap=self.key, on=False, enabled=True, days=[0], start="00:00", stop="02:00")
        self.save(dict(kind="schedules", id="night", value=s))
        self.ops._timers(datetime(2026, 12, 21, 1, 1))
        restored = make_controller(self.fixture.state)
        self.assertTrue(restored.operations.state["timers"][self.key]["base"])
        restored.operations._clock_ready = lambda: False
        self.assertIsNone(restored.operations.led_target(self.key))
        self.c._led[self.key] = "off"
        self.ops.load(restored.operations.dump())
        self.ops._timers(datetime(2026, 12, 21, 2, 2))
        self.assertEqual(len(self.fixture.s._push_queue), 2)
        self.c._led[self.key] = "on"
        self.ops._timers(datetime(2026, 12, 21, 2, 3))
        self.assertFalse(make_controller(self.fixture.state).operations.state["timers"])

    def test_no_dispatch_when_initial_journal_write_fails(self):
        plan = self.preview(self.group(led=False))
        with mock.patch.object(self.c, "_save_state", side_effect=OSError("no space")):
            with self.assertRaises(OSError):
                self.start(plan)
        self.assertFalse(self.fixture.s._push_queue)
        self.assertFalse(self.ops.state["jobs"])
        self.assertEqual(self.ops.rev, 0)
        self.assertEqual(self.start(plan)["state"], "sent")

    def test_serial_pilot_failure_retry_three_aps(self):
        c = self.c
        keys = [self.key]
        for i in (2, 3):
            k = "02:00:00:11:22:%02d" % (32 + i)
            keys.append(k)
            remote = ("192.0.2.%d" % i, 1234)
            c._adopted.add(k)
            c._device_networks[k] = copy.deepcopy(self.fixture.pair)
            c._devices[k] = dict(c._devices[self.key], identity=k, base_mac=k, source_ip=remote[0])
            c._apply_status[k] = copy.deepcopy(c._apply_status[self.key])
            session = copy.copy(self.fixture.s)
            session.remote = remote
            session._push_queue = []
            c._sessions[remote] = session
            c._led[k] = "on"
        group = self.group(led=False)
        group["value"]["members"] = keys
        job = self.start(self.preview(group))
        self.assertEqual([len(s._push_queue) for s in c._sessions.values()], [1, 0, 0])
        c._set_led(self.key, "off")
        self.ops.tick()
        self.assertEqual(self.ops.queue.active()["state"], "pilot_check")
        self.call("continue", job=job["id"], identity=self.key, index=1, checked=True)
        self.assertEqual([len(s._push_queue) for s in c._sessions.values()], [1, 1, 0])
        self.ops.queue.deadline = 0
        self.ops.tick()
        c._set_led(keys[1], "on")
        self.ops.tick()
        result = self.call("job", job=job["id"])
        self.assertEqual([r["state"] for r in result["rows"]], ["succeeded", "rolled_back", "skipped"])
        plan = self.call("retry", job=job["id"], revision=self.ops.rev)
        self.assertEqual([r["identity"] for r in plan["rows"]], keys[1:])
        self.start(plan, "retry-1")
        c._set_led(keys[1], "off")
        self.ops.tick()
        self.call("continue", job=self.ops.queue.active()["id"], identity=keys[1], index=1, checked=True)
        c._set_led(keys[2], "off")
        self.ops.tick()
        self.assertEqual([len(s._push_queue) for s in c._sessions.values()], [1, 3, 1])
        self.assertEqual(self.ops.state["jobs"][0]["state"], "completed")

    def test_led_schedule_midnight_and_precedence(self):
        schedule = dict(name="Night", group="west", enabled=True, on=False, days=[6],
                        start="22:00", stop="07:00")
        edit = dict(kind="schedules", id="night", value=schedule)
        self.save(self.group(), edit)
        before = datetime(2026, 12, 20, 21, 59)
        now = datetime(2026, 12, 21, 1, 0)
        stop = datetime(2026, 12, 21, 7, 0)
        self.assertFalse(fleet.active(schedule, before))
        self.assertTrue(fleet.active(schedule, now))
        self.assertEqual(fleet.next_change(schedule, now), int(stop.timestamp()))
        self.assertFalse(fleet.active(schedule, stop))
        with self.assertRaisesRegex(ValueError, "overlap"):
            self.preview(dict(edit, id="bad", value=dict(schedule, on=True, days=[0], start="05:30")))
        with mock.patch.object(self.c, "_send_led", return_value=True) as send:
            self.ops._clock_ready = lambda: False
            self.ops._timers(now)
            send.assert_not_called()
            self.ops._clock_ready = lambda: True
            self.ops._timers(now)
            self.ops._timers(now)
            send.assert_called_once_with(self.key, False)
            self.c._led[self.key] = "off"
            self.ops._timers(stop)
            send.assert_called_with(self.key, True)
            self.c._led[self.key] = "on"
            self.ops._timers(stop)
            self.save(self.single(led=True))
            self.ops._timers(now)
            self.assertEqual(send.call_count, 2)


    def test_bind_preserves_existing_and_does_not_leak_psk(self):
        self.c.profiles.save("Staff", dict(self.fixture.pair))
        self.c._device_profile[self.key] = ["default", "Staff"]
        self.c.profiles.save("Lobby", {"radio1_wlan4": wp.WifiNetwork("Lobby", "guest-secret", vlan=208)})
        p = self.preview(self.group(profiles={"Lobby": True}))
        self.assertNotIn("guest-secret", json.dumps(p))
        row = p["rows"][0]
        self.assertEqual(row["next_profiles"], ["default", "Staff", "Lobby"])
        self.assertIn("Lobby", [n["ssid"] for n in row["next_ssids"]])
        self.assertEqual(row["state"], "ready", row)
        self.c._auto_bind.add("Lobby")
        p = self.preview(self.group(profiles={"Lobby": False}))
        self.assertEqual(p["rows"][0]["reason"], fleet.AUTO)

    def test_slot_conflict(self):
        networks = {k: wp.WifiNetwork(k, "test-private") for k, slot in wp.SLOT_BY_NAME.items() if slot.radio_id == 1}
        self.c.profiles.save("Many", networks)
        with mock.patch.object(self.c.radios, "slot_limits", return_value={"2.4": 1, "5": 1}):
            plan = self.preview(self.group(profiles={"Many": True}))
        self.assertEqual(plan["counts"], {"conflict": 1})
        self.assertFalse(self.fixture.s._push_queue)

    def test_offline_and_selective_retry(self):
        peer = "02:00:00:00:00:aa"
        self.c._adopted.add(peer)
        self.c._devices[peer] = dict(self.c._devices[self.key], identity=peer, source_ip="192.0.2.55", base_mac=peer)
        self.c._led[peer] = "on"
        group = self.group(led=False)
        group["value"]["members"].append(peer)
        p = self.preview(group)
        self.assertEqual(p["counts"], dict(ready=1, offline=1))
        job = self.start(p)
        self.c._set_led(self.key, "off")
        self.ops.tick()
        self.assertEqual(self.call("job", job=job["id"])["state"], "partial")
        p = self.call("retry", job=job["id"], revision=self.ops.rev)
        self.assertEqual([r["identity"] for r in p["rows"]], [peer])
        self.assertEqual(p["counts"], {"offline": 1})

    def test_adoption_guard_and_copy(self):
        group = self.group()
        group["value"].update(auto_model=radio.MODEL[0], members=[])
        self.save(group)
        other = "02:00:00:00:00:bb"
        self.c._devices[other] = dict(self.c._devices[self.key], identity=other, base_mac=other, source_ip="192.0.2.56")
        self.c.adopt(other)
        self.assertEqual(fleet.member_of(self.ops.cfg, other), "west")
        self.c.forget(other)
        self.c.adopt(other)
        self.assertIsNone(fleet.member_of(self.ops.cfg, other))
        copied = self.call("copy", identity=self.key, name="New", fields={"2": ["channel"]})
        self.assertEqual(copied["template"]["settings"], {"radios": {"2": {"channel": 36}}})
        self.assertNotIn("identity", json.dumps(copied))

    def test_first_assignment_requires_explicit_opt_in_verified_model_and_fresh_preview(self):
        group = self.group(profiles={"Lobby": True}, radios={"1": {"channel": 6}})
        group["value"].update(auto_model=radio.MODEL[0], members=[])
        self.c.profiles.save("Lobby", {"radio1_wlan4": wp.WifiNetwork("Lobby", "guest-secret", vlan=208)})
        self.save(group)
        other = "02:00:00:00:00:bb"
        self.c._devices[other] = dict(self.c._devices[self.key], identity=other, base_mac=other, source_ip="192.0.2.56")
        dry = self.api("POST", "adopt/preview", identity=other)
        self.assertNotIn("Lobby", dry["profiles"])
        group["value"]["bind_on_adopt"] = True
        self.save(group)
        with self.assertRaises(ValueError):
            self.c.adopt(other, preview=dry["preview"])
        self.assertNotIn(other, self.c._adopted)
        self.assertFalse(self.ops.cfg["groups"]["west"]["members"])
        dry = self.call("enrollment", identity=other)
        self.assertEqual(dry["group"], "west")
        self.assertIn("Lobby", dry["profiles"])
        self.assertIn("radio/1/channel", dry["deferred"])
        self.assertNotIn("guest-secret", json.dumps(dry))
        self.c.adopt(other, preview=dry["preview"])
        self.assertIn("Lobby", self.c._device_profile[other])
        self.assertEqual(self.c.radios.config(other)[1]["channel"], 1)
        self.c.forget(other)
        self.c.adopt(other)
        self.assertNotIn("Lobby", self.c._device_profile[other])
        self.assertEqual(self.ops.state["enroll"][other], "review")

    def test_api_alias_and_acl(self):
        plan = self.api("POST", "groups", revision=0, value={"name": "First", "members": [self.key]})
        self.assertEqual(self.api("GET", "groups")["items"], {})
        self.api("POST", "plans/save", preview=plan["id"])
        self.assertEqual(self.api("GET", "groups/"+plan["resource_id"])["items"]["name"], "First")
        with self.assertRaises(ApiError) as err:
            self.api("POST", "plans/preview", revision=0)
        self.assertEqual(err.exception.status, 409)
        self.assertEqual(self.api("GET", "operations")["revision"], 1)
        self.assertIn("metrics", self.api("GET", "radio/measurements")["devices"][0]["radios"][0])
        for route in ("groups", "jobs", "operations", "optimization/preview"):
            with self.assertRaises(ApiError) as err:
                self.fixture.api.token = "test"
                self.api("GET", route)
            self.assertEqual(err.exception.status, 401)

    def test_measurements_and_locked_fields(self):
        self.save(self.group(policies={"1": dict(channel="auto", power="manual", interval=30)}))
        self.ops._scheduled_preview(1)
        self.assertEqual(len(self.ops.state["history"]), 1)
        self.assertFalse(self.fixture.s._push_queue)
        self.assertEqual(self.call("optimize", revision=self.ops.rev)["counts"], {"unchanged": 1})
        now = int(time.time())
        sample = dict(source="survey", at=now-1, identity=self.key, number=1, window=30,
                      count=5, neighbors=[], busy={"1": 95, "6": 10})
        self.call("ingest", **sample)
        plan = self.call("optimize", revision=self.ops.rev)
        self.assertEqual(plan["rows"][0]["steps"][0]["diff"], {"channel": [1, 6]})
        self.call("ingest", **dict(sample, at=now, busy={"1": 95}))
        with self.assertRaises(ValueError):
            self.start(plan)
        for patch in (dict(at=now-500), dict(at=now+5), dict(count=True), dict(noise={"1": float("nan")}),
                      dict(busy={"6": 101}), dict(number=2), dict(neighbors=[dict(channel=1, width=80, rssi=-50)])):
            with self.assertRaises(ValueError):
                self.call("ingest", **dict(sample, **patch))
        self.assertEqual(self.call("optimize", revision=self.ops.rev)["counts"], {"unchanged": 1})

    def test_window_evidence_duplicate_overlap_and_budget(self):
        window = dict(start="23:30", stop="04:30", days=list(range(7)))
        policy = dict(channel="auto", maintenance=window)
        self.save(self.group(policies={"1": policy}))
        now = int(time.time())
        sample = dict(source="survey", identity=self.key, number=1, window=30, count=5, neighbors=[],
                      busy={"1": 95, "6": 10})
        for seconds in (92, 92, 91, 60, 30):
            self.call("ingest", **sample, at=now-seconds)
        def guard():
            return self.call("measurements")["devices"][0]["radios"][0]["guard"]
        self.assertEqual(guard()["windows"], 3)
        self.assertEqual(guard()["maintenance"], window)
        self.assertFalse(guard()["eligible"])
        self.assertFalse(self.fixture.s._push_queue)
        plan = self.call("optimize", revision=self.ops.rev)
        self.start(plan)
        self.assertEqual(guard()["windows"], 0)
        self.assertIn("cooldown", guard()["reasons"])
        self.assertEqual(len(make_controller(self.fixture.state).operations.state["attempts"][self.key]["1"]), 1)
        with self.assertRaises(ValueError):
            self.preview(self.group(policies={"1": dict(policy, maintenance=dict(window, days=[7]))}))

    def test_missing_measurement_is_not_zero(self):
        out = self.call("measurements")["devices"][0]
        self.assertTrue(out["capabilities"]["busy"]["local"])
        self.assertIsNone(out["capabilities"]["busy"]["upload"])
        busy = next(m for m in out["radios"][0]["metrics"] if m["field"] == "busy")
        self.assertEqual((busy["value"], busy["state"]), (None, "missing"))

    def test_invalid_config_and_silent_overwrites(self):
        for value in ([1], {"led": 1}, {"radios": {"2": {"power": False}}}, {"password": "x"},
                      {"policies": {"1": {"power": True}}}, {"profiles": {"default": False}}):
            with self.assertRaises(ValueError):
                self.preview(dict(kind="overrides", id=self.key, value=value))
        self.assertEqual(self.ops.rev, 0)

    def test_unavailable_trial_does_not_invite_retry_loop(self):
        self.c._policies[self.key] = {"sync": True}
        plan = self.preview(self.group(led=False))
        self.assertEqual(plan["counts"], dict(conflict=1))
        with self.assertRaises(ValueError):
            self.start(plan)
        self.assertFalse(self.fixture.s._push_queue)


class Tuning(unittest.TestCase):
    def setUp(self):
        self.now = 10000
        self.row = dict(radio_id=2, can_apply=True, observed_at=self.now,
                        desired=radio.defaults(2), observed=dict(mode=9, channel=36, power=20),
                        allowed=radio.choices(2))
        self.data = dict(at=self.now, neighbors=[], busy={"36": 100, "40": 100, "44": 0, "48": 0})

    def choose(self, **policy):
        return tuning.choose(self.row, policy, self.data, self.now, {})

    def test_same_block_then_explicit_narrowing(self):
        choice = self.choose(channel="auto")
        self.assertEqual(choice["patch"], {})
        self.assertIn("one_block", choice["reasons"])
        choice = self.choose(channel="auto", allow_width=True)
        self.assertEqual(choice["patch"], {"channel": 44, "width": 40})
        self.assertIn("lower_capacity", choice["reasons"])
        self.assertFalse(self.choose(channel="auto", allow_width=True, frozen=True)["patch"])

    def test_coverage_requires_uplink_and_overlap(self):
        self.assertFalse(self.choose(power="auto")["patch"])
        self.data.update(coverage=dict(edge=-59, minimum=-67, uplink=-76, channel=36, power=20, points=3),
                         neighbors=[dict(channel=44, width=80, rssi=-46)])
        self.assertFalse(self.choose(power="auto")["patch"])
        self.data["coverage"]["uplink"] = -60
        self.assertEqual(self.choose(power="auto")["patch"], dict(power=17))
        self.data["at"] -= 300
        self.assertFalse(self.choose(power="auto")["patch"])

    def test_equal_cost_retains_channel(self):
        self.row["desired"]["width"] = 20
        self.data["busy"] = dict.fromkeys(self.data["busy"], 34)
        self.assertFalse(self.choose(channel="auto")["patch"])

    def test_controls_fail_closed(self):
        result = tuning.guard(self.now, [self.now-60, self.now-10], [1, 1, 1])
        self.assertFalse(result["eligible"])
        self.assertTrue({"unverified_firmware", "cooldown", "daily_limit", "missing_probes",
                         "more_windows_needed"} <= set(result["reasons"]))


if __name__ == "__main__":
    unittest.main()
