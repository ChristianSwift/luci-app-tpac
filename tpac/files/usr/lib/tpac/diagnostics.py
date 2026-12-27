"""Client session diagnostics, guarded disconnect and what-if checks.

Only validated transport fields are used. Shared AP / switch totals never
become per-station rates. Personal identifiers are masked by default.
"""
from __future__ import annotations

import csv
import io
import ipaddress
import math
import re
import statistics
import time
from pathlib import Path

from . import event_history, fleet, rrm, slot_limits, wifi_profile as wp
from .client_disconnect import STALE_CLIENT, UNAVAILABLE, BUSY
from .fleet import require
from .tuning import number

INVALID = "Invalid diagnostics request"
MAC = re.compile(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}")
METRICS = ("rx_rate_mbps", "tx_rate_mbps", "rx_bytes", "tx_bytes", "bssid")
EVENTS = event_history.LINK_EVENTS
COLUMNS = ("timestamp", "event", "mac", "ap", "previous_ap", "ssid", "radio", "vlan", "ip", "ipv6",
           "rssi", "signal_at", "online_seconds", "bssid", "rx_rate_mbps", "tx_rate_mbps", "rx_bytes", "tx_bytes",
           "previous_radio", "previous_bssid", "interval", "interruption_ms", "probe_interval_ms")
GATED = ("disconnect", "accounting", "gbk", "extra_slots", "igmp", "mac_acl", "802.11k", "802.11v",
         "802.11r", "steering", "balancing", "autonomous", "keepalive", "offline_mode")


def address(value):
    require(isinstance(value, str) and MAC.fullmatch(value.lower()) and not int(value[:2], 16) & 1
            and value != "00:00:00:00:00:00", "Invalid client MAC")
    return value.lower()


def detail(row, now, controller=None):
    result = {k: row.get(k) for k in ("mac", "ap", "session", "ssid", "vlan", "radio", "ip", "ip_source",
              "associated_at", "last_activity", "online", "rssi", "signal_at", "measurement", "ap_sample") + METRICS}
    result.update(ipv6=row.get("ipv6", []), ipv6_stale=row.get("ipv6_stale", []),
                  direction="ap_rx", disconnect_supported=False, disconnect_available=False)
    if hasattr(controller, "disconnects"):
        result.update(controller.disconnects.describe(row))
    since = row.get("since")
    result["online_seconds"] = max(0, now-since) if since and row.get("online") else None
    result["signal_age"] = max(0, now-row["signal_at"]) if row.get("signal_at") else None
    result["signal_fresh"] = bool(row.get("online") and row.get("signal_at") and
                                   0 <= now-row["signal_at"] < 120 and row.get("rssi") is not None)
    return result


def delta(previous, sample):
    """A counter reset or AP/session change starts a new series."""
    if (not previous or not sample.get("session") or
            any(sample.get(k) != previous.get(k) for k in ("session", "mac", "ap"))):
        return None
    dt = sample["timestamp"] - previous["timestamp"]
    if dt <= 0:
        return None
    values = {}
    for key in ("tx_bytes", "rx_bytes"):
        first, last = previous.get(key), sample.get(key)
        if type(first) is not int or type(last) is not int or last < first or first < 0:
            return None
        values[key] = last-first
    return dict(seconds=dt, **values)


