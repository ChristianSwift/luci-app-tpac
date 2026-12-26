"""Radio binding for the reviewed AP1308GI V2. Power ranges are resolved per band."""
from __future__ import annotations

import struct
import time

from . import capwap_control as cc
from . import rf_reports
from . import wifi_profile as wp

MODEL = ("TL-AP1308GI-PoE", "2.0", "1.0.2 Build 20180831 Rel.15")
BANDS = {1: "2.4 GHz", 2: "5 GHz"}
BASE = {1: (1, 6, 20), 2: (36, 9, 80)}
WIDTH = {20: 0, 40: 1, 80: 3}
MAX_AGE = 100
# Ordinary WLAN reports arrive every 30 s. Permit a single missed report,
# never treat two isolated snapshots minutes apart as continuous evidence.
MAX_COUNT_GAP = 70
RESCAN_SECONDS = 60
# Narrower than the AC's general syntax. Values outside this binding may
# describe another AP, another regulatory domain, or a different wire format.
CHANNELS = {1: [1, 6, 11], 2: [36, 40, 44, 48]}
# Receive-only channel set for the CN binding. Channel 0 requests local ACS,
# but it can never confirm a working radio. Never offer all these as writes.
AUTO_REPORTS = {1: tuple(range(1, 14)), 2: (36, 40, 44, 48, 52, 56, 60, 64, 149, 153, 157, 161, 165)}
MODES = {1: [6, 5], 2: [9, 7]}
WIDTHS = {1: [20, 40], 2: [20, 40, 80]}
# Persistence/codec envelope for this binding, even before the catalog loads.
# Live edits additionally require the current device's resolved options.
POWER_BOUNDS = {1: (5, 22), 2: (5, 20)}
RANGES = {"beacon": (40, 1000), "dtim": (1, 255), "rts": (1, 2347),
          "max_clients": (1, 100), "reject": (-95, -40), "kick": (-95, -40)}
# Only populate an editable choice after testing both application and recovery.
VERIFIED = {
    1: dict(enabled=[True, False], channel=[1, 6, 11], width=[20, 40], mode=[6, 5], power=[17, 20],
            beacon=[100, 110], reject=[0, -85], kick=[0, -90]),
    2: dict(enabled=[True, False], channel=[36, 40, 44, 48], width=[20, 40, 80],
            mode=[9, 7], power=[17, 20], beacon=[100, 110], reject=[0, -85], kick=[0, -90]),
}


# This firmware accepts these wire fields but does not report their
# effective values. Keep them separate from verified operating choices.
ADVANCED = ("reject", "kick", "beacon", "max_clients", "wmm", "short_gi", "dtim", "rts")


def choices(number):
    options = dict(VERIFIED[number])
    for key in ADVANCED:
        if key in RANGES:
            low, high = RANGES[key]
            options[key] = dict(min=low, max=high)
        else:
            options[key] = [True, False]
    for key in ("reject", "kick"):
        options[key]["default"] = 0
    options["max_clients"]["default"] = defaults(number)["max_clients"]
    return options


# Protocol mode IDs for the reviewed binding. Never infer support for new
# wire modes from advertised marketing names or from a newer catalog.
MODE_STANDARDS = {5: {"b", "g"}, 6: {"b", "g", "n"}, 7: {"a", "n"}, 9: {"a", "n", "ac"}}


def mode_rules(options):
    rules = {}
    for mode in options["mode"]:
        standards = MODE_STANDARDS[mode]
        ceiling = 80 if "ac" in standards else 40 if "n" in standards else 20
        widths = [w for w in options["width"] if w <= ceiling]
        if widths:
            rules[str(mode)] = dict(width=widths, force={"wmm": True} if "n" in standards else {"short_gi": False})
    return rules


def power_levels(number, cap):
    """Use a declared range, never the current operating power or a default."""
    band = BANDS[number].split()[0]
    source = cap.get("sources", {}).get(band, {}).get("power_dbm")
    resolved = cap.get("resolved", {}).get(band, {}).get("power_dbm")
    hardware = cap.get("hardware_limits", {}).get(band, {}).get("power_dbm")
    low, high = POWER_BOUNDS[number]
    for bounds in (resolved if source == "join" else None, hardware,
                   resolved if source in ("apdb", "FIT", "FAT") else None):
        if (isinstance(bounds, (list, tuple)) and len(bounds) == 2
                and all(type(v) is int for v in bounds)
                and 0 <= bounds[0] <= bounds[1] <= 100):
            return list(range(max(low, bounds[0]), min(high, bounds[1]) + 1))
    return None


