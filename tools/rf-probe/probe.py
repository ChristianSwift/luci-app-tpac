#!/usr/bin/env python3
"""Wireless end-to-end checks and RF observations from a trusted client.

Use an already configured SSH host. No passwords, neighbor names, or MAC
addresses of nearby networks are collected. Run one witness per band.
"""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time

POOL = {1: (1, 6, 11), 2: (36, 40, 44, 48)}
MAC = sys.platform == "darwin"


def run(*cmd, timeout=15):
    return subprocess.check_output(cmd, timeout=timeout, text=True, env=dict(os.environ, LC_ALL="C")).strip()


def channel(mhz):
    if 2412 <= mhz <= 2472 and (mhz-2407) % 5 == 0:
        return (mhz-2407)//5
    if 5000 < mhz < 5900 and mhz % 5 == 0:
        return (mhz-5000)//5
    return 0


def counters(raw):
    result = {}
    n = 0
    for line in raw.splitlines():
        m = re.search(r"frequency:\s*(\d+)", line)
        if m:
            n = channel(int(m[1]))
            if n:
                result[n] = {}
        m = re.search(r"(channel active time|channel busy time|noise):\s*(-?\d+)", line)
        if m and n:
            result[n][m[1]] = int(m[2])
    return result


def fresh(a, b, band, mac):
    """A stale counter, a reset and a valid zero-delta busy counter differ."""
    busy, noise = {}, {}
    for n in POOL[band]:
        if n not in a or n not in b:
            continue
        if mac:
            if a[n] != b[n] and 0 <= b[n] <= 100:
                busy[str(n)] = b[n]
            continue
        try:
            total = b[n]["channel active time"]-a[n]["channel active time"]
            used = b[n]["channel busy time"]-a[n]["channel busy time"]
        except KeyError:
            continue
        if total >= 10 and 0 <= used <= total:
            busy[str(n)] = round(100*used/total, 1)
            if -127 <= b[n].get("noise", 0) <= -10:
                noise[str(n)] = b[n]["noise"]
    return busy, noise


def mac_counters(raw, interface):
    for line in raw.splitlines():
        fields = line.split()
        if len(fields) >= 10 and fields[0] == interface and fields[2].startswith("<Link#"):
            if fields[6].isdigit() and fields[9].isdigit():
                return dict(downloaded=int(fields[6]), uploaded=int(fields[9]))
    return {}


def linux_link(raw):
    values = {}
    for which, name in (("tx", "uplink"), ("rx", "downlink")):
        rate = re.search(r"\b"+which+r" bitrate:\s*([0-9.]+)\s*MBit/s", raw, re.I)
        if rate:
            values[name] = float(rate[1])
    up = re.search(r"\bTX:\s*(\d+)\s+bytes", raw)
    down = re.search(r"\bRX:\s*(\d+)\s+bytes", raw)
    if up and down:
        values.update(uploaded=int(up[1]), downloaded=int(down[1]))
    return values


def linux_scan(raw, own_channel):
    result = []
    for part in re.split(r"(?m)^BSS ", raw)[1:]:
        f = re.search(r"freq:\s*(\d+)", part)
        signal = re.search(r"signal:\s*(-?\d+)", part)
        if not f or not signal:
            continue
        ch = channel(int(f[1]))
        if ch == own_channel:
            continue
        if re.search(r"channel width:.*(?:80\s*\+\s*80|320) MHz", part):
            continue
        width = 80 if re.search(r"channel width:.*\b80 MHz", part) else (
            40 if re.search(r"secondary channel offset:\s*(?:above|below)", part) else 20)
        # VHT may encode contiguous 160 as 80 plus two centres 8 channels apart.
        centers = re.findall(r"center freq segment [012]:\s*(\d+)", part)
        if re.search(r"channel width:.*\b160 MHz", part):
            width = 160
        elif width == 80 and len(centers) >= 2 and int(centers[1]):
            if abs(int(centers[0])-int(centers[1])) != 8:
                continue
            width = 160
        result.append(dict(channel=ch, width=width, rssi=int(signal[1])))
    return result


def ping(iface, address, gateway, count=3):
    args = (["-b", iface, "-S", address, "-W", "900"] if MAC else ["-I", iface, "-W", "1"])
    proc = subprocess.run(["ping", "-n", "-c", str(count), *args, gateway],
                          text=True, capture_output=True, timeout=9, env=dict(os.environ, LC_ALL="C"))
    m = re.search(r"(\d+) (?:packets )?received", proc.stdout)
    return int(m[1]) if m else 0


