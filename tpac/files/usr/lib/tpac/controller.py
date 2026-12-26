"""TPAC access controller: discovery, adoption, control sessions, profiles, and clients."""
from __future__ import annotations

from dataclasses import replace
import itertools
import json
from collections import deque
import logging
import socket
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import capwap
from . import diagnostics, event_history
from . import maintenance
from . import capwap_control as cc
from . import control, radio, led
from .radio_manager import RadioManager, BUSY
from .operations import Operations
from . import stations, slot_limits
from . import upgrade
from . import wifi_profile as wp
from .client_address import ClientAddresses, SwitchCheck
from .client_disconnect import Disconnects
from .identity import AcIdentity
from .persist import atomic_write_json
from .tls import DtlsSession

LOG = logging.getLogger("tpac.controller")

ROAM_ADDRESS_WINDOW = 60.0

# Keep clear of the built-in JOIN sequence, extra WLAN blocks (80..a3)
# and the config file (f0). Every step, including both jumps, must advance
# by less than half of the 8-bit sequence space. On the 2018 WTP, cycling
# a0..ef alone looks like a backwards jump and can silently lose the next
# request even though its predecessor was acknowledged.
LIVE_TXIDS = (*range(0xA4, 0xF0), *range(0x30, 0x80))


def interface_mac(interface: str) -> bytes:
    try:
        raw = Path(f"/sys/class/net/{interface}/address").read_text().strip()
        return bytes(int(part, 16) for part in raw.split(":"))
    except (OSError, ValueError):
        LOG.warning("cannot read MAC of %s", interface)
        return b"\x00" * 6


def interface_ipv4(interface: str) -> bytes:
    try:
        import socket as _socket
        import fcntl
        import struct as _struct

        with _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM) as probe:
            packed = fcntl.ioctl(
                probe.fileno(),
                0x8915,
                _struct.pack("256s", interface.encode()[:15]),
            )
        return packed[20:24]
    except (OSError, ImportError):
        LOG.warning("cannot read IPv4 of %s", interface)
        return b"\x00\x00\x00\x00"

DEVICE_TTL = 300.0
STATE_SAVE_INTERVAL = 60.0
JOURNAL_MAX_BYTES = 5 * 1024 * 1024
LED_SETTLE_SECONDS = 45.0
REQUEST_TTL = 120.0
CONTROL_TTL = 120.0
APPLY_TIMEOUT = 240.0
LIVE_APPLY_TIMEOUT = 45.0


def _is_client_hello(record: bytes) -> bool:
    return (
        len(record) > 14
        and record[0] == 22
        and int.from_bytes(record[3:5], "big") == 0
        and record[13] == 1
    )


