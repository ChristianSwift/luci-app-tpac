"""Synthetic radio frames, independent of the optional identification library."""
import itertools
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from test_regressions import make_controller, cc, wp, IsapiApp, ApiError
from tpac import radio, control, stations, tls


def signals(tx, number=1, macs=(b"\x02\x00\x00\x01\x02\x03",), rssi=-65):
    value = bytes([number]) + len(macs).to_bytes(4, "big")
    value += b"".join(mac + bytes([rssi & 255]) for mac in macs)
    return cc.build(cc.WTP_EVENT_REQUEST, tx, wp._tlv(51, value))


def report(number=1, mode=6, channel=1, power=20, tx=4):
    value = bytes([number, mode, channel]) + power.to_bytes(2, "big")
    body = cc.VENDOR_ID + bytes.fromhex("000000250005") + value
    return cc.build(cc.WTP_EVENT_REQUEST, tx, wp._tlv(37, body))


def ack(tx, result=0):
    return cc.build(cc.CONFIG_UPDATE_RESPONSE, tx, wp._tlv(33, result.to_bytes(4, "big")))


class WireTests(unittest.TestCase):
    def test_station_rssi_is_a_bounded_radio_inventory(self):
        frame = signals(7)
        mac = b"\x02\x00\x00\x01\x02\x03"
        self.assertEqual(stations.legacy_rssi(frame), (1, {"02:00:00:01:02:03": -65}))
        self.assertEqual(stations.legacy_rssi(signals(7, 2, ())), (2, {}))
        for bad in (frame[:-1], frame+b"x", signals(7, 0), signals(7, 3),
                    signals(7, macs=(mac, mac)), signals(7, macs=(bytes(6),)),
                    signals(7, macs=(b"\x01"+mac[1:],)), signals(7, rssi=2),
                    cc.build(8, 7, frame[cc.CONTROL_HEADER:]),
                    cc.build(9, 7, frame[cc.CONTROL_HEADER:]*2),
                    cc.build(9, 7, wp._tlv(51, bytes([1,0,0,3,233])+bytes(7*1001)))):
            self.assertIsNone(stations.legacy_rssi(bad))
        self.assertEqual(stations.parse(frame), [])

    def test_field_policy_uses_reviewed_choices_only(self):
        for n in radio.BASE:
            for field, choices in radio.VERIFIED[n].items():
                self.assertIn(radio.defaults(n)[field], choices)
                for value in choices:
                    radio.validate(n, {field: value}, writable=True)
            for field in ("wmm", "dtim", "rts", "short_gi", "max_clients"):
                self.assertNotIn(field, radio.VERIFIED[n])
            self.assertEqual(radio.VERIFIED[n]["reject"], [0, -85])
            self.assertEqual(radio.VERIFIED[n]["kick"], [0, -90])
            for field in ("reject", "kick"):
                for value in (-95, -76, -40, 0):
                    radio.validate(n, {field: value}, writable=True)
                for value in (-96, -39, -1, 1):
                    with self.assertRaises(ValueError):
                        radio.validate(n, {field: value}, writable=True)
        for n, mode in ((1, 3), (2, 8)):
            with self.assertRaises(ValueError):
                radio.validate(n, dict(mode=mode), writable=True)
        radio.template(1, dict(mode=5, width=20))
        with self.assertRaises(ValueError):
            radio.template(1, dict(mode=5, width=40))
        with self.assertRaises(ValueError):
            radio.combination(radio.validate(2, dict(mode=7, width=80)))

    def test_report_is_not_an_ack_or_join_candidate(self):
        self.assertEqual(radio.reports(report()), {1: dict(mode=6, channel=1, power=20)})
        for packet in [report()[:-1], report(0), report(1, 6, 0), ack(4),
                       report().replace(cc.VENDOR_ID, bytes(4))]:
            self.assertFalse(radio.reports(packet))

    def test_private_wlan_counts_are_distinct_from_join_inventory(self):
        def packet(raw):
            value = bytes.fromhex(raw)
            v = cc.VENDOR_ID + bytes.fromhex("0000002d") + len(value).to_bytes(2,"big") + value
            return cc.build(cc.WTP_EVENT_REQUEST, 27, wp._tlv(37,v))
        self.assertEqual(radio.slot_reports(packet("010002020000030001")), {1:{2:0, 3:1}})
        self.assertEqual(radio.slot_reports(packet("020001010001")), {2:{1:1}})
        self.assertEqual(radio.slot_reports(packet("020000")), {2:{}})
        for bad in ["", "0100", "010002020000", "01000102000003", "010002020000020001", "000000", "010001000001"]:
            self.assertFalse(radio.slot_reports(packet(bad)))
        r = radio.Readings()
        r.observe(packet("010001020000"))
        self.assertEqual(r.slots(1),{2:0})
        self.assertIsNone(r.slots(2))
        self.assertIsNone(r.slots(1,time.monotonic()+1))
        with mock.patch('time.monotonic',return_value=time.monotonic()+101):
            self.assertIsNone(r.slots(1))
        with self.assertRaises(ValueError):
            radio.combination(dict(radio.defaults(1),mode=5,width=40))

    def test_partial_or_duplicate_resource_cannot_refresh_telemetry(self):
        first = report()[cc.CONTROL_HEADER:]
        second = wp._tlv(37, cc.VENDOR_ID + bytes.fromhex("0000002d0006010001020000"))
        def packet(data):
            return cc.build(cc.WTP_EVENT_REQUEST, 17, data)
        r = radio.Readings()
        r.observe(packet(first + second))
        self.assertIn(1, r.samples)
        self.assertIn(1, r.bsses)
        before = (dict(r.samples), dict(r.bsses))
        for bad in [first + second + first[:-1], first + second + b'\x00',
                    first + first + second + second]:
            r.observe(packet(bad))
            self.assertEqual(before, (r.samples, r.bsses))
        self.assertFalse(radio.slot_reports(packet(second + wp._tlv(37,
            cc.VENDOR_ID + bytes.fromhex("0000002d0006010001")))))

    def test_verified_combinations_match_live_and_join_frames(self):
        networks = {slot: wp.WifiNetwork(slot) for slot in (*control.LEGACY_PAIR, "radio1_wlan3")}
        defaults = {n: radio.defaults(n) for n in radio.BASE}
        for n, allowed in radio.VERIFIED.items():
            choices = {k: v for k, v in allowed.items() if k != "enabled"}
            for values in itertools.product(*choices.values()):
                patch = dict(zip(choices, values))
                cfg = radio.validate(n, patch, writable=True)
                if (cfg["mode"] == 7 and cfg["width"] == 80 or
                        cfg["mode"] == 5 and cfg["width"] != 20):
                    with self.assertRaises(ValueError):
                        radio.combination(cfg)
                    continue
                radio.combination(cfg)
                seq = control.ConfigSequence(networks=networks)
                seq.use_legacy_radio({**defaults, n: cfg}, force_rebuild=True)
                live = radio.request(n, cfg, 0xCE)
                self.assertTrue(control.is_well_formed(live))
                self.assertEqual(cc.elements(live), cc.elements(next(
                    msg for msg in seq._pending if msg[12] == n + 12)))
                fields = dict(cc.elements(live))
                self.assertEqual((fields[1028][2], int.from_bytes(fields[1041][2:], "big"),
                                  int.from_bytes(fields[1046][10:12], "big")),
                                 (cfg["channel"], cfg["power"], cfg["beacon"]))
                adv = next(v[10:] for k, v in cc.elements(live) if k == 37 and v[6:8] == b'\x00\x08')
                self.assertEqual(tuple(adv[:3]), (n, cfg["mode"], {20: 0, 40: 1, 80: 3}[cfg["width"]]))
                self.assertEqual(adv[16:], bytes([bool(cfg["reject"]), cfg["reject"] & 255,
                                                  bool(cfg["kick"]), cfg["kick"] & 255]))

    def test_bundle(self):
        for number in (1, 2):
            normal = radio.defaults(number)
            message = radio.request(number, normal, 196)
            self.assertTrue(control.is_well_formed(message))
            self.assertEqual(message[12], 196)
            self.assertEqual(dict(cc.elements(message))[31], bytes([number, 1]))
            limited = dict(normal, channel=6 if number == 1 else 44, power=17, beacon=110, dtim=2,
                           max_clients=32, rts=1520, short_gi=False, wmm=False, reject=-80, kick=-89)
            fields = cc.elements(radio.request(number, limited, 197))
            standard = dict(fields)
            self.assertEqual(standard[1028][2], limited['channel'])
            self.assertEqual(standard[1041][2:], b'\x00\x11')
            self.assertEqual(standard[1046][10:12], b'\x00n')
            self.assertEqual(standard[1046][3], 2)
            self.assertEqual(standard[1030][2:4], b'\x05\xf0')
            advanced = next(v[10:] for k, v in fields if k == 37 and v[6:8] == b'\0\x08')
            self.assertEqual(len(advanced), 20)
            self.assertEqual(advanced[4:6], b'\x00 ')
            self.assertEqual(advanced[7:9], bytes(2))
            self.assertEqual(advanced[16:], bytes([1, 176, 1, 167]))
            self.assertEqual(cc.elements(radio.request(number, dict(normal, enabled=False), 201)),
                             [(31,bytes([number, 2]))])
            self.assertEqual(message, radio.request(number, normal, 196))
            paused = radio.request(number, dict(normal, enabled=False), 201, preserve=True)
            self.assertEqual(cc.elements(paused), [(31, bytes([number, 2]))] + cc.elements(message)[1:])