class StationReadings:
    """An optional external observer. Never allocate shared uplink bytes to a station."""
    def __init__(self, observe=None):
        self.latest = {}
        self.observe = observe

    def add(self, sample, devices, now, *, probe=False):
        fleet.fields(sample, ("mac", "ap", "session", "at", "source", "interruption_ms",
                              "transition_at", "probe_interval_ms") + METRICS)
        mac = address(sample.get("mac"))
        key = sample.get("ap")
        require(isinstance(key, str) and key in devices and devices[key].get("connected"), STALE_CLIENT)
        require(sample.get("source") == "station_monitor", INVALID)
        live = next((r for r in devices[key]["stations"] if r["mac"] == mac), None)
        require(live and live.get("session") and live["session"] == sample.get("session"), STALE_CLIENT)
        timestamp = number(sample.get("at"), 1, 2**40, True)
        require(0 <= now-timestamp < 120 and timestamp >= (live.get("associated_at") or 0), STALE_CLIENT)
        row = dict(mac=mac, ap=key, timestamp=timestamp, session=live["session"])
        row["source"] = "wireless_probe" if probe else "station_monitor"
        require(any(k in sample for k in METRICS) or "interruption_ms" in sample, INVALID)
        if "bssid" in sample:
            row["bssid"] = address(sample["bssid"])
        for direction in ("rx", "tx"):
            rate, size = direction+"_rate_mbps", direction+"_bytes"
            if rate in sample:
                row[rate] = number(sample[rate], 0, 1000000)
            if size in sample:
                row[size] = number(sample[size], 0, 2**64-1, True)
        if {"interruption_ms", "probe_interval_ms", "transition_at"}.intersection(sample):
            require(not probe and self.observe is not None, INVALID)
            row["transition_at"] = number(sample.get("transition_at"), 1, timestamp, True)
            row["interruption_ms"] = number(sample.get("interruption_ms"), 0, 120000, True)
            row["probe_interval_ms"] = number(sample.get("probe_interval_ms"), 1, 5000, True)
        # A connectivity-only observation must not replace the PHY/counter
        # sample or break the next delta, even when both arrive in one second.
        if "interruption_ms" in row and not any(k in sample for k in METRICS):
            self.observe(row, live)
            return dict(ok=True, delta=None, expires=timestamp+120)
        previous = self.latest.get(mac)
        if previous and previous["session"] == row["session"] and previous["ap"] == key:
            require(previous["timestamp"] < timestamp, STALE_CLIENT)
            if "bssid" not in row and "bssid" in previous and timestamp-previous["bssid_at"] < 120:
                row.update(bssid=previous["bssid"], bssid_at=previous["bssid_at"])
            if (timestamp-previous["timestamp"] >= 120 or previous.get("bssid") != row.get("bssid")
                    or row["source"] != previous["source"]):
                previous = None
        if "bssid" in sample:
            row["bssid_at"] = timestamp
        if self.observe and ("bssid" in sample or "interruption_ms" in row):
            self.observe(row, live)
        row["delta"] = delta(previous, row)
        self.latest.pop(mac, None)
        if len(self.latest) >= 256:
            del self.latest[next(iter(self.latest))]
        self.latest[mac] = row
        return dict(ok=True, delta=row["delta"], expires=timestamp+120)

    def enrich(self, current, now):
        row = self.latest.get(current["mac"])
        if (not row or row["ap"] != current["ap"] or row["session"] != current.get("session")
                or not 0 <= now-row["timestamp"] < 120):
            return
        current["measurement"] = dict(at=row["timestamp"], source=row["source"], delta=row["delta"])
        for name in METRICS:
            if name == "bssid" and not 0 <= now-row.get("bssid_at", 0) < 120:
                continue
            if name in row and current.get(name) is None:
                current[name] = row[name]