class Controller:

    def __init__(
        self,
        *,
        ac_name: str,
        ac_firmware: str,
        certificate: Path,
        key: Path,
        interface: str,
        port: int = 5246,
        control_ttl: float = CONTROL_TTL,
        state_dir: Path | None = None,
    ) -> None:
        self.ac_name = ac_name
        self.ac_identity = AcIdentity(model=ac_name, firmware=ac_firmware)
        self.ac_firmware = ac_firmware
        self._certificate = certificate
        self._key = key
        self._control_ttl = control_ttl
        self._lock = threading.RLock()
        self._stopping = threading.Event()
        self._devices: dict[str, dict] = {}
        self._sessions: dict[tuple[str, int], DtlsSession] = {}
        self._requests: dict[tuple, float] = {}
        self._outbound: dict[bytes, float] = {}
        self._ip_identity: dict[str, str] = {}
        self.on_change = None
        self.on_event = None
        self.last_request_at: str | None = None
        self.counters = {
            "discovery_requests": 0,
            "discovery_responses": 0,
            "duplicate_requests": 0,
            "dtls_records_in": 0,
            "dtls_records_out": 0,
        }
        self._state_path = (state_dir / "tpac-state.json") if state_dir else None
        self._adopted: set[str] = set()
        self._auto_bind: set[str] = set()
        self._device_profile: dict[str, list[str]] = {}
        self._device_networks: dict[str, dict[str, wp.WifiNetwork]] = {}
        self._port_vlans: dict[str, list[int]] = {}
        self._port_pending: dict[str, tuple[int, list[int]]] = {}
        self._port_status: dict[str, str] = {}
        self._ap_aliases: dict[str, str] = {}
        self._device_country: dict[str, str] = {}
        self._device_info: dict[str, dict] = {}
        self._client_ap: dict[str, str] = {}
        self._left_at: dict[str, float] = {}
        self._last_saved = 0.0
        self._next_bridge_check = 0.0
        self._presence: dict[str, str] = {}
        self._presence_slot: dict[str, tuple] = {}
        self.disassoc_grace = stations.DISASSOC_GRACE
        self.client_grace: dict[str, float] = {}
        self.retention_days = 7
        self._roam_until: dict[str, float] = {}
        self._sync_version = 0x23
        self._apply_status: dict[str, dict] = {}
        self._live_txid: dict[str, int] = {}
        self._stations = stations.StationTable()
        self.disconnects = Disconnects(self)
        self._links = {}
        self._policies = {}
        self._led_events = {}
        self._led: dict[str, str] = {}
        self._led_desired: dict[str, bool] = {}
        self._led_written: dict[str, float] = {}
        self._joining: set[str] = set()
        self._upgrades: dict[str, dict] = {}
        self._events: deque[dict] = deque(maxlen=500)
        self._event_seq = 0
        self._history = event_history.restore(state_dir)
        self.profiles = wp.ProfileStore(
            (state_dir / "tpac-profiles.json") if state_dir else Path("tpac-profiles.json")
        )
        self.radios = RadioManager(self)
        self.operations = Operations(self)
        self._load_state()
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._socket.bind(("0.0.0.0", port))
        self._client_addresses = ClientAddresses(interface)
        self._switch_check = SwitchCheck()
        self._local_ip = interface_ipv4(interface)


    def _load_state(self) -> None:
        if self._state_path is None:
            return
        try:
            raw = json.loads(self._state_path.read_text())
        except FileNotFoundError:
            return
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            LOG.warning("ignoring unreadable state file %s: %s", self._state_path, exc)
            return
        if not isinstance(raw, dict):
            raise ValueError(f"{self._state_path} must contain a JSON object")
        adopted = raw.get("adopted", [])
        device_profile = raw.get("device_profile", {})
        device_networks = raw.get("device_networks", {})
        device_country = raw.get("device_country", {})
        led_desired = raw.get("led_desired", {})
        device_info = raw.get("device_info", {})
        stations_saved = raw.get("stations", {})
        presence = raw.get("presence", {})
        client_ip = raw.get("client_ip", {})
        for name, value in (
            ("adopted", adopted),
            ("device_profile", device_profile),
            ("device_networks", device_networks),
            ("device_country", device_country),
            ("led_desired", led_desired),
            ("led_policies", raw.get("led_policies", {})),
            ("led_events", raw.get("led_events", {})),
            ("device_info", device_info),
            ("stations", stations_saved),
            ("presence", presence),
            ("client_ip", client_ip),
        ):
            if name == "adopted":
                if not isinstance(value, list):
                    raise ValueError(f"state field {name!r} must be a list")
            elif not isinstance(value, dict):
                raise ValueError(f"state field {name!r} must be an object")
        self._adopted = set(adopted)
        aliases = raw.get("ap_aliases", {})
        if isinstance(aliases, dict):
            self._ap_aliases = {k: v for k, v in aliases.items()
                                if k in self._adopted and isinstance(v, str) and v}
        self._auto_bind = {n for n in raw.get("auto_bind", []) if isinstance(n, str)
                           and n != wp.DEFAULT_PROFILE and self.profiles.get(n)}
        self._device_profile = {
            identity: [names] if isinstance(names, str) else list(names)
            for identity, names in device_profile.items()
        }
        self._device_networks = {
            identity: {slot: wp.network_from_json(fields) for slot, fields in slots.items()}
            for identity, slots in device_networks.items()
            if isinstance(slots, dict)
        }
        for identity, vlans in raw.get("port_vlans", {}).items():
            cc.port_vlan_element(vlans)  # Validate persisted vectors before reuse.
            self._port_vlans[identity] = vlans
        self._device_country = dict(device_country)
        for key, policy in raw.get("led_policies", {}).items():
            try:
                if key not in self._adopted:
                    continue
                led.validate(policy)
                self._policies[key] = policy
            except ValueError:
                LOG.warning("Ignoring invalid LED schedule")
        self._led_events = raw.get("led_events", {})
        self._led_desired = {identity: bool(on) for identity, on in led_desired.items()}
        self._device_info = dict(device_info)
        self._sync_version = int(raw.get("sync_version", self._sync_version))
        self._stations.load_last_ips(client_ip)
        self._stations.load(stations_saved)
        for identity, entries in stations_saved.items():
            for entry in entries:
                if entry.get("mac"):
                    self._client_ap.setdefault(entry["mac"], identity)
        self._presence = dict(presence)
        if "presence" not in raw:
            self._presence = {entry["mac"]: identity for identity, entries in stations_saved.items()
                              for entry in entries if entry.get("mac")}
        now = time.monotonic()
        for identity in self._adopted:
            info = self._device_info.get(identity)
            if info is not None:
                self._devices[identity] = {
                    **info,
                    "identity": identity,
                    "status": "adopted",
                    "profiles": self._device_profile.get(identity, []),
                    "first_seen": now,
                    "last_seen": now,
                }

        self.radios.load(raw.get("radios", {}))
        self.operations.load(raw.get("operations_v1"))

    def _save_state(self) -> None:
        if self._state_path is None:
            return
        with self._lock:
            raw = {
                "adopted": sorted(self._adopted),
                "ap_aliases": dict(self._ap_aliases),
                "auto_bind": sorted(self._auto_bind),
                "device_profile": self._device_profile,
                "device_networks": {
                    identity: {slot: net.stored() for slot, net in slots.items()}
                    for identity, slots in self._device_networks.items()
                },
                "device_country": self._device_country,
                "port_vlans": self._port_vlans,
                "radios": self.radios.dump(),
                "operations_v1": self.operations.dump(),
                "led_policies": self._policies,
                "led_events": self._led_events,
                "led_desired": self._led_desired,
                "device_info": self._device_info,
                "sync_version": self._sync_version,
                "client_ip": self._stations.last_ips(),
                "stations": self._stations.export(),
                "presence": dict(self._presence),
            }
            # Keep snapshots ordered with concurrent discovery and UI changes.
            atomic_write_json(self._state_path, raw)

    def adopt(self, identity: str, group=None, preview=None, source="controller") -> bool:
        with self._lock:
            if identity not in self._devices:
                return False
            if identity not in self._adopted:
                names, planned = self.operations.enroll(identity, group, preview, source)
                self._device_profile[identity] = names
                self._device_networks[identity] = planned
                self._devices[identity]["profiles"] = names
            self._adopted.add(identity)
            self._devices[identity]["status"] = "adopted"
            self._snapshot_device_info(identity)
            self._save_state()
        LOG.info("adopted %s", identity)
        self.record(identity, "adopted", "Adopted")
        return True

    _INFO_FIELDS = (
        "protocol", "source_ip", "source_port", "wtp_name", "model",
        "serial_number", "base_mac", "firmware", "hardware",
        "max_radios", "radios_in_use", "mac_type", "mount_type", "channels",
    )

    def _snapshot_device_info(self, identity: str) -> None:
        device = self._devices.get(identity)
        if device is None:
            return
        self._device_info[identity] = {key: device.get(key, "") for key in self._INFO_FIELDS}

    def adopt_or_raise(self, identity: str, group=None, preview=None, source="controller") -> None:
        with self._lock:
            discovered = identity in self._devices
        if not discovered:
            raise ValueError(f"no discovered access point {identity}")
        if not self.adopt(identity, group, preview, source):
            raise ValueError(f"could not adopt {identity}")

    def set_ap_alias(self, identity: str, alias: str) -> str:
        """A controller-local label. Never change the AP identity or send a WLAN update."""
        if not isinstance(identity, str) or not identity.strip():
            raise ValueError("AP identity is required")
        if not isinstance(alias, str) or any(
            not ch.isprintable() and ch != " " for ch in alias
        ):
            raise ValueError("Enter a printable AP alias")
        identity = identity.strip().lower()
        alias = alias.strip()
        if len(alias) > 32:
            raise ValueError("AP alias must be at most 32 characters")
        with self._lock:
            if identity not in self._adopted:
                raise ValueError("Only adopted access points can be renamed")
            old = self._ap_aliases.get(identity, "")
            if old == alias:
                return alias
            if alias:
                self._ap_aliases[identity] = alias
            else:
                self._ap_aliases.pop(identity, None)
            try:
                self._save_state()
            except Exception:
                if old:
                    self._ap_aliases[identity] = old
                else:
                    self._ap_aliases.pop(identity, None)
                raise
        return alias

    def forget_or_raise(self, identity: str, source="controller") -> None:
        if not self.forget(identity, source):
            raise ValueError(f"{identity} is not adopted")

    def forget(self, identity: str, source="controller") -> bool:
        with self._lock:
            if identity not in self._adopted:
                return False
            if identity in self.radios.active:
                raise ValueError(BUSY)
            if self.operations.queue.locked(identity):
                raise ValueError(BUSY)
            self.operations.forget(identity, source)
            self.radios.forget(identity)
            self._adopted.discard(identity)
            self._ap_aliases.pop(identity, None)
            self._device_profile.pop(identity, None)
            self._device_networks.pop(identity, None)
            self._device_country.pop(identity, None)
            self._port_vlans.pop(identity, None)
            self._port_pending.pop(identity, None)
            self._port_status.pop(identity, None)
            self._apply_status.pop(identity, None)
            self._stations.forget(identity)
            self._links.pop(identity, None)
            self._policies.pop(identity, None)
            self._led_events.pop(identity, None)
            self._led.pop(identity, None)
            self._led_written.pop(identity, None)
            self._led_desired.pop(identity, None)
            self._joining.discard(identity)
            if identity in self._devices:
                self._devices[identity]["status"] = "pending"
                self._devices[identity]["profiles"] = []
            remote = self._remote_for(identity)
            self._save_state()
        if remote is not None:
            with self._lock:
                session = self._sessions.pop(remote, None)
            if session is not None:
                session.close()
        LOG.info("forgot %s", identity)
        self.record(identity, "forgotten", "Forgotten")
        return True

    def _close_stale_sessions(self, remote: tuple[str, int]) -> None:
        for stale in [r for r in self._sessions if r[0] == remote[0] and r != remote]:
            LOG.info("closing the session of %s on the old port %s", remote[0], stale[1])
            self._sessions.pop(stale).close()

    def _remote_for(self, identity: str) -> tuple[str, int] | None:
        device = self._devices.get(identity)
        if device is None or not device.get("source_ip"):
            return None
        for remote in self._sessions:
            if remote[0] == device["source_ip"]:
                return remote
        return None

    def _merge_profiles(self, names: list[str], overrides=None, *, identity=None) -> dict[str, wp.WifiNetwork] | None:
        device = self._devices.get(identity, {})
        limits = self.radios.slot_limits(identity)
        legacy = device.get("radio_admin_only")
        if legacy is None and device.get("model"):
            legacy = control.legacy_radio(device["model"], device.get("hardware"), device.get("firmware"))
        profiles = []
        for name in names:
            profile = overrides[name] if overrides and name in overrides else self.profiles.get(name)
            if profile is None:
                return None
            profiles.append((name, profile))
        pair = (control.LEGACY_PAIR if legacy else wp.STANDARD_PAIR) if legacy is not None else None
        networks = slot_limits.assign(profiles, limits, pair, self._device_networks.get(identity, {}))
        if identity is not None and not self.radios.supported(identity):
            if any(w.mac_mode != "off" for w in networks.values()):
                raise ValueError("MAC admission is not verified for this AP")
            if any(w.encoding == "gbk" for w in networks.values()):
                raise ValueError("GBK SSID is not verified for this AP")
        if identity is not None and any(w.security == "sae" for w in networks.values()) and (
                legacy or not str(device.get("model", "")).upper().startswith(("TL-X", "TL-7"))):
            raise ValueError("This AP does not support WPA3")
        return networks

    def _members(self, name: str) -> list[str]:
        return sorted(key for key in self._adopted
                      if name == wp.DEFAULT_PROFILE or name in self._device_profile.get(key, []))

    def profile_members(self, name: str, add: list[str], remove: list[str]) -> dict:
        """Change one profile only. Preflight the entire delta before the first write."""
        if not isinstance(name, str) or not name or name == wp.DEFAULT_PROFILE:
            raise ValueError("Select a custom profile")
        if any(not isinstance(ids, list) or any(not isinstance(i, str) or not i.strip() for i in ids)
               for ids in (add, remove)):
            raise ValueError("Invalid AP selection")
        added, removed = ({i.lower() for i in ids} for ids in (add, remove))
        if added & removed:
            raise ValueError("Invalid AP selection")
        with self._lock:
            if self.profiles.get(name) is None:
                raise ValueError(f"profile {name} not found")
            if removed and name in self._auto_bind:
                raise ValueError("Turn off automatic assignment first")
            plans = {}
            for identity in sorted(added | removed):
                if identity not in self._adopted:
                    raise ValueError(f"{identity} is not adopted")
                current = self._device_profile.get(identity, [])
                if (identity in added) == (name in current):
                    continue  # idempotent, do not reapply or reorder existing profiles
                names = current + [name] if identity in added else [n for n in current if n != name]
                try:
                    if not self._apply(identity, names, self._device_country.get(identity), validate_only=True):
                        raise ValueError("Reload the AP list and try again")
                except ValueError as exc:
                    raise ValueError(f"AP {identity}: {exc}") from exc
                plans[identity] = names
            results = {}
            for identity, names in plans.items():
                self.assign_profiles(identity, names)
                remote = self._remote_for(identity)
                session = self._sessions.get(remote)
                results[identity] = (self._apply_status_locked(identity) if session and session.established
                                     else "next_join")
            return {"ok": True, "members": self._members(name), "results": results}

    @staticmethod
    def _supports_ports(device):
        return (device.get("model") == "TL-AP1308GI-PoE" and device.get("hardware") == "2.0"
                and str(device.get("firmware", "")).split(" Rel.")[0] == "1.0.2 Build 20180831")

    def _ports_for_join(self, identity):
        with self._lock:
            if identity in self._adopted and self._supports_ports(self._devices.get(identity, {})):
                return self._port_vlans.get(identity)
            return None

    def radio_action(self, identity, options):
        with self._lock:
            if identity in self._links or (self.operations.queue.locked(identity) and
                    not (isinstance(options, dict) and options.get("action") in ("recover", "rollback"))):
                raise ValueError(BUSY)
            return self.radios.action(identity, options)

    def _radio_for_join(self, identity, session):
        with self._lock:
            # On the exact verified WTP, the resources and the per-WLAN
            # list arrive in separate events. Do not accept the first 37
            # as a complete bootstrap while the first 45 is still in flight.
            if self.radios.supported(identity):
                session.radio.reporting_slots = True
            config, force = self.radios.for_join(identity, session)
            # A paused AP may retain a matching tag with no running WLANs.
            return config, force or (self.radios.supported(identity) and
                                     (identity in self._links or self._policies.get(identity, {}).get("sync", False)
                                      and self._led_desired.get(identity) is False))

    def set_port_vlans(self, identity, vlans):
        with self._lock:
            refusal = self.reboot_refusal(identity)
            if refusal:
                raise ValueError(refusal)
            device = self._devices[identity]
            if not self._supports_ports(device) or not device.get("radio_admin_only"):
                raise ValueError("Port VLANs are unsupported on this AP or firmware")
            session = self._sessions[self._remote_for(identity)]
            txid = next(self._txid_stream(identity))
            message = cc.port_vlan_message(txid, vlans)
            if (identity in self.radios.active or identity in self._port_pending or self._apply_status_locked(identity) != "confirmed"
                    or not session.queue_ports(message)):
                raise ValueError("AP is busy, retry after configuration completes")
            self._port_pending[identity] = (txid, list(vlans))
            self._port_status[identity] = "pending"
            return {"ok": True, "status": "pending", "transaction": txid}

    def profile_list(self):
        with self._lock:
            return [dict(p, auto_bind=p["name"] in self._auto_bind) for p in self.profiles.list()]

    def profile_options(self, name, options):
        """Patch only known rows, preflight all APs before updating membership."""
        with self._lock:
            current = self.profiles.get(name) if isinstance(name, str) else None
            if not current or not isinstance(options, dict) or options.keys() - {"auto_bind", "wlans"}:
                raise ValueError("Reload the Wi-Fi profile and try again")
            rows = options.get("wlans", {})
            auto = options.get("auto_bind", name in self._auto_bind)
            if not isinstance(auto, bool) or (auto and name == wp.DEFAULT_PROFILE):
                raise ValueError("Invalid automatic assignment")
            if not isinstance(rows, dict) or not rows.keys() <= current.keys():
                raise ValueError("Reload the Wi-Fi profile and try again")
            updated = dict(current)
            for slot, patch in rows.items():
                prior = current[slot]
                if not isinstance(patch, dict) or patch.keys() - vars(prior).keys() - {"extend_band"}:
                    raise ValueError("Invalid advanced wireless setting")
                values = {**vars(prior), **patch}
                extend = values.pop("extend_band", False)
                if not isinstance(extend, bool) or (extend and name == wp.DEFAULT_PROFILE):
                    raise ValueError("Invalid dual-band settings")
                if not patch.get("password"):
                    values["password"] = prior.password if prior.security == values["security"] else ""
                wlan = wp.network_from_json(values)
                if (wlan.enabled or extend) and wlan.security in ("psk", "sae") and len(wlan.password.encode()) < 8:
                    raise ValueError("Use a password of 8 to 63 bytes")
                updated[slot] = wlan
                if extend:
                    other = next(b for b in wp.BANDS if b != wp.SLOT_BY_NAME[slot].band)
                    free = next((s.name for s in wp.SLOTS if s.band == other and s.name not in updated), None)
                    if not free or any(k != slot and n.ssid == wlan.ssid and wp.SLOT_BY_NAME[k].band == other
                                       for k, n in updated.items()):
                        raise ValueError("No free radio slot for this SSID")
                    updated[free] = replace(wlan, enabled=True)
            by_ssid = {}
            for net in updated.values():
                if net.enabled and by_ssid.setdefault(net.ssid, net) != net:
                    raise ValueError("Match advanced settings before combining bands")
            members = self._adopted if auto else self._members(name)
            plans = {}
            for identity in sorted(members):
                names = list(self._device_profile.get(identity, []))
                if name != wp.DEFAULT_PROFILE and name not in names:
                    names.append(name)
                self._apply(identity, names, self._device_country.get(identity),
                            overrides={name: updated}, validate_only=True)
                plans[identity] = names
            self.profiles.merge(name, updated)
            if auto:
                self._auto_bind.add(name)
            else:
                self._auto_bind.discard(name)
            self._save_state()
            return {key: self.assign_profiles(key, names) for key, names in plans.items()}

    def set_profile_vlans(self, name, vlans):
        with self._lock:
            slots = self.profiles.get(name) if isinstance(name, str) else None
            if not slots or not isinstance(vlans, dict) or not vlans or not vlans.keys() <= slots.keys():
                raise ValueError("Reload the Wi-Fi profile and try again")
            by_ssid = {}
            for slot, vid in vlans.items():
                if type(vid) is not int or not 0 <= vid <= 4094:
                    raise ValueError("vlan must be an integer between 0 and 4094")
                if by_ssid.setdefault(slots[slot].ssid, vid) != vid:
                    raise ValueError("Use one VLAN per SSID")
            updated = {k: replace(v, vlan=by_ssid.get(v.ssid, v.vlan)) for k, v in slots.items()}
            return self.save_profile(name, updated, push=True)

    def save_bands(self, name, edits, *, edit_band=False, push=False):
        with self._lock:
            if not name.strip() or name == wp.DEFAULT_PROFILE or not edits or not edits.keys() <= set(wp.BANDS):
                raise ValueError("Invalid dual-band settings")
            networks = wp.band_edit(self.profiles.get(name), edits, edit_band)
            return self.save_profile(name, networks, edit_band=edit_band, replace=not edit_band, push=push)

    def save_profile(self, name, networks, *, edit_band=False, replace=False, push=False):
        with self._lock:
            # Validate every affected AP before persisting an edited profile.
            def validate(candidate):
                for identity in self._members(name):
                    names = self._device_profile.get(identity, [])
                    try:
                        self._apply(identity, names, self._device_country.get(identity),
                                    validate_only=True, overrides={name: candidate})
                    except ValueError as exc:
                        raise ValueError(f"AP {identity}: {exc}") from exc

            write = self.profiles.edit_band if edit_band else self.profiles.save if replace else self.profiles.merge
            write(name, networks, validate=validate)
            return self.push_profile(name) if push else None

    def delete_profile(self, name: str) -> bool:
        with self._lock:
            if self.operations.profile_used(name):
                raise ValueError("Remove fleet bindings before deleting this profile")
            if name != wp.DEFAULT_PROFILE and self.profiles.get(name) is not None:
                auto = name in self._auto_bind
                self._auto_bind.discard(name)
                try:
                    self.profile_members(name, [], self._members(name))
                except ValueError:
                    if auto:
                        self._auto_bind.add(name)
                    raise
                self._save_state()
            return self.profiles.delete(name)

    def assign_profiles(self, identity: str, names: list[str]) -> bool:
        if not isinstance(names, list) or any(not isinstance(n, str) for n in names):
            raise ValueError("names must be a list")
        with self._lock:
            if self._auto_bind.difference(names):
                raise ValueError("Turn off automatic assignment first")
            return self._apply(identity, list(dict.fromkeys(names)), self._device_country.get(identity))

    def set_country(self, identity: str, country: str) -> bool:
        if country not in wp.COUNTRIES:
            raise ValueError(f"unsupported country: {country!r}")
        with self._lock:
            if self._devices.get(identity, {}).get("radio_admin_only"):
                raise ValueError("Country settings are not supported on this AP firmware")
            names = list(self._device_profile.get(identity, []))
        return self._apply(identity, names, country)

    def _apply(self, identity: str, names: list[str], country: str | None,
               *, validate_only=False, overrides=None) -> bool:
        names = [wp.DEFAULT_PROFILE] + [n for n in names if n != wp.DEFAULT_PROFILE]
        networks = self._merge_profiles(names, overrides, identity=identity)
        if networks is None:
            return False
        enabled = {slot: n for slot, n in networks.items() if n.enabled}
        with self._lock:
            old = self._networks_for_identity(identity)
            if identity in self.radios.active or identity in self._links or self.operations.queue.locked(identity):
                raise ValueError(BUSY)
            wlan_change = old.keys() != enabled.keys() or any(
                not previous.same_wlan(enabled[k]) for k, previous in old.items())
            if wlan_change and any(not r["enabled"] for r in self.radios.config(identity).values()):
                raise ValueError("Enable both radios before editing SSIDs")
            if identity not in self._adopted:
                return False
            old_country = self._device_country.get(identity)
            remote = self._remote_for(identity)
            session = self._sessions.get(remote) if remote else None
            live = session is not None and session.established and country == old_country
            previous = self._apply_status.get(identity)
            legacy = session and session.established and self._devices.get(identity, {}).get("radio_admin_only")
            pair = live and legacy and set(control.LEGACY_PAIR) <= old.keys() & enabled.keys()
            state = self._apply_status_locked(identity)
            retry = state in ("failed", "timed_out")
            if legacy and (wlan_change or not live or retry):
                if state == "pending" or session.updating_pair or identity in self._port_pending or maintenance.pending(session):
                    raise ValueError("AP is busy, retry after configuration completes")
                if pair and retry and (not previous.get("live_pair") or
                                       any(i["op"] == "delete" for i in previous["slots"].values())):
                    # A failed join or removal has no reliable baseline for a live edit.
                    pair = live = False
                elif pair and not session.can_update_pair():
                    raise ValueError("AP is busy, retry after configuration completes")
                elif not pair:
                    # Slot/radio topology changes still require a full negotiation.
                    if {wp.SLOT_BY_NAME[k].radio_id for k in old.keys() | enabled.keys()} == {1, 2}:
                        live = False
            if validate_only:
                if live and wlan_change and state == "pending":
                    raise ValueError("AP is busy, retry after configuration completes")
                return True
            replace = set()
            if live and retry:
                if pair:
                    for slot, info in previous["slots"].items():
                        if info["op"] == "unchanged":
                            continue
                        if info["state"] == "succeeded":
                            # A failed final verification/tag must not turn into
                            # a successful no-op when the operator retries.
                            if not previous["pending_slots"]:
                                replace.add(slot)
                        elif info["acks"] == 1:
                            old.pop(slot, None)  # delete succeeded, only add again
                        else:
                            replace.add(slot)
                else:
                    old = {k: n for k, n in old.items()
                           if k not in enabled or previous["slots"].get(k, {}).get("state") == "succeeded"}
            self._device_profile[identity] = list(names)
            self._device_networks[identity] = networks
            if country:
                self._device_country[identity] = country
            else:
                self._device_country.pop(identity, None)
            if identity in self._devices:
                self._devices[identity]["profiles"] = list(names)
            messages: list[bytes] = []
            txids = self._txid_stream(identity)
            if live:
                slots = {
                    slot: {"ssid": n.ssid, "op": "unchanged", "state": "unchanged", "code": None}
                    for slot, n in enabled.items()
                }
                changes = control.live_changes(old, enabled, txids, legacy_pair=pair, replace=replace)
                for op, slot, msgs in changes:
                    network = enabled.get(slot) or old[slot]
                    slots[slot] = {
                        "ssid": network.ssid, "op": op, "state": "configuring", "code": None,
                        "acks": 2 if op == "update" else 1,
                    }
                    messages += msgs
            else:
                slots = {
                    slot: {"ssid": n.ssid, "op": "add", "state": "configuring", "code": None}
                    for slot, n in enabled.items()
                }
            if live and not messages and previous and state not in ("failed", "timed_out"):
                self._save_state()
                return True
            self._apply_status[identity] = {
                "pending_slots": {slot for slot, info in slots.items() if info["state"] == "configuring"},
                "slots": slots,
                "country_pending": bool(country) and not live,
                "started_at": time.monotonic(),
                "sequence_pending": bool(messages),
                "live_pair": bool(pair),
                "timeout": LIVE_APPLY_TIMEOUT if live and not pair else APPLY_TIMEOUT,
            }
            if pair and messages:
                update = control.LegacyUpdate(changes, enabled, self._ap_mac(identity), country, next(txids),
                                              self.radios.config(identity))
                session.queue_pair(update)
            if not live and session is not None:
                self._sessions.pop(remote, None)
            self._save_state()
        self.record(identity, "profiles_selected", "Profiles selected", {
            "profiles": list(names),
            "mode": "live" if live and messages else "no_change" if live
            else "next_join" if session is None else "rejoin",
        })
        if live:
            LOG.info("pushing %d WLAN message(s) to %s on its live session", len(messages), identity)
            if messages and not pair:
                mac = self._ap_mac(identity)
                if mac:
                    self._sync_version += 1
                    self._save_state()
                    messages += control.sync_notify_messages((next(txids), next(txids)), self._sync_version)
                    messages.append(control.config_file_message(next(txids), mac, enabled))
                session.queue_push(messages)
        elif session is not None:
            LOG.info("reconnecting %s to apply profiles %s", identity, names)
            session.close(notify=True)
        LOG.info("assigned profiles %s to %s", names, identity)
        return True

    def reboot_refusal(self, identity: str) -> str | None:
        with self._lock:
            if self.operations.queue.locked(identity):
                return BUSY
            if identity not in self._adopted:
                return "AP not adopted"
            remote = self._remote_for(identity)
            session = self._sessions.get(remote) if remote else None
            if session is None or not session.established:
                return "AP not connected"
        return None

    def reboot(self, identity: str) -> bool:
        with self._lock:
            if identity not in self._adopted or identity in self.radios.active or self.operations.queue.locked(identity):
                return False
            remote = self._remote_for(identity)
            session = self._sessions.get(remote) if remote else None
            if session is None or not session.reboot(next(self._txid_stream(identity))):
                return False
        LOG.info("reboot requested for %s", identity)
        self.record(identity, "reboot_requested", "Reboot requested")
        return True

    def push_profile(self, name: str) -> dict:
        results = {}
        with self._lock:
            for identity in self._members(name):
                try:
                    results[identity] = self.assign_profiles(identity, self._device_profile.get(identity, []))
                except ValueError as error:
                    results[identity] = str(error)
        LOG.info("profile %s pushed to %d device(s)", name, len(results))
        return results

    PROFILE_FILE_FORMAT = "tpac-profiles"
    PROFILE_FILE_VERSION = 1

    BAND_FLAGS = {"2.4G": "2.4GHz", "5G": "5GHz"}

    @staticmethod
    def _slot_order(name: str) -> list[str]:
        if name == wp.DEFAULT_PROFILE:
            return list(wp.LEGACY_DEFAULT_SLOTS)
        return [slot.name for slot in wp.SLOTS]

    def check_new_profile(self, name: str, networks: dict[str, wp.WifiNetwork]) -> None:
        if self.profiles.get(name) is not None:
            return
        if not networks:
            raise ValueError("a profile needs at least one network")
        for slot, network in networks.items():
            if not network.ssid.strip() or not network.password:
                raise ValueError("every network of a new profile needs an SSID and a password")

    def export_profiles(self) -> dict:
        profiles = {}
        for name, slots in self.profiles.all().items():
            wlans: dict[str, dict] = {}
            for slot in self._slot_order(name):
                if slot not in slots:
                    continue
                network = slots[slot]
                fields = {key: value for key, value in vars(network).items() if key != "ssid"}
                band = wp.SLOT_BY_NAME[slot].band
                entry = wlans.setdefault(network.ssid, {"fields": fields, "bands": set()})
                if band in entry["bands"]:
                    raise ValueError("Duplicate SSID on the same band")
                if entry["fields"] != fields:
                    flag = next(k for k, value in self.BAND_FLAGS.items() if value == band)
                    entry.setdefault("per_band", {})[flag] = fields
                entry["bands"].add(band)
            profiles[name] = {
                ssid: {
                    "2.4G": "2.4GHz" in entry["bands"],
                    "5G": "5GHz" in entry["bands"],
                    **entry["fields"],
                    **({"per_band": entry["per_band"]} if "per_band" in entry else {}),
                }
                for ssid, entry in wlans.items()
            }
        return {"format": self.PROFILE_FILE_FORMAT, "version": self.PROFILE_FILE_VERSION, "profiles": profiles}

    def import_profiles(self, data: dict) -> dict:
        if data.get("format") != self.PROFILE_FILE_FORMAT or data.get("version") != self.PROFILE_FILE_VERSION:
            raise ValueError("not a TPAC profile file of a supported version")
        profiles = data.get("profiles")
        if not isinstance(profiles, dict):
            raise ValueError("profiles must be an object keyed by profile name")
        incoming: dict[str, dict[str, wp.WifiNetwork]] = {}
        for name, wlans in profiles.items():
            if not name or not isinstance(wlans, dict):
                raise ValueError("every profile needs a name and an object of networks keyed by SSID")
            free = self._slot_order(name)
            networks: dict[str, wp.WifiNetwork] = {}
            for ssid, fields in wlans.items():
                if not isinstance(fields, dict) or not ssid:
                    raise ValueError(f"profile {name!r} network {ssid!r} must be an object with an SSID")
                flags = [flag for flag in self.BAND_FLAGS if fields.get(flag) is True]
                if not flags:
                    raise ValueError(f"profile {name!r} network {ssid!r} is on no band")
                settings = {k: v for k, v in fields.items() if k not in self.BAND_FLAGS}
                extra = settings.pop("per_band", {})
                if not isinstance(extra, dict) or not extra.keys() <= set(flags):
                    raise ValueError("Invalid dual-band settings")
                for flag in flags:
                    if not isinstance(extra.get(flag, {}), dict):
                        raise ValueError("Invalid dual-band settings")
                    band = self.BAND_FLAGS[flag]
                    slot = next((s for s in free if wp.SLOT_BY_NAME[s].band == band), None)
                    if slot is None:
                        raise ValueError(f"profile {name!r} has no free {band} slot for {ssid!r}")
                    free.remove(slot)
                    try:
                        networks[slot] = wp.network_from_json({**settings, **extra.get(flag, {}), "ssid": str(ssid)})
                    except TypeError as error:
                        raise ValueError(f"profile {name!r} network {ssid!r}: {error}") from error
            incoming[name] = networks
        wp.migrate_guest(incoming)
        for identity in self._adopted:
            names = self._device_profile.get(identity, [])
            self._apply(identity, names, self._device_country.get(identity),
                        overrides=incoming, validate_only=True)
        written = []
        for name, networks in incoming.items():
            if name == wp.DEFAULT_PROFILE:
                self.profiles.merge(name, networks, legacy_import=True)
            else:
                self.profiles.save(name, networks)
            written.append(name)
        for name in written:
            self.push_profile(name)
        LOG.info("imported %d profile(s): %s", len(written), ", ".join(written))
        return {"imported": written}

    def _tick_link(self, identity):
        session = self.radios._link(identity)
        link = self._links.get(identity)
        if link and link.session is not session:
            self._links.pop(identity)
            link = None
        if (not session or identity in self._joining or identity in self.radios.active
                or not self.radios.supported(identity) or self._apply_status_locked(identity) != "confirmed"):
            return
        sync = self._policies.get(identity, {}).get("sync")
        # Manual/timer intent takes precedence over stale periodic LED echoes.
        # Physical changes still follow the reported LED when no write is pending.
        state = self._led.get(identity)
        pending = identity in self._led_written and identity in self._led_desired
        if sync and not pending and state not in ("on", "off"):
            return
        on = not sync or (self._led_desired[identity] if pending else state == "on")
        if not link and on:
            return
        if not link or link.on != on:
            if link and link.pending is not None:
                return
            restore = link.stopped if link and on else None
            if restore == set():
                self._links.pop(identity)
                return
            link = self._links[identity] = led.RadioLink(
                session, on, self.radios.config(identity), self._networks_for_identity(identity),
                self._txid_stream(identity), restore=restore)
        previous = link.phase
        link.step(time.monotonic(), led_confirmed=not sync or (not pending and state == ("on" if on else "off")))
        if link.phase != previous:
            LOG.info("LED radio link %s: %s", identity, link.phase)
        if link.phase == "restored":
            self._links.pop(identity)

    def _led_status(self, identity):
        session = self._sessions.get(self._remote_for(identity))
        reported = getattr(session, "led_reports", {})
        supported, source = led.button_support(session)
        return {"settings": {**led.DEFAULTS, **{k:v for k,v in reported.items() if v is not None},
                             **self._policies.get(identity, {})},
                "led_target": self._led_desired.get(identity) if identity in self._led_written else None,
                "wifi_link": self._links[identity].phase if identity in self._links else None,
                "button_supported": supported, "button_source": source,
                "reported": dict(reported)}

    def _push_policy(self, identity, options):
        session = self._sessions.get(self._remote_for(identity))
        if not session:
            return
        ids = self._txid_stream(identity)
        messages = []
        if "sync" in options and not self.radios.supported(identity):
            messages.append(led.command(next(ids), led.SYNC, 3 if options["sync"] else 1))
        if "locked" in options and led.button_support(session)[0] is True:
            messages.append(led.command(next(ids), led.BUTTON, int(options["locked"])))
        if messages:
            session.queue_push(messages)

    def set_led_policy(self, identity, changes):
        with self._lock:
            if self.operations.queue.locked(identity):
                raise ValueError(BUSY)
            session = self._sessions.get(self._remote_for(identity))
            if (identity not in self._adopted or not session or not session.established
                    or identity in self.radios.active or identity in self._joining):
                return None
            if not isinstance(changes, dict) or not changes:
                raise ValueError("Invalid LED policy")
            if "locked" in changes and led.button_support(session)[0] is not True:
                raise ValueError("Button status unavailable")
            options = {**self._policies.get(identity, {}), **changes}
            p = led.validate(options)
            self._policies[identity] = options
            if changes.keys() - {"locked", "sync"}:
                self._led_events.pop(identity, None)
            self._save_state()
            self._push_policy(identity, changes)
            self._tick_led()
            return self._led_status(identity)

    def _tick_led(self):
        if not self._policies:
            return
        now = datetime.now()
        for identity, options in self._policies.items():
            if not options.get("timer") or identity in self.radios.active or identity in self._joining:
                continue
            event, on = led.latest({**led.DEFAULTS, **options}, now)
            if self._led_events.get(identity) != event and identity in self._adopted:
                self._led_events[identity] = event
                self.set_led(identity, on)

    def set_led(self, identity: str, on: bool) -> bool:
        with self._lock:
            if identity not in self._adopted or identity in self.radios.active or self.operations.queue.locked(identity):
                return False
            self._led_desired[identity] = on
            self._led_written[identity] = time.monotonic()
            self._save_state()
            sent = self._send_led(identity, on)
            if sent and self._policies.get(identity, {}).get("sync"):
                self._tick_link(identity)
            return sent

    def _check_pair(self, identity: str, reports: dict) -> tuple[str, str]:
        """Never reboot the AP in response to radio telemetry."""
        with self._lock:
            status = self._apply_status.get(identity, {})
            failed = ("config_failed", "Dual-band radio verification failed")
            if (identity not in self._joining or identity not in self._adopted
                    or status.get("pending_slots") or status.get("rejected")
                    or any(s["state"] == "failed" for s in status.get("slots", {}).values())):
                return failed
            if not radio.matches(reports, radio.expected(self.radios.config(identity))):
                return failed
            return "config_complete", "Configuration complete"

    def _session_event(self, identity: str, event: str, title: str, data: dict | None = None) -> None:
        if event == "mac_admission_denied" and data:
            self.record(data["mac"], "client_admission_denied", title,
                        dict(ap=identity, ssid=data["ssid"], radio=data["radio"], wlan=data["wlan"]))
            return
        if event == "station_ack":
            with self._lock:
                self.disconnects.ack(identity, data)
            return
        if event == "radio_ack":
            with self._lock:
                link = self._links.get(identity)
                if not link or not link.ack(data):
                    self.radios.ack(identity, data)
            return
        if event == "radio_check":
            event, title = self._check_pair(identity, data or {})
            data = None
        self.record(identity, event, title, data)
        with self._lock:
            if event in ("port_confirmed", "port_failed", "port_timeout"):
                pending = self._port_pending.get(identity)
                if pending and data and data.get("transaction") == pending[0]:
                    del self._port_pending[identity]
                    if event == "port_confirmed":
                        self._port_vlans[identity] = pending[1]
                        self._port_status[identity] = "confirmed"
                        self._save_state()
                    else:
                        self._port_status[identity] = "failed" if event == "port_failed" else "timed_out"
                return
            upgrade = self._upgrades.get(identity)
            if upgrade is not None:
                if event == "upgrade_resetting":
                    upgrade["phase"] = "installing"
                elif event == "upgrade_failed":
                    upgrade.update(phase="failed", error=title)
                elif event in ("joined", "config_reused") and upgrade["phase"] == "installing":
                    upgrade["phase"] = "done"
            if event == "ap_model" and data and identity in self._devices:
                self._devices[identity].update(model=data["model"], radio_admin_only=data["admin_only"])
                self._snapshot_device_info(identity)
                # The JOIN may be the first packet that identifies the model.
                names = self._device_profile.get(identity)
                if names:
                    # Only remap the applied snapshot, never deploy a deferred edit on JOIN.
                    try:
                        planned = self._merge_profiles(names, identity=identity)
                    except ValueError:
                        return
                    def by_band(entries):
                        return sorted((wp.SLOT_BY_NAME[k].band, tuple(vars(v).items())) for k, v in entries.items())
                    if planned is None or by_band(planned) != by_band(self._networks_for_identity(identity)):
                        return
                    if planned != self._device_networks.get(identity):
                        self._device_networks[identity] = planned
                        self._save_state()
                return
            if event in ("joined", "config_reused"):
                reused = event == "config_reused"
                self._links.pop(identity, None)
                self._led.pop(identity, None)
                self._joining.add(identity)
                active_bands = radio.expected(self.radios.config(identity))
                networks = {k: v for k, v in self._networks_for_identity(identity).items()
                            if wp.SLOT_BY_NAME[k].radio_id in active_bands}
                self._apply_status[identity] = {
                    "pending_slots": set() if reused else set(networks),
                    "slots": {
                        slot: {"ssid": n.ssid, "op": "unchanged" if reused else "join",
                               "state": "unchanged" if reused else "configuring", "code": None}
                        for slot, n in networks.items()
                    },
                    "country_pending": not reused and bool(self._device_country.get(identity)),
                    "sequence_pending": True,
                    "started_at": time.monotonic(),
                    "timeout": APPLY_TIMEOUT,
                }
                return
            status = self._apply_status.get(identity)
            if status is not None:
                if event == "config_failed":
                    status["rejected"] = True
                elif event == "config_timeout":
                    status["timed_out"] = True
                elif event == "config_complete":
                    status["sequence_pending"] = False
            if event != "config_complete" or identity not in self._joining:
                return
            if self.radios.active.get(identity, {}).get("phase") == "rejoining":
                self.radios.finish(identity, False)
            self._joining.discard(identity)
            if identity in self._policies:
                self._push_policy(identity, self._policies[identity])
            desired = self.operations.led_target(identity)
        if desired is not None:
            LOG.info("restoring the LED of %s to %s after the join", identity, "on" if desired else "off")
            self._send_led(identity, desired)

    def _send_led(self, identity: str, on: bool) -> bool:
        with self._lock:
            remote = self._remote_for(identity)
            session = self._sessions.get(remote) if remote else None
            if session is None:
                return False
            if identity in self.radios.active:
                return False
            session.queue_push([cc.led_write_message(next(self._txid_stream(identity)), on)])
        LOG.info("LED %s requested for %s", "on" if on else "off", identity)
        return True

    def factory_reset(self, identity: str) -> bool:
        with self._lock:
            if identity not in self._adopted or identity in self.radios.active or self.operations.queue.locked(identity):
                return False
            remote = self._remote_for(identity)
            session = self._sessions.get(remote) if remote else None
            if session is None or not session.factory_reset(next(self._txid_stream(identity))):
                return False
        LOG.info("factory reset requested for %s", identity)
        self.record(identity, "reset_requested", "Factory reset requested")
        return True

    def upgrade(self, identity: str, image: bytes, record: bytes, identifier: bytes) -> bool:
        txids = itertools.cycle(range(1, 256))
        with self._lock:
            if identity not in self._adopted or identity in self.radios.active or self.operations.queue.locked(identity):
                return False
            remote = self._remote_for(identity)
            session = self._sessions.get(remote) if remote else None
            upload = upgrade.Upload(image, record, identifier, next_txid=lambda: next(txids))
            if session is None or not session.start_upload(upload):
                return False
            self._upgrades[identity] = {"upload": upload, "phase": "uploading", "error": ""}
        LOG.info("firmware upload requested for %s", identity)
        self.record(identity, "upgrade_requested", "Firmware upload requested")
        return True

    def upgrade_status(self, identity: str) -> dict | None:
        with self._lock:
            upgrade = self._upgrades.get(identity)
            if upgrade is None:
                return None
            upload = upgrade["upload"]
            percent = len(upload.acked) * 100 // upload.blocks if upload.blocks else 0
            return {"phase": upgrade["phase"], "percent": percent, "error": upgrade["error"]}

    def record(self, identity: str, event: str, title: str, data: dict | None = None, at: float | None = None) -> None:
        epoch = int(at if at is not None else time.time())
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(epoch))
        with self._lock:
            self._event_seq += 1
            record = {"id": self._event_seq, "identity": identity, "event": event, "title": title,
                      "time": stamp, "timestamp": epoch, "data": data or {}}
            self._events.append(record)
            if event in event_history.LINK_EVENTS:
                previous = next((x for x in reversed(self._history)
                                 if x["identity"] == identity and x["event"] in event_history.LINK_EVENTS), None)
                meta = dict(record["data"])
                if previous and event != "client_connect":
                    last = previous["data"]
                    if last.get("bssid"):
                        meta.setdefault("bssid" if event == "sta_disassoc" else "previous_bssid", last["bssid"])
                    if event == "client_roam" and last.get("ap") == meta.get("previous_ap"):
                        for name in ("radio", "ssid"):
                            if last.get(name) is not None:
                                meta.setdefault("previous_"+name, last[name])
                record["data"] = meta
                record = dict(record, _link=uuid.uuid4().hex)
            display = event_history.entry(record)
            if display:
                self._history.append(display)
        LOG.info("event %s: %s", identity, title)
        self._journal(record)
        if self.on_change is not None:
            self.on_change()
        if self.on_event is not None:
            self.on_event(record)

    def observe_link(self, reading, station):
        """Attach terminal evidence to a recent matching link without replaying it.

        Called under the controller lock after checking the live session. Store
        a random event reference instead of a usable station/session credential.
        """
        mac, ap, at = reading["mac"], reading["ap"], reading["timestamp"]
        event = next((x for x in reversed(self._history)
                      if x["identity"] == mac and x["event"] in event_history.LINK_EVENTS), None)
        measured = "interruption_ms" in reading
        target = event and event["data"]
        if (not event or not event.get("_link") or event["event"] == "sta_disassoc"
                or target.get("ap") != ap or target.get("radio") != station.get("radio")
                or event["timestamp"] < (station.get("associated_at") or 0)
                or self._client_ap.get(mac) != ap or at < event["timestamp"]):
            if measured:
                raise ValueError("Client transition not found for this session")
            return
        fields = {k: reading[k] for k in event_history.LINK_METRICS if k in reading}
        # A new BSS within one AP and band is a transition of its own.
        if measured:
            moves = diagnostics.timeline(self._history, mac)
            if (not moves or moves[-1]["event"] not in ("band_change", "roam", "reconnected", "network_change")
                    or reading["transition_at"] != event["timestamp"] or at-event["timestamp"] > 120
                    or "interruption_ms" in target):
                raise ValueError("Client transition not found for this session")
        if target.get("bssid") and fields.get("bssid") and target["bssid"] != fields["bssid"]:
            if measured:
                raise ValueError("Client transition not found for this session")
            self.record(mac, "client_transition", "Client changed radio or WLAN",
                        dict(fields, ap=ap, radio=target.get("radio"), ssid=target.get("ssid"),
                             previous_ssid=target.get("ssid"), previous_radio=target.get("radio"),
                             previous_bssid=target["bssid"]), at=at)
            return
        if all(target.get(k) == v for k, v in fields.items()):
            return
        event["data"] = dict(target, **fields)
        evidence = {k: event["data"][k] for k in event_history.LINK_METRICS if k in event["data"]}
        self._journal(dict(event, event="client_evidence", data=evidence))

    def _journal(self, record: dict) -> None:
        if self._state_path is None:
            return
        line = {k: v for k, v in record.items() if k != "id"}
        try:
            journal = self._state_path.parent / "tpac-events.jsonl"
            if journal.exists() and journal.stat().st_size > JOURNAL_MAX_BYTES:
                journal.replace(journal.parent / "tpac-events.jsonl.1")
            with journal.open("a") as handle:
                handle.write(json.dumps(line, default=str) + "\n")
        except OSError as exc:
            LOG.warning("could not write the event journal: %s", exc)

    def history(self, limit: int) -> dict:
        # A snapshot spans daemon restarts. Never reuse the process-local cursor.
        with self._lock:
            rows = list(self._history)[-limit:]
            aliases = self._ap_aliases.copy()
        result = []
        for row in rows:
            item = dict(row)
            item.pop("_link", None)
            for field, key in (("ap_alias", row["identity"]), ("client_ap_alias", row["data"].get("ap")),
                               ("previous_ap_alias", row["data"].get("previous_ap"))):
                if key in aliases:
                    item[field] = aliases[key]
            result.append(item)
        return {"events": result}

    def events(self, since: int = 0) -> dict:
        with self._lock:
            return {
                "events": [dict(e, ap_alias=self._ap_aliases.get(e["identity"], ""),
                                client_ap_alias=self._ap_aliases.get(e["data"].get("ap"), ""))
                           for e in self._events if e["id"] > since],
                "last": self._event_seq,
            }

    def _ap_mac(self, identity: str) -> bytes | None:
        mac = (self._devices.get(identity) or {}).get("base_mac", "")
        return bytes.fromhex(mac.replace(":", "")) if len(mac) == 17 else None

    def _txid_stream(self, identity: str):
        while True:
            n = self._live_txid.get(identity, 0)
            self._live_txid[identity] = (n + 1) % len(LIVE_TXIDS)
            yield LIVE_TXIDS[n]

    def _set_slot(self, identity: str, slot: str, state: str, code: int | None = None) -> None:
        with self._lock:
            status = self._apply_status.get(identity)
            if status is not None and slot in status["slots"]:
                status["slots"][slot].update(state=state, code=code)
                if state == "succeeded":
                    status["pending_slots"].discard(slot)

    def _slot_data(self, identity: str, slot: str) -> dict:
        info = (self._apply_status.get(identity) or {}).get("slots", {}).get(slot, {})
        return {"slot": slot, "ssid": info.get("ssid", ""), "operation": info.get("op", "")}

    def _mark_wlan_sent(self, identity: str, slot: str) -> None:
        data = self._slot_data(identity, slot)
        info = (self._apply_status.get(identity) or {}).get("slots", {}).get(slot, {})
        if info.get("state") in (None, "unchanged"):
            data["operation"] = "join"
            self.record(identity, "wlan_sent", "WLAN request sent", data)
            return
        self._set_slot(identity, slot, "waiting")
        self.record(identity, "wlan_sent", "WLAN request sent", data)

    def _mark_wlan_confirmed(self, identity: str, slot: str) -> None:
        with self._lock:
            info = (self._apply_status.get(identity) or {}).get("slots", {}).get(slot)
            if info is not None and info.get("acks", 1) > 1:
                info["acks"] -= 1
                return
        data = self._slot_data(identity, slot)
        if data["operation"] in ("", "unchanged"):
            self.record(identity, "wlan_succeeded", "WLAN succeeded", data | {"operation": "join", "result_code": 0})
            return
        self._set_slot(identity, slot, "succeeded", 0)
        self.record(identity, "wlan_succeeded", "WLAN succeeded", data | {"result_code": 0})
        with self._lock:
            status = self._apply_status.get(identity)
            if status is not None:
                status["pending_slots"].discard(slot)

    def _mark_wlan_failed(self, identity: str, slot: str, code: int) -> None:
        data = self._slot_data(identity, slot)
        if data["operation"] in ("", "unchanged"):
            data["operation"] = "join"
        else:
            self._set_slot(identity, slot, "failed", code)
        self.record(identity, "wlan_failed", "WLAN failed", data | {
            "result_code": code, "reason": cc.RESULT_CODES.get(code, f"error code {code}"),
        })

    def _mark_country_confirmed(self, identity: str) -> None:
        with self._lock:
            status = self._apply_status.get(identity)
            changed = status is not None and status["country_pending"]
            if status is not None:
                status["country_pending"] = False
        if changed:
            self.record(identity, "country_applied", "Country applied")

    def _identity_for_ip(self, ip: str) -> str | None:
        for identity in self._adopted:
            info = self._device_info.get(identity)
            if info and info.get("source_ip") == ip:
                return identity
        return None

    def _register_pending(self, ip: str) -> str:
        identity = self._ip_identity.get(ip) or self._identity_for_ip(ip) or ip
        self._ip_identity[ip] = identity
        now = time.monotonic()
        existing = self._devices.get(identity)
        if existing is not None:
            existing["last_seen"] = now
            existing["source_ip"] = ip
            return identity
        self._devices[identity] = {
            "protocol": "capwap",
            "source_ip": ip,
            "source_port": 0,
            "wtp_name": "",
            "model": "",
            "serial_number": "",
            "base_mac": "",
            "firmware": "",
            "hardware": "",
            "first_seen": now,
            "last_seen": now,
            "identity": identity,
            "status": "adopted" if identity in self._adopted else "pending",
            "profiles": self._device_profile.get(identity, []),
        }
        if identity in self._adopted:
            self._snapshot_device_info(identity)
            self._save_state()
        return identity

    def _networks_for_identity(self, identity: str) -> dict[str, wp.WifiNetwork]:
        with self._lock:
            networks = self._device_networks.get(identity)
        if networks is None:
            try:
                networks = self._merge_profiles([wp.DEFAULT_PROFILE], identity=identity)
            except ValueError:
                # Discovery may precede model identification. Keep the AP
                # visible without applying a default it cannot host.
                return {}
        return {slot: n for slot, n in networks.items() if n.enabled}


    def serve_forever(self) -> None:
        LOG.info("CAPWAP controller listening on UDP 5246 as %s", self.ac_name)
        self._socket.settimeout(1.0)
        try:
            while not self._stopping.is_set():
                try:
                    packet, remote = self._socket.recvfrom(65535)
                except socket.timeout:
                    self._maintenance()
                    continue
                except OSError as error:
                    LOG.warning("receiving failed: %s", error)
                    self._maintenance()
                    continue
                try:
                    self.handle(packet, remote)
                except Exception:
                    LOG.exception("handling %s failed", remote)
                self._maintenance()
        finally:
            # Let APs discard stale control sessions before the UDP socket closes.
            with self._lock:
                sessions = list(self._sessions.items())
                self._sessions.clear()
            for peer, session in sessions:
                try:
                    session.close(notify=True)
                except Exception:
                    LOG.exception("could not close control channel to %s", peer)
            self._socket.close()

    def stop(self) -> None:
        self._stopping.set()

    def _maintenance(self) -> None:
        try:
            if time.monotonic() - self._last_saved >= STATE_SAVE_INTERVAL:
                self._last_saved = time.monotonic()
                self._save_state()
        except Exception:
            LOG.exception("periodic state save failed")
        with self._lock:
            sessions = list(self._sessions.values())
            identities = list(self._devices)
            # Feed the next command before the session drains its queue, in
            # the same loop iteration as the preceding ACK.
            for key in self._policies:
                try:
                    self._tick_link(key)
                except (ValueError, OSError):
                    LOG.exception("LED radio link failed for %s", key)
        for session in sessions:
            try:
                session.tick()
            except Exception:
                LOG.exception("session tick failed for %s", session.remote)
        with self._lock:
            try:
                self.radios.tick()
                self._tick_led()
                self.operations.tick()
                self.disconnects.tick()
            except (ValueError, OSError):
                LOG.exception("Radio transaction maintenance failed")
        # Legacy APs may stop sending station statistics. Recent source
        # traffic on the AP uplink is additional evidence, never admission.
        now = time.monotonic()
        if now >= self._next_bridge_check:
            self._next_bridge_check = now + 15
            with self._lock:
                connected = {remote[0] for remote, session in self._sessions.items() if session.established}
                bases = {key: d["base_mac"] for key, d in self._devices.items()
                         if d.get("source_ip") in connected and d.get("base_mac")}
                owners = dict(self._client_ap)
                for identity in set(owners.values()) & bases.keys():
                    if identity in self.radios.active or not self.radios.supported(identity):
                        continue
                    session = self.radios._link(identity)
                    if not session or self._apply_status_locked(identity) != "confirmed":
                        continue
                    readings = session.radio
                    networks = self._networks_for_identity(identity)
                    for number in (1, 2):
                        counts = readings.slots(number)
                        if counts and readings.complete(number, networks):
                            self._stations.refresh_inventory(
                                identity, number, counts, owners, readings.bsses[number][0],
                                readings.slots_changed_at[number])
            if bases and owners:
                rows = stations.bridge_activity(self._client_addresses.native)
                self._stations.refresh_activity(rows, bases, owners)
            with self._lock:
                private_rows = [(ap, s) for ap in set(owners.values()) & bases.keys()
                                if self.radios.supported(ap) and ap not in self._links
                                for s in self._stations_locked(ap)]
            try:
                for ap, mac, since, slot in self._switch_check.check(private_rows, self._client_addresses):
                    with self._lock:
                        if self._client_ap.get(mac) != ap:
                            continue
                        for s in self._stations_locked(ap):
                            if (s["mac"], s["since"], s["slot"]) == (mac, since, slot):
                                session = self.radios._link(ap)
                                if session:
                                    session.station_unreachable(s["radio"], mac)
                                self._stations.apply(ap, [dict(s, op="disassoc")])
                                LOG.info("Old private station %s lost neighbour resolution", mac)
            except OSError:
                LOG.debug("Neighbour check unavailable", exc_info=True)
        # Age silent clients even when nobody is polling /devices.
        for identity in identities:
            try:
                self._stations.snapshot(identity)
            except Exception:
                LOG.exception("station snapshot failed for %s", identity)
        try:
            self._confirm_departures()
            self._update_presence()
            self.expire()
        except Exception:
            LOG.exception("client presence maintenance failed")

    def _update_presence(self) -> None:
        with self._lock:
            owners = dict(self._client_ap)
        listed = self._stations.listed(owners)
        for mac, (identity, entry) in listed.items():
            slot = (entry.get("radio"), entry.get("wlan"))
            previous = self._presence_slot.get(mac)
            self._presence_slot[mac] = slot
            if (self._presence.get(mac) == identity and previous and all(previous) and all(slot) and previous != slot):
                networks = self._networks_for_identity(identity)
                old = networks.get("radio%d_wlan%d" % previous)
                new = networks.get("radio%d_wlan%d" % slot)
                self.record(mac, "client_transition", "Client changed radio or WLAN",
                            dict(ap=identity, previous_radio=previous[0], radio=slot[0],
                                 previous_ssid=old.ssid if old else None, ssid=new.ssid if new else None))
            if mac in self._presence:
                self._presence[mac] = identity
                continue
            self._presence[mac] = identity
            networks = self._networks_for_identity(identity)
            network = networks.get(f"radio{entry['radio']}_wlan{entry['wlan']}") if entry.get("radio") is not None else None
            self.record(mac, "client_connect", "Connected",
                        {"ap": identity, "ssid": network.ssid if network else None, "radio": entry.get("radio")})
        now = time.time()
        for mac in [m for m in self._presence if m not in listed]:
            identity = self._presence.pop(mac)
            with self._lock:
                self._left_at[mac] = now
            radio, wlan = self._presence_slot.pop(mac, (None, None))
            network = self._networks_for_identity(identity).get(f"radio{radio}_wlan{wlan}") if radio else None
            self.record(mac, "sta_disassoc", "Disassociated",
                        {"ap": identity, "ssid": network.ssid if network else None, "radio": radio, "left_at": now},
                        at=now)

    def grace_for(self, mac: str) -> float:
        return self.client_grace.get(mac) or self.disassoc_grace

    def forget_client(self, mac: str) -> None:
        with self._lock:
            self._client_ap.pop(mac, None)
            self._left_at.pop(mac, None)
            self._roam_until.pop(mac, None)
            self._stations.forget_client(mac)

    def save_state(self) -> None:
        self._save_state()

    def is_connected(self, mac: str) -> bool:
        with self._lock:
            return mac in self._presence

    def _confirm_departures(self) -> None:
        for departure in self._stations.departures(self.grace_for):
            identity, mac = departure["identity"], departure["mac"]
            with self._lock:
                # Late reports from the old AP must not disconnect a roaming client.
                if self._client_ap.get(mac, identity) != identity:
                    continue
                self._client_ap.pop(mac, None)
                self._left_at[mac] = departure["left_at"]
                self._presence.pop(mac, None)
                self._presence_slot.pop(mac, None)
            self._save_state()
            network = self._networks_for_identity(identity).get(f"radio{departure['radio']}_wlan{departure['wlan']}")
            self.record(
                mac, "sta_disassoc", "Disassociated",
                {"ap": identity, "ssid": network.ssid if network else None, "left_at": departure["left_at"], "radio": departure["radio"]},
                at=departure["left_at"],
            )

    @property
    def retention_seconds(self) -> float:
        return self.retention_days * 24 * 3600.0

    def left_at(self) -> dict[str, float]:
        with self._lock:
            return dict(self._left_at)

    def handle(self, packet: bytes, remote: tuple[str, int]) -> None:
        if capwap.is_discovery_request(packet):
            self.answer_discovery(packet, remote)
        elif packet.startswith(capwap.DTLS_PREAMBLE):
            self.route_dtls(packet, remote)
        else:
            LOG.info(
                "unrouted %d byte datagram from %s: %s",
                len(packet), remote, packet[:24].hex(),
            )


    def answer_discovery(self, packet: bytes, remote: tuple[str, int]) -> None:
        device = capwap.parse_discovery_request(packet, remote)
        if device is None:
            return
        now = time.monotonic()
        with self._lock:
            identity = device["base_mac"] or device["serial_number"] or remote[0]
            known = self._devices.get(identity)
            # The V2 discovery omits the model until its authenticated JOIN.
            # Keep an existing binding only for the same build and AP.
            if (known and not device.get("model") and known.get("model")
                    and all(known.get(k) == device.get(k) for k in ("hardware", "firmware", "base_mac"))):
                device["model"] = known["model"]
                if "radio_admin_only" in known:
                    device["radio_admin_only"] = known["radio_admin_only"]
            device["first_seen"] = known["first_seen"] if known else now
            device["last_seen"] = now
            adopted = identity in self._adopted
            device["identity"] = identity
            device["status"] = "adopted" if adopted else "pending"
            device["profiles"] = self._device_profile.get(identity, [])
            self._devices[identity] = device
            self._ip_identity[remote[0]] = identity
            if adopted:
                self._snapshot_device_info(identity)
                self._save_state()
            request_key = (remote[0], remote[1], packet[:56])
            previous = self._requests.get(request_key)
            if previous is not None and now - previous < REQUEST_TTL:
                self.counters["duplicate_requests"] += 1
                return
            self._requests[request_key] = now
            self.counters["discovery_requests"] += 1
            self.last_request_at = datetime.now(timezone.utc).isoformat()
        if not adopted:
            return
        response = capwap.build_discovery_response(
            packet,
            ac_name=self.ac_identity.name,
            ac_firmware=self.ac_firmware,
            ac_mac=b"",
            ac_address=self._local_ip,
            ac_model=self.ac_identity.model_string,
        )
        if not capwap.validate_discovery_response(response):
            LOG.error("refusing to send a malformed Discovery Response")
            return
        self._socket.sendto(response, remote)
        with self._lock:
            self.counters["discovery_responses"] += 1
        LOG.info(
            "Discovery Response to %s model=%s serial=%s mac=%s",
            remote,
            device["model"] or "?",
            device["serial_number"] or "?",
            device["base_mac"] or "?",
        )


    def route_dtls(self, packet: bytes, remote: tuple[str, int]) -> None:
        records = capwap.dtls_records(packet)
        if not records:
            LOG.warning(
                "dropped %d byte datagram from %s: preamble=%s type=%s head=%s",
                len(packet),
                remote,
                packet[:4].hex(),
                f"0x{packet[4]:02x}" if len(packet) > 4 else "n/a",
                packet[:16].hex(),
            )
            return
        is_client_hello = any(_is_client_hello(r) for r in records)
        if is_client_hello:
            with self._lock:
                existing = self._sessions.get(remote)
                if existing is not None and existing.established:
                    LOG.info("DTLS re-handshake from %s, replacing the session", remote)
                    existing.close()
                    self._sessions.pop(remote, None)
        with self._lock:
            self.counters["dtls_records_in"] += 1
            session = self._sessions.get(remote)
            if session is None:
                identity = self._ip_identity.get(remote[0])
                if identity is None:
                    if not is_client_hello:
                        LOG.info(
                            "ignoring non-ClientHello DTLS-shaped datagram from unknown %s",
                            remote,
                        )
                        return
                    identity = self._register_pending(remote[0])
                if identity not in self._adopted:
                    LOG.warning(
                        "refusing DTLS from unadopted %s (identity=%s)", remote, identity,
                    )
                    return
                session = DtlsSession(
                    remote,
                    self._certificate,
                    self._key,
                    lambda data: self._send_to_ap(remote, data),
                    self._local_ip,
                    networks_for=lambda identity=identity: self._networks_for_identity(identity),
                    radio_for=lambda s, identity=identity: self._radio_for_join(identity, s),
                    port_vlans_for=lambda identity=identity: self._ports_for_join(identity),
                    maintenance_for=lambda identity=identity: maintenance.for_join(self.operations, identity),
                    country=self._device_country.get(identity),
                    on_wlan_confirmed=lambda slot, identity=identity: self._mark_wlan_confirmed(identity, slot),
                    on_country_confirmed=lambda identity=identity: self._mark_country_confirmed(identity),
                    on_event=lambda event, title, data=None, identity=identity: self._session_event(identity, event, title, data),
                    on_wlan_sent=lambda slot, identity=identity: self._mark_wlan_sent(identity, slot),
                    on_stations=lambda events, identity=identity: self._client_events(identity, events),
                    on_led=lambda state, identity=identity: self._set_led(identity, state),
                    on_report=lambda identity=identity: self._touch_report(identity),
                    on_wlan_failed=lambda slot, code, identity=identity: self._mark_wlan_failed(identity, slot, code),
                    ap_mac=self._ap_mac(identity),
                    ac_identity=self.ac_identity,
                    hardware=self._devices.get(identity, {}).get("hardware", ""),
                    firmware=self._devices.get(identity, {}).get("firmware", ""),
                )
                self._sessions[remote] = session
                self._close_stale_sessions(remote)
        for record in records:
            LOG.debug(
                "DTLS in from %s: content=%d hs=%s len=%d head=%s",
                remote,
                record[0],
                record[13] if record[0] == 22 and len(record) > 13 else "-",
                len(record),
                record[:12].hex(),
            )
            session.feed(record)

    def _send_to_ap(self, remote: tuple[str, int], record: bytes) -> None:
        datagram = capwap.dtls_record_header(len(record)) + record
        self._socket.sendto(datagram, remote)
        with self._lock:
            self.counters["dtls_records_out"] += 1


    def expire(self) -> None:
        now = time.monotonic()
        with self._lock:
            self._requests = {
                key: seen for key, seen in self._requests.items() if now - seen <= REQUEST_TTL
            }
            self._devices = {
                key: device
                for key, device in self._devices.items()
                if key in self._adopted or now - device["last_seen"] <= DEVICE_TTL
            }
            stale = [
                remote
                for remote, session in self._sessions.items()
                if now - session.last_seen > maintenance.session_ttl(session, self._control_ttl)
            ]
            timed_out = [self._ip_identity.get(remote[0]) for remote in stale]
            for remote in stale:
                self._sessions.pop(remote).close()
        for identity in timed_out:
            if identity:
                self.record(identity, "channel_timeout", "Control channel timed out")

    def _apply_slots_locked(self, identity: str) -> dict:
        status = self._apply_status.get(identity)
        if status is None:
            return {}
        timed_out = self._apply_status_locked(identity) == "timed_out"
        out = {}
        for slot, info in status["slots"].items():
            state, code = info["state"], info["code"]
            if timed_out and state in ("configuring", "waiting"):
                state = "skipped" if state == "configuring" else "timeout"
            message = None
            if state == "failed":
                message = cc.RESULT_CODES.get(code, f"error code {code}")
            out[slot] = {"ssid": info["ssid"], "op": info.get("op", "add"), "state": state, "code": code, "message": message}
        return out

    def _apply_status_locked(self, identity: str) -> str | None:
        status = self._apply_status.get(identity)
        if status is None:
            return None
        if status.get("rejected") or any(s["state"] == "failed" for s in status["slots"].values()):
            return "failed"
        if status.get("timed_out"):
            return "timed_out"
        if not status["pending_slots"] and not status["country_pending"] and not status.get("sequence_pending"):
            return "confirmed"
        if time.monotonic() - status["started_at"] > status.get("timeout", APPLY_TIMEOUT):
            return "timed_out"
        return "pending"

    def _touch_report(self, identity: str) -> None:
        with self._lock:
            device = self._devices.get(identity)
            if device is not None:
                device["last_report"] = time.time()

    def _client_events(self, identity: str, events: list[dict]) -> None:
        now = time.monotonic()
        networks = self._networks_for_identity(identity)

        def ssid_of(event: dict) -> str | None:
            network = networks.get(f"radio{event['radio']}_wlan{event['wlan']}")
            return network.ssid if network else None

        with self._lock:
            for event in events:
                if (event["op"] == "signal" and event.get("wlan")
                        and event["mac"] not in self._client_ap and ssid_of(event)):
                    # Two consistent AP inventories may restore an unowned
                    # station. An existing association (including a pending
                    # departure) takes precedence over a periodic report.
                    event["op"] = "assoc"
                if event["op"] != "assoc":
                    continue
                mac = event["mac"].lower()
                previous = self._client_ap.get(mac)
                if previous is not None and previous != identity:
                    self._roam_until[mac] = now + ROAM_ADDRESS_WINDOW
            link = self._sessions.get(self._remote_for(identity))
            epoch = getattr(link, "station_epoch", None)
            rejoined = []
            changes = self._stations.apply(identity, events, epoch, rejoined=rejoined)
            self.disconnects.observe(identity, epoch, events)
            for mac, number, wlan in rejoined:
                if self._client_ap.get(mac) != identity or self._presence.get(mac) != identity:
                    continue
                network = networks.get(f"radio{number}_wlan{wlan}")
                if network:
                    self.record(mac, "client_transition", "Client reconnected",
                                dict(ap=identity, previous_ap=identity, previous_radio=number, radio=number,
                                     previous_ssid=network.ssid, ssid=network.ssid, reconnected=1))
        for change in changes:
            mac = change["mac"].lower()
            with self._lock:
                roaming = self._roam_until.get(mac, 0) > now
            if not roaming:
                self.record(mac, "client_ip", "Client address", dict(change, ap=identity))
        if changes:
            self._save_state()
        for event in events:
            mac = event["mac"].lower()
            if event["op"] == "disassoc":
                continue
            if event["op"] != "assoc":
                continue
            with self._lock:
                self._left_at.pop(mac, None)
                previous = self._client_ap.get(mac)
                if previous == identity:
                    continue
                self._client_ap[mac] = identity
                roaming = previous is not None and mac in self._presence
            if roaming:
                self.record(
                    mac, "client_roam", "Roamed",
                    {"ap": identity, "previous_ap": previous, "ssid": ssid_of(event), "radio": event.get("radio")},
                )

    def _set_led(self, identity: str, state: str) -> None:
        with self._lock:
            previous = self._led.get(identity)
            self._led[identity] = state
            desired = self.operations.led_target(identity)
        if previous is not None and previous != state:
            self.record(identity, "led_changed", f"LED turned {state}", {"from": previous, "to": state})
        with self._lock:
            if desired == (state == "on"):
                self._led_written.pop(identity, None)
            written = self._led_written.get(identity)
        settling = written is not None and time.monotonic() - written < LED_SETTLE_SECONDS
        if desired is not None and desired != (state == "on") and not settling:
            with self._lock:
                if self._policies.get(identity, {}).get("sync") and previous is not None and written is None:
                    # Do not countermand a physical LED switch while linked.
                    self._led_desired[identity] = state == "on"
                    self._save_state()
                    return
            LOG.info("LED of %s reports %s, restoring %s", identity, state, "on" if desired else "off")
            self._send_led(identity, desired)

    def _stations_locked(self, identity: str) -> list[dict]:
        found = self._stations.snapshot(identity)
        networks = self._networks_for_identity(identity) if found else {}
        out = []
        for station in found:
            if self._client_ap.get(station["mac"], identity) != identity:
                continue
            network = networks.get(station["slot"]) if station["slot"] else None
            out.append({**station, "ssid": network.ssid if network else None,
                        "vlan": network.vlan if network else None})
        return out

    def devices(self, *, enrich=True) -> list[dict]:
        with self._lock:
            connections = maintenance.recent(self._history)
            connected_ips = {
                remote[0] for remote, session in self._sessions.items() if session.established
            }
            devices = [
                {
                    **{key: value for key, value in device.items() if key != "last_seen"},
                    "alias": self._ap_aliases.get(device.get("identity"), ""),
                    "connected": device.get("source_ip") in connected_ips,
                    "slot_limit": min(limits.values()), "slot_limits": limits,
                    "assigned_slots": list(networks),
                    "slot_usage": slot_limits.usage(networks, limits),
                    "wlan_features": wp.features(self.radios.supported(device.get("identity")), limits),
                    "assigned_vlans": {k: v.vlan for k, v in networks.items()},
                    **self.radios.describe(device["identity"], device, networks),
                    "port_vlan_supported": self._supports_ports(device),
                    "port_vlans": self._port_vlans.get(device.get("identity")),
                    "port_vlan_status": self._port_status.get(device.get("identity")),
                    "apply_status": self._apply_status_locked(device.get("identity", "")),
                    "apply_slots": self._apply_slots_locked(device.get("identity", "")),
                    "stations": self._stations_locked(device.get("identity", "")),
                    "led_policy": self._led_status(device.get("identity", "")),
                    "ap_maintenance": maintenance.describe(self.operations, device["identity"],
                                                           connections.get(device["identity"], [])),
                    "led": self._led.get(device.get("identity", "")),
                    "country": self._device_country.get(device.get("identity", "")),
                }
                for device in sorted(self._devices.values(), key=lambda item: item["base_mac"])
                for limits in [self.radios.slot_limits(device.get("identity"))]
                for networks in [self._networks_for_identity(device.get("identity", ""))]
            ]

        for device in devices:
            gap = stations.unlisted_clients(device)
            if gap:
                device["unlisted_clients"] = gap
        if enrich:
            self._client_addresses.enrich([s for device in devices for s in device["stations"]])
        return devices

    def sessions(self) -> list[dict]:
        now = time.monotonic()
        with self._lock:
            return [
                {
                    "remote": f"{remote[0]}:{remote[1]}",
                    "records_in": session.records_in,
                    "records_out": session.records_out,
                    "idle_seconds": round(now - session.last_seen, 1),
                }
                for remote, session in sorted(self._sessions.items())
            ]
