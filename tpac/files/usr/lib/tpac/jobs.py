"""One durable queue, one operator-approved AP step at a time.

Methods run with Controller._lock held. Private snapshots are never sent to
LuCI. A restart invalidates previews and pauses, rather than repeating a write.
"""
from __future__ import annotations

from contextlib import contextmanager
import copy
import time
import uuid

from . import audit, fleet, planning
from .fleet import require
from .planning import STALE, UNAVAILABLE
from .radio_manager import BUSY

EXPIRED = "Preview expired, calculate again"
VERIFY = "Confirm client, DHCP, gateway and VLAN checks first"
KEY_REUSED = "Idempotency key already used"
NOT_RUNNING = "Task is not waiting for this action"
ROLLBACK = "Check restoration on the access point"
TIMEOUT = "AP confirmation timed out"
PROBE_TIMEOUT = "Dual-band verification timed out. Previous radio settings restored."
CLOSED = ("completed", "partial", "cancelled", "paused", "interrupted", "recovery_failed")
RETRY = ("offline", "conflict", "unsupported", "failed", "skipped", "rolled_back")
MAX_HISTORY = 12
PREVIEW_TTL = 300
LED_TRIAL_SECONDS = 30


def idle_band(device, number):
    return (any(r["radio_id"] == number and r.get("reported_clients") == 0
                and r.get("reported_wlans") and r.get("counts_stable")
                for r in device.get("radio_status", ()))
            and not any(s.get("radio") in (None, number) for s in device.get("stations", ())))


def public(job, c):
    if not job:
        return None
    data = {k: v for k, v in job.items() if k not in ("private", "key", "time_limit")}
    data = copy.deepcopy(data)
    if data.get("current") and data["state"] not in CLOSED:
        if data["state"] == "led_trial":
            data["remaining"] = max(0, int(job["updated"] + LED_TRIAL_SECONDS - time.time()))
        trial = c.radios.active.get(data["current"])
        if trial:
            data["radio_phase"] = trial["phase"]
            if "deadline" in trial:
                data["remaining"] = max(0, int(trial["deadline"]-time.monotonic()))
    return data


