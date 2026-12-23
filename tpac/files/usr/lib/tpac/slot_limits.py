"""Bundled APDB slot fallback for startup and installations without the extension."""
from . import wifi_profile as wp


APDB = {
  "TL-AP1200C-POE@1.0": {
    "2.4": 8,
    "5": 8
  },
  "TL-AP1200C-POE@2.0": {
    "2.4": 8,
    "5": 8
  },
  "TL-AP1200GI-POE@1.0": {
    "2.4": 8,
    "5": 8
  },
  "TL-AP1200GP全向@1.0": {
    "2.4": 8,
    "5": 8
  },
  "TL-AP1200GP扇区@1.0": {
    "2.4": 8,
    "5": 8
  },
  "TL-AP1200I-POE@1.0": {
    "2.4": 8,
    "5": 8
  },
  "TL-AP1203I-POE@1.0": {
    "2.4": 8,
    "5": 8
  },
  "TL-AP1208GI-POE@1.0": {
    "2.4": 8,
    "5": 8
  },
  "TL-AP1300C-POE@1.0": {
    "2.4": 8,
    "5": 8
  },
  "TL-AP1300GI-POE@1.0": {
    "2.4": 8,
    "5": 8
  },
  "TL-AP1300I-POE@1.0": {
    "2.4": 8,
    "5": 8
  },
  "TL-AP1308GI-POE@1.0": {
    "2.4": 8,
    "5": 8
  },
  "TL-AP1750C-POE@1.0": {
    "2.4": 8,
    "5": 8
  },
  "TL-AP1750C-POE@1.1": {
    "2.4": 8,
    "5": 8
  },
  "TL-AP1750C-POE@2.0": {
    "2.4": 8,
    "5": 8
  },
  "TL-AP1750GI-POE@1.0": {
    "2.4": 8,
    "5": 8
  },
  "TL-AP1750GP全向@1.0": {
    "2.4": 8,
    "5": 8
  },
  "TL-AP1750GP扇区@1.0": {
    "2.4": 8,
    "5": 8
  },
  "TL-AP1758GI-POE@1.0": {
    "2.4": 8,
    "5": 8
  },
  "TL-AP300C-POE@1.0": {
    "2.4": 8
  },
  "TL-AP300C-POE@1.1": {
    "2.4": 8
  },
  "TL-AP300C-POE@2.0": {
    "2.4": 8
  },
  "TL-AP300C-POE@2.1": {
    "2.4": 8
  },
  "TL-AP300C-POE@3.0": {
    "2.4": 8
  },
  "TL-AP300C-POE@4.0": {
    "2.4": 8
  },
  "TL-AP300D@1.0": {
    "2.4": 8
  },
  "TL-AP300D@1.1": {
    "2.4": 8
  },
  "TL-AP300I-DC@1.0": {
    "2.4": 8
  },
  "TL-AP300I-DC@1.1": {
    "2.4": 8
  },
  "TL-AP300I-DC@2.0": {
    "2.4": 4
  },
  "TL-AP300I-POE@1.0": {
    "2.4": 4
  },
  "TL-AP300I-POE@1.1": {
    "2.4": 4
  },
  "TL-AP300I-POE@3.0": {
    "2.4": 4
  },
  "TL-AP300I-POE@3.1": {
    "2.4": 4
  },
  "TL-AP300I-POE@4.0": {
    "2.4": 4
  },
  "TL-AP300P@1.0": {
    "2.4": 8
  },
  "TL-AP300P@1.1": {
    "2.4": 8
  },
  "TL-AP300P@2.0": {
    "2.4": 8
  },
  "TL-AP300S-DC@1.0": {
    "2.4": 4
  },
  "TL-AP300S-POE@1.0": {
    "2.4": 4
  },
  "TL-AP301C@1.0": {
    "2.4": 8
  },
  "TL-AP301C@1.1": {
    "2.4": 8
  },
  "TL-AP301C@2.0": {
    "2.4": 8
  },
  "TL-AP301C@3.0": {
    "2.4": 8
  },
  "TL-AP301P@2.0": {
    "2.4": 8
  },
  "TL-AP301V-223@1.0": {
    "2.4": 8
  },
  "TL-AP302C-POE@1.0": {
    "2.4": 8
  },
  "TL-AP302C-POE@1.1": {
    "2.4": 8
  },
  "TL-AP302C-POE@2.0": {
    "2.4": 8
  },
  "TL-AP302C-POE@3.0": {
    "2.4": 8
  },
  "TL-AP302I-DC@1.0": {
    "2.4": 4
  },
  "TL-AP302I-DC@2.0": {
    "2.4": 4
  },
  "TL-AP302I-POE@1.0": {
    "2.4": 4
  },
  "TL-AP302I-POE@3.0": {
    "2.4": 4
  },
  "TL-AP302I-POE香槟金@2.0": {
    "2.4": 4
  },
  "TL-AP302P@1.0": {
    "2.4": 4
  },
  "TL-AP302V-223P@1.0": {
    "2.4": 8
  },
  "TL-AP303C-POE@1.0": {
    "2.4": 8
  },
  "TL-AP303I-POE@1.0": {
    "2.4": 4
  },
  "TL-AP303I-POE@2.0": {
    "2.4": 4
  },
  "TL-AP306C-POE@1.0": {
    "2.4": 8
  },
  "TL-AP306I-POE@1.0": {
    "2.4": 8
  },
  "TL-AP306I-POE@2.0": {
    "2.4": 4
  },
  "TL-AP450C-POE@1.0": {
    "2.4": 8
  },
  "TL-AP450C-POE@1.1": {
    "2.4": 8
  },
  "TL-AP450C-POE@2.0": {
    "2.4": 8
  },
  "TL-AP450C-POE@2.1": {
    "2.4": 8
  },
  "TL-AP450C-POE@3.0": {
    "2.4": 8
  },
  "TL-AP450D@1.0": {
    "2.4": 8
  },
  "TL-AP450D@1.1": {
    "2.4": 8
  },
  "TL-AP450D@2.0": {
    "2.4": 8
  },
  "TL-AP450GP全向@1.0": {
    "2.4": 8
  },
  "TL-AP450GP扇区@1.0": {
    "2.4": 8
  },
  "TL-AP450I-DC@1.0": {
    "2.4": 4
  },
  "TL-AP450I-DC@2.0": {
    "2.4": 8
  },
  "TL-AP450I-POE@1.0": {
    "2.4": 4
  },
  "TL-AP450I-POE@2.0": {
    "2.4": 8
  },
  "TL-AP450I-POE香槟金@2.0": {
    "2.4": 8
  },
  "TL-AP450P全向@1.0": {
    "2.4": 8
  },
  "TL-AP450P扇区@1.0": {
    "2.4": 8
  },
  "TL-AP451C@1.0": {
    "2.4": 8
  },
  "TL-AP451C@1.1": {
    "2.4": 8
  },
  "TL-AP451C@2.0": {
    "2.4": 8
  },
  "TL-AP451C@3.0": {
    "2.4": 8
  },
  "TL-AP452C-POE@1.0": {
    "2.4": 8
  },
  "TL-AP452C-POE@1.1": {
    "2.4": 8
  },
  "TL-AP452C-POE@2.0": {
    "2.4": 8
  },
  "TL-AP452C-POE@3.0": {
    "2.4": 8
  },
  "TL-AP453C-POE@1.0": {
    "2.4": 4
  },
  "TL-AP453I-POE@1.0": {
    "2.4": 8
  },
  "TL-AP456C-POE@1.0": {
    "2.4": 8
  },
  "TL-AP456I-POE@1.0": {
    "2.4": 8
  },
  "TL-AP600C-POE@1.0": {
    "2.4": 8,
    "5": 8
  },
  "TL-AP600C-POE@1.1": {
    "2.4": 8,
    "5": 8
  },
  "TL-AP900C-POE@1.0": {
    "2.4": 8,
    "5": 8
  },
  "TL-AP900I-POE@1.0": {
    "2.4": 8,
    "5": 8
  },
  "TL-AP901C@1.0": {
    "2.4": 8,
    "5": 8
  },
  "TL-AP902C-POE@1.0": {
    "2.4": 8,
    "5": 8
  },
  "TL-HDAP1800C-POE@1.0": {
    "2.4": 8,
    "5": 8
  },
  "TL-HDAP2600C-POE@1.0": {
    "2.4": 8,
    "5": 8
  },
  "TL-HDAP3500C-POE@1.0": {
    "2.4": 8,
    "5": 8
  },
  "TL-HDAP4300C-非标POE/DC@1.0": {
    "2.4": 8,
    "5": 8
  }
}


