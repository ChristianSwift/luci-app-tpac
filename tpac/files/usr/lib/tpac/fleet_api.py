"""REST aliases and a fixed, ACL-separated rpcd bridge for the fleet API."""
from __future__ import annotations

import copy
import uuid

from . import audit, fleet, floorplans, jobs, planning
from .fleet import require

CONFLICTS = (planning.STALE, jobs.EXPIRED, jobs.NOT_RUNNING, jobs.KEY_REUSED, jobs.BUSY,
             floorplans.CHANGED, floorplans.STALE, floorplans.MISSING)
READS = ("status", "measurements", "history", "job")
KINDS = ("groups", "templates", "schedules", "overrides", "defaults")


def dispatch(ops, method, suffix, data, query):
    parts = suffix.split("/")
    kind = parts[0]
    if kind == "floorplans":
        if len(parts) == 1 and method == "GET":
            return ops.request("floorplans")
        if len(parts) == 2:
            key = parts[1]
            if method == "GET":
                return ops.request("floorplan_read", dict(id=key))
            if method in ("PUT", "DELETE"):
                fleet.fields(data, ("revision", "value") if method == "PUT" else ("revision",))
                return ops.request("floorplan_update", dict(data, id=key, remove=method == "DELETE"))
        if len(parts) == 3 and parts[1] == "luci" and method == "POST":
            if parts[2] in ("read", "preview", "update"):
                # rpcd appends session metadata to calls made through LuCI.
                # Never send it to the planner, audit log or stored project.
                payload = {k: v for k, v in data.items() if k != "ubus_rpc_session"}
                return ops.request("floorplan_" + parts[2], payload, audit.origin(data) if parts[2] == "update" else "luci")
    if suffix == "operations":
        if method == "GET":
            return ops.request("status")
        if method == "POST":
            action, payload = data.get("action"), data.get("payload", {})
            require(isinstance(payload, dict) and isinstance(action, str) and not action.startswith("floorplan"))
            source = audit.origin(data) if action in ("save", "start", "pause", "confirm", "continue", "cancel",
                                                     "acknowledge", "unpair_probes", "ap_maintenance") else "luci"
            return ops.request(action, payload, source)
    if suffix == "radio/measurements" and method == "POST":
        return ops.request("ingest", data)
    if suffix in ("radio/measurements", "radio/capabilities", "optimization/history") and method == "GET":
        return ops.request("history" if suffix == "optimization/history" else "measurements")
    post = {"plans/preview": "preview", "plans/save": "save", "jobs": "start",
            "optimization/preview": "optimize", "optimization/pause": "pause",
            "templates/copy": "copy", "schedules/preview": "timer", "adopt/preview": "enrollment"}
    if method == "POST" and suffix in post:
        return ops.request(post[suffix], data)
    if kind == "jobs":
        if method == "GET":
            if len(parts) == 1:
                return dict(jobs=ops.request("status")["jobs"])
            if len(parts) == 2:
                return ops.request("job", dict(job=parts[1]))
        if len(parts) == 3 and method == "POST" and parts[2] in (
                "continue", "confirm", "cancel", "retry", "rollback", "acknowledge"):
            return ops.request(parts[2], dict(data, job=parts[1]))
    if kind in KINDS and len(parts) <= 2:
        with ops.c._lock:
            table = ops.cfg[kind]
            key = parts[1] if len(parts) == 2 else None
            if method == "GET":
                require(key is None or key in table, fleet.MISSING)
                return dict(revision=ops.rev, items=copy.deepcopy(table if key is None else table[key]))
            if method == "POST" and not key:
                key = data.get("id", uuid.uuid4().hex)
                require(isinstance(key, str) and key not in table, planning.STALE)
            elif method == "DELETE":
                require(key in table, fleet.MISSING)
            elif method != "PUT" or not key:
                return None
            change = dict(kind=kind, id=key, remove=method == "DELETE", value=data.get("value"),
                          move=data.get("move", False), detach=data.get("detach", False))
            preview = ops.request("preview", dict(revision=data.get("revision"), changes=[change]))
            preview["resource_id"] = key
            return preview
    if parts[:2] == ["radio", "policies"] and len(parts) == 3:
        key = parts[2]
        with ops.c._lock:
            require(key in ops.c._adopted, fleet.MISSING)
            layer = copy.deepcopy(ops.cfg["overrides"].get(key, {}))
            if method == "GET":
                effective = planning.policy_map(ops.cfg, ops.devices())
                return dict(revision=ops.rev, policies=layer.get("policies", {}),
                            effective={str(n): effective.get((key, n), {}) for n in (1, 2)})
            if method == "PUT":
                layer["policies"] = data.get("policies")
                return ops.request("preview", dict(revision=data.get("revision"), targets=[key],
                    changes=[dict(kind="overrides", id=key, value=layer)]))
    return None
