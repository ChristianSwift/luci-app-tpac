"""Wi-Fi profiles and WLAN messages."""
from __future__ import annotations

import codecs
import ipaddress
import json
import re
import logging
import struct
from dataclasses import dataclass, field, replace
from pathlib import Path
from threading import RLock

from . import capwap_control as cc
from .persist import atomic_write_json

LOG = logging.getLogger("tpac.wifi_profile")

ELEMENT_WLAN = 0x0400
ELEMENT_VENDOR = 0x0025
VENDOR_ID = 0x12345678
VENDOR_PREFIX = bytes.fromhex("00630063")
SECURITY_SUITE = {"open": 0, "psk": 1, "radius": 2, "sae": 4}
AUTH_CODES = {"auto": 3, "wpa": 1, "wpa2": 2}
CIPHER_CODES = {"auto": 0, "tkip": 1, "aes": 2}
MAX_MACS = 256
_MAC = re.compile(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}")


def features(reviewed, limits):
    try:
        codecs.lookup("gbk")
        gbk = bool(reviewed)
    except LookupError:
        gbk = False
    # A controller-side IGMP serializer alone is not evidence of an AP handler.
    return dict(mac_acl=bool(reviewed), gbk=gbk, igmp=False,
                extra_slots=any(limit >= 8 for limit in limits.values()))


def ssid_octets(ssid, encoding="utf-8", *, enforce_limit=True):
    """Convert the configured text once, without replacement or truncation."""
    if not isinstance(ssid, str) or not ssid.strip() or any(ord(c) < 32 for c in ssid):
        raise ValueError("ssid must be a non-empty string")
    if encoding not in ("utf-8", "gbk"):
        raise ValueError("Unsupported SSID encoding")
    try:
        raw = ssid.encode(encoding)
        if raw.decode(encoding) != ssid:
            raise ValueError("SSID cannot be encoded on this system")
    except (UnicodeError, LookupError):
        raise ValueError("SSID cannot be encoded on this system") from None
    if enforce_limit and len(raw) > 32:
        raise ValueError("ssid must be 32 bytes or fewer")
    return raw


def admission_list(mode, addresses):
    if mode not in ("allow", "deny", "off"):
        raise ValueError("Invalid MAC admission mode")
    if not isinstance(addresses, (list, tuple)) or len(addresses) > MAX_MACS:
        raise ValueError("Use at most 256 MAC addresses")
    result = set()
    for raw in addresses:
        mac = raw.strip().lower() if isinstance(raw, str) else ""
        if not _MAC.fullmatch(mac) or int(mac[:2], 16) & 1 or mac == "00:00:00:00:00:00":
            raise ValueError("Invalid client MAC")
        if mac in result:
            raise ValueError("Duplicate MAC address")
        result.add(mac)
    if mode == "allow" and not result:
        raise ValueError("Empty allow list")
    if mode == "deny" and not result:
        raise ValueError("Empty deny list")
    return tuple(sorted(result))


def _suite(network: "WifiNetwork") -> bytes:
    if network.auth not in AUTH_CODES or network.cipher not in CIPHER_CODES:
        raise ValueError(f"unsupported auth/cipher: {network.auth!r}/{network.cipher!r}")
    # Wireless service payload shared by AC service types 9 and 99.
    header = bytes((3, int(network.isolate), SECURITY_SUITE[network.security]))
    if network.security == "open":
        return header
    details = struct.pack(">BBI", AUTH_CODES[network.auth], CIPHER_CODES[network.cipher], network.rekey)
    if network.security == "radius":
        details += ipaddress.IPv4Address(network.radius_ip).packed + struct.pack(">H", network.radius_port)
    return header + details


@dataclass
class Slot:
    name: str
    query_key: bytes
    radio_id: int
    wlan_id: int
    header: bytes
    band: str


SLOTS: list[Slot] = [
    Slot("radio1_wlan1", bytes.fromhex("0006020200000000"), 0x01, 0x01,
         bytes.fromhex("01018000000000000000000000000000000101"), "2.4GHz"),
    Slot("radio1_wlan3", bytes.fromhex("0006020400000000"), 0x01, 0x03,
         bytes.fromhex("01038000000000000000000000000000000100"), "2.4GHz"),
    Slot("radio2_wlan1", bytes.fromhex("0006030200000000"), 0x02, 0x01,
         bytes.fromhex("02018000000000000000000000000000000101"), "5GHz"),
    Slot("radio2_wlan2", bytes.fromhex("0006030300000000"), 0x02, 0x02,
         bytes.fromhex("02028000000000000000000000000000000101"), "5GHz"),
]