def timeline(events, mac):
    rows, seen = [], set()
    previous = None
    for event in sorted((e for e in events if e.get("identity") == mac and e.get("event") in EVENTS),
                        key=lambda e: e["timestamp"]):
        data = event.get("data", {})
        at, kind, ap = event["timestamp"], event["event"], data.get("ap")
        ssid, band = data.get("ssid"), data.get("radio")
        bssid = data.get("bssid")
        key = (at, kind, ap, ssid, band, bssid, data.get("previous_ap"),
               data.get("previous_radio"), data.get("previous_ssid"), data.get("previous_bssid"),
               data.get("reconnected"))
        if key in seen:
            continue
        seen.add(key)
        previous_ap = data.get("previous_ap") or (previous or {}).get("ap")
        previous_ssid = data.get("previous_ssid") or (previous or {}).get("ssid")
        previous_band = data.get("previous_radio") or (previous or {}).get("radio")
        previous_bssid = data.get("previous_bssid") or (previous or {}).get("bssid")
        if kind == "sta_disassoc":
            category = "left"
        elif kind == "client_connect":
            category = "reconnected" if previous and previous["event"] == "left" else "joined"
        elif not (ssid and previous_ssid and ap and previous_ap):
            category = "unknown"
        elif previous and previous["event"] == "left":
            category = "reconnected"
        elif ssid != previous_ssid:
            category = "network_change"
        elif ap != previous_ap:
            category = "roam"
        elif band and previous_band and band != previous_band:
            category = "band_change"
        elif kind == "client_transition" and data.get("reconnected") == 1:
            category = "reconnected"
        elif previous_bssid and bssid and previous_bssid != bssid:
            category = "roam"
        else:
            category = "unknown"
        row = dict(timestamp=at, event=category, ap=ap, previous_ap=previous_ap, ssid=ssid, radio=band,
                   previous_radio=previous_band, interval=at-previous["timestamp"] if previous else None,
                   interruption_ms=data.get("interruption_ms"), probe_interval_ms=data.get("probe_interval_ms"),
                   bssid=bssid, previous_bssid=previous_bssid, mac=mac,
                   ap_alias=event.get("client_ap_alias"), previous_alias=event.get("previous_ap_alias"))
        rows.append(row)
        previous = row
    return rows


def sheet_cell(value):
    if value is None:
        return ""
    if isinstance(value, str):
        cleaned = "".join(c if c.isprintable() else " " for c in value)
        return "'" + cleaned if cleaned.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")) else cleaned
    return value


def export(clients, history, params, now):
    kind = params.get("format", "json")
    require(kind in ("csv", "json"), INVALID)
    masked = params.get("masked", True)
    require(type(masked) is bool, INVALID)
    mac = address(params["mac"]) if params.get("mac") else None
    aps = params.get("ap")
    ssid = params.get("ssid")
    since, until = params.get("from", 0), params.get("to", now)
    require(type(since) is int and type(until) is int and 0 <= since <= until, INVALID)
    table, aliases = [], {}
    def add(row):
        if ((mac and row.get("mac") != mac) or (aps and row.get("ap") != aps) or (ssid and row.get("ssid") != ssid)
                or not since <= row["timestamp"] <= until):
            return
        item = {k: row.get(k) for k in COLUMNS}
        if isinstance(item["ipv6"], list):
            item["ipv6"] = " ".join(r["address"] for r in item["ipv6"])
        if masked:
            for field, category in (("mac", "STA"), ("ap", "AP"), ("previous_ap", "AP"), ("ssid", "SSID"),
                                    ("bssid", "BSS"), ("previous_bssid", "BSS")):
                if item[field]:
                    refs = aliases.setdefault(category, {})
                    item[field] = refs.setdefault(item[field], "%s-%03d" % (category, len(refs)+1))
            item.update(ip=None, ipv6=None)
        table.append(item)
    for client in clients:
        if client.get("online"):
            add(dict(detail(client, now), timestamp=now, event="current"))
    for key in sorted({row["identity"] for row in history if row["event"] in EVENTS}):
        for row in timeline(history, key):
            add(row)
    table.sort(key=lambda r: -r["timestamp"])
    if kind == "json":
        return dict(masked=masked, format=kind, rows=table, count=len(table))
    buf = io.StringIO()
    writer = csv.writer(buf, quoting=csv.QUOTE_ALL)
    writer.writerow(COLUMNS)
    writer.writerows([sheet_cell(row[k]) for k in COLUMNS] for row in table)
    return dict(masked=masked, format=kind, content=buf.getvalue(), count=len(table))


