"""Replies and configuration sequence for the access point control channel."""
from __future__ import annotations

import hashlib
import logging

from . import capwap
from . import radio
from . import capwap_control as cc
from . import config_file as cf
from . import wifi_profile as wp

LOG = logging.getLogger("tpac.control")

RESPONSES = {
    cc.JOIN_REQUEST: cc.JOIN_RESPONSE_TEMPLATE,
    cc.CONFIG_STATUS_REQUEST: cc.CONFIG_STATUS_RESPONSE_TEMPLATE,
    cc.CHANGE_STATE_EVENT_REQUEST: cc.CHANGE_STATE_EVENT_RESPONSE_TEMPLATE,
    cc.WTP_EVENT_REQUEST: cc.WTP_EVENT_RESPONSE_TEMPLATE,
    cc.ECHO_REQUEST: cc.ECHO_RESPONSE_TEMPLATE,
}


def is_well_formed(message: bytes) -> bool:
    if len(message) < cc.CONTROL_HEADER:
        return False
    if cc.message_type(message) not in cc.MESSAGE_NAMES:
        return False
    declared = int.from_bytes(message[13:15], "big")
    return declared == len(message) - 13


def _vendor_field(message: bytes) -> int | None:
    for etype, value in cc.elements(message):
        if etype == 0x0025 and len(value) >= 8:
            return int.from_bytes(value[4:8], "big")
    return None


def is_config_update_response(message: bytes) -> bool:
    return cc.message_type(message) == cc.CONFIG_UPDATE_RESPONSE


def wlan_request_slot(message: bytes) -> str | None:
    if len(message) < 16 or message[9:11] != cc.VENDOR_MARKER or message[11] != cc.WLAN_CONFIG_REQUEST:
        return None
    for etype, value in cc.elements(message):
        if etype in (1024, 1027) and len(value) >= 2:
            return f"radio{value[0]}_wlan{value[1]}"
    return None


def wlan_response_slot(message: bytes) -> tuple[str, int] | None:
    if len(message) < 16 or message[9:11] != cc.VENDOR_MARKER or message[11] != cc.WLAN_CONFIG_RESPONSE:
        return None
    slot = None
    code = -1
    for etype, value in cc.elements(message):
        if etype == 0x0025 and len(value) >= 8:
            found = wp.SLOT_BY_KEY.get(value[8:10] + value[10:])
            if found is not None:
                slot = found.name
        elif etype == 33 and len(value) >= 4:
            code = int.from_bytes(value[:4], "big")
    return (slot or "", code)


STA_ASSOC_REQ = 2
_RESPONSE_MAC = bytes.fromhex("020000000001")


def assoc_response(txid: int, radio: int, wlan: int, mac: bytes) -> bytes:
    reply = bytearray(cc.ASSOC_RESPONSE_TEMPLATE)
    reply[12] = txid
    at = reply.find(_RESPONSE_MAC)
    reply[at - 2 : at + 6] = bytes((radio, wlan)) + mac
    return bytes(reply)


def association_context_valid(data: bytes) -> bool:
    # CWAssembleLocalResponse accepts no context, or a two-byte prefix
    # followed by fewer than 512 additional bytes.
    size = len(data) - 16
    return (size == 0 or 2 <= size <= 513) and int.from_bytes(data[12:16], "big") == size


def legacy_association(txid: int, data: bytes, *, denied=False) -> bytes | None:
    """Reply to an AP admission request, preserving its opaque association context."""
    if not association_context_valid(data):
        return None
    # _uac_wsta_pkt_associcate sets result 21 on rejection. The MAC check
    # supplies status 37 to the WLAN driver in vendor result 4.
    result = data[:8] + (37 if denied else 0).to_bytes(4, "big") + data[12:]
    vendor = bytes.fromhex("1234567800040004") + len(result).to_bytes(2, "big") + result
    body = wp._tlv(33, (21 if denied else 0).to_bytes(4, "big")) + wp._tlv(37, vendor)
    return cc.build(cc.WTP_EVENT_RESPONSE, txid, body)