MAX_WLANS_PER_RADIO = 8
_known = {(slot.radio_id, slot.wlan_id) for slot in SLOTS}
for _radio, _band in ((1, "2.4GHz"), (2, "5GHz")):
    for _wlan in range(1, MAX_WLANS_PER_RADIO + 1):
        if (_radio, _wlan) not in _known:
            SLOTS.append(Slot(
                f"radio{_radio}_wlan{_wlan}",
                bytes.fromhex("0006") + bytes((_radio + 1, _wlan + 1)) + bytes(4),
                _radio, _wlan,
                bytes((_radio, _wlan)) + bytes.fromhex("8000000000000000000000000000000101"),
                _band,
            ))
SLOTS.sort(key=lambda slot: (slot.radio_id, slot.wlan_id))
SLOT_BY_NAME = {slot.name: slot for slot in SLOTS}
SLOT_BY_KEY = {slot.query_key: slot for slot in SLOTS}


@dataclass
class WifiNetwork:
    ssid: str
    password: str = ""
    vlan: int = 0
    security: str = "psk"
    auth: str = "auto"
    cipher: str = "aes"
    hidden: bool = False
    enabled: bool = True
    description: str = field(default="", compare=False)
    isolate: bool = False
    rekey: int = 86400
    max_clients: int = 100
    bandwidth: str = "off"
    upstream: int = 0
    downstream: int = 0
    radius_ip: str = ""
    radius_port: int = 1812
    encoding: str = "utf-8"
    mac_mode: str = "off"
    mac_list: tuple[str, ...] = ()

    def stored(self) -> dict:
        """Keep the 0.3 wire-independent JSON format for legacy WLANs.

        Never discard a non-default codec, an active policy, or a list that
        the user saved while admission was off. Old readers must reject them.
        """
        fields = vars(self).copy()
        if self.encoding == "utf-8":
            del fields["encoding"]
        if self.mac_mode == "off" and not self.mac_list:
            del fields["mac_mode"], fields["mac_list"]
        return fields

    def ssid_bytes(self) -> bytes:
        return ssid_octets(self.ssid, self.encoding)

    def permits(self, mac: str) -> bool:
        if self.mac_mode == "off":
            return True
        return (mac.lower() in self.mac_list) == (self.mac_mode == "allow")

    def same_wlan(self, other: "WifiNetwork") -> bool:
        """AC admission rules take effect on the next request without a WLAN rebuild."""
        return self == other or replace(self, mac_mode=other.mac_mode, mac_list=other.mac_list) == other

    def limits_kbytes(self) -> tuple[int, int]:
        """LuCI and saved profiles use Kbit/s. Both AP transports use KB/s."""
        if self.bandwidth == "off":
            return 0, 0
        if any(v < 8 or v % 8 for v in (self.upstream, self.downstream)):
            raise ValueError("Use positive multiples of 8 Kbit/s for both limits")
        return self.upstream // 8, self.downstream // 8


BANDS = ("2.4GHz", "5GHz")
STANDARD_PAIR = ("radio1_wlan1", "radio2_wlan2")


def dual_slots(networks, *, editable=True):
    """Recognize a simple editable pair irrespective of its stored WLAN indices."""
    if not networks or len(networks) != 2 or not networks.keys() <= SLOT_BY_NAME.keys():
        return None
    if not all(n.enabled and (not editable or n.security == "psk") for n in networks.values()):
        return None
    slots = {SLOT_BY_NAME[k].band: k for k in networks}
    return slots if slots.keys() == set(BANDS) else None


def dual_mode(networks):
    if not dual_slots(networks):
        return None
    low, high = networks.values()
    if low.ssid != high.ssid:
        return "split"
    return "unified" if low == high else None


