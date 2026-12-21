"""Read-only IPv4 enrichment for APs which omit CAPWAP station addresses."""
from __future__ import annotations

import ipaddress
import json
from pathlib import Path
import subprocess
import threading
import time


def _lines(path):
    try:
        return Path(path).read_text(errors="replace").splitlines()
    except OSError:
        return []


def _ipv4(value):
    try:
        ip = ipaddress.IPv4Address(value)
    except (ValueError, TypeError):
        return None
    if ip.is_unspecified or ip.is_loopback or ip.is_multicast or ip.is_reserved or ip.is_link_local:
        return None
    return ip


def _interfaces():
    try:
        data = subprocess.check_output(
            ["/bin/ubus", "call", "network.interface", "dump"], timeout=1, stderr=subprocess.DEVNULL)
        return json.loads(data)["interface"]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return []


def _scopes(native, interfaces):
    """Match routed LANs, including lan208 behind a host-side access vNIC."""
    scopes = {}
    for item in interfaces:
        dev = item.get("l3_device") or ""
        name = item.get("interface") or ""
        if not item.get("up") or not dev or name.startswith("wan"):
            continue
        suffix = dev.rpartition(".")[2] if "." in dev else ""
        if dev == native:
            vid = 0
        elif suffix.isdecimal():
            vid = int(suffix)
        elif name.startswith("lan") and name[3:].isdecimal():
            vid = int(name[3:])
        else:
            continue
        for field in item.get("ipv4-address", []):
            try:
                addr = ipaddress.IPv4Interface((field["address"], field["mask"]))
            except (ValueError, TypeError, KeyError):
                continue
            scopes.setdefault(vid, []).append((dev, addr))
    return scopes


class ClientAddresses:
    """Join only stations already reported by APs. Never persist inferred IPs."""

    def __init__(self, native):
        self.native = native
        self._lock = threading.Lock()
        self._refresh = 0
        self._scopes = {}

    def enrich(self, stations):
        if not stations:
            return
        # Read once per API snapshot, outside the CAPWAP controller lock.
        with self._lock:
            if time.monotonic() >= self._refresh:
                self._scopes = _scopes(self.native, _interfaces())
                self._refresh = time.monotonic() + 5
            scopes = self._scopes
        leases = {}
        neighbors = {}
        now = time.time()
        for line in _lines("/tmp/dhcp.leases"):
            fields = line.split()
            if len(fields) < 4:
                continue
            expiry, mac, address = fields[:3]
            if len(expiry) > 20 or not expiry.isdecimal() or (expiry != "0" and int(expiry) <= now):
                continue
            ip = _ipv4(address)
            if ip:
                leases.setdefault(mac.lower(), set()).add(ip)
        for line in _lines("/proc/net/arp"):
            fields = line.split()
            if len(fields) != 6:
                continue
            address, _, flags, mac, _, dev = fields
            try:
                complete = int(flags, 16) & 2
            except ValueError:
                continue
            ip = _ipv4(address)
            if complete and ip and mac != "00:00:00:00:00:00":
                neighbors.setdefault(mac.lower(), set()).add((dev, ip))

        for station in stations:
            mac = station["mac"].lower()
            scope = scopes.get(station.get("vlan"), [])

            def matches(ip, device=None):
                return any((device is None or device == dev) and ip in addr.network
                           and ip not in (addr.ip, addr.network.network_address, addr.network.broadcast_address)
                           for dev, addr in scope)

            reported = _ipv4(station.get("ip"))
            if reported and (not scope or matches(reported)):
                station["ip_source"] = "ap"
                continue
            station.update(ip=None, ip_source=None)
            dhcp = {ip for ip in leases.get(mac, ()) if matches(ip)}
            arp = {ip for dev, ip in neighbors.get(mac, ()) if matches(ip, dev)}
            candidates = (dhcp & arp) or dhcp or arp
            if len(candidates) == 1:
                ip = next(iter(candidates))
                station.update(ip=str(ip), ip_source="dhcp" if ip in dhcp else "arp")
