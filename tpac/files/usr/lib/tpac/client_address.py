"""Read-only IPv4 and IPv6 enrichment for APs which omit CAPWAP station addresses."""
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


def _ipv6_neighbors():
    try:
        data = subprocess.check_output(["/sbin/ip", "-6", "neigh", "show"], timeout=1, stderr=subprocess.DEVNULL)
        return data.decode(errors="replace").splitlines()[:4096]
    except (OSError, subprocess.SubprocessError):
        return []


def _ipv6(native, interfaces, lines):
    """Only same-LAN neighbors, with stale candidates kept separate."""
    devs = {}
    for item in interfaces:
        dev, name = item.get("l3_device"), item.get("interface") or ""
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
        devs.setdefault(dev, set()).add(vid)
    addresses = {}
    for line in lines:
        parts = line.split()
        if len(parts) < 6 or parts[-1] not in ("REACHABLE", "PERMANENT", "STALE", "DELAY", "PROBE"):
            continue
        try:
            ip = ipaddress.IPv6Address(parts[0])
            mac = parts[parts.index("lladdr")+1].lower()
            dev = parts[parts.index("dev")+1]
        except (ValueError, IndexError):
            continue
        if (dev not in devs or len(devs[dev]) != 1 or ip.is_multicast or ip.is_unspecified or ip.is_loopback
                or ip.ipv4_mapped is not None):
            continue
        pair = next(iter(devs[dev])), mac
        values = addresses.setdefault(pair, {})
        if len(values) < 16:
            values[str(ip)] = dict(address=str(ip), source="ndp", state=parts[-1].lower(),
                                   link_local=ip.is_link_local, stale=parts[-1] not in ("REACHABLE", "PERMANENT"))
    return addresses


class ClientAddresses:
    """Join only stations already reported by APs. Never persist inferred IPs."""

    def __init__(self, native):
        self.native = native
        self._lock = threading.Lock()
        self._refresh = 0
        self._scopes = {}
        self._v6 = {}

    def enrich(self, stations):
        if not stations:
            return
        # Read once per API snapshot, outside the CAPWAP controller lock.
        with self._lock:
            if time.monotonic() >= self._refresh:
                interfaces = _interfaces()
                self._scopes = _scopes(self.native, interfaces)
                self._v6 = _ipv6(self.native, interfaces, _ipv6_neighbors())
                self._refresh = time.monotonic() + 5
            scopes, v6 = self._scopes, self._v6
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
            entries = v6.get((station.get("vlan"), mac), {}).values()
            station["ipv6"] = [dict(row) for row in entries if not row["stale"]]
            station["ipv6_stale"] = [dict(row) for row in entries if row["stale"]]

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


class SwitchCheck:
    """Recheck an old private address after a different SSID gains a client.

    A sleeping station may ignore ICMP. Only repeated failed neighbour
    resolution on its original local interface is negative evidence.
    """
    def __init__(self):
        self.pending = {}
        self.checked = {}

    @staticmethod
    def _probe(dev, ip):
        return subprocess.Popen(["/bin/ping", "-I", dev, "-c", "1", "-W", "1", ip],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    @staticmethod
    def _failed():
        try:
            lines = subprocess.check_output(["/sbin/ip", "neigh", "show"], timeout=0.3,
                                            stderr=subprocess.DEVNULL).splitlines()
        except (OSError, subprocess.SubprocessError):
            return set()
        return {(f[2].decode(errors="replace"), f[0].decode(errors="replace"))
                for f in map(bytes.split, lines) if len(f) >= 4 and f[1] == b"dev" and f[-1] == b"FAILED"}

    def check(self, rows, addresses):
        now = time.time()
        current = {(ap, s["mac"], s["since"], s["slot"]): s for ap, s in rows
                   if s.get("since") and s.get("ssid") and len(s["mac"]) == 17
                   and s["mac"][0:2].lower() in PRIVATE_PREFIXES}
        self.checked = {k: v for k, v in self.checked.items() if k in current}
        candidates = {}
        for key, row in current.items():
            ap, _, since, _ = key
            for (peer, _, joined, _), other in current.items():
                if (ap == peer and other["ssid"] != row["ssid"] and since < joined
                        and 0 <= now - joined < 75 and joined > self.checked.get(key, 0)):
                    candidates[key] = max(joined, candidates.get(key, 0))
        if not candidates and not self.pending:
            return []
        addresses.enrich([current[k] for k in candidates])
        arp = {}
        for line in _lines("/proc/net/arp"):
            fields = line.split()
            if len(fields) == 6:
                ip, _, flags, mac, _, dev = fields
                arp[dev, ip] = (flags, mac.lower())
        failed = self._failed() if self.pending else set()
        lost = []
        for key, (dev, ip, process, retry, start) in list(self.pending.items()):
            if process.poll() is None:
                continue
            del self.pending[key]
            if key not in current or now - start > 90 or process.returncode != 1:
                continue
            # An old REACHABLE cache entry may outlive the switch. Give
            # Linux time to probe it, without counting stale as failure.
            if arp.get((dev, ip)) == ("0x2", key[1]) and now - start < 55:
                self.pending[key] = dev, ip, self._probe(dev, ip), False, start
                continue
            if ((dev, ip) not in failed or arp.get((dev, ip)) not in
                    (("0x0", key[1]), ("0x0", "00:00:00:00:00:00"))):
                continue
            if retry:
                lost.append(key)
            else:
                self.pending[key] = dev, ip, self._probe(dev, ip), True, start
        for key, joined in candidates.items():
            if len(self.pending) >= 4 or key in self.pending:
                continue
            row = current[key]
            ip = _ipv4(row.get("ip"))
            if not ip:
                continue
            scope = addresses._scopes.get(row.get("vlan"), [])
            devices = [dev for dev, addr in scope if ip in addr.network
                       and ip not in (addr.ip, addr.network.network_address, addr.network.broadcast_address)
                       and arp.get((dev, str(ip))) == ("0x2", key[1])]
            if len(devices) == 1:
                dev = devices[0]
                self.pending[key] = dev, str(ip), self._probe(dev, str(ip)), False, now
                self.checked[key] = joined
        return lost


PRIVATE_PREFIXES = frozenset(f"{n:02x}" for n in range(2, 256, 4))
