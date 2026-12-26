"""Gateway sample attribution. No network is required."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"tools"/"rf-probe"))
import roam


class Measurements(unittest.TestCase):
    def setUp(self):
        self.events = [dict(event="roam", timestamp=104, ap="B", previous_ap="A")]
        self.samples = [(100+i/4, i not in {14, 15, 16}) for i in range(36)]

    def test_gateway_not_event_gap(self):
        self.assertEqual(roam.estimate(self.samples, self.events),
                         dict(transition_at=104, interruption_ms=750, probe_interval_ms=250))
        self.assertEqual(roam.estimate([(t, True) for t, _ in self.samples], self.events)["interruption_ms"], 0)
        reconnect = [dict(event="left", timestamp=103), dict(event="reconnected", timestamp=105)]
        self.assertEqual(roam.estimate(self.samples, reconnect)["interruption_ms"], 750)

    def test_ambiguous_or_incomplete_windows(self):
        for events in ([], self.events*2, [dict(event="joined", timestamp=104)], [dict(event="roam", timestamp=100)],
                       [dict(event="roam", timestamp=107)], [dict(self.events[0], interruption_ms=0)]):
            self.assertIsNone(roam.estimate(self.samples, events))
        for broken in (self.samples[:5]+self.samples[6:], [(100, None)]+self.samples[1:],
                       self.samples[:-1]+[(108.75, False)], [(t, t > 100.25) for t, _ in self.samples]):
            self.assertIsNone(roam.estimate(broken, self.events))

    def test_controller_binding(self):
        opts = SimpleNamespace(mac=None, controller="lab")
        with patch("probe.run", return_value='{"ok":true,"current":{"mac":"m","ip":"192.0.2.9"}}'):
            with self.assertRaises(ValueError):
                roam.sessions(opts, dict(mac="m", ip="192.0.2.10"))


if __name__ == "__main__":
    unittest.main()
