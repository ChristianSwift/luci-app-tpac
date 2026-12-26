"""Controller-owned radio trials. Only the DTLS loop sends or retries commands."""
from __future__ import annotations

import copy
import logging
import time
import uuid

from . import control, radio
from .identification import device_key
from . import wifi_profile as wp

LOG = logging.getLogger("tpac.radio")
BUSY = "AP is busy, retry after configuration completes"
UNSUPPORTED = "Radio control is unavailable for this AP"
CHECK_SECONDS = 75
CONFIRM_SECONDS = 120
MAX_TEMPLATES = 16
# The V2 can flush an intermediate WLAN list just after the last Add
# response, followed by the complete one in the same event burst.
WLAN_SETTLE_SECONDS = 2


def _name(value):
    if (not isinstance(value, str) or not 1 <= len(value) <= 48 or value != value.strip()
            or not value.isprintable() or value in ("__proto__", "prototype", "constructor")):
        raise ValueError("Invalid radio template name")
    return value


def _number(n):
    if type(n) is not int or n not in radio.BASE:
        raise ValueError("Invalid radio ID")
    return n


def _same(n, sample, cfg):
    # Power can be clamped by hardware. Enforce it during a power trial, not
    # as proof of radiated power or a reason to disrupt a working legacy AP.
    return sample and radio.matches_phy(n, (sample["mode"], sample["channel"]), (cfg["mode"], cfg["channel"]))