def response_for(
    message: bytes,
    local_ip: str | bytes = "",
    identity=None,
    legacy=False,
    port_vlans: list[int] | None = None,
) -> bytes | None:
    mtype = cc.message_type(message)
    if mtype is None:
        return None
    if mtype == cc.WTP_EVENT_REQUEST:
        for ptype, data in cc.vendor_payloads(message):
            if ptype == STA_ASSOC_REQ and len(data) >= 8:
                if legacy:
                    return legacy_association(cc.transaction_id(message), data)
                return assoc_response(cc.transaction_id(message), data[0], data[1], data[2:8])
    template = RESPONSES.get(mtype)
    if mtype == cc.WTP_EVENT_REQUEST and _vendor_field(message) != cc.WTP_EVENT_FULL_FIELD:
        template = cc.WTP_EVENT_RESPONSE_SHORT
    name = cc.MESSAGE_NAMES.get(mtype, f"type {mtype}")
    if template is None:
        LOG.info("CAPWAP %s: no reply needed", name)
        return None
    if not is_well_formed(template):
        LOG.error(
            "refusing to send a malformed %s: %d bytes, length field %d",
            name, len(template), int.from_bytes(template[13:15], "big"),
        )
        return None
    reply = bytearray(cc.retag(template, cc.transaction_id(message)))
    if local_ip:
        _patch_ipv4(reply, local_ip)
    if legacy and mtype == cc.CONFIG_STATUS_REQUEST and port_vlans is not None:
        # V2 reverts the front ports during rejoin even when the WLAN tag matches.
        # Supply the vector before Change State, not after radio verification.
        reply.extend(cc.port_vlan_element(port_vlans))
        reply[13:15] = (len(reply) - cc.CONTROL_HEADER + 3).to_bytes(2, "big")
    if identity is not None and template is cc.JOIN_RESPONSE_TEMPLATE:
        reply = bytearray(capwap.retag_identity(bytes(reply), identity))
    (LOG.debug if mtype in (cc.WTP_EVENT_REQUEST, 13) else LOG.info)("CAPWAP %s -> %s (%d bytes)", name,
             cc.MESSAGE_NAMES.get(cc.message_type(reply), "?"), len(reply))
    return bytes(reply)


# AP1308GI V2 legacy binding. Each tuple is (channel, mode, channel width).
# 6 = b/g/n, 9 = a/n/ac. Width 0 = HT20, 3 = VHT80.
LEGACY_RADIOS = {n: (ch, mode, radio.WIDTH[width]) for n, (ch, mode, width) in radio.BASE.items()}


def legacy_radio_sequence(messages: list[bytes], settings=None) -> list[bytes]:
    """Adapt the AP1308GI V2 (20180831) radio fields to its older binding."""
    result = []
    for message in messages:
        tx = cc.transaction_id(message)
        # Configure each radio once. Do not replay the modern file template
        # or cycle both radios a second time before creating the user BSSes.
        if tx in (_FILE_TXID, 0x14, 0x15, 0x16, 0x17):
            continue
        if cc.message_type(message) == cc.CONFIG_UPDATE_REQUEST and tx in (13, 14):
            number = tx - 12
            cfg = (settings or {}).get(number, radio.defaults(number))
            message = radio.request(number, cfg, tx)
        result.append(message)
    return result


def legacy_psk(message: bytes) -> bytes:
    # AP1308GI V2 (20180831) expects vendor subtype 9 for PSK
    # instead of 99. Only change the vendor header, never user data.
    offset = 16
    for kind, value in cc.elements(message):
        if (kind == wp.ELEMENT_VENDOR and len(value) >= 10
                and value[:8] == wp.VENDOR_ID.to_bytes(4, "big") + wp.VENDOR_PREFIX):
            start = offset + 8
            message = message[:start] + bytes.fromhex("00090009") + message[start + 4:]
            break
        offset += 4 + len(value)
    return message


