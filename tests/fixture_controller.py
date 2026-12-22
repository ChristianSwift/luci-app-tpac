"""Synthetic lab inventory for local tests. Never starts a CAPWAP listener."""
from __future__ import annotations

from pathlib import Path
import time


class Inventory:
    def __init__(self, size=8, now=None):
        self.now = int(time.time()) if now is None else now
        self.rows = []
        self.devices_data = []
        self.names = ["iPhone-Lab", "ThinkPad-T14", "DiskStation", "Aqara-Hub", "Android-TV",
                      "Desktop-Blue", "iPad-Office", "*", "Xiaomi-Pad", "TP-Link-Deco"]
        self.profiles = type("Profiles", (), {"list": lambda self: []})()
        self.last_request_at, self.counters = None, {}
        for i in range(2):
            self.devices_data.append(dict(
                identity=f"02:00:00:10:00:0{i}", base_mac=f"02:00:00:10:00:0{i}",
                model="TL-AP1308GI-PoE", hardware="2.0", firmware="1.0.2 Build 20180831 Rel.15" if not i else "other",
                alias=["Studio", "Office"][i], connected=True, status="adopted", source_ip=f"192.0.2.{i+1}",
                max_radios=2, radios_in_use=2, channels=[1, 6, 11, 36, 48], slot_limit=7,
                apply_slots={"radio1_wlan2": dict(ssid="Workshop", state="confirmed"),
                             "radio2_wlan1": dict(ssid="Studio 5G", state="confirmed")},
                assigned_slots=["radio1_wlan2", "radio2_wlan1"], assigned_vlans={"radio1_wlan2": 0, "radio2_wlan1": 208},
                apply_status="confirmed", port_vlan_supported=not i, stations=[]))
        self.devices_data[0].update(radio_admin_only=True, radio_status=[
            dict(radio_id=1, band="2.4 GHz", desired=dict(enabled=True, channel=1, mode=6, width=20, power=20,
                 dtim=1, beacon=100, short_gi=True, wmm=True, max_clients=256, kick=0, reject=0, rts=2346),
                 ack=dict(code=0, scope="join", at=self.now), observed=None, observed_at=None,
                 source=None, condition="unreported",
                 allowed=dict(enabled=[True, False], channel=[1,6,11], width=[20,40], mode=[6,5], power=[17,20], beacon=[100,110], reject=[0,-85], kick=[0,-90]),
                 can_repair=True, ssids=[dict(ssid="Workshop", slot="radio1_wlan2", vlan=0, hidden=False, listed_at_join=True)]),
            dict(radio_id=2, band="5 GHz", desired=dict(enabled=True, channel=36, width=80, mode=9, power=20,
                 dtim=1, beacon=100, short_gi=True, wmm=True, max_clients=256, kick=0, reject=0, rts=2346),
                 observed=dict(mode=9,channel=36,power=20), source="ap_resource", observed_at=self.now,
                 allowed=dict(enabled=[True,False],channel=[36,40,44,48],width=[20,40,80],mode=[9,7],
                              power=[17,20],beacon=[100,110],reject=[0,-85],kick=[0,-90]), can_repair=False, reported_wlans=1, reported_clients=1,
                 ssids=[dict(ssid="Studio 5G",slot="radio2_wlan1",vlan=208,hidden=False,
                             listed_at_join=True,reported=True,reported_clients=1)])])
        self.devices_data[1]["radio_status"] = [
            dict(radio_id=1, band=None, desired=None, observed=None, condition="unreported", allowed={})]
        for i in range(size):
            d = self.devices_data[i // 4 % 2]
            radio = 2 if not i % 3 else 1
            mac = ("02:00:00" if i % 2 == 0 else "00:1b:21") + f":aa:{i // 256:02x}:{i % 256:02x}"
            client = dict(mac=mac, radio=radio, ip=f"192.0.{2+i//230}.{10+i%230}", ip_source="ap",
                          ssid="Workshop" if radio == 1 else "Studio 5G", vlan=0 if radio == 1 else 208,
                          slot="radio1_wlan2" if radio == 1 else "radio2_wlan1", rssi=-39-i*7 % 46,
                          since=self.now-1200-i*301)
            d["stations"].append(client)
            self.record(mac, "client_connect", client["since"], ap=d["identity"], ssid=client["ssid"], radio=radio)

    def record(self, mac, kind, ts, **data):
        self.rows.append(dict(id=len(self.rows)+1, timestamp=ts, identity=mac, event=kind, data=data,
                              time=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))))

    def leases(self, path):
        Path(path).write_text("".join(
            "0 {mac} {ip} ".format(**client) + self.names[int(client["mac"][-2:], 16) % len(self.names)] + " *\n"
            for d in self.devices_data for client in d["stations"]))

    def devices(self, enrich=True):
        return [dict(d) for d in self.devices_data]

    def history(self, limit):
        return {"events": [dict(e) for e in self.rows[-limit:]]}

    def events(self, since=0):
        return {"events": [dict(e) for e in self.rows[since:]], "last": len(self.rows)}