def route(iface):
    if MAC:
        ip = run("ipconfig", "getifaddr", iface)
        gateway = run("ipconfig", "getoption", iface, "router").split()[0]
        run("ipconfig", "getoption", iface, "server_identifier")
        mac = re.search(r"ether ([a-fA-F0-9:]{17})", run("ifconfig", iface))
        if not mac:
            raise RuntimeError("No wireless MAC")
        mac = mac[1]
    else:
        card = json.loads(run("ip", "-j", "-4", "addr", "show", "dev", iface))[0]
        mac = card["address"]
        ip = next(a["local"] for a in card["addr_info"] if a["scope"] == "global")
        gateway = json.loads(run("ip", "-j", "route", "show", "default", "dev", iface))[0]["gateway"]
    return dict(mac=None if mac.lower() == "02:00:00:00:00:00" else mac.lower(),
                ip=str(ipaddress.IPv4Address(ip)), gateway=str(ipaddress.IPv4Address(gateway)))


def wifi(opts, scan=False):
    if MAC:
        return json.loads(run(opts.helper, opts.interface, *(["--scan"] if scan else []), timeout=20))
    link = run("iw", "dev", opts.interface, "link")
    freq = re.search(r"freq:\s*(\d+)", link)
    rssi = re.search(r"signal:\s*(-?\d+)", link)
    if not freq or not rssi:
        raise RuntimeError("Station not associated")
    info = {"channel": channel(int(freq[1])), "signal": int(rssi[1]), "anonymous": True}
    info["station"] = linux_link(link)
    if scan:
        info["neighbors"] = linux_scan(run("iw", "dev", opts.interface, "scan", "passive", timeout=20),
                                       info["channel"])
    return info


def scan_window(opts, band, ch):
    def read():
        if MAC:
            from mac_cca import read as cca
            return cca()
        return counters(run("iw", "dev", opts.interface, "survey", "dump"))

    # A driver without usable survey counters can still scan nearby BSSs
    # and verify the data path. Do not publish a fabricated zero.
    def collect():
        try:
            return read()
        except (AttributeError, OSError, RuntimeError, subprocess.SubprocessError):
            return {}

    before, start = collect(), time.monotonic()
    results = []
    changed = {}
    scan_ms = 0
    for i in range(opts.scans):
        if i:
            time.sleep(max(0, start+opts.window*i/opts.scans-time.monotonic()))
        t = time.monotonic()
        info = wifi(opts, True)
        scan_ms += int(1000*(time.monotonic()-t))
        if info["channel"] != ch:
            raise RuntimeError("Operating channel changed during survey")
        results.append(info)
        if MAC:
            point = collect()
            changed.update(fresh(before, point, band, True)[0])
            before = point
    time.sleep(max(0, start+opts.window-time.monotonic()))
    busy, noise = fresh(before, collect(), band, MAC)
    if MAC:
        busy = {**changed, **busy}
    # Each scan returns a whole BSS snapshot. Never count a BSS again on
    # every pass. Exclude the serving channel if individual BSSIDs may be
    # hidden or belong to this AP's other WLANs.
    items = [r for r in results[-1]["neighbors"] if r["channel"] != ch and -125 <= r["rssi"] < 0
             and overlaps_pool(band, r["channel"], r["width"])]
    if len(items) > 128 or scan_ms > opts.window*1000:
        raise RuntimeError("Incomplete or overlong scan")
    out = dict(origin="mac_cca" if MAC else "linux_survey", busy=busy, noise=noise, neighbors=items,
               anonymous=True, scan_ms=scan_ms, window=opts.window, count=len(results))
    if opts.edge:
        out["coverage"] = dict(edge=min(r["signal"] for r in results), minimum=opts.edge, points=1)
    return out


def overlaps_pool(band, channel, width):
    if band == 1:
        return channel in range(1, 14) and width in (20, 40)
    # A DFS primary can still cover 36–48 as part of a 160 MHz BSS.
    return (channel in POOL[2] and width in (20, 40, 80)
            or channel in range(36, 65, 4) and width == 160)