def band_edit(current, edits, single):
    """Resolve band keys on the server. Missing secrets and VLANs follow the band."""
    slots = dual_slots(current) if current else dict(zip(BANDS, STANDARD_PAIR))
    if not slots:
        raise ValueError("Use a separate profile name to avoid replacing other WLANs.")
    if single:
        if len(edits) != 1 or dual_mode(current) != "split":
            raise ValueError("Reload the dual-band profile and try again")
        band, fields = next(iter(edits.items()))
        if not isinstance(fields, dict) or fields.keys() - {"ssid", "password", "encoding"}:
            raise ValueError("Reload the dual-band profile and try again")
        return {slots[band]: network_from_json({"encoding": current[slots[band]].encoding, **fields})}
    if edits.keys() != set(BANDS):
        raise ValueError("Both bands are required")
    result = {}
    for band in BANDS:
        fields = edits[band]
        if not isinstance(fields, dict) or fields.keys() - {"ssid", "password", "vlan", "encoding"}:
            raise ValueError("Invalid dual-band settings")
        slot = slots[band]
        prior = current.get(slot) if current else None
        network = network_from_json(dict({"encoding": prior.encoding if prior else "utf-8", **fields},
                                         auth="wpa2", cipher="aes"))
        if prior:
            network = replace(prior, ssid=network.ssid, password=network.password or prior.password,
                              vlan=fields.get("vlan", prior.vlan), encoding=network.encoding)
        if len(network.password.encode()) < 8:
            raise ValueError("Use a password of 8 to 63 bytes")
        result[slot] = network
    low, high = result.values()
    if low.ssid == high.ssid:
        if low.password != high.password:
            raise ValueError("Enter a shared password to combine the bands")
        if low.vlan != high.vlan:
            raise ValueError("Choose one VLAN to combine the bands")
        if low != high:
            raise ValueError("Match advanced settings before combining bands")
    return result