def radio_slots(networks, number):
    # The applied snapshot can include additional VLANs and hidden SSIDs.
    # Replay the primary first, without touching uncommitted profile edits.
    return sorted((k for k in networks if wp.SLOT_BY_NAME[k].radio_id == number),
                  key=lambda k: (k not in LEGACY_PAIR, wp.SLOT_BY_NAME[k].wlan_id))


def matches_request(request: bytes | None, response: bytes, *, literal_wlan=False) -> bool:
    """A delayed or duplicate ACK must never clear a different transaction."""
    if not request or not is_well_formed(response) or request[12] != response[12]:
        return False
    # Reject ambiguous or partial results. An absent result is handled
    # by the caller as a negative response, including on wired ports.
    fields = cc.elements(response)
    if (sum(4 + len(data) for _, data in fields) != len(response) - cc.CONTROL_HEADER
            or [len(data) for kind, data in fields if kind == 33] not in ([], [4])):
        return False
    slot = wlan_request_slot(request)
    if slot is not None:
        if wlan_response_slot(response) is None:
            return False
        if literal_wlan:
            # V2 Add replies identify the radio and WLAN in vendor 31.
            # Deletes can carry a bare result. Do not treat a truncated
            # or repeated binding as an absent optional element.
            bound = False
            for kind, data in fields:
                if kind != cc.VENDOR_ELEMENT or data[:4] != cc.VENDOR_ID or data[6:8] != b"\x00\x1f":
                    continue
                if (bound or len(data) < 12 or int.from_bytes(data[8:10], "big") != len(data) - 10
                        or slot != f"radio{data[10]}_wlan{data[11]}"):
                    return False
                bound = True
        return True
    return request[8:12] == bytes((0, 0, 0, cc.CONFIG_UPDATE_REQUEST)) and response[8:12] == bytes((0, 0, 0, cc.CONFIG_UPDATE_RESPONSE))


def legacy_radio(model, hardware, firmware):
    return (model == "TL-AP1308GI-PoE" and hardware == "2.0"
            and str(firmware).startswith("1.0.2 Build 20180831"))


LEGACY_PAIR = ("radio1_wlan2", "radio2_wlan1")
LEGACY_EXPECTED = {r: (mode, channel) for r, (channel, mode, _) in LEGACY_RADIOS.items()}


class LegacySync:
    """AP1308GI V2 active-controller handshake, for the primary pair and additional WLANs."""

    KEEP = 3
    REBUILD = 4

    def __init__(self, networks: dict[str, wp.WifiNetwork], ap_mac: bytes | None,
                 country: str | None, commands: list[bytes]) -> None:
        self.slots = tuple(networks)
        self.wlans = {(wp.SLOT_BY_NAME[k].radio_id, networks[k].ssid_bytes()) for k in networks}
        # The WTP stores and echoes an opaque 16-byte value. Include the entire
        # intended configuration (including PSKs), never log or expose the tag.
        digest = hashlib.sha256(b"tpac/ap1308gi-v2/1\0" + (ap_mac or b""))
        for message in commands:
            digest.update(wp.maybe_patch_country(message, country))
        self.tag = digest.digest()[:16]
        self.listed = None
        self.force_rebuild = False
        self.inventory_matches = False
        self.tag_matches = False
        self.action = None
        self.switch_txid = None

    def inventory(self, message: bytes) -> None:
        # Vendor 30: format, count, then (radio, 32-byte SSID) records.
        self.listed = None
        self.inventory_matches = False
        records = [d for k, d in cc.vendor_payloads(message) if k == 30]
        if len(records) != 1:
            return
        data = records[0]
        count = int.from_bytes(data[4:8], "big")
        if data[:4] != bytes.fromhex("00000001") or len(data) != 8 + 33 * count:
            return
        self.listed = {(data[i], data[i+1:i+33].rstrip(b"\0")) for i in range(8, len(data), 33)}
        self.inventory_matches = count == len(self.wlans) and self.listed == self.wlans

    def reply(self, message: bytes) -> bytes | None:
        """Return None for unrelated notifications, and decide only once per join."""
        items = list(cc.vendor_payloads(message))
        if len(items) != 1:
            return None
        kind, value = items[0]
        txid = cc.transaction_id(message)
        ack = cc.retag(cc.WTP_EVENT_RESPONSE_SHORT, txid)
        if kind == 65:
            self.tag_matches = value == self.tag
            return ack
        if kind != 64 or value != bytes.fromhex("00000001"):
            return None
        if self.action is None:
            self.action = (self.KEEP if not self.force_rebuild and self.inventory_matches and self.tag_matches
                           else self.REBUILD)
            self.switch_txid = txid
        elif self.switch_txid != txid:
            return ack
        vendor = bytes.fromhex("00000000000000400004") + self.action.to_bytes(4, "big")
        return cc.build(cc.WTP_EVENT_RESPONSE, txid, wp._tlv(37, vendor) + wp._tlv(33, bytes(4)))

    def commit(self, txid: int = 0x2c) -> bytes:
        vendor = bytes.fromhex("00000000000000410010") + self.tag
        return cc.build(cc.CONFIG_UPDATE_REQUEST, txid, wp._tlv(37, vendor))


