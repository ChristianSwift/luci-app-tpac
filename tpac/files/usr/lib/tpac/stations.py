"""Wi-Fi clients reported by access points."""
from __future__ import annotations

from pathlib import Path
import struct
import threading
import time
import uuid
from typing import Callable

from . import capwap_control as cc

STA_ASSOC, STA_DISASSOC, STA_IP, STA_STATS = 2, 3, 0x4D, 0x52
STATS_ENTRY = 38
STATION_TTL = 3600.0
DISASSOC_GRACE = 180.0
SILENT_AFTER = 120.0
EXPLICIT_GRACE = 10.0
# The V2 sends per-WLAN counts and station RSSI on independent timers.
# Pair a signal list with the preceding inventory within one WLAN cycle.
INVENTORY_SKEW = 35.0
SIGNAL_GAP = 330.0  # Some V2s send type 51 only once every five minutes.


def bridge_activity(interface):
    """Read the Linux bridge FDB once, without probing individual stations."""
    if not interface or "/" in interface or interface in (".", ".."):
        return {}
    # Linux __fdb_entry has a 16-byte ABI, with age in USER_HZ (centiseconds).
    entry = struct.Struct("=6sBBIB3x")
    try:
        with (Path("/sys/class/net") / interface / "brforward").open("rb") as stream:
            raw = stream.read(4096 * entry.size)
    except OSError:
        return {}
    if len(raw) % entry.size:
        return {}
    rows = {}
    for mac, low, local, ticks, high in entry.iter_unpack(raw):
        port = low | high << 8
        if local or not port or mac[0] & 1:
            continue
        key = mac.hex(":")
        # Duplicate MACs may represent different VLANs. Do not guess.
        rows[key] = None if key in rows else (port, ticks / 100)
    return rows


def _mac(raw: bytes) -> str:
    return ":".join(f"{b:02x}" for b in raw)


def legacy_rssi(message: bytes):
    """AP1308GI V2 element 51 reports MAC and RSSI per radio, without a WLAN ID."""
    if (len(message) < cc.CONTROL_HEADER + 9 or cc.message_type(message) != cc.WTP_EVENT_REQUEST
            or int.from_bytes(message[13:15], "big") != len(message) - 13):
        return None
    kind, length, number, count = struct.unpack_from(">HHBI", message, cc.CONTROL_HEADER)
    if (kind != 51 or number not in (1, 2) or count > 1000 or length != 5 + 7 * count
            or len(message) != cc.CONTROL_HEADER + 4 + length):
        return None
    signals = {}
    for addr, rssi in struct.iter_unpack(">6sb", message[cc.CONTROL_HEADER + 9:]):
        mac = _mac(addr)
        if addr[0] & 1 or not any(addr) or mac in signals or not -127 <= rssi < 0:
            return None
        signals[mac] = rssi
    return number, signals


def parse(message: bytes) -> list[dict]:
    events: list[dict] = []
    if cc.message_type(message) != cc.WTP_EVENT_REQUEST:
        return events
    for ptype, data in cc.vendor_payloads(message):
        if ptype in (STA_ASSOC, STA_DISASSOC) and len(data) >= 8:
            event = {"op": "assoc" if ptype == STA_ASSOC else "disassoc",
                     "radio": data[0], "wlan": data[1], "mac": _mac(data[2:8])}
            if ptype == STA_ASSOC:
                event["rssi"] = None
                if len(data) >= 16 and 16 + int.from_bytes(data[12:16], "big") == len(data):
                    event["rssi"] = int.from_bytes(data[8:12], "big", signed=True)
            events.append(event)
        elif ptype == STA_IP and len(data) >= 15 and data[10] == 1:
            events.append({"op": "ip", "mac": _mac(data[4:10]), "ip": ".".join(str(b) for b in data[11:15])})
        elif ptype == STA_STATS and len(data) >= 4:
            count = int.from_bytes(data[:4], "big")
            if count <= 200 and len(data) == 4 + STATS_ENTRY * count:
                for i in range(count):
                    start = 4 + STATS_ENTRY * i
                    mac, radio, wlan, rssi, rate, up, down, tx, rx = struct.unpack_from(
                        ">6sBB2xbxH8xIIII", data, start)
                    if (not any(mac) or mac[0] & 1 or not 1 <= radio <= 8 or not 1 <= wlan <= 8):
                        continue
                    # 0x52 sends throughput in Kbit/s and interval increments
                    # in KBytes. They are neither PHY rates nor cumulative totals.
                    sample = dict(negotiated_mbps=rate, uplink_kbps=up, downlink_kbps=down,
                                  uploaded_kbytes=tx, downloaded_kbytes=rx)
                    events.append(dict(op="seen", mac=_mac(mac), radio=radio, wlan=wlan,
                                       rssi=rssi if -127 <= rssi < 0 else None, ap_sample=sample))
    return events


