"""Checks for scheduled radio trials. Unattended writes always require a live witness.

A browser upload is useful for planning only. A probe must be an associated
station with a matching dnsmasq lease and a reachable neighbor on that WLAN's
OpenWrt VLAN. It completes a one-use challenge from its wireless interface.
"""
from __future__ import annotations

from datetime import datetime
import time
import uuid

from . import client_address, diagnostics, fleet, planning, radio, tuning
from .fleet import require

BAD = "Invalid wireless probe"
UNBOUND = "Probe is not associated with this AP and band"
LEASE = "Wireless probe lease or VLAN mismatch"
EXPIRED = "Wireless probe challenge expired"
FAILED = "Wireless probe failed"
CHANGED = "Wireless probe identity changed"
PROBE_AGE = 105
MAX_DURATION = 75


def validate_bindings(items, adopted):
    for key, bands in items.items():
        require(key in adopted and isinstance(bands, dict) and set(bands) <= {"1", "2"}, BAD)
        for band, row in bands.items():
            fleet.fields(row, ("mac", "slot", "vlan", "ssid"))
            require(diagnostics.address(row.get("mac")) == row.get("mac")
                    and isinstance(row.get("slot"), str)
                    and row["slot"] in {"radio%s_wlan%d" % (band, i) for i in range(1, 9)}
                    and type(row.get("vlan")) is int and 0 <= row["vlan"] <= 4094
                    and isinstance(row.get("ssid"), str) and 0 < len(row["ssid"]) <= 32, BAD)


def epoch(ops, key):
    link = ops.c.radios._link(key)
    return link.radio.rf.epoch if link else None


def inspect_network(controller):
    """Read OpenWrt state before taking the CAPWAP lock; never run caller-supplied commands."""
    return (client_address._scopes(controller._client_addresses.native, client_address._interfaces()),
            client_address._lines("/tmp/dhcp.leases"), client_address._lines("/proc/net/arp"))


def verify_address(network, station, ip, gateway):
    scopes, leases, arp = network
    address = client_address._ipv4(ip)
    require(address and str(address) == ip, LEASE)
    mac = station["mac"].lower()
    vid = station.get("vlan") or 0
    candidates = [dev for dev, addr in scopes.get(vid, [])
                  if address in addr.network and gateway == str(addr.ip)
                  and address not in (addr.ip, addr.network.network_address, addr.network.broadcast_address)]
    require(len(candidates) == 1, LEASE)
    def lease_valid(parts):
        return (len(parts) >= 4 and parts[1].lower() == mac and parts[2] == ip
                and parts[0].isascii() and parts[0].isdecimal() and len(parts[0]) <= 20
                and (parts[0] == "0" or int(parts[0]) > time.time()))
    require(any(lease_valid(line.split()) for line in leases), LEASE)
    for line in arp:
        parts = line.split()
        if len(parts) == 6 and parts[0] == ip and parts[3].lower() == mac and parts[5] == candidates[0]:
            try:
                if int(parts[2], 16) & 2:
                    return
            except ValueError:
                pass
    raise ValueError(LEASE)


def _row(device, n):
    return next((r for r in device.get("radio_status", ()) if r["radio_id"] == n), {})


def _station(device, n, mac):
    matches = [s for s in device.get("stations", ())
               if s.get("mac", "").lower() == mac and s.get("radio") == n and s.get("slot")
               and s.get("session") and s.get("ssid")]
    require(len(matches) == 1, UNBOUND)
    return matches[0]


def _binding(station):
    return dict(mac=station["mac"].lower(), slot=station["slot"], vlan=station.get("vlan") or 0,
                ssid=station["ssid"])


def authorized(policy):
    return (policy.get("unattended") is True and policy.get("interval", 0) > 0
            and policy.get("maintenance") and not policy.get("frozen") and not policy.get("allow_width")
            and "auto" in (policy.get("channel"), policy.get("power")))


def in_window(ops, policy):
    window = policy.get("maintenance")
    return bool(window and ops._clock_ready() and fleet.active(dict(window, enabled=True), datetime.now()))