class ConfigSequence:

    def __init__(
        self,
        local_ip: str | bytes = "",
        country: str | None = None,
        networks: dict[str, wp.WifiNetwork] | None = None,
        ap_mac: bytes | None = None,
        identity=None,
    ) -> None:
        self.sync = None
        self._networks = networks
        self._ap_mac = ap_mac
        self._legacy_wlan = False
        self._pending = _build_sequence(networks)
        if networks and ap_mac:
            self._pending.append(config_file_message(_FILE_TXID, ap_mac, networks, identity))
        self._local_ip = local_ip
        self._country = country
        self._started = False
        self.sent = 0
        self._answered: set[int] = set()

    def override_steering(self, element):
        # Replace the RUN template before computing the legacy configuration tag.
        for i, msg in enumerate(self._pending):
            if (cc.message_type(msg) == cc.CONFIG_UPDATE_REQUEST and
                    cc.elements(msg) == [(37, bytes.fromhex("000000000000003a00040114040a"))]):
                self._pending[i] = cc.build(cc.CONFIG_UPDATE_REQUEST, cc.transaction_id(msg), element)
                return

    def filter_measurements(self, flags) -> None:
        """Send standalone survey controls only when explicitly advertised."""
        if self._started:
            return
        flags = flags or {}
        def allowed(message):
            elements = cc.elements(message)
            if cc.message_type(message) != cc.CONFIG_UPDATE_REQUEST or len(elements) != 1:
                return True
            kind, data = elements[0]
            if kind != cc.VENDOR_ELEMENT or len(data) < 10:
                return True
            feature = {0x55: "statistics", 0x57: "roaming"}.get(int.from_bytes(data[6:8], "big"))
            return not feature or flags.get(feature) is True
        self._pending = [m for m in self._pending if allowed(m)]

    def use_legacy_radio(self, settings=None, *, force_rebuild=False) -> None:
        if not self._started and not self._legacy_wlan:
            self._legacy_wlan = True
            self._pending = legacy_radio_sequence(self._pending, settings)
            if self._networks and set(LEGACY_PAIR) <= self._networks.keys():
                # The V2 must get the primary 2.4 GHz BSS first. The modern
                # template can put WLAN 3 (e.g. a tagged guest SSID) before
                # both primary BSSes. Move complete add/enable/detail blocks.
                items = [m for m in self._pending if m[12] != 0x2c]
                blocks = {wlan_request_slot(m): items[i:i+3] for i, m in enumerate(items)
                          if wlan_request_slot(m)}
                order = [k for n in radio.BASE for k in radio_slots(blocks, n)]
                ordered = iter(order)
                enabled = set(radio.expected(settings)) if settings else set(radio.BASE)
                i = 0
                self._pending = []
                while i < len(items):
                    if wlan_request_slot(items[i]):
                        k = next(ordered)
                        if wp.SLOT_BY_NAME[k].radio_id in enabled:
                            self._pending.extend(blocks[k])
                        i += 3
                    else:
                        self._pending.append(items[i])
                        i += 1
                networks = {k: w for k, w in self._networks.items() if wp.SLOT_BY_NAME[k].radio_id in enabled}
                self.sync = LegacySync(networks, self._ap_mac, self._country, self._pending)
                self.sync.force_rebuild = force_rebuild

    def advance(self, txid: int) -> bytes | None:
        if txid in self._answered:
            return None
        self._answered.add(txid)
        return self.next()

    @property
    def started(self) -> bool:
        return self._started

    def start(self) -> bytes | None:
        self._started = True
        return self.next()

    def reuse(self) -> None:
        self._started = True
        self._pending.clear()

    def abort(self) -> None:
        self._pending.clear()

    def extend(self, messages: list[bytes]) -> None:
        self._pending.extend(messages)
        self._answered.difference_update(m[12] for m in messages)

    def next(self) -> bytes | None:
        if not self._pending:
            return None
        template = bytearray(self._pending.pop(0))
        if self._local_ip:
            _patch_ipv4(template, self._local_ip)
        message = wp.maybe_patch_country(bytes(template), self._country)
        if not is_well_formed(message):
            LOG.error(
                "skipping a malformed configuration update: %d bytes, length field %d",
                len(message), int.from_bytes(message[13:15], "big"),
            )
            return self.next()
        if self._legacy_wlan and wlan_request_slot(message):
            message = legacy_psk(message)
        self.sent += 1
        return message


