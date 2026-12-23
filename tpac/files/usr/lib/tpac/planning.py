"""Resolve intent against a particular AP, without side effects."""
from __future__ import annotations

import copy
import hashlib
import json

from . import fleet, radio, wifi_profile as wp
from .fleet import require
from .radio_manager import BUSY, UNSUPPORTED

UNAVAILABLE = "Waiting for current AP radio reports"
PROTECTED = "LED is controlled by an existing timer or radio link"
LED_UNKNOWN = "Current LED state is unknown"
STALE = "Configuration changed, preview again"


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"),
                                    default=vars).encode()).hexdigest()


def profiles(c, key):
    return list(c._device_profile.get(key) or [wp.DEFAULT_PROFILE])


def led_state(c, key):
    return {"on": True, "off": False}.get(c._led.get(key))


def current(c, key):
    return dict(profiles=profiles(c, key), radios={str(n): cfg for n, cfg in c.radios.config(key).items()},
                led=led_state(c, key))


def stamp(c, key):
    # The digest remains private. It detects edits to secrets too, including
    # edits that leave the visible SSID and the AP's profile list unchanged.
    d = c._devices.get(key, {})
    return digest([key in c._adopted, [d.get(k) for k in ("model", "firmware", "hardware", "max_radios", "channels")],
                   c._device_country.get(key), c._policies.get(key), c._led_desired.get(key),
                   sorted(c._auto_bind), current(c, key), c._device_networks.get(key),
                   c.radios.slot_limits(key),
                   [c.radios._options(key, n) for n in radio.BASE] if c.radios.supported(key) else None])


def profile_stamp(c):
    return digest({p["name"]: c.profiles.get(p["name"]) for p in c.profiles.list()})


def wlans(networks):
    return [dict(slot=k, number=wp.SLOT_BY_NAME[k].radio_id, ssid=n.ssid, vlan=n.vlan)
            for k, n in sorted(networks.items()) if n.enabled]


def actual_value(state, path):
    if path.startswith("profile/"):
        return path[8:] in state["profiles"]
    if path == "led":
        return state["led"]
    _, band, name = path.split("/")
    return state["radios"][band][name]


def policy_map(cfg, devices):
    result = {}
    for key, device in devices.items():
        try:
            values, _ = fleet.resolved(cfg, key, device)
        except ValueError:
            continue
        for rid in radio.BASE:
            prefix = "policy/%d/" % rid
            result[key, rid] = {p[len(prefix):]: v for p, v in values.items() if p.startswith(prefix)}
    return result


def identify(c, key, before, cfg, device):
    return dict(identity=key, name=device.get("alias") or device.get("model") or key,
                previous_group=fleet.member_of(before, key), group=fleet.member_of(cfg, key),
                profiles=profiles(c, key),
                clients=len(device.get("stations", [])), unlisted_clients=sum(device.get("unlisted_clients", {}).values()),
                slot_limits=c.radios.slot_limits(key), ssids=wlans(c._networks_for_identity(key)),
                steps=[], effective={}, sources={}, state="unchanged")