class RadioManager:
    """All entry points run under the controller lock. Never persist a candidate as good."""

    def __init__(self, controller):
        self.c = controller
        self.capability_snapshot = lambda: {}
        self.good = {}
        self.templates = {}
        self.active = {}
        self.last = {}
        self._local_channels = {}
        self._watch_at = 0

    def forget(self, key):
        for d in (self.good, self.templates, self.active, self.last, self._local_channels):
            d.pop(key, None)

    def dump(self):
        return dict(good=self.good, templates=self.templates,
                    pending={k: dict(number=v["number"], token=v["token"], attempted=v.get("attempted", False))
                             for k, v in self.active.items()})

    def load(self, raw):
        if not isinstance(raw, dict):
            return
        for key in self.c._adopted:
            try:
                stored = raw.get("good", {}).get(key, {})
                for n in radio.BASE:
                    diff = stored.get(str(n), {})
                    cfg = radio.validate(n, diff, writable=True, local_auto=True)
                    radio.combination(cfg)
                    if diff:
                        self.good.setdefault(key, {})[n] = diff
                if not any(self.good.get(key, {}).get(n, {}).get("enabled", True) for n in radio.BASE):
                    raise ValueError()
            except (ValueError, TypeError, AttributeError, KeyError):
                LOG.warning("Ignoring incompatible saved radio settings for %s", key)
                self.good.pop(key, None)
            # A removed option in a template must never reset the live AP.
            library = raw.get("templates")
            templates = library.get(key) if isinstance(library, dict) else {}
            for name, item in templates.items() if isinstance(templates, dict) else ():
                if len(self.templates.get(key, {})) >= MAX_TEMPLATES:
                    break
                try:
                    n = _number(item["number"])
                    patch = item["patch"]
                    radio.template(n, patch)
                    self.templates.setdefault(key, {})[_name(name)] = dict(number=n, patch=patch)
                except (ValueError, TypeError, AttributeError, KeyError):
                    LOG.warning("Ignoring incompatible saved radio template for %s", key)
            try:
                item = raw.get("pending", {}).get(key)
                if item:
                    self.active[key] = dict(number=_number(item["number"]), token=str(item["token"])[:32],
                                            phase="recovery_failed" if item.get("attempted") else "recovering",
                                            attempted=bool(item.get("attempted")), reason="interrupted")
            except (ValueError, TypeError, AttributeError, KeyError):
                LOG.warning("Ignoring invalid radio transaction for %s", key)

    def supported(self, key):
        return radio.supported(self.c._devices.get(key, {}), self.c._device_country.get(key))

    def config(self, key, session=None):
        saved = self.good.get(key, {}) if self.supported(key) else {}
        result = {n: dict(radio.defaults(n), **saved.get(n, {})) for n in radio.BASE}
        # Never replay local ACS on a new connection without its own DCS
        # flag. Keep the saved preference for a subsequent capable join.
        if any(cfg["channel"] == 0 for cfg in result.values()):
            link = session if session is not None else self._link(key)
            if link and not self._dcs(link):
                for n, cfg in result.items():
                    if cfg["channel"] == 0:
                        cfg["channel"] = radio.defaults(n)["channel"]
        return result

    @staticmethod
    def _dcs(link):
        monitor = getattr(getattr(link, "radio", None), "rf", None)
        return getattr(monitor, "advertised", {}).get("dcs") is True

    def _restore_snapshot(self):
        # Directory sync can fail *after* rename made the new file visible.
        # Persist the reverted in-memory state once, without a retry loop.
        try:
            self.c._save_state()
        except OSError as exc:
            LOG.error("Could not persist the previous radio state: %s", exc)

    def for_join(self, key, session):
        trial = self.active.get(key)
        force = False
        if trial and self.supported(key):
            if trial.get("session") is not session and trial.get("attempted"):
                self.failed(key, "interrupted")
            elif not trial.get("attempted"):
                # A trial may have changed the AP while the previous tag still
                # matches. A warm KEEP must not be used to recover that trial.
                trial.update(phase="rejoining", session=session, attempted=True,
                             deadline=time.monotonic() + 180, reason="interrupted")
                try:
                    self.c._save_state()
                except OSError:
                    trial.update(phase="recovery_failed", reason="storage")
                    trial.pop("deadline", None)
                    self._restore_snapshot()
                    raise
            force = trial["phase"] == "rejoining"
        return self.config(key, session), force

    def _link(self, key):
        s = self.c._sessions.get(self.c._remote_for(key))
        return s if s and s.established else None

    def _available(self, key, session):
        return (key in self.c._adopted and self.supported(key) and session is not None
                and session._legacy_radio and session._sync is not None
                and set(control.LEGACY_PAIR) <= self.c._networks_for_identity(key).keys())

    def _repairable_join(self, key, session):
        """Only final radio verification failed. Never bypass a rejected WLAN."""
        status = self.c._apply_status.get(key, {})
        return (session is not None and session.incomplete_join and key in self.c._joining
                and self.c._apply_status_locked(key) == "timed_out"
                and status.get("sequence_pending") and not status.get("pending_slots")
                and not status.get("country_pending"))

    @staticmethod
    def _healthy(readings, config, networks, skip=None):
        for n, cfg in config.items():
            if n == skip:
                continue
            if cfg["enabled"]:
                if not _same(n, readings.read(n), cfg) or readings.complete(n, networks) is not True:
                    return False
            elif readings.slots(n) != {}:
                # A missing or non-empty inventory conflicts with admin-off.
                # Allow re-enabling that band, not disrupting the active one.
                return False
        return True

    def slot_limits(self, key):
        from .slot_limits import limits
        device = self.c._devices.get(key, {})
        stored = self.capability_snapshot().get("caps", {}).get(key)
        cap = stored[1] if stored and stored[0] == device_key(device) else {}
        return limits(device, cap, wp.MAX_WLANS_PER_RADIO)

    def _options(self, key, n):
        allowed = copy.deepcopy(radio.choices(n))
        device = self.c._devices[key]
        channels = device.get("channels")
        # Match the snapshot to the current AP before using per-band limits.
        # FAT-only values, whole-device totals and ambiguous variants are advisory.
        stored = self.capability_snapshot().get("caps", {}).get(key)
        spec, limits, hardware = {}, {}, {}
        if stored and stored[0] == device_key(device) and stored[1].get("matched"):
            cap = stored[1]
            hardware = cap.get("hardware_limits", {}).get(radio.BANDS[n].split()[0], {})
            specs = cap.get("specifications", [])
            if len(specs) == 1 and specs[0].get("scope") == "FIT":
                spec = specs[0]
            for row in cap.get("radios", []):
                if row.get("id") == n and row.get("band") == radio.BANDS[n]:
                    limits = row.get("limits", {})
                    break
            levels = radio.power_levels(n, cap)
            if levels is not None:
                # Older profiles list trial values (17/20), not the entire range.
                allowed["power"] = levels
                limits = {k: v for k, v in limits.items() if k != "power"}
        if hardware:
            bounds = allowed["max_clients"]
            bounds["max"] = min(bounds["max"], hardware.get("clients", bounds["max"]))
            if hardware.get("clients"):
                spec = dict(spec, clients={})
            if "mutex_channel" in hardware and not channels:
                allowed["channel"] = [v for v in allowed["channel"] if v in hardware["mutex_channel"]]
        if channels:
            allowed["channel"] = [v for v in allowed["channel"] if v in channels]
        allowed = radio.restrict(allowed, radio.BANDS[n].split()[0], spec, limits)
        if self.supported(key) and allowed.get("channel") and self._dcs(self._link(key)):
            allowed["channel"] = [0] + allowed["channel"]
        return allowed

    def _check_options(self, key, n, patch, allowed=None):
        radio.validate(n, patch, writable=True, local_auto=True)
        if allowed is None:
            allowed = self._options(key, n)
        for field, value in patch.items():
            spec = allowed[field]
            if isinstance(spec, dict):
                if value == spec.get("default") or spec["min"] <= value <= spec["max"]:
                    continue
            elif value in spec:
                continue
            raise ValueError("Unsupported radio setting")
        return allowed

    def describe(self, key, device, networks):
        session = self._link(key)
        readings = getattr(session, "radio", None)
        if not isinstance(readings, radio.Readings):
            readings = None
        known = self.supported(key)
        current = self.config(key)
        trial = self.active.get(key)
        state = self.last.get(key)
        if trial:
            state = {k: trial[k] for k in ("number", "token", "phase", "reason", "diff") if k in trial}
            if trial.get("slot") and trial["phase"] in ("applying", "rolling_back"):
                state["slot"] = trial["slot"]
            if "deadline" in trial:
                state["remaining"] = max(0, int(trial["deadline"] - time.monotonic()))
            if trial["phase"] in ("applying", "verifying", "confirming", "committing"):
                current[trial["number"]] = trial["target"]
        ready = bool(known and readings and self._available(key, session))
        idle = ready and not trial and session.can_update_pair()
        delivery = self.c._apply_status_locked(key)
        delivered = delivery == "confirmed"
        items = []
        count = device.get("max_radios")
        ids = set(radio.BASE) if known else set()
        if readings:
            ids.update(readings.samples)
        if not ids and type(count) is int and 0 < count <= 31:
            ids.update(range(1, count + 1))
        for n in sorted(ids):
            cfg = current.get(n) if known else None
            sample = readings.samples.get(n) if readings else None
            after = 0
            phase = trial["phase"] if trial and n == trial["number"] else None
            if phase in ("applying", "verifying", "rolling_back", "checking_restore", "cancelling"):
                after = trial.get("since", 0)
            observed = readings.read(n, after) if readings else None
            reason = None
            if not session:
                reason = "offline"
            elif cfg and not cfg["enabled"]:
                reason = "disabled"
                observed = None
            elif after and not observed:
                reason = "waiting"
            elif not observed:
                reason = "stale" if sample else "unreported"
            elif cfg and not _same(n, observed, cfg):
                reason = "mismatch"
            inventory = readings.inventory if readings else None
            counts = readings.slots(n, after) if readings and cfg else None
            if cfg and cfg["enabled"] and not reason and readings.reporting_slots and counts is None:
                reason = "waiting" if after else "stale" if n in readings.bsses else "unreported"
            if cfg and not cfg["enabled"] and session:
                if counts:
                    reason = "mismatch"
                elif counts is None:
                    reason = "waiting" if after else "stale" if readings and n in readings.bsses else "unreported"
            # In-flight adds necessarily produce partial inventories. Do not
            # turn them into missing-SSID alarms while the AP is rebuilding.
            if session and cfg and (delivery == "pending" or phase in (
                    "applying", "rolling_back", "repairing", "cancelling")):
                reason, counts = "waiting", None
            live = counts if cfg and cfg["enabled"] else None
            ssids = []
            for slot in control.radio_slots(networks, n):
                w = networks[slot]
                wlan = wp.SLOT_BY_NAME[slot].wlan_id
                ssids.append(dict(slot=slot, ssid=w.ssid, hidden=w.hidden, vlan=w.vlan,
                                  reported=None if live is None else wlan in live,
                                  reported_clients=live.get(wlan) if live is not None else None,
                                  last_replay=readings.wlans.get(slot) if readings else None,
                                  listed_at_join=None if inventory is None else (n, w.ssid_bytes()) in inventory))
            if not reason and any(w["reported"] is False for w in ssids):
                reason = "missing_ssid"
            elif not reason and live is not None and len(live) != len(ssids):
                reason = "mismatch"
            allowed = self._options(key, n) if ready and cfg else {}
            items.append(dict(radio_id=n, band=radio.BANDS.get(n) if known else None,
                              rescan_in=readings.rescan_in(n) if readings and cfg and cfg["enabled"] else 0,
                              slots_at=readings.bsses[n][1] if counts is not None else None,
                              reported_wlans=len(counts) if counts is not None else None,
                              reported_clients=sum(counts.values()) if counts is not None else None,
                              counts_stable=bool(delivered and ready and not reason and live and not trial
                                                 and readings.complete(n, networks, after)
                                                 and readings.stable_counts(n, after)),
                              desired=cfg, ack=readings.acks.get(n) if readings else None,
                              observed=observed, observed_at=sample[1] if sample else None,
                              source="ap_resource" if observed else None, condition=reason,
                              defaults=radio.defaults(n) if ready and cfg else {},
                              allowed=allowed, mode_rules=radio.mode_rules(allowed) if allowed else {}, ssids=ssids,
                              can_apply=bool(idle and delivered and cfg and self._healthy(
                                  readings, current, networks, n if not cfg["enabled"] else None)),
                              can_repair=bool(idle and cfg and cfg["enabled"]
                                              and (delivered or self._repairable_join(key, session))
                                              and current[3-n]["enabled"] and "enabled" in radio.VERIFIED[n]
                                              and _same(3-n, readings.read(3-n), current[3-n])
                                              and readings.complete(3-n, networks) is True)))
        return dict(radio_status=items, radio_transaction=copy.deepcopy(state),
                    radio_templates=copy.deepcopy(self.templates.get(key, {})) if known else {})

    def _template(self, key, action, opts):
        name = _name(opts.get("name"))
        items = self.templates.get(key, {})
        new = dict(items)
        if action == "delete":
            if name not in items:
                raise ValueError("Unknown radio template")
            del new[name]
        else:
            n = _number(opts.get("number"))
            patch = opts.get("patch")
            if not patch or name in items or len(items) >= MAX_TEMPLATES:
                raise ValueError("Invalid or duplicate radio template")
            radio.template(n, patch)
            radio.linked(self._check_options(key, n, patch), patch)
            new[name] = dict(number=n, patch=dict(patch))
        self.templates[key] = new
        try:
            self.c._save_state()
        except OSError:
            self.templates[key] = items
            self._restore_snapshot()
            raise
        return dict(ok=True, templates=copy.deepcopy(new))

    def _plan(self, key, opts):
        n = _number(opts.get("number"))
        config = self.config(key)
        patch = opts.get("patch")
        if "template" in opts:
            item = self.templates.get(key, {}).get(_name(opts["template"]))
            if not item or item["number"] != n or patch is not None:
                raise ValueError("Unknown radio template")
            patch = item["patch"]
        if not patch:
            raise ValueError("Invalid radio fields")
        allowed = self._check_options(key, n, patch)
        old = config[n]
        switch_only = set(patch) == {"enabled"}
        patch = radio.linked(allowed, patch, old)
        target = dict(old, **patch)
        # A complete radio bundle resends inherited fields. Re-evaluate the
        # whole target at apply time, even if a catalog changed after preview.
        if target["enabled"]:
            self._check_options(key, n, target, allowed)
        # Older stored configurations may have kick alone. Do not discard
        # them on load, but require the AC invariant for new RSSI changes.
        if patch.keys() & {"kick", "reject"} and target["kick"] and not target["reject"]:
            raise ValueError("Incompatible radio settings")
        radio.combination(target)
        diff = {k: [old[k], v] for k, v in patch.items() if v != old[k]}
        if (not target["enabled"] and not config[3-n]["enabled"]
                or (not target["enabled"] or not old["enabled"]) and not switch_only and set(diff) - {"enabled"}):
            raise ValueError("Keep one radio enabled and change radio state separately")
        return n, old, target, diff

    def action(self, key, opts):
        if not isinstance(opts, dict):
            raise ValueError("Invalid radio fields")
        action = opts.get("action")
        if not isinstance(action, str):
            raise ValueError("Unknown radio action")
        fields = {
            "save": {"name", "number", "patch"}, "delete": {"name"},
            "preview": {"number", "patch", "template"}, "apply": {"number", "patch", "template", "diff", "ssids"},
            "repair": {"number", "ssids"}, "confirm": {"token"}, "rollback": {"token"}, "recover": {"token"}
        }
        if action not in fields:
            raise ValueError("Unknown radio action")
        if opts.keys() - fields[action] - {"action"}:
            raise ValueError("Invalid radio fields")
        trial = self.active.get(key)
        session = self._link(key)
        if key not in self.c._adopted or not self.supported(key):
            raise ValueError(UNSUPPORTED)
        if action in ("confirm", "rollback", "recover"):
            if not trial or opts.get("token") != trial["token"]:
                raise ValueError("Radio trial has expired")
            if action == "recover" and trial["phase"] == "recovery_failed" and session:
                trial.update(phase="recovering", attempted=False)
                try:
                    self.c._save_state()
                except OSError:
                    trial.update(phase="recovery_failed", attempted=True)
                    self._restore_snapshot()
                    raise
                self.c._sessions.pop(session.remote, None)
                session.close(notify=True)
            elif action == "rollback" and trial["phase"] in ("applying", "verifying", "confirming"):
                self.rollback(key, "operator")
            elif (action == "confirm" and trial["phase"] == "confirming"
                  and session and trial["session"] is session and time.monotonic() < trial["deadline"]
                  and self._verified(key, trial) is True):
                self._send(key, trial, "committing")
            else:
                raise ValueError("Radio trial has expired")
            return dict(ok=True, phase=trial["phase"])
        if action in ("save", "delete"):
            return self._template(key, action, opts)
        if not self._available(key, session):
            raise ValueError(UNSUPPORTED)
        repair = action == "repair"
        retry_join = repair and self._repairable_join(key, session)
        if (trial or not session.can_update_pair()
                or not retry_join and self.c._apply_status_locked(key) != "confirmed"):
            raise ValueError(BUSY)
        n = _number(opts.get("number"))
        config = self.config(key)
        networks = self.c._networks_for_identity(key)
        affected = [networks[k].ssid for k in control.radio_slots(networks, n)]
        if repair:
            # User-requested, one band only. The target may be silent. Never
            # cycle the only working radio or apply deferred profile edits.
            if ("enabled" not in radio.VERIFIED[n] or not all(v["enabled"] for v in config.values())
                    or opts.get("ssids") != affected):
                raise ValueError("Radio settings changed, preview again")
            old = config[n]
            target, diff = dict(old, enabled=False), {}
        else:
            n, old, target, diff = self._plan(key, opts)
            if action == "preview" or not diff:
                return dict(ok=True, phase="preview" if diff else "unchanged", diff=diff, ssids=affected)
            preview = opts.get("diff")
            # A second operator may have edited WLANs since the preview.
            # Never substitute the new impact list for one the caller omitted.
            if (opts.get("ssids") != affected or preview != diff
                    or any(type(v) is not type(diff[k][i])
                           for k, pair in preview.items() for i, v in enumerate(pair))):
                raise ValueError("Radio settings changed, preview again")
        if not self._healthy(session.radio, config, networks, n if repair or not old["enabled"] else None):
            raise ValueError("Waiting for current AP radio reports")
        phase = "repairing" if repair else "applying"
        trial = dict(number=n, session=session, token=uuid.uuid4().hex, diff=diff,
                     old=old, target=target, phase=phase)
        if repair:
            trial["reason"] = "repair"
            trial["retry_join"] = retry_join
        self.active[key] = trial
        try:
            self.c._save_state()
            self._send(key, trial, phase)
        except (OSError, ValueError):
            self.active.pop(key, None)
            self._restore_snapshot()
            raise
        return dict(ok=True, phase=phase, token=trial["token"], diff=diff, ssids=affected)

    def _send(self, key, trial, phase):
        n = trial["number"]
        tx = next(self.c._txid_stream(key))
        if phase in ("committing", "restoring_tag"):
            config = self.config(key)
            if phase == "committing":
                config[n] = trial["target"]
            seq = control.ConfigSequence(country=self.c._device_country.get(key),
                                         networks=self.c._networks_for_identity(key), ap_mac=self.c._ap_mac(key))
            seq.use_legacy_radio(config)
            message = seq.sync.commit(tx)
        else:
            cfg = trial["target" if phase in ("applying", "repairing") else "old"]
            message = radio.request(n, cfg, tx)
            # Basic/advanced PHY changes on the V2 delete *every* VAP on
            # this radio, even when the update itself succeeds (code 0).
            # Both the forward and reverse paths must restore all BSSes.
            slots = control.radio_slots(self.c._networks_for_identity(key), n)
            trial.update(replay=slots if cfg["enabled"] else [], slot=None)
            for slot in slots:
                trial["session"].radio.wlans.pop(slot, None)
        if not trial["session"].queue_radio(message):
            raise ValueError(BUSY)
        now = time.monotonic()
        # The tag persists the already verified batch. Its ACK must still
        # agree with the latest observations since that batch's final ACK.
        if phase not in ("committing", "restoring_tag"):
            trial["session"].radio.acks.pop(n, None)
            trial["since"] = now
        trial.update(phase=phase, tx=tx, deadline=now+CHECK_SECONDS)
        self.c.record(key, "radio_" + phase, "Radio configuration", {"radio": n, "transaction": tx})

    def _replay_next(self, key, t):
        slot = t["replay"].pop(0)
        network = self.c._networks_for_identity(key)[slot]
        tx = next(self.c._txid_stream(key))
        message = control.legacy_psk(wp.encode(wp.SLOT_BY_NAME[slot], tx, network))
        if not t["session"].queue_radio(message):
            self.failed(key, "busy")
            return
        now = time.monotonic()
        t.update(slot=slot, tx=tx, since=now, deadline=now+CHECK_SECONDS)
        self.c.record(key, "radio_wlan", "Restoring SSID on radio", {"radio": t["number"], "slot": slot})

    def _verified(self, key, trial):
        target = self.config(key)
        n = trial["number"]
        if trial["phase"] in ("verifying", "confirming", "committing"):
            target[n] = trial["target"]
        pending = False
        networks = self.c._networks_for_identity(key)
        for number, cfg in target.items():
            row = trial["session"].radio.read(number, trial["since"])
            if not cfg["enabled"]:
                counts = trial["session"].radio.slots(number, trial["since"])
                if row or counts:
                    return False
                # On this WTP, disabled radios still send a type 45 list
                # with count zero. Silence alone cannot prove an admin-off.
                if counts is None:
                    pending = True
                continue
            slots = trial["session"].radio.complete(number, networks, trial["since"])
            if slots is False:
                # A snapshot of the primary alone was observed 1 ms after
                # the last ACK, 3 ms before the full primary + VLAN list.
                # Defer only the changed band's early negative result. Do
                # not accept it, extend the deadline, or mask a later loss.
                if (number == n and trial["phase"] in ("verifying", "checking_restore")
                        and time.monotonic() - trial["since"] < WLAN_SETTLE_SECONDS):
                    pending = True
                    continue
                return False
            if not row or slots is None:
                pending = True
                continue
            if not _same(number, row, cfg) or (number == n and "power" in trial["diff"] and row["power"] != cfg["power"]):
                return False
        return None if pending else True

    def ack(self, key, data):
        t = self.active.get(key)
        if not t or t.get("tx") != data["transaction"] or t.get("session") is not self._link(key):
            return
        phase = t["phase"]
        t.pop("tx", None)
        if phase in ("applying", "rolling_back"):
            result = dict(code=data["code"], at=int(time.time()), scope=phase)
            if t.get("slot"):
                t["session"].radio.wlans[t["slot"]] = result
            else:
                t["session"].radio.acks[t["number"]] = result
        if phase in ("cancelling", "repairing"):
            self.rollback(key, t["reason"] if phase == "cancelling" or data["code"] == 0 else "rejected")
        elif data["code"] != 0:
            reason = "timeout" if data["code"] is None else "rejected"
            if phase in ("rolling_back", "restoring_tag"):
                self.failed(key, reason)
            else:
                self.rollback(key, reason)
        elif phase in ("committing", "restoring_tag"):
            if self._verified(key, t) is True:
                self.finish(key, phase == "committing")
            elif phase == "committing":
                self.rollback(key, "mismatch")
            else:
                self.failed(key, "mismatch")
        elif t["replay"]:
            self._replay_next(key, t)
        else:
            # A report that arrived before the last BSS was acknowledged
            # cannot prove that the completed batch is still running.
            now = time.monotonic()
            t.update(phase="verifying" if phase == "applying" else "checking_restore",
                     since=now, deadline=now+CHECK_SECONDS)

    def rollback(self, key, reason):
        t = self.active[key]
        t["reason"] = reason
        if "tx" in t:
            t["phase"] = "cancelling"
        elif t["session"] is not self._link(key):
            t["phase"] = "recovering"
        else:
            try:
                self._send(key, t, "rolling_back")
            except ValueError:
                self.failed(key, "busy")

    def failed(self, key, reason):
        t = self.active[key]
        t.update(phase="recovery_failed", reason=reason, attempted=True)
        t.pop("deadline", None)
        t.pop("tx", None)
        self.c.record(key, "radio_recovery_failed", "Radio recovery failed", {"radio": t["number"], "reason": reason})
        self.c._save_state()

    def finish(self, key, keep):
        t = self.active.pop(key)
        n = t["number"]
        previous = self.good.get(key)
        if keep:
            base = radio.defaults(n)
            diff = {k: v for k, v in t["target"].items() if v != base[k]}
            # Match load(): only persist actual overrides, including when
            # the last configured radio returns to its factory settings.
            good = dict(previous or {})
            if diff:
                good[n] = diff
            else:
                good.pop(n, None)
            if good:
                self.good[key] = good
            else:
                self.good.pop(key, None)
        try:
            self.c._save_state()
        except OSError:
            if previous is None:
                self.good.pop(key, None)
            else:
                self.good[key] = previous
            self.active[key] = t
            if keep:
                self._restore_snapshot()
                self.rollback(key, "storage")
            else:
                self.failed(key, "storage")
            return
        phase = "confirmed" if keep else "rolled_back"
        if t.get("reason") == "repair":
            phase = "repaired"
            if t.get("retry_join") and self._repairable_join(key, t["session"]):
                t["session"].incomplete_join = False
                self.c._apply_status[key].pop("timed_out", None)
                self.c._session_event(key, "config_complete", "Configuration complete")
        self.last[key] = dict(number=n, phase=phase, reason=None if phase == "repaired" else t.get("reason"))
        self.c.record(key, "radio_" + self.last[key]["phase"], "Radio configuration", self.last[key])

    def _watch_channels(self):
        """Record confirmed local channel changes, without a scan or controller write."""
        current = {}
        for key, bands in self.good.items():
            if key in self.active or not any(s.get("channel") == 0 for s in bands.values()):
                continue
            link = self._link(key)
            if (not self._dcs(link) or not self.supported(key) or key in self.c._joining
                    or self.c._apply_status_locked(key) != "confirmed"):
                continue
            epoch = link.radio.rf.epoch
            for n, cfg in self.config(key, link).items():
                if not cfg["enabled"] or cfg["channel"] != 0:
                    continue
                reading = link.radio.read(n)
                if not _same(n, reading, cfg):
                    continue
                channel = reading["channel"]
                current.setdefault(key, {})[n] = (epoch, channel)
                previous = self._local_channels.get(key, {}).get(n)
                if previous and previous[0] is epoch and previous[1] != channel:
                    self.c.record(key, "radio_local_channel", "AP selected a new channel",
                                  dict(radio=n, previous=previous[1], channel=channel))
        self._local_channels = current

    def tick(self):
        now = time.monotonic()
        if now >= self._watch_at:
            self._watch_at = now + 5
            self._watch_channels()
        for key, t in list(self.active.items()):
            phase = t["phase"]
            if phase in ("recovering", "recovery_failed"):
                continue
            # A fresh discovery may temporarily omit the product name. The
            # next authenticated JOIN determines the binding for recovery.
            if self._link(key) is not t["session"] or not self.c._devices.get(key, {}).get("model"):
                t.update(phase="recovering", reason="interrupted")
                t.pop("deadline", None)
                continue
            if not self.supported(key):
                self.failed(key, "unsupported")
                continue
            if phase == "rejoining":
                state = self.c._apply_status_locked(key)
                if state in ("failed", "timed_out") or now >= t["deadline"]:
                    self.failed(key, "interrupted")
                continue
            if now >= t["deadline"]:
                if phase in ("checking_restore", "rolling_back", "restoring_tag", "cancelling"):
                    self.failed(key, "timeout")
                else:
                    self.rollback(key, "timeout")
            elif phase in ("verifying", "checking_restore", "confirming"):
                verified = self._verified(key, t)
                if verified is False:
                    if phase == "checking_restore":
                        self.failed(key, "mismatch")
                    else:
                        self.rollback(key, "mismatch")
                elif verified and phase == "verifying":
                    t.update(phase="confirming", deadline=now+CONFIRM_SECONDS)
                elif verified and phase == "checking_restore":
                    self._send(key, t, "restoring_tag")
