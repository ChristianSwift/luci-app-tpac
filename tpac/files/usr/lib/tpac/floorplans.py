"""Storage boundary for opt-in, versioned planning summaries.

A drawing, receiver name, browser project, or a virtual AP never belongs in the
controller. This module has no AP writer. Interactive advice is recomputed under
the normal operations lock before a separate trial can start.
"""
from __future__ import annotations

import copy
import json
import time
from pathlib import Path

from . import fleet, planning, tuning
from .fleet import require

INVALID = "Invalid wireless plan"
CHANGED = "Wireless plan changed. Reload it before continuing"
MISSING = "Unknown wireless plan"
STALE = "AP settings changed. Refresh the wireless plan"
UNAVAILABLE = "Wireless planning extension is unavailable"
MAX_RECORD = 48 * 1024
MAX_TOTAL = 192 * 1024
MENU = Path("/usr/share/luci/menu.d/luci-app-tpac-floorplan.json")


def installed():
    return MENU.is_file()


def numeric(v, low, high, integer=False):
    require(type(v) in ((int,) if integer else (float, int)) and low <= v <= high, INVALID)
    return v


def items(value, low, high):
    require(isinstance(value, list) and low <= len(value) <= high, INVALID)
    return value


def size(value):
    try:
        return len(json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode())
    except (ValueError, RecursionError) as exc:
        raise ValueError(INVALID) from exc


def fields(obj, keys):
    require(isinstance(obj, dict) and not obj.keys() - set(keys), INVALID)


def check_geometry(floors, ids):
    placed = set()
    for f in items(floors, 1, 16):
        fields(f, ("width", "depth", "height", "scale", "slab", "anchors", "walls",
                   "zones", "aps", "environment"))
        width = numeric(f.get("width"), .15, 5000)
        depth = numeric(f.get("depth"), .15, 5000)
        height = numeric(f.get("height"), .3, 60)
        numeric(f.get("scale"), 1e-7, 50000)
        numeric(f.get("environment"), 0, 3, True)

        def point(x, y):
            numeric(x, 0, width)
            numeric(y, 0, depth)

        for value in items(f.get("slab"), 2, 2):
            numeric(value, 0, 80)
        for pair in items(f.get("anchors"), 0, 2):
            point(*items(pair, 2, 2))
        for line in items(f.get("walls"), 0, 2000):
            x, y, u, v, material, lo, hi = items(line, 7, 7)
            point(x, y)
            point(u, v)
            numeric(material, 0, 12, True)
            for loss in (lo, hi):
                numeric(loss, 0, 80)
        for zone in items(f.get("zones"), 0, 128):
            kind, x, y, u, v = items(zone, 5, 5)
            require(kind in ("room", "target", "exclude", "block", "void"), INVALID)
            point(x, y)
            point(u, v)
            require(x < u and y < v, INVALID)
        for ap in items(f.get("aps"), 0, 32):
            key, x, y, z, mount, yaw = items(ap, 6, 6)
            require(isinstance(key, str) and key in ids and key not in placed, INVALID)
            placed.add(key)
            point(x, y)
            numeric(z, 0, height)
            require(mount in ("ceiling", "wall"), INVALID)
            numeric(yaw, 0, 360)
    require(placed == ids, INVALID)


def radios(devices):
    return {(key, r["radio_id"]): r["desired"] for key, d in devices.items()
            for r in d.get("radio_status", []) if r.get("desired")}


def validate(payload, devices):
    # On restart, allow an old plan to be opened even if its APs are offline,
    # have changed channels, or have been forgotten. Recheck before every use.
    fields(payload, ("schema", "name", "matrix", "geometry", "calibration", "scheduled"))
    numeric(payload.get("schema"), 1, 1, True)
    require(type(payload.get("scheduled")) is bool, INVALID)
    fleet.label(payload.get("name"), 80)
    require(size(payload) <= MAX_RECORD, "Wireless plan too large. Send only the matrix")
    current = radios(devices) if devices is not None else None
    pairs = {}
    for row in items(payload.get("matrix"), 1, 64):
        fields(row, ("identity", "number", "power", "channel", "width", "minimum", "neighbors",
                     "points", "edge", "priority"))
        key = row.get("identity")
        n = numeric(row.get("number"), 1, 2, True)
        require(isinstance(key, str) and 0 < len(key) <= 128 and (key, n) not in pairs, INVALID)
        for k in ("power", "channel", "width"):
            numeric(row.get(k), 1, 196, True)
        if current is not None:
            actual = current.get((key, n))
            require(actual and actual.get("enabled") and all(
                actual[k] == row[k] for k in ("power", "channel", "width")), STALE)
        numeric(row.get("minimum"), -120, -10)
        points = numeric(row.get("points"), 0, 100000, True)
        if points:
            numeric(row.get("edge"), -130, -1)
        else:
            require(row.get("edge") is None, INVALID)
        require(type(row.get("priority")) is bool, INVALID)
        pairs[key, n] = row
    for (key, n), row in pairs.items():
        seen = set()
        for peer in items(row.get("neighbors"), 0, 31):
            fields(peer, ("identity", "rssi"))
            name = peer.get("identity")
            require(isinstance(name, str) and name != key and name not in seen and (name, n) in pairs, INVALID)
            seen.add(name)
            numeric(peer.get("rssi"), -130, -1)
    identities = {key for key, _ in pairs}
    require(len(identities) <= 32, INVALID)
    for value in items(payload.get("calibration"), 2, 2):
        fields(value, ("points", "offset", "exponent"))
        numeric(value.get("points"), 0, 8192, True)
        numeric(value.get("offset"), -30, 30)
        if value.get("exponent") is not None:
            numeric(value["exponent"], 1, 6)
    if "geometry" in payload:
        check_geometry(payload["geometry"], identities)


