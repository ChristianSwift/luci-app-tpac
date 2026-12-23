"""Access point LED state."""
from __future__ import annotations

from . import capwap_control as cc

LED_STATUS = 0x38
STATES = {0: "off", 1: "on"}


def parse(message: bytes) -> str | None:
    if cc.message_type(message) != cc.ECHO_REQUEST:
        return None
    for ptype, data in cc.vendor_payloads(message):
        if ptype == LED_STATUS and len(data) == 4:
            return STATES.get(int.from_bytes(data, "big"))
    return None


# TL-AC100 1.4.3 apmngr_pkt_config_update_request_pkt_send
SYNC, BUTTON = 0x6f, 0xa4
DEFAULTS = dict(sync=False, timer=False, start="08:00", stop="22:00",
                start_day=-1, stop_day=-1, locked=False)


def validate(options):
    import re
    if not isinstance(options, dict) or not options or options.keys() - DEFAULTS.keys():
        raise ValueError("Invalid LED policy")
    for key, value in options.items():
        if type(value) is not type(DEFAULTS[key]):
            raise ValueError("Invalid LED policy")
        if key.endswith("_day") and not -1 <= value <= 6:
            raise ValueError("Invalid weekday")
        if key in ("start", "stop") and not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value, re.ASCII):
            raise ValueError("Invalid time")
    p = {**DEFAULTS, **options}
    if p["timer"] and p["start"] == p["stop"] and (
            -1 in (p["start_day"], p["stop_day"]) or p["start_day"] == p["stop_day"]):
        raise ValueError("Overlapping LED times")
    return p


def latest(p, now):
    from datetime import timedelta
    def event(key):
        h, m = map(int, p[key].split(":"))
        at = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if at > now:
            at -= timedelta(days=1)
        day = p[key + "_day"]
        if day >= 0:
            at -= timedelta(days=(at.weekday() - day) % 7)
        return at.isoformat(), key == "start"
    return max(event("start"), event("stop"))


def command(txid, kind, value):
    import struct
    data = struct.pack(">IHHHI", 0, 0, kind, 4, value)
    return cc.build(cc.CONFIG_UPDATE_REQUEST, txid, struct.pack(">HH", 37, len(data)) + data)


def reports(message):
    for kind, data in cc.vendor_payloads(message):
        value = int.from_bytes(data, "big")
        if len(data) != 4:
            continue
        if kind == BUTTON:
            yield "locked", bool(value) if value in (0, 1) else None
        if kind == SYNC and value in (1, 3):
            yield "sync", value == 3
