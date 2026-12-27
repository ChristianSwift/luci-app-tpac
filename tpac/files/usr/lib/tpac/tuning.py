"""Bounded, deterministic radio planning. This module has no transport."""
from __future__ import annotations

import copy
import math

from . import radio
from .fleet import require, fields

BAD_SAMPLE = "Invalid radio measurement"
STALE = "Measurement window expired"
MAX_AGE = 300
MIN_WINDOWS = 3
FIELDS = ("channel", "power", "width", "mode")
METRICS = ("neighbors", "busy", "noise", "retry", "load", "coverage", "scan_ms")
# These capabilities are independent. In particular ACS in the AP driver does
# not establish that its measurements can be uploaded to a controller.
LOCAL_ACS = ("neighbors", "busy", "noise")
NEEDS_PROBE = ("gateway", "association", "dhcp", "vlan", "other_band")
MIN_GAIN = 5


def capabilities(known):
    verified = ("channel", "power", "mode", "signal", "associations")
    result = {}
    for field in verified + ("width",) + METRICS:
        measured = known and field in verified
        result[field] = dict(local=True if measured or known and field in LOCAL_ACS else None,
                             upload=True if measured else None, parsed=field in verified+LOCAL_ACS+("retry",),
                             verified=measured, adapter=field in METRICS)
    return result


def number(value, lo, hi, integral=False):
    require(type(value) in ((int,) if integral else (int, float))
            and lo <= value <= hi and math.isfinite(value), BAD_SAMPLE)
    return value


def sample(payload, now, known_ids):
    """A single observer, one band, one window. Never combine disjoint surveys."""
    fields(payload, ("identity", "number", "at", "window", "count", "source") + METRICS)
    require(isinstance(payload.get("identity"), str) and payload["identity"] in known_ids, BAD_SAMPLE)
    rid = number(payload.get("number"), 1, 2, True)
    at = number(payload.get("at"), 1, 2**40, True)
    require(0 <= now-at < MAX_AGE, STALE)
    window = number(payload.get("window"), 1, MAX_AGE, True)
    number(payload.get("count"), 1, 1000000, True)
    require(payload.get("source") in ("survey", "client_probe"), BAD_SAMPLE)
    require(set(payload).intersection(METRICS), BAD_SAMPLE)
    for field in ("busy", "noise"):
        values = payload.get(field, {})
        require(isinstance(values, dict) and len(values) <= 64, BAD_SAMPLE)
        for ch, v in values.items():
            require(ch in map(str, radio.CHANNELS[rid]), BAD_SAMPLE)
            number(v, *(-130, -10) if field == "noise" else (0, 100))
    for field in ("load", "retry", "scan_ms"):
        if field in payload:
            number(payload[field], 0, window*1000 if field == "scan_ms" else 100)
    neighbors = payload.get("neighbors", [])
    require(isinstance(neighbors, list) and len(neighbors) <= 128, BAD_SAMPLE)
    seen = set()
    for neighbor in neighbors:
        fields(neighbor, ("identity", "channel", "width", "rssi"))
        peer = neighbor.get("identity")
        if peer is not None:
            require(isinstance(peer, str) and peer in known_ids and peer != payload["identity"]
                    and peer not in seen, BAD_SAMPLE)
            seen.add(peer)
        number(neighbor.get("rssi"), -125, -1)
        # An external BSS can overlap a permitted controller channel without
        # itself being a selectable channel on this model.
        observed_channels = range(1, 14) if rid == 1 and peer is None else radio.CHANNELS[rid]
        ch = number(neighbor.get("channel"), 1, 196, True)
        width = number(neighbor.get("width"), 20, 160, True)
        # Observer-only 160 MHz spans 36–64. Do not enlarge writable radio choices.
        external_wide = rid == 2 and peer is None and width == 160 and ch in range(36, 65, 4)
        require(external_wide or (ch in observed_channels and width in radio.WIDTHS[rid]), BAD_SAMPLE)
    if "coverage" in payload:
        coverage = payload["coverage"]
        fields(coverage, ("edge", "uplink", "minimum", "power", "points", "channel"))
        for field in ("edge", "uplink", "minimum"):
            number(coverage.get(field), -120, -10)
        number(coverage.get("points"), 1, 512, True)
        number(coverage.get("power"), 1, 35, True)
        require(number(coverage.get("channel"), 1, 196, True) in radio.CHANNELS[rid], BAD_SAMPLE)
    return copy.deepcopy(payload)


