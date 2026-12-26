"""Read-only 0.3 / 0.4 configuration inventory. Also runs without an installed TPAC."""
import json
from pathlib import Path


def report(profiles, bindings, radios, operations):
    """Return counts only. Never include passwords, MAC lists or session tokens."""
    issues = set()
    rewrite_required = False
    for table in (profiles, bindings):
        for slots in table.values():
            for slot, item in slots.items():
                if not isinstance(item, dict):
                    item = vars(item)
                elif ({"encoding", "mac_mode", "mac_list"}.intersection(item)
                      and item.get("encoding", "utf-8") == "utf-8" and item.get("mac_mode", "off") == "off"
                      and not item.get("mac_list")):
                    # Older 0.4 builds wrote explicit defaults that 0.3 rejects.
                    rewrite_required = True
                if item.get("encoding", "utf-8") != "utf-8":
                    issues.add("encoding")
                if item.get("mac_mode", "off") != "off" or item.get("mac_list"):
                    issues.add("admission")
                if slot.endswith("_wlan8"):
                    issues.add("slot8")
    if any(r.get("channel") == 0 for bands in radios.get("good", {}).values() for r in bands.values()):
        issues.add("local_channel")
    config = operations.get("config", {})
    pending = bool(radios.get("pending") or operations.get("blocked") or operations.get("timers") or any(
        job.get("state") not in ("completed", "partial", "cancelled", "paused", "interrupted", "recovery_failed")
        for job in operations.get("jobs", [])))
    return dict(profiles=len(profiles), bindings=len(bindings), groups=len(config.get("groups", {})),
                schedules=len(config.get("schedules", {})), pending=pending, review=sorted(issues),
                rewrite_required=rewrite_required)


def inspect(directory):
    state = json.loads((directory / "tpac-state.json").read_bytes())
    profiles = json.loads((directory / "tpac-profiles.json").read_bytes())
    return report(profiles.get("profiles", profiles), state.get("device_networks", {}),
                  state.get("radios", {}), state.get("operations_v1", {}))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, nargs="?", default=Path("/etc/tpac"))
    try:
        info = inspect(parser.parse_args().directory)
    except (OSError, ValueError, AttributeError, TypeError, RecursionError):
        parser.error("Cannot read TPAC state and profiles. Check the backup directory.")
    print(json.dumps(info, sort_keys=True))
    if info["pending"] or info["review"] or info["rewrite_required"]:
        raise SystemExit(1)
