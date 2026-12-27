"""CAPWAP radio observations. No station list, packet payload or BSSID is exported.

AC100 1.4.3's private element managers distinguish local channel utilization,
a scan across channels and managed AP neighbors. See docs/rf-survey.md.
"""
from __future__ import annotations

import struct
import time

from . import capwap_control as cc

RSSI, AP_STATS, TRIGGER, NEIGHBORS, ACS = 0x53, 0x54, 0x58, 0x5D, 0x9C
TTL = 300


def advertised(message):
    """AP Join Request element 50, not the flags in our AC Join Response."""
    if (len(message) < cc.CONTROL_HEADER or cc.message_type(message) != cc.JOIN_REQUEST
            or int.from_bytes(message[13:15], "big") != len(message)-13):
        return {}
    fields = cc.elements(message)
    flags = [data for kind, data in fields if kind == 50]
    if (len(flags) != 1 or len(flags[0]) != 16 or
            sum(len(data)+4 for _, data in fields) != len(message)-cc.CONTROL_HEADER):
        return {}
    words = struct.unpack(">4I", flags[0])
    bits = dict(dcs=9, statistics=0x18, roaming=0x19, rrm=0x1b, scan=0x48)
    return {key: bool(words[i >> 5] & (1 << (i & 31))) for key, i in bits.items()}


def _check(ok):
    if not ok:
        raise ValueError("Invalid radio report")


def _load(number, busy, noise, current):
    # Percent, not hundredths or IEEE 802.11's 0..255 QBSS field.
    if not (1 <= number <= 8 and number in current and 0 <= busy <= 100):
        return {}
    channel = current[number].get("channel")
    if not channel:
        return {}
    data = dict(channel=channel, busy=busy)
    if -127 <= noise <= -10:
        data["noise"] = noise
    return {number: data}


def parse(kind, body, current):
    """Return only per-radio aggregates. Reject malformed variable tails in full."""
    if kind == RSSI:
        _check(len(body) >= 20)
        loads, noise, count = struct.unpack_from(">8s8sI", body)
        _check(count <= 400 and len(body) == 20+14*count)
        result = {}
        for i, signed in enumerate(struct.unpack("8b", noise)):
            # Unused radio slots in this eight-radio vector are zero filled.
            if signed or loads[i]:
                result.update(_load(i+1, loads[i], signed, current))
        return result
    if kind == AP_STATS:
        # AC100 cw_priv_ap_statistics_length, _parse and _dump. The packed
        # wire header is two bytes shorter than the in-memory structure.
        _check(len(body) >= 42)
        radios, wlans, cpus = body[:3]
        _check(radios <= 8 and wlans <= 64 and 1 <= cpus <= 8
               and len(body) == 42+32*radios+28*wlans)
        seen, result = set(), {}
        for i in range(radios):
            n, channel, noise, busy, retry, loss = struct.unpack_from(">BB6xbBBB", body, 42+32*i)
            _check(1 <= n <= 8 and n not in seen)
            seen.add(n)
            if not channel or current.get(n, {}).get("channel") != channel:
                continue
            row = _load(n, busy, noise, current).get(n)
            if row:
                if retry <= 100:
                    row["retry"] = retry
                if loss <= 100:
                    row["loss"] = loss
                result[n] = row
        return result
    if kind == TRIGGER:
        _check(len(body) >= 7)
        n, busy, noise, count = struct.unpack_from(">BBbI", body)
        _check(1 <= n <= 31 and count <= 200)
        pos, stations = 7, {}
        for _ in range(count):
            _check(pos+10 <= len(body) and body[pos+9] <= 12)
            mac, wlan, signal, band, size = struct.unpack_from(">6sBbBB", body, pos)
            pos += 10
            _check(pos + 9*size <= len(body))
            neighbors = []
            for _ in range(size):
                bss, rcpi, rsni, channel = struct.unpack_from(">6sBBB", body, pos)
                pos += 9
                if any(bss) and not bss[0] & 1 and channel and rcpi <= 220:
                    neighbors.append(dict(bssid=bss.hex(":"), rcpi=rcpi, channel=channel,
                                          rsni=rsni if rsni != 255 else None))
            if any(mac) and not mac[0] & 1 and wlan and -127 <= signal < 0:
                key = (mac.hex(":"), wlan)
                _check(key not in stations)
                stations[key] = neighbors
        _check(pos == len(body))
        result = _load(n, busy, noise, current)
        if result:
            result[n]["stations"] = stations
        return result
    if kind == NEIGHBORS:
        _check(len(body) >= 4)
        n, typ, count = struct.unpack_from(">BBH", body)
        _check(1 <= n <= 31 and count <= 32)
        pos, seen, peers = 4, set(), []
        for _ in range(count):
            _check(pos+8 <= len(body))
            mac, op, size = struct.unpack_from(">6sBB", body, pos)
            pos += 8
            _check(any(mac) and not mac[0] & 1 and mac not in seen and size <= 8
                   and pos+3*size <= len(body))
            seen.add(mac)
            for peer_radio, aux, level in struct.iter_unpack(">BBb", body[pos:pos+3*size]):
                if 1 <= peer_radio <= 31 and -125 <= level < 0:
                    peers.append(dict(mac=mac.hex(":"), radio=peer_radio, rssi=level))
            pos += 3*size
        _check(pos == len(body))
        return {n: dict(peers=peers, count=count, kind=typ)}
    if kind == ACS:
        _check(body and 0 < body[0] <= 56 and len(body) == 1+9*body[0])
        result, channels = {}, set()
        for channel, bss, load, reject in struct.iter_unpack(">BBBB5x", body[1:]):
            _check(1 <= channel <= 196 and channel not in channels)
            channels.add(channel)
            # This element does not identify a physical radio. Retain the
            # frequency band, never assume an arbitrary multi-radio binding.
            n = 1 if channel <= 14 else 2
            if 14 < channel < 32:
                continue
            # 0x9c's AC dump prints an unsigned load, unlike the percent
            # signs in 0x53 and 0x58. A byte below 101 proves no unit.
            result.setdefault(n, dict(channels=[]))["channels"].append(
                dict(channel=channel, bss=bss, load_raw=load, rejected=bool(reject)))
        return result
    return {}


