"""TPAC fleet and radio planning, serialized by the existing controller lock."""
from __future__ import annotations

import copy
from datetime import datetime
import logging
from pathlib import Path
import time
import uuid

from . import audit, diagnostics, fleet, floorplans, jobs, migration, planning, radio, rf_guard, rrm, tuning, wifi_profile as wp
from . import maintenance as ap_maintenance
from .fleet import require
from .planning import STALE
from .radio_manager import BUSY

LOG = logging.getLogger("tpac.operations")
SCHEMA = 1
CLOCK_FILE = Path("/var/state/dnsmasqsec")


def clock_ready():
    # OpenWrt's ntp hotplug handler creates this tmpfs marker on stratum.
    # An RTC alone or a plausible date is not evidence of synchronization.
    return CLOCK_FILE.is_file() and time.time() > 1704067200


def blank():
    return dict(schema=SCHEMA, revision=0, config=fleet.blank(), jobs=[], tracking={}, blocked={}, ap_maintenance={},
                removed=[], enroll={}, timers={}, schedule_results={}, paused=False, history=[], audit=[], manual={}, attempts={}, witnesses={},
                floorplans={}, floorplan_seq=0)


class Operations:
    def __init__(self, controller):
        self.c = controller
        self.state = blank()
        self.queue = jobs.Queue(self)
        self.previews = {}
        self.admissions = {}
        self.samples = {}
        self.stations = diagnostics.StationReadings(controller.observe_link)
        self.windows = {}
        self.probes = rf_guard.Witnesses(self)
        self.generation = 0
        self.due = {}
        self.next_tick = 0
        self._led_seen = {}
        self._last_led = {}
        self._first_led = {}
        self._clock_ready = clock_ready
        self._error = False
        self.map_error = None

    @property
    def rev(self):
        return self.state["revision"]

    @property
    def cfg(self):
        return self.state["config"]

    def load(self, raw):
        if raw is None:
            return
        original = raw
        try:
            require(isinstance(raw, dict) and raw.get("schema") == SCHEMA)
            try:
                floorplans.verify_storage(raw.get("floorplans", {}), raw.get("floorplan_seq", 0))
                self.map_error = None
            except (KeyError, TypeError, ValueError, RecursionError):
                # Keep the original bytes' contents available for repair without
                # disabling unrelated recovery tasks or survey-only calculations.
                LOG.error("Wireless plan storage needs repair")
                self.map_error = {k: raw[k] for k in ("floorplans", "floorplan_seq") if k in raw}
                raw = dict(raw, floorplans={}, floorplan_seq=0)
            for k, default in blank().items():
                require(type(raw.get(k, default)) is type(default))
            for key, value in raw.get("ap_maintenance", {}).items():
                require(key in self.c._adopted)
                ap_maintenance.validate(value)
            rf_guard.validate_bindings(raw.get("witnesses", {}), self.c._adopted)
            fleet.validate(raw["config"], self.c._adopted, self.names())
            self.state = {**blank(), **raw}
            for job in self.state["jobs"]:
                if job["state"] not in jobs.CLOSED:
                    if job.get("private", {}).get("unattended"):
                        self.state["paused"] = True
                    self._outcome(job["id"], "interrupted")
                    job.update(state="interrupted", reason="Controller restarted, verify AP state")
                    for row in job["rows"]:
                        if row["state"] in ("sent", "sending"):
                            row["state"] = "interrupted"
                            self.state["blocked"][row["identity"]] = job["id"]
                        elif row["state"] == "ready":
                            row["state"] = "skipped"
            # Only the pre-window baseline survives a restart. No command is
            # replayed. Evaluate the current local window on the next tick.
            for key, item in self.state["timers"].items():
                require(key in self.c._adopted and isinstance(item, dict) and type(item.get("base")) is bool)
            self._prune_timers()
            self._last_led.clear()
            self._first_led.clear()
            self._led_seen.clear()
            # Earlier previews could leave a neutral AC marker behind after
            # a policy was removed. Reconcile it before the first preview,
            # using the persisted device binding only. Do not contact APs.
            known = {key: self.c._devices[key] for key in self.c._adopted
                     if key in self.c._devices and self.c.radios.supported(key)
                     and (key in self.state["manual"] or key in self.state["tracking"])}
            for (key, n), policy in planning.policy_map(self.cfg, known).items():
                self._sync_policy_state(key, n, policy, policy)
        except (KeyError, ValueError, TypeError, AttributeError):
            LOG.error("Invalid extra fleet state, no operations will be scheduled")
            self.state = blank()
            self._error = True
            self._unparsed = original

    def dump(self):
        if self._error:
            return self._unparsed
        return {**self.state, **self.map_error} if self.map_error else self.state

    def save(self):
        require(not self._error, "Fleet storage needs repair")
        self.c._save_state()

    def track(self, key, values):
        if values:
            self.state["tracking"][key] = values
        else:
            self.state["tracking"].pop(key, None)

    def attention(self):
        first = next(iter(self.state["jobs"]), None)
        if first and first["state"] in ("confirming", "verify", "pilot_check"):
            return dict(id=first["id"], state=first["state"])
        if self.state["blocked"]:
            return dict(id=next(iter(self.state["blocked"].values())), state="recovery_failed")
        if first and first["state"] in ("paused", "interrupted", "partial"):
            return dict(id=first["id"], state=first["state"])

    def names(self):
        return {p["name"] for p in self.c.profiles.list()}

    def profile_used(self, name):
        return any(name in item.get("settings", item).get("profiles", {})
                   for bucket in ("defaults", "groups", "templates", "overrides")
                   for item in self.cfg[bucket].values())

    def forget(self, key, source="controller"):
        for record in self.state["floorplans"].values():
            if any(r["identity"] == key for r in record["matrix"]):
                record["scheduled"] = False
                self.state["floorplan_seq"] += 1
                record["revision"] = self.state["floorplan_seq"]
                self.generation += 1
        for group in self.cfg["groups"].values():
            if key in group["members"]:
                group["members"].remove(key)
        for sid, schedule in list(self.cfg["schedules"].items()):
            if schedule.get("ap") == key:
                del self.cfg["schedules"][sid]
        self.cfg["overrides"].pop(key, None)
        for k in ("tracking", "enroll", "timers", "blocked", "manual", "attempts", "ap_maintenance", "witnesses"):
            self.state[k].pop(key, None)
        self._prune_timers()
        self._last_led.pop(key, None)
        self._first_led.pop(key, None)
        self._led_seen.pop(key, None)
        for n in (1, 2):
            self.samples.pop((key, n), None)
            self.windows.pop((key, n), None)
        self.probes.forget(key)
        if key not in self.state["removed"]:
            self.state["removed"] = (self.state["removed"] + [key])[-512:]
        self.state["revision"] += 1
        self._audit("forget", source, targets=[key])

    def initial(self, key, selected=None):
        """Resolve the very first WLAN bundle. Never change a discovered AP."""
        require(isinstance(key, str) and key in self.c._devices and key not in self.c._adopted, fleet.MISSING)
        choices = self.cfg["groups"]
        device = self.c._devices[key]
        group, review = None, False
        if selected is not None:
            require(isinstance(selected, str) and selected in choices, fleet.MISSING)
            group = selected
        else:
            matches = [gid for gid, g in choices.items() if g.get("auto_model") and g["auto_model"] == device.get("model")]
            if matches:
                if len(matches) == 1 and key not in self.state["removed"] and self.c.radios.supported(key):
                    group = matches[0]
                else:
                    review = True
        names = [wp.DEFAULT_PROFILE, *sorted(self.c._auto_bind)]
        tracked, deferred, first_led = {}, {}, None
        if group:
            require(len(choices[group]["members"]) < 512, fleet.LIMIT)
            proposal = copy.deepcopy(self.cfg)
            proposal["groups"][group]["members"].append(key)
            values, sources = fleet.resolved(proposal, key, device)
            first = self.c.radios.supported(key) and key not in self.state["removed"]
            bind = choices[group].get("bind_on_adopt") and first
            policy = self.c._policies.get(key, {})
            for path, target in values.items():
                if (first and path == "led" and sources[path] == "group/" + group and choices[group].get("led_on_adopt")
                        and not policy.get("sync") and not policy.get("timer") and key not in self.c._led_desired):
                    first_led = target
                elif bind and path.startswith("profile/"):
                    name = path[8:]
                    require(target or name not in self.c._auto_bind, fleet.AUTO)
                    if target and name not in names:
                        names.append(name)
                        tracked[path] = dict(base=False, value=True)
                else:
                    deferred[path] = target
        networks = self.c._merge_profiles(names, identity=key)
        require(networks is not None, "Unknown or protected wireless profile")
        keys = {(wp.SLOT_BY_NAME[k].radio_id, w.ssid) for k, w in networks.items()}
        require(len(keys) == len(networks), "Duplicate SSID on the same band")
        summary = dict(ok=True, identity=key, group=group, review=review, revision=self.rev,
                       profiles=names, ssids=planning.wlans(networks), deferred=deferred, first_led=first_led)
        return summary, networks, tracked

    def enrollment_preview(self, data):
        key = data.get("identity")
        summary, _, _ = self.initial(key, data.get("group") or None)
        token = uuid.uuid4().hex
        self.admissions = dict(list(self.admissions.items())[-15:])
        self.admissions[token] = (time.monotonic()+jobs.PREVIEW_TTL, planning.profile_stamp(self.c),
                                  self._device_traits(key), summary)
        return dict(summary, preview=token)

    def _device_traits(self, key):
        return tuple(self.c._devices[key].get(field) for field in ("model", "hardware", "firmware", "max_radios"))

    def enroll(self, key, selected=None, token=None, source="controller"):
        summary, networks, tracked = self.initial(key, selected)
        if token:
            require(isinstance(token, str) and token in self.admissions, jobs.EXPIRED)
            deadline, stamp, traits, approved = self.admissions.pop(token)
            require(time.monotonic() < deadline, jobs.EXPIRED)
            require(approved == summary and traits == self._device_traits(key) and
                    stamp == planning.profile_stamp(self.c), STALE)
        group = summary["group"]
        if group:
            self.cfg["groups"][group]["members"].append(key)
            # Persist the need for review first. A restart never replays an
            # unconfirmed command. RF settings always use preview and trial.
            if summary["first_led"] is not None:
                self._first_led[key] = dict(group=group, on=summary["first_led"], more=bool(summary["deferred"]),
                                            deadline=time.monotonic() + jobs.PREVIEW_TTL)
            self.state["enroll"][key] = "preview" if summary["deferred"] or key in self._first_led else "assigned"
            self.state["revision"] += 1
            self.track(key, tracked)
        elif summary["review"]:
            self.state["enroll"][key] = "review"
        self._audit("adopt", source, targets=[key], resources=["groups/" + group] if group else [])
        return summary["profiles"], networks

    def _apply_first_led(self):
        c = self.c
        for key, item in list(self._first_led.items()):
            group, on = item["group"], item["on"]
            scope = self.cfg["groups"].get(group, {})
            policy = c._policies.get(key, {})
            now = time.monotonic()
            if (key not in c._adopted or key not in scope.get("members", []) or not scope.get("led_on_adopt")
                    or scope.get("settings", {}).get("led") is not on or not c.radios.supported(key)
                    or "led" in self.cfg["overrides"].get(key, {}) or key in c._led_desired
                    or key in self.state["blocked"] or key in c.radios.active or self.queue.locked(key)
                    or policy.get("timer") or policy.get("sync") or self.timer_active(key)
                    or now >= item["deadline"] or self.state["enroll"].get(key) != "preview"):
                del self._first_led[key]
                continue
            if (not c.radios._link(key) or key in c._joining or key in c._links or key in c._port_pending
                    or c._upgrades.get(key, {}).get("phase") in ("uploading", "installing")
                    or c._apply_status_locked(key) != "confirmed" or planning.led_state(c, key) is None):
                continue
            actual = planning.led_state(c, key)
            if actual != on:
                if "base" not in item and c._send_led(key, on):
                    item.update(base=actual, deadline=min(item["deadline"], now + 75))
                continue
            del self._first_led[key]
            if "base" in item:
                self.state["tracking"].setdefault(key, {})["led"] = dict(base=item["base"], value=on)
            c._led_desired[key] = on
            if not item["more"]:
                self.state["enroll"][key] = "assigned"
            self._audit("first_led", "scheduler", targets=[key], outcome="confirmed")
            self.save()

    def devices(self):
        return {d["identity"]: d for d in self.c.devices(enrich=False) if d["identity"] in self.c._adopted}

    def inventory_stamp(self):
        return planning.digest({k: (planning.stamp(self.c, k), bool(self.c.radios._link(k)))
                                for k in self.c._adopted})

    def snapshot(self):
        now = datetime.now()
        devices = self.devices()
        records = []
        for key, device in devices.items():
            row = planning.identify(self.c, key, self.cfg, self.cfg, device)
            for field in ("model", "firmware", "hardware", "connected", "led", "apply_status", "source_ip"):
                row[field] = device.get(field)
            row["radios"] = [{k: r.get(k) for k in ("radio_id", "band", "desired", "observed", "observed_at",
                                                     "allowed", "can_apply", "condition", "mode_rules")}
                              for r in device.get("radio_status", [])]
            for item in row["radios"]:
                item["candidates"] = tuning.candidate_pool(item)
            row["options"] = ({str(n): self.c.radios._options(key, n) for n in radio.BASE}
                              if self.c.radios.supported(key) else {})
            try:
                row["effective"], row["sources"] = fleet.resolved(self.cfg, key, device)
            except ValueError as exc:
                row["reason"] = str(exc)
            row["blocked"] = self.state["blocked"].get(key)
            row["enrollment"] = "led_pending" if key in self._first_led else self.state["enroll"].get(key)
            row["timer"] = self._last_led.get(key)
            records.append(row)
        return dict(ok=True, schema=SCHEMA, revision=self.rev, config=self.cfg, devices=records,
                    clock_ready=self._clock_ready(), local_time=now.strftime("%Y-%m-%d %H:%M"),
                    timers={key: dict(active=self._clock_ready() and fleet.active(r, now), next=fleet.next_change(r, now),
                                      results=self.state["schedule_results"].get(key, {}))
                            for key, r in self.cfg["schedules"].items()},
                    profiles=sorted(self.names()), auto_bind=sorted(self.c._auto_bind),
                    paused=self.state["paused"], audit=self.state["audit"][-20:],
                    manual=self.state["manual"], jobs=[jobs.public(x, self.c) for x in self.state["jobs"]],
                    planning_available=floorplans.installed(),
                    floorplans=floorplans.listing(self) if floorplans.installed() else [],
                    migration=migration.report(self.c.profiles.all(), self.c._device_networks,
                                               self.c.radios.dump(), self.state),
                    migrated=self.rev > 0, storage_error=self._error)

    def measurements(self):
        now = time.time()
        rows = []
        devices = self.devices()
        policies = planning.policy_map(self.cfg, devices)
        peers = {(str(d.get("base_mac") or d.get("mac") or k).lower(), r["radio_id"]):
                 dict(identity=k, channel=r["observed"]["channel"], width=r["desired"]["width"])
                 for k, d in devices.items() for r in d.get("radio_status", ())
                 if d.get("connected") and r.get("observed") and r.get("desired") and self.c.radios.supported(k)
                 and r.get("observed_at") and 0 <= now-r["observed_at"] < radio.MAX_AGE
                 and radio.matches_phy(r["radio_id"], (r["observed"].get("mode"), r["observed"].get("channel")),
                                       (r["desired"].get("mode"), r["desired"].get("channel")))}
        for key, device in devices.items():
            link = self.c.radios._link(key)
            connection = device.get("ap_maintenance", {})
            monitor = getattr(getattr(link, "radio", None), "rf", None)
            row = dict(identity=key, connected=bool(link), capabilities=tuning.capabilities(self.c.radios.supported(key)),
                       advertised=dict(getattr(monitor, "advertised", {})),
                       last_contact=connection.get("last_contact"), idle=connection.get("since_contact"),
                       keepalive_writable=connection.get("supported", False), ap_maintenance=connection,
                       offline_management=connection.get("offline_management"), radios=[])
            for r in device.get("radio_status", ()):
                n = r["radio_id"]
                survey = self.samples.get((key, n))
                guard = self.probes.inspect(key, n, device, policies.get((key, n), {}))
                reported = device.get("stations", ()) if link else ()
                channel = (r.get("observed") or {}).get("channel")
                native = monitor.snapshot(n, channel, peers) if monitor else {}
                metrics = tuning.metrics(r, survey, now, reported)
                meta = self.probes.surveys.get((key, n), {})
                for item in metrics:
                    field = item["field"]
                    if item["source"] == "client_probe" and meta:
                        item["source"] = meta["origin"]
                    source = None
                    if field in ("busy", "noise", "retry"):
                        # Never fill holes in a scanner's window from another source.
                        if field in native.get("current", {}):
                            source = native["current"]
                            value = source[field] if field == "retry" else {str(channel): source[field]}
                    elif field == "neighbors" and native.get("neighbors"):
                        source = native["neighbors"]
                        value = source["values"]
                    if source:
                        row["capabilities"][field].update(parsed=True, upload=True)
                        if item["state"] != "fresh" or item["value"] in (None, {}):
                            item.update(value=value, state="fresh", at=source["at"], age=source["age"],
                                        source="ap_report", window=None, expires=source["at"]+tuning.MAX_AGE, count=1)
                window = tuning.channel_window(r, policies.get((key, n), {}), survey, now, native)
                row["radios"].append(dict(number=n, metrics=metrics, guard=guard, native=native, channel_window=window,
                    survey={k: meta[k] for k in ("origin", "at", "anonymous") if k in meta}))
            rows.append(row)
        rrm.assess(rows, devices, now)
        for key, device in devices.items():
            device["group"] = fleet.member_of(self.cfg, key)
        rrm.coordinate(rows, devices, policies)
        predictions = {}
        active = next((p for p in self.state["floorplans"].values() if p["scheduled"]), None)
        if active and floorplans.installed():
            try:
                ref = dict(id=active["id"], revision=active["revision"])
                predictions = floorplans.predictions(self, ref, devices)
            except ValueError:
                pass  # Mismatched plans must never supply coverage evidence.
        rrm.compatibility(rows, devices, policies, now, predictions)
        return dict(ok=True, devices=rows, at=int(now), generation=self.generation)

    def ingest(self, data, witness=None):
        item = tuning.sample(data, time.time(), self.c._adopted)
        pair = item["identity"], item["number"]
        previous = self.samples.get(pair)
        if item != previous:
            require(not previous or item["at"] > previous["at"], tuning.STALE)
            previous_source = self.probes.surveys.pop(pair, None)
            if previous_source:
                previous_source.pop("at", None)
            if previous_source != witness:
                self.windows.pop(pair, None)
            if witness:
                self.probes.surveys[pair] = dict(witness, at=item["at"])
            self.samples[pair] = item
            self.generation += 1
            devices = self.devices()
            proposals = tuning.solve(devices, planning.policy_map(self.cfg, devices), self.samples,
                                     [pair[0]], time.time())[pair[0]]
            result = next((r for r in proposals if r["number"] == pair[1]), {})
            self.windows[pair] = tuning.observe(self.windows.get(pair, []), item, result, self.rev)
        return dict(ok=True, generation=self.generation, expires=item["at"]+tuning.MAX_AGE)

    def attempt(self, key, band):
        now = int(time.time())
        attempts = self.state["attempts"].setdefault(key, {})
        prior = attempts.get(str(band), [])
        attempts[str(band)] = ([t for t in prior if t+86400 > now]+[now])[-64:]
        self.windows.pop((key, band), None)


    def _candidate(self, data):
        require(type(data.get("revision")) is int and data["revision"] == self.rev, STALE)
        return fleet.edit(self.cfg, data.get("changes", []), self.c._adopted, self.names())

    def compatibility_trial(self, key, n, ref):
        """Recompute a single opt-in estimate. Never take a proposed value from RPC."""
        now = time.time()
        device = self.devices().get(key, {})
        sample = self.samples.get((key, n))
        attempts = self.state["attempts"].get(key, {}).get(str(n), [])
        if (not self._clock_ready() or not self.c.radios.supported(key)
                or not jobs.idle_band(device, n) or self.state["paused"]
                or (sample and now-sample["at"] < tuning.MAX_AGE)
                or tuning.rate_limits(now, attempts)):
            return
        group = fleet.member_of(self.cfg, key)
        active = next((p for p in self.state["floorplans"].values() if p["scheduled"]), None)
        if ref and (not active or ref != dict(id=active["id"], revision=active["revision"])):
            return
        for d in self.measurements()["devices"]:
            if d["identity"] != key or d["advertised"].get("rrm") is not False:
                continue
            for row in d["radios"]:
                a = row.get("compatibility", {})
                if row["number"] != n or a.get("state") != "estimate" or a.get("clients") != 0:
                    continue
                # Never silently ignore a stale / unavailable scheduled map.
                if active and not ref and any(p["identity"] == key for p in active["matrix"]):
                    return
                if a["source"] == "floorplan":
                    if not ref:
                        return
                elif (ref or not group or not a["peers"] or a["field"] != "channel"
                      or a["source"] != "inventory"):
                    return
                return dict(number=n, **a)

    def preview(self, data, mode="apply", undo=None, retain=True, due=None):
        cfg = self._candidate(data)
        require(mode in ("apply", "rollback", "optimize", "timer"))
        require(mode == "apply" or cfg == self.cfg, "Save settings before optimization")
        devices = self.devices()
        # Editing a group must not deploy a staged change on another AP.
        # A target-less, edit-less preview still means the whole inventory.
        default = [] if data.get("changes") else sorted(devices)
        predictions = None
        if "floorplan" in data:
            require(mode == "optimize", floorplans.INVALID)
            ref = data["floorplan"]
            floorplans.fields(ref, ("id", "revision"))
            predictions = floorplans.predictions(self, ref, devices)
            default = sorted({key for key, _ in predictions})
        targets = list(fleet.selection(data.get("targets", default), devices))
        if predictions is not None:
            require(set(targets) <= set(default), floorplans.INVALID)
        if cfg != self.cfg:
            # Include all affected members even if the caller omitted some.
            for key, device in devices.items():
                def scope(config):
                    try:
                        return fleet.member_of(config, key), fleet.resolved(config, key, device)
                    except ValueError as exc:
                        return str(exc)
                if scope(self.cfg) != scope(cfg) and key not in targets:
                    targets.append(key)
            require(len(targets) <= fleet.MAX_ITEMS, fleet.LIMIT)
        now = time.time()
        public = dict(ok=True, mode=mode, revision=self.rev, id=uuid.uuid4().hex, changed=cfg != self.cfg,
                      expires=int(now)+jobs.PREVIEW_TTL, rows=[], counts={}, risk="legacy_vlan")
        public["labels"] = {kind: {k: item["name"] for k, item in cfg[kind].items()}
                            for kind in ("groups", "templates")}
        private = dict(profiles=planning.profile_stamp(self.c), devices={}, survey=self.generation)
        solutions = {}
        if mode == "optimize":
            private["inventory"] = self.inventory_stamp()
            if predictions is not None:
                public["floorplan"] = private["floorplan"] = copy.deepcopy(ref)
            policies = planning.policy_map(cfg, devices)
            legacy = data.get("compatibility") is True
            if legacy:
                require(data.get("automatic") is True)
            if data.get("automatic") is True:
                # One fresh trial per preview. Never change saved policy or
                # combine changes based on an outdated neighbor inventory.
                n = data.get("number")
                require(len(targets) == 1 and type(n) is int and n in (1, 2))
                key = targets[0]
                due = {(key, n)}
                private["automatic"] = True
                policy = policies.get((key, n))
                if policy is not None:
                    effective, _ = fleet.resolved(cfg, key, devices[key])
                    for field in ("channel", "power"):
                        if not legacy and "radio/%d/%s" % (n, field) not in effective:
                            policy.setdefault(field, "auto")
                    policy["allow_width"] = False
                    if not jobs.idle_band(devices[key], n):
                        policy["frozen"] = True
            solutions = tuning.solve(devices, policies, self.samples, targets, now,
                                     predictions, due)
            if legacy:
                # Dedicated one-shot mode. Do not fall through to ordinary
                # optimization on a different radio or an implicit auto field.
                advice = self.compatibility_trial(key, n, private.get("floorplan"))
                for s in solutions[key]:
                    s["patch"] = {}
                    s["proposal"] = dict(s["current"])
                    s["candidates"] = []
                    if not advice or not policy or policy.get("frozen") or not (
                            {"missing_measurement", "expired"} & set(s["reasons"])):
                        continue
                    field, value = advice["field"], advice["proposed"]
                    if policy.get(field) != "auto" or s["current"][field] != advice["current"]:
                        continue
                    private["compatibility"] = advice
                    s.update(patch={field: value}, evidence="compatibility", expires=int(now)+30,
                             reasons=["external_unknown"], source=advice["source"])
                    s["proposal"][field] = value
        if mode == "timer":
            require(self._clock_ready(), "Waiting for clock synchronization")
            sid = fleet.identifier(data.get("schedule"))
            timer = cfg["schedules"].get(sid)
            require(timer)
        for key in targets:
            d = devices[key]
            restore = undo.get(key) if undo else None
            if restore:
                require(planning.stamp(self.c, key) == restore["stamp"], STALE)
            tracked = self.state["tracking"].get(key, {})
            if mode == "timer":
                require(key == timer.get("ap") or timer.get("group") == fleet.member_of(cfg, key)
                        and timer.get("group"), fleet.MISSING)
                candidate = fleet.blank()
                candidate["overrides"][key] = {"led": timer["on"]}
                row, snapshot = planning.row(self.c, key, self.cfg, candidate, d, {})
                row["group"] = row["previous_group"]
                snapshot["retained"] = tracked
            else:
                row, snapshot = planning.row(self.c, key, self.cfg, cfg, d, tracked, solutions.get(key), restore)
            for suggestion in row.get("suggestions", []):
                if suggestion.get("patch"):
                    public["expires"] = min(public["expires"], suggestion["expires"])
            if key in self.state["blocked"]:
                row.update(state="conflict", reason=jobs.ROLLBACK, steps=[])
            elif any(s["kind"] == "led" for s in row["steps"]) and self.timer_active(key):
                row.update(state="conflict", reason=planning.PROTECTED, steps=[])
            if mode == "optimize" and self.state["paused"] and row["steps"]:
                row.update(state="conflict", reason="Optimization paused", steps=[])
            public["rows"].append(row)
            public["counts"][row["state"]] = public["counts"].get(row["state"], 0)+1
            private["devices"][key] = snapshot
        if retain:
            self.previews = {k: v for k, v in list(self.previews.items())[-15:] if v["result"]["expires"] > now}
            self.previews[public["id"]] = dict(result=public, private=private, config=cfg,
                deadline=time.monotonic()+public["expires"]-now)
        return copy.deepcopy(public)

    def _verify(self, pid):
        require(isinstance(pid, str) and pid in self.previews, jobs.EXPIRED)
        preview = self.previews[pid]
        plan, private = preview["result"], preview["private"]
        require(time.time() < plan["expires"] and time.monotonic() < preview["deadline"], jobs.EXPIRED)
        require(plan["revision"] == self.rev and private["profiles"] == planning.profile_stamp(self.c), STALE)
        require(not self.queue.active(), BUSY)
        if plan["mode"] == "optimize":
            if "floorplan" in private:
                floorplans.predictions(self, private["floorplan"], self.devices())
            require(not self.state["paused"] and private["survey"] == self.generation and
                    private["inventory"] == self.inventory_stamp(), STALE)
        for row in plan["rows"]:
            key = row["identity"]
            require(key in self.c._adopted and planning.stamp(self.c, key) == private["devices"][key]["stamp"], STALE)
            if row["state"] == "ready":
                require(self.c.radios._link(key) and key not in self.c.radios.active and
                        self.c._apply_status_locked(key) == "confirmed", STALE)
        return preview

    def _audit(self, action, source, **details):
        entries = self.state["audit"]
        details.setdefault("outcome", "saved")
        entries.append(dict(action=action, at=int(time.time()), revision=self.rev, **audit.fields(source), **details))
        del entries[:-40]

    def _outcome(self, jid, outcome):
        for entry in self.state["audit"]:
            if entry.get("job") == jid and entry.get("action") in ("start", "retry", "rollback"):
                entry["outcome"] = outcome

    def _save_control(self, action, source, *, details=None, **changes):
        # Never release a recovery lock or resume calculations before a
        # successful journal write. Keep the old bounded audit list intact.
        prior = self.state
        self.state = dict(prior, audit=prior["audit"][:], **changes)
        try:
            self._audit(action, source, **(details or {}))
            self.save()
        except Exception as exc:
            self.state = prior
            if isinstance(exc, OSError):
                self.c.radios._restore_snapshot()
            raise

    def _sync_policy_state(self, key, n, before, policy):
        # Each automatic field has its own manual fallback. Preserve the
        # original when changing the interval, candidate set or group.
        manual = self.state["manual"].get(key, {})
        backup = manual.get(str(n), {})
        current = self.c.radios.config(key)[n]
        tracked = self.state["tracking"].get(key, {}).copy()
        for field in ("channel", "power", "width"):
            automatic = policy.get(field) == "auto"
            if field == "width":
                automatic = policy.get("channel") == "auto" and policy.get("allow_width") is True
            elif automatic:
                if before.get(field) != "auto":
                    backup[field] = current[field]
            else:
                backup.pop(field, None)
            # Keep reversible changes and direct edits. Discard only an
            # inactive AC marker already back at its original value.
            path = "radio/%d/%s" % (n, field)
            record = tracked.get(path)
            if (not automatic and record and record.get("auto") and
                    record["base"] == record["value"] == current[field]):
                del tracked[path]
        self.track(key, tracked)
        if backup:
            self.state["manual"].setdefault(key, {})[str(n)] = backup
        else:
            manual.pop(str(n), None)
            if not manual:
                self.state["manual"].pop(key, None)

    def _commit(self, preview, source, persist=True):
        if preview["config"] == self.cfg:
            return
        old = copy.deepcopy(self.state)
        devices = self.devices()
        before = planning.policy_map(self.cfg, devices)
        self.state["config"] = copy.deepcopy(preview["config"])
        self._prune_timers(old["config"])
        after = planning.policy_map(self.cfg, devices)
        for (key, n), policy in after.items():
            self._sync_policy_state(key, n, before.get((key, n), {}), policy)
        self.state["revision"] += 1
        self.due.clear()
        self.windows.clear()
        resources = [bucket + "/" + name for bucket in fleet.BUCKETS
                     for name in sorted(set(old["config"][bucket]) | set(self.cfg[bucket]))
                     if old["config"][bucket].get(name) != self.cfg[bucket].get(name)]
        self._audit("save", source, resources=resources[:64], resource_count=len(resources),
                    targets=[r["identity"] for r in preview["result"]["rows"]])
        if not persist:
            return
        try:
            self.save()
        except OSError:
            self.state = old
            self.c.radios._restore_snapshot()
            raise

    def commit(self, data, source, execute):
        pid = data.get("preview")
        if execute:
            replay = self.queue.replay(pid, data.get("key"))
            if replay:
                return replay
        preview = self._verify(pid)
        if execute:
            ready = [r["identity"] for r in preview["result"]["rows"] if r["state"] == "ready"]
            require(ready and (not data.get("pilot") or data["pilot"] in ready), "No applicable changes")
        if execute:
            original = copy.deepcopy(self.state)
            self._commit(preview, source, persist=False)
            try:
                job = self.queue.start(preview, data["key"], data.get("pilot"), source)
            except OSError:
                # Only the initial journal write can propagate out of start.
                # No AP command was issued if it failed.
                self.state = original
                self.c.radios._restore_snapshot()
                raise
            del self.previews[pid]
            return self.queue.dispatch(job)
        self._commit(preview, source)
        del self.previews[pid]
        return dict(ok=True, revision=self.rev)

    def retry(self, data, undo):
        job = self.queue.find(data.get("job"))
        require(job["state"] in jobs.CLOSED, jobs.NOT_RUNNING)
        rows = {r["identity"]: r for r in job["rows"] if r["state"] in
                (("succeeded",) if undo else jobs.RETRY)}
        keys = fleet.selection(data.get("targets", list(rows)), rows)
        require(keys and not data.get("changes"), "No applicable changes")
        if undo:
            require(planning.profile_stamp(self.c) == job["private"]["profiles"], STALE)
            restore = {k: dict(job["private"]["devices"][k], steps=rows[k]["steps"]) for k in keys}
            plan = self.preview(dict(data, targets=keys), "rollback", restore)
        else:
            require(job["mode"] in ("apply", "optimize"), jobs.NOT_RUNNING)
            plan = self.preview(dict(data, targets=keys), job["mode"])
        self.previews[plan["id"]]["parent_job"] = job["id"]
        return plan

    def copy_template(self, data):
        key = data.get("identity")
        require(isinstance(key, str) and key in self.c._adopted and self.c.radios.supported(key), fleet.MISSING)
        device = self.c._devices[key]
        settings = {}
        selected = data.get("fields")
        fleet.fields(selected, ("1", "2"))
        for band, names in selected.items():
            cfg = self.c.radios.config(key)[int(band)]
            settings[band] = {name: cfg[name] for name in fleet.selection(names, cfg)}
        require(any(settings.values()))
        template = dict(name=fleet.label(data.get("name")), model=device["model"], settings={"radios": settings})
        if data.get("firmware") is True:
            template["firmware"] = device["firmware"]
        return dict(ok=True, template=template)


    def timer_active(self, key):
        return (key in self.state["timers"] or
                bool(self.cfg["schedules"] and self._clock_ready() and fleet.scheduled(self.cfg, key, datetime.now())))

    def led_target(self, key):
        # A one-shot schedule must never become the persistent manual LED value.
        job = self.queue.active()
        if job and job["mode"] == "timer" and job["current"] == key and job["state"] != "pilot_check":
            step = self.queue._row(job)["steps"][0]
            return step["before" if job["state"] == "rolling_back" else "after"]
        if self.cfg["schedules"] and self._clock_ready() and self.c.radios.supported(key):
            selected = fleet.scheduled(self.cfg, key, datetime.now())
            policy = self.c._policies.get(key, {})
            if selected and not policy.get("sync") and not policy.get("timer") and key in self.state["timers"]:
                return selected[1]
        timer = self.state["timers"].get(key)
        if timer and not self._clock_ready():
            return None
        return self.c._led_desired.get(key, timer["base"] if timer else None)

    def _baseline(self, key, record=None):
        timers = self.state["timers"]
        old = timers.pop(key, None)
        if record is not None:
            timers[key] = record
        if old != record:
            try:
                self.save()
            except OSError:
                timers.pop(key, None)
                if old is not None:
                    timers[key] = old
                raise

    def _prune_timers(self, previous=None):
        results = self.state["schedule_results"]
        schedules = self.cfg["schedules"]
        for sid, reports in list(results.items()):
            row = schedules.get(sid)
            if not row or (previous and previous["schedules"].get(sid) != row):
                del results[sid]
                continue
            require(isinstance(reports, dict))
            targets = {row["ap"]} if "ap" in row else set(self.cfg["groups"][row["group"]]["members"])
            for key in list(reports):
                if key not in targets:
                    del reports[key]
                else:
                    require(isinstance(reports[key], dict))
        # Still restore the original baseline if a schedule is deleted or
        # edited while it is active. Do not credit the replacement schedule.
        for key, timer in self.state["timers"].items():
            sid = timer.get("schedule")
            if sid and key not in results.get(sid, {}):
                timer.pop("schedule", None)

    def _timers(self, now):
        if not self.cfg["schedules"] and not self.state["timers"]:
            return
        c = self.c
        clock = self._clock_ready()
        at = int(now.timestamp()) if clock else None
        changed = False

        def report(sid, key, state, on, restoring=False, force=False):
            nonlocal changed
            if not sid:
                return
            reports = self.state["schedule_results"].setdefault(sid, {})
            previous = reports.get(key, {})
            status = dict(state=state, on=on, restoring=restoring)
            if not force and all(previous.get(k) == v for k, v in status.items()):
                return
            status["at"] = at
            for field in ("last_success", "last_restore"):
                if previous.get(field):
                    status[field] = previous[field]
            if state == "confirmed":
                status["last_restore" if restoring else "last_success"] = at
            reports[key] = status
            changed = True

        for key in c._adopted:
            match = fleet.scheduled(self.cfg, key, now)
            existing = self.state["timers"].get(key)
            group = fleet.member_of(self.cfg, key)
            if clock:
                for sid, r in self.cfg["schedules"].items():
                    if ((not match or sid != match[0]) and (r.get("ap") == key or group and r.get("group") == group)
                            and fleet.active(r, now)):
                        report(sid, key, "overridden", r["on"])
            if not match and not existing:
                continue
            link = c.radios._link(key)
            policy = c._policies.get(key, {})
            reason = None
            if not clock:
                reason = "clock"
            elif not link:
                reason = "offline"
            elif policy.get("sync") or policy.get("timer"):
                reason = "local_policy"
                self._baseline(key)
            elif not c.radios.supported(key):
                reason = "unsupported"
            elif (self.queue.locked(key) or key in c.radios.active or key in c._joining or key in c._links
                    or key in c._port_pending or c._apply_status_locked(key) != "confirmed"
                    or c._upgrades.get(key, {}).get("phase") in ("uploading", "installing")):
                reason = "busy"
            elif planning.led_state(c, key) is None:
                reason = "missing_report"
            sid, on = match if match else (existing.get("schedule"), c._led_desired.get(key, existing["base"]))
            if not clock and existing:
                sid = existing.get("schedule")
                on = self.cfg["schedules"].get(sid, {}).get("on")
            if reason:
                report(sid, key, reason, on, not match and clock)
                self._last_led[key] = dict(self.state["schedule_results"].get(sid, {}).get(key, {}),
                                           state=reason, schedule=sid)
                self._led_seen.pop(key, None)
                continue
            if match and (not existing or existing.get("schedule") != sid):
                base = existing["base"] if existing else c._led_desired.get(key, planning.led_state(c, key))
                self._baseline(key, dict(base=base, schedule=sid))
            mark = sid, on, id(link), bool(match)
            if planning.led_state(c, key) == on:
                if self._led_seen.get(key) != mark or self._last_led.get(key, {}).get("state") != "confirmed":
                    report(sid, key, "confirmed", on, not match, force=True)
                    self._last_led[key] = dict(state="confirmed", at=at, schedule=sid, on=on, restoring=not match)
                    self._led_seen[key] = mark
                if not match:
                    self._baseline(key)
            elif self._led_seen.get(key) != mark and c._send_led(key, on):
                report(sid, key, "sent", on, not match, force=True)
                self._last_led[key] = dict(state="sent", at=at, schedule=sid, on=on, restoring=not match)
                self._led_seen[key] = mark
                c.record(key, "fleet_timer", "LED schedule", {"schedule": sid or "", "to": "on" if on else "off"})
        if changed:
            self.save()

    def _scheduled_preview(self, now):
        if self.state["paused"] or not self._clock_ready() or self.queue.active():
            return
        devices = self.devices()
        policies = planning.policy_map(self.cfg, devices)
        # A new full set of proven windows can arm the first trial in a
        # maintenance period, even if a suggestion ran before probes arrived.
        for pair, policy in sorted(policies.items()):
            key, n = pair
            if (not rf_guard.authorized(policy) or len(self.windows.get(pair, ())) < tuning.MIN_WINDOWS
                    or now < self.probes.last_evaluated.get(pair, 0)):
                continue
            if not self.probes.inspect(key, n, devices[key], policy)["eligible"]:
                continue
            try:
                plan = self.preview(dict(revision=self.rev, targets=[key]), "optimize", due={pair})
                if self.probes.start(key, n, policy, plan):
                    self.probes.last_evaluated[pair] = now + policy["interval"]*60
                    return
                self.previews.pop(plan["id"], None)
            except (ValueError, OSError):
                LOG.warning("Scheduled optimization preflight failed")
                self.windows.pop(pair, None)
                if self.queue.active():
                    return
        due = set()
        targets = set()
        for pair, policy in policies.items():
            interval = policy.get("interval")
            if not interval or policy.get("frozen") or "auto" not in (policy.get("channel"), policy.get("power")):
                continue
            if now < self.due.get(pair, 0):
                continue
            if pair[0] not in targets and len(targets) >= fleet.MAX_ITEMS:
                continue
            targets.add(pair[0])
            due.add(pair)
            self.due[pair] = now + interval*60
        if not due:
            return
        # A scheduled map only covers the radios it predicts. Keep the other
        # surveys separate, including surveys on the same AP's other band.
        active = next((p for p in self.state["floorplans"].values() if p["scheduled"]), None)
        mapped = set()
        ref = None
        if active and floorplans.installed():
            ref = dict(id=active["id"], revision=active["revision"])
            try:
                mapped = due.intersection(floorplans.predictions(self, ref, self.devices()))
            except ValueError:
                pass
        for pairs, project in ((mapped, ref), (due - mapped, None)):
            if not pairs:
                continue
            args = dict(revision=self.rev, targets=sorted({key for key, _ in pairs}))
            if project:
                args["floorplan"] = project
            plan = self.preview(args, "optimize", retain=False, due=pairs)
            history = self.state["history"]
            history.append(dict(at=int(time.time()), revision=self.rev, floorplan=args.get("floorplan"), rows=[
                dict(identity=r["identity"], state=r["state"],
                     suggestions=[{k: s[k] for k in ("number", "reasons", "proposal", "current", "evidence")}
                                  for s in r.get("suggestions", [])]) for r in plan["rows"]]))
            del history[:-12]

    def tick(self):
        if self._error:
            return
        self.queue.tick()
        now = time.monotonic()
        if now >= self.next_tick:
            self.next_tick = now + 10
            self._timers(datetime.now())
            self._apply_first_led()
            if self.rev and any(item.get("settings", item).get("policies")
                                for bucket in ("groups", "templates", "overrides", "defaults")
                                for item in self.cfg[bucket].values()):
                self._scheduled_preview(now)

    def request(self, action, data=None, source="isapi"):
        if action in ("probe_begin", "probe_finish"):
            network = rf_guard.inspect_network(self.c)
            with self.c._lock:
                require(not self._error and isinstance(data, dict), rf_guard.BAD)
                fn = self.probes.begin if action == "probe_begin" else self.probes.finish
                return fn(data, network)
        with self.c._lock:
            return copy.deepcopy(self._request(action, data or {}, source))

    def _request(self, action, data, source):
        require(isinstance(data, dict) and isinstance(action, str))
        if action == "status":
            return self.snapshot()
        if action == "measurements":
            return self.measurements()
        if action == "history":
            return dict(ok=True, history=self.state["history"], paused=self.state["paused"])
        if action == "job":
            return jobs.public(self.queue.find(data.get("job")), self.c)
        if action == "floorplans":
            return floorplans.inventory(self)
        if action == "floorplan_read":
            fleet.fields(data, ("id",))
            return dict(ok=True, project=floorplans.read(self, data))
        require(not self._error, "Fleet storage needs repair")
        if action == "floorplan_update":
            return floorplans.update(self, data, source)
        if action == "floorplan_preview":
            return floorplans.advice(self, data)
        if action == "ap_maintenance":
            return ap_maintenance.apply(self, data, source)
        if action == "unpair_probes":
            fleet.fields(data, ("identity",))
            key = data.get("identity")
            require(isinstance(key, str) and key in self.c._adopted and not self.queue.active(), rf_guard.BAD)
            self._save_control(action, source, details=dict(targets=[key]), witnesses={k: v for k, v in self.state["witnesses"].items() if k != key})
            self.probes.forget(key)
            for n in (1, 2):
                self.windows.pop((key, n), None)
            return dict(ok=True)
        if action == "ingest":
            return self.ingest(data)
        if action == "station_reading":
            return self.stations.add(data, self.devices(), time.time())
        if action == "copy":
            return self.copy_template(data)
        if action == "enrollment":
            return self.enrollment_preview(data)
        if action in ("preview", "optimize", "timer"):
            return self.preview(data, "apply" if action == "preview" else action)
        if action in ("save", "start"):
            return self.commit(data, source, action == "start")
        if action in ("confirm", "continue", "cancel"):
            return self.queue.action(data.get("job"), action, data, source)
        if action in ("retry", "rollback"):
            return self.retry(data, action == "rollback")
        if action == "pause":
            require(type(data.get("paused")) is bool)
            self._save_control(action, source, details=dict(outcome="paused" if data["paused"] else "resumed"),
                               paused=data["paused"])
            self.windows.clear()
            self.generation += 1
            return dict(ok=True, paused=self.state["paused"])
        if action == "acknowledge":
            key = data.get("identity")
            require(isinstance(key, str) and key in self.state["blocked"]
                    and self.state["blocked"][key] == data.get("job") and data.get("checked") is True, jobs.VERIFY)
            require(self.c.radios._link(key) and key not in self.c.radios.active and key not in self.c._joining
                    and self.c._apply_status_locked(key) == "confirmed", BUSY)
            remaining = self.state["blocked"].copy()
            del remaining[key]
            self._save_control(action, source, details=dict(targets=[key], job=data["job"]), blocked=remaining)
            return dict(ok=True)
        raise ValueError("Unknown fleet action")