def metrics(row, survey, now, stations=()):
    ts = row.get("observed_at")
    actual = row.get("observed") or {}
    out = []
    for key in FIELDS + METRICS:
        native = key in FIELDS
        obj = actual if native else (survey or {})
        at = ts if native else obj.get("at")
        age = int(now-at) if at and key in obj else None
        ttl = radio.MAX_AGE if native else MAX_AGE
        direction = ("client_rx_and_ap_rx" if key == "coverage" else
                     "observer_rx" if key in ("neighbors", "noise", "busy") else "ap")
        out.append(dict(field=key, value=obj.get(key), source=(row.get("source") if native else obj.get("source"))
                        if age is not None else None, at=at if age is not None else None, age=age, direction=direction,
                        window=None if native or age is None else obj["window"],
                        count=(1 if native else obj["count"]) if age is not None else 0,
                        expires=at+ttl if age is not None else None,
                        state="missing" if age is None else ("fresh" if 0 <= now-at < ttl else "expired")))
    # Station RSSI and VLAN inventories have independent clocks. An inventory
    # refresh must never make a cached association RSSI appear current.
    latest = max(((s["signal_at"], s["rssi"]) for s in stations
                  if s.get("radio") == row.get("radio_id")
                  and type(s.get("signal_at")) is int and 0 < s["signal_at"] <= now
                  and type(s.get("rssi")) is int and -127 <= s["rssi"] < 0), default=(None, None))
    for key, at, value, direction in (
            ("associations", row.get("slots_at"), row.get("reported_clients"), "ap"),
            ("signal", *latest, "ap_rx")):
        if not at or value is None:
            at = value = None
        age = int(now-at) if at is not None else None
        out.append(dict(field=key, value=value, source="ap_resource" if at else None,
                        at=at, age=age, direction=direction, window=None, count=int(at is not None),
                        expires=at+radio.MAX_AGE if at else None,
                        state="missing" if age is None else ("fresh" if 0 <= now-at < radio.MAX_AGE else "expired")))
    return out


