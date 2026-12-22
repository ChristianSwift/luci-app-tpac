#!/usr/bin/env python3
"""Linux lab only. One fresh process per mode; no changes to the live controller."""
import argparse
import json
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time

from fixture_controller import Inventory

ROOT = Path(__file__).resolve().parents[1]
ID_ROOT = Path(os.environ.get("TPAC_ID_SOURCE", ROOT))
sys.path[:0] = [str(ROOT / "tpac/files/usr/lib"), str(ID_ROOT / "tpac-device-identification/files/usr/lib"), "/usr/lib"]
from tpac.isapi import IsapiApp, PREFIX
from tpac.persist import atomic_write_json


def rss():
    for line in Path("/proc/self/status").read_text().splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1])
    raise OSError("VmRSS unavailable")


def measure(root, args):
    mode = args.mode
    history_writes = 0

    def save_history(*args, **kwargs):
        nonlocal history_writes
        atomic_write_json(*args, **kwargs)
        history_writes += 1
    inv = Inventory(args.clients)
    inv.leases(root / "leases")
    app = IsapiApp(inv, state_dir=root)
    bridge = app.identification
    if mode != "absent":
        from tpac import identification
        import tpac_identification as plugin
        # A source checkout keeps the two IPKs in separate install roots.
        identification.ENTRY = Path(plugin.__file__)
        from tpac_identification import history
        from tpac_identification.sources import Sources
        history.atomic_write_json = save_history
        plugin.Sources = lambda: Sources(root / "runtime", root / "leases")
        opts = {"enabled": mode != "disabled", "mdns": mode == "passive", "ssdp": mode == "passive",
                "interface": args.interface}
        atomic_write_json(root / "identification/settings.json", opts)
        bridge.check()
        for _ in range(100):
            info = bridge.read().get("status", {})
            if "settings" in info:
                break
            time.sleep(0.1)
        assert info["active"] == opts["enabled"] and not info["source_errors"], info
        if opts["enabled"]:
            assert len(bridge.read()["summaries"]) == min(args.clients, history.MAX_CLIENTS)

    def sample():
        if args.drawer:
            result = app.handle("GET", PREFIX + "/clients/02:00:00:aa:00:00", b"", {})[1]
            assert result["client"]["mac"] == "02:00:00:aa:00:00"
            return len(json.dumps(result, ensure_ascii=False).encode())
        response = app.handle("GET", PREFIX + "/clients?scope=all", b"", {})[1]
        assert len(response["clients"]) == args.clients
        assert response["identification_active"] == (mode in ("default", "passive"))
        size = len(json.dumps(response, ensure_ascii=False).encode())
        if not args.list_only:
            size += len(json.dumps(app.handle("GET", PREFIX + "/aps", b"", {})[1]).encode())
        return size

    def run(duration):
        t0, cpu = time.monotonic(), time.process_time()
        readings, payload = [], 0
        while time.monotonic() - t0 < duration:
            payload += sample()
            readings.append(rss())
            time.sleep(max(0, min(duration, len(readings) * args.interval) - (time.monotonic() - t0)))
        elapsed = time.monotonic() - t0
        return dict(elapsed=round(elapsed, 2), cpu_pct=round(100*(time.process_time()-cpu)/elapsed, 4),
                    rss_median_kib=statistics.median(readings), rss_max_kib=max(readings), samples=len(readings), json_bytes=payload)

    try:
        sample()
        if args.warmup:
            run(args.warmup)
        history = root / "identification/history.json"
        stamp = history.stat().st_mtime_ns if history.exists() else 0
        before = history_writes
        result = run(args.seconds)
        result["history_writes"] = history_writes - before
        result["history_rewritten"] = stamp != (history.stat().st_mtime_ns if history.exists() else 0)
        print(json.dumps(dict(vars(args), **result)), flush=True)
    finally:
        bridge.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("absent", "disabled", "default", "passive"))
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--drawer", action="store_true")
    scope.add_argument("--list-only", action="store_true")
    parser.add_argument("--clients", type=int, default=32)
    parser.add_argument("--warmup", type=int, default=300)
    parser.add_argument("--seconds", type=int, default=600)
    parser.add_argument("--interval", type=int, default=10)
    parser.add_argument("--interface", default="br-lan")
    args = parser.parse_args()
    if not 0 < args.clients <= 1024 or min(args.seconds, args.interval) <= 0 or args.warmup < 0:
        parser.error("Invalid sample window or station count")
    with tempfile.TemporaryDirectory() as temp:
        measure(Path(temp), args)
