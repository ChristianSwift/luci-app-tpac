"""SSID aggregation helpers without Home Assistant."""
from __future__ import annotations


def wlans_by_ssid(profiles: list[dict]) -> dict[str, dict]:
    found: dict[str, dict] = {}
    for profile in profiles:
        for wlan in (profile.get("wlans") or {}).values():
            if wlan.get("ssid"):
                found.setdefault(wlan["ssid"], wlan)
    return found


def access_points_for_ssid(devices: list[dict], profiles: list[dict], ssid: str) -> int:
    by_name = {profile["name"]: profile.get("wlans") or {} for profile in profiles}
    count = 0
    for device in devices:
        if device.get("status") != "adopted":
            continue
        for name in {"default", *(device.get("profiles") or [])}:
            if any(w.get("ssid") == ssid and w.get("enabled", True) for w in by_name.get(name, {}).values()):
                count += 1
                break
    return count


def clients_for_ssid(devices: list[dict], ssid: str) -> int:
    return len(
        {
            (station.get("mac") or "").lower()
            for device in devices
            for station in device.get("stations") or []
            if station.get("ssid") == ssid
        }
    )