def decode(message, current):
    """Parse the complete event before publishing anything, including nested sizes."""
    if (len(message) < cc.CONTROL_HEADER or cc.message_type(message) != cc.WTP_EVENT_REQUEST
            or int.from_bytes(message[13:15], "big") != len(message)-13):
        return []
    size, seen, records = cc.CONTROL_HEADER, set(), []
    try:
        for kind, value in cc.elements(message):
            size += len(value)+4
            if kind != cc.VENDOR_ELEMENT or value[:4] != cc.VENDOR_ID:
                continue
            _check(len(value) >= 10 and len(value)-10 == int.from_bytes(value[8:10], "big"))
            code = int.from_bytes(value[6:8], "big")
            for n, row in parse(code, value[10:], current).items():
                _check((code, n) not in seen)
                seen.add((code, n))
                records.append((code, n, row))
        _check(size == len(message))
    except (ValueError, struct.error):
        return []
    return records


class Monitor:
    """Memory-only observations owned by a single DTLS connection."""
    def __init__(self):
        # Callers retain only this opaque marker, never a DTLS session.
        self.epoch = object()
        self.advertised = {}
        self.data = {}
        self.recent = {}
        self.seen = {}

    def observe(self, message, current):
        now = time.monotonic()
        for code, n, values in decode(message, current):
            tag = code, n, cc.transaction_id(message)
            if now-self.recent.get(tag, -60) < 15:
                continue
            if len(self.recent) >= 128:
                self.recent.pop(next(iter(self.recent)))
            self.recent[tag] = now
            self.seen[code] = min(65535, self.seen.get(code, 0)+1)
            self.data[code, n] = (now, int(time.time()), values)

    def station_neighbors(self, number, channel, mac, wlan):
        record = self.data.get((TRIGGER, number))
        if not record or record[2]["channel"] != channel or not 0 <= time.monotonic()-record[0] < 30:
            return []
        return record[2]["stations"].get((mac, wlan), [])

    def snapshot(self, number, channel, peers):
        now = time.monotonic()
        result = {}
        for (code, n), (received, at, data) in sorted(self.data.items(), key=lambda row: row[1][0]):
            if n != number or not 0 <= now-received < TTL:
                continue
            row = dict(at=at, code=code, age=int(now-received), source="ap_report")
            if code == ACS:
                result["scan"] = dict(row, **data)
            elif code == NEIGHBORS:
                values = []
                for p in data["peers"]:
                    # Resolve a managed peer by reported AP MAC and radio ID.
                    # The channel_op byte is not a primary Wi-Fi channel.
                    peer = peers.get((p["mac"], p["radio"]))
                    item = dict(rssi=p["rssi"])
                    if peer:
                        item.update(peer)
                    values.append(item)
                result["neighbors"] = dict(row, count=data["count"], values=values)
            elif data.get("channel") == channel:
                result["current"] = dict(row, **{k: v for k, v in data.items() if k != "stations"})
        return result