def calibration(rows):
    """Estimate receiver bias using paired readings, reserve whole points to validate."""
    require(isinstance(rows, list) and 0 < len(rows) <= 512, INVALID)
    pairs, split = {}, {}
    for row in rows:
        fleet.fields(row, ("point", "device", "bssid", "band", "at", "rssi", "reference", "holdout", "room"))
        point, device = fleet.label(row.get("point")), fleet.label(row.get("device"))
        bssid = address(row.get("bssid"))
        band, at = number(row.get("band"), 1, 2, True), number(row.get("at"), 1, 2**40, True)
        room = fleet.label(row.get("room", "-"))
        holdout, ref = row.get("holdout", False), row.get("reference", False)
        require(type(holdout) is bool and type(ref) is bool, INVALID)
        require(split.setdefault((room, point), holdout) == holdout, "Validation points must be independent")
        key = room, point, bssid, band, holdout
        pairs.setdefault(key, []).append((at, device, ref, number(row.get("rssi"), -120, -1)))
    grouped = {}
    for (room, point, bssid, band, holdout), readings in pairs.items():
        reference = [(at, device, dbm) for at, device, ref, dbm in readings if ref]
        paired = {}
        for at, device, ref, dbm in readings:
            if ref:
                continue
            matches = [value for ts, name, value in reference if name != device and abs(at-ts) <= 30]
            if not matches:
                continue
            paired.setdefault(device, []).append(statistics.median(matches)-dbm)
        for device, differences in paired.items():
            train, test = grouped.setdefault((device, band), ([], []))
            (test if holdout else train).append((room, statistics.median(differences)))
    output = []
    for (device, band), (train, test) in sorted(grouped.items()):
        if not train:
            continue
        correction = statistics.median([x for _, x in train])
        errors = sorted(abs(x-correction) for _, x in test)
        output.append(dict(device=device, band=band, correction=correction, count=len(train),
                           validation=len(test), median=statistics.median(errors) if errors else None,
                           p90=errors[math.ceil(.9*len(errors))-1] if errors else None,
                           rooms=sorted({room for room, _ in test})))
    return dict(ok=True, receivers=output)


def admission(params, clients):
    """Simulation only. No secrets, no generated controller commands."""
    fleet.fields(params, ("ssid", "encoding", "allow", "deny", "mode", "accounting", "events"))
    ssid = params.get("ssid")
    encoding = params.get("encoding", "utf-8")
    require(encoding in ("gbk", "utf-8") and isinstance(ssid, str) and ssid.isprintable(), INVALID)
    encoded = wp.ssid_octets(ssid, encoding, enforce_limit=False)
    require(len(encoded) <= 32, "SSID exceeds 32 encoded bytes")
    mode = params.get("mode", "off")
    require(mode in ("off", "allow", "deny"), INVALID)
    allowed = set(wp.admission_list("allow" if mode == "allow" else "off", params.get("allow", [])))
    denied = set(wp.admission_list("deny" if mode == "deny" else "off", params.get("deny", [])))
    require(not (allowed & denied), "Address appears in both lists")
    affected = [r["mac"] for r in clients if r.get("online") and r.get("ssid") == ssid
                and (mode == "allow" and r["mac"].lower() not in allowed
                     or mode == "deny" and r["mac"].lower() in denied)]
    result = dict(ok=True, bytes=len(encoded), encoding=encoding, affected=affected, writable=False,
                  private=[mac for mac in sorted(allowed | denied) if int(mac[:2], 16) & 2])
    if "accounting" in params:
        opts = params["accounting"]
        fleet.fields(opts, ("address", "port", "interval", "timeout", "retries"))
        try:
            ip = ipaddress.ip_address(str(opts.get("address", "")))
        except ValueError:
            raise ValueError(INVALID) from None
        require(not ip.is_multicast and not ip.is_unspecified and not ip.is_loopback, INVALID)
        number(opts.get("port"), 1, 65535, True)
        interval = number(opts.get("interval"), 60, 86400, True)
        timeout = number(opts.get("timeout", 3), 1, 30, True)
        retry = number(opts.get("retries", 2), 0, 5, True)
        result["accounting"] = dict(sequence=[dict(type=t, at=at, session="demo") for t, at in
                                             (("start", 0), ("interim", interval), ("stop", interval+1))],
                                    attempts=[i*timeout for i in range(retry+1)], sent=False)
    return result