def _number(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError("Invalid advanced wireless setting")
    return value


def _as_bool(value, field_name: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    raise ValueError(f"{field_name} must be a boolean")


def network_from_json(fields: dict) -> WifiNetwork:
    if not isinstance(fields, dict):
        raise ValueError("wlan fields must be an object")
    unknown = set(fields) - set(WifiNetwork.__dataclass_fields__) - {"band", "2.4G", "5G"}
    if unknown:
        raise ValueError(f"unsupported wlan fields: {sorted(unknown)}")
    if "ssid" not in fields:
        raise ValueError("ssid is required")
    ssid = fields["ssid"]
    encoding = fields.get("encoding", "utf-8")
    ssid_octets(ssid, encoding)
    mac_mode = fields.get("mac_mode", "off")
    mac_list = admission_list(mac_mode, fields.get("mac_list", ()))

    password = fields.get("password", "")
    if not isinstance(password, str):
        raise ValueError("password must be a string")
    if len(password.encode("utf-8")) > 63 and not re.fullmatch(r"[0-9A-Fa-f]{64}", password):
        raise ValueError("password must be 63 bytes or fewer")

    vlan = fields.get("vlan", 0)
    if isinstance(vlan, bool) or not isinstance(vlan, int) or vlan < 0 or vlan > 4094:
        raise ValueError("vlan must be an integer between 0 and 4094")

    security = fields.get("security", "psk")
    auth = fields.get("auth", "auto")
    cipher = fields.get("cipher", "aes")
    if not isinstance(security, str) or security not in SECURITY_SUITE:
        raise ValueError(f"unsupported security type: {security!r}")
    if not isinstance(auth, str) or auth not in AUTH_CODES:
        raise ValueError(f"unsupported auth: {auth!r}")
    if not isinstance(cipher, str) or cipher not in CIPHER_CODES:
        raise ValueError(f"unsupported cipher: {cipher!r}")

    description = fields.get("description", "")
    if not isinstance(description, str) or len(description) > 50 or any(ord(c) < 32 for c in description):
        raise ValueError("Use up to 50 characters for the description")
    rekey = _number(fields.get("rekey", 86400), 0, 604800)
    if 0 < rekey < 30:
        raise ValueError("Use 0 or 30 to 604800 seconds")
    bandwidth = fields.get("bandwidth", "off")
    if bandwidth not in ("off", "shared", "individual"):
        raise ValueError("Invalid bandwidth mode")
    up, down = (_number(fields.get(k, 0), 0, 1048576000) for k in ("upstream", "downstream"))
    radius_ip = ""
    if security == "open":
        password = ""
    if security == "sae" and not 8 <= len(password.encode()) <= 63:
        raise ValueError("Use a password of 8 to 63 bytes")
    if security == "sae" and (auth != "auto" or cipher != "aes"):
        raise ValueError("WPA3 transition mode requires automatic authentication and AES")
    if security == "radius":
        try:
            radius_ip = str(ipaddress.IPv4Address(str(fields.get("radius_ip", ""))))
        except ValueError as exc:
            raise ValueError("Invalid RADIUS IPv4 address") from exc
        if not password:
            raise ValueError("Enter a RADIUS secret")
    if any(c in password for c in ("\x00", "\r", "\n")):
        raise ValueError("Invalid wireless password")
    network = WifiNetwork(
        ssid=ssid.strip(), description=description, rekey=rekey, bandwidth=bandwidth,
        encoding=encoding, mac_mode=mac_mode, mac_list=mac_list,
        upstream=up if bandwidth != "off" else 0, downstream=down if bandwidth != "off" else 0,
        max_clients=_number(fields.get("max_clients", 100), 1, 255),
        isolate=_as_bool(fields.get("isolate", False), "isolate"),
        radius_ip=radius_ip, radius_port=_number(fields.get("radius_port", 1812), 1, 65535),
        password=password,
        vlan=vlan,
        security=security,
        auth=auth,
        cipher=cipher,
        hidden=_as_bool(fields.get("hidden", False), "hidden"),
        enabled=_as_bool(fields.get("enabled", True), "enabled"),
    )
    # Fail early with the same encode constraints used on push.
    _suite(network)
    network.limits_kbytes()
    return network


def _tlv(element_type: int, value: bytes) -> bytes:
    return struct.pack(">HH", element_type, len(value)) + value


def encode(slot: Slot, txid: int, network: WifiNetwork, *, clear_limits=False) -> bytes:
    if network.security not in SECURITY_SUITE:
        raise ValueError(f"unsupported security type: {network.security!r}")
    suite = _suite(network)
    ssid = network.ssid_bytes()
    password = network.password.encode("utf-8")
    if len(password) > 63 and not re.fullmatch(rb"[0-9A-Fa-f]{64}", password):
        raise ValueError("password must be 63 bytes or fewer")

    wlan_header = bytearray(slot.header)
    wlan_header[-1] = 0x00 if network.hidden else 0x01
    wlan_value = bytes(wlan_header) + ssid
    vendor_rest = (
        bytes((slot.radio_id, slot.wlan_id))
        + struct.pack(">H", network.vlan)
        + struct.pack(">H", network.max_clients)
        + suite
    )
    if network.security != "open":
        vendor_rest += struct.pack(">H", len(password)) + password
    vendor_value = (
        struct.pack(">I", VENDOR_ID)
        + VENDOR_PREFIX
        + struct.pack(">H", len(vendor_rest))
        + vendor_rest
    )
    body = _tlv(ELEMENT_WLAN, wlan_value) + _tlv(ELEMENT_VENDOR, vendor_value)

    if network.bandwidth != "off" or clear_limits:
        # Vendor 69: mode, upload, download, radio and WLAN.
        mode = {"off": 1, "shared": 2, "individual": 3}[network.bandwidth]
        limits = struct.pack(">BIIBB", mode, *network.limits_kbytes(), slot.radio_id, slot.wlan_id)
        body += _tlv(ELEMENT_VENDOR, struct.pack(">IHHH", 0, 0, 69, len(limits)) + limits)
    header = bytearray(cc.CONTROL_HEADER)
    header[0:4] = b"\x00\x10\x43\x00"
    header[9:11] = cc.VENDOR_MARKER
    header[11] = cc.WLAN_CONFIG_REQUEST
    header[12] = txid & 0xFF
    header[13:15] = (len(body) + 3).to_bytes(2, "big")
    return bytes(header) + body


def encode_delete(slot: Slot, txid: int) -> bytes:
    body = _tlv(1027, bytes((slot.radio_id, slot.wlan_id)))
    header = bytearray(cc.CONTROL_HEADER)
    header[0:4] = b"\x00\x10\x43\x00"
    header[9:11] = cc.VENDOR_MARKER
    header[11] = cc.WLAN_CONFIG_REQUEST
    header[12] = txid & 0xFF
    header[13:15] = (len(body) + 3).to_bytes(2, "big")
    return bytes(header) + body


def decode(reply: bytes, *, encoding=None) -> WifiNetwork | None:
    wlan, rest, limits = b"", b"", b""
    for kind, data in cc.elements(reply):
        if kind == ELEMENT_WLAN:
            wlan = data
        elif kind == ELEMENT_VENDOR and len(data) >= 10:
            subtype = int.from_bytes(data[6:8], "big")
            if subtype in (9, 99):
                rest = data[10:]
            elif subtype == 69:
                limits = data[10:]
    if len(wlan) < 19 or len(rest) < 9:
        return None
    security = next((k for k, v in SECURITY_SUITE.items() if v == rest[8]), None)
    if security is None:
        return None
    # CAPWAP carries octets only. Prefer an explicit hint for ambiguous byte sequences.
    for codec in (("utf-8", "gbk") if encoding is None else (encoding,)):
        if codec not in ("utf-8", "gbk"):
            return None
        try:
            ssid = wlan[19:].decode(codec)
            if ssid_octets(ssid, codec) == wlan[19:]:
                break
        except (ValueError, LookupError):
            continue
    else:
        return None
    net = WifiNetwork(ssid, encoding=codec, hidden=not wlan[18], security=security,
                      vlan=int.from_bytes(rest[2:4], "big"), max_clients=int.from_bytes(rest[4:6], "big"),
                      isolate=bool(rest[7]))
    if security != "open":
        off = 21 if security == "radius" else 15
        if len(rest) < off + 2:
            return None
        net.auth = next((k for k, v in AUTH_CODES.items() if v == rest[9]), "auto")
        net.cipher = next((k for k, v in CIPHER_CODES.items() if v == rest[10]), "aes")
        net.rekey = int.from_bytes(rest[11:15], "big")
        if security == "radius":
            net.radius_ip = str(ipaddress.IPv4Address(rest[15:19]))
            net.radius_port = int.from_bytes(rest[19:21], "big")
        size = int.from_bytes(rest[off:off+2], "big")
        if off + 2 + size > len(rest):
            return None
        net.password = rest[off+2:off+2+size].decode("utf-8", "replace")
    if len(limits) == 11 and limits[9:] == rest[:2]:
        mode, up, down = struct.unpack(">BII", limits[:9])
        net.bandwidth = {2: "shared", 3: "individual"}.get(mode, "off")
        if net.bandwidth != "off":
            net.upstream, net.downstream = up * 8, down * 8
    return net


COUNTRIES = ("CN", "HK", "TW", "SG", "JP", "US", "DE", "FR")

_COUNTRY_ELEMENT_TYPE = 1046


def maybe_patch_country(message: bytes, country: str | None) -> bytes:
    if not country:
        return message
    if country not in COUNTRIES:
        raise ValueError(f"unsupported country: {country!r}")
    suffix = country.encode("ascii") + b" \x00"
    out = bytearray(message)
    offset = cc.CONTROL_HEADER
    while offset + 4 <= len(out):
        element_type = int.from_bytes(out[offset : offset + 2], "big")
        length = int.from_bytes(out[offset + 2 : offset + 4], "big")
        value_at = offset + 4
        if element_type == _COUNTRY_ELEMENT_TYPE and length == 16:
            out[value_at + 12 : value_at + 16] = suffix
            return bytes(out)
        offset = value_at + length
    return message


def has_country_element(message: bytes) -> bool:
    offset = cc.CONTROL_HEADER
    while offset + 4 <= len(message):
        element_type = int.from_bytes(message[offset : offset + 2], "big")
        length = int.from_bytes(message[offset + 2 : offset + 4], "big")
        if element_type == _COUNTRY_ELEMENT_TYPE and length == 16:
            return True
        offset = offset + 4 + length
    return False


def seed_networks() -> dict[str, WifiNetwork]:
    return {
        "radio1_wlan1": WifiNetwork(ssid="TPAC_2.4G", enabled=False),
        "radio1_wlan2": WifiNetwork(ssid="TPAC_Guest_2.4G", vlan=4084, enabled=False),
        "radio1_wlan3": WifiNetwork(ssid="TPAC_IoT", hidden=True, enabled=False),
        "radio2_wlan1": WifiNetwork(ssid="TPAC_Guest", enabled=False),
        "radio2_wlan2": WifiNetwork(ssid="TPAC", enabled=False),
    }


DEFAULT_PROFILE = "default"
DEFAULT_SLOTS = ("radio1_wlan1", "radio2_wlan2")
GUEST_LOW = "radio1_wlan2"
LEGACY_DEFAULT_SLOTS = (DEFAULT_SLOTS[0], GUEST_LOW, DEFAULT_SLOTS[1])
SEEDED_PROFILES = {"iot": ("radio1_wlan3",), "guest": (GUEST_LOW, "radio2_wlan1")}


def migrate_guest(profiles):
    """Move the untouched, disabled factory example only. Never recreate a deleted profile."""
    default = profiles.get(DEFAULT_PROFILE, {})
    old = default.get(GUEST_LOW)
    # Description is excluded from WifiNetwork.__eq__ but is still a user edit.
    if old is None or vars(old) != vars(seed_networks()[GUEST_LOW]):
        return
    guest = profiles.get("guest")
    if guest is not None and not any(k.startswith("radio1_") for k in guest):
        profiles["guest"] = {GUEST_LOW: old, **guest}
    del default[GUEST_LOW]


class ProfileStore:

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = RLock()  # capacity validation reads sibling profiles
        self._profiles: dict[str, dict[str, WifiNetwork]] = {}
        self._paused: dict[str, list[str]] = {}
        first_run = not path.exists()
        self._load()
        self._ensure_builtin(first_run)

    def _load(self) -> None:
        try:
            raw = json.loads(self._path.read_text())
        except FileNotFoundError:
            return
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            LOG.warning("ignoring unreadable profile store %s: %s", self._path, exc)
            return
        if not isinstance(raw, dict):
            raise ValueError(f"{self._path} must contain a JSON object")
        profiles_raw = raw["profiles"] if "profiles" in raw else raw
        if not isinstance(profiles_raw, dict):
            raise ValueError(f"{self._path} profiles must be an object")
        for name, slots in profiles_raw.items():
            if not isinstance(slots, dict):
                raise ValueError(f"profile {name!r} must be an object of slots")
            self._profiles[name] = {
                slot_name: network_from_json(fields) for slot_name, fields in slots.items()
            }

        paused = raw.get("paused") if "profiles" in raw else None
        if isinstance(paused, dict):
            for name, keys in paused.items():
                slots = self._profiles.get(name, {})
                if (isinstance(keys, list) and keys and all(isinstance(k, str) and k in slots for k in keys)
                        and not any(n.enabled for n in slots.values())):
                    self._paused[name] = list(dict.fromkeys(keys))

    def _ensure_builtin(self, first_run: bool) -> None:
        seeds = seed_networks()
        migrate_guest(self._profiles)
        existing = self._profiles.get(DEFAULT_PROFILE, {})
        self._profiles[DEFAULT_PROFILE] = {
            k: existing.get(k, seeds[k]) for k in LEGACY_DEFAULT_SLOTS if k in DEFAULT_SLOTS or k in existing
        }
        if first_run:
            for name, keys in SEEDED_PROFILES.items():
                self._profiles[name] = {k: seeds[k] for k in keys}
        self._save()

    def _resume_slots(self, name, slots):
        if any(n.enabled for n in slots.values()):
            return []
        keys = self._paused.get(name, list(slots) if len(slots) == 1 else [])
        if any(k not in slots or (slots[k].security in ("psk", "sae")
                                  and len(slots[k].password.encode()) < 8) for k in keys):
            return []
        return list(keys)

    def _save(self) -> None:
        raw = {
            "profiles": {
                name: {slot_name: network.stored() for slot_name, network in slots.items()}
                for name, slots in self._profiles.items()
            },
        }
        if self._paused:
            raw["paused"] = self._paused
        atomic_write_json(self._path, raw)

    def list(self) -> list[dict]:
        with self._lock:
            return [
                {
                    "name": name,
                    "builtin": name == DEFAULT_PROFILE,
                    "resume_slots": self._resume_slots(name, slots),
                    "dual_mode": dual_mode(slots) if name != DEFAULT_PROFILE else None,
                    "wlans": {
                        slot_name: {
                            "description": n.description, "isolate": n.isolate, "rekey": n.rekey,
                            "max_clients": n.max_clients, "bandwidth": n.bandwidth,
                            "upstream": n.upstream, "downstream": n.downstream,
                            "radius_ip": n.radius_ip, "radius_port": n.radius_port,
                            "ssid": n.ssid, "encoding": n.encoding, "ssid_bytes": len(n.ssid_bytes()),
                            "mac_mode": n.mac_mode, "mac_list": list(n.mac_list),
                            "vlan": n.vlan,
                            "security": n.security,
                            "auth": n.auth,
                            "cipher": n.cipher,
                            "hidden": n.hidden,
                            "enabled": n.enabled,
                            "needs_password": n.security in ("psk", "sae") and len(n.password.encode()) < 8,
                            "band": SLOT_BY_NAME[slot_name].band if slot_name in SLOT_BY_NAME else None,
                        }
                        for slot_name, n in slots.items()
                    },
                }
                for name, slots in sorted(self._profiles.items())
            ]

    def all(self) -> dict[str, dict[str, WifiNetwork]]:
        with self._lock:
            return {name: dict(slots) for name, slots in sorted(self._profiles.items())}

    def get(self, name: str) -> dict[str, WifiNetwork] | None:
        with self._lock:
            return self._profiles.get(name)

    def save(self, name: str, networks: dict[str, WifiNetwork], *, validate=None) -> None:
        if name == DEFAULT_PROFILE:
            raise ValueError("the default profile is edited, not replaced")
        if not name or not all(slot in SLOT_BY_NAME for slot in networks):
            raise ValueError("invalid profile name or slot")
        with self._lock:
            if validate:
                validate(dict(networks))
            self._paused.pop(name, None)
            self._profiles[name] = dict(networks)
            self._save()

    def edit_band(self, name: str, networks: dict[str, WifiNetwork], *, validate=None) -> None:
        """Apply only SSID and optional passphrase under the store lock."""
        with self._lock:
            current = self._profiles.get(name, {})
            if (name == DEFAULT_PROFILE or dual_mode(current) != "split"
                    or len(networks) != 1 or not networks.keys() <= current.keys()
                    or not all(n.enabled and n.security == "psk" for n in current.values())):
                raise ValueError("Reload the dual-band profile and try again")
            slot, edit = next(iter(networks.items()))
            if any(n.ssid == edit.ssid for k, n in current.items() if k != slot):
                raise ValueError("Enter different 2.4 GHz and 5 GHz SSIDs.")
            if edit.password and len(edit.password.encode()) < 8:
                raise ValueError("Use a password of 8 to 63 bytes")
            original = current[slot]
            updated = replace(original, ssid=edit.ssid, encoding=edit.encoding,
                              password=edit.password or original.password)
            if validate:
                validate({**current, slot: updated})
            self._profiles[name] = {**current, slot: updated}
            self._save()

    def merge(self, name: str, networks: dict[str, WifiNetwork], *, validate=None, legacy_import=False) -> None:
        if not name or not all(slot in SLOT_BY_NAME for slot in networks):
            raise ValueError("invalid profile name or slot")
        with self._lock:
            existing = self._profiles.get(name, {})
            merged = dict(networks)
            if name == DEFAULT_PROFILE:
                allowed = LEGACY_DEFAULT_SLOTS if legacy_import or GUEST_LOW in existing else DEFAULT_SLOTS
                if not set(merged) <= set(allowed):
                    raise ValueError("Only existing networks in the default profile can be edited")
                merged = {**{k: replace(v) for k, v in existing.items()}, **merged}
            for slot, network in merged.items():
                if not network.password and slot in existing and network.security == existing[slot].security != "open":
                    network.password = existing[slot].password
            if validate:
                validate(merged)
            # Store the previous active subset in the same atomic file as the WLANs.
            # A replacement or change of identity must not inherit a stale selection.
            if (any(n.enabled for n in merged.values()) or merged.keys() != existing.keys()
                    or any((n.ssid, n.security) != (existing[k].ssid, existing[k].security)
                           for k, n in merged.items())):
                self._paused.pop(name, None)
            elif active := [k for k, n in existing.items() if n.enabled]:
                self._paused[name] = active
            self._profiles[name] = merged
            self._save()

    def duplicate(self, name: str, new_name: str) -> bool:
        if not new_name or new_name == DEFAULT_PROFILE:
            raise ValueError("new_name is required and cannot be the default profile")
        with self._lock:
            networks = self._profiles.get(name)
            if networks is None:
                return False
            self._paused.pop(new_name, None)
            self._profiles[new_name] = dict(networks)
            self._save()
            return True

    def delete(self, name: str) -> bool:
        if name == DEFAULT_PROFILE:
            raise ValueError("the default profile cannot be deleted")
        with self._lock:
            if name not in self._profiles:
                return False
            self._paused.pop(name, None)
            del self._profiles[name]
            self._save()
            return True