class RadioTrials(unittest.TestCase):
    key = "02:00:00:11:22:33"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        c = self.c = make_controller(self.state)
        self.api = IsapiApp(c, state_dir=self.state)
        patch = mock.patch.dict(radio.VERIFIED, {1: dict(radio.VERIFIED[1],channel=[1,6], power=[18,20]),
                                                 2: dict(radio.VERIFIED[2],channel=[36,44])})
        patch.start()
        self.addCleanup(patch.stop)
        self.pair = {"radio1_wlan2":wp.WifiNetwork("Test24", "password24"),
                     "radio2_wlan1":wp.WifiNetwork("Test5", "password5"),
                     "radio1_wlan3":wp.WifiNetwork("Guest", "password208", vlan=208)}
        c._adopted.add(self.key)
        c._device_networks[self.key] = self.pair
        c._devices[self.key] = dict(identity=self.key, base_mac=self.key, model=radio.MODEL[0],
                                    hardware=radio.MODEL[1], firmware=radio.MODEL[2], max_radios=2,
                                    radio_admin_only=True, status="adopted", source_ip="192.0.2.1")
        c._snapshot_device_info(self.key)
        c._apply_status[self.key] = dict(slots={}, pending_slots=set(), country_pending=False)
        key = mock.Mock()
        key.read_bytes.return_value = b"test"
        with mock.patch.dict(sys.modules, {"tpac.dtls": mock.Mock()}):
            self.s = s = tls.DtlsSession(("192.0.2.1", 1234), key, key, mock.Mock(),
                networks_for=lambda:self.pair, on_event=lambda *a:c._session_event(self.key,*a))
        s._send_control = mock.Mock()
        s.established = s._legacy_radio = True
        c._sessions[s.remote] = s
        s._config.use_legacy_radio()
        s._sync = s._config.sync
        s._config.reuse()
        self.readback()

    def test_led_modes_and_button_guard(self):
        from tpac import led
        with self.assertRaises(ValueError):
            self.c.set_led_policy(self.key, {"locked": True})
        # AP reports carry a vendor ID. Controller writes use zero like LED_OP.
        data = cc.VENDOR_ID + bytes.fromhex("00a400a4000400000000")
        self.s._answer_control(cc.build(cc.ECHO_REQUEST, 2, wp._tlv(37, data)))
        for enabled in (True, False):
            self.c.set_led_policy(self.key, {"locked": enabled, "sync": enabled})
            for message, kind, value in zip(self.s._push_queue[-1:], (0xa4,),
                                            (int(enabled),), strict=True):
                self.assertEqual(cc.elements(message), [(37, bytes(6) + kind.to_bytes(2,"big")
                                                          + b"\x00\x04" + value.to_bytes(4,"big"))])
        self.assertFalse(self.c.devices()[0]["led_policy"]["settings"]["sync"])

    def test_fit_fat_join_capability(self):
        from tpac import led
        def join(data):
            return led.join_button(cc.build(cc.JOIN_REQUEST, 1, data))
        flag = wp._tlv(50, bytes(8) + bytes.fromhex("00000200") + bytes(4))
        self.assertIsNone(join(b""))
        self.assertIsNone(join(flag + flag))
        self.assertIsNone(join(wp._tlv(50, bytes(12))))
        self.assertIs(join(wp._tlv(50, bytes.fromhex("00000200") + bytes(12))), False)
        self.s.join_button = join(flag)
        self.assertEqual(led.button_support(self.s), (True, "join"))
        status = self.c.set_led_policy(self.key, {"locked": True})
        self.assertNotIn("locked", status["reported"])
        self.assertTrue(status["button_supported"])
        self.assertEqual(cc.elements(self.s._push_queue[-1])[0][1][-8:], bytes.fromhex("00a4000400000001"))
        self.s.led_reports["locked"] = None
        with self.assertRaises(ValueError):
            self.c.set_led_policy(self.key, {"locked": False})

    def test_linked_manual_switch(self):
        self.c.set_led_policy(self.key, {"sync": True})
        self.c.set_led(self.key, True)
        self.c._set_led(self.key, "on")
        self.c._set_led(self.key, "off")
        self.assertFalse(self.c._led_desired[self.key])
        self.assertEqual(len(self.s._push_queue), 1)

    def test_led_pause_fallback_once(self):
        c, s, key = self.c, self.s, self.key
        s.radio.reporting_slots = True
        for n, slots in [(1, {2:0,3:0}), (2,{1:0})]:
            s.radio.bsses[n] = (time.monotonic(),0,slots)
        c.set_led_policy(key, {"sync":True})
        c._set_led(key,"off")
        c._tick_link(key)
        link = c._links[key]
        self.assertIsNotNone(link.fallback)
        s._drain_push()
        self.assertGreater(len(cc.elements(s._radio_request)),1)
        s._answer_control(ack(s._radio_request[12],1))
        self.assertTrue(link.pending)
        s._answer_control(ack(s._radio_request[12]))
        c._tick_link(key)
        self.assertIsNone(link.fallback)
        self.assertEqual(cc.elements(s._radio_request), [(31, bytes([1,2]))])

    def test_controller_led_link(self):
        c, s, key = self.c, self.s, self.key
        s.radio.reporting_slots = True
        c.set_led_policy(key, {"sync": True})
        self.assertFalse(s._push_queue)
        c._set_led(key, "off")
        for on, count in ((False, 2), (True, 5)):
            if on:
                c.set_led_policy(key, {"sync": False})
            for i in range(count):
                c._tick_link(key)
                msg = s._radio_request
                self.assertIsNotNone(msg)
                if not on:
                    self.assertEqual(cc.elements(msg), [(31,bytes([i+1,2]))])
                s._advance_radio()
                c._session_event(key, "radio_ack", "", dict(transaction=msg[12],code=0))
            c._tick_link(key)
            self.assertEqual(c._links[key].phase, "checking")
            self.assertTrue(all(v["enabled"] for v in c.radios.config(key).values()))
            if not on:
                for n in (1, 2):
                    s.radio.bsses[n] = (time.monotonic(),0,{})
                c._tick_link(key)
                self.assertEqual(c._links[key].phase, "paused")
        self.assertEqual(set(c._links[key].networks),set(self.pair))

    def test_led_command_does_not_wait_for_echo(self):
        c, s, key = self.c, self.s, self.key
        c._set_led(key, "on")
        c.set_led_policy(key, {"sync": True})
        self.assertTrue(c.set_led(key, False))
        self.assertFalse(c._led_status(key)["led_target"])
        self.assertFalse(c._links[key].on)
        s._push_queue.clear()  # LED write acknowledged, no LED echo yet
        c._set_led(key, "on")  # delayed old sample
        c._tick_link(key)
        s._drain_push()
        first, second = s._radio_request, s._radio_peer
        self.assertEqual([call.args[0] for call in s._send_control.call_args_list[-2:]], [first, second])
        self.assertEqual(cc.elements(first), [(31, bytes([1, 2]))])
        self.assertEqual(cc.elements(second), [(31, bytes([2, 2]))])
        s._answer_control(ack(second[12]))
        s._answer_control(ack(second[12]))
        self.assertEqual(c._links[key].pending, {first[12]})
        s._answer_control(ack(first[12]))
        self.assertIsNone(c._links[key].pending)
        s.radio.reporting_slots = True
        for n in (1, 2):
            s.radio.bsses[n] = (time.monotonic(), 0, {})
        c._tick_link(key)
        self.assertEqual(c._links[key].phase, "checking")
        c._set_led(key, "off")
        c._tick_link(key)
        self.assertEqual(c._links[key].phase, "paused")
        self.assertTrue(c.set_led(key, True))
        self.assertTrue(c._links[key].on)
        self.assertEqual(c._led[key], "off")
        s._push_queue.clear()
        c._tick_link(key)
        self.assertIsNotNone(s._radio_request)

    def test_cancel_before_radio_write(self):
        c, key = self.c, self.key
        c._set_led(key, "on")
        c.set_led_policy(key, {"sync": True})
        c.set_led(key, False)
        c.set_led(key, True)
        self.assertNotIn(key, c._links)
        self.assertIsNone(self.s._radio_request)

    def test_led_schedule(self):
        from datetime import datetime
        from tpac import led
        p = led.validate(dict(timer=True, start_day=4, stop_day=0))
        self.assertTrue(led.latest(p, datetime(2026,1,4,1))[1])
        self.assertFalse(led.latest(p, datetime(2026,1,5,22))[1])
        for invalid in ({"start":"24:00"}, {"start_day":7}, {"timer":1},
                        {"timer":True,"start":"22:00"}):
            with self.assertRaises(ValueError):
                led.validate(invalid)
        self.c.set_led_policy(self.key, {"timer":True})
        self.assertEqual(len(self.s._push_queue),1)
        self.c.set_led(self.key, not self.c._led_desired[self.key])
        self.c._tick_led()
        self.assertEqual(len(self.s._push_queue),2)
        restored = make_controller(self.state)
        self.assertEqual(self.c._led_events, restored._led_events)
        self.assertEqual(self.c._policies, restored._policies)

    def readback(self, ch=1, high=36):
        self.s._answer_control(report(channel=ch))
        self.s._answer_control(report(2,9,high))
        self.c.radios.tick()

    def rpc(self, action, **opts):
        return self.api.handle('POST','/ISAPI/TPAC/V1/radio',json.dumps(
            dict(identity=self.key,options=dict(action=action,**opts))).encode(), {})[1]

    def state_of_ap(self):
        return self.c.devices(enrich=False)[0]

    def phase(self):
        return self.state_of_ap()["radio_transaction"]["phase"]

    def apply(self, number=1, **patch):
        opts = dict(number=number,patch=patch or dict(channel=6))
        preview = self.rpc("preview", **opts)
        return self.rpc("apply", diff=preview["diff"], ssids=preview["ssids"], **opts)

    def wlan_reply(self, code=0, slot=None):
        self.s.tick()
        msg = self.s._awaiting
        field = wp.SLOT_BY_NAME[slot or control.wlan_request_slot(msg)]
        data = bytes([field.radio_id, field.wlan_id])
        payload = wp._tlv(33, code.to_bytes(4, "big"))
        payload += wp._tlv(37, cc.VENDOR_ID + bytes.fromhex("0000001f0006") + data + bytes(4))
        ack = bytearray(cc.build(cc.WLAN_CONFIG_RESPONSE, msg[12], payload))
        ack[9:11] = cc.VENDOR_MARKER
        self.s._answer_control(bytes(ack))
        return msg

    def answer(self, code=0, replay=True):
        self.s.tick()
        request = self.s._awaiting
        self.s._answer_control(ack(request[12], code))
        while replay and self.s._radio_request and control.wlan_request_slot(self.s._radio_request):
            self.wlan_reply()
        return request

    def test_live_request_numbers_advance_across_rollover(self):
        # Keep the main workflow and the independently created generators
        # used for the PHY, each WLAN, and the tag on the same AP counter.
        bulk = self.c._txid_stream(self.key)
        ids = [next(bulk if i % 3 else self.c._txid_stream(self.key)) for i in range(1024)]
        self.assertEqual(ids[0], next(self.c._txid_stream("another-ap")))
        self.assertIn((0xef, 0x30), list(zip(ids, ids[1:])))
        self.assertTrue(all(0 < (b - a) % 256 < 128 for a, b in zip(ids, ids[1:])))
        # Exercise maximum WLAN occupancy. No live request can pick up an
        # old ACK from a JOIN block, an extra WLAN or a file transfer.
        networks = {k: wp.WifiNetwork("Test-%d" % i, "test-password")
                    for i, k in enumerate(wp.SLOT_BY_NAME)}
        join = control.ConfigSequence(networks=networks, ap_mac=bytes(6))
        self.assertFalse({m[12] for m in join._pending} & set(ids))
        self.assertEqual(len(set(ids[:156])), 156)
        self.assertEqual(ids[:156], ids[156:312])

    def test_reused_request_numbers_are_not_old_on_the_legacy_peer(self):
        # Simulate a peer retaining request IDs for a 36-step age window.
        # The old 80-number pool can fail on the second lap, despite 80
        # distinct IDs. A retry of the dropped request cannot help.
        def accepted(numbers):
            high = 0x2c
            seen = set()
            for number in numbers:
                step = (number - high) % 256
                if step == 0 or (step > 128 and number in seen):
                    return False
                if step <= 128:
                    high = number
                seen.add(number)
                seen.discard((number - 36) % 256)
            return True
        self.assertFalse(accepted(list(range(0xa0, 0xf0)) * 2))
        self.assertTrue(accepted(next(self.c._txid_stream(self.key)) for _ in range(1024)))

    def test_local_channel_needs_join_and_real_readback(self):
        manager = self.c.radios
        self.assertNotIn(0, manager._options(self.key, 1)["channel"])
        with self.assertRaises(ValueError):
            manager._check_options(self.key, 1, dict(channel=0))
        self.s.radio.rf.advertised = dict(dcs=True)
        self.assertEqual(manager._options(self.key, 1)["channel"][0], 0)
        res = self.apply(channel=0)
        ds = dict(cc.elements(self.answer()))[1028]
        self.assertEqual(ds[2], 0)
        self.assertEqual(ds[8:], bytes.fromhex("0100000800320064001400"))
        self.readback(9)
        self.assertEqual(self.phase(), "confirming")
        self.rpc("confirm", token=res["token"])
        self.answer()
        self.assertEqual(self.phase(), "confirmed")
        manager._watch_channels()
        self.readback(11)
        manager._watch_channels()
        manager._watch_channels()
        self.s.radio.rf.epoch = object()
        self.readback(6)
        manager._watch_channels()
        changes = [e["data"] for e in self.c.events()["events"] if e["event"] == "radio_local_channel"]
        self.assertEqual(changes, [dict(radio=1, previous=9, channel=11)])
        self.assertEqual(manager.config(self.key)[1]["channel"], 0)
        self.assertEqual(self.state_of_ap()["radio_status"][0]["observed"]["channel"], 6)
        # The next join has to opt in itself, even on the same IP / MAC.
        self.assertEqual(manager.for_join(self.key, object())[0][1]["channel"], 1)
        self.assertEqual(manager.for_join(self.key, self.s)[0][1]["channel"], 0)
        self.s.radio.rf.advertised.clear()
        self.assertEqual(manager.config(self.key)[1]["channel"], 1)
        self.assertEqual(manager.good[self.key][1]["channel"], 0)
        for v in (False, 0.0, "0", -1):
            with self.assertRaises(ValueError):
                radio.validate(1, dict(channel=v), local_auto=True)
        self.assertTrue(radio.matches({2:(9,149)}, {2:(9,0)}))
        for number, actual in ((1, (6,0)), (1, (6,14)), (1, (6,36)), (1, (5,6)),
                               (2, (9,1)), (2, (9,0)), (2, (9,146)), (2, (7,149))):
            self.assertFalse(radio.matches({number:actual}, {number:(6 if number == 1 else 9,0)}))

    def test_restore_all_bsses_on_changed_radio_only(self):
        res = self.apply()
        self.answer(replay=False)
        self.readback(6)
        self.assertEqual(self.phase(), "applying")
        self.wlan_reply(slot="radio2_wlan1")
        self.assertEqual(self.phase(), "applying")
        for name in ["radio1_wlan2","radio1_wlan3"]:
            msg = self.wlan_reply()
            expected = wp.encode(wp.SLOT_BY_NAME[name], msg[12], self.pair[name])
            self.assertEqual(msg, control.legacy_psk(expected))
        self.assertEqual(self.phase(), "verifying")
        self.c.radios.tick()
        self.assertEqual(self.phase(), "verifying")
        self.readback(6)
        self.rpc("rollback", token=res["token"])
        self.answer(replay=False)
        for name in ["radio1_wlan2","radio1_wlan3"]:
            self.assertEqual(control.wlan_request_slot(self.wlan_reply()), name)
        self.readback()
        self.answer()
        self.assertEqual(self.phase(), "rolled_back")
        self.assertEqual({k:v['scope'] for k,v in self.s.radio.wlans.items()},
                         {"radio1_wlan2":"rolling_back","radio1_wlan3":"rolling_back"})

    def test_failure_in_second_bss_is_not_a_successful_trial(self):
        self.apply()
        self.answer(replay=False)
        self.wlan_reply()
        self.wlan_reply(2)
        self.assertEqual(self.phase(), "rolling_back")
        self.answer()
        self.readback()
        self.answer()
        self.assertEqual(self.phase(), "rolled_back")
        self.assertEqual(self.state_of_ap()["apply_status"],"confirmed")

    def test_join_wlan_reply_must_refer_to_the_requested_slot(self):
        self.s._firmware = radio.MODEL[2]
        self.s._on_wlan_confirmed = mock.Mock()
        slot = "radio1_wlan2"
        msg = wp.encode(wp.SLOT_BY_NAME[slot], 27, self.pair[slot])
        self.s._send_config(msg)
        self.wlan_reply(slot="radio1_wlan3")
        binding = cc.VENDOR_ID + bytes.fromhex("0000001f00060102") + bytes(4)
        for values in ([binding[:8]], [binding[:-1]], [binding + b"\0"], [binding, binding],
                       [binding[:8] + bytes.fromhex("000101")]):
            payload = wp._tlv(33, bytes(4)) + b"".join(wp._tlv(37, value) for value in values)
            bad = bytearray(cc.build(cc.WLAN_CONFIG_RESPONSE, msg[12], payload))
            bad[9:11] = cc.VENDOR_MARKER
            self.s._answer_control(bytes(bad))
            self.assertEqual(self.s._awaiting, msg)
        self.s._on_wlan_confirmed.assert_not_called()
        self.assertEqual(self.s._awaiting, msg)
        self.wlan_reply()
        self.s._on_wlan_confirmed.assert_called_once_with(slot)

    def test_trial_waits_for_a_single_complete_ack(self):
        self.apply()
        self.s.tick()
        req = self.s._awaiting
        ok = wp._tlv(33, bytes(4))
        for data in (ok + b"\0", ok + wp._tlv(33, (2).to_bytes(4, "big")), wp._tlv(33, bytes(3))):
            self.s._answer_control(cc.build(cc.CONFIG_UPDATE_RESPONSE, req[12], data))
            self.assertEqual(self.s._awaiting, req)
            self.assertEqual(self.phase(), "applying")
        self.answer()
        self.assertEqual(self.phase(), "verifying")

    def test_rescan_advice_is_per_session_and_is_not_confirmation(self):
        self.apply()
        self.answer(replay=False)
        self.assertEqual(self.state_of_ap()["radio_status"][0]["rescan_in"], 0)
        self.wlan_reply()
        status = self.state_of_ap()["radio_status"]
        self.assertGreater(status[0]["rescan_in"], 0)
        self.assertEqual(status[1]["rescan_in"], 0)
        self.assertEqual(self.phase(), "applying")
        self.s.radio.last_add[1] -= 61
        self.assertEqual(self.state_of_ap()["radio_status"][0]["rescan_in"], 0)
        self.assertEqual(self.phase(), "applying")

    def test_disabled_radio_join_omits_bsses(self):
        seq = control.ConfigSequence(networks=self.pair)
        cfg = self.c.radios.config(self.key)
        cfg[1]['enabled'] = False
        seq.use_legacy_radio(cfg)
        self.assertEqual(seq.sync.wlans, {(2, b"Test5")})
        self.assertEqual([control.wlan_request_slot(m) for m in seq._pending if control.wlan_request_slot(m)],
                         ["radio2_wlan1"])

    def test_repair_without_target_report_preserves_active_settings(self):
        self.c.radios.good[self.key] = {1:{"channel":6}}
        self.s.radio.samples.pop(1)
        row = self.state_of_ap()["radio_status"][0]
        self.assertTrue(row["can_repair"])
        for ssids in [[],["Test24"],["Guest","Test24"]]:
            with self.assertRaises(ApiError):
                self.rpc("repair", number=1, ssids=ssids)
        self.rpc("repair", number=1, ssids=["Test24","Guest"])
        self.assertEqual(cc.elements(self.answer()),[(31,bytes([1,2]))])
        self.assertEqual(self.phase(),"rolling_back")
        self.assertEqual(dict(cc.elements(self.answer()))[1028][2],6)
        self.assertEqual(set(self.s.radio.wlans), {"radio1_wlan2","radio1_wlan3"})
        self.readback(6)
        self.answer()
        self.assertEqual(self.phase(),"repaired")
        self.assertEqual(make_controller(self.state).radios.config(self.key)[1]["channel"],6)
        self.s.radio.samples.pop(2)
        self.assertFalse(self.state_of_ap()["radio_status"][0]["can_repair"])
        with self.assertRaises(ApiError):
            self.rpc("repair", number=1, ssids=["Test24","Guest"])

    def test_broken_template_leaves_known_good_alone(self):
        with self.assertLogs("tpac.radio", level="WARNING"):
            self.c.radios.load({"good":{self.key:{"1":{"channel":6}}}, "templates":{self.key:{
            "Old":{"number":3,"patch":{"channel":6}}, "Ok":{"number":1,"patch":{"channel":1}}}}})
        self.assertEqual(self.c.radios.config(self.key)[1]["channel"],6)
        self.assertEqual(list(self.c.radios.templates[self.key]),["Ok"])

    def test_missing_ack_causes_bounded_rollback(self):
        self.apply()
        self.s.tick()
        self.s._awaiting_tries = tls.CONFIG_RETRIES
        with mock.patch("time.monotonic", return_value=self.s._awaiting_at + 10):
            self.s.tick()
            self.assertEqual(self.phase(), "rolling_back")
            self.answer()
            self.readback()
            self.answer()
            self.assertEqual(self.phase(), "rolled_back")
            self.assertEqual(self.state_of_ap()["radio_transaction"]["reason"], "timeout")

    def test_disabling_requires_explicit_empty_slot_report(self):
        self.inventory(1,2,3)
        self.inventory(2,1)
        res = self.apply(number=2,enabled=False)
        self.answer()
        self.s._answer_control(report())
        self.inventory(1,2,3)
        self.c.radios.tick()
        self.assertEqual(self.phase(),"verifying")
        self.assertEqual(self.state_of_ap()["radio_status"][1]["condition"], "waiting")
        self.inventory(2)
        self.c.radios.tick()
        self.assertEqual(self.phase(),"confirming")
        self.assertEqual(self.state_of_ap()["radio_status"][1]["reported_wlans"],0)
        self.rpc("confirm",token=res["token"])
        self.answer()
        self.assertFalse(self.c.radios.config(self.key)[2]["enabled"])
        with self.assertRaises(ApiError):
            self.apply(number=1,enabled=False)
        with self.assertRaises(ApiError):
            self.apply(number=2,enabled=True,channel=44)
        self.apply(number=2,enabled=True)
        self.answer()
        self.inventory(1,2,3)
        self.inventory(2,1)
        self.readback()
        self.assertEqual(self.phase(),"confirming")

    def test_disabled_radio_rejects_positive_report(self):
        self.apply(enabled=False)
        self.assertEqual(cc.elements(self.answer()),[(31,bytes([1,2]))])
        self.readback()
        self.assertEqual(self.phase(),"rolling_back")

    def test_before_ack_samples_are_not_final_reports(self):
        self.apply(number=2, channel=44)
        self.answer(replay=False)
        self.readback(1,44)
        self.wlan_reply()
        self.c.radios.tick()
        self.assertEqual(self.phase(),"verifying")
        self.assertEqual(self.state_of_ap()["radio_status"][1]["condition"],"waiting")
        self.readback(1,44)
        self.assertEqual(self.phase(),"confirming")

    def inventory(self, n, *wlans):
        entries = b"".join(bytes([k,0,1]) for k in wlans)
        value = bytes([n,0,len(wlans)]) + entries
        v = cc.VENDOR_ID + bytes.fromhex("0000002d") + len(value).to_bytes(2,"big") + value
        self.s._answer_control(cc.build(cc.WTP_EVENT_REQUEST, 78, wp._tlv(37,v)))

    def station_counts(self, at, counts):
        entries = b"".join(bytes([k, 0, count]) for k, count in enumerate(counts, 2))
        value = bytes([1, 0, len(counts)]) + entries
        body = cc.VENDOR_ID + bytes.fromhex("0000002d") + len(value).to_bytes(2,"big") + value
        with mock.patch("time.monotonic", return_value=at):
            self.s._answer_control(cc.build(9, 78, wp._tlv(37, body)))

    def survey(self, at, tx, counts=(1, 0), *, age=0, **options):
        self.s._on_stations = lambda events: self.c._client_events(self.key, events)
        if counts is not None:
            self.station_counts(at - age, counts)
        with mock.patch("time.monotonic", return_value=at):
            self.s._answer_control(signals(tx, **options))

    def test_warm_rejoin_recovers_client_after_concordant_inventories(self):
        self.s._firmware = radio.MODEL[2]
        self.survey(10, 4, (0, 1))
        self.assertFalse(self.c._stations.snapshot(self.key))
        self.survey(40, 5, (0, 1))
        row, = self.c._stations_locked(self.key)
        self.assertEqual((row["slot"], row["ssid"], row["vlan"]), ("radio1_wlan3", "Guest", 208))
        self.assertEqual(self.c._client_ap[row["mac"]], self.key)
        self.survey(70, 6, (0, 1), rssi=-55)
        self.assertEqual(self.c._stations.snapshot(self.key)[0]["rssi"], -55)

    def test_inference_requires_a_fresh_unambiguous_pair(self):
        self.survey(10, 2)
        self.survey(40, 3)  # different firmware
        self.s._firmware = radio.MODEL[2]
        self.survey(70, 4)
        self.survey(100, 4)  # repeated transaction
        self.survey(101, 5)  # duplicate cycle
        self.survey(180, 6)  # too late
        self.survey(220, 7, age=36)
        self.survey(240, 8)
        self.survey(270, 9, (0, 1))  # changed slot
        self.survey(300, 10, (0, 1), macs=(bytes.fromhex("02000001020a"),))
        self.survey(330, 11, (0, 2))  # inconsistent count
        self.survey(360, 12, (1,))  # missing guest WLAN
        self.survey(390, 13, (1,))
        two = (bytes.fromhex("020000010203"), bytes.fromhex("02000001020a"))
        self.survey(420, 14, (1, 1), macs=two)
        self.survey(450, 15, (1, 1), macs=two)
        self.survey(480, 16)
        self.s._verify_pair = True
        self.survey(510, 17)
        self.s._verify_pair = False
        self.survey(540, 18)
        self.assertFalse(self.c._client_ap)
        self.assertFalse(self.c._stations.snapshot(self.key))

    def test_independent_wlan_and_rssi_timers_require_two_inventories(self):
        self.s._firmware = radio.MODEL[2]
        self.survey(30, 1, age=4)
        self.survey(60, 2, None)  # Same WLAN report, another RSSI cycle.
        self.assertFalse(self.c._client_ap)
        self.survey(90, 3, age=18)
        row, = self.c._stations_locked(self.key)
        self.assertEqual((row["slot"], row["ssid"]), ("radio1_wlan2", "Test24"))

    def test_five_minute_rssi_cadence_with_continuous_wlan_inventories(self):
        self.s._firmware = radio.MODEL[2]
        self.survey(30, 1, (0, 1), age=29)
        for at in range(31, 300, 30):
            self.station_counts(at, (0, 1))
        self.assertFalse(self.c._client_ap)
        self.survey(330, 2, (0, 1), age=29)
        row, = self.c._stations_locked(self.key)
        self.assertEqual((row["slot"], row["vlan"]), ("radio1_wlan3", 208))

    def test_slow_rssi_cannot_bridge_inventory_gap_or_switch_failure(self):
        self.s._firmware = radio.MODEL[2]
        self.survey(30, 1, age=29)
        self.survey(330, 2, age=29)
        self.assertFalse(self.c._client_ap)
        self.s.station_unreachable(1, "02:00:00:01:02:03")
        for i in range(3, 6):
            self.survey(300+30*i, i)
        self.assertFalse(self.c._client_ap)
        self.survey(480, 6, (0, 0), macs=())
        self.survey(510, 7)
        self.assertFalse(self.c._client_ap)
        self.survey(540, 8)
        self.assertTrue(self.c._client_ap)

    def test_intervening_inventory_change_resets_inference(self):
        self.s._firmware = radio.MODEL[2]
        self.survey(40, 3, age=19)
        self.station_counts(45, (0, 1))
        self.survey(70, 4, age=16)
        self.assertFalse(self.c._client_ap)
        self.station_counts(75, (0, 0))
        self.survey(100, 5, age=21)
        self.assertFalse(self.c._client_ap)
        self.survey(130, 6, age=11)
        self.assertTrue(self.c._client_ap)

    def test_old_wlan_or_a_burst_cannot_restore_a_client(self):
        self.s._firmware = radio.MODEL[2]
        self.survey(40, 3, age=36)
        self.survey(70, 4, age=36)
        self.survey(100, 5)
        self.survey(130, 6, age=29)  # WLAN reports just one second apart.
        self.assertFalse(self.c._client_ap)

    def test_rssi_never_overrides_explicit_departure_or_other_ap(self):
        self.s._firmware = radio.MODEL[2]
        e = dict(op="assoc", mac="02:00:00:01:02:03", radio=1, wlan=2, rssi=-62)
        self.c._client_events(self.key, [e, dict(e, op="disassoc")])
        self.survey(30, 4)
        self.survey(60, 5)
        entry = self.c._stations.listed(self.c._client_ap)[e["mac"]][1]
        self.assertTrue(entry["left"])
        self.assertEqual(entry["rssi"], -62)
        self.c._client_events("other", [e])
        self.survey(90, 6)
        self.survey(120, 7)
        self.assertEqual(self.c._client_ap[e["mac"]], "other")
        self.assertFalse(self.c._stations.snapshot(self.key))

    def test_partial_replay_waits_without_raising_false_ssid_alarm(self):
        self.inventory(1, 2, 3)
        self.inventory(2, 1)
        self.apply()
        self.answer(replay=False)
        self.wlan_reply()
        self.readback(6)
        self.inventory(1, 2)
        low, high = self.state_of_ap()["radio_status"]
        self.assertEqual(low["condition"], "waiting")
        self.assertIsNone(low["reported_wlans"])
        self.assertIsNone(low["ssids"][1]["reported"])
        self.assertEqual(high["reported_wlans"], 1)
        self.assertIsNone(high["condition"])
        self.wlan_reply()
        self.inventory(1, 2, 3)
        self.inventory(2, 1)
        self.readback(6)
        self.assertEqual(self.phase(), "confirming")
        self.assertTrue(self.state_of_ap()["radio_status"][0]["ssids"][1]["reported"])

    def test_post_ack_inventory_burst_on_apply_and_restore(self):
        self.inventory(1,2,3)
        self.inventory(2,1)
        trial = self.apply()
        for channel, phase, success in ((6, "verifying", "confirming"),
                                        (1, "checking_restore", "restoring_tag")):
            self.answer()
            self.inventory(1,2)
            self.inventory(2,1)
            self.readback(channel)
            self.assertEqual(self.phase(), phase)
            self.assertIsNone(self.s._radio_request)
            self.inventory(1,2,3)
            self.c.radios.tick()
            self.assertEqual(self.phase(), success)
            if channel == 6:
                self.rpc("rollback", token=trial["token"])
        self.answer()
        self.assertEqual(self.phase(), "rolled_back")

    def test_guest_loss_during_confirmation_is_not_debounced(self):
        self.inventory(1,2,3)
        self.inventory(2,1)
        self.apply()
        self.answer()
        self.inventory(1,2,3)
        self.inventory(2,1)
        self.readback(6)
        self.assertEqual(self.phase(), "confirming")
        self.inventory(1,2)
        self.c.radios.tick()
        self.assertEqual(self.phase(),"rolling_back")

    def test_guest_loss_while_saving_tag_never_updates_last_good(self):
        self.inventory(1, 2, 3)
        self.inventory(2, 1)
        trial = self.apply()
        self.answer()
        self.inventory(1, 2, 3)
        self.inventory(2, 1)
        self.readback(6)
        self.rpc("confirm", token=trial["token"])
        self.assertEqual(self.phase(), "committing")
        self.inventory(1, 2)
        self.answer()
        self.assertEqual(self.phase(), "rolling_back")
        self.assertEqual(self.c.radios.config(self.key)[1]["channel"], 1)
        self.answer()
        self.inventory(1, 2, 3)
        self.inventory(2, 1)
        self.readback()
        self.assertEqual(self.phase(), "restoring_tag")
        self.inventory(1, 2)
        self.answer()
        self.assertEqual(self.phase(), "recovery_failed")
        self.assertEqual(self.c.radios.config(self.key)[1]["channel"], 1)

    def inventory_clock(self):
        # A fresh CI runner may have booted less than a minute ago. Use a
        # positive timeline for all historical reports and the PHY readback.
        clock = mock.patch("time.monotonic", return_value=300.0)
        clock.start()
        self.addCleanup(clock.stop)
        self.readback()
        return time.monotonic()

    def test_stable_inventory_reports_gap_without_fabricating_client(self):
        from tpac.isapi import dashboard_tile
        instant = self.inventory_clock()
        self.station_counts(instant-29, (0, 1))
        self.assertNotIn("unlisted_clients", self.state_of_ap())
        self.station_counts(instant-28, (0, 1))  # a burst is not corroboration
        self.assertNotIn("unlisted_clients", self.state_of_ap())
        self.station_counts(instant, (0, 1))
        d = self.state_of_ap()
        self.assertEqual(d.get("unlisted_clients"), {"1": 1})
        self.assertFalse(d["stations"])
        self.assertFalse(self.c._client_ap)
        self.assertFalse(self.c._presence)
        self.assertEqual(dashboard_tile([d])["items"][3]["value"], 0)
        self.assertIn("verification", dashboard_tile([d])["note"])
        row = self.c.operations.snapshot()["devices"][0]
        self.assertEqual((row["clients"], row["unlisted_clients"]), (0, 1))
        def clients(scope):
            return self.api.handle("GET", "/ISAPI/TPAC/V1/clients?scope="+scope, b"", {})[1]
        self.assertEqual(clients("online")["unlisted_clients"], 1)
        self.assertEqual(clients("online")["clients"], [])
        self.assertNotIn("unlisted_clients", clients("offline"))
        self.c._client_events(self.key,[dict(op="assoc",mac="02:00:00:00:00:02",radio=1,wlan=3,rssi=-63)])
        d = self.state_of_ap()
        self.assertNotIn("unlisted_clients", d)
        self.assertEqual(dashboard_tile([d])["items"][3]["value"], 1)

    def test_client_gap_invalidated_by_change_timeout_and_pending_delivery(self):
        instant = self.inventory_clock()
        self.station_counts(instant-200, (0, 1))
        self.station_counts(instant-60, (0, 1))
        self.assertNotIn("unlisted_clients", self.state_of_ap())
        self.station_counts(instant-30, (0, 1))
        self.assertEqual(self.state_of_ap().get("unlisted_clients"), {"1": 1})
        self.s.radio.clients_changed(1)
        self.assertNotIn("unlisted_clients", self.state_of_ap())
        self.station_counts(instant-15, (1, 0))
        self.assertNotIn("unlisted_clients", self.state_of_ap())
        self.station_counts(instant, (1, 0))
        self.c._apply_status[self.key].update(timed_out=True)
        self.assertNotIn("unlisted_clients", self.state_of_ap())
        with mock.patch("time.monotonic", return_value=instant+radio.MAX_AGE+1):
            self.assertFalse(self.s.radio.stable_counts(1))

    def test_inventory_needs_ten_seconds_of_evidence_after_boot(self):
        with mock.patch("time.monotonic", return_value=12.0):
            self.readback()
            self.station_counts(2.0, (0, 1))
            self.station_counts(11.9, (0, 1))
            self.assertNotIn("unlisted_clients", self.state_of_ap())
            self.station_counts(12.0, (0, 1))
            self.assertEqual(self.state_of_ap().get("unlisted_clients"), {"1": 1})

    def test_client_count_comes_from_complete_slot_report(self):
        self.assertIsNone(self.state_of_ap()["radio_status"][0]["reported_clients"])
        self.inventory(1, 2, 3)
        self.assertEqual(self.state_of_ap()["radio_status"][0]["reported_clients"], 2)
        self.inventory(1)
        self.assertEqual(self.state_of_ap()["radio_status"][0]["reported_clients"], 0)
        stamp, wall, counts = self.s.radio.bsses[1]
        self.s.radio.bsses[1] = stamp-radio.MAX_AGE-1, wall, counts
        self.assertIsNone(self.state_of_ap()["radio_status"][0]["reported_clients"])

    def test_persistent_incomplete_restore_never_commits(self):
        self.inventory(1,2,3)
        self.inventory(2,1)
        self.apply()
        self.answer(2)
        self.answer()
        self.inventory(1,2)
        self.inventory(2,1)
        self.readback()
        self.assertEqual(self.phase(), "checking_restore")
        with mock.patch("time.monotonic", return_value=time.monotonic()+3):
            self.c.radios.tick()
        self.assertEqual(self.phase(), "recovery_failed")
        self.assertIsNone(self.s._radio_request)
        self.assertFalse(self.state_of_ap()["radio_status"][0]["can_apply"])

    def test_missing_guest_beats_successful_phy_report(self):
        self.inventory(1,2,3)
        self.inventory(2,1)
        self.apply()
        self.answer()
        self.readback(6)
        self.assertEqual(self.phase(),"verifying")
        self.inventory(1,2)
        self.inventory(2,1)
        row = self.state_of_ap()["radio_status"][0]
        self.assertEqual(row["condition"], "missing_ssid")
        self.assertFalse(row["can_apply"])
        self.assertFalse(row["can_repair"])
        self.assertEqual(row["ssids"][0]["reported_clients"],1)
        self.assertFalse(row["ssids"][1]["reported"])
        self.c.radios.tick()
        self.assertEqual(self.phase(),"verifying")
        with mock.patch("time.monotonic",return_value=time.monotonic()+3):
            self.c.radios.tick()
        self.assertEqual(self.phase(),"rolling_back")
        self.answer()
        self.readback()
        self.inventory(1,2,3)
        self.inventory(2,1)
        self.c.radios.tick()
        self.assertEqual(self.phase(),"restoring_tag")
        self.answer()
        self.assertEqual(self.phase(),"rolled_back")

    def test_expired_inventory_does_not_pass_with_a_recent_phy(self):
        self.inventory(1, 2, 3)
        self.inventory(2, 1)
        self.s.radio.bsses[1] = (time.monotonic() - 101, 1, {2:1, 3:0})
        row = self.state_of_ap()["radio_status"][0]
        self.assertEqual(row["condition"], "stale")
        self.assertFalse(row["can_apply"])
        self.assertTrue(row["can_repair"])
        self.assertIsNotNone(row["observed"])
        self.assertIsNone(row["ssids"][0]["reported"])
        with self.assertRaises(ApiError):
            self.apply()

    def test_disabled_join_requires_explicit_empty_list(self):
        self.c.radios.good[self.key] = {2: dict(enabled=False)}
        self.c._radio_for_join(self.key, self.s)
        self.s._expected = {1:(6, 1)}
        self.s._sync.slots = ("radio1_wlan2", "radio1_wlan3")
        self.s._sync.action = self.s._sync.REBUILD
        self.s._wait_radios = self.s._verify_pair = True
        self.readback()
        self.inventory(1, 2, 3)
        self.assertFalse(self.s._tag_pending)
        self.inventory(2, 1)
        self.assertFalse(self.s._tag_pending)
        self.assertEqual(self.state_of_ap()["radio_status"][1]["condition"], "mismatch")
        self.inventory(2)
        self.assertTrue(self.s._tag_pending)

    def test_report_cannot_cross_rejoin_or_trial(self):
        self.inventory(1,2)
        self.inventory(2,1)
        with self.assertRaises(ApiError):
            self.apply()
        self.inventory(1,2,3)
        self.apply()
        self.answer()
        self.readback(6)
        self.inventory(2,1)
        self.c.radios.tick()
        self.assertEqual(self.phase(),"verifying")
        self.s.established = False
        self.c.radios.tick()
        self.assertEqual(self.phase(),"recovering")
        self.assertIsNone(self.state_of_ap()["radio_status"][0]["ssids"][0]["reported"])
        self.assertTrue(self.c.radios.for_join(self.key, object())[1])
        self.assertFalse(self.c.radios.for_join(self.key, object())[1])
        self.assertEqual(self.phase(),"recovery_failed")

    def test_never_tag_incomplete_rebuild(self):
        self.s._radio_reports = {1:(6,1),2:(9,36)}
        self.s._sync.action = self.s._sync.REBUILD
        self.s._verify_pair = self.s._wait_radios = True
        self.inventory(1,2)
        self.inventory(2,1)
        self.assertFalse(self.s._tag_pending)
        self.assertTrue(self.s._wait_radios)
        self.inventory(1,2,3)
        self.assertTrue(self.s._tag_pending)

    def test_verified_firmware_requires_the_first_wlan_inventory(self):
        # A missing first type 45 must not select the legacy PHY-only path.
        s = self.s
        s._on_event = mock.Mock()
        s._config = control.ConfigSequence(networks=self.pair)
        s._hardware, s._firmware = radio.MODEL[1:]
        s.radio = radio.Readings()
        s._answer_control(cc.build(cc.JOIN_REQUEST, 1, wp._tlv(37, radio.MODEL[0].encode())))
        s._config.reuse()
        s._sync.action = s._sync.REBUILD
        s._wait_radios = True
        s._verify_started = time.monotonic()
        self.readback()
        self.assertFalse(s._tag_pending)
        self.assertIsNone(s.radio.complete(1, self.pair))
        self.assertFalse(s.radio.layout_matches(control.LEGACY_EXPECTED, self.pair))
        self.inventory(1, 2, 3)
        self.assertFalse(s._tag_pending)
        self.inventory(2, 1)
        self.assertTrue(s._tag_pending)

    def test_join_tag_rechecks_both_bands_after_the_last_ack(self):
        self.s._on_event = mock.Mock()
        self.inventory(1, 2, 3)
        self.inventory(2, 1)
        self.s._sync.action = self.s._sync.REBUILD
        self.s._verify_pair = self.s._wait_radios = True
        self.s._verify_started = time.monotonic()
        self.readback()
        self.assertFalse(self.s._tag_pending)
        self.inventory(1, 2, 3)
        self.assertFalse(self.s._tag_pending)
        self.inventory(2, 1)
        self.assertTrue(self.s._tag_pending)
        self.inventory(1, 2)
        self.answer()
        self.assertEqual(self.s._on_event.call_args.args[0], "config_failed")

    def test_live_profile_must_not_hide_loss_on_an_unchanged_radio(self):
        self.s._on_event = mock.Mock()
        self.inventory(1, 2, 3)
        self.inventory(2, 1)
        old = dict(self.pair, radio2_wlan1=wp.WifiNetwork("Old5"))
        changes = control.live_changes(old, self.pair, iter(range(160, 162)), legacy_pair=True)
        update = control.LegacyUpdate(changes, self.pair, None, None, 162)
        self.s.queue_pair(update)
        self.wlan_reply()
        self.s.tick()
        self.readback()
        self.inventory(1, 2, 3)
        self.inventory(2, 1)
        self.wlan_reply()  # all previous reports predate this ACK
        self.s.tick()
        self.assertIsNone(self.s._awaiting)
        self.readback()
        self.inventory(2, 1)
        self.s.tick()
        self.assertIsNone(self.s._awaiting)
        self.inventory(1, 2, 3)
        self.s.tick()
        self.assertEqual(self.s._awaiting[12], 162)
        self.inventory(1, 2)
        self.answer()
        self.assertEqual(self.s._on_event.call_args.args[0], "config_failed")

    def test_exact_join_waits_for_first_inventory_and_can_repair_after_timeout(self):
        self.c._radio_for_join(self.key, self.s)
        self.c._session_event(self.key, "config_reused", "Test")
        self.s._wait_radios = self.s._verify_pair = True
        self.s._verify_started = time.monotonic() - tls.VERIFY_SECONDS - 1
        self.readback()
        self.assertTrue(self.s._wait_radios)
        self.inventory(1, 3)
        self.inventory(2, 1)
        self.s.tick()
        d = self.state_of_ap()
        self.assertEqual(d["apply_status"], "timed_out")
        self.assertTrue(d["radio_status"][0]["can_repair"])
        self.assertFalse(d["radio_status"][1]["can_repair"])
        with self.assertRaises(ApiError):
            self.apply()
        self.rpc("repair", number=1, ssids=["Test24", "Guest"])
        self.answer()
        self.answer()
        self.inventory(1, 2, 3)
        self.inventory(2, 1)
        self.readback()
        self.answer()
        self.assertEqual(self.phase(), "repaired")
        self.assertEqual(self.state_of_ap()["apply_status"], "confirmed")
        self.assertNotIn(self.key, self.c._joining)

    def test_incomplete_join_cannot_bypass_rejected_wlan(self):
        self.c._session_event(self.key, "joined", "Test")
        self.s.incomplete_join = True
        self.c._apply_status[self.key].update(timed_out=True)
        self.assertFalse(self.state_of_ap()["radio_status"][0]["can_repair"])
        self.c._apply_status[self.key].update(pending_slots=set(), rejected=True)
        with self.assertRaises(ApiError):
            self.rpc("repair", number=1, ssids=["Test24", "Guest"])

    def test_disk_failure_before_send_aborts(self):
        with mock.patch.object(self.c, "_save_state", side_effect=OSError("full")), self.assertLogs(
            "tpac.radio", level="ERROR"
        ):
            with self.assertRaises(ApiError):
                self.apply()
        self.assertIsNone(self.s._radio_request)
        self.assertNotIn(self.key, self.c.radios.active)

    def test_directory_sync_error_prevents_dispatch(self):
        with mock.patch("tpac.persist.os.fsync", side_effect=[None, OSError("I/O"), None, None]):
            with self.assertRaises(ApiError):
                self.apply()
        self.assertIsNone(self.s._radio_request)
        self.assertNotIn(self.key, self.c.radios.active)
        self.assertNotIn(self.key, make_controller(self.state).radios.active)

    def test_directory_sync_failure_after_keep_reinstates_pending_before_rollback(self):
        res = self.apply()
        self.answer()
        self.readback(6)
        self.rpc("confirm", token=res["token"])
        with mock.patch("tpac.persist.os.fsync", side_effect=[None, OSError("I/O"), None, None]):
            self.answer()
        self.assertEqual(self.phase(), "rolling_back")
        restarted = make_controller(self.state)
        self.assertEqual(restarted.radios.config(self.key)[1]["channel"], 1)
        self.assertEqual(restarted.radios.active[self.key]["phase"], "recovering")
        self.answer()
        self.readback()
        self.answer()
        self.assertNotIn(self.key, make_controller(self.state).radios.active)

    def test_directory_sync_failure_cannot_publish_template_or_retry_recovery(self):
        with mock.patch("tpac.persist.os.fsync", side_effect=[None, OSError("I/O"), None, None]):
            with self.assertRaises(ApiError):
                self.rpc("save", number=1, patch={"channel": 6}, name="Lost")
        self.assertNotIn("Lost", make_controller(self.state).radios.templates.get(self.key, {}))
        self.apply()
        restarted = make_controller(self.state)
        with mock.patch("tpac.persist.os.fsync", side_effect=[None, OSError("I/O"), None, None]):
            with self.assertRaises(OSError):
                restarted.radios.for_join(self.key, self.s)
        self.assertEqual(restarted.radios.active[self.key]["phase"], "recovery_failed")
        self.assertFalse(restarted.radios.for_join(self.key, self.s)[1])
        self.assertFalse(make_controller(self.state).radios.for_join(self.key, self.s)[1])

    def test_failed_persistence_after_tag_requires_restore(self):
        res = self.apply()
        self.answer()
        self.readback(6)
        self.rpc("confirm",token=res["token"])
        with mock.patch.object(self.c, "_save_state", side_effect=OSError("full")), self.assertLogs(
            "tpac.radio", level="ERROR"
        ):
            self.answer()
        self.assertEqual(self.phase(),"rolling_back")
        self.assertEqual(self.c.radios.config(self.key)[1]["channel"],1)
        self.answer()
        self.readback()
        self.answer()
        self.assertEqual(self.phase(),"rolled_back")

    def test_priority_with_extra_ssid(self):
        seq = control.ConfigSequence(networks=self.pair)
        seq.use_legacy_radio()
        slots = [control.wlan_request_slot(m) for m in seq._pending if control.wlan_request_slot(m)]
        self.assertEqual(slots, ["radio1_wlan2", "radio1_wlan3", "radio2_wlan1"])
        for i, msg in enumerate(seq._pending):
            if control.wlan_request_slot(msg):
                slot = wp.SLOT_BY_NAME[control.wlan_request_slot(msg)]
                self.assertEqual(seq._pending[i+1][-2:], bytes([slot.radio_id,slot.wlan_id]))

    def test_visibility_and_expiry(self):
        self.c._devices[self.key]["channels"] = [1,6,11]
        row = self.state_of_ap()["radio_status"][0]
        self.assertEqual(row["observed"], dict(channel=1,mode=6,power=20))
        self.assertEqual(row["source"], "ap_resource")
        self.assertIsNone(row["ack"])
        self.assertEqual([s["ssid"] for s in row["ssids"]], ["Test24","Guest"])
        self.assertNotIn("password", str(row))
        with mock.patch('time.monotonic',return_value=time.monotonic()+101):
            row = self.state_of_ap()["radio_status"][0]
            self.assertIsNone(row["observed"])
            self.assertEqual(row["condition"], "stale")
            with self.assertRaises(ApiError):
                self.apply()
        self.c._sessions.clear()
        row = self.state_of_ap()["radio_status"][0]
        self.assertIsNone(row["observed_at"])
        self.assertEqual(row["condition"], "offline")
        self.assertFalse(row["allowed"])

    def test_read_only_unknown_firmware_and_no_inferred_band(self):
        self.c._devices[self.key].update(firmware='other', channels=[6,36])
        self.s.radio = radio.Readings()
        row = self.state_of_ap()["radio_status"][0]
        for field in ("desired","observed","band","ack"):
            self.assertIsNone(row[field])
        with self.assertRaises(ApiError):
            self.apply()

    def test_validation_and_noop(self):
        for patch in [dict(channel=36), dict(channel=True), dict(power=18.0), dict(mode=3),
                      dict(enabled=0), dict(enabled=False, channel=6), dict(other=1), None, 9]:
            with self.assertRaises(ApiError):
                self.rpc("preview", number=1, patch=patch)
        with self.assertRaises(ApiError):
            self.rpc("apply", number=1, patch=dict(channel=6),diff={})
        with self.assertRaises(ApiError):
            self.rpc("apply", number=1, patch=dict(channel=6), diff={"channel":[1,6]}, ssids=["Test24"])
        self.c._devices[self.key]["channels"] = [1,36]
        with self.assertRaises(ApiError):
            self.apply()
        self.assertEqual(self.apply(channel=1)["phase"], "unchanged")
        self.assertIsNone(self.s._radio_request)
        self.c._device_country[self.key] = 'US'
        with self.assertRaises(ApiError):
            self.apply()

    def test_apply_requires_current_preview_and_ssids(self):
        opts = dict(number=1, patch=dict(channel=6))
        preview = self.rpc("preview", **opts)
        for changes in [dict(diff=preview["diff"]),
                        dict(diff=preview["diff"], ssids=list(reversed(preview["ssids"]))),
                        dict(diff={"channel": [True, 6]}, ssids=preview["ssids"])]:
            with self.assertRaises(ApiError):
                self.rpc("apply", **opts, **changes)
        self.pair["radio1_wlan3"] = wp.WifiNetwork("New name", "password208", vlan=208)
        with self.assertRaises(ApiError):
            self.rpc("apply", diff=preview["diff"], ssids=preview["ssids"], **opts)
        self.assertIsNone(self.s._radio_request)
        self.assertFalse(self.c.radios.active)

    def test_edit_and_commit(self):
        res = self.apply()
        self.assertEqual(res["ssids"], ["Test24","Guest"])
        self.assertEqual(self.phase(), "applying")
        self.assertEqual(self.c.radios.config(self.key)[1]["channel"],1)
        with self.assertRaises(ApiError):
            self.apply()
        with self.assertRaises(ValueError):
            self.c._apply(self.key, [], None)
        self.assertFalse(self.c.reboot(self.key))
        self.s.tick()
        tx = self.s._awaiting[12]
        self.s._answer_control(ack(tx-1))
        self.assertEqual(self.phase(),"applying")
        req = self.answer()
        self.assertEqual(dict(cc.elements(req))[1028][2],6)
        self.s._answer_control(ack(tx))
        self.assertEqual(self.phase(),"verifying")
        with self.assertRaises(ApiError):
            self.rpc("confirm", token=res["token"])
        self.s._answer_control(report(channel=6))
        self.c.radios.tick()
        self.assertEqual(self.phase(),"verifying")
        self.s._answer_control(report(2,9,36))
        self.c.radios.tick()
        self.assertEqual(self.phase(),"confirming")
        with self.assertRaises(ApiError):
            self.rpc("confirm", token="stale")
        self.rpc("confirm", token=res["token"])
        tag = self.answer()
        self.assertEqual(self.phase(),"confirmed")
        c = make_controller(self.state)
        self.assertEqual(c.radios.config(self.key)[1]["channel"],6)
        seq = control.ConfigSequence(networks=self.pair, ap_mac=bytes.fromhex(self.key.replace(":","")))
        seq.use_legacy_radio(c.radios.config(self.key))
        self.assertEqual(tag,seq.sync.commit(tag[12]))
        self.assertEqual(self.apply(channel=6)["phase"], "unchanged")

    def test_failure_and_rollback(self):
        self.apply()
        self.answer()
        self.readback(6,40)
        self.assertEqual(self.phase(), "rolling_back")
        self.assertEqual(dict(cc.elements(self.answer()))[1028][2],1)
        self.readback()
        self.assertEqual(self.phase(), "restoring_tag")
        self.answer()
        self.assertEqual(self.phase(), "rolled_back")
        self.assertFalse(self.c.radios.active)

    def test_rejected_restore_is_terminal(self):
        self.apply()
        self.answer(2)
        self.assertEqual(self.phase(),"rolling_back")
        self.answer(2)
        for _ in range(5):
            self.c.radios.tick()
        self.assertEqual(self.phase(),"recovery_failed")
        self.assertIsNone(self.s._radio_request)
        with self.assertRaises(ApiError):
            self.apply()

    def test_confirmation_timeout(self):
        self.apply()
        self.answer()
        self.readback(6)
        self.c.radios.active[self.key]["deadline"] = 0
        self.c.radios.tick()
        self.assertEqual(self.phase(),"rolling_back")

    def test_restart_forces_single_rebuild(self):
        self.apply()
        self.answer()
        self.readback(6)
        c = make_controller(self.state)
        cfg, recover = c.radios.for_join(self.key, self.s)
        self.assertEqual(cfg[1]["channel"],1)
        self.assertTrue(recover)
        seq = control.ConfigSequence(networks=self.pair)
        seq.use_legacy_radio(cfg, force_rebuild=recover)
        seq.sync.inventory_matches = seq.sync.tag_matches = True
        seq.sync.reply(cc.build(9,42,wp._tlv(37,cc.VENDOR_ID + bytes.fromhex('00000040000400000001'))))
        self.assertEqual(seq.sync.action,control.LegacySync.REBUILD)
        self.assertFalse(make_controller(self.state).radios.for_join(self.key,self.s)[1])

    def test_advanced_limits_and_template_guards(self):
        for n in (1, 2):
            row = self.state_of_ap()["radio_status"][n - 1]
            self.assertEqual(row["defaults"], radio.defaults(n))
            for pair in [dict(kick=-80),dict(reject=-80,kick=-70)]:
                with self.assertRaises(ApiError):
                    self.rpc("preview", number=n, patch=pair)
            self.rpc("preview", number=n, patch=dict(reject=-72,kick=-78))
            for field, lo, hi in (("beacon", 40, 1000), ("reject", -95, -40), ("max_clients", 1, 100), ("dtim", 1, 255), ("rts", 1, 2347)):
                spec = row["allowed"][field]
                self.assertEqual((spec["min"], spec["max"]), (lo, hi))
                for value in (lo, hi):
                    self.rpc("preview", number=n, patch={field:value})
                for value in (lo - 1, hi + 1, True, str(lo), 1.5):
                    with self.assertRaises(ApiError):
                        self.rpc("preview", number=n, patch={field:value})
                    with self.assertRaises(ApiError):
                        self.rpc("save", number=n, name="Bad", patch={field:value})
            for field in ("wmm", "short_gi"):
                self.assertEqual(row["allowed"][field], [True, False])
                if field == "wmm":
                    with self.assertRaises(ApiError):
                        self.rpc("preview", number=n, patch={field:False})
                else:
                    self.assertEqual(self.rpc("preview", number=n, patch={field:False})["diff"][field], [True, False])
                with self.assertRaises(ApiError):
                    self.rpc("preview", number=n, patch={field:0})
            self.assertEqual(row["allowed"]["max_clients"]["default"], 256)
            self.assertEqual(self.rpc("preview", number=n, patch={"max_clients":256})["phase"], "unchanged")
        self.c._devices[self.key]["channels"] = [6,36]
        with self.assertRaises(ApiError):
            self.rpc("save", number=1, name="Bad", patch={"channel":1})
        with self.assertRaises(ApiError):
            self.rpc("preview", number=1, patch={"dtim":2})
        self.rpc("preview", number=1, patch={"channel":6, "dtim":2})
        self.assertIsNone(self.s._radio_request)

    def test_template_persists_without_commands(self):
        self.rpc("save", number=1, patch=dict(channel=6), name="Office")
        opts = dict(number=1,template="Office")
        self.assertEqual(self.rpc("preview",**opts)["diff"], {"channel":[1,6]})
        self.assertIsNone(self.s._radio_request)
        self.assertIn("Office", make_controller(self.state).radios.templates[self.key])
        with self.assertRaises(ApiError):
            self.rpc("preview",number=2,template="Office")
        self.rpc("delete",name="Office")
        self.assertFalse(self.state_of_ap()["radio_templates"])

    def test_sparse_mode_template_uses_saved_width(self):
        radio.VERIFIED[2].update(mode=[9, 7], width=[20, 40, 80])
        self.c.radios.good[self.key] = {2:dict(width=40)}
        self.rpc("save", number=2, patch=dict(mode=7), name="N")
        reload = make_controller(self.state).radios
        self.assertEqual(reload.templates[self.key]["N"]["patch"], {"mode": 7})
        self.assertEqual(self.rpc("preview", number=2, template="N")["diff"], {"mode": [9, 7]})
        self.c.radios.good.pop(self.key)
        self.assertEqual(self.rpc("preview", number=2, template="N")["diff"],
                         {"mode": [9, 7], "width": [80, 40]})
        for patch in [dict(mode=7, width=80), dict(enabled=False, width=40)]:
            with self.assertRaises(ApiError):
                self.rpc("save", number=2, patch=patch, name="Bad")

    def test_cancellation_waits_for_ack(self):
        res = self.apply()
        self.rpc("rollback", token=res["token"])
        self.assertEqual(self.phase(),"cancelling")
        self.answer()
        self.assertEqual(self.phase(),"rolling_back")

    def test_catalog_only_narrows_matching_fit_limit(self):
        from tpac.identification import device_key
        manager = self.c.radios
        spec = dict(scope="FAT", clients={"2.4":32, "5":512})
        cap = dict(matched=True, specifications=[spec])
        device = self.c._devices[self.key]
        manager.capability_snapshot = lambda: snapshot
        snapshot = {"caps":{self.key:(device_key(device),cap)}}
        self.assertEqual(manager._options(self.key,1)["max_clients"]["max"],100)
        spec["scope"] = "FIT"
        self.assertEqual(manager._options(self.key,1)["max_clients"]["max"],32)
        self.assertEqual(manager._options(self.key,2)["max_clients"]["max"],100)
        with self.assertRaises(ValueError):
            manager._check_options(self.key,1,{"max_clients":33})
        cap["specifications"].append(spec)
        self.assertEqual(manager._options(self.key,1)["max_clients"]["max"],100)
        cap["specifications"].pop()
        device["firmware"] = "changed"
        self.assertEqual(manager._options(self.key,1)["max_clients"]["max"],100)

    def test_mode_rules_and_recovery_preview(self):
        low, high = self.state_of_ap()["radio_status"]
        self.assertEqual(low["mode_rules"]["5"],dict(width=[20],force={"short_gi":False}))
        self.assertEqual(high["mode_rules"]["7"],dict(width=[20,40],force={"wmm":True}))
        self.assertEqual(self.rpc("preview",number=2,patch={"mode":7})["diff"],
                         {"mode":[9,7],"width":[80,40]})
        self.assertEqual(self.rpc("preview",number=1,patch={"mode":5})["diff"]["short_gi"],[True,False])
        for patch in (dict(mode=5, short_gi=True),dict(mode=6,wmm=False)):
            with self.assertRaises(ApiError):
                self.rpc("save",number=1,name="Invalid",patch=patch)
        self.c.radios.good[self.key] = {1:dict(mode=5,wmm=False,short_gi=False)}
        self.assertEqual(self.rpc("preview",number=1,patch={"mode":6})["diff"]["wmm"],[False,True])

    def test_enable_corrects_inherited_legacy_flag_in_preview(self):
        self.c.radios.good[self.key] = {1:dict(enabled=False, wmm=False)}
        self.assertEqual(self.rpc("preview",number=1,patch={"enabled":True})["diff"],
                         {"enabled":[False,True], "wmm":[False,True]})
        with self.assertRaises(ApiError):
            self.rpc("preview",number=1,patch={"enabled":True, "channel":6})

    def test_profile_restricts_without_granting_and_rechecks_apply(self):
        from tpac.identification import device_key
        mgr = self.c.radios
        before = self.rpc("preview",number=2,patch={"channel":44})
        spec = dict(scope="FIT",standards=["a","n","ac","ax"],width_mhz={"5":[20,40,80,160]})
        limits = dict(mode=[7,9,11],power=[17,20,30],mutex_channel=[36,48])
        cap = dict(matched=True,specifications=[spec],radios=[dict(id=2,band="5 GHz",limits=limits)])
        snapshot = {"caps":{self.key:(device_key(self.c._devices[self.key]),cap)}}
        mgr.capability_snapshot = lambda:snapshot
        opts = mgr._options(self.key,2)
        self.assertEqual(opts["channel"],[36])
        self.assertEqual(opts["mode"],[9,7])
        self.assertEqual(opts["power"],[17,20])
        self.assertEqual(opts["width"],[20,40,80])
        with self.assertRaises(ApiError):
            self.rpc("apply",number=2,patch={"channel":44},diff=before["diff"],ssids=before["ssids"])
        spec.update(standards=["a","n"],width_mhz={"5":[20,40]})
        self.assertEqual(mgr._options(self.key,2)["mode"],[7])
        with self.assertRaises(ApiError):
            self.rpc("preview",number=2,patch={"power":17})
        self.assertEqual(self.rpc("preview",number=2,patch={"mode":7})["diff"]["width"],[80,40])
        spec.update(scope="FAT")
        self.assertEqual(mgr._options(self.key,2)["mode"],[9,7])
        cap["hardware_limits"] = {"5": dict(power_dbm=[5,19], clients=32, ssids=4, mutex_channel=[36])}
        narrowed = mgr._options(self.key,2)
        self.assertEqual(narrowed["power"],list(range(5,20)))
        self.assertEqual(narrowed["max_clients"]["max"],32)
        self.assertEqual(mgr._options(self.key,1)["max_clients"]["max"],100)
        cap.update(matched=False)
        self.assertEqual(mgr._options(self.key,2)["channel"],[36,44])

    def test_power_clamp_rolls_back(self):
        from tpac.identification import device_key
        cap = dict(matched=True, hardware_limits={"2.4":dict(power_dbm=[5,22])})
        snap = {"caps":{self.key:(device_key(self.c._devices[self.key]),cap)}}
        self.c.radios.capability_snapshot = lambda:snap
        self.apply(power=22)
        self.answer()
        self.readback()  # AP acknowledged, but still reports 20 dBm.
        self.assertEqual(self.phase(), "rolling_back")
        self.assertEqual(int.from_bytes(dict(cc.elements(self.answer()))[1041][2:], "big"),20)
        self.readback()
        self.answer()
        self.assertEqual(self.phase(), "rolled_back")

    def test_per_band_power(self):
        radio.VERIFIED[1] = dict(radio.VERIFIED[1], power=[17,20])
        from tpac.identification import device_key
        mgr = self.c.radios
        cap = dict(matched=True, hardware_limits={}, radios=[])
        mgr.capability_snapshot = lambda: {"caps": {self.key: (device_key(self.c._devices[self.key]), cap)}}
        for n, band, high in [(1, "2.4", 22), (2, "5", 20)]:
            cap["radios"].append(dict(id=n, band=radio.BANDS[n], limits=dict(power=[17,20])))
            self.assertEqual(mgr._options(self.key,n)["power"], [17,20])
            cap["hardware_limits"][band] = dict(power_dbm=[5,high])
            self.assertEqual(mgr._options(self.key,n)["power"], list(range(5,high+1)))
            for value in range(5, high+1):
                patch = dict(power=value)
                expected = {} if value == 20 else {"power":[20,value]}
                self.assertEqual(self.rpc("preview",number=n,patch=patch)["diff"], expected)
                radio.template(n, patch)
                cfg = radio.validate(n, patch, writable=True)
                fields = dict(cc.elements(radio.request(n, cfg, 1)))
                self.assertEqual(int.from_bytes(fields[1041][2:], "big"), value)
            for value in (4,high+1,True,18.0):
                with self.assertRaises(ApiError):
                    self.rpc("preview",number=n,patch=dict(power=value))
        dev = self.state_of_ap()
        IsapiApp._capabilities(dev, mgr.capability_snapshot())
        for row in dev["capabilities"]["radios"]:
            self.assertEqual(row["limits"]["power"], mgr._options(self.key,row["id"])["power"])
        self.assertEqual(cap["radios"][0]["limits"]["power"], [17,20])
        prior = self.rpc("preview",number=1,patch=dict(power=22))
        cap.update(resolved={"2.4": dict(power_dbm=[10,20])}, sources={"2.4": dict(power_dbm="join")})
        self.assertEqual(mgr._options(self.key,1)["power"], list(range(10,21)))
        with self.assertRaises(ApiError):
            self.rpc("apply",number=1,patch=dict(power=22),diff=prior["diff"],ssids=prior["ssids"])
        cap["sources"]["2.4"]["power_dbm"] = "FAT"
        self.assertEqual(mgr._options(self.key,1)["power"], list(range(5,23)))
        mgr.load({"good":{self.key:{"1":{"power":22},"2":{"power":5}}}})
        self.assertEqual(mgr.good[self.key], {1:dict(power=22),2:dict(power=5)})

    def test_model_slots(self):
        from tpac.slot_limits import limits
        dev = self.c._devices[self.key]
        self.assertEqual(self.c.radios.slot_limits(self.key), {"2.4":8,"5":8})
        self.assertEqual(limits(dict(model="TL-AP300I-PoE",hardware="1.1"),{},8)["2.4"],4)
        self.assertEqual(limits({}, {}, 8)["5"],7)
        self.assertEqual(limits(dev,dict(resolved={"5":{"ssids":4}},sources={"5":{"ssids":"join"}}),8)["5"],4)

    def test_last_band(self):
        self.c.radios.good[self.key] = {1:dict(enabled=False)}
        with self.assertRaises(ApiError):
            self.apply(2, enabled=False)

    def test_conflicting_disabled_band_can_be_enabled_but_not_ignored(self):
        self.c.radios.good[self.key] = {2: dict(enabled=False)}
        self.inventory(1, 2, 3)
        for unexpected in (None, 1):
            if unexpected:
                self.inventory(2, unexpected)
            low, high = self.state_of_ap()["radio_status"]
            self.assertFalse(low["can_apply"])
            self.assertTrue(high["can_apply"])
            self.assertEqual(high["condition"], "mismatch" if unexpected else "unreported")
            with self.assertRaises(ApiError):
                self.apply(1, channel=6)
        self.assertEqual(self.apply(2, enabled=True)["phase"], "applying")

if __name__ == "__main__":
    unittest.main()