def restrict(options, band, spec, limits):
    """Intersect exact radio limits and a unique FIT specification."""
    for field in ("mode", "width", "channel", "power"):
        if field in limits:
            options[field] = [v for v in options[field] if v in limits[field]]
    # AC100 mutex_channel is a per-radio allow-list, not a blacklist.
    if "mutex_channel" in limits:
        options["channel"] = [v for v in options["channel"] if v in limits["mutex_channel"]]
    widths = spec.get("width_mhz", {}).get(band)
    if widths:
        options["width"] = [w for w in options["width"] if w in widths]
    if spec.get("standards"):
        standards = set(spec["standards"])
        options["mode"] = [m for m in options["mode"] if MODE_STANDARDS[m] <= standards]
    limit = spec.get("clients", {}).get(band)
    if type(limit) is int and limit > 0:
        bounds = options["max_clients"]
        bounds["max"] = min(bounds["max"], limit)
    rules = mode_rules(options)
    options["mode"] = [m for m in options["mode"] if str(m) in rules]
    options["width"] = [w for w in options["width"] if any(w in r["width"] for r in rules.values())]
    return options


def linked(options, patch, current=None):
    """Return a new patch with implicit changes visible to preview and rollback."""
    result = dict(patch)
    if set(patch) == {"enabled"} and not patch["enabled"]:
        return result
    mode = patch.get("mode", (current or {}).get("mode"))
    if mode is None:
        return result  # sparse template, checked again against the target on use
    rule = mode_rules(options).get(str(mode))
    if not rule:
        raise ValueError("Unsupported radio setting")
    if "width" in patch and patch["width"] not in rule["width"]:
        raise ValueError("Incompatible radio settings")
    if current and "mode" in patch and current["width"] not in rule["width"] and "width" not in patch:
        result["width"] = max(rule["width"])
    for key, required in rule["force"].items():
        if key in patch and patch[key] != required:
            raise ValueError("Incompatible radio settings")
        if current and current[key] != required:
            result[key] = required
    return result


def supported(device, country):
    return (tuple(device.get(k) for k in ("model", "hardware", "firmware")) == MODEL
            and country in (None, "", "CN") and device.get("max_radios") == 2)


def defaults(number):
    channel, mode, width = BASE[number]
    # 256 is the existing template's 0x0100 sentinel. Never substitute an
    # invented client limit or rewrite the current BSS during an upgrade.
    return dict(enabled=True, channel=channel, mode=mode, width=width, power=20,
                beacon=100, dtim=1, rts=2346, max_clients=256, wmm=True,
                short_gi=True, reject=0, kick=0)


def validate(number, values, *, writable=False, local_auto=False):
    base = defaults(number)
    if not isinstance(values, dict) or values.keys() - base.keys():
        raise ValueError("Invalid radio fields")
    for key, value in values.items():
        if type(value) is not type(base[key]):
            raise ValueError("Invalid radio value")
        if key == "channel" and value == 0 and local_auto:
            continue
        if key == "power":
            low, high = POWER_BOUNDS[number]
            if not low <= value <= high:
                raise ValueError("Radio value out of range")
            continue
        if writable and key not in ADVANCED and value not in VERIFIED[number].get(key, ()):
            raise ValueError("Unsupported radio setting")
        if key in RANGES and value != base[key] and not RANGES[key][0] <= value <= RANGES[key][1]:
            raise ValueError("Radio value out of range")
        for field, allowed in (("channel", CHANNELS), ("mode", MODES), ("width", WIDTHS)):
            if key == field and value not in allowed[number]:
                raise ValueError("Unsupported radio setting")
    return dict(base, **values)


