"""AC100-style power analysis of native, directed AP measurements.

Only the controller's AP report stream may populate this view. A power
estimate is not authorization to start a disruptive NDP collection or
write a setting. A received empty list and no reply are distinct states.
"""
from __future__ import annotations

from . import radio

COLLECT_SECONDS = 90
NEIGHBORS = 3
THRESHOLD = -65
MAX_DELTA = 30


def _nearest(a, b):
    # For positive values the controller rounds ties upwards, not to even.
    return (2*a+b)//(2*b)


def quantize(value, minimum, maximum):
    """Round trip through the ten power levels used by the AC."""
    if not 0 < minimum <= value <= maximum:
        raise ValueError("Invalid power range")
    if minimum == maximum:
        return minimum
    span = maximum - minimum
    index = _nearest(9*(value-minimum), span)
    return minimum + _nearest(index*span, 9)


def power_round(levels, current, bounds, hardware, threshold=THRESHOLD):
    """One unsmoothed TPC round, driven by receivers hearing this transmitter.

    bounds are inclusive, already constrained to the radio's power levels.
    The first collection starts at the constrained maximum. Subsequent
    rounds use a new report at the actual current setting.
    """
    lower, upper = bounds
    low, high = hardware
    if (not low <= lower <= current <= upper <= high or not -80 <= threshold <= -50
            or levels is None or any(type(v) is not int or not -125 <= v < 0 for v in levels)):
        raise ValueError("Invalid power measurement")
    values = sorted(levels, reverse=True)
    target = current
    if not values:
        target += (upper+1-current)//2
    elif lower < upper:
        if len(values) < NEIGHBORS and values[0] < threshold:
            target = min(upper, current + min(MAX_DELTA, threshold-values[0]))
        elif len(values) >= NEIGHBORS and values[NEIGHBORS-1] > threshold:
            target = max(lower, current - min(MAX_DELTA, values[NEIGHBORS-1]-threshold))
    return quantize(target, low, high) if target != current else current


def limits(low, high, minimum=10, maximum=50):
    """Round the configured floor up and ceiling down to hardware levels."""
    if not 0 < low <= high or not 0 < minimum <= maximum:
        raise ValueError("Invalid power range")
    levels = [low + _nearest((high-low)*i, 9) for i in range(10)]
    ceiling = max((p for p in levels if p <= maximum), default=low)
    floor = min((p for p in levels if p >= minimum), default=high)
    return min(floor, ceiling), ceiling


def _radio_state(row, now):
    wanted, observed = row.get("desired") or {}, row.get("observed") or {}
    stamp = row.get("observed_at")
    return (wanted.get("enabled") and not row.get("condition") and row.get("can_apply")
            and stamp and 0 <= now-stamp < radio.MAX_AGE
            and radio.matches_phy(row["radio_id"], (observed.get("mode"), observed.get("channel")),
                                  (wanted.get("mode"), wanted.get("channel")))
            and observed.get("power") == wanted.get("power"))


def assess(rows, devices, now):
    """Attach read-only diagnostics. Never combine terminal/uplink data with NDP.

    A reports hearing B => that reading describes B's transmission, not A's.
    The AC requires ceil(N/2) replies at timeout. For passive estimates there
    is no collection identifier, so also require a complete, fresh cohort.
    """
    by_band = {}
    for device in rows:
        key = device["identity"]
        radios = {r["radio_id"]: r for r in devices[key].get("radio_status", ())}
        flag = device["advertised"].get("rrm")
        for item in device["radios"]:
            n, native = item["number"], item["native"]
            status = native["tpc"] = dict(state="unknown", actionable=False)
            if not device["connected"] or flag is None:
                continue
            if not flag:
                status["state"] = "not_advertised"
                continue
            row = radios[n]
            if not _radio_state(row, now) or not (row.get("allowed") or {}).get("power"):
                status["state"] = "unverified_radio"
                continue
            by_band.setdefault(n, {})[key] = (native, row)

    for group in by_band.values():
        heard = {key: {} for key in group}
        received, partial = set(), False
        for rx, (native, _) in group.items():
            report = native.get("neighbors")
            if (not report or report.get("source") != "ap_report"
                    or not 0 <= report["age"] < COLLECT_SECONDS
                    or not 0 <= now-report["at"] < COLLECT_SECONDS):
                continue
            received.add(rx)
            # Invalid, unresolved or duplicate peers cannot authorize an
            # increase as if the AP had reported an empty environment.
            seen = set()
            for peer in report["values"]:
                tx = peer.get("identity")
                if tx not in heard or tx == rx or tx in seen:
                    partial = True
                    continue
                seen.add(tx)
                heard[tx][rx] = peer["rssi"]
            if len(seen) != report["count"]:
                partial = True
        for key, (native, row) in group.items():
            status = native["tpc"]
            status.update(participants=len(group), reports=len(received), minimum_reports=(len(group)+1)//2)
            if not received:
                status["state"] = "no_report"
            elif len(received) != len(group) or partial:
                status["state"] = "incomplete"
            else:
                powers = row["allowed"]["power"]
                hardware = min(powers), max(powers)
                current = row["observed"]["power"]
                if current not in powers or hardware[0] <= 0:
                    status["state"] = "unverified_radio"
                    continue
                bounds = limits(*hardware)
                if not bounds[0] <= current <= bounds[1]:
                    status["state"] = "unverified_radio"
                    continue
                levels = sorted(heard[key].values(), reverse=True)
                value = power_round(levels, current, bounds, hardware)
                status.update(state="estimate", listeners=len(levels), power=value, threshold=THRESHOLD,
                              reference=levels[NEIGHBORS-1] if len(levels) >= NEIGHBORS else
                              (levels[0] if levels else None))