def multicast_bridges(root=Path("/sys/class/net")):
    """Snapshot bridge-wide settings. No SSID to bridge inference and no writes."""
    bridges = []
    for item in sorted(root.glob("*/bridge"))[:64]:
        row = {"name": item.parent.name}
        for flag in ("multicast_snooping", "multicast_querier", "vlan_filtering"):
            try:
                value = (item / flag).read_text().strip()
            except OSError:
                value = ""
            row[flag] = {"1": True, "0": False}.get(value)
        bridges.append(row)
    return bridges


def capabilities(c):
    devices = []
    for key, d in c.operations.devices().items():
        limits = c.radios.slot_limits(key)
        slots = slot_limits.usage(d["assigned_slots"], limits)
        features = {f: dict(writable=False, reason="not_verified") for f in GATED}
        for name, allowed in wp.features(c.radios.supported(key), limits).items():
            if allowed:
                features[name] = dict(writable=True)
        if c.disconnects.supported(key):
            features["disconnect"] = dict(writable=True)
        if c.radios.supported(key):
            features["autonomous"] = dict(writable=True, requires=["paired_probes", "maintenance", "fresh_surveys"])
        if d.get("ap_maintenance", {}).get("supported"):
            for name in ("keepalive", "offline_mode", "steering"):
                features[name] = dict(writable=True)
        link = c.radios._link(key)
        monitor = getattr(getattr(link, "radio", None), "rf", None)
        profile = rrm.mobility(d, monitor.advertised if monitor else {})
        devices.append(dict(roaming_control=profile["roaming"], mobility=profile, identity=key, model=d.get("model"), firmware=d.get("firmware"), alias=d.get("alias"),
                            slots=slots, verified=c.radios.supported(key), connected=d.get("connected"),
                            features=features))
    return dict(ok=True, devices=devices)


def mobility_guard(history, mac, now):
    # Count disjoint round trips, including the origin of the first move.
    # Never stitch a move across a disconnect, a different SSID or an unknown hop.
    leg, returns, transitions, last = None, 0, 0, None
    for e in timeline(history, mac):
        if not 0 <= now-e["timestamp"] < 600:
            continue
        if e["event"] not in ("roam", "band_change"):
            leg = None
            continue
        last = e["timestamp"]
        transitions += 1
        if e["ap"] != e["previous_ap"]:
            mode, start, end = "ap", e["previous_ap"], e["ap"]
        elif e["event"] == "band_change":
            mode, start, end = "band", e["previous_radio"], e["radio"]
        else:
            mode, start, end = "bssid", e["previous_bssid"], e["bssid"]
        scope = (e["ssid"], mode, None if mode == "ap" else e["ap"])
        if leg == (scope, end, start):
            returns += 1
            leg = None
        else:
            leg = (scope, start, end)
    cooldown = max(0, int(180-(now-last))) if last is not None else 0
    return dict(cooldown=cooldown, returns=returns, transitions=transitions)


