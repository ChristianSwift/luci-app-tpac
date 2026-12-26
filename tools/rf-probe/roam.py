#!/usr/bin/env python3
"""Measure gateway reachability around a single transition of this Wi-Fi client.

No RF settings or associations are changed. No results are sent without --submit.
"""
import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import probe

INTERVAL = 0.25
MOVES = ("roam", "band_change", "network_change", "reconnected")


def sessions(opts, network):
    mac = network["mac"] or opts.mac
    if not mac or (opts.mac and opts.mac != mac):
        raise ValueError("No matching local Wi-Fi MAC. Supply --mac only for a masked interface.")
    body = json.dumps(dict(action="sessions", payload=dict(mac=mac)), separators=(",", ":"))
    reply = json.loads(probe.run("ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", opts.controller,
                                 "ubus call tpac diagnostics " + shlex.quote(body)))
    live = reply.get("current") or {}
    if (not reply.get("ok") or live.get("mac") != mac or live.get("ip") != network["ip"]
            or not live.get("online") or not live.get("session")):
        raise ValueError("Controller and local association do not match.")
    if abs(time.time() - reply.get("now", 0)) > 2:
        raise ValueError("Synchronize the controller and client clocks first.")
    return reply


def probe_once(iface, network, start, epoch):
    flags = (["-b", iface, "-S", network["ip"], "-W", "200"] if probe.MAC else ["-I", iface, "-W", "1"])
    t = time.monotonic()
    result = subprocess.run(["ping", "-n", "-c", "1", *flags, network["gateway"]], capture_output=True,
                            timeout=3, text=True, env=dict(os.environ, LC_ALL="C"))
    # Command errors are not evidence of packet loss.
    if not re.search(r"1 packets? transmitted", result.stdout) or result.stderr.strip():
        return epoch + (t-start), None
    return epoch + (t-start), bool(re.search(r"\b1 (?:packets )?received", result.stdout))


def estimate(samples, events):
    """Only a single, bracketed loss burst near exactly one move is attributable."""
    if len(samples) < 16 or any(ok is None for _, ok in samples):
        return None
    times, received = zip(*samples)
    if any(abs((b-a)-INTERVAL) > 0.08 for a, b in zip(times, times[1:])):
        return None
    inside = [e for e in events if times[0] <= e["timestamp"] <= times[-1]]
    if not inside or len(inside) > 2 or inside[-1]["event"] not in MOVES:
        return None
    event = inside[-1]
    if len(inside) == 2 and (inside[0]["event"] != "left" or event["event"] != "reconnected"):
        return None
    if (event.get("interruption_ms") is not None or inside[0]["timestamp"] - times[0] < 1
            or times[-1] - event["timestamp"] < 2):
        return None
    lost = [i for i, ok in enumerate(received) if not ok]
    gap = 0
    if lost:
        first, last = lost[0], lost[-1]
        if first < 2 or last + 2 >= len(samples) or last - first + 1 != len(lost):
            return None
        if times[first] > event["timestamp"] + 2 or times[last+1] < inside[0]["timestamp"] - 2:
            return None
        gap = round((times[last+1] - times[first])*1000)
    return dict(transition_at=event["timestamp"], interruption_ms=gap, probe_interval_ms=round(INTERVAL*1000))


def measure(opts):
    route = probe.route(opts.interface)
    before = sessions(opts, route)
    with ThreadPoolExecutor(max_workers=6) as pool:
        start, epoch = time.monotonic(), time.time()
        futures = []
        for n in range(round(opts.seconds / INTERVAL)):
            time.sleep(max(0, start + n * INTERVAL - time.monotonic()))
            futures.append(pool.submit(probe_once, opts.interface, route, start, epoch))
        samples = [f.result() for f in futures]
    if probe.route(opts.interface) != route or abs(time.time()-epoch-(time.monotonic()-start)) > 0.25:
        raise ValueError("Local route or clock changed during the measurement.")
    after = sessions(opts, route)
    current = after["current"]
    evidence = estimate(samples, after["events"])
    if evidence and (not after["events"] or after["events"][-1]["timestamp"] != evidence["transition_at"]
                     or after["events"][-1]["ap"] != current["ap"]
                     or after["events"][-1].get("previous_ap") != before["current"]["ap"]):
        evidence = None
    result = dict(probes=len(samples), received=sum(ok is True for _, ok in samples),
                  errors=sum(ok is None for _, ok in samples), measurement=evidence, submitted=False)
    if opts.submit and evidence:
        payload = {key: current[key] for key in ("mac", "ap", "session")}
        probe.rpc(opts, "station_reading", dict(payload, **evidence, source="station_monitor", at=after["now"]))
        result["submitted"] = True
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interface", required=True)
    parser.add_argument("--controller", required=True, help="SSH host or alias")
    parser.add_argument("--mac", type=str.lower, help="Current private MAC if the OS masks it")
    parser.add_argument("--seconds", type=int, default=30)
    parser.add_argument("--submit", action="store_true")
    args = parser.parse_args()
    if not 5 <= args.seconds <= 90 or not re.fullmatch(r"[a-zA-Z0-9_.:@-]+", args.controller) or args.controller.startswith("-"):
        parser.error("Use a valid SSH host and a 5–90 second window.")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,30}", args.interface):
        parser.error("Invalid interface")
    try:
        print(json.dumps(measure(args)))
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError, IndexError, StopIteration, KeyError) as exc:
        # Never echo a failed SSH command that may contain a live session identifier.
        sys.exit(str(exc) if isinstance(exc, (ValueError, RuntimeError)) else "Wireless measurement unavailable")
