"""Access point control session."""
from __future__ import annotations

import logging
import re
import time
from pathlib import Path
from typing import Callable

from . import capwap_control
from . import config_file
from . import control
from . import radio
from . import rf_reports
from . import led
from . import maintenance
from . import stations
from . import upgrade
from . import wifi_profile as wp

LOG = logging.getLogger("tpac.dtls")


CONFIG_RETRY_SECONDS = 3.0
CONFIG_RETRIES = 5
VERIFY_SECONDS = 75

SendBack = Callable[[bytes], None]


class DtlsSession:

    def __init__(
        self,
        remote: tuple[str, int],
        certificate: Path,
        key: Path,
        send_back: SendBack,
        local_ip: str | bytes = "",
        networks_for: Callable[[], dict | None] | None = None,
        country: str | None = None,
        on_wlan_confirmed: Callable[[str], None] | None = None,
        on_country_confirmed: Callable[[], None] | None = None,
        on_wlan_sent: Callable[[str], None] | None = None,
        on_wlan_failed: Callable[[str, int], None] | None = None,
        on_event: Callable[..., None] | None = None,
        on_stations: Callable[[list[dict]], None] | None = None,
        on_led: Callable[[str], None] | None = None,
        on_report: Callable[[], None] | None = None,
        ap_mac: bytes | None = None,
        ac_identity=None,
        hardware: str = "",
        firmware: str = "",
        radio_for: Callable | None = None,
        port_vlans_for: Callable[[], list[int] | None] | None = None,
        maintenance_for: Callable[[], dict] | None = None,
    ) -> None:
        from .dtls import DtlsServer

        self._radio_for = radio_for
        self.radio = radio.Readings()
        self._port_vlans_for = port_vlans_for
        self._maintenance_for = maintenance_for
        self.maintenance = maintenance.Connection()
        self._hardware = hardware
        self._firmware = firmware
        self._legacy_radio = False
        self._radio_reports: dict[int, tuple[int, int]] = {}
        self._wait_radios = False
        self._verify_started = None
        self.incomplete_join = False
        self._verify_pair = False
        self._associations = stations.LegacyAssociations()
        self._admission_log = {}
        self.station_epoch = object()
        self.remote = remote
        self.last_seen = time.monotonic()
        self.records_in = 0
        self.records_out = 0
        self.established = False
        self._reset_txid: int | None = None
        self._clear_txid: int | None = None
        self._factory_reset: tuple[int | None, int] | None = None
        self._upload: upgrade.Upload | None = None
        self._upload_start = False
        self._upgrade_reset_txid: int | None = None
        self._send_back = send_back
        self._server = DtlsServer(certificate.read_bytes(), key.read_bytes(), remote)
        self._local_ip = local_ip
        self._networks_for = networks_for or (lambda: None)
        self._on_wlan_confirmed = on_wlan_confirmed or (lambda slot: None)
        self._on_country_confirmed = on_country_confirmed or (lambda: None)
        self._on_event = on_event or (lambda event, title, data=None: None)
        self._on_stations = on_stations or (lambda events: None)
        self.led_reports = {}
        self._on_led = on_led or (lambda state: None)
        self._on_report = on_report or (lambda: None)
        self._on_wlan_sent = on_wlan_sent or (lambda slot: None)
        self._on_wlan_failed = on_wlan_failed or (lambda slot, code: None)
        self._ac_identity = ac_identity
        self._country, self._ap_mac = country, ap_mac
        networks = self._networks_for()
        self._sync = None
        self._tag_pending = False
        self._wlan_rejected = False
        self._config = control.ConfigSequence(
            local_ip, country=country, networks=networks, ap_mac=ap_mac, identity=ac_identity,
        )
        self._plaintext: list[bytes] = []
        self._awaiting: bytes | None = None
        self._awaiting_at = 0.0
        self._awaiting_tries = 0
        self._push_queue: list[bytes] = []
        self._live_update: control.LegacyUpdate | None = None
        self._fragment_id = 0
        LOG.info("DTLS session started for %s", remote)

    def feed(self, record: bytes) -> None:
        self.last_seen = time.monotonic()
        self.records_in += 1
        from .dtls import CONTENT_ALERT, TlsError

        if record[0] == CONTENT_ALERT:
            body = record[13:15]
            if len(body) >= 2:
                level, description = body[0], body[1]
            else:
                level, description = -1, -1
            names = {0: "close_notify", 40: "handshake_failure", 42: "bad_certificate",
                     46: "certificate_unknown", 47: "illegal_parameter", 80: "internal_error"}
            self._on_event("dtls_alert", "Control channel closed by the AP", {
                "alert": names.get(description, description), "level": level,
            })
            self.established = False
            self.radio = radio.Readings()
            LOG.warning(
                "AP %s DTLS alert: level=%d(%s) description=%d(%s)",
                self.remote,
                level, "warning" if level == 1 else "fatal",
                description, names.get(description, "?"),
            )
            return

        try:
            out = self._server.handle(record)
        except TlsError as error:
            LOG.warning("session %s handshake error: %s", self.remote, error)
            return
        if self._server.client_finished_verified and self._server.state == "hello-sent":
            out = out + self._server.finish()
            self.established = True
            LOG.info("DTLS handshake completed with %s", self.remote)
            self._on_event("dtls_established", "Control channel established")
        for item in out:
            self.records_out += 1
            LOG.debug(
                "DTLS out to %s: content=%d len=%d",
                self.remote, item[0], len(item),
            )
            self._send_back(item)
        for chunk in self._server.take_plaintext():
            self._plaintext.append(chunk)
            self._answer_control(chunk)

    def _answer_control(self, message: bytes) -> None:
        mtype = capwap_control.message_type(message)
        if control.is_well_formed(message):
            self.maintenance.last_contact = int(time.time())
        if mtype == capwap_control.STATION_CONFIG_RESPONSE:
            result = capwap_control.station_result(message)
            if result is not None:
                self._on_event("station_ack", "Station configuration response",
                               {"transaction": message[12], "code": result, "epoch": self.station_epoch})
            return
        if mtype in (capwap_control.JOIN_REQUEST, capwap_control.CONFIG_STATUS_REQUEST, capwap_control.ECHO_REQUEST,
                     capwap_control.WTP_EVENT_REQUEST):
            if mtype == capwap_control.JOIN_REQUEST:
                if self.maintenance.request and self._awaiting == self.maintenance.request:
                    self._awaiting = None
                self.maintenance = maintenance.Connection()
                self.maintenance.last_contact = int(time.time())
                self.station_epoch = object()
                self._associations = stations.LegacyAssociations()
                self._admission_log.clear()
                self.led_reports = {}
                self.join_button = led.join_button(message)
                self.radio.rf = rf_reports.Monitor()
                self.radio.rf.advertised = rf_reports.advertised(message)
            self.led_reports.update(led.reports(message))
        if mtype == capwap_control.JOIN_REQUEST:
            model = re.search(rb"TL-[A-Za-z0-9.-]{3,48}", message)
            if model:
                product = model.group().decode("ascii")
                self._legacy_radio = control.legacy_radio(product, self._hardware, self._firmware)
                self._on_event("ap_model", "AP model reported", {"model": product, "admin_only": self._legacy_radio})
                if not self._config.started:
                    self._config = control.ConfigSequence(
                        self._local_ip, country=self._country, networks=self._networks_for(),
                        ap_mac=self._ap_mac, identity=self._ac_identity)
                    if self._legacy_radio:
                        # This firmware always lists WLANs, including an
                        # empty list for an inactive radio. Its first PHY
                        # report can precede both initial inventories.
                        if self._firmware == radio.MODEL[2]:
                            self.radio.reporting_slots = True
                        settings, recover = self._radio_for(self) if self._radio_for else (None, False)
                        self._expected = radio.expected(settings) if settings else control.LEGACY_EXPECTED
                        policy = self._maintenance_for() if self._maintenance_for else {}
                        if "steering" in policy:
                            self._config.override_steering(maintenance.steering(policy["steering"]))
                        self._config.use_legacy_radio(settings, force_rebuild=recover)
                    self._sync = self._config.sync
                    # Optional subscriptions belong to this link, not the persisted
                    # radio/WLAN tag used by subsequent joins and incremental edits.
                    self._config.filter_measurements(self.radio.rf.advertised)
                    self._verify_pair = self._sync is not None
        if self._sync and mtype == capwap_control.CONFIG_STATUS_REQUEST and not self._config.started:
            self._sync.inventory(message)
            self.radio.inventory = self._sync.listed
        name = capwap_control.MESSAGE_NAMES.get(mtype, f"type {mtype}")
        if mtype == capwap_control.RESET_RESPONSE and capwap_control.transaction_id(message) == self._upgrade_reset_txid:
            self._upgrade_reset_txid = None
            code = next((int.from_bytes(v[:4], "big") for t, v in capwap_control.elements(message) if t == 33 and len(v) >= 4), None)
            reason = capwap_control.RESULT_CODES.get(code, "no result code") if code is not None else "no result code"
            self._on_event("upgrade_reset_answered", f"Reset response: {reason}", {"result_code": code})
            return
        if self._upload is not None and mtype in (upgrade.CONFIG_UPDATE_RESPONSE, upgrade.IMAGE_DATA_REQUEST, upgrade.IMAGE_DATA_RESPONSE):
            upload = self._upload
            for out in upload.on_message(message):
                self._send_control(out)
            if upload.state == "resetting":
                self._upgrade_reset_txid = upload.reset_txid
                self._on_event("upgrade_resetting", f"Image sent with {upload.retries} retransmissions; reset requested so the AP installs it",
                               {"blocks": upload.blocks, "retries": upload.retries})
                self._upload = None
            elif upload.state == "failed":
                self._on_event("upgrade_failed", f"Firmware upload failed: {upload.error}")
                self._upload = None
            return
        keepalive = mtype in (capwap_control.WTP_EVENT_REQUEST, 8, 13)
        (LOG.debug if keepalive else LOG.info)("CAPWAP %s from %s: %d bytes", name, self.remote, len(message))

        if mtype in (capwap_control.WTP_EVENT_REQUEST, capwap_control.ECHO_REQUEST):
            self._on_report()
        if mtype == capwap_control.ECHO_REQUEST:
            self.maintenance.echo(message)
        state = led.parse(message)
        if state is not None:
            self._on_led(state)

        if mtype == capwap_control.WTP_EVENT_REQUEST:
            if self._sync:
                response = self._sync.reply(message)
                if response is not None:
                    self._send_control(response)
                    if self._sync.action is not None and not self._config.started:
                        if self._sync.action == self._sync.KEEP:
                            self._config.reuse()
                            self._wait_radios = True
                            self._verify_started = time.monotonic()
                            self._on_event("config_reused", "AP configuration matched, verifying both radios")
                        else:
                            self._start_config()
                    return
            if self._live_update:
                self._live_update.observe(message)
            current = self.radio.observe(message) if self._config.started else {}
            if self._verify_pair and self._config.started:
                for number, sample in current.items():
                    if number in self._expected:
                        self._radio_reports[number] = (sample["mode"], sample["channel"])
                if self._wait_radios:
                    self._finish_pair()
            client_events = stations.parse(message)
            if self._legacy_radio and any(e["op"] == "assoc" for e in client_events):
                if self._refuse_association(message):
                    return
            for event in client_events:
                if event["op"] in ("assoc", "disassoc"):
                    self.radio.clients_changed(event["radio"])
            if self._legacy_radio:
                now = time.monotonic()
                client_events = self._associations.confirmed(message, client_events, now)
                if (self._firmware == radio.MODEL[2] and self.can_update_pair()
                        and not self._wlan_rejected and not self._push_queue):
                    if message.startswith(b"\x00\x33", capwap_control.CONTROL_HEADER):
                        client_events.extend(self._associations.activity(
                            message, self.radio, self._networks_for() or {}, now))
                else:
                    self._associations.surveys.clear()
            if client_events:
                self._on_stations(client_events)

        wlan = control.wlan_response_slot(message)
        if self._factory_reset is not None and self._answer_factory_reset(message):
            return
        if wlan is not None or control.is_config_update_response(message):
            literal = bool(self._live_update or self._radio_request
                           or (self._legacy_radio and self._firmware == radio.MODEL[2]))
            if (self._radio_peer and self._awaiting == self._radio_request
                    and control.matches_request(self._radio_peer, message, literal_wlan=True)):
                self._radio_peer, self._radio_request = self._radio_request, self._radio_peer
                self._awaiting = self._radio_request
            if not control.matches_request(self._awaiting, message, literal_wlan=literal):
                return
        if wlan is not None:
            slot, code = wlan
            slot = control.wlan_request_slot(self._awaiting) or slot
            if (code == 0 and self._legacy_radio and slot in wp.SLOT_BY_NAME
                    and any(k == wp.ELEMENT_WLAN for k, _ in capwap_control.elements(self._awaiting))):
                self.radio.last_add[wp.SLOT_BY_NAME[slot].radio_id] = time.monotonic()
            LOG.info(
                "WLAN %s %s by %s (result code %d)", slot,
                "accepted" if code == 0 else "REJECTED", self.remote, code,
            )
            if self._radio_request:
                # A trial owns its WLAN ACKs. Leave the last applied profile's
                # status intact even if one of the trial requests is rejected.
                self._advance_radio()
                self._on_event("radio_ack", "Radio WLAN result", {"transaction": message[12], "code": code})
                return
            if code == 0:
                self._on_wlan_confirmed(slot)
            else:
                self._wlan_rejected = True
                self._on_wlan_failed(slot, code)
                if self._live_update:
                    self._awaiting = None
                    self._fail_update()
                    return

        if wlan is not None or control.is_config_update_response(message):
            acknowledged = self._awaiting
            self._awaiting = None
            code = next((int.from_bytes(v, "big") for k, v in capwap_control.elements(message)
                         if k == 33 and len(v) == 4), None)
            if self._radio_request and acknowledged == self._radio_request:
                self._advance_radio()
                self._on_event("radio_ack", "Radio command result", {"transaction": message[12], "code": code})
                return
            if self._legacy_radio and acknowledged[12] in (13, 14):
                self.radio.acks[acknowledged[12] - 12] = dict(code=code, at=int(time.time()), scope="join")
            if self.maintenance.request and acknowledged == self.maintenance.request:
                self.maintenance.finish("confirmed" if code == 0 else "failed")
                return
            if self._port_request and acknowledged == self._port_request:
                if code == 0:
                    self._finish_ports("port_confirmed", "AP accepted port VLANs", code)
                else:
                    self._finish_ports("port_failed", "AP rejected port VLANs", code)
                return
            if self._live_update and self._live_update.committing:
                update = self._live_update
                if code != 0:
                    self._fail_update()
                elif not self.radio.layout_matches(update.expected, update.slots, update.wait_since):
                    self._fail_update("Dual-band radio verification failed")
                else:
                    self._live_update = None
                    self._on_event("config_complete", "Configuration complete")
                return
            if wlan is None and (code not in (0, 2) or (self._tag_pending and code != 0)):
                self._tag_pending = self._verify_pair = False
                self._on_event("config_failed", "Configuration rejected",
                               {"transaction": message[12], "code": code})
                self._config.abort()
                return
            if self._legacy_radio and message[12] in (0x0d, 0x0e):
                LOG.info("Radio transaction 0x%02x confirmed by %s (code %s)", message[12], self.remote, code)
            if acknowledged is not None and wp.has_country_element(acknowledged):
                self._on_country_confirmed()
            if self._tag_pending:
                self._tag_pending = False
                if not self.radio.layout_matches(self._expected, self._sync.slots):
                    self._on_event("config_failed", "Dual-band radio verification failed")
                else:
                    self._on_event("radio_check", "Radio status reported", dict(self._radio_reports))
                return
            nxt = self._config.advance(capwap_control.transaction_id(message))
            if nxt is not None:
                self._send_config(nxt)
                return
            if self._live_update:
                self._live_update.wait_since = time.monotonic()
                self._check_update()
                return
            if self._verify_pair:
                self._wait_radios = True
                self._verify_started = time.monotonic()
                self._finish_pair()
                return
            LOG.info("CAPWAP configuration sequence complete for %s", self.remote)
            self._on_event("config_complete", "Configuration complete")
            return

        ports = None
        if self._legacy_radio and mtype == capwap_control.CONFIG_STATUS_REQUEST and self._port_vlans_for:
            ports = self._port_vlans_for()
        reply = control.response_for(message, self._local_ip, self._ac_identity,
                                     legacy=self._legacy_radio, port_vlans=ports)
        if reply and self._legacy_radio and mtype == capwap_control.CONFIG_STATUS_REQUEST and self._maintenance_for:
            reply = self.maintenance.configure(reply, self._maintenance_for())
        if reply is not None:
            self._send_control(reply)
        if mtype == capwap_control.WTP_EVENT_REQUEST and not self._config.started and not self._sync:
            self._start_config()

    def _refuse_association(self, message: bytes) -> bool:
        """Consult the AP's assigned slot, never another AP or a same-VLAN SSID."""
        requests = [raw for kind, raw in capwap_control.vendor_payloads(message)
                    if kind == control.STA_ASSOC_REQ]
        if len(requests) != 1 or not control.is_well_formed(message):
            return True
        data = requests[0]
        if not control.association_context_valid(data):
            return True
        slot = f"radio{data[0]}_wlan{data[1]}"
        network = (self._networks_for() or {}).get(slot)
        mac = data[2:8].hex(":")
        if network is None or network.permits(mac):
            return False
        self._send_control(control.legacy_association(capwap_control.transaction_id(message), data, denied=True))
        # Do not let a denied retry generate a client-connected event.
        pending = self._associations.pending.get(mac)
        if pending and (pending[1]["radio"], pending[1]["wlan"]) == (data[0], data[1]):
            del self._associations.pending[mac]
        now = time.monotonic()
        key = (slot, network.ssid, mac)
        if now >= self._admission_log.get(key, 0):
            self._admission_log = {k: v for k, v in self._admission_log.items() if v > now}
            if len(self._admission_log) < 128:
                self._admission_log[key] = now + 30
                self._on_event("mac_admission_denied", "MAC admission denied",
                               dict(ssid=network.ssid, mac=mac, radio=data[0], wlan=data[1]))
        return True

    def _start_config(self) -> None:
        first = self._config.start()
        if first is not None:
            LOG.info("CAPWAP starting configuration updates for %s", self.remote)
            self._on_event("joined", "Joined; sending configuration")
            self._send_config(first)

    _expected = control.LEGACY_EXPECTED
    _radio_request: bytes | None = None

    _radio_peer = None

    def _advance_radio(self):
        self._radio_request = self._awaiting = self._radio_peer
        self._radio_peer = None
        if self._awaiting:
            self._awaiting_at = time.monotonic()
            self._awaiting_tries = 1

    def queue_radio(self, message, peer=None):
        if not self.can_update_pair() or self._push_queue:
            return False
        self._radio_peer = peer
        self._radio_request = message
        return True

    def _finish_pair(self) -> None:
        # Reports may arrive before or after the last ACK. An ACK alone
        # cannot distinguish the warm-rejoin fault from a working BSS.
        if not self._expected.keys() <= self._radio_reports.keys():
            return
        if self._sync and self.radio.reporting_slots:
            # The 37 and 45 messages arrive separately. Defer committing the
            # tag until the entire layout is reported after the final ACK.
            # A disabled radio must send an explicit empty list.
            after = self._verify_started or 0
            if any(self.radio.complete(n, self._sync.slots, after) is not True for n in radio.BASE):
                return
            if any(self.radio.read(n, after) is None for n in self._expected):
                return
        self._verify_pair = self._wait_radios = False
        self._verify_started = None
        LOG.info("AP %s reports (mode, channel) %s", self.remote, self._radio_reports)
        # Commit only after both WLAN responses and fresh radio reports. The
        # tag survives an AP reboot, even after an otherwise failed join.
        if (self._sync and self._sync.action == self._sync.REBUILD and not self._wlan_rejected
                and radio.matches(self._radio_reports, self._expected)):
            self._tag_pending = True
            self._send_config(self._sync.commit())
            return
        self._on_event("radio_check", "Radio status reported", dict(self._radio_reports))

    def _send_control(self, message: bytes) -> None:
        self._fragment_id = (self._fragment_id + 1) & 0xFFFF
        for part in config_file.fragments(message, self._fragment_id):
            self.records_out += 1
            self._send_back(self._server.application_record(part))

    def _send_config(self, message: bytes) -> None:
        self._associations.surveys.clear()
        self._send_control(message)
        slot = control.wlan_request_slot(message)
        if self._live_update and slot is not None:
            self._live_update.sent(message)
        if slot is not None and not self._radio_request:
            self.radio.wlans.pop(slot, None)
            self.radio.bsses.pop(wp.SLOT_BY_NAME[slot].radio_id, None)
            if self._verify_pair:
                self._radio_reports.pop(wp.SLOT_BY_NAME[slot].radio_id, None)
            self._on_wlan_sent(slot)
        self._awaiting = message
        self._awaiting_at = time.monotonic()
        self._awaiting_tries = 1

    @property
    def updating_pair(self) -> bool:
        return self._live_update is not None

    # Published by the API thread, sent and acknowledged by the session loop.
    _port_request: bytes | None = None

    def queue_ports(self, message: bytes) -> bool:
        if not self._legacy_radio or not self._can_configure() or self._push_queue:
            return False
        self._port_request = message
        return True

    def _finish_ports(self, event, title, code=None):
        request, self._port_request = self._port_request, None
        self._awaiting = None
        self._on_event(event, title, {"transaction": request[12], "code": code})

    def station_unreachable(self, number: int, mac: str) -> None:
        if self._legacy_radio:
            self._associations.lost_neighbor(number, mac)

    def can_update_pair(self) -> bool:
        return self._sync is not None and self._can_configure()

    def _can_configure(self) -> bool:
        # A wired request does not depend on a particular pair of SSIDs.
        return (self.established and self._config.started and not self.maintenance.request
                and not self._verify_pair and not self._tag_pending and not self._live_update
                and not self._radio_request and not self._port_request and not self._awaiting and not self._upload and not self._factory_reset
                and self._reset_txid is None and self._clear_txid is None)

    def queue_pair(self, update: control.LegacyUpdate) -> None:
        # The controller thread only publishes a batch. tick() owns wire I/O.
        self._live_update = update

    def _fail_update(self, reason="Configuration rejected") -> None:
        self._config.abort()
        self._live_update = None
        self._on_event("config_failed", reason)

    def _check_update(self) -> None:
        update = self._live_update
        if update is None or update.wait_since is None or update.committing:
            return
        if update.verified() and self.radio.layout_matches(update.expected, update.slots, update.wait_since):
            LOG.info("Live radio verification for %s: %s", self.remote, update.reports)
            update.committing = True
            self._send_config(update.commit)
        elif time.monotonic() - update.wait_since > VERIFY_SECONDS:
            self._fail_update("Dual-band radio verification failed")

    def queue_push(self, messages: list[bytes]) -> None:
        self._push_queue.extend(messages)

    def reboot(self, txid: int) -> bool:
        if self._port_request or self.maintenance.request or not self.established:
            return False
        self._reset_txid = txid
        return True

    def factory_reset(self, txid: int) -> bool:
        if self._port_request or self.maintenance.request or not self.established:
            return False
        self._clear_txid = txid
        return True

    def _answer_factory_reset(self, message: bytes) -> bool:
        config_txid, reset_txid = self._factory_reset
        mtype, txid = capwap_control.message_type(message), capwap_control.transaction_id(message)
        if mtype == capwap_control.CONFIG_UPDATE_RESPONSE and txid == config_txid:
            self._awaiting = None
            self._factory_reset = (None, reset_txid)
            self._send_control(capwap_control.factory_reset_request(reset_txid))
            return True
        if mtype == capwap_control.RESET_RESPONSE and txid == reset_txid:
            self._factory_reset = None
            self._send_back(self._server.close_notify())
            return True
        return False

    def start_upload(self, upload: upgrade.Upload) -> bool:
        if self._port_request or self.maintenance.request or not self.established or self._upload is not None:
            return False
        self._upload = upload
        self._upload_start = True
        return True

    def _tick_upload(self) -> None:
        upload = self._upload
        if self._upload_start:
            self._upload_start = False
            self._send_control(upload.start())
            self._on_event("upgrade_started", "Firmware upload started")
        for message in upload.on_timeout():
            self._send_control(message)
        if upload.state == "failed":
            self._on_event("upgrade_failed", f"Firmware upload failed: {upload.error}")
            self._upload = None

    def _drain_push(self) -> None:
        if self.maintenance.request:
            if self._awaiting is None:
                self._send_config(self.maintenance.request)
            return
        if self._radio_request:
            if self._awaiting is None:
                self._send_config(self._radio_request)
                if self._radio_peer:
                    self._send_control(self._radio_peer)
            return
        if self._port_request:
            if self._awaiting is None:
                self._send_config(self._port_request)
            return
        if self._live_update:
            update = self._live_update
            if update.messages and self._awaiting is None:
                self._config.extend(update.messages)
                update.messages = []
                self._send_config(self._config.next())
            else:
                self._check_update()
            return
        if not self._push_queue or (self._sync and (self._verify_pair or self._tag_pending)):
            return
        queued, self._push_queue = self._push_queue, []
        self._config.extend(queued)
        if self._awaiting is None and self._config.started:
            first = self._config.next()
            if first is not None:
                self._send_config(first)

    def tick(self) -> None:
        if self.established:
            if (self._wait_radios and self._verify_started is not None
                    and time.monotonic() - self._verify_started >= VERIFY_SECONDS):
                # A missing BSS must not wedge the session indefinitely. Let
                # an operator repair a single band after the last successful
                # WLAN response, or retry the full configuration explicitly.
                self._wait_radios = self._verify_pair = False
                self._verify_started = None
                self.incomplete_join = not self._wlan_rejected
                self._on_event("config_timeout", "Radio reports incomplete after configuration")
            self._drain_push()
            if self._reset_txid is not None:
                self._send_control(capwap_control.reset_request(self._reset_txid, reboot_device=self._legacy_radio))
                self._reset_txid = None
                self._on_event("reboot_requested", "Reboot requested")
            if self._clear_txid is not None:
                self._factory_reset = (self._clear_txid, (self._clear_txid + 1) & 0xFF)
                self._send_config(control.factory_reset_config(self._clear_txid))
                self._clear_txid = None
                self._on_event("reset_requested", "Factory reset requested")
            if self._upload is not None:
                self._tick_upload()
        if self._awaiting is None or not self.established:
            return
        # Older firmware can take over four seconds to create a BSS.
        slow = self._legacy_radio and (
            self._radio_request is not None or self._awaiting[12] in (1, 13, 14, 20, 21, 22, 23) or control.wlan_request_slot(self._awaiting) is not None
        )
        interval = 9.0 if slow else CONFIG_RETRY_SECONDS
        if time.monotonic() - self._awaiting_at < interval:
            return
        if self._awaiting_tries >= CONFIG_RETRIES:
            if self._radio_request and self._awaiting == self._radio_request:
                txid = self._awaiting[12]
                self._advance_radio()
                self._on_event("radio_ack", "Radio command timeout", {"transaction": txid, "code": None})
                return
            if self.maintenance.request and self._awaiting == self.maintenance.request:
                self._awaiting = None
                self.maintenance.finish("timeout")
                return
            if self._port_request and self._awaiting == self._port_request:
                self._finish_ports("port_timeout", "Port VLAN confirmation timed out")
                return
            LOG.warning(
                "giving up on a configuration update to %s after %d tries",
                self.remote, self._awaiting_tries,
            )
            self._tag_pending = self._verify_pair = False
            self._live_update = None
            self._on_event("config_timeout", "Configuration update timed out",
                           {"transaction": self._awaiting[12], "tries": self._awaiting_tries})
            self._config.abort()
            self._awaiting = None
            return
        self._awaiting_tries += 1
        self._awaiting_at = time.monotonic()
        LOG.info(
            "retransmitting configuration update 0x%02x (%d bytes) to %s (try %d)",
            self._awaiting[12], len(self._awaiting), self.remote, self._awaiting_tries,
        )
        self._send_control(self._awaiting)

    def take_plaintext(self) -> list[bytes]:
        chunks, self._plaintext = self._plaintext, []
        return chunks

    def close(self, *, notify: bool = False) -> None:
        if self._port_request:
            self._finish_ports("port_timeout", "Port VLAN confirmation timed out")
        try:
            if notify and self.established:
                self._send_back(self._server.close_notify())
        finally:
            self.established = False
