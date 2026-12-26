"""Versioned fleet intent. No I/O or AP commands in this module."""
from __future__ import annotations

import copy
from datetime import datetime, timedelta
import re

from . import radio
from .wifi_profile import DEFAULT_PROFILE

INVALID = "Invalid fleet settings"
LIMIT = "Too many fleet entries"
CONFLICT = "Conflicting model templates"
AUTO = "Turn off automatic assignment first"
MISSING = "Unknown group or access point"
OVERLAP = "LED schedules overlap"
ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}")
RESERVED = ("constructor", "prototype", "__proto__")
BUCKETS = ("groups", "templates", "overrides", "schedules", "defaults")
MAX_ITEMS = 64


def require(test, message=INVALID):
    if not test:
        raise ValueError(message)


def fields(obj, keys):
    require(isinstance(obj, dict) and not obj.keys() - set(keys))


def label(value, length=48):
    require(isinstance(value, str) and 0 < len(value) <= length and value.isprintable()
            and value.strip() == value and value not in RESERVED)
    return value


def identifier(value):
    require(isinstance(value, str) and ID.fullmatch(value) and value not in RESERVED)
    return value


def selection(values, allowed=None, limit=MAX_ITEMS):
    require(isinstance(values, list) and all(isinstance(v, str) for v in values)
            and len(set(values)) == len(values))
    require(len(values) <= limit, LIMIT)
    if allowed is not None:
        require(set(values) <= set(allowed), MISSING)
    return values


def blank():
    return {k: {} for k in BUCKETS}


def member_of(config, key):
    return next((gid for gid, row in config["groups"].items() if key in row["members"]), None)


def validate_layer(layer, profiles):
    fields(layer, ("led", "radios", "profiles", "policies"))
    if "led" in layer:
        require(type(layer["led"]) is bool)
    for bucket in ("radios", "policies"):
        fields(layer.get(bucket, {}), ("1", "2"))
    for band, patch in layer.get("radios", {}).items():
        require(isinstance(patch, dict))
        radio.validate(int(band), {k: v for k, v in patch.items() if v != "default"}, writable=True)
        require(set(patch) <= set(radio.defaults(int(band))))
    for band, policy in layer.get("policies", {}).items():
        fields(policy, ("channel", "power", "channels", "powers", "frozen", "allow_width", "interval", "maintenance", "unattended"))
        for key in ("channel", "power"):
            require(policy.get(key, "manual") in ("auto", "manual"))
            options = policy.get(key + "s", [])
            require(isinstance(options, list) and len(options) <= 32)
            for value in options:
                radio.validate(int(band), {key: value}, writable=True)
            require(len(set(options)) == len(options))
        for key in ("frozen", "allow_width", "unattended"):
            require(type(policy.get(key, False)) is bool)
        interval = policy.get("interval", 0)
        require(type(interval) is int and interval in (0, 15, 30, 60, 180, 360, 720, 1440))
        if "maintenance" in policy:
            window = policy["maintenance"]
            fields(window, ("start", "stop", "days"))
            days = window.get("days")
            require(isinstance(days, list) and days and all(type(d) is int and 0 <= d <= 6 for d in days)
                    and len(set(days)) == len(days))
            require(minute(window.get("start")) != minute(window.get("stop")))
    bindings = layer.get("profiles", {})
    require(isinstance(bindings, dict) and len(bindings) <= MAX_ITEMS)
    for name, value in bindings.items():
        require(name != DEFAULT_PROFILE and name in profiles and type(value) is bool,
                "Unknown or protected wireless profile")


def minute(text):
    require(isinstance(text, str) and re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", text))
    return int(text[:2]) * 60 + int(text[3:])


def times(row):
    """Half-open local weekly intervals. Monday is day zero."""
    start, stop = minute(row["start"]), minute(row["stop"])
    duration = (stop - start) % 1440
    require(duration > 0)
    for day in row["days"]:
        at = 1440 * day + start
        yield at, at + duration


def active(row, now):
    pos = now.weekday() * 1440 + now.hour * 60 + now.minute
    return row.get("enabled", False) and any(a <= pos < b or a <= pos+10080 < b for a, b in times(row))


def next_change(row, now):
    if not row.get("enabled"):
        return None
    week = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=now.weekday())
    return int(min(dt for a, b in times(row) for off in (-10080, 0, 10080)
                   for boundary in (a, b) if (dt := week + timedelta(minutes=boundary+off)) > now).timestamp())


def check_schedules(config, adopted):
    seen = {}
    for item in config["schedules"].values():
        fields(item, ("name", "group", "ap", "start", "stop", "days", "on", "enabled"))
        label(item.get("name"))
        require(("ap" in item) != ("group" in item))
        scope = "ap" if "ap" in item else "group"
        target = item[scope]
        require(isinstance(target, str) and target in (adopted if scope == "ap" else config["groups"]), MISSING)
        require(type(item.get("on")) is bool and type(item.setdefault("enabled", False)) is bool)
        days = item.get("days")
        require(isinstance(days, list) and days and all(type(d) is int and 0 <= d <= 6 for d in days)
                and len(days) == len(set(days)))
        minute(item.get("start"))
        minute(item.get("stop"))
        for start, stop in times(item):
            if not item["enabled"]:
                continue
            windows = seen.setdefault((scope, target), [])
            for a, b, on in windows:
                require(on == item["on"] or not any(start < b+d and stop > a+d for d in (-10080, 0, 10080)), OVERLAP)
            windows.append((start, stop, item["on"]))