def resolve(c, key, cfg, device, tracked, out, suggestions=None, restore=None):
    state = current(c, key)
    values, sources = fleet.resolved(cfg, key, device)
    retained = {}
    out.update(sources=sources, effective=values)
    patch = {"1": {}, "2": {}}
    names = list(state["profiles"])
    if suggestions is not None:
        # Optimization never also deploys unrelated saved group edits.
        values, sources = {}, {}
        out.update(suggestions=suggestions, sources=sources, effective=values)
        for result in suggestions:
            if result.get("deferred"):
                continue
            for name, value in result["patch"].items():
                path = "radio/%s/%s" % (result["number"], name)
                values[path], sources[path] = value, "ac"
        retained = copy.deepcopy(tracked)
    if restore is not None:
        values, sources = {}, {}
        out.update(sources=sources, effective=values)
        for step in restore["steps"]:
            if step["kind"] == "profiles":
                names = list(step["before"])
            elif step["kind"] == "led":
                values["led"] = step["before"]
            else:
                for name, pair in step["diff"].items():
                    values["radio/%d/%s" % (step["number"], name)] = pair[0]
        sources.update({p: "rollback" for p in values})
        retained = copy.deepcopy(restore["prior"])
    regular = suggestions is None and restore is None
    for path in sorted(set(values) | (set(tracked) if regular else set())):
        if path.startswith("policy/"):
            continue
        old = actual_value(state, path)
        previous = tracked.get(path)
        baseline = previous["base"] if previous and previous["value"] == old else old
        if regular and path.startswith("radio/") and previous and previous.get("auto"):
            _, band, field = path.split("/")
            automatic = values.get("policy/" + band + "/" + field) == "auto"
            if field == "width":
                automatic = (values.get("policy/" + band + "/channel") == "auto"
                             and values.get("policy/" + band + "/allow_width") is True)
            if automatic and old == previous["value"]:
                # A policy can be more specific than the inherited manual
                # fallback. Keep the accepted AC value until that policy ends.
                retained[path] = previous
                sources[path], values[path] = "ac", old
                continue
        if path not in values:
            if previous["value"] != old:
                continue  # A later direct edit superseded the managed value.
            target = baseline
            sources[path] = "original"
        else:
            target = values[path]
            if target == "default":
                _, band, field = path.split("/")
                target = radio.defaults(int(band))[field]
            if (regular and sources[path] != "ap" and previous and previous["value"] != old):
                sources[path], target = "manual", old
            if restore is None:
                retained[path] = dict(base=baseline, value=target, auto=suggestions is not None)
        values[path] = target
        if path == "led":
            require(old is not None, LED_UNKNOWN)
            if old != target:
                policy = device.get("led_policy", {}).get("settings", {})
                require(not policy.get("timer") and not policy.get("sync"), PROTECTED)
                out["steps"].append(dict(kind="led", before=old, after=target))
        elif path.startswith("profile/"):
            name = path[8:]
            if not target:
                require(name not in c._auto_bind, fleet.AUTO)
                names = [n for n in names if n != name]
            elif name not in names:
                names.append(name)
        else:
            _, rid, field = path.split("/")
            patch[rid][field] = target
    out["next_profiles"] = names
    if not device.get("connected") or not c.radios._link(key):
        out["state"] = "offline"
        return tracked
    if names != state["profiles"]:
        require(not c._auto_bind.difference(names), fleet.AUTO)
        require(c._apply(key, names, c._device_country.get(key), validate_only=True),
                "Unknown or protected wireless profile")
        after = c._merge_profiles(names, identity=key)
        out["next_ssids"] = wlans(after)
        out["steps"].insert(0, dict(kind="profiles", before=state["profiles"], after=names))
    radios = []
    for rid, changes in patch.items():
        n = int(rid)
        if not changes:
            continue
        require(c.radios.supported(key), UNSUPPORTED)
        old = state["radios"][rid]
        if "enabled" in changes and all(v == old[k] for k, v in changes.items() if k != "enabled"):
            changes = {"enabled": changes["enabled"]}
        _, _, _, diff = c.radios._plan(key, dict(number=n, patch=changes))
        if not diff:
            continue
        for field, pair in diff.items():
            path = "radio/%s/%s" % (rid, field)
            if path not in values:
                sources[path] = "linked"
                values[path] = pair[1]
                if restore is None:
                    retained[path] = dict(base=tracked.get(path, {}).get("base", pair[0]), value=pair[1])
        require(any(r["radio_id"] == n and r.get("can_apply") for r in device["radio_status"]), UNAVAILABLE)
        radios.append(dict(kind="radio", number=n, patch=changes, diff=diff))
    if radios:
        require(any(patch[r].get("enabled", state["radios"][r]["enabled"]) for r in patch),
                "Keep one radio enabled and change radio state separately")
        require(not (names != state["profiles"] and any("enabled" in r["diff"] for r in radios)),
                "Change wireless bindings and radio state separately")
        out["steps"].extend(sorted(radios, key=lambda r: not r["patch"].get("enabled", True)))
    if out["steps"]:
        require(c.radios.supported(key), UNSUPPORTED)
        require(key not in c._joining and key not in c.radios.active and key not in c._links
                and key not in c._port_pending and device.get("apply_status") == "confirmed"
                and c._upgrades.get(key, {}).get("phase") not in ("uploading", "installing"), BUSY)
        out["state"] = "ready"
    return retained


def row(c, key, before, cfg, device, tracked, suggestions=None, restore=None):
    public = identify(c, key, before, cfg, device)
    try:
        retained = resolve(c, key, cfg, device, tracked, public, suggestions, restore)
    except ValueError as exc:
        state = "unsupported" if str(exc) == UNSUPPORTED else "conflict"
        public.update(state=state if device.get("connected") else "offline", reason=str(exc), steps=[])
        retained = tracked
    return public, dict(stamp=stamp(c, key), retained=retained, prior=tracked,
                        previous_led=c._led_desired.get(key),
                        restore_led=restore.get("previous_led") if restore else None)