def config_file_message(txid: int, ap_mac: bytes, networks: dict[str, wp.WifiNetwork], identity=None) -> bytes:
    model = identity.config_model if identity is not None else None
    return cf.message(txid, ap_mac, cf.wireless_file(networks, model))


_SYNC_NAME = b"admin/system/nonmesh_config"


def sync_notify_messages(txids: tuple[int, int], version: int) -> list[bytes]:
    messages = []
    for txid in txids:
        message = bytearray(cc.CONFIG_SYNC_TEMPLATE)
        message[12] = txid
        at = message.find(_SYNC_NAME) - 24
        message[at : at + 4] = (version & 0xFFFFFFFF).to_bytes(4, "big")
        messages.append(bytes(message))
    return messages


FACTORY_RESET_VERSION = 0x10


def factory_reset_config(txid: int) -> bytes:
    return sync_notify_messages((txid,), FACTORY_RESET_VERSION)[0]


_FILE_TXID = 0xF0


class LegacyUpdate:
    """A single live batch. The old AP persists the tag even across a reboot."""

    def __init__(self, changes, networks, ap_mac, country, txid, settings=None):
        # Compute exactly the version a later join will compare, without
        # sending the full join sequence or installing it in the active queue.
        target = ConfigSequence(country=country, networks=networks, ap_mac=ap_mac)
        target.use_legacy_radio(settings)
        self.expected = radio.expected(settings) if settings else LEGACY_EXPECTED
        self.slots = target.sync.slots
        self.commit = target.sync.commit(txid)
        self.messages = [m for _, _, batch in changes for m in batch]
        self.radios = {wp.SLOT_BY_NAME[slot].radio_id for _, slot, _ in changes}
        # For delete-only changes a fresh report after the final delete
        # confirms the remaining radio. For updates wait for the final add.
        self.last_request = {wp.SLOT_BY_NAME[slot].radio_id: batch[-1][12] for _, slot, batch in changes}
        self.started: set[int] = set()
        self.reports: dict[int, tuple[int, int]] = {}
        self.wait_since: float | None = None
        self.committing = False

    def sent(self, message: bytes) -> None:
        for radio, txid in self.last_request.items():
            if message[12] == txid:
                self.started.add(radio)

    def observe(self, message: bytes) -> None:
        for number, row in radio.reports(message).items():
            if number in self.started:
                self.reports[number] = (row["mode"], row["channel"])

    def verified(self) -> bool:
        return all(radio.matches_phy(r, self.reports.get(r), self.expected[r])
                   for r in self.radios if r in self.expected)