class LegacyAssociations:
    """AP1308GI V2 requests admission before the client has joined."""

    def __init__(self):
        self.pending = {}
        self.surveys = {}
        self.unreachable = {}

    def lost_neighbor(self, number, mac):
        # Some APs repeat both the count and the old private MAC after a
        # switch. Do not undo a confirmed NUD failure with a stale list.
        self.surveys.pop(number, None)
        self.unreachable.setdefault(number, set()).add(mac)

    def activity(self, message, readings, networks, now):
        """A signal alone can refresh known clients but cannot establish a slot.

        On warm JOIN the AP need not repeat admission. Require two independent
        rounds, each with a fresh, complete type 45 report and a single occupied
        WLAN covering the entire type 51 list. Never guess between guest and LAN.
        """
        survey = legacy_rssi(message)
        if survey is None:
            self.surveys.clear()
            return []
        number, signals = survey
        blocked = self.unreachable.get(number, set())
        blocked.intersection_update(signals)
        previous = self.surveys.pop(number, None)
        slot = None
        counts = readings.slots(number)
        if (not signals or not counts or sum(counts.values()) != len(signals)
                or not readings.complete(number, networks)):
            return []
        occupied = [k for k, total in counts.items() if total]
        if len(occupied) == 1:
            txid = cc.transaction_id(message)
            candidate = occupied[0]
            reported = readings.bsses[number][0]
            recent = 0 <= now - reported <= INVENTORY_SKEW
            if previous:
                stamp, last_tx, last_slot, last_macs, last_report = previous
                if (candidate == last_slot and signals.keys() == last_macs and now - stamp <= SIGNAL_GAP
                        and readings.continuous_counts(number, last_report)):
                    if reported == last_report:
                        # Another 51 can arrive before the next 45. Keep the
                        # first sample but never count one inventory twice.
                        self.surveys[number] = previous
                    elif (recent and stamp < reported and now - stamp >= 10
                          and 10 <= reported - last_report <= SIGNAL_GAP + INVENTORY_SKEW and txid != last_tx):
                        slot = candidate
            if recent and number not in self.surveys:
                self.surveys[number] = now, txid, candidate, set(signals), reported
        return [dict(op="signal", mac=mac, radio=number, rssi=rssi, wlan=slot)
                for mac, rssi in signals.items() if mac not in self.pending and mac not in blocked]

    def confirmed(self, message, events, now):
        self.pending = {mac: item for mac, item in self.pending.items() if item[0] > now}
        out = []
        for event in events:
            mac = event["mac"]
            if event["op"] in ("assoc", "disassoc"):
                self.surveys.clear()
            if event["op"] == "assoc":
                self.pending[mac] = (now + 15, event)
                continue
            if event["op"] == "disassoc":
                pending = self.pending.get(mac)
                if not pending or all(pending[1].get(k) == event.get(k) for k in ("radio", "wlan")):
                    self.pending.pop(mac, None)
            elif event["op"] in ("seen", "ip") and mac in self.pending:
                out.append(self.pending.pop(mac)[1])
            out.append(event)
        for kind, data in cc.vendor_payloads(message):
            # Station information follows the request only after association.
            if kind == 73 and len(data) == 101:
                mac = _mac(data[41:47])
                if mac in self.pending:
                    out.append(self.pending.pop(mac)[1])
        for event in out:
            if event["op"] == "assoc" and event.get("radio") in self.unreachable:
                self.unreachable[event["radio"]].discard(event["mac"])
        return out