def limits(device, cap, ceiling):
    model = str(device.get("model", "")).strip().upper()
    exact = APDB.get(model + "@" + str(device.get("hardware", "")))
    rows = [exact] if exact else [v for k, v in APDB.items() if k.rpartition("@")[0] == model]
    result = {}
    for band in ("2.4", "5"):
        source = cap.get("sources", {}).get(band, {}).get("ssids")
        value = cap.get("resolved", {}).get(band, {}).get("ssids")
        if source not in ("join", "apdb"):
            common = {r.get(band) for r in rows}
            if len(common) == 1 and None not in common:
                value = common.pop()
            elif common == {None} and device.get("max_radios") == 1 and not value:
                result[band] = 0
                continue
        result[band] = min(ceiling, value) if type(value) is int and value > 0 else min(7, ceiling)
    return result


def usage(assigned, limits):
    """Report actual AP slot numbers separately from the profile's logical keys."""
    report = {}
    for radio, band in ((1, "2.4"), (2, "5")):
        limit = limits[band]
        used = sorted(s.wlan_id for s in wp.SLOTS if s.radio_id == radio and s.name in assigned)
        available = [i for i in range(1, limit + 1) if i not in used]
        report[str(radio)] = dict(used=len(used), limit=limit, free=len(available),
                                  assigned=used, available=available,
                                  reserved=list(range(limit + 1, wp.MAX_WLANS_PER_RADIO + 1)))
    return report


