"""ISAPI V1 HTTP JSON control plane for OpenWrt TPAC."""
from __future__ import annotations

import json
import logging
import re
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from . import audit, event_history, firmware, product, fleet_api, diagnostics
from . import firmware_http
from . import wifi_profile as wp
from .client_names import ClientNameStore
from .identification import Identification, device_key
from .controller import Controller
from .ssid_status import access_points_for_ssid, clients_for_ssid, wlans_by_ssid

LOG = logging.getLogger("tpac.isapi")
PREFIX = "/ISAPI/TPAC/V1"
LATEST_TTL = 6 * 3600
HEX_RE = re.compile(r"^[0-9a-fA-F]+$")


def dashboard_tile(devices, profiles=()):
    """Only aggregate data is visible to the read-only dashboard ACL."""
    adopted = [d for d in devices if d.get("status") == "adopted"]
    online = [d for d in adopted if d.get("connected")]
    offline = len(adopted) - len(online)
    pending = len(devices) - len(adopted)
    clients = {}
    for device in online:
        for station in device.get("stations") or []:
            mac = (station.get("mac") or "").lower()
            if not mac or clients.get(mac):
                continue
            slot = wp.SLOT_BY_NAME.get(station.get("slot"))
            radio = slot.radio_id if slot else station.get("radio")
            clients[mac] = radio if radio in (1, 2) else None
    total = len(clients)
    enabled = sum(any(w.get("enabled", True) for w in (p.get("wlans") or {}).values())
                  for p in profiles)
    confirmed = sum(d.get("apply_status") == "confirmed" for d in online)
    statuses = {d.get(key) for d in online for key in ("apply_status", "port_vlan_status")}
    failed = bool(statuses & {"failed", "timed_out"})
    updating = "pending" in statuses
    state = "err" if failed or (offline and not online) else "warn" if offline or pending or updating else "ok"

    def metric(label, count, total=0, **extra):
        item = {"label": label, "value": count, **extra}
        if total:
            item["max"] = total
        return item

    tile = {
        "v": 1, "title": "Wireless controller", "icon": "wifi", "state": state,
        "page": "admin/services/tpac/overview", "every": 10,
        "items": [
            metric("Online APs", len(online), len(adopted)),
            metric("Offline APs", offline, level="warn" if offline else "off"),
            metric("Pending adoption", pending, level="warn" if pending else "off"),
            metric("Wireless clients", total, trend=True),
            metric("2.4 GHz clients", list(clients.values()).count(1), total, trend=True),
            metric("5 GHz clients", list(clients.values()).count(2), total, trend=True),
            metric("Enabled profiles", enabled, len(profiles)),
            metric("APs with confirmed Wi-Fi", confirmed, len(online),
                   level="err" if failed else "warn" if updating else "ok"),
        ],
    }
    if failed:
        tile["note"] = "AP settings rejected or timed out"
    elif updating:
        tile["note"] = "Applying AP settings"
    elif offline:
        tile["note"] = "Check offline access points"
    elif any(d.get("unlisted_clients") for d in online):
        tile["note"] = "AP client count pending verification"
    elif None in clients.values():
        tile["note"] = "Some clients have no reported band"
    return tile


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def _header_map(headers) -> dict[str, str]:
    # HTTP header names are case-insensitive.
    return {str(k).lower(): v for k, v in headers.items()}