def block(rid, channel, width):
    """Occupied 20 MHz subchannels. Only use combinations from this binding."""
    if rid == 1:
        # No measured secondary offset on this binding. Do not optimize HT40.
        return (channel,)
    start = 36 + (channel-36) // (width//5) * (width//5)
    return tuple(range(start, start+width//5, 4))


def overlap(rid, a, b):
    if rid == 1:
        return max(0, 1-abs(a[0]-b[0])/5)
    return len(set(a).intersection(b)) / len(a)


def candidate_pool(row):
    """Offer exactly the supported, verified subset in both the editor and solver."""
    verified = radio.VERIFIED.get(row.get("radio_id"), {})
    allowed = row.get("allowed") or {}
    return {key: sorted(set(allowed.get(key, ())) & set(verified.get(key, ())))
            for key in ("channel", "power")}


def channel_window(row, policy, sample, now, native):
    """Count comparable 20 MHz readings. Never fill survey holes from AP telemetry."""
    desired = row.get("desired") or {}
    current = desired.get("channel") or (row.get("observed") or {}).get("channel")
    width = desired.get("width")
    if not current or width not in (20, 40, 80, 160):
        return None
    options = candidate_pool(row)["channel"]
    if policy.get("channels"):
        options = [v for v in options if v in policy["channels"]]
    required = {sub for ch in [current] + options if ch > 0 for sub in block(row["radio_id"], ch, width)}
    fresh = bool(sample and 0 <= now - sample["at"] < MAX_AGE)
    busy = sample.get("busy", {}) if fresh else {}
    missing = sorted(ch for ch in required if str(ch) not in busy)
    return dict(required=len(required), covered=len(required)-len(missing), missing=missing,
                neighbors=fresh and sample.get("neighbors") is not None,
                ap_current="busy" in native.get("current", {}), source=sample["source"] if fresh else None)


def choose(row, policy, data, now, peers, prediction=None):
    """Rank observed costs and opt-in spatial risks without synthesizing a scan."""
    rid = row["radio_id"]
    old = row.get("desired") or {}
    observed = row.get("observed") or {}
    base = {k: old.get(k) for k in ("channel", "power", "width")}
    result = dict(number=rid, current=base, observed=observed, proposal=dict(base),
                  policy=policy, patch={}, reasons=[], candidates=[], evidence="inventory")
    reasons = result["reasons"]
    allowed = row.get("allowed") or {}
    ch_auto = policy.get("channel") == "auto"
    pw_auto = policy.get("power") == "auto"
    if old.get("channel") == 0:
        reasons.append("ap_local_channel")
        return result
    if not ch_auto and not pw_auto:
        reasons.append("manual")
        return result
    if policy.get("frozen"):
        reasons.append("frozen")
        return result
    if not old.get("enabled") or not allowed or not row.get("can_apply"):
        reasons.append("radio_unavailable")
        return result
    if (not row.get("observed_at") or not 0 <= now-row["observed_at"] < radio.MAX_AGE
            or any(observed.get(k) != old[k] for k in ("channel", "power", "mode"))):
        reasons.append("unverified_state")
        return result
    options = candidate_pool(row)
    for field, values in options.items():
        restrict = policy.get(field+"s")
        if restrict:
            options[field] = [value for value in values if value in restrict]
        if policy.get(field) == "auto" and not options[field]:
            reasons.append("no_candidates")
            return result
    ch, width, power = old["channel"], old["width"], old["power"]
    if rid == 2 and ch_auto and not policy.get("allow_width") and len({
            block(rid, x, width) for x in options["channel"] + [ch]}) == 1:
        reasons.append("one_block")
    fresh = bool(data and 0 <= now-data["at"] < MAX_AGE)
    if not fresh:
        reasons.append("expired" if data else "missing_measurement")
        if not prediction:
            return result
        result.update(evidence="prediction", expires=int(now)+120)
        reasons.append("external_unknown")
    else:
        result.update(evidence="combined" if prediction else "survey",
                      measured_at=data["at"], expires=data["at"]+MAX_AGE)
    busy = data.get("busy", {}) if fresh else {}
    neighbors = data.get("neighbors") if fresh else []
    if neighbors is None:
        reasons.append("missing_neighbors")
        if not prediction:
            return result
        neighbors = []
    if prediction:
        reasons.append("floorplan_estimate")
        neighbors = list(neighbors)
        measured = {n["identity"]: n["rssi"] for n in neighbors if n.get("identity")}
        for n in prediction["neighbors"]:
            key = n["identity"]
            if key in measured:
                if abs(measured[key]-n["rssi"]) >= 10:
                    reasons.append("survey_disagrees")
            elif key in peers:
                c, w = peers[key]["current"]
                neighbors.append(dict(identity=key, channel=c, width=w, rssi=n["rssi"]))
            else:
                reasons.append("neighbor_changed")
                return result
    if any(n.get("identity") and (n["identity"] not in peers or
           peers[n["identity"]]["current"] != (n["channel"], n["width"])) for n in neighbors):
        reasons.append("neighbor_changed")
        return result
    if ch_auto and "one_block" not in reasons:
        widths = [width]
        if policy.get("allow_width") and rid == 2:
            widths += [w for w in allowed["width"] if w < width and w in radio.VERIFIED[rid]["width"]]
        pairs = [(ch, width)] + [(x, w) for w in widths for x in options["channel"] if (x, w) != (ch, width)]
        if rid == 1 and (width != 20 or any(n["width"] != 20 for n in neighbors)):
            reasons.append("unknown_secondary")
        elif fresh and any(str(c) not in busy for x, w in pairs for c in block(rid, x, w)):
            reasons.append("incomplete_window")
        elif not fresh and not neighbors:
            reasons.append("missing_neighbors")
        else:
            for candidate, w in pairs:
                occupied = block(rid, candidate, w)
                cost = sum(busy[str(c)] for c in occupied) / len(occupied) if fresh else None
                coupling = 0
                for n in neighbors:
                    peer = peers.get(n.get("identity"))
                    pc, pw = peer["target"] if peer else (n["channel"], n["width"])
                    coupling += min(35, max(0, n["rssi"]+90)) * overlap(rid, occupied, block(rid, pc, pw))
                switch = 3 if (candidate, w) != (ch, width) else 0
                narrower = 12 * math.log2(width/w)
                result["candidates"].append(dict(channel=candidate, width=w, block=list(occupied),
                    busy=round(cost, 2) if fresh else None, coupling=round(coupling, 2), switch=switch,
                    width_cost=narrower, score=round((cost or 0)+coupling+switch+narrower, 2)))
            before = result["candidates"][0]
            best = min(result["candidates"], key=lambda r: r["score"])
            if before["score"] - best["score"] >= MIN_GAIN:
                result["proposal"].update(channel=best["channel"], width=best["width"])
                reasons.append("less_overlap" if best["coupling"] < before["coupling"] else "less_busy")
                if best["width"] != width:
                    reasons.append("lower_capacity")
            else:
                reasons.append("keep_current")
    if pw_auto:
        coverage = data.get("coverage") if fresh else None
        if not coverage and prediction and prediction["points"]:
            coverage = prediction
            reasons.append("uplink_unknown")
        elif coverage and prediction and prediction["points"] and abs(coverage["edge"]-prediction["edge"]) >= 10:
            reasons.append("survey_disagrees")
        if (not coverage or coverage["power"] != power or coverage["channel"] != ch
                or result["proposal"]["channel"] != ch or result["proposal"]["width"] != width):
            reasons.append("missing_coverage")
        elif "uplink" in coverage and coverage["uplink"] < coverage["minimum"]:
            reasons.append("weak_uplink")
        else:
            gap = coverage["edge"] - coverage["minimum"]
            choices = options["power"]
            lower = [x for x in choices if x < power and gap+x-power >= 3]
            higher = [x for x in choices if x > power and gap+x-power >= 0]
            if gap < 0 and higher and (neighbors or coverage is prediction):
                result["proposal"]["power"] = min(higher)
                reasons.append("coverage_gap")
            elif lower and any(n["rssi"] > -67 and overlap(rid, block(rid, ch, width),
                              block(rid, n["channel"], n["width"])) for n in neighbors):
                result["proposal"]["power"] = max(lower)
                reasons.append("excess_overlap")
            else:
                reasons.append("keep_power")
    result["patch"] = {k: v for k, v in result["proposal"].items() if v != old[k]}
    return result


def solve(devices, policies, samples, targets, now, predictions=None, due=None):
    """One greedy pass per band, highest measured contention first, fixed tie break."""
    output = {key: [] for key in targets}
    for rid in (1, 2):
        rows = {key: row for key, d in devices.items() for row in d.get("radio_status", [])
                if row.get("radio_id") == rid and row.get("desired")}
        peers = {}
        for key, row in rows.items():
            read = row.get("observed") or {}
            if (row.get("observed_at") and 0 <= now-row["observed_at"] < radio.MAX_AGE and
                    radio.matches_phy(rid, (read.get("mode"), read.get("channel")),
                                      (row["desired"].get("mode"), row["desired"]["channel"]))):
                current = (read["channel"], row["desired"]["width"])
                peers[key] = dict(current=current, target=current)
        def priority(key):
            sample = samples.get((key, rid)) or {}
            busy = sample.get("busy", {})
            return -busy.get(str(rows[key]["desired"]["channel"]), 0), key
        original = copy.deepcopy(peers)
        for key in sorted(set(rows).intersection(targets), key=priority):
            if due is not None and (key, rid) not in due:
                continue
            if predictions is not None and (key, rid) not in predictions:
                continue
            policy = policies.get((key, rid), {})
            sample = samples.get((key, rid))
            prediction = (predictions or {}).get((key, rid))
            result = choose(rows[key], policy, sample, now, peers, prediction)
            # A later candidate can depend on a neighbor moving first. Keep
            # the forecast visible, but never offer it as the pilot.
            if result["patch"] and peers != original:
                independent = choose(rows[key], policy, sample, now, original, prediction)
                if independent["patch"] != result["patch"]:
                    result["deferred"] = True
                    result["reasons"].append("recalculate_after_trial")
            output[key].append(result)
            if key in peers and result["proposal"]["channel"]:
                prop = result["proposal"]
                peers[key]["target"] = prop["channel"], prop["width"]
    for results in output.values():
        found = False
        for result in results:
            if not result["patch"] or result.get("deferred"):
                continue
            if found:
                result["deferred"] = True
                result["reasons"].append("recalculate_after_trial")
            found = True
    return output


def observe(history, sample, result, revision):
    """Keep only consecutive non-overlapping windows that agree on a change."""
    if not result.get("patch") or result.get("deferred"):
        return []
    signature = (revision, sample["source"], sample["window"], tuple(sorted(result["current"].items())),
                 tuple(sorted(result["patch"].items())))
    end, start = sample["at"], sample["at"]-sample["window"]
    if history and history[-1][1] == signature:
        if start < history[-1][0]:
            return history
        if start-history[-1][0] <= MAX_AGE:
            return (history + [(end, signature)])[-MIN_WINDOWS:]
    return [(end, signature)]


def rate_limits(now, attempts):
    reasons = []
    if attempts and max(attempts)+21600 > now:
        reasons.append("cooldown")
    if sum(1 for at in attempts if at+86400 > now) >= 2:
        reasons.append("daily_limit")
    return reasons


def guard(now, attempts, windows, enabled=False, in_window=False, probes=None, verified=False):
    """Shared time, observation, firmware and independent-probe gates."""
    reasons = []
    if not enabled:
        reasons.append("not_authorized")
    if not verified:
        reasons.append("unverified_firmware")
    if not in_window:
        reasons.append("outside_window")
    if len(set(windows)) < MIN_WINDOWS:
        reasons.append("more_windows_needed")
    if any(not (probes or {}).get(f) for f in NEEDS_PROBE):
        reasons.append("missing_probes")
    reasons.extend(rate_limits(now, attempts))
    return dict(eligible=not reasons, reasons=reasons, windows=len(set(windows)), required=MIN_WINDOWS,
                cooldown=max(0, int(max(attempts)+21600-now))
                if attempts else 0, attempts_24h=sum(at+86400 > now for at in attempts), limit=2)