class Witnesses:
    def __init__(self, ops):
        self.ops = ops
        self.pending = {}
        self.passed = {}
        self.failures = {}
        self.surveys = {}
        self.sessions = {}
        self.last_evaluated = {}
        self.counters = {}

    def forget(self, key):
        for table in (self.passed, self.failures, self.last_evaluated, self.counters):
            for n in (1, 2):
                table.pop((key, n), None)
        # Pairing a second band invalidates all authorization, but the existing
        # chart must keep its source and its serving-channel exclusion notice.
        for n in (1, 2):
            pair = key, n
            meta = self.surveys.pop(pair, None)
            if meta and pair in self.ops.samples:
                self.surveys[pair] = {field: meta[field] for field in ("origin", "at", "anonymous") if field in meta}
        self.pending = {k: v for k, v in self.pending.items() if v["key"] != key}
        self.sessions.pop(key, None)

    def begin(self, data, network):
        fleet.fields(data, ("identity", "number", "mac", "ip", "gateway"))
        key, n = data.get("identity"), data.get("number")
        require(isinstance(key, str) and key in self.ops.c._adopted and type(n) is int and n in (1, 2), BAD)
        link = epoch(self.ops, key)
        device = self.ops.devices()[key]
        if data.get("mac") is None:
            # Some systems redact the local hardware address. Require the
            # unique associated station with both a lease and a matching ARP
            # entry on the serving WLAN, without querying private OS APIs.
            matches = []
            for item in device.get("stations", ()):
                if item.get("radio") != n:
                    continue
                try:
                    verify_address(network, item, data.get("ip"), data.get("gateway"))
                except ValueError:
                    continue
                matches.append(item["mac"])
            require(len(matches) == 1, UNBOUND)
            mac = matches[0].lower()
        else:
            mac = diagnostics.address(data["mac"])
        station = _station(device, n, mac)
        observed = _row(device, n).get("observed") or {}
        require(link and observed.get("channel"), UNBOUND)
        verify_address(network, station, data.get("ip"), data.get("gateway"))
        now = time.monotonic()
        self.pending = {k: v for k, v in list(self.pending.items())[-63:] if now-v["start"] <= MAX_DURATION}
        token = uuid.uuid4().hex
        self.pending[token] = dict(key=key, number=n, start=now, wall=time.time(), revision=self.ops.rev,
                                   binding=_binding(station), station=station["session"], link=link,
                                   ip=data["ip"], gateway=data["gateway"], observed=observed)
        job = self.ops.queue.active()
        registered = self.ops.state["witnesses"].get(key, {}).get(str(n)) == _binding(station)
        return dict(ok=True, token=token, expires_in=MAX_DURATION,
                    registered=registered,
                    verifying=bool(job and job.get("current") == key and job.get("checking_probes")),
                    channel=observed["channel"], number=n, vlan=station.get("vlan") or 0)

    def finish(self, data, network):
        fleet.fields(data, ("token", "received", "sent", "channel", "survey", "register", "station"))
        token = data.get("token")
        require(isinstance(token, str) and token in self.pending, EXPIRED)
        ticket = self.pending.pop(token)
        key, n, binding = ticket["key"], ticket["number"], ticket["binding"]
        pair, ops = (key, n), self.ops
        now, wall = time.monotonic(), time.time()
        elapsed = now-ticket["start"]
        require(0 <= elapsed <= MAX_DURATION and abs(wall-ticket["wall"]-elapsed) < 3 and
                ticket["revision"] == ops.rev and epoch(ops, key) is ticket["link"], EXPIRED)
        witnesses = ops.state["witnesses"].get(key, {})
        registered = witnesses.get(str(n)) == binding
        try:
            device = ops.devices()[key]
            station = _station(device, n, binding["mac"])
            current = _row(device, n).get("observed") or {}
            require(station["session"] == ticket["station"] and binding == _binding(station)
                    and current == ticket["observed"] and type(data.get("channel")) is int
                    and current.get("channel") == data["channel"], CHANGED)
            verify_address(network, station, ticket["ip"], ticket["gateway"])
            require(type(data.get("sent")) is int and 3 <= data["sent"] <= 30
                    and type(data.get("received")) is int and data["sent"] == data["received"], FAILED)
        except ValueError:
            if registered:
                self.failures[pair] = ticket["start"]
                self.passed.pop(pair, None)
            raise
        require(type(data.get("register", False)) is bool, BAD)
        item = None
        if "survey" in data:
            survey = data["survey"]
            fleet.fields(survey, ("origin", "neighbors", "busy", "noise", "window", "count",
                                  "coverage", "scan_ms", "anonymous"))
            origin = survey.get("origin")
            require(origin in ("mac_cca", "linux_survey") and
                    type(survey.get("anonymous", False)) is bool, BAD)
            require(type(survey.get("window")) is int and 1 <= survey["window"] <= elapsed+1, BAD)
            require("neighbors" in survey and "busy" in survey, BAD)
            item = {k: v for k, v in survey.items() if k not in ("origin", "anonymous")}
            item.update(identity=key, number=n, at=int(wall), source="client_probe")
            if "coverage" in item:
                cover = item["coverage"]
                fleet.fields(cover, ("edge", "minimum", "points"))
                require(station.get("signal_at") and 0 <= wall-station["signal_at"] < radio.MAX_AGE
                        and station.get("rssi") is not None, UNBOUND)
                item["coverage"] = dict(cover, channel=current["channel"], power=current["power"],
                                        uplink=station["rssi"])
            # A malformed upload must not register the device or count as a
            # successful post-change connectivity check.
            tuning.sample(item, wall, ops.c._adopted)
            require(item["at"] > ops.samples.get(pair, {}).get("at", 0), tuning.STALE)
        reading = data.get("station", {})
        fleet.fields(reading, ("uplink", "downlink", "uploaded", "downloaded"))
        for name, value in reading.items():
            counter = name in ("uploaded", "downloaded")
            tuning.number(value, 0, 2**64-1 if counter else 1000000, counter)
        require(("uploaded" in reading) == ("downloaded" in reading), BAD)
        if data.get("register") and not registered:
            require(not ops.queue.active() and key not in ops.c.radios.active, CHANGED)
            all_bindings = dict(ops.state["witnesses"])
            all_bindings[key] = {**witnesses, str(n): binding}
            validate_bindings(all_bindings, ops.c._adopted)
            ops._save_control("pair_probe", "probe", details=dict(targets=[key]), witnesses=all_bindings)
            self.forget(key)
            for i in (1, 2):
                ops.windows.pop((key, i), None)
            registered = True
        if item is not None:
            ops.ingest(item, witness=dict(registered=registered, origin=origin, anonymous=survey.get("anonymous", False),
                                          link=ticket["link"], mac=binding["mac"], revision=ops.rev))
        if registered:
            self.passed[pair] = dict(start=ticket["start"], at=int(wall), received=now, link=ticket["link"],
                                     binding=binding, observed=current, revision=ops.rev)
            if reading:
                self._station_reading(pair, ticket, reading, wall)
        return dict(ok=True, registered=registered, number=n, vlan=binding["vlan"],
                    at=int(wall), generation=ops.generation)

    def _station_reading(self, pair, ticket, reading, wall):
        """Map the probe's TX to the AP's RX. Account only since observation began."""
        values = {}
        for direction, field in (("uplink", "rx_rate_mbps"), ("downlink", "tx_rate_mbps")):
            if reading.get(direction):
                values[field] = reading[direction]
        if "uploaded" in reading:
            current = reading["uploaded"], reading["downloaded"]
            series = ticket["link"], ticket["station"], ticket["binding"]["mac"]
            previous = self.counters.get(pair)
            base = current
            if (previous and previous[0] == series and 0 < wall-previous[3] < 120
                    and all(value >= last for value, last in zip(current, previous[2]))):
                base = previous[1]
                values.update(rx_bytes=current[0]-base[0], tx_bytes=current[1]-base[1])
            self.counters[pair] = (series, base, current, wall)
        if values:
            try:
                self.ops.stations.add(dict(mac=ticket["binding"]["mac"], ap=pair[0], session=ticket["station"],
                                           source="station_monitor", at=int(wall), **values),
                                      self.ops.devices(), wall, probe=True)
            except ValueError:
                # Optional telemetry is independent of the connectivity proof.
                pass

    def status(self, key, n, after=0):
        registered = self.ops.state["witnesses"].get(key, {}).get(str(n))
        record = self.passed.get((key, n))
        now = time.monotonic()
        valid = bool(registered and record and record["binding"] == registered
                     and epoch(self.ops, key) is record["link"] and record["revision"] == self.ops.rev
                     and record["start"] >= after and 0 <= now-record["received"] < PROBE_AGE
                     and abs(time.time()-record["at"]-(now-record["received"])) < 3)
        return dict(registered=bool(registered), fresh=valid, at=record["at"] if record else None,
                    vlan=registered["vlan"] if registered else None)

    def inspect(self, key, n, device, policy):
        now, ops = time.time(), self.ops
        pair = key, n
        watch = self.status(key, n)
        other = self.status(key, 3-n)
        checks = {field: watch["fresh"] for field in tuning.NEEDS_PROBE}
        checks["other_band"] = other["fresh"]
        verified = ops.c.radios.supported(key)
        times = [ts for ts, _ in ops.windows.get(pair, ()) if 0 <= now-ts < tuning.MAX_AGE]
        attempts = ops.state["attempts"].get(key, {}).get(str(n), [])
        active = in_window(ops, policy)
        enabled = bool(authorized(policy))
        guard = tuning.guard(now, attempts, times, enabled=enabled, in_window=active,
                             probes=checks, verified=verified)
        reasons = guard["reasons"]
        requested = bool(policy.get("unattended"))
        if requested and not enabled:
            reasons.remove("not_authorized")
            if policy.get("frozen"):
                reasons.append("frozen")
            if policy.get("allow_width"):
                reasons.append("width_locked")
            if ("auto" not in (policy.get("channel"), policy.get("power")) or not policy.get("interval")
                    or not policy.get("maintenance")):
                reasons.append("incomplete_policy")
        if ops.state["paused"]:
            reasons.append("paused")
        if not ops._clock_ready() or (attempts and max(attempts) > now):
            reasons.append("clock_not_ready")
        meta = self.surveys.get(pair, {})
        if (not meta.get("registered") or meta.get("revision") != ops.rev
                or meta.get("link") is not epoch(ops, key)
                or now-meta.get("at", 0) >= tuning.MAX_AGE):
            reasons.append("live_survey_required")
        row = _row(device, n)
        if (row.get("desired") or {}).get("channel") == 0:
            reasons.append("ap_local_channel")
        clients = [s for s in device.get("stations", ()) if s.get("radio") in (None, n)]
        allowed = ops.state["witnesses"].get(key, {}).get(str(n))
        if (not row.get("counts_stable") or len(clients) != row.get("reported_clients")
                or any(s.get("radio") != n or not allowed or _binding(s) != allowed for s in clients)):
            reasons.append("active_clients")
        if not row.get("can_apply") or not ops.c.radios._link(key) or key in ops.state["blocked"]:
            reasons.append("radio_unavailable")
        if ops.queue.active() or ops.c.radios.active:
            reasons.append("trial_active")
        if active and not fleet.active(dict(policy["maintenance"], enabled=True),
                                       datetime.fromtimestamp(now+200)):
            reasons.append("window_ending")
        guard.update(eligible=not reasons, enabled=enabled, requested=requested, maintenance=policy.get("maintenance"),
                     in_window=active, paused=ops.state["paused"], probe=watch, other_probe=other)
        return guard

    def start(self, key, n, policy, plan):
        """Authorize exactly one independently beneficial, pre-reviewed action."""
        ops = self.ops
        pair = key, n
        row = plan["rows"][0]
        if row["state"] != "ready" or len(row["steps"]) != 1 or plan.get("floorplan"):
            return False
        step = row["steps"][0]
        if (step["kind"] != "radio" or step["number"] != n or len(step["patch"]) != 1
                or not ops.windows.get(pair)):
            return False
        field, value = next(iter(step["patch"].items()))
        current = ops.windows[pair][-1][1]
        if (field not in ("channel", "power") or policy.get(field) != "auto"
                or value not in radio.VERIFIED[n][field] or current[-1] != ((field, value),)
                or (policy.get(field+"s") and value not in policy[field+"s"])):
            return False
        device = ops.devices()[key]
        if not self.inspect(key, n, device, policy)["eligible"]:
            return False
        preview = ops.previews[plan["id"]]
        # Require both bands to be operational before trying a single change.
        baseline = {str(i): _row(device, i).get("observed") for i in (1, 2)}
        if not all(baseline.values()) or any(
                self.passed[key, i]["observed"] != baseline[str(i)] for i in (1, 2)):
            return False
        preview["private"].update(unattended=True, baseline=baseline)
        self.sessions[key] = (epoch(ops, key), time.monotonic())
        try:
            ops.commit(dict(preview=plan["id"], key=uuid.uuid4().hex), "scheduler", True)
        except Exception:
            self.sessions.pop(key, None)
            raise
        return True

    def postflight(self, job, step, trial):
        """True to commit, False to wait. An exception initiates immediate rollback."""
        ops, key, n = self.ops, job["current"], step["number"]
        link, started = self.sessions.get(key, (None, 0))
        require(link and epoch(ops, key) is link and job["revision"] == ops.rev
                and not job.get("cancel") and not ops.state["paused"] and ops._clock_ready(), FAILED)
        if any(self.failures.get((key, i), 0) >= started for i in (1, 2)):
            raise ValueError(FAILED)
        device = ops.devices()[key]
        policy = planning.policy_map(ops.cfg, {key: device}).get((key, n), {})
        require(authorized(policy) and in_window(ops, policy)
                and planning.profile_stamp(ops.c) == job["private"]["profiles"], CHANGED)
        if trial["phase"] != "confirming":
            return False
        # The first confirming tick invalidates any replies started before
        # AP readback. Keep the new cut-off in RAM only. Never replay on boot.
        if not job.get("checking_probes"):
            self.sessions[key] = (link, time.monotonic())
            job["checking_probes"] = True
            return False
        if not all(self.status(key, i, started)["fresh"] for i in (1, 2)):
            return False
        for i in (1, 2):
            expected = dict(job["private"]["baseline"][str(i)])
            if i == n:
                expected.update(step["patch"])
            require(_row(device, i).get("observed") == expected
                    and self.passed[key, i]["observed"] == expected, CHANGED)
        return True