def mobility(c, clients, opts):
    """Bounded what-if ranking. Client frequency support is never inferred from OUI."""
    fleet.fields(opts, ("mac", "steering", "balancing", "probes"))
    for field in ("steering", "balancing"):
        require(type(opts.get(field, False)) is bool, INVALID)
    mac = address(opts["mac"]) if opts.get("mac") else None
    probes = opts.get("probes", [])
    require(isinstance(probes, list) and len(probes) <= 64, INVALID)
    data, now = {}, time.time()
    for p in probes:
        fleet.fields(p, ("ap", "radio", "mac", "rssi", "busy", "retry", "load", "at", "reachable", "capacity"))
        k = (fleet.label(p.get("ap"), 128), number(p.get("radio"), 1, 2, True), address(p.get("mac")))
        require(k not in data and type(p.get("reachable")) is bool, INVALID)
        number(p.get("at"), 1, 2**40, True)
        number(p.get("capacity"), 1, 1024, True)
        number(p.get("rssi"), -120, -1)
        for key in ("load", "retry", "busy"):
            number(p.get(key), 0, 100)
        data[k] = p
    devices, rows = c.operations.devices(), []
    history = c.history(500)["events"]
    totals = {}
    for row in clients:
        if row.get("online"):
            key = row.get("ap"), row.get("radio")
            totals[key] = totals.get(key, 0)+1
    for row in clients:
        if not row.get("online") or not row.get("ssid") or (mac and row["mac"] != mac):
            continue
        source = row.get("ap")
        network = c._networks_for_identity(source).get(row.get("slot"))
        if not network:
            continue
        candidates = []
        slot_info = wp.SLOT_BY_NAME[row["slot"]]
        link = getattr(c.radios, "_link", lambda key: None)(source)
        monitor = getattr(getattr(link, "radio", None), "rf", None)
        source_channel = next(((r.get("observed") or {}).get("channel")
                               for r in devices.get(source, {}).get("radio_status", ())
                               if r["radio_id"] == slot_info.radio_id and not r.get("condition")), None) if monitor else None
        neighbors = (monitor.station_neighbors(slot_info.radio_id, source_channel, row["mac"], slot_info.wlan_id)
                     if monitor and source_channel else [])
        guard = mobility_guard(history, row["mac"], now)
        for key, device in devices.items():
            same = source == key
            if not opts.get("steering" if same else "balancing") or not device.get("connected"):
                continue
            for slot, net in c._networks_for_identity(key).items():
                n = wp.SLOT_BY_NAME[slot].radio_id
                if not net.enabled or net.ssid != network.ssid or (same and n == row.get("radio")):
                    continue
                reasons = []
                if net.ssid_bytes() != network.ssid_bytes():
                    reasons.append("ssid_bytes_mismatch")
                if not net.permits(row["mac"]):
                    reasons.append("mac_denied")
                if guard["cooldown"]:
                    reasons.append("cooldown")
                if guard["returns"]:
                    reasons.append("ping_pong")
                if not any(s["radio_id"] == n and s.get("observed") and not s.get("condition")
                           for s in device["radio_status"]):
                    reasons.append("unverified_state")
                if any(getattr(net, f) != getattr(network, f) for f in
                       ("password", "security", "auth", "cipher", "radius_ip", "radius_port", "vlan", "isolate")):
                    reasons.append("network_mismatch")
                if (c.operations.queue.active() or c.radios.active or c._links or c._joining
                        or device.get("apply_status") != "confirmed"):
                    reasons.append("busy")
                p = data.get((key, n, row["mac"]))
                if not p or not 0 <= now-p["at"] < 120:
                    reasons.append("missing_probes")
                elif (p["rssi"] < -67 or not p["reachable"] or p["load"] >= 80
                      or totals.get((key, n), 0) >= min(net.max_clients, p["capacity"])):
                    reasons.append("no_margin")
                value = None if reasons else round(p["rssi"] - .35*p["busy"] - .4*p["retry"] - .25*p["load"], 1)
                # Session balancing should only recommend a move that reduces
                # the imbalance after this client leaves the source.
                source_count = totals.get((source, row.get("radio")), 0)
                target_count = totals.get((key, n), 0)
                candidates.append(dict(ap=key, radio=n, reasons=reasons, score=value,
                                       source_clients=source_count, target_clients=target_count,
                                       relieves_load=not same and source_count > target_count+1))
        rows.append(dict(mac=row["mac"], ap=source, guard=guard, neighbors=neighbors, candidates=sorted(candidates,
                         key=lambda r: (r["score"] is None, -(r["score"] or 0)))[:12]))
        if len(rows) >= 128:
            break
    return dict(ok=True, distribution=[dict(ap=k, radio=n, clients=v) for (k, n), v in totals.items()],
                rows=rows, writable=False)


