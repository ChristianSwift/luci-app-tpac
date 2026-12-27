"""Per-AP heartbeat and offline policy for the verified legacy binding."""
from __future__ import annotations

import struct
import time

from . import capwap_control as cc, control, fleet
from .fleet import require
from .radio_manager import BUSY

LIMITS = (20, 80)
DEFAULT_ECHO = 30
RSSI_PERIOD = 30  # V2 WTP default, independent of the Echo timer
UNSUPPORTED = "Connection settings are unavailable for this AP firmware"
BAD_INTERVAL = "AP keepalive must be between 20 and 80 seconds"
BAD_POLICY = "Invalid offline management setting"


# Existing controller template, not a claim about every AP's factory state.
STEERING = dict(enabled=True, threshold=20, difference=4, failures=10)
BAD_STEERING = "Invalid band steering settings"


def steering(value):
    if value is None:
        value = STEERING
    require(isinstance(value, dict) and value.keys() == STEERING.keys()
            and type(value["enabled"]) is bool, BAD_STEERING)
    for field, lo, hi in (("threshold", 2, 40), ("difference", 1, 8), ("failures", 0, 100)):
        require(type(value[field]) is int and lo <= value[field] <= hi, BAD_STEERING)
    return struct.pack(">HHIHHH4B", 37, 14, 0, 0, 0x3a, 4, int(value["enabled"]),
                       value["threshold"], value["difference"], value["failures"])


def validate(values, *, reset=False):
    fleet.fields(values, ("keepalive", "offline_selfmanage", "steering"))
    require(values)
    for key, value in values.items():
        if reset and value is None:
            continue
        if key == "steering":
            require(value is not None, BAD_STEERING)
            steering(value)
        elif key == "keepalive":
            require(type(value) is int and LIMITS[0] <= value <= LIMITS[1], BAD_INTERVAL)
        else:
            require(type(value) is bool, BAD_POLICY)


def _timers(seconds):
    # Firmware's private dialect uses element 12 for discovery / echo (seconds).
    return struct.pack(">HHBB", 12, 2, 20, seconds or DEFAULT_ECHO)


def _offline(enabled):
    # Vendor 60 also writes the RSSI reporting interval. Do not copy the
    # AC's 300 s into a 30 s WTP or the station survey will go stale.
    return struct.pack(">HHIHHH6I", 37, 34, 0, 0, 60, 24, int(bool(enabled)), RSSI_PERIOD, 0, 0, 0, 0)


def update(txid, changes):
    validate(changes, reset=True)
    payload = _offline(changes["offline_selfmanage"]) if "offline_selfmanage" in changes else b""
    if "steering" in changes:
        payload += steering(changes["steering"])
    if "keepalive" in changes:
        payload += _timers(changes["keepalive"])
    return cc.build(cc.CONFIG_UPDATE_REQUEST, txid, payload)


def for_join(ops, key):
    with ops.c._lock:
        if key in ops.c._adopted and ops.c.radios.supported(key):
            return ops.state["ap_maintenance"].get(key, {})
        return {}


class Connection:
    """Keep live requests and measured heartbeat intervals session-local."""

    def __init__(self):
        self.request = self.done = self.result = None
        self.last_contact = None
        self.last_echo = self.interval = self.echo_id = None
        self.ttl = 0

    def echo(self, message):
        if not control.is_well_formed(message):
            return
        txid = cc.transaction_id(message)
        if self.echo_id == txid:  # retransmission
            return
        now = time.monotonic()
        self.interval = round(now-self.last_echo, 1) if self.last_echo is not None else None
        self.last_echo, self.echo_id = now, txid

    def configure(self, reply, values):
        if not values:
            return reply
        validate(values)
        body = bytearray()
        for kind, data in cc.elements(reply):
            if kind == 12 and "keepalive" in values:
                body.extend(_timers(values["keepalive"]))
                self.ttl = 4 * values["keepalive"]
            else:
                body.extend(struct.pack(">HH", kind, len(data)) + data)
        if "offline_selfmanage" in values:
            body.extend(_offline(values["offline_selfmanage"]))
        if "steering" in values:
            body.extend(steering(values["steering"]))
        self.result = "sent"
        return cc.build(cc.CONFIG_STATUS_RESPONSE, cc.transaction_id(reply), bytes(body))

    def finish(self, status):
        try:
            self.result = self.done(status)
        finally:
            self.done = self.request = None