def validate(config, adopted, profiles):
    fields(config, BUCKETS)
    for bucket in BUCKETS:
        table = config.get(bucket)
        require(isinstance(table, dict) and len(table) <= (512 if bucket == "overrides" else MAX_ITEMS), LIMIT)
        names, members = set(), set()
        for key, item in table.items():
            if bucket == "overrides":
                require(key in adopted, MISSING)
            else:
                identifier(key)
            if bucket == "schedules":
                continue
            if bucket in ("defaults", "overrides"):
                require(bucket != "defaults" or key == "global")
                validate_layer(item, profiles)
                continue
            group = bucket == "groups"
            fields(item, ("name", "settings", "members", "auto_model", "bind_on_adopt", "led_on_adopt") if group else
                   ("name", "settings", "model", "firmware"))
            name = label(item.get("name")).casefold()
            require(name not in names, "Duplicate group or template name")
            names.add(name)
            if group:
                require(all(type(item.get(flag, False)) is bool for flag in ("bind_on_adopt", "led_on_adopt")))
                new = set(selection(item.setdefault("members", []), adopted, 512))
                require(not members.intersection(new), "An access point may belong to only one group")
                members.update(new)
                if item.get("auto_model") is not None:
                    label(item["auto_model"], 96)
            else:
                label(item.get("model"), 96)
                if "firmware" in item:
                    label(item["firmware"], 128)
            validate_layer(item.setdefault("settings", {}), profiles)
    check_schedules(config, adopted)
    return config


def edit(current, changes, adopted, profiles):
    """Apply a single versioned changeset to a private candidate."""
    require(isinstance(changes, list) and len(changes) <= 128)
    cfg = copy.deepcopy(current)
    for change in changes:
        fields(change, ("kind", "id", "value", "move", "remove", "detach"))
        kind, key = change.get("kind"), change.get("id")
        require(kind in BUCKETS and isinstance(key, str))
        table = cfg[kind]
        if kind != "overrides":
            identifier(key)
        else:
            require(key in adopted, MISSING)
        if change.get("remove") is True:
            require(key in table)
            if kind == "groups":
                require(not table[key]["members"] or change.get("detach") is True,
                        "Move or detach group members first")
                require(not any(s.get("group") == key for s in cfg["schedules"].values()),
                        "Remove linked schedules first")
            del table[key]
            continue
        item = copy.deepcopy(change.get("value"))
        require(isinstance(item, dict))
        if kind == "groups" and change.get("move") is True:
            moving = selection(item.get("members"), adopted, 512)
            for group in table.values():
                group["members"] = [m for m in group.get("members", []) if m not in moving]
        table[key] = item
    return validate(cfg, adopted, profiles)


def layers(cfg, key, device):
    yield "global", cfg["defaults"].get("global", {})
    matches = [(tid, item) for tid, item in cfg["templates"].items()
               if item["model"] == device.get("model") and
               (not item.get("firmware") or item["firmware"] == device.get("firmware"))]
    precise = [(tid, t) for tid, t in matches if t.get("firmware")]
    matches = precise or matches
    require(len(matches) <= 1, CONFLICT)
    for tid, item in matches:
        yield "template/" + tid, item["settings"]
    gid = member_of(cfg, key)
    if gid:
        yield "group/" + gid, cfg["groups"][gid]["settings"]
    yield "ap", cfg["overrides"].get(key, {})


def resolved(cfg, key, device):
    """Flat paths make clearing one field independent of its siblings."""
    values, sources = {}, {}
    for source, layer in layers(cfg, key, device):
        def add(path, value):
            values[path] = value
            sources[path] = source
        if "led" in layer:
            add("led", layer["led"])
        for name, value in layer.get("profiles", {}).items():
            add("profile/" + name, value)
        for rid, patch in layer.get("policies", {}).items():
            for field, value in patch.items():
                add("policy/" + rid + "/" + field, value)
        for rid, patch in layer.get("radios", {}).items():
            for field, value in patch.items():
                add("radio/" + rid + "/" + field, value)
                # A more specific fixed value always locks an inherited automatic policy.
                if field in ("channel", "power") and field not in layer.get("policies", {}).get(rid, {}):
                    add("policy/" + rid + "/" + field, "manual")
    return values, sources


def scheduled(cfg, key, now):
    group = member_of(cfg, key)
    winners = [(1 if r.get("ap") else 0, sid, r["on"]) for sid, r in cfg["schedules"].items()
               if (r.get("ap") == key or group and r.get("group") == group) and active(r, now)]
    if not winners:
        return None
    individual, sid, on = max(winners)
    if not individual and "led" in cfg["overrides"].get(key, {}):
        return None
    return sid, on