def dispatch(app, action, params):
    require(isinstance(params, dict), INVALID)
    c = app.controller
    now = int(time.time())
    if action == "capabilities":
        with c._lock:
            result = capabilities(c)
        return dict(result, bridges=multicast_bridges())
    if action == "ssid_size":
        fleet.fields(params, ("ssid", "encoding"))
        ssid, encoding = params.get("ssid"), params.get("encoding", "utf-8")
        require(isinstance(ssid, str) and len(ssid) <= 128, INVALID)
        raw = wp.ssid_octets(ssid, encoding, enforce_limit=False)
        # An association is addressed to bytes, not to the displayed label.
        # ASCII is identical for both codecs. Never suggest mojibake as a name.
        utf8 = ssid.encode()
        return dict(ok=True, bytes=len(raw), valid=len(raw) <= 32, hex=raw.hex(),
                    utf8_bytes=len(utf8), utf8_differs=raw != utf8, utf8_fits=len(utf8) <= 32)
    if action == "igmp":
        fleet.fields(params, ())
        from . import multicast
        bridges = multicast_bridges()
        groups = multicast.snapshot()
        if groups is not None:
            for bridge in bridges:
                rows = groups.get(bridge["name"], [])
                bridge.update(members=rows[:64], truncated=len(rows) > 64)
        return dict(ok=True, bridges=bridges, writable=False)
    if action == "calibrate":
        return calibration(params.get("rows"))
    clients = app._clients(scope="all")
    if action == "admission":
        return admission(params, clients)
    if action == "mobility":
        with c._lock:
            return mobility(c, clients, params)
    history = c.history(500)["events"]
    if action == "export":
        return export(clients, history, params, now)
    if action == "sessions":
        mac = address(params.get("mac"))
        current = next((r for r in clients if r.get("mac") == mac and r.get("online")), None)
        current = detail(current, now, c) if current else None
        if current is not None:
            current["mobility"] = mobility_guard(history, mac, now)
        return dict(ok=True, now=now, current=current,
                    disconnect=c.disconnects.latest(mac, current.get("session") if current else None),
                    events=timeline(history, mac))
    raise ValueError(INVALID)


def rest(app, method, suffix, data, query):
    parts = suffix.split("/")
    if suffix == "diagnostics" and method == "POST":
        return dispatch(app, data.get("action"), data.get("payload", {}))
    if suffix == "clients/measurements" and method == "POST":
        return app.controller.operations.request("station_reading", data)
    if suffix == "clients/export" and method == "GET":
        opts = {k: v[0] for k, v in query.items() if v}
        if "masked" in opts:
            require(opts["masked"] in ("0", "1"), INVALID)
            opts["masked"] = opts["masked"] == "1"
        for k in ("from", "to"):
            if k in opts:
                require(opts[k].isdecimal() and len(opts[k]) <= 12, INVALID)
                opts[k] = int(opts[k])
        return dispatch(app, "export", opts)
    if len(parts) == 3 and parts[0] == "clients":
        if parts[2] == "sessions" and method == "GET":
            return dispatch(app, "sessions", dict(mac=parts[1]))
        if parts[2] == "disconnect" and method == "POST":
            mac = address(parts[1])
            require(address(data.get("mac", mac)) == mac and not data.keys() - {"mac", "ap", "session"}, INVALID)
            return app.controller.disconnects.request(mac, data.get("ap"), data.get("session"))
    return None