def rpc(opts, action, payload):
    cmd = "ubus call tpac fleet " + shlex.quote(json.dumps(dict(action=action, payload=payload),
                                                           separators=(",", ":"), allow_nan=False))
    response = json.loads(run("ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", opts.controller, cmd))
    if not response.get("ok"):
        raise RuntimeError(response.get("message") or response.get("error", "Probe refused"))
    return response


def measure(opts):
    info = wifi(opts)
    ch = info["channel"]
    band = 1 if 1 <= ch <= 14 else 2
    if ch not in POOL[band]:
        raise RuntimeError("Channel outside supported binding")
    current = route(opts.interface)
    if opts.local:
        return dict(number=band, channel=ch, survey=scan_window(opts, band, ch))
    ping(opts.interface, current["ip"], current["gateway"], 1)
    result = rpc(opts, "probe_begin", dict(current, identity=opts.ap, number=band))
    if opts.watch and not opts.register and result.get("registered") is False:
        raise SystemExit("Probe is no longer paired. Pair it explicitly to restart.")
    if ch != result.get("channel"):
        raise RuntimeError("Controller and probe disagree on operating channel")
    payload = dict(token=result["token"], sent=3, channel=ch, register=opts.register)
    if opts.survey and not result.get("verifying"):
        payload["survey"] = scan_window(opts, band, ch)
    payload["received"] = ping(opts.interface, current["ip"], current["gateway"])
    final = wifi(opts)
    if route(opts.interface) != current or final["channel"] != ch:
        payload.update(received=0)
    if opts.station:
        if MAC:
            stats = {"uplink": final["uplink"]} if "uplink" in final else {}
            try:
                stats.update(mac_counters(run("netstat", "-ibnI", opts.interface), opts.interface))
            except (OSError, subprocess.SubprocessError):
                pass
        else:
            stats = final.get("station", {})
        if stats:
            payload["station"] = stats
    ack = rpc(opts, "probe_finish", payload)
    if opts.register and ack.get("registered"):
        # Never pair another MAC on roam or after an address change.
        opts.register = False
    if opts.watch and not ack.get("registered"):
        raise SystemExit("Probe is no longer paired. Pair it explicitly to restart.")
    if "survey" in payload:
        ack.update(busy=payload["survey"]["busy"], neighbors=len(payload["survey"]["neighbors"]))
    return ack


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--controller", help="SSH host with local ubus access")
    parser.add_argument("--ap", help="TPAC identity of the serving AP")
    parser.add_argument("--interface", required=True)
    parser.add_argument("--helper", default=str(Path(__file__).with_name("scan")))
    parser.add_argument("--register", action="store_true", help="pair this station after a successful check")
    parser.add_argument("--survey", action="store_true", help="include an off-channel scan and CCA sample")
    parser.add_argument("--local", action="store_true", help="scan locally, do not contact TPAC")
    parser.add_argument("--edge", type=int, help="minimum dBm, only if physically at a coverage edge")
    parser.add_argument("--window", type=int, default=24)
    parser.add_argument("--scans", type=int, default=2)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--watch", action="store_true", help="run until interrupted, after pairing")
    parser.add_argument("--station", action="store_true", help="include this station's PHY rate and interface counters")
    parser.add_argument("--interval", type=int, default=10, help="seconds between measurements")
    opts = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,15}", opts.interface) or opts.interface.startswith("-"):
        parser.error("invalid interface")
    if not opts.local and (not opts.controller or opts.controller.startswith("-") or not opts.ap):
        parser.error("--ap and --controller are required")
    if not (5 <= opts.window <= 50 and 1 <= opts.scans <= 3 and 1 <= opts.repeat <= 86400 and opts.interval >= 3):
        parser.error("invalid measurement timing")
    if opts.edge is not None and not -90 <= opts.edge <= -45:
        parser.error("invalid coverage threshold")
    if opts.watch and (opts.local or opts.repeat != 1 or opts.interval > 30):
        parser.error("--watch needs a remote controller, no --repeat and an interval of at most 30 seconds")
    failed = False
    i = 0
    while opts.watch or i < opts.repeat:
        if i:
            time.sleep(opts.interval)
        i += 1
        try:
            print(json.dumps(measure(opts)), flush=True)
        except (AttributeError, IndexError, KeyError, OSError, RuntimeError, StopIteration, ValueError,
                subprocess.SubprocessError) as exc:
            failed = True
            print("Probe failed:", str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__,
                  file=sys.stderr, flush=True)
    return int(failed)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