def live_changes(
    old: dict[str, wp.WifiNetwork],
    new: dict[str, wp.WifiNetwork],
    txids,
    *, legacy_pair: bool = False, replace=(),
) -> list[tuple[str, str, list[bytes]]]:
    changes: list[tuple[str, str, list[bytes]]] = []
    for slot in old:
        if slot not in new:
            changes.append(("delete", slot, [wp.encode_delete(wp.SLOT_BY_NAME[slot], next(txids))]))
    for slot, network in new.items():
        if slot not in old:
            info = wp.SLOT_BY_NAME[slot]
            messages = [wp.encode(info, next(txids), network)]
            if not legacy_pair:
                first = next(txids)
                messages += _wlan_update_pair(info, first, second=next(txids))
            changes.append(("add", slot, messages))
        elif not old[slot].same_wlan(network) or slot in replace:
            info = wp.SLOT_BY_NAME[slot]
            messages = [wp.encode_delete(info, next(txids)),
                        wp.encode(info, next(txids), network, clear_limits=old[slot].bandwidth != "off")]
            if not legacy_pair:
                first = next(txids)
                messages += _wlan_update_pair(info, first, second=next(txids))
            changes.append(("update", slot, messages))
    return changes


def _wlan_update_pair(slot: wp.Slot, txid: int, second: int | None = None) -> list[bytes]:
    enable, detail = (bytearray(cc.CONFIG_UPDATE_SEQUENCE[i]) for i in (_PAIR_AT, _PAIR_AT + 1))
    enable[12] = txid
    enable[-2], enable[-1] = slot.radio_id, slot.wlan_id
    detail[12] = txid + 1 if second is None else second
    detail[-13], detail[-8] = slot.radio_id, slot.wlan_id
    return [bytes(enable), bytes(detail)]


_PAIR_AT = next(i for i, m in enumerate(cc.CONFIG_UPDATE_SEQUENCE) if m[12] == 0x1C)
_EXTRA_TXID = 0x80


def _build_sequence(networks: dict[str, wp.WifiNetwork] | None) -> list[bytes]:
    sequence: list[bytes] = []
    templated = {slot for slot, _ in cc.WLAN_PUSH_BEFORE.values()}
    for message in cc.CONFIG_UPDATE_SEQUENCE:
        push = cc.WLAN_PUSH_BEFORE.get(message[12])
        if push and networks and push[0] in networks:
            sequence.append(wp.encode(wp.SLOT_BY_NAME[push[0]], push[1], networks[push[0]]))
        if networks and message[12] == 0x27:
            txid = _EXTRA_TXID
            for name, network in networks.items():
                if name not in templated:
                    slot = wp.SLOT_BY_NAME[name]
                    sequence.append(wp.encode(slot, txid, network))
                    sequence.extend(_wlan_update_pair(slot, txid + 1))
                    txid += 3
        sequence.append(message)
    return sequence


def _patch_ipv4(message: bytearray, local_ip: str | bytes) -> None:
    if isinstance(local_ip, (bytes, bytearray)):
        packed = bytes(local_ip)[:4]
    else:
        packed = bytes(int(part) for part in local_ip.split("."))
    off = cc.CONTROL_HEADER
    while off + 4 <= len(message):
        etype = int.from_bytes(message[off : off + 2], "big")
        elen = int.from_bytes(message[off + 2 : off + 4], "big")
        if off + 4 + elen > len(message):
            return
        if etype == 0x000A and elen >= 4:
            message[off + 4 : off + 8] = packed
        off += 4 + elen
