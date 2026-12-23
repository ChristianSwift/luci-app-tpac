"""Access point LED state."""
from __future__ import annotations

import logging

from . import capwap_control as cc

LOG = logging.getLogger(__name__)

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


def join_button(message):
    """TL-AC100 1.4.3: cw_wtp_capability_flag_parse reads four BE32s.
    _apmngr_pkt_join_req_listen checks word 2 bit 9 (0x556ac8).
    This indicates support only, never the current lock setting.
    """
    if cc.message_type(message) != cc.JOIN_REQUEST:
        return None
    flags = [v for kind, v in cc.elements(message) if kind == 50]
    if len(flags) != 1 or len(flags[0]) != 16:
        return None
    return bool(int.from_bytes(flags[0][8:12], "big") & 0x200)


def button_support(session):
    reported = getattr(session, "led_reports", {})
    if "locked" in reported:
        return reported["locked"] is not None, "status"
    flag = getattr(session, "join_button", None)
    return flag, "join" if flag is not None else "unknown"


class RadioLink:
    """Temporary overrides for the 2018 WTP. Never commit a radio profile/tag."""
    def __init__(self, session, on, config, networks, ids, *, restore=None):
        from . import control, radio, wifi_profile as wp
        self.session = session
        self.on = on
        self.expected = radio.expected(config) if on else {}
        self.networks = {}
        self.commands = []
        self.stopped = set()
        self.pending = None
        self.phase = "applying"
        self.since = None
        radios = [n for n in radio.expected(config) if restore is None or n in restore]
        self.fallback = None
        if not on and radios:
            # The V2 runs its basic/advanced config handlers even on admin-off.
            # Retain the values it compares on resume. Require an unchanged,
            # fully reported layout and keep admin-only as a one-shot fallback.
            preserve = bool(session.radio.reporting_slots and
                            session.radio.layout_matches(radio.expected(config), networks))
            def pause(keep):
                return [radio.request(n, dict(config[n], enabled=False), next(ids), preserve=keep)
                        for n in radios]
            LOG.info("LED pause preserve PHY settings: %s", preserve)
            self.commands.append(pause(preserve))
            if preserve:
                self.fallback = lambda: pause(False)
        if on:
            # This WTP serializes radio setup. Bring up the first BSS before
            # paying for the second radio, then replay remaining VLANs.
            slots = {n: control.radio_slots(networks, n) for n in radio.expected(config)}
            self.networks = {k: networks[k] for row in slots.values() for k in row}

            def add(slot):
                self.commands.append([control.legacy_psk(
                    wp.encode(wp.SLOT_BY_NAME[slot], next(ids), networks[slot]))])

            for n in radios:
                self.commands.append([radio.request(n, dict(config[n], enabled=True), next(ids))])
                if slots[n]:
                    add(slots[n].pop(0))
            for n in radios:
                for slot in slots[n]:
                    add(slot)

    def ack(self, data):
        tx = data.get("transaction")
        if not self.pending or tx not in self.pending:
            return False
        self.pending.remove(tx)
        if not self.pending:
            self.pending = None
        if data.get("code") != 0:
            self.phase = "failed"
        return True

    def step(self, now, *, led_confirmed):
        if self.pending is not None:
            return
        if self.fallback and (self.phase == "failed" or
                              (self.phase == "checking" and now - self.since > 45 and
                               any(self.session.radio.read(n, self.since) or
                                   self.session.radio.slots(n, self.since) for n in self.stopped))):
            LOG.warning("LED pause retry with admin-only commands")
            self.commands = [self.fallback()]
            self.fallback = None
            self.phase = "applying"
        if self.phase in ("failed", "paused", "restored"):
            return
        if self.commands:
            batch = self.commands[0]
            if self.session.queue_radio(*batch):
                self.commands.pop(0)
                if not self.on:
                    self.stopped.update(cc.elements(cmd)[0][1][0] for cmd in batch)
                self.pending = {cmd[12] for cmd in batch}
                self.since = now
            return
        self.phase = "checking"
        readings = self.session.radio
        if (led_confirmed and readings.reporting_slots and readings.layout_matches(self.expected, self.networks, self.since)
                and (self.on or not any(readings.read(n, self.since) for n in (1, 2)))):
            self.phase = "restored" if self.on else "paused"
        elif now - self.since > 90:
            self.phase = "failed"