def combination(cfg):
    # Templates can be sparse. An omitted width is inherited from the AP
    # when previewing, not necessarily from the factory defaults.
    if (cfg.get("width") == 80 and cfg.get("mode") == 7 or
            cfg.get("width", 20) != 20 and cfg.get("mode") == 5 or
            cfg.get("kick") and cfg.get("reject") and cfg["kick"] > cfg["reject"]):
        raise ValueError("Incompatible radio settings")


def template(number, patch):
    validate(number, patch, writable=True, local_auto=True)
    if not patch or "enabled" in patch and len(patch) != 1:
        raise ValueError("Invalid radio fields")
    combination(patch)


def expected(config):
    return {n: (row["mode"], row["channel"]) for n, row in config.items() if row["enabled"]}


def matches_phy(n, actual, target):
    if not actual or not target or actual[0] != target[0]:
        return False
    if target[1] == 0:
        return type(actual[1]) is int and actual[1] in AUTO_REPORTS.get(n, ())
    return actual[1] == target[1]


def matches(pairs, target):
    return all(matches_phy(n, pairs.get(n), pair) for n, pair in target.items())


def request(number, cfg, txid, *, preserve=False):
    """Keep the current PHY fields on temporary LED pauses only."""
    if not cfg["enabled"] and not preserve:
        return cc.build(cc.CONFIG_UPDATE_REQUEST, txid, wp._tlv(31, bytes([number, 2])))
    template = next(m for m in cc.CONFIG_UPDATE_SEQUENCE if m[12] == 12 + number)
    body = bytearray()
    for kind, raw in cc.elements(template):
        value = bytearray(raw)
        if kind == 31:
            value[1] = 1 if cfg["enabled"] else 2
        elif kind == 1028:
            value[2] = cfg["channel"]
            # AC100 DS control extension. In automatic mode, decline online
            # switching and leave the one-shot reselect bit clear.
            if cfg["channel"] == 0:
                value.extend(struct.pack(">BBHHHHB", 1, 0, 8, 50, 100, 20, 0))
            else:
                value.extend(bytes.fromhex("000000080032001e001400"))
        elif kind == 1030:
            struct.pack_into(">H", value, 2, cfg["rts"])
        elif kind == 1041:
            struct.pack_into(">H", value, 2, cfg["power"])
        elif kind == 1046:
            value[3] = cfg["dtim"]
            struct.pack_into(">H", value, 10, cfg["beacon"])
        elif kind == 37:
            subtype = int.from_bytes(value[6:8], "big")
            if subtype == 8:
                # The byte after scan type in the AC's C structure is padding.
                # The legacy on-wire variant ends after the two signed thresholds.
                adv = value[10:30]
                adv[1:3] = bytes([cfg["mode"], WIDTH[cfg["width"]]])
                struct.pack_into(">H", adv, 4, cfg["max_clients"])
                adv[7:9] = bytes([cfg["short_gi"], cfg["wmm"]])
                struct.pack_into(">BbBb", adv, 16, bool(cfg["reject"]), cfg["reject"],
                                 bool(cfg["kick"]), cfg["kick"])
                value = value[:8] + b"\x00\x14" + adv
            elif subtype != 10 and not (subtype == 43 and number == 2 and cfg["mode"] == 9):
                continue
        body.extend(wp._tlv(kind, bytes(value)))
    return cc.build(cc.CONFIG_UPDATE_REQUEST, txid, bytes(body))


def _resources(message, subtype):
    """Take only complete event records. A truncated second TLV can hide a duplicate."""
    if (len(message) < cc.CONTROL_HEADER or cc.message_type(message) != cc.WTP_EVENT_REQUEST
            or int.from_bytes(message[13:15], "big") != len(message) - 13):
        return []
    size = cc.CONTROL_HEADER
    values = []
    for kind, data in cc.elements(message):
        size += 4 + len(data)
        if kind != 37 or data[:4] != cc.VENDOR_ID or data[6:8] != subtype:
            continue
        if len(data) < 10 or int.from_bytes(data[8:10], "big") != len(data) - 10:
            return []
        values.append(data[10:])
    return values if size == len(message) else []


