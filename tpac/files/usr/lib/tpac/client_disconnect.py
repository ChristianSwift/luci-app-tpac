"""Single-client administrator requests bound to an adopted AP's current association."""
from __future__ import annotations

from dataclasses import dataclass, field
import logging
import time

from . import capwap_control as cc, maintenance, radio
from .fleet import require
from .radio_manager import BUSY

LOG = logging.getLogger("tpac.client_disconnect")
UNAVAILABLE = "Not verified for this AP and firmware"
STALE_CLIENT = "Client has changed access point or session"
QUEUE_SECONDS = 3
OBSERVE_SECONDS = 15


@dataclass
class Request:
    mac: str
    ap: str
    session: str
    epoch: object
    number: int
    wlan: int
    ssid: str
    state: str = "queued"
    transaction: int | None = None
    result: int | None = None
    at: int = field(default_factory=lambda: int(time.time()))
    deadline: float = field(default_factory=lambda: time.monotonic() + QUEUE_SECONDS)

    def status(self):
        return dict(ap=self.ap, radio=self.number, state=self.state, at=self.at, result=self.result)


class Disconnects:
    """API calls enqueue only. Controller maintenance owns the one and only send."""

    def __init__(self, controller):
        self.c = controller
        self.active = {}  # AP -> in-flight request
        self.last = {}    # MAC -> latest outcome, retained while that association is current
        self.prune_at = 0

    def supported(self, key):
        device = self.c._devices.get(key, {})
        return tuple(device.get(k) for k in ("model", "hardware", "firmware")) == radio.MODEL

    def _target(self, mac, key, session):
        c = self.c
        require(isinstance(key, str) and isinstance(session, str) and session and
                c._client_ap.get(mac) == key and key in c._adopted, STALE_CLIENT)
        s = c._sessions.get(c._remote_for(key))
        now = time.monotonic()
        require(s and s.established and c._devices[key].get("status") == "adopted"
                and c._ip_identity.get(s.remote[0], key) == key
                and now - s.last_seen <= maintenance.session_ttl(s, c._control_ttl), STALE_CLIENT)
        entry = c._stations.association(key, mac, s.station_epoch)
        require(entry and entry["session"] == session, STALE_CLIENT)
        require(self.supported(key) and s._legacy_radio and s._firmware == radio.MODEL[2]
                and s._hardware == radio.MODEL[1] and s._ap_mac and s._ap_mac == c._ap_mac(key), UNAVAILABLE)
        number, wlan = entry["radio"], entry["wlan"]
        network = c._networks_for_identity(key).get(f"radio{number}_wlan{wlan}")
        require(number in (1, 2) and network and bytes.fromhex(mac.replace(":", "")) != s._ap_mac, STALE_CLIENT)
        counts = s.radio.slots(number, after=entry["_observed"])
        require(counts is None or counts.get(wlan, 0) > 0, STALE_CLIENT)
        # An admission on either the same or another AP may still be in flight.
        for peer in c._sessions.values():
            pending = peer._associations.pending.get(mac) if peer.established else None
            require(not pending or pending[0] <= now, STALE_CLIENT)
        return s, number, wlan, network.ssid

    def _ready(self, key, s):
        c = self.c
        return (key not in c._joining and key not in c._links and key not in c.radios.active
                and not c.operations.queue.locked(key) and s.can_update_pair() and not s._push_queue
                and not s._wlan_rejected and not s.incomplete_join)

    def latest(self, mac, session=None):
        with self.c._lock:
            item = self.last.get(mac)
            if item and (item.session == session or time.monotonic() <= item.deadline + 30):
                return item.status()
        return None

    def describe(self, row):
        mac, key, session = row.get("mac"), row.get("ap"), row.get("session")
        with self.c._lock:
            item = self.last.get(mac)
            status = self.latest(mac, session)
            available = False
            if row.get("online") and (not item or item.session != session) and key not in self.active:
                try:
                    s, *_ = self._target(mac, key, session)
                    available = self._ready(key, s)
                except ValueError:
                    pass
            return dict(disconnect_supported=self.supported(key), disconnect_available=available, disconnect=status)

    def request(self, mac, key, session):
        with self.c._lock:
            s, number, wlan, ssid = self._target(mac, key, session)
            item = self.last.get(mac)
            if item and item.session == session and item.ap == key:
                return dict(ok=True, duplicate=True, disconnect=item.status())
            require(key not in self.active and self._ready(key, s), BUSY)
            item = Request(mac, key, session, s.station_epoch, number, wlan, ssid)
            self.active[key] = self.last[mac] = item
            return dict(ok=True, duplicate=False, disconnect=item.status())

    def _record(self, item, state):
        item.state = state
        if state != "sent" and self.active.get(item.ap) is item:
            del self.active[item.ap]
        self.c.record(item.mac, "client_disconnect", "Administrator disconnect",
                      dict(ap=item.ap, ssid=item.ssid, radio=item.number, state=state, code=item.result))

    def tick(self):
        now = time.monotonic()
        for key, item in list(self.active.items()):
            if item.state != "queued":
                if now > item.deadline:
                    self._record(item, "unconfirmed")
                continue
            try:
                s, number, wlan, ssid = self._target(item.mac, key, item.session)
                require(now <= item.deadline and s.station_epoch is item.epoch and self._ready(key, s)
                        and (number, wlan, ssid) == (item.number, item.wlan, item.ssid), STALE_CLIENT)
            except ValueError:
                self._record(item, "cancelled")
                continue
            item.transaction = next(self.c._txid_stream(key))
            message = cc.delete_station(item.transaction, number, bytes.fromhex(item.mac.replace(":", "")))
            item.deadline = now + OBSERVE_SECONDS
            # Never use the configuration retry queue, including after an ambiguous write failure.
            item.state = "sent"
            try:
                s._send_control(message)
            except Exception:
                # The session may close while the transport is writing.
                # Never retry an ambiguous failure or stop the AP service.
                LOG.exception("Sending station request to %s failed", key)
                self._record(item, "unconfirmed")
            else:
                self._record(item, "sent")
        if self.last and now >= self.prune_at:
            self.prune_at = now + 60
            for mac, item in list(self.last.items()):
                if now <= item.deadline + 60:
                    continue
                if not self.c._stations.has_session(item.ap, mac, item.session):
                    del self.last[mac]

    def ack(self, key, data):
        item = self.active.get(key)
        if (item and item.state == "sent" and data["epoch"] is item.epoch
                and data["transaction"] == item.transaction and time.monotonic() <= item.deadline):
            item.result = data["code"]
            if item.result == 0:
                item.state = "accepted"  # The WTP forwarded the command to its Wi-Fi module.
            else:
                self._record(item, "rejected")
        elif not item:
            # A leave event can arrive before its ACK. Preserve the result
            # without overwriting the later observed state.
            for item in self.last.values():
                if (item.ap == key and item.epoch is data["epoch"] and item.transaction == data["transaction"]
                        and item.result is None and item.state in ("left", "reconnected", "roamed")
                        and time.monotonic() <= item.deadline):
                    item.result = data["code"]
                    break

    def observe(self, key, epoch, events):
        now = time.monotonic()
        for event in events:
            item = self.last.get(event["mac"])
            if not item or item.state not in ("sent", "accepted", "left") or now > item.deadline:
                continue
            if event["op"] == "disassoc" and item.state != "left" and key == item.ap and epoch is item.epoch:
                if (event["radio"], event["wlan"]) == (item.number, item.wlan):
                    self._record(item, "left")
            elif event["op"] == "assoc":
                current = self.c._stations.association(key, item.mac, epoch)
                if current and current["session"] != item.session:
                    self._record(item, "reconnected" if key == item.ap else "roamed")