class IsapiApp:
    def __init__(
        self,
        controller: Controller,
        *,
        state_dir: Path,
        token: str = "",
        dhcp_sync: str = "/usr/libexec/tpac-dhcp-sync",
    ) -> None:
        self.controller = controller
        self.state_dir = Path(state_dir)
        self.token = token or ""
        self.dhcp_sync = dhcp_sync
        self.firmware_dir = self.state_dir / "firmware"
        self.client_names = ClientNameStore(self.state_dir / "tpac_client_names.json")
        self.identification = Identification(controller, self.state_dir, "br-lan")
        if hasattr(controller, "radios"):
            controller.radios.capability_snapshot = self.identification.read
        self._latest_cache: dict[tuple[str, str], tuple[Any, float]] = {}
        self._lock = threading.RLock()
        self._download_lock = threading.Lock()

    def handle(self, method: str, path: str, body: bytes, headers: dict[str, str]) -> tuple[int, dict]:
        headers = {k.lower(): v for k, v in headers.items()}
        if self.token:
            auth = headers.get("authorization", "")
            token_hdr = headers.get("x-tpac-token", "")
            ok = token_hdr == self.token or auth == f"Bearer {self.token}"
            if not ok:
                raise ApiError(401, "unauthorized", "invalid or missing token")

        parsed = urlparse(path)
        route = unquote(parsed.path.rstrip("/") or "/")
        query = parse_qs(parsed.query)
        data = self._json_body(body) if body else {}

        if route.startswith(PREFIX + "/"):
            suffix = route[len(PREFIX)+1:]
            if suffix == "diagnostics" or suffix.startswith("clients/"):
                try:
                    answer = diagnostics.rest(self, method, suffix, data, query)
                except ValueError as exc:
                    conflict = str(exc) in (diagnostics.STALE_CLIENT, diagnostics.UNAVAILABLE, diagnostics.BUSY)
                    raise ApiError(409 if conflict else 400, "conflict" if conflict else "bad_request", str(exc)) from exc
                if answer is not None:
                    return 200, answer
            if (suffix.split("/")[0] in fleet_api.KINDS + ("operations", "plans", "jobs", "optimization", "floorplans")
                    or suffix.startswith("radio/") or suffix == "adopt/preview"):
                try:
                    answer = fleet_api.dispatch(self.controller.operations, method, suffix, data, query)
                except ValueError as exc:
                    conflict = str(exc) in fleet_api.CONFLICTS
                    raise ApiError(409 if conflict else 400, "conflict" if conflict else "bad_request", str(exc)) from exc
                if answer is not None:
                    return 200, answer

        if route == f"{PREFIX}/dashboard" and method == "GET":
            tile = dashboard_tile(self.controller.devices(enrich=False), self.controller.profiles.list())
            if hasattr(self.controller, "operations"):
                with self.controller._lock:
                    if self.controller.operations.attention():
                        tile.update(note="Task needs attention", page="admin/services/tpac/jobs",
                                    state="err" if tile["state"] == "err" else "warn")
            return 200, tile
        if route == f"{PREFIX}/status" and method == "GET":
            return 200, self._status()
        if route == f"{PREFIX}/discovery" and method == "GET":
            return 200, {"devices": [d for d in self.controller.devices() if d.get("status") != "adopted"]}
        if route == f"{PREFIX}/product_photo" and method == "POST":
            return 200, {"png": product.photo(data.get("model"))}
        if route == f"{PREFIX}/aps" and method == "GET":
            devices = self.controller.devices()
            snapshot = self.identification.read()
            payload = {"devices": devices, "vlan_devices": vlan_devices()}
            if hasattr(self.controller, "operations"):
                ops = self.controller.operations
                with self.controller._lock:
                    groups = ops.cfg["groups"]
                    payload["groups"] = {gid: group["name"] for gid, group in groups.items()}
                    membership = {key: gid for gid, group in groups.items() for key in group["members"]}
                    for device in devices:
                        device["group"] = membership.get(device.get("identity"))
                    attention = ops.attention()
                    if attention:
                        payload["task_attention"] = attention
            if snapshot.get("status", {}).get("active"):
                for device in devices:
                    self._capabilities(device, snapshot)
                payload["distribution"] = self._distribution(devices, snapshot)
            return 200, payload
        if route.startswith(f"{PREFIX}/aps/") and method == "GET":
            identity = route[len(f"{PREFIX}/aps/") :].lower()
            device = self._device(identity)
            self._capabilities(device, self.identification.read())
            return 200, {"device": device}
        if route == f"{PREFIX}/ssids" and method == "GET":
            return 200, {"ssids": self._ssids()}
        if route == f"{PREFIX}/clients" and method == "GET":
            scope = query.get("scope", ["legacy"])[0]
            if scope not in ("online", "offline", "all", "legacy"):
                raise ApiError(400, "bad_request", "Invalid client scope")
            snapshot = self.identification.read()
            devices = self.controller.devices()
            result = {"clients": self._clients(snapshot, scope, devices)}
            missing = sum(sum(d.get("unlisted_clients", {}).values()) for d in devices)
            if missing and scope != "offline":
                result["unlisted_clients"] = missing
            if scope != "legacy":
                result["identification_active"] = bool(snapshot.get("status", {}).get("active"))
            return 200, result
        if route == f"{PREFIX}/clients/names" and method == "GET":
            return 200, {"names": self.client_names.list()}
        if route == f"{PREFIX}/clients/names" and method == "PUT":
            mac = str(data.get("mac", "")).lower()
            name = str(data.get("name", ""))
            if not mac:
                raise ApiError(400, "bad_request", "mac is required")
            self.client_names.set(mac, name)
            return 200, {"ok": True, "names": self.client_names.list()}
        if route.startswith(f"{PREFIX}/clients/"):
            parts = route.removeprefix(f"{PREFIX}/clients/").split("/")
            mac = parts[0].lower()
            if not re.fullmatch(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}", mac) or int(mac[:2], 16) & 1 or mac == "00:00:00:00:00:00":
                raise ApiError(400, "bad_request", "Invalid client MAC")
            if len(parts) == 1 and method == "GET":
                snapshot = self.identification.read()
                client = next((c for c in self._clients(snapshot, "all") if c["mac"].lower() == mac), None)
                if not client:
                    raise ApiError(404, "not_found", "Client not found")
                detail = snapshot.get("details", {}).get(mac)
                if detail:
                    client["identification"] = detail
                histories = snapshot.get("history", {})
                events = self.controller.history(500)["events"] if hasattr(self.controller, "history") else []
                now = int(time.time())
                session = diagnostics.detail(client, now, self.controller)
                session["mobility"] = diagnostics.mobility_guard(events, mac, now)
                result = {"client": client, "history": histories.get(mac, []),
                          "diagnostics": session, "timeline": diagnostics.timeline(events, mac)}
                if detail and detail.get("profile"):
                    members = sorted(key for key, row in snapshot["details"].items()
                                     if row.get("profile") == detail["profile"])
                    events = (event for key in members for event in histories.get(key, []))
                    result["profile_macs"] = members
                    result["profile_history"] = sorted(events, key=lambda e: e["timestamp"], reverse=True)[:64]
                return 200, result
            if parts[1:] == ["identity"] and method in ("PUT", "DELETE"):
                return self._identification_write("edit" if method == "PUT" else "reset",
                                                  {"mac": mac, "fields": data.get("fields", data)})
        if route == f"{PREFIX}/identification/status" and method == "GET":
            return 200, self.identification.read().get("status", {"installed": False, "active": False})
        if route.startswith(f"{PREFIX}/identification/"):
            action = route.rsplit("/", 1)[1]
            if route == f"{PREFIX}/identification/{action}" and (
                    (method == "PUT" and action == "settings")
                    or (method == "POST" and action in ("refresh", "clear", "update", "rollback"))):
                return self._identification_write(action, data.get("settings", data) if action == "settings" else data)
        if route == f"{PREFIX}/events" and method == "GET":
            if "history" in query:
                try:
                    limit = int(query["history"][0])
                    if "since" in query or not 1 <= limit <= event_history.LIMIT:
                        raise ValueError
                except ValueError as exc:
                    raise ApiError(400, "bad_request", "Use history=1..500 without since") from exc
                return 200, self._named_events(self.controller.history(limit))
            try:
                since = int((query.get("since") or ["0"])[0])
            except (TypeError, ValueError) as exc:
                raise ApiError(400, "bad_request", "since must be an integer") from exc
            return 200, self._named_events(self.controller.events(since=since))
        if route == f"{PREFIX}/profiles" and method == "GET":
            return 200, {"profiles": self.controller.profile_list()}
        if route == f"{PREFIX}/profiles" and method == "POST":
            return 200, self._save_profile(data)
        if route.startswith(f"{PREFIX}/profiles/") and method == "PUT":
            name = route[len(f"{PREFIX}/profiles/") :]
            data = {**data, "name": name}
            return 200, self._save_profile(data)
        if route.startswith(f"{PREFIX}/profiles/") and method == "DELETE":
            name = route[len(f"{PREFIX}/profiles/") :]
            try:
                ok = self.controller.delete_profile(name)
            except ValueError as exc:
                raise ApiError(400, "bad_request", str(exc)) from exc
            if not ok:
                raise ApiError(404, "not_found", f"profile {name} not found")
            return 200, {"ok": True}
        if route == f"{PREFIX}/profiles/export" and method == "GET":
            return 200, self.controller.export_profiles()
        if route == f"{PREFIX}/profiles/import" and method == "POST":
            payload = data if "format" in data else data.get("data", data)
            if not isinstance(payload, dict):
                raise ApiError(400, "bad_request", "import body must be a JSON object")
            try:
                result = self.controller.import_profiles(payload)
            except ValueError as exc:
                raise ApiError(400, "bad_request", str(exc)) from exc
            return 200, result
        if route == f"{PREFIX}/adopt" and method == "POST":
            identity = str(data.get("identity", "")).lower()
            if not identity.strip():
                raise ApiError(400, "bad_request", "AP identity is required")
            try:
                self.controller.adopt_or_raise(identity, data.get("group") or None, data.get("preview"), audit.origin(data))
            except ValueError as exc:
                raise ApiError(400, "bad_request", str(exc)) from exc
            return 200, {"ok": True, "identity": identity}
        if route == f"{PREFIX}/forget" and method == "POST":
            identity = str(data.get("identity", "")).lower()
            try:
                self.controller.forget_or_raise(identity, audit.origin(data))
            except ValueError as exc:
                raise ApiError(400, "bad_request", str(exc)) from exc
            return 200, {"ok": True, "identity": identity}
        if route == f"{PREFIX}/ap_alias" and method == "POST":
            try:
                alias = self.controller.set_ap_alias(data.get("identity"), data.get("alias"))
            except ValueError as exc:
                raise ApiError(400, "bad_request", str(exc)) from exc
            except OSError as exc:
                raise ApiError(500, "internal", "Could not save AP alias") from exc
            return 200, {"ok": True, "alias": alias}
        if route == f"{PREFIX}/radio" and method == "POST":
            try:
                result = self.controller.radio_action(str(data.get("identity", "")).lower(), data.get("options"))
                return (202 if result.get("phase") in ("applying", "committing", "rolling_back", "cancelling",
                                                        "recovering", "repairing") else 200), result
            except ValueError as exc:
                raise ApiError(400, "bad_request", str(exc)) from exc
            except OSError as exc:
                raise ApiError(500, "internal", "Could not store radio settings") from exc
        if route == f"{PREFIX}/port_vlans" and method == "POST":
            try:
                return 202, self.controller.set_port_vlans(str(data.get("identity", "")).lower(), data.get("vlans"))
            except ValueError as exc:
                raise ApiError(400, "bad_request", str(exc)) from exc
        if route == f"{PREFIX}/profile_options" and method == "POST":
            try:
                push = self.controller.profile_options(data.get("name"), data.get("options"))
                return 200, {"ok": True, "push": push}
            except (ValueError, TypeError) as exc:
                raise ApiError(400, "bad_request", str(exc)) from exc
        if route == f"{PREFIX}/profile_vlans" and method == "POST":
            try:
                push = self.controller.set_profile_vlans(data.get("name"), data.get("vlans"))
                return 200, {"ok": True, "push": push}
            except ValueError as exc:
                raise ApiError(400, "bad_request", str(exc)) from exc
        if route == f"{PREFIX}/profile_members" and method == "POST":
            try:
                return 200, self.controller.profile_members(data.get("name"), data.get("add", []),
                                                            data.get("remove", []))
            except ValueError as exc:
                raise ApiError(400, "bad_request", str(exc)) from exc
        if route == f"{PREFIX}/assign_profiles" and method == "POST":
            identity = str(data.get("identity", "")).lower()
            names = data.get("names") or []
            if not isinstance(names, list):
                raise ApiError(400, "bad_request", "names must be a list")
            try:
                assigned = self.controller.assign_profiles(identity, names)
            except ValueError as exc:
                raise ApiError(400, "bad_request", str(exc)) from exc
            if not assigned:
                raise ApiError(409, "not_ready", f"{identity} is not adopted or not connected")
            return 200, {"ok": True}
        if route == f"{PREFIX}/reboot" and method == "POST":
            identity = str(data.get("identity", "")).lower()
            refusal = self.controller.reboot_refusal(identity)
            if refusal:
                raise ApiError(409, "refused", refusal)
            if not self.controller.reboot(identity):
                raise ApiError(409, "not_ready", f"{identity} is not adopted or not connected")
            return 200, {"ok": True}
        if route == f"{PREFIX}/factory_reset" and method == "POST":
            identity = str(data.get("identity", "")).lower()
            if not self.controller.factory_reset(identity):
                raise ApiError(409, "not_ready", f"{identity} is not adopted or not connected")
            return 200, {"ok": True}
        if route == f"{PREFIX}/set_country" and method == "POST":
            identity = str(data.get("identity", "")).lower()
            country = str(data.get("country", ""))
            try:
                ok = self.controller.set_country(identity, country)
            except ValueError as exc:
                raise ApiError(400, "bad_request", str(exc)) from exc
            if not ok:
                raise ApiError(409, "not_ready", f"{identity} is not adopted or not connected")
            return 200, {"ok": True}
        if route == f"{PREFIX}/led_policy" and method == "POST":
            try:
                state = self.controller.set_led_policy(str(data.get("identity", "")).lower(), data.get("options"))
            except ValueError as exc:
                raise ApiError(400, "invalid_policy", str(exc)) from exc
            if state is None:
                raise ApiError(409, "not_ready", "AP not ready")
            return 200, {"ok": True, "led_policy": state}
        if route == f"{PREFIX}/led" and method == "POST":
            identity = str(data.get("identity", "")).lower()
            on = bool(data.get("on", True))
            if not self.controller.set_led(identity, on):
                raise ApiError(409, "not_ready", f"{identity} is not adopted or not connected")
            return 200, {"ok": True, "on": on}
        if route == f"{PREFIX}/check_ap_update" and method == "POST":
            identity = str(data.get("device") or data.get("identity") or "").lower()
            return 200, self._check_ap_update(identity)
        if route == f"{PREFIX}/upgrade_ap" and method == "POST":
            return 200, self._upgrade_ap(data)
        if route == f"{PREFIX}/upgrade_status" and method == "GET":
            identity = str((query.get("identity") or [""])[0]).lower()
            return 200, {"status": self.controller.upgrade_status(identity)}
        if route == f"{PREFIX}/dhcp/status" and method == "GET":
            return 200, self._dhcp_status()
        if route == f"{PREFIX}/dhcp/sync" and method == "POST":
            return 200, self._dhcp_run("sync")
        if route == f"{PREFIX}/dhcp/cleanup" and method == "POST":
            return 200, self._dhcp_run("cleanup")
        if route == f"{PREFIX}/sessions" and method == "GET":
            return 200, {"sessions": self.controller.sessions(), "counters": self.controller.counters}

        raise ApiError(404, "not_found", f"no route {method} {route}")

    def _json_body(self, body: bytes) -> dict:
        try:
            data = json.loads(body.decode() or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ApiError(400, "bad_json", "request body must be JSON") from exc
        if not isinstance(data, dict):
            raise ApiError(400, "bad_json", "JSON object required")
        return data

    def _device(self, identity: str) -> dict:
        for device in self.controller.devices():
            if device.get("identity") == identity or device.get("base_mac") == identity:
                return device
        raise ApiError(404, "not_found", f"no access point {identity}")

    def _status(self) -> dict:
        devices = self.controller.devices()
        adopted = [d for d in devices if d.get("status") == "adopted"]
        connected = [d for d in adopted if d.get("connected")]
        return {
            "ok": True,
            "version": "V1",
            "devices": len(devices),
            "adopted": len(adopted),
            "connected": len(connected),
            "profiles": len(self.controller.profiles.list()),
            "counters": self.controller.counters,
            "last_request_at": self.controller.last_request_at,
        }

    def _ssids(self) -> list[dict]:
        devices = self.controller.devices()
        profiles = self.controller.profiles.list()
        out = []
        for ssid, wlan in wlans_by_ssid(profiles).items():
            out.append(
                {
                    "ssid": ssid,
                    "wlan": wlan,
                    "access_points": access_points_for_ssid(devices, profiles, ssid),
                    "clients": clients_for_ssid(devices, ssid),
                }
            )
        return out

    def _identification_write(self, action, data):
        status, payload = self.identification.request(action, data)
        if status >= 400:
            raise ApiError(status, payload, "Identification request failed")
        return status, payload

    @staticmethod
    def _capabilities(device, snapshot):
        stored = snapshot.get("caps", {}).get(device.get("identity") or device.get("base_mac"))
        if stored and stored[0] == device_key(device):
            # Keep the API profile consistent with writable options without
            # mutating the identification service's shared snapshot.
            cap = stored[1]
            powers = {r["radio_id"]: r["allowed"]["power"] for r in device.get("radio_status") or []
                      if "power" in (r.get("allowed") or {})}
            if powers and cap.get("radios"):
                cap = dict(cap, radios=[
                    dict(row, limits=dict(row.get("limits", {}), power=powers[row["id"]]))
                    if row.get("id") in powers else row for row in cap["radios"]])
            device["capabilities"] = cap

    @staticmethod
    def _distribution(devices, snapshot):
        counts = {"brand": {}, "type": {}}
        seen = set()
        for d in devices:
            if d.get("status") != "adopted" or not d.get("connected"):
                continue
            for station in d.get("stations") or []:
                mac = (station.get("mac") or "").lower()
                if not mac or mac in seen:
                    continue
                seen.add(mac)
                info = snapshot.get("summaries", {}).get(mac, {})
                for field, groups in counts.items():
                    label = info.get(field) or ""
                    groups[label] = groups.get(label, 0) + 1
        # Array entries preserve an empty (unknown) category across ubus.
        return {k: [{"label": name, "count": n} for name, n in sorted(groups.items(), key=lambda p: (-p[1], p[0]))]
                for k, groups in counts.items()}

    def _named_events(self, payload):
        names = self.client_names.list()
        summaries = self.identification.read().get("summaries", {})
        for row in payload.get("events", ()):
            if row.get("event") not in ("client_connect", "client_ip", "client_roam", "client_transition",
                                       "client_disconnect", "sta_disassoc"):
                continue
            mac = row["identity"].lower()
            info = summaries.get(mac, {})
            name = info.get("name") if info.get("confidence", {}).get("name") == "high" else None
            if names.get(mac) or name:
                row["client_name"] = (name if info.get("manual_name") else names.get(mac)) or name
        return payload

    def _clients(self, snapshot=None, scope="legacy", devices=None) -> list[dict]:
        if snapshot is None:
            snapshot = self.identification.read()
        names = self.client_names.list()
        active = snapshot.get("status", {}).get("active")
        online, disconnected = {}, {}
        for device in self.controller.devices() if devices is None else devices:
            connected = device.get("status") == "adopted" and bool(device.get("connected"))
            for station in device.get("stations") or []:
                mac = (station.get("mac") or "").lower()
                if mac:
                    (online if connected else disconnected).setdefault(mac, {
                        **station, "ap": device.get("identity") or device.get("base_mac"),
                        "ap_alias": device.get("alias", ""), "ap_model": device.get("model"),
                    })
        if scope == "online":
            rows = online
        elif scope == "legacy" or not active:
            rows = {**disconnected, **online} if scope != "offline" else {}
        else:
            rows = {} if scope == "offline" else online.copy()
            for mac, record in snapshot.get("offline", {}).items():
                if mac not in online:
                    rows[mac] = dict(record, mac=mac)
        result = []
        for mac, row in rows.items():
            client = dict(row, name=names.get(mac))
            if scope != "legacy":
                client["online"] = mac in online
            if mac in online and hasattr(self.controller, "operations"):
                self.controller.operations.stations.enrich(client, time.time())
            info = snapshot.get("summaries", {}).get(mac)
            if info:
                client["identification"] = info
            result.append(client)
        return result

    def _save_profile(self, data: dict) -> dict:
        name = str(data.get("name") or "")
        wlans = data.get("wlans") or {}
        if not name or not isinstance(wlans, dict):
            raise ApiError(400, "bad_request", "name and wlans are required")
        try:
            if wlans.keys() & set(wp.BANDS):
                push = self.controller.save_bands(name, wlans, edit_band=data.get("edit_band"), push=data.get("push"))
                return {"ok": True, "profile": name, "push": push}
            networks = {
                slot: wp.network_from_json(fields)
                for slot, fields in wlans.items()
                if isinstance(fields, dict)
            }
            if not networks:
                raise ValueError("wlans must contain at least one slot object")
            push = self.controller.save_profile(name, networks, edit_band=data.get("edit_band"),
                                                replace=data.get("replace"), push=data.get("push"))
        except (TypeError, ValueError) as exc:
            raise ApiError(400, "bad_request", str(exc)) from exc
        return {"ok": True, "profile": name, "push": push}

    def _check_ap_update(self, identity: str) -> dict:
        device = self._device(identity)
        model, hardware, fw = device.get("model", ""), device.get("hardware", ""), device.get("firmware", "")
        current = firmware.parse_version(fw)
        if not model or not hardware or current is None:
            raise ApiError(400, "bad_request", "AP did not report model, hardware or firmware")
        result = {
            "model": model,
            "hardware": hardware,
            "current": fw,
            "latest": None,
            "update_available": False,
        }
        latest = self._latest_package(model, hardware, force=True)
        if latest is None or latest.version <= current:
            return result
        path = self._fetch_package(latest)
        try:
            image = firmware.read_image(path)
            reason = firmware.verify_image(image)
        except ValueError as exc:
            raise ApiError(400, "bad_image", str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise ApiError(400, "bad_image", f"unable to read package: {exc}") from exc
        known = firmware.image_identifier(image) is not None
        firmware.write_package_meta(path, model=model, hardware=hardware, version=".".join(map(str, latest.version)))
        result.update(
            latest=".".join(map(str, latest.version)),
            update_available=True,
            package=path.name,
            verified=not reason,
            reason=reason or ("" if known else "the image identifier is not known"),
            installable=not reason and known,
        )
        return result

    def _latest_package(self, model: str, hardware: str, force: bool = False):
        key = (model, hardware)
        hit = self._latest_cache.get(key)
        if hit is not None and not force and time.monotonic() - hit[1] < LATEST_TTL:
            return hit[0]
        latest = firmware_http.find_latest(model, hardware)
        self._latest_cache[key] = (latest, time.monotonic())
        return latest

    def _fetch_package(self, latest) -> Path:
        with self._download_lock:
            firmware.remove_old_packages(self.firmware_dir)
            path = firmware.package_path(self.firmware_dir, latest.url)
            if not path.exists():
                data = firmware_http.download_package(latest.url)
                path = firmware.store_package(self.firmware_dir, latest.url, data)
            return path

    def _resolve_package(self, package: str) -> Path:
        if not package or package != Path(package).name or ".." in package or "/" in package or "\\" in package:
            raise ApiError(400, "bad_request", "package must be a filename inside the firmware directory")
        path = (self.firmware_dir / package).resolve()
        root = self.firmware_dir.resolve()
        if root not in path.parents and path != root:
            raise ApiError(400, "bad_request", "package escapes firmware directory")
        if not path.is_file():
            raise ApiError(404, "not_found", f"no package {package}")
        return path

    def _upgrade_ap(self, data: dict) -> dict:
        identity = str(data.get("device") or data.get("identity") or "").lower()
        package = str(data.get("package") or "")
        identifier = str(data.get("identifier") or "")
        if not identity or not package:
            raise ApiError(400, "bad_request", "device and package are required")
        path = self._resolve_package(package)
        device = self._device(identity)
        meta = firmware.read_package_meta(path)
        model = str(device.get("model") or "")
        hardware = str(device.get("hardware") or "")
        if not meta:
            raise ApiError(400, "bad_request", "package has no compatibility metadata; run check_ap_update first")
        if meta.get("model") != model or meta.get("hardware") != hardware:
            raise ApiError(
                400,
                "bad_image",
                f"package is for {meta.get('model')} V{meta.get('hardware')}, not {model} V{hardware}",
            )
        try:
            image = firmware.read_image(path)
            reason = firmware.verify_image(image)
        except ValueError as exc:
            raise ApiError(400, "bad_image", str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise ApiError(400, "bad_image", f"unable to read package: {exc}") from exc
        if reason:
            raise ApiError(400, "bad_image", f"signature check failed: {reason}")
        try:
            record = firmware.image_version_record(path)
        except ValueError as exc:
            raise ApiError(400, "bad_image", str(exc)) from exc
        if identifier:
            if not HEX_RE.fullmatch(identifier) or len(identifier) % 2:
                raise ApiError(400, "bad_request", "identifier must be even-length hex")
            key = bytes.fromhex(identifier)
        else:
            key = firmware.image_identifier(image)
        if key is None:
            raise ApiError(400, "bad_request", "image identifier unknown; pass identifier")
        if not self.controller.upgrade(identity, image, record, key):
            raise ApiError(409, "not_ready", "AP is not adopted or not connected")
        return {"ok": True, "identity": identity, "package": package}

    def _dhcp_run(self, action: str) -> dict:
        try:
            completed = subprocess.run(
                [self.dhcp_sync, action],
                check=False,
                capture_output=True,
                text=True,
                timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ApiError(500, "dhcp_sync_failed", str(exc)) from exc
        payload = {
            "ok": completed.returncode == 0,
            "action": action,
            "returncode": completed.returncode,
            "stdout": (completed.stdout or "").strip(),
            "stderr": (completed.stderr or "").strip(),
        }
        if completed.returncode != 0:
            raise ApiError(500, "dhcp_sync_failed", payload["stderr"] or payload["stdout"] or action)
        return payload

    def _dhcp_status(self) -> dict:
        try:
            completed = subprocess.run(
                [self.dhcp_sync, "status"],
                check=False,
                capture_output=True,
                text=True,
                timeout=15,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {"ok": False, "error": str(exc)}
        if completed.returncode:
            return {"ok": False, "error": "dhcp_sync_failed", "message": completed.stderr.strip()}
        text = (completed.stdout or "").strip()
        try:
            return json.loads(text) if text.startswith("{") else {"ok": completed.returncode == 0, "raw": text}
        except json.JSONDecodeError:
            return {"ok": completed.returncode == 0, "raw": text}


def make_handler(app: IsapiApp) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args) -> None:
            LOG.debug("%s - " + fmt, self.address_string(), *args)

        def _headers_dict(self) -> dict[str, str]:
            return _header_map(self.headers)

        def _read_body(self) -> bytes:
            length = int(self.headers.get("Content-Length", "0") or 0)
            return self.rfile.read(length) if length > 0 else b""

        def _send(self, status: int, payload: dict) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _dispatch(self, method: str) -> None:
            try:
                status, payload = app.handle(method, self.path, self._read_body(), self._headers_dict())
                self._send(status, payload)
            except ApiError as exc:
                self._send(exc.status, {"ok": False, "error": exc.code, "message": exc.message})
            except Exception as exc:  # noqa: BLE001
                LOG.exception("ISAPI handler failed")
                self._send(500, {"ok": False, "error": "internal", "message": str(exc)})

        def do_GET(self) -> None:
            self._dispatch("GET")

        def do_POST(self) -> None:
            self._dispatch("POST")

        def do_PUT(self) -> None:
            self._dispatch("PUT")

        def do_DELETE(self) -> None:
            self._dispatch("DELETE")

    return Handler


def serve_isapi(app: IsapiApp, bind: str, port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((bind, port), make_handler(app))
    thread = threading.Thread(target=server.serve_forever, name="tpac-isapi", daemon=True)
    thread.start()
    LOG.info("ISAPI listening on %s:%s", bind, port)
    return server


def vlan_devices(path="/proc/net/vlan/config"):
    """Local 802.1Q devices only. Does not infer bridge or switch membership."""
    devices = []
    try:
        with open(path) as lines:
            for line in lines:
                parts = [part.strip() for part in line.split("|")]
                if len(parts) == 3 and parts[1].isdigit():
                    devices.append({"device": parts[0], "vid": int(parts[1]), "parent": parts[2]})
    except OSError:
        pass
    return devices