def assign(profiles, limits, pair, previous):
    """Keep the primary binding and existing SSIDs in place before reusing holes."""
    result = {}
    pending = []
    seen_names, seen_bytes = set(), set()
    primary = None
    # Reordering profile names must not swap two live dual-band services.
    # A one-band rename still identifies the old pair by its unchanged peer.
    if pair and all(wp.SLOT_BY_NAME[k].wlan_id <= limits[b] for k, b in zip(pair, ("2.4", "5"))):
        best = -1
        for name, profile in profiles:
            bands = wp.dual_slots(profile, editable=False)
            if name == wp.DEFAULT_PROFILE or not bands:
                continue
            score = sum(k in previous and previous[k].ssid == profile[bands[b]].ssid
                        for k, b in zip(pair, wp.BANDS))
            if score > best:
                primary, best = name, score
    for name, profile in profiles:
        for key, network in profile.items():
            if not network.enabled:
                continue
            request = wp.SLOT_BY_NAME[key]
            text = (request.radio_id, network.ssid)
            wire = (request.radio_id, network.ssid_bytes())
            if text in seen_names or wire in seen_bytes:
                raise ValueError("Duplicate SSID on the same band")
            seen_names.add(text)
            seen_bytes.add(wire)
            if name == primary:
                result[pair[request.radio_id - 1]] = network
            else:
                pending.append((name, request, network))

    prior_slots = {(s.radio_id, previous[s.name].ssid): s for s in wp.SLOTS
                   if s.name in previous and previous[s.name].enabled and s.name not in result}
    unplaced = []
    for name, request, network in pending:
        old = prior_slots.get((request.radio_id, network.ssid))
        limit = limits["2.4" if request.radio_id == 1 else "5"]
        if old and old.wlan_id <= limit:
            result[old.name] = network
        else:
            unplaced.append((name, request, network, limit))
    for name, request, network, limit in unplaced:
        target = request.name
        if target in result or request.wlan_id > limit:
            target = next((s.name for s in wp.SLOTS if s.radio_id == request.radio_id
                           and s.wlan_id <= limit and s.name not in result), None)
            if target is None:
                raise ValueError(f"no free {request.band} slot left for profile {name!r}")
        result[target] = network
    return result