def verify_storage(records, seq):
    numeric(seq, 0, 2**40, True)
    require(isinstance(records, dict) and len(records) <= 8 and size(records) <= MAX_TOTAL, INVALID)
    scheduled = 0
    for key, item in records.items():
        require(isinstance(item, dict) and item.get("id") == fleet.identifier(key), INVALID)
        numeric(item.get("revision"), 1, seq, True)
        numeric(item.get("updated"), 0, 2**48, True)
        validate({k: v for k, v in item.items() if k not in ("id", "revision", "updated")}, None)
        scheduled += item["scheduled"]
    require(scheduled <= 1, INVALID)


def summary(record):
    return dict(id=record["id"], name=record["name"], revision=record["revision"], updated=record["updated"],
                scheduled=record["scheduled"], geometry="geometry" in record,
                members=sorted({r["identity"] for r in record["matrix"]}))


def listing(ops):
    return [summary(v) for _, v in sorted(ops.state["floorplans"].items())]


def inventory(ops):
    devices = []
    db = ops.devices()
    for key, d in db.items():
        rows = []
        for status in d.get("radio_status", []):
            if not status.get("desired") or status["radio_id"] not in (1, 2):
                continue
            observed = status.get("observed") or {}
            rows.append(dict(number=status["radio_id"], observed_at=status.get("observed_at"),
                             candidates=tuning.candidate_pool(status),
                             observed={k: observed[k] for k in ("power", "channel") if k in observed},
                             **{k: status["desired"][k] for k in ("enabled", "power", "channel", "width")}))
        devices.append(dict(identity=key, name=d.get("alias") or d.get("model") or key,
                            model=d.get("model"), connected=bool(d.get("connected")), radios=rows))
    return dict(ok=True, schema=1, revision=ops.rev, devices=devices, projects=listing(ops),
                max_bytes=MAX_RECORD, active=installed() and not ops.map_error and not ops._error,
                storage_error=bool(ops.map_error or ops._error))


def read(ops, data, checked=False):
    key = fleet.identifier(data.get("id"))
    record = ops.state["floorplans"].get(key)
    require(record, MISSING)
    if checked:
        require(type(data.get("revision")) is int and record["revision"] == data["revision"], CHANGED)
    return record


def update(ops, data, source):
    require(not ops.map_error, "Wireless plan storage needs repair")
    fields(data, ("id", "revision", "value", "remove"))
    key = fleet.identifier(data.get("id"))
    old = ops.state["floorplans"]
    revision = numeric(data.get("revision"), 0, 2**40, True)
    require(revision == old.get(key, {}).get("revision", 0), CHANGED)
    require(not ops.queue.active(), "Finish the active task before editing wireless plans")
    candidate = copy.deepcopy(old)
    seq = ops.state["floorplan_seq"] + 1
    remove = data.get("remove", False)
    require(type(remove) is bool, INVALID)
    if remove:
        require(key in old and data.get("value") in (None, {}), MISSING)
        del candidate[key]
    else:
        value = data.get("value")
        validate(value, ops.devices())
        if value["scheduled"]:
            require(installed(), UNAVAILABLE)
            for other in candidate.values():
                require(other["id"] == key or not other["scheduled"], "Another wireless plan is scheduled")
        candidate[key] = dict(copy.deepcopy(value), id=key, revision=seq, updated=int(time.time()))
        require(len(candidate) <= 8 and size(candidate) <= MAX_TOTAL, "Wireless plan storage is full")
    ops._save_control("floorplan_delete" if remove else "floorplan_sync", source,
                      details=dict(resources=["floorplans/" + key]), floorplans=candidate, floorplan_seq=seq)
    ops.generation += 1
    ops.windows.clear()
    ops.due.clear()
    return dict(ok=True, projects=listing(ops), revision=0 if remove else seq)


def predictions(ops, data, devices):
    record = read(ops, data, checked=True)
    require(installed(), UNAVAILABLE)
    current = radios(devices)
    for row in record["matrix"]:
        actual = current.get((row["identity"], row["number"]))
        require(actual and actual.get("enabled") and all(actual[k] == row[k]
                for k in ("power", "channel", "width")), STALE)
    return {(r["identity"], r["number"]): r for r in record["matrix"]}


def advice(ops, data):
    """The map reader cannot mint a start token or request unrelated changes."""
    fields(data, ("id", "revision"))
    record = read(ops, data, checked=True)
    targets = sorted({r["identity"] for r in record["matrix"]})
    plan = ops.preview(dict(revision=ops.rev, targets=targets, floorplan=data), "optimize", retain=False)
    return dict(ok=True, expires=plan["expires"], floorplan=data, rows=[
        dict(identity=r["identity"], state=r["state"], suggestions=[
            {k: s[k] for k in ("number", "reasons", "proposal", "current", "evidence", "deferred") if k in s}
            for s in r.get("suggestions", [])]) for r in plan["rows"]])