def unlisted_clients(device):
    """Return only the gap in a verified inventory. Never invent station records."""
    if (device.get("status") != "adopted" or not device.get("connected")
            or device.get("apply_status") != "confirmed"):
        return {}
    known = {}
    for station in device.get("stations", ()):
        slot = station.get("slot")
        if not slot:
            return {}
        known[slot] = known.get(slot, 0) + 1
    missing = {}
    for row in device.get("radio_status") or ():
        n = row["radio_id"]
        if n not in (1, 2) or not row.get("counts_stable"):
            continue
        counts = {s["slot"]: s.get("reported_clients") for s in row.get("ssids", ())}
        if (not counts or any(type(c) is not int or not known.get(slot, 0) <= c <= 256
                              for slot, c in counts.items())
                or any(slot.startswith(f"radio{n}_") and slot not in counts for slot in known)):
            continue
        gap = sum(c - known.get(slot, 0) for slot, c in counts.items())
        if gap:
            missing[str(n)] = gap
    return missing


class StationTable:

    def __init__(self, ttl: float = STATION_TTL, clock: Callable[[], float] = time.monotonic) -> None:
        self._ttl = ttl
        self._clock = clock
        self._wall = time.time
        self._by_ap: dict[str, dict[str, dict]] = {}
        self._last_ip: dict[str, str] = {}
        self._lock = threading.Lock()

    def apply(self, identity: str, events: list[dict], epoch=None, *, rejoined=None) -> list[dict]:
        with self._lock:
            return self._apply(identity, events, epoch, rejoined)

    def association(self, identity, mac, epoch):
        """Only a live AP observation can authorize a command. Ignore the departure grace period."""
        with self._lock:
            entry = self._by_ap.get(identity, {}).get(mac)
            if (epoch is not None and entry and entry.get("_epoch") is epoch and not entry.get("left")
                    and 0 <= self._clock() - entry["_observed"] <= SILENT_AFTER):
                return {k: entry.get(k) for k in ("session", "radio", "wlan", "_observed")}
        return None

    def has_session(self, identity, mac, session):
        """Keep a prior command idempotent across a quiet interval with no fresh RSSI."""
        with self._lock:
            return self._by_ap.get(identity, {}).get(mac, {}).get("session") == session

    def _apply(self, identity: str, events: list[dict], epoch=None, rejoined=None) -> list[dict]:
        table = self._by_ap.setdefault(identity, {})
        now = self._clock()
        changes: list[dict] = []
        for event in events:
            mac, op = event["mac"], event["op"]
            if op == "disassoc":
                entry = table.get(mac)
                # A delayed leave for the previous radio must not tear down a new association.
                if entry and any(event.get(k) and entry.get(k) and event[k] != entry[k]
                                 for k in ("radio", "wlan")):
                    continue
                if entry is not None and (not entry.get("left") or entry["left"].get("silent")):
                    entry["left"] = {"at": self._wall(), "radio": event["radio"], "wlan": event["wlan"]}
                continue
            entry = table.get(mac)
            if entry and entry.get("left") and not entry["left"].get("silent") and op != "assoc":
                # An IP notification or delayed statistics alone do not confirm a new association.
                continue
            if op == "signal":
                if entry and (entry.get("radio") != event["radio"] or
                              (event.get("wlan") and entry.get("wlan") != event["wlan"])):
                    # Conflicting evidence revokes write eligibility even if
                    # the old station remains visible during a transition.
                    entry["_epoch"] = None
                elif entry:
                    entry.update(rssi=event["rssi"], signal_at=int(self._wall()), heard=now, left=None)
                    # LegacyAssociations only supplies a WLAN after two
                    # matching, independent station and inventory reports.
                    if epoch is not None and entry.get("_epoch") is not epoch and event.get("wlan"):
                        entry.update(_epoch=epoch, session=uuid.uuid4().hex, associated_at=int(self._wall()))
                    if entry.get("_epoch") is epoch:
                        entry["_observed"] = now
                continue
            if entry is None:
                entry = table[mac] = {"mac": mac, "radio": None, "wlan": None, "rssi": None,
                                      "ip": None, "since": None, "first_seen": int(self._wall())}
            # Preserve positive evidence even when the client returns before
            # the departure grace period elapses. A poll, an epoch change
            # or a repeated association alone does not prove a reconnect.
            if (rejoined is not None and op == "assoc" and epoch is not None
                    and entry.get("_epoch") is epoch and entry.get("session") and entry.get("left")
                    and not entry["left"].get("silent") and event.get("radio") and event.get("wlan")
                    and (entry["radio"], entry["wlan"]) == (event["radio"], event["wlan"])):
                rejoined.append((mac, event["radio"], event["wlan"]))
            if op in ("assoc", "seen") and event.get("radio"):
                # A fresh confirmed association can reuse the same slot without
                # a preceding leave. Periodic signal/statistics reports cannot.
                if (op == "assoc" or entry.get("_epoch") is not epoch or not entry.get("session")
                        or (entry.get("radio"), entry.get("wlan")) != (event["radio"], event["wlan"])):
                    entry.update(session=uuid.uuid4().hex, associated_at=int(self._wall()))
                    entry.pop("_sample", None)
                entry.update(_epoch=epoch, _observed=now)
                entry["signal_at"] = int(self._wall()) if event.get("rssi") is not None else None
            if op == "assoc":
                others = [other.pop(mac) for other_identity, other in self._by_ap.items()
                          if other_identity != identity and mac in other]
                sessions = [e[key] for e in [entry, *others] for key in ("since", "first_seen") if e.get(key)]
                entry.update(radio=event["radio"], wlan=event["wlan"], rssi=event["rssi"], left=None)
                entry["since"] = min(sessions, default=int(self._wall()))
            elif op == "seen" and event.get("radio"):
                entry.update(radio=event["radio"], wlan=event["wlan"], rssi=event["rssi"], left=None)
                if event.get("ap_sample"):
                    entry["_sample"] = (now, epoch, entry["session"], dict(event["ap_sample"], at=int(self._wall())))
            elif op == "ip":
                entry["ip"] = event["ip"]
                entry["left"] = None
                if self._last_ip.get(mac) != event["ip"]:
                    self._last_ip[mac] = event["ip"]
                    changes.append({"mac": mac, "ip": event["ip"]})
            entry["heard"] = now
        return changes

    def refresh_inventory(self, identity, number, counts, owners, stamp, changed):
        """Keep a known station on a continuously occupied singleton VLAN slot."""
        with self._lock:
            table = self._by_ap.get(identity, {})
            for slot, count in counts.items():
                if count != 1:
                    continue
                candidates = [e for e in table.values()
                              if e.get("radio") == number and e.get("wlan") == slot]
                if len(candidates) != 1:
                    continue
                entry = candidates[0]
                if owners.get(entry["mac"]) != identity or not entry.get("since"):
                    continue
                if entry.get("left") and not entry["left"].get("silent"):
                    continue
                # Allow the first inventory after association. Later changes
                # cannot revive an old session using anonymous counts alone.
                if entry["heard"] < stamp <= self._clock() and changed <= entry["heard"] + 60:
                    entry.update(heard=stamp, left=None)

    def refresh_activity(self, rows, ap_macs, owners):
        """Extend known Wi-Fi sessions only. Explicit disassociation wins."""
        now = self._clock()
        with self._lock:
            for identity, base in ap_macs.items():
                uplink = rows.get(base.lower())
                if not uplink:
                    continue
                for mac, entry in self._by_ap.get(identity, {}).items():
                    if owners.get(mac) != identity or entry.get("radio") is None:
                        continue
                    if entry.get("left") and not entry["left"].get("silent"):
                        continue
                    record = rows.get(mac.lower())
                    if not record or record[0] != uplink[0] or not 0 < record[1] < SILENT_AFTER:
                        continue
                    heard = now - record[1]
                    if heard > entry["heard"]:
                        entry["heard"] = heard
                        entry["left"] = None

    def snapshot(self, identity: str) -> list[dict]:
        with self._lock:
            return self._snapshot(identity)

    def departures(self, grace_of: Callable[[str], float] = lambda mac: DISASSOC_GRACE) -> list[dict]:
        with self._lock:
            now = self._wall()
            out = []
            for identity, table in self._by_ap.items():
                for mac, entry in list(table.items()):
                    left = entry.get("left")
                    if not left:
                        continue
                    grace = grace_of(mac)
                    if not left.get("silent") and grace == DISASSOC_GRACE:
                        grace = EXPLICIT_GRACE
                    if now - left["at"] >= grace:
                        del table[mac]
                        out.append({"identity": identity, "mac": mac, "radio": left["radio"],
                                    "wlan": left["wlan"], "left_at": left["at"]})
            return out

    def _snapshot(self, identity: str) -> list[dict]:
        table = self._by_ap.get(identity, {})
        now = self._clock()
        for mac in [m for m, e in table.items() if now - e["heard"] > self._ttl]:
            del table[mac]
        for entry in table.values():
            silent = now - entry["heard"]
            if entry.get("left") is None and silent > SILENT_AFTER:
                entry["left"] = {"at": self._wall() - silent, "radio": entry["radio"], "wlan": entry["wlan"], "silent": True}
        def stats(entry):
            if entry.get("_sample") and entry.get("left") is None:
                stamp, epoch, session, reading = entry["_sample"]
                if (entry.get("_epoch") is epoch and entry.get("session") == session
                        and 0 <= now-stamp < SILENT_AFTER):
                    return {"ap_sample": dict(reading)}
            return {}

        return [
            {**{k: v for k, v in entry.items() if k not in ("heard", "left", "_epoch", "_observed", "_sample")},
             **stats(entry),
             "last_activity": int(self._wall() - max(0, now-entry["heard"])),
             "slot": f"radio{entry['radio']}_wlan{entry['wlan']}" if entry["radio"] is not None else None}
            for entry in sorted(table.values(), key=lambda e: e["mac"])
        ]

    def last_ips(self) -> dict[str, str]:
        with self._lock:
            return dict(self._last_ip)

    def listed(self, owners: dict[str, str]) -> dict[str, tuple[str, dict]]:
        with self._lock:
            out: dict[str, tuple[str, dict]] = {}
            for identity, table in self._by_ap.items():
                for mac, entry in table.items():
                    if owners.get(mac, identity) == identity:
                        out.setdefault(mac, (identity, entry))
            return out

    def export(self) -> dict[str, list[dict]]:
        with self._lock:
            return {
                identity: [{k: e.get(k) for k in ("mac", "radio", "wlan", "rssi", "ip", "since", "first_seen", "signal_at", "associated_at", "session")}
                           for e in table.values() if e.get("left") is None]
                for identity, table in self._by_ap.items() if table
            }

    def load(self, data: dict[str, list[dict]]) -> None:
        with self._lock:
            now = self._clock()
            for identity, entries in data.items():
                table = self._by_ap.setdefault(identity, {})
                for entry in entries:
                    if entry.get("mac"):
                        table[entry["mac"]] = {"first_seen": int(self._wall()), **entry, "left": None, "heard": now}

    def load_last_ips(self, last_ip: dict[str, str]) -> None:
        with self._lock:
            self._last_ip = dict(last_ip)

    def forget(self, identity: str) -> None:
        with self._lock:
            self._by_ap.pop(identity, None)

    def forget_client(self, mac: str) -> None:
        with self._lock:
            for table in self._by_ap.values():
                table.pop(mac, None)
            self._last_ip.pop(mac, None)