def reports(message):
    """Private AP resource info (37), never WLAN inventory or JOIN candidates."""
    result = {}
    for body in _resources(message, b'\x00\x25'):
        if len(body) != 5:
            return {}
        number, mode, channel, power = struct.unpack(">BBBH", body)
        if number in result or not 1 <= number <= 31 or mode > 13 or not 1 <= channel <= 233:
            return {}
        result[number] = dict(mode=mode, channel=channel, power=power if power <= 100 else None)
    return result


def slot_reports(message):
    """Private 45 (WTP wireless resource extension), not standard element 45.

    A radio ID and big-endian count precede (WLAN ID, station count) tuples.
    Never use a partial inventory as negative evidence against a live WLAN.
    """
    result = {}
    for body in _resources(message, b'\x00\x2d'):
        if len(body) < 3:
            return {}
        number, count = struct.unpack_from(">BH", body)
        if not 1 <= number <= 31 or count > 16 or len(body) != 3 + count * 3 or number in result:
            return {}
        entries = {}
        for wlan, clients in struct.iter_unpack(">BH", body[3:]):
            if not 1 <= wlan <= 16 or wlan in entries:
                return {}
            entries[wlan] = clients
        result[number] = entries
    return result


class Readings:
    """Per-DTLS-session telemetry, with monotonic freshness and wall time for display."""

    def __init__(self):
        self.samples = {}
        self.rf = rf_reports.Monitor()
        self.acks = {}
        self.wlans = {}
        self.inventory = None
        self.bsses = {}
        self.slots_changed_at = {}
        self._counts_since = {}
        self.reporting_slots = False
        self.last_add = {}

    def rescan_in(self, number):
        # A client may need another survey even though the AP has reported
        # all 2.4 GHz slots. This hint is never used to acknowledge a trial.
        stamp = self.last_add.get(number)
        if stamp is None or number != 1:
            return 0
        return max(0, RESCAN_SECONDS - int(time.monotonic() - stamp))

    def clients_changed(self, number):
        # A fresh join/leave event can race the next periodic WLAN inventory.
        self._counts_since.pop(number, None)

    def stable_counts(self, n, after=0):
        start = self._counts_since.get(n)
        return (start is not None and start >= after and self.slots(n, after) is not None
                and self.bsses[n][0] - start >= 10)

    def continuous_counts(self, n, since):
        return n in self._counts_since and self._counts_since[n] <= since

    def observe(self, message):
        current = reports(message)
        for n, entries in slot_reports(message).items():
            self.reporting_slots = True
            now = time.monotonic()
            if n not in self.bsses or self.bsses[n][2] != entries or now - self.bsses[n][0] > MAX_COUNT_GAP:
                self.slots_changed_at[n] = now
                self._counts_since[n] = now
            self._counts_since.setdefault(n, now)
            self.bsses[n] = (now, int(time.time()), entries)
        for n, data in current.items():
            self.samples[n] = (time.monotonic(), int(time.time()), data)
        self.rf.observe(message, {n: r[2] for n, r in self.samples.items()
                                  if 0 <= time.monotonic()-r[0] < MAX_AGE})
        return current

    def complete(self, n, networks, after=0):
        if not self.reporting_slots:
            return True
        live = self.slots(n, after)
        if live is None:
            return None
        expected_ids = {wp.SLOT_BY_NAME[k].wlan_id for k in networks if wp.SLOT_BY_NAME[k].radio_id == n}
        return set(live) == expected_ids

    def layout_matches(self, expected, networks, after=0):
        """Check current PHYs and the entire active WLAN layout before saving a tag."""
        if not self.reporting_slots:
            # Older peers without type 45 use the original PHY checks.
            return True
        for n in BASE:
            if self.complete(n, networks, after) is not True:
                return False
            if n in expected:
                row = self.read(n, after)
                if not row or not matches_phy(n, (row["mode"], row["channel"]), expected[n]):
                    return False
        return True

    def slots(self, n, after=0):
        row = self.bsses.get(n)
        if row and time.monotonic() - row[0] <= MAX_AGE and row[0] >= after:
            return row[2]
        return None

    def read(self, n, after=0):
        sample = self.samples.get(n)
        if sample and time.monotonic() - sample[0] <= MAX_AGE and sample[0] >= after:
            return sample[2]
        return None