def link_state(session):
    link = getattr(session, "maintenance", None)
    return link if isinstance(link, Connection) else None


def session_ttl(session, default):
    link = link_state(session)
    return max(default, link.ttl) if link else default


def pending(session):
    link = link_state(session)
    return bool(link and link.request)


def recent(events):
    """Read the bounded, sanitized event ring once per inventory, newest first."""
    groups = {}
    for row in reversed(events):
        if row["event"] in ("dtls_established", "channel_timeout", "dtls_alert"):
            group = groups.setdefault(row["identity"], [])
            if len(group) < 4:
                group.append(dict(at=row["timestamp"], event=row["event"]))
    return groups


def describe(ops, key, history):
    c = ops.c
    if key not in c._adopted:
        return {}
    session = c.radios._link(key)
    conn = link_state(session)
    report = c._devices[key].get("last_report")
    last = int(report) if report else None
    if conn and conn.last_contact:
        last = max(last or 0, conn.last_contact)
    for event in history:
        if event["event"] != "channel_timeout":
            last = max(last or 0, event["at"])
            break
    age = max(0, int(time.time()) - last) if last else None
    supported = c.radios.supported(key) and not ops._error
    result = conn.result if conn else None
    if conn and conn.request:
        result = "pending"
    return dict(supported=supported, steering_default=STEERING.copy(), settings=ops.state["ap_maintenance"].get(key, {}).copy(),
                status=result, last_contact=last, since_contact=age,
                echo_interval=conn.interval if conn else None, history=history,
                offline_management=None)  # A command ACK is not a mode readback.


def apply(ops, data, source):
    c = ops.c
    changes = data.copy()
    key = changes.pop("identity", None)
    require(isinstance(key, str) and key in c._adopted, fleet.MISSING)
    validate(changes, reset=True)
    require(c.radios.supported(key), UNSUPPORTED)
    refusal = c.reboot_refusal(key)
    require(not refusal, refusal)
    session = c.radios._link(key)
    require(key not in c.radios.active and key not in c._joining and key not in c._links
            and key not in c.disconnects.active and key not in ops.state["blocked"]
            and c._apply_status_locked(key) == "confirmed"
            and session and session._legacy_radio and session._can_configure() and not session._push_queue
            and not session._wlan_rejected and not session.incomplete_join, BUSY)
    txid = next(c._txid_stream(key))
    conn = session.maintenance

    def complete(status):
        with c._lock:
            if key not in c._adopted or c.radios._link(key) is not session or not c.radios.supported(key):
                return "interrupted"
            # A timeout has an unknown outcome. Retain enough room to hear
            # further echoes even if the AP applied the longer interval.
            if "keepalive" in changes and status in ("confirmed", "timeout"):
                ttl = 4 * (changes["keepalive"] or DEFAULT_ECHO)
                conn.ttl = ttl if status == "confirmed" else max(ttl, conn.ttl)
                conn.last_echo = conn.interval = conn.echo_id = None
            if status == "confirmed":
                policies = ops.state["ap_maintenance"].copy()
                entry = policies.get(key, {}).copy()
                for field, value in changes.items():
                    if value is None:
                        entry.pop(field, None)
                    else:
                        entry[field] = value
                if entry:
                    policies[key] = entry
                else:
                    policies.pop(key, None)
                try:
                    ops._save_control("ap_maintenance", source, details=dict(targets=[key], outcome=status),
                                      ap_maintenance=policies)
                except (OSError, ValueError):
                    status = "unsaved"
            title = {"confirmed": "AP accepted connection settings", "failed": "AP rejected connection settings",
                     "timeout": "Connection settings confirmation timed out",
                     "unsaved": "AP accepted connection settings but storage failed"}[status]
            c.record(key, "maintenance_" + status, title, dict(transaction=txid))
            return status

    # Publish the callback before the request is visible to the DTLS loop.
    conn.done = complete
    conn.request = update(txid, changes)
    return dict(ok=True, status="pending", transaction=txid)