class Queue:
    def __init__(self, ops):
        self.ops = ops
        self.c = ops.c
        self.writing = None
        self.deadline = 0

    @property
    def jobs(self):
        return self.ops.state["jobs"]

    def active(self):
        return self.jobs[0] if self.jobs and self.jobs[0]["state"] not in CLOSED else None

    def find(self, jid):
        job = next((x for x in self.jobs if x["id"] == jid), None)
        require(job, "Unknown task")
        return job

    def locked(self, key):
        if self.writing == key:
            return False
        job = self.active()
        return key in self.ops.state["blocked"] or bool(job and job["current"] == key)

    @contextmanager
    def _writer(self, key):
        self.writing = key
        try:
            yield
        finally:
            self.writing = None

    def replay(self, pid, request_id):
        fleet.identifier(request_id)
        for job in self.jobs:
            if job["key"] == request_id:
                require(job["preview"] == pid, KEY_REUSED)
                return public(job, self.c)
        return None

    def start(self, preview, request_id, pilot, source):
        require(not self.active(), BUSY)
        plan, private = preview["result"], preview["private"]
        rows = []
        for row in plan["rows"]:
            rows.append({k: copy.deepcopy(row[k]) for k in (
                "identity", "name", "steps", "state", "reason", "clients", "next_ssids", "ssids") if k in row})
        ready = [r["identity"] for r in rows if r["state"] == "ready"]
        require(ready, "No applicable changes")
        pilot = pilot or ready[0]
        require(pilot in ready)
        rows.sort(key=lambda x: x["identity"] != pilot)
        stamp = int(time.time())
        job = dict(id=uuid.uuid4().hex, preview=plan["id"], key=request_id, pilot=pilot,
                   created=stamp, updated=stamp, mode=plan["mode"], **audit.fields(source),
                   revision=self.ops.rev, rows=rows, current=None, state="queued",
                   private=private, time_limit=plan["expires"])
        parent = preview.get("parent_job")
        if parent:
            job["parent_job"] = parent
        action = ("rollback" if plan["mode"] == "rollback" else "retry") if parent else "start"
        self.ops._audit(action, source, targets=ready, job=job["id"], outcome="queued", parent_job=parent)
        self.jobs.insert(0, job)
        del self.jobs[MAX_HISTORY:]
        self.ops.save()
        return job

    def dispatch(self, job):
        self._next(job)
        return public(job, self.c)

    def _event(self, job, state, message=None):
        job.update(state=state, updated=int(time.time()))
        if message:
            job["reason"] = message
        # "sending" is journaled before dispatch. Both sending and sent are
        # interrupted and fenced on restart, so the notification alone does
        # not require another full flash write.
        if state != "sent":
            self.ops.save()
        if job["current"]:
            self.c.record(job["current"], "fleet_job", "Fleet task",
                          {"job": job["id"], "state": state, "source": job["source"]})

    def _row(self, job):
        return next(r for r in job["rows"] if r["identity"] == job["current"])

    def _close(self, job, state, reason=None):
        if job["private"].get("unattended"):
            self.ops.probes.sessions.pop(job.get("current"), None)
            job.pop("checking_probes", None)
            self.ops.windows.clear()
            if state != "completed":
                self.ops.state["paused"] = True
        for row in job["rows"]:
            if row["state"] == "ready":
                row["state"] = "skipped"
        self.ops._outcome(job["id"], state)
        self._event(job, state, reason)

    def _next(self, job):
        job.pop("inverse", None)
        row = next((r for r in job["rows"] if r["state"] == "ready"), None)
        if not row:
            partial = any(r["state"] in RETRY for r in job["rows"])
            self._close(job, "partial" if partial else "completed")
            return
        key = row["identity"]
        job.update(current=key, index=0)
        if not self.c.radios._link(key):
            row["state"] = "offline"
            self._close(job, "paused", "AP not connected")
            return
        self._send(job, row)

    def _apply_radio(self, key, step, inverse=False):
        diff = step["diff"]
        patch = step["patch"]
        if inverse:
            diff = {name: [after, before] for name, (before, after) in diff.items()}
            patch = {name: pair[1] for name, pair in diff.items()}
        opts = dict(number=step["number"], patch=patch)
        preview = self.c.radio_action(key, dict(opts, action="preview"))
        require(preview["diff"] == diff and diff, STALE)
        self.c.radio_action(key, dict(opts, action="apply", diff=diff, ssids=preview["ssids"]))

    def _check(self, job, row):
        key = row["identity"]
        require(job["revision"] == self.ops.rev and key in self.c._adopted, STALE)
        require(key not in self.ops.state["blocked"], ROLLBACK)
        require(self.c.radios._link(key), "AP not connected")
        require(planning.profile_stamp(self.c) == job["private"]["profiles"], STALE)
        saved = job["private"]["devices"][key]
        require(saved["stamp"] == planning.stamp(self.c, key), STALE)
        require(key not in self.c._joining and key not in self.c._port_pending and key not in self.c._links
                and key not in self.c.radios.active and self.c._apply_status_locked(key) == "confirmed"
                and self.c._upgrades.get(key, {}).get("phase") not in ("uploading", "installing"), BUSY)
        if job["mode"] == "optimize":
            if job["private"].get("automatic"):
                require(len(row["steps"]) == 1 and idle_band(self.ops.devices()[key], row["steps"][0]["number"]), STALE)
            estimate = job["private"].get("compatibility")
            if estimate:
                require(estimate == self.ops.compatibility_trial(key, estimate["number"],
                                                                 job["private"].get("floorplan")), STALE)
            if "floorplan" in job["private"]:
                from .floorplans import installed, UNAVAILABLE
                require(installed(), UNAVAILABLE)
            require(not self.ops.state["paused"] and job["private"]["survey"] == self.ops.generation, STALE)
            require(job["private"]["inventory"] == self.ops.inventory_stamp(), STALE)
        require(time.time() < job["time_limit"], EXPIRED)

    def _send(self, job, row):
        key = row["identity"]
        step = row["steps"][job["index"]]
        c = self.c
        try:
            self._check(job, row)
            row["state"] = "sending"
            if job["mode"] == "optimize" and step["kind"] == "radio":
                self.ops.attempt(key, step["number"])
            self._event(job, "sending")
            with self._writer(key):
                if step["kind"] == "radio":
                    self._apply_radio(key, step)
                elif step["kind"] == "profiles":
                    require(c.assign_profiles(key, step["after"]), STALE)
                else:
                    require(not self.ops.timer_active(key), planning.PROTECTED)
                    send = c._send_led if job["mode"] == "timer" else c.set_led
                    require(send(key, step["after"]), "AP not connected")
            # This AP reports the LED on a roughly 30-second cycle.
            # Allow a second report before deciding the write was lost.
            self.deadline = time.monotonic() + (75 if step["kind"] == "led" else 180)
            row["state"] = "sent"
            self._event(job, "sent")
        except (ValueError, OSError) as exc:
            message = str(exc) if isinstance(exc, ValueError) else "Task storage failed"
            if (row["state"] == "sent" or row["state"] == "sending"
                    and (step["kind"] != "radio" or key in c.radios.active)):
                self._restore(job, row, message)
            elif job["index"]:
                self._previous(job, row, message)
            else:
                row.update(state="failed", reason=message)
                self._close(job, "paused", message)

    def _previous(self, job, row, reason):
        """Unwind only the failed AP, in reverse order, including committed steps."""
        if not job["index"]:
            if job["mode"] == "timer" and job.get("test_done") and not job.get("cancel"):
                job.pop("test_done", None)
                row.pop("reason", None)
                self._done(job, row)
                return
            row["state"] = "rolled_back"
            self._close(job, "cancelled" if job.get("cancel") else "paused", reason)
            return
        job["index"] -= 1
        self._restore(job, row, reason, committed=True)

    def _restore(self, job, row, reason, committed=False):
        """Use the active radio trial first. Undo preceding writes only after readback."""
        key, c = row["identity"], self.c
        step = row["steps"][job["index"]]
        row["reason"] = reason
        if step["kind"] == "radio" and not committed:
            trial = c.radios.active.get(key)
            if trial and trial["phase"] in ("applying", "verifying", "confirming"):
                c.radios.rollback(key, "operator")
            if trial:
                self._event(job, "rolling_back")
                return
            committed = c.radios.last.get(key, {}).get("phase") == "confirmed" and job["state"] == "committing"
            if not committed:
                self._previous(job, row, reason)
                return
        try:
            require(c.radios._link(key) and planning.profile_stamp(c) == job["private"]["profiles"], ROLLBACK)
            self._event(job, "rolling_back")
            with self._writer(key):
                if step["kind"] == "radio":
                    require(key not in c.radios.active, ROLLBACK)
                    job["inverse"] = True
                    self._apply_radio(key, step, inverse=True)
                elif step["kind"] == "profiles":
                    require(planning.profiles(c, key) == step["after"], ROLLBACK)
                    require(c.assign_profiles(key, step["before"]), ROLLBACK)
                else:
                    send = c._send_led if job["mode"] == "timer" else c.set_led
                    require(send(key, step["before"]), ROLLBACK)
            self.deadline = time.monotonic() + 120
        except (OSError, ValueError):
            self._block(job, row)

    def _block(self, job, row):
        row.update(state="recovery_failed", reason=ROLLBACK)
        self.ops.state["blocked"][row["identity"]] = job["id"]
        self._close(job, "recovery_failed", ROLLBACK)

    def _done(self, job, row):
        key = row["identity"]
        snap = job["private"]["devices"][key]
        if row["steps"][job["index"]]["kind"] == "led" and job["mode"] == "rollback":
            self._led_baseline(key, snap["restore_led"])
        snap["stamp"] = planning.stamp(self.c, key)
        job["index"] += 1
        row["verified_steps"] = job["index"]
        if job.get("cancel"):
            self._previous(job, row, "Cancelled by operator")
            return
        if job["index"] < len(row["steps"]):
            if job["mode"] == "optimize":
                row["state"] = "skipped"
                self._close(job, "paused", STALE)
            else:
                self._send(job, row)
            return
        self.ops.track(key, snap["retained"])
        if job["mode"] == "apply":
            self.ops.state["enroll"].pop(key, None)
        row["state"] = "succeeded"
        if any(r["state"] == "ready" for r in job["rows"]):
            if job["mode"] == "optimize":
                self._close(job, "paused", STALE)
            elif key == job["pilot"]:
                self._event(job, "pilot_check")
            else:
                self._next(job)
        else:
            self._next(job)

    def _led_baseline(self, key, value):
        if value is None:
            self.c._led_desired.pop(key, None)
        else:
            self.c._led_desired[key] = value

    def action(self, jid, action, data, source="isapi"):
        job = self.find(jid)
        require(job is self.active(), NOT_RUNNING)
        row = self._row(job)
        key = row["identity"]
        require(data.get("identity") == key and type(data.get("index")) is int and data["index"] == job["index"], STALE)
        def accepted():
            self.ops._audit(action, source, job=jid, targets=[key], outcome="accepted")

        if action == "cancel":
            accepted()
            job["cancel"] = True
            if job["state"] == "pilot_check":
                self._close(job, "cancelled")
            elif job["state"] != "rolling_back":
                self._restore(job, row, "Cancelled by operator")
        elif action == "continue":
            require(job["state"] == "pilot_check", NOT_RUNNING)
            require(data.get("checked") is True, VERIFY)
            accepted()
            self._next(job)
        elif action == "confirm":
            require(job["state"] in ("confirming", "verify"), NOT_RUNNING)
            require(data.get("checked") is True, VERIFY)
            require(self.c.radios._link(key) and self.c._apply_status_locked(key) == "confirmed", UNAVAILABLE)
            if job["state"] == "confirming":
                trial = self.c.radios.active.get(key)
                require(trial and trial["phase"] == "confirming", NOT_RUNNING)
                with self._writer(key):
                    self.c.radio_action(key, dict(action="confirm", token=trial["token"]))
                accepted()
                self._event(job, "committing")
            else:
                accepted()
                self._done(job, row)
        else:
            raise ValueError(NOT_RUNNING)
        return public(job, self.c)

    def tick(self):
        job = self.active()
        if not job or job["state"] in ("pilot_check", "sending", "queued"):
            return
        row = self._row(job)
        key = row["identity"]
        step = row["steps"][job["index"]]
        restoring = job["state"] == "rolling_back"
        c = self.c
        if step["kind"] == "radio":
            trial = c.radios.active.get(key)
            if trial:
                phase = trial["phase"]
                if (job["private"].get("compatibility") and not restoring
                        and phase in ("applying", "verifying", "confirming")):
                    device = self.ops.devices().get(key, {})
                    n = step["number"]
                    if job.get("cancel") or self.ops.state["paused"]:
                        self._restore(job, row, "Cancelled by operator" if job.get("cancel") else "Optimization paused")
                        return
                    if (any(s.get("radio") in (None, n) for s in device.get("stations", ()))
                            or any(r["radio_id"] == n and r.get("reported_clients")
                                   for r in device.get("radio_status", ()))):
                        self._restore(job, row, "Client connected")
                        return
                if (job["private"].get("unattended") and not restoring
                        and phase in ("applying", "verifying", "confirming")):
                    try:
                        if not self.ops.probes.postflight(job, step, trial):
                            return
                    except ValueError as exc:
                        self._restore(job, row, str(exc))
                        return
                if phase == "recovery_failed":
                    self._block(job, row)
                elif phase == "confirming" and restoring and job.get("inverse"):
                    # Already verified against this AP's own saved snapshot.
                    # A failed restore is never treated as a successful trial.
                    try:
                        with self._writer(key):
                            require(trial["diff"] == {k: [v[1], v[0]] for k, v in step["diff"].items()}, ROLLBACK)
                            c.radio_action(key, dict(action="confirm", token=trial["token"]))
                    except (ValueError, OSError):
                        c.radios.rollback(key, "operator")
                elif phase == "confirming" and not restoring and job["state"] != "confirming":
                    if not (job["private"].get("automatic") or job["private"].get("unattended")):
                        self._event(job, "confirming")
                    else:
                        # radio_action rechecks both radio reports and WLAN inventories.
                        try:
                            require(not self.ops.state["paused"] and not job.get("cancel")
                                    and c.radios._link(key) and c._apply_status_locked(key) == "confirmed", UNAVAILABLE)
                            with self._writer(key):
                                c.radio_action(key, dict(action="confirm", token=trial["token"]))
                        except (ValueError, OSError):
                            c.radios.rollback(key, "operator")
                        else:
                            self._event(job, "committing")
                elif phase in ("rolling_back", "checking_restore", "rejoining", "cancelling") and not restoring:
                    self._event(job, "rolling_back")
                return
            last = c.radios.last.get(key, {})
            if last.get("phase") == "confirmed" and last.get("number") == step["number"]:
                if job.pop("inverse", False):
                    self._previous(job, row, row.get("reason") or ROLLBACK)
                elif restoring:
                    # A cancel raced the AP's final commit acknowledgement.
                    self._restore(job, row, row.get("reason") or ROLLBACK, committed=True)
                else:
                    self._done(job, row)
            elif last.get("phase") == "rolled_back":
                if job.pop("inverse", False):
                    self._block(job, row)
                else:
                    if (last.get("reason") == "timeout" and job.get("checking_probes") and
                            not job.get("cancel") and not row.get("reason")):
                        row["reason"] = PROBE_TIMEOUT
                    self._previous(job, row, row.get("reason") or "Radio trial rolled back")
            else:
                self._block(job, row)
            return
        expected = step["before" if restoring else "after"]
        online = bool(c.radios._link(key))
        if step["kind"] == "led":
            success = online and planning.led_state(c, key) is expected and key not in c._led_written
            failed = False
        else:
            status = c._apply_status_locked(key)
            success = online and status == "confirmed" and planning.profiles(c, key) == expected
            failed = status in ("failed", "timed_out")
        if success and restoring:
            if step["kind"] == "led":
                self._led_baseline(key, job["private"]["devices"][key]["previous_led"])
            self._previous(job, row, row.get("reason"))
        elif success and job["mode"] == "timer":
            if job["state"] != "led_trial":
                self.deadline = time.monotonic() + LED_TRIAL_SECONDS
                self._event(job, "led_trial")
            elif time.monotonic() >= self.deadline:
                job["test_done"] = True
                self._restore(job, row, None)
        elif success and step["kind"] == "led":
            self._done(job, row)
        elif success and job["state"] == "sent":
            self.deadline = time.monotonic() + 120
            self._event(job, "verify")
        elif failed or time.monotonic() >= self.deadline:
            if restoring:
                self._block(job, row)
            else:
                self._restore(job, row, TIMEOUT)
