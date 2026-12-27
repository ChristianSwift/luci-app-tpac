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

    def test_channel_and_power_timeout_restores_then_pauses(self):
        x = self.fixture
        plan = self.preview(self.group(radios={"2": {"channel": 44, "power": 17}}))
        job = self.start(plan)
        x.answer()
        x.s._answer_control(test_radio.report())
        x.s._answer_control(test_radio.report(2, 9, 44, 17))
        self.c.radios.tick()
        self.ops.tick()
        self.assertEqual(self.call("job", job=job["id"])["state"], "confirming")
        self.c.radios.active[self.key]["deadline"] = 0
        self.c.radios.tick()
        self.ops.tick()
        self.assertEqual(self.call("job", job=job["id"])["state"], "rolling_back")
        x.answer()
        x.readback()
        x.answer()
        self.ops.tick()
        finished = self.call("job", job=job["id"])
        self.assertEqual((finished["state"], finished["rows"][0]["state"]), ("paused", "rolled_back"))
        self.assertIsNone(self.ops.queue.active())
        actual = make_controller(x.state).radios.config(self.key)
        self.assertEqual([(actual[n]["channel"], actual[n]["power"]) for n in (1, 2)], [(1, 20), (36, 20)])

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

    def simulated_aps(self, count):
        c = self.c
        keys = [self.key]
        for i in range(2, count + 1):
            k = "02:00:00:11:22:%02x" % (0x32 + i)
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
        return keys

    def test_storing_pause_and_recovery_acknowledgement_is_atomic(self):
        # Losing the last audit row, or clearing a recovery lock only in
        # memory, makes the next write unsafe even if this request failed.
        for _ in range(40):
            self.ops._audit("save", "test")
        self.ops.state["blocked"][self.key] = "pilot"
        self.ops.state["paused"] = True
        self.ops.windows[(self.key, 1)] = [(1234, ())]
        prior = copy.deepcopy(self.ops.state)
        generation = self.ops.generation
        ack = dict(identity=self.key, job="pilot", checked=True)
        with mock.patch.object(self.c, "_save_state", side_effect=OSError("read-only")):
            for action, data in (("acknowledge", ack), ("pause", {"paused": False})):
                with self.subTest(action=action):
                    with self.assertRaises(OSError):
                        self.call(action, **data)
                    self.assertEqual(self.ops.state, prior)
                    self.assertTrue(self.ops.queue.locked(self.key))
                    self.assertEqual(self.ops.generation, generation)
                    self.assertIn((self.key, 1), self.ops.windows)
        self.call("acknowledge", **ack)
        self.assertFalse(self.ops.queue.locked(self.key))
        self.assertFalse(self.call("pause", paused=False)["paused"])
        self.assertFalse(self.ops.windows)
        self.assertEqual(self.ops.generation, generation+1)
        self.assertEqual([item["action"] for item in self.ops.state["audit"][-2:]], ["acknowledge", "pause"])

    def test_late_directory_sync_error_restores_locks_and_projects_on_disk(self):
        self.ops.state["blocked"][self.key] = "pilot"
        self.ops.state["paused"] = True
        self.ops.save()
        before = copy.deepcopy(self.ops.state)
        for action, data in (
            ("pause", dict(paused=False)),
            ("acknowledge", dict(identity=self.key, job="pilot", checked=True)),
            ("floorplan_update", dict(id="west", revision=0, value=self.wireless_map(scheduled=False))),
        ):
            with self.subTest(action=action):
                # The file has been replaced when directory fsync fails.
                with mock.patch("tpac.persist.os.fsync", side_effect=[None, OSError("late"), None, None]):
                    with self.assertRaisesRegex(OSError, "late"):
                        self.call(action, **data)
                self.assertEqual(self.ops.state, before)
                restarted = make_controller(self.fixture.state)
                self.assertEqual(restarted.operations.state, before)

    def test_journal_before_send_covers_crash_after_dispatch(self):
        snapshots = []
        with mock.patch.object(self.c, "_save_state", side_effect=lambda: snapshots.append(copy.deepcopy(self.ops.dump()))):
            job = self.start(self.preview(self.group(led=False)))
            self.assertEqual(job["state"], "sent")
            self.assertEqual(snapshots[-1]["jobs"][0]["state"], "sending")
            issued = len(self.fixture.s._push_queue)
            self.ops.load(snapshots[-1])
            self.assertEqual(self.ops.state["jobs"][0]["state"], "interrupted")
            self.assertEqual(self.ops.state["blocked"][self.key], job["id"])
            self.ops.tick()
            self.assertEqual(len(self.fixture.s._push_queue), issued)

    def test_inventory_scale_does_not_write_during_preview(self):
        keys = self.simulated_aps(32)
        group = self.group(led=False)
        group["value"]["members"] = keys
        with mock.patch.object(self.c, "_save_state") as save:
            for _ in range(17):
                self.assertEqual(self.preview(group)["counts"], {"ready": 32})
            self.assertLessEqual(len(self.ops.previews), 16)
            save.assert_not_called()
            self.assertFalse(any(s._push_queue for s in self.c._sessions.values()))

    def test_serial_pilot_failure_retry_three_aps(self):
        c = self.c
        keys = self.simulated_aps(3)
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

    def test_schedule_history_is_per_window_and_ap(self):
        def edit(sid, h):
            return dict(kind="schedules", id=sid, value=dict(name=sid, group="west", enabled=True,
                        days=[0], on=True, start=f"{h:02}:00", stop=f"{h+1:02}:00"))
        self.save(self.group(), edit("am", 8), edit("pm", 18))
        at = datetime(2026, 12, 21, 8, 15)
        self.ops._timers(at)
        with mock.patch.object(self.ops, "save") as save:
            self.ops._timers(at)
            save.assert_not_called()
        data = self.ops.snapshot()["timers"]
        self.assertEqual(data["am"]["results"][self.key]["last_success"], int(at.timestamp()))
        self.assertFalse(data["pm"]["results"])
        self.ops._clock_ready = lambda: False
        self.ops._timers(at)
        restored = make_controller(self.fixture.state).operations
        result = restored.state["schedule_results"]["am"][self.key]
        self.assertEqual((result["state"], result["last_success"]), ("clock", int(at.timestamp())))
        self.ops._clock_ready = lambda: True
        self.ops._timers(at.replace(hour=9))
        result = self.ops.state["schedule_results"]["am"][self.key]
        self.assertTrue(result["restoring"])
        self.assertGreater(result["last_restore"], result["last_success"])
        self.ops._timers(at.replace(hour=18))
        self.assertIn(self.key, self.ops.state["schedule_results"]["pm"])
        self.save(edit("am", 7))
        self.assertNotIn("am", self.ops.state["schedule_results"])
        self.save(dict(kind="schedules", id="pm", remove=True))
        self.ops._timers(at)
        self.assertFalse(self.ops.state["timers"])
        self.assertFalse(self.ops.state["schedule_results"])

    def test_enrollment_led_waits_once_and_preserves_radio_review(self):
        group = self.group(led=False, radios={"1": {"channel": 6}})
        group["value"].update(auto_model=radio.MODEL[0], members=[], led_on_adopt=True)
        self.save(group)
        self.c._adopted.discard(self.key)
        dry = self.call("enrollment", identity=self.key)
        self.assertIs(dry["first_led"], False)
        self.assertNotIn("led", dry["deferred"])
        self.c.adopt(self.key, preview=dry["preview"])
        with mock.patch.object(self.c, "_send_led", return_value=True) as send:
            with mock.patch.object(self.c, "_apply_status_locked", return_value="pending"):
                self.ops._apply_first_led()
                send.assert_not_called()
            with mock.patch.object(self.c, "_apply_status_locked", return_value="confirmed"):
                self.ops._apply_first_led()
                self.ops._apply_first_led()
                send.assert_called_once_with(self.key, False)
                self.c._set_led(self.key, "off")
                self.ops._apply_first_led()
        self.assertFalse(self.ops._first_led)
        self.assertIs(self.c._led_desired[self.key], False)
        self.assertEqual(self.ops.state["enroll"][self.key], "preview")
        self.assertEqual(self.ops.state["tracking"][self.key]["led"], dict(base=True, value=False))
        self.assertEqual(self.c.radios.config(self.key)[1]["channel"], 1)
        self.c.forget(self.key)
        self.assertIsNone(self.call("enrollment", identity=self.key, group="west")["first_led"])

    def test_group_led_never_overrides_a_timer_or_manual_change(self):
        group = self.group(led=False)
        group["value"].update(auto_model=radio.MODEL[0], members=[], led_on_adopt=True)
        self.save(group)
        self.c._adopted.discard(self.key)
        self.c._policies[self.key] = {"timer": True}
        self.assertIsNone(self.call("enrollment", identity=self.key)["first_led"])
        del self.c._policies[self.key]
        self.c.adopt(self.key)
        self.assertIn(self.key, self.ops._first_led)
        self.c._led_desired[self.key] = True
        with mock.patch.object(self.c, "_send_led") as send:
            self.ops._apply_first_led()
            send.assert_not_called()
        self.assertFalse(self.ops._first_led)
        self.assertEqual(self.ops.state["enroll"][self.key], "preview")

    def test_authenticated_audit_tracks_job_and_never_client_claims(self):
        sid = "b"*32
        plan = self.preview(self.group(led=False))
        output = mock.Mock(stdout=b'{"values":{"username":"tester"}}')
        with mock.patch("tpac.audit.subprocess.run", return_value=output):
            job = self.api("POST", "operations", action="start", ubus_rpc_session=sid, operator="forged",
                           payload=dict(preview=plan["id"], key="do-not-log", operator="forged"))
        self.assertEqual((job["source"], job["operator"]), ("luci", "tester"))
        saved, started = self.ops.state["audit"][-2:]
        self.assertEqual(saved["resources"], ["groups/west"])
        self.assertEqual((saved["operator"], started["operator"]), ("tester", "tester"))
        self.assertEqual(started["targets"], [self.key])
        self.assertEqual(started["job"], job["id"])
        self.c._set_led(self.key, "off")
        self.ops.tick()
        self.assertEqual(started["outcome"], "completed")
        undo = self.call("rollback", revision=self.ops.rev, job=job["id"])
        new = self.start(undo, "undo")
        self.assertEqual(new["parent_job"], job["id"])
        self.assertEqual(self.ops.state["audit"][-1]["action"], "rollback")
        self.api("POST", "operations", action="pause", ubus_rpc_session="invalid", operator="forged",
                 payload=dict(paused=True, operator="forged"))
        self.assertEqual(self.ops.state["audit"][-1]["operator"], "isapi")
        audit = json.dumps(self.ops.state["audit"])
        for secret in (sid, "do-not-log", "forged"):
            self.assertNotIn(secret, audit)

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

    def test_channel_window_does_not_mix_sources(self):
        row = dict(radio_id=1, desired=dict(channel=1, width=20), allowed=dict(channel=[1,6,11]))
        native = dict(current=dict(busy=65))
        data = dict(at=10, source="survey", neighbors=[], busy={"6":0, "11":25})
        check = lambda: tuning.channel_window(row, {}, data, 15, native)
        self.assertEqual(check()["missing"], [1])
        self.assertTrue(check()["ap_current"])
        data["busy"]["1"] = 0
        self.assertEqual(check()["covered"], 2)
        with mock.patch.dict(radio.VERIFIED[1], channel=[1,6,11]):
            self.assertEqual(check()["covered"], 3)
            self.assertEqual(tuning.channel_window(row, {"channels":[6]}, data, 15, native)["required"], 2)
        self.assertEqual(tuning.channel_window(row, {}, data, 10+tuning.MAX_AGE, native)["covered"], 0)
        row.update(radio_id=2, desired=dict(channel=36, width=80), allowed=dict(channel=[36,40,44,48]))
        self.assertEqual(check()["missing"], [36,40,44,48])

    def test_editor_and_solver_share_verified_candidates(self):
        row = self.call("status")["devices"][0]["radios"][0]
        self.assertEqual(row["candidates"], dict(channel=[1, 6], power=[18, 20]))
        self.assertEqual(tuning.candidate_pool(dict(row, allowed={"channel": [1, 2], "power": [3, 20]})),
                         dict(channel=[1], power=[20]))
        self.assertEqual(tuning.candidate_pool(dict(row, radio_id=19)), dict(channel=[], power=[]))
        self.assertEqual(tuning.candidate_pool({}), dict(channel=[], power=[]))
        self.save(self.group(policies={"1": {"channels": [6], "powers": [18]}}))
        self.save(self.single(policies={"1": {"channels": []}}))
        effective = self.call("status")["devices"][0]["effective"]
        self.assertEqual(effective["policy/1/channels"], [])
        self.assertEqual(effective["policy/1/powers"], [18])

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

    def wireless_map(self, **params):
        data = dict(schema=1, name="Level 1", scheduled=False,
                    calibration=[dict(points=0, offset=0)] * 2, matrix=[
                        dict(identity=self.key, number=1, power=20, channel=1, width=20,
                             points=60, priority=True, minimum=-67, edge=-59, neighbors=[])])
        return dict(data, **params)

    @mock.patch("tpac.floorplans.installed", return_value=True)
    def test_predicted_power_trial_returns_to_default_without_an_empty_override(self, _installed):
        x = self.fixture
        original = copy.deepcopy(self.c.radios.dump())

        def apply_high(plan, power):
            steps = plan["rows"][0]["steps"]
            self.assertEqual([(s["number"], s["patch"]) for s in steps], [(2, {"power": power})])
            job = self.start(plan, request_id="try-%s" % power)
            x.answer()
            x.s._answer_control(test_radio.report())
            x.s._answer_control(test_radio.report(2, 9, 36, power))
            self.c.radios.tick()
            self.ops.tick()
            self.call("confirm", job=job["id"], identity=self.key, index=0, checked=True)
            x.answer()
            self.ops.tick()
            self.assertEqual(self.call("job", job=job["id"])["state"], "completed")

        policy = {"2": dict(channel="auto", power="auto", interval=0)}
        apply_high(self.preview(self.single(radios={"2": {"power": 17}}, policies=policy)), 17)
        self.assertEqual(self.ops.state["manual"][self.key]["2"], {"power": 20, "channel": 36})
        self.assertEqual(self.call("optimize", revision=self.ops.rev)["counts"], {"unchanged": 1})
        value = self.wireless_map(matrix=[
            dict(identity=self.key, number=2, power=17, channel=36, width=80,
                 points=1400, priority=False, minimum=-77, edge=-79.1, neighbors=[])])
        saved = self.call("floorplan_update", id="sample", revision=0, value=value)
        ref = dict(id="sample", revision=saved["revision"])
        plan = self.call("optimize", revision=self.ops.rev, floorplan=ref)
        suggestion, = plan["rows"][0]["suggestions"]
        self.assertEqual(suggestion["evidence"], "prediction")
        self.assertIn("one_block", suggestion["reasons"])
        self.assertIn("coverage_gap", suggestion["reasons"])
        apply_high(plan, 20)
        self.call("floorplan_update", **ref, remove=True)
        self.save(dict(kind="overrides", id=self.key, remove=True))
        self.assertEqual(self.c.radios.dump(), original)
        self.assertFalse(self.ops.state["manual"])
        self.assertFalse(self.ops.state["tracking"])
        self.assertEqual(len(self.ops.state["attempts"][self.key]["2"]), 1)

    def test_upgrade_does_not_obscure_the_first_trial_with_a_stale_auto_marker(self):
        self.save(self.single(policies={"1": dict(channel="auto")}))
        self.ops.state["manual"][self.key]["2"] = dict(power=20, channel=36)
        self.ops.track(self.key, {
            "radio/1/channel": dict(base=1, value=1, auto=True),
            "radio/2/power": dict(base=20, value=20, auto=True),
            "led": dict(base=True, value=False, auto=False)})
        self.ops.attempt(self.key, 2)
        self.ops.save()
        restored = make_controller(self.fixture.state).operations
        self.assertEqual(restored.state["manual"][self.key], {"1": {"channel": 1}})
        self.assertEqual(set(restored.state["tracking"][self.key]), {"led", "radio/1/channel"})
        self.assertEqual(restored.state["attempts"], self.ops.state["attempts"])
        self.assertEqual(restored.rev, self.ops.rev)
        self.ops.load(copy.deepcopy(restored.dump()))
        self.assertFalse(self.fixture.s._push_queue)
        plan = self.preview(self.single(radios={"2": {"power": 17}}, policies={"2": {"power": "auto"}}))
        self.assertEqual(plan["rows"][0]["steps"][0]["diff"], {"power": [20, 17]})

    def test_leaving_auto_only_discards_neutral_fields(self):
        self.save(self.single(policies={"2": dict(channel="auto", power="auto", allow_width=True)}))
        # Simulate an earlier, accepted AC change. Channel and width are
        # already back at their baselines, power will need a restore step.
        self.c.radios.good[self.key] = {2: {"power": 17}}
        prior = {"radio/2/power": dict(base=20, value=17, auto=True),
                 "radio/2/channel": dict(base=36, value=36, auto=True),
                 "radio/2/width": dict(base=80, value=80, auto=True)}
        self.ops.track(self.key, prior)
        self.save(self.single(policies={"2": dict(channel="auto", power="manual")}))
        self.assertEqual(self.ops.state["manual"][self.key]["2"], {"channel": 36})
        self.assertEqual(set(self.ops.state["tracking"][self.key]), {"radio/2/power", "radio/2/channel"})
        self.save(dict(kind="overrides", id=self.key, remove=True))
        self.assertFalse(self.ops.state["manual"])
        self.assertEqual(set(self.ops.state["tracking"][self.key]), {"radio/2/power"})
        self.assertEqual(len(prior), 3)
        self.assertEqual(self.preview()["rows"][0]["steps"][0]["patch"], {"power": 20})
        # Starting a new auto period captures the current manual value.
        self.save(self.group(policies={"2": dict(power="auto")}))
        self.assertEqual(self.ops.state["manual"][self.key]["2"], {"power": 17})
        self.c.radios.good[self.key] = {2: {"power": 18}}
        self.save(self.group(policies={"2": dict(power="auto", interval=30)}))
        self.assertEqual(self.ops.state["manual"][self.key]["2"], {"power": 17})

    @mock.patch("tpac.floorplans.installed", return_value=True)
    def test_project_sync_permissions_and_invalidated_previews(self, installed):
        self.save(self.group(policies={"1": dict(channel="auto", power="auto", interval=30)}))
        inventory = self.api("GET", "floorplans")
        self.assertNotIn("ssids", json.dumps(inventory))
        self.assertNotIn("stations", json.dumps(inventory))
        data = self.wireless_map(scheduled=True)
        self.api("PUT", "floorplans/lab", revision=0, value=data)
        ref = dict(id="lab", revision=1)
        self.assertEqual(self.api("GET", "floorplans/lab")["project"]["matrix"], data["matrix"])
        original = set(self.ops.previews)
        advice = self.api("POST", "floorplans/luci/preview", **ref)
        self.assertNotIn("id", advice)
        self.assertNotIn("profiles", json.dumps(advice))
        self.assertEqual(set(self.ops.previews), original)
        self.assertEqual(advice["rows"][0]["suggestions"][0]["evidence"], "prediction")
        self.ops._scheduled_preview(50)
        self.assertEqual(self.ops.state["history"][-1]["floorplan"], ref)
        with self.assertRaises(ApiError) as err:
            self.api("PUT", "floorplans/lab", revision=0, value=data)
        self.assertEqual(err.exception.status, 409)
        self.call("ingest", source="survey", at=int(time.time()), identity=self.key, number=1,
                  window=10, count=1, neighbors=[], busy={"1": 88, "6": 5})
        plan = self.api("POST", "optimization/preview", revision=self.ops.rev, floorplan=ref)
        self.assertEqual(plan["rows"][0]["steps"][0]["diff"], {"channel": [1, 6]})
        self.assertEqual(plan["rows"][0]["suggestions"][0]["evidence"], "combined")
        installed.return_value = False
        with self.assertRaises(ValueError):
            self.start(plan)
        self.assertFalse(self.call("status")["floorplans"])
        installed.return_value = True
        self.api("DELETE", "floorplans/lab", revision=1)
        with self.assertRaises(ValueError):
            self.start(plan)
        self.assertTrue(self.key in self.c._adopted)
        self.assertFalse(self.fixture.s._push_queue)
        self.assertEqual(self.api("PUT", "floorplans/lab", revision=0, value=data)["revision"], 3)
        with self.assertRaises(ApiError):
            self.api("POST", "floorplans/luci/preview", **ref)

    @mock.patch("tpac.floorplans.installed", return_value=True)
    def test_luci_project_session_metadata_and_scope(self, _installed):
        other = "02:00:00:00:00:bb"
        self.c._devices[other] = dict(self.c._devices[self.key], identity=other, base_mac=other)
        self.c._adopted.add(other)
        self.c._device_networks[other] = copy.deepcopy(self.fixture.pair)
        self.save(self.group(policies={str(n): dict(channel="auto", interval=30) for n in (1, 2)}))
        data = self.wireless_map(scheduled=True)
        auth = dict(ubus_rpc_session="rpc-marker")
        answer = self.api("POST", "floorplans/luci/update", **auth, id="test", revision=0, remove=False, value=data)
        ref = dict(id="test", revision=answer["revision"])
        self.assertEqual(answer["projects"][0]["members"], [self.key])
        self.assertNotIn("rpc-marker", json.dumps(self.ops.dump()))
        for action in ("floorplans", "floorplan_update", "floorplan_read", "floorplan_preview"):
            with self.assertRaises(ApiError):
                self.api("POST", "operations", action=action, payload=ref)
        with self.assertRaises(ApiError):
            self.api("POST", "floorplans/luci/read", id="test", extra="x")
        status = self.api("GET", "floorplans")["devices"][0]["radios"][0]
        self.assertIn("observed_at", status)
        self.assertEqual(set(status["observed"]), {"channel", "power"})
        self.assertEqual(status["candidates"], dict(channel=[1, 6], power=[18, 20]))
        plan = self.api("POST", "floorplans/luci/preview", **ref, **auth)
        self.assertEqual([r["identity"] for r in plan["rows"]], [self.key])
        self.assertEqual([s["number"] for s in plan["rows"][0]["suggestions"]], [1])
        with self.assertRaises(ApiError):
            self.api("POST", "optimization/preview", floorplan=ref, revision=self.ops.rev, targets=[other])
        with self.assertRaises(ApiError):
            self.api("POST", "floorplans/luci/preview", **ref, **auth, extra="x")
        self.ops._scheduled_preview(20)
        self.assertEqual([(p["floorplan"], [s["number"] for s in p["rows"][0]["suggestions"]])
                          for p in self.ops.state["history"]], [(ref, [1]), (None, [2])])
        self.api("POST", "floorplans/luci/update", **auth, **ref, remove=True, value={})
        self.assertFalse(self.fixture.s._push_queue)

    def test_malformed_project_storage_is_preserved_without_stopping_recovery(self):
        self.save(self.group())
        self.call("floorplan_update", id="plan", revision=0, value=self.wireless_map())
        src = copy.deepcopy(self.ops.dump())
        self.ops.load(copy.deepcopy(src))
        self.assertIsNone(self.ops.map_error)
        src["floorplans"]["plan"]["matrix"][0]["number"] = "invalid"
        self.ops.load(src)
        self.assertFalse(self.ops._error)
        self.assertFalse(self.call("floorplans")["active"])
        self.assertFalse(self.call("floorplans")["projects"])
        self.assertEqual(self.ops.dump()["floorplans"], src["floorplans"])
        self.assertEqual(self.preview()["rows"][0]["group"], "west")
        with self.assertRaisesRegex(ValueError, "needs repair"):
            self.call("floorplan_update", id="plan", revision=0, value=self.wireless_map())

    def test_project_input_is_strict_bounded_and_atomic(self):
        data = self.wireless_map()
        for change in (dict(identity="virtual"), dict(number=True), dict(power=19), dict(channel=6),
                       dict(edge=float("nan")), dict(neighbors=[dict(identity=self.key, rssi=-25)])):
            with self.assertRaises(ApiError):
                self.api("PUT", "floorplans/abc", revision=0, value=self.wireless_map(
                    matrix=[dict(data["matrix"][0], **change)]))
        for change in (dict(geometry=[]), dict(photo="xyz"), dict(matrix=[]), dict(stations=[]),
                       dict(samples=[]), dict(matrix=data["matrix"]*65)):
            with self.assertRaises(ApiError):
                self.api("PUT", "floorplans/abc", revision=0, value=self.wireless_map(**change))
        with mock.patch.object(self.ops, "save", side_effect=OSError):
            with self.assertRaises(OSError):
                self.call("floorplan_update", id="abc", revision=0, value=data)
        self.assertFalse(self.ops.state["floorplans"])
        self.assertEqual(self.ops.state["floorplan_seq"], 0)
        self.assertFalse(self.fixture.s._push_queue)

    def test_prediction_only_respects_band_locks_and_survey_disagreement(self):
        row = self.call("status")["devices"][0]["radios"][0]
        pred = self.wireless_map()["matrix"][0]
        pred["neighbors"] = [dict(identity="other", rssi=-50)]
        peers = {"other": dict(current=(1, 20), target=(1, 20))}
        locked = tuning.choose(row, {}, None, time.time(), peers, pred)
        self.assertEqual(locked["patch"], {})
        auto = tuning.choose(row, {"channel": "auto"}, None, time.time(), peers, pred)
        self.assertEqual(auto["patch"], {"channel": 6})
        self.assertIsNone(auto["candidates"][0]["busy"])
        self.assertIn("external_unknown", auto["reasons"])
        power = tuning.choose(row, {"power": "auto"}, None, time.time(), peers, pred)
        self.assertEqual(power["patch"], {"power": 18})
        self.assertIn("uplink_unknown", power["reasons"])
        measured = dict(at=int(time.time()), busy={"1": 1, "6": 95},
                        neighbors=[dict(identity="other", rssi=-90, channel=1, width=20)])
        known = tuning.choose(row, {"channel": "auto"}, measured, time.time(), peers, pred)
        self.assertEqual(known["patch"], {})
        self.assertIn("survey_disagrees", known["reasons"])

    def legacy_setup(self):
        self.save(self.group(policies={"1": dict(channel="auto", power="manual", interval=30)}))
        devices = self.ops.devices()
        devices[self.key]["radio_status"][0].update(reported_clients=0, reported_wlans=1, counts_stable=True)
        advice = dict(state="estimate", field="channel", current=1, proposed=6, peers=1,
                      source="inventory", clients=0, writable=False)
        data = dict(devices=[dict(identity=self.key, advertised=dict(rrm=False),
                                  radios=[dict(number=1, compatibility=advice)])])
        for name, value in (("devices", devices), ("measurements", data)):
            patch = mock.patch.object(self.ops, name, return_value=value)
            patch.start()
            self.addCleanup(patch.stop)
        return dict(automatic=True, compatibility=True, revision=self.ops.rev, number=1,
                    targets=[self.key]), devices[self.key], advice

    def test_legacy_measured_or_expired(self):
        opts, device, advice = self.legacy_setup()
        plan = self.call("optimize", **opts)
        with mock.patch("time.monotonic", return_value=time.monotonic()+31):
            with self.assertRaises(ValueError):
                self.start(plan)
        self.call("ingest", source="survey", at=int(time.time()), identity=self.key, number=1,
                  window=30, count=5, neighbors=[], busy={"1": 5, "6": 95})
        self.assertFalse(self.call("optimize", **opts)["counts"].get("ready"))
        self.assertFalse(self.fixture.s._push_queue)

    @mock.patch("tpac.floorplans.installed", return_value=True)
    def test_legacy_power_from_active_plan(self, installed):
        x = self.fixture
        self.c.radios.good[self.key] = {2: {"power": 17}}
        x.s._answer_control(test_radio.report(2, 9, 36, 17))
        self.c.radios.tick()
        self.save(self.single(policies={"2": dict(channel="manual", power="auto")}))
        value = self.wireless_map(scheduled=True, matrix=[
            dict(identity=self.key, number=2, power=17, channel=36, width=80,
                 points=1400, priority=False, minimum=-77, edge=-79.1, neighbors=[])])
        saved = self.call("floorplan_update", id="sample", revision=0, value=value)
        devices = self.ops.devices()
        devices[self.key]["radio_status"][1].update(reported_clients=0, reported_wlans=1,
                                                    counts_stable=True, slots_at=int(time.time()))
        x.s.radio.rf.advertised["rrm"] = False
        with mock.patch.object(self.ops, "devices", return_value=devices):
            plan = self.api("POST", "optimization/preview", automatic=True, compatibility=True,
                            revision=self.ops.rev, targets=[self.key], number=2,
                            floorplan=dict(id="sample", revision=saved["revision"]))
            self.assertEqual(plan["counts"], {"ready": 1}, plan)
            self.assertEqual(plan["rows"][0]["steps"][0]["patch"], {"power": 20})
            job = self.start(plan)
            x.answer()
            x.readback()
            self.ops.tick()
            x.answer()
            self.ops.tick()
            self.assertEqual(self.call("job", job=job["id"])["state"], "completed")

    def test_legacy_trial(self):
        opts, device, advice = self.legacy_setup()
        self.assertFalse(self.call("optimize", **dict(opts, compatibility=False))["counts"].get("ready"))
        plan = self.call("optimize", **opts)
        self.assertEqual(plan["rows"][0]["steps"][0]["diff"], {"channel": [1, 6]})
        job = self.start(plan)
        self.fixture.answer()
        self.fixture.readback(ch=6)
        self.ops.tick()
        self.fixture.answer()
        self.ops.tick()
        self.assertEqual(self.call("job", job=job["id"])["state"], "completed")
        self.assertEqual(self.c.radios.config(self.key)[1]["channel"], 6)

    def test_legacy_join_restores(self):
        opts, device, advice = self.legacy_setup()
        job = self.start(self.call("optimize", **opts))
        x = self.fixture
        x.answer()
        x.readback(ch=6)
        device["stations"] = [dict(radio=1)]
        self.ops.tick()
        x.answer()
        x.readback()
        x.answer()
        self.ops.tick()
        row = self.call("job", job=job["id"])["rows"][0]
        self.assertEqual((row["state"], row["reason"]), ("rolled_back", "Client connected"))
        self.assertEqual(self.c.radios.config(self.key)[1]["channel"], 1)

    def test_legacy_gates(self):
        opts, device, advice = self.legacy_setup()
        for change in (dict(peers=0), dict(clients=1), dict(source="floorplan"), dict(field="power")):
            with mock.patch.dict(advice, change):
                self.assertFalse(self.call("optimize", **opts)["counts"].get("ready"))
        self.ops.attempt(self.key, 1)
        self.assertFalse(self.call("optimize", **opts)["counts"].get("ready"))
        now = int(time.time())
        self.ops.state["attempts"][self.key]["1"] = [now-50000, now-23000]
        self.assertFalse(self.call("optimize", **opts)["counts"].get("ready"))
        self.ops.state["attempts"].clear()
        plan = self.call("optimize", **opts)
        advice["state"] = "hold"
        self.start(plan)
        self.assertFalse(self.fixture.s._push_queue)

    def start_idle_trial(self):
        opts = dict(automatic=True, revision=self.ops.rev, number=1, targets=[self.key])
        self.call("ingest", source="survey", at=int(time.time())-1, identity=self.key, number=1,
                  window=30, count=5, neighbors=[], busy={"1": 95, "6": 10})
        self.assertFalse(self.call("optimize", **opts)["counts"].get("ready"))
        devices = self.ops.devices()
        row = devices[self.key]["radio_status"][0]
        row.update(reported_clients=0, reported_wlans=1, counts_stable=True)
        with mock.patch.object(self.ops, "devices", return_value=devices):
            plan = self.call("optimize", **opts)
            self.assertEqual(plan["counts"], {"ready": 1})
            job = self.start(plan)
        return job

    def test_one_click_pause_restores(self):
        job = self.start_idle_trial()
        x = self.fixture
        x.answer()
        x.readback(ch=6)
        self.call("pause", paused=True)
        self.ops.tick()
        x.answer()
        x.readback()
        x.answer()
        self.ops.tick()
        self.assertEqual(self.call("job", job=job["id"])["rows"][0]["state"], "rolled_back")
        self.assertEqual(self.c.radios.config(self.key)[1]["channel"], 1)

    def test_one_click_idle_only(self):
        job = self.start_idle_trial()
        self.fixture.answer()
        self.fixture.readback(ch=6)
        self.ops.tick()
        self.fixture.answer()
        self.ops.tick()
        self.assertEqual(self.call("job", job=job["id"])["state"], "completed")
        self.assertEqual(self.c.radios.config(self.key)[1]["channel"], 6)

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

    def test_client_metrics_keep_their_own_timestamps_and_direction(self):
        row = dict(radio_id=1, slots_at=398, reported_clients=0, observed_at=399)
        clients = [dict(radio=1, signal_at=200, rssi=-65), dict(radio=2, signal_at=397, rssi=-20),
                   dict(radio=1, signal_at=398, rssi=0), dict(radio=1, signal_at=402, rssi=-12)]
        def read(r):
            return {m["field"]:m for m in tuning.metrics(r, None, 400, clients)}
        values = read(row)
        self.assertEqual(values["associations"]["value"], 0)
        self.assertEqual(values["associations"]["age"], 2)
        self.assertEqual(values["signal"]["state"], "expired")
        clients.append(dict(radio=1, signal_at=350, rssi=-74))
        sig = read(row)["signal"]
        self.assertEqual((sig["value"], sig["direction"], sig["age"], sig["state"]), (-74, "ap_rx", 50, "fresh"))
        self.assertEqual(read(dict(row, slots_at=None))["associations"]["state"], "missing")
        self.assertEqual(read(dict(row, radio_id=3))["signal"]["state"], "missing")

    def test_external_24ghz_neighbors_can_overlap_from_other_channels(self):
        payload = dict(source="client_probe", at=110, identity=self.key, number=1, window=20,
                       count=2, neighbors=[dict(channel=3, width=20, rssi=-70)])
        sample = tuning.sample(payload, 111, [self.key])
        self.assertEqual(sample["neighbors"][0]["channel"], 3)
        self.assertGreater(tuning.overlap(1, (1,), (3,)), 0)
        self.assertNotIn(3, radio.CHANNELS[1])
        payload["neighbors"][0]["channel"] = 14
        with self.assertRaises(ValueError):
            tuning.sample(payload, 111, [self.key])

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
