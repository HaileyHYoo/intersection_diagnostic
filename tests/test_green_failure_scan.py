"""green-failure-scan (8 Dec 2026): approaches whose mean TomTom control delay is longer than the cycle."""
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from diagnostics.local import green_failure_scan as gfs
from diagnostics.settings import load_rules
from diagnostics.timewin import period_ending


class ScanTests(unittest.TestCase):
    def test_lists_delay_over_cycle_with_category(self):
        rules = load_rules()
        run = {"period": {"local": "Tue 24 Nov 2026 08:00-08:30"},
               "sites": [{"site": "4393", "name": "Elgin Street / Swanston Street", "label": "Detector Health Issue",
                          "reasons": ["2 detector(s) below 10 vehicles in 60 minutes"]}]}
        svc = SimpleNamespace(settings=SimpleNamespace(rules=rules), screen=lambda end: {"run_id": "r"},
                              store=SimpleNamespace(get_run=lambda rid: {"payload": run}),
                              period=lambda end: period_ending(end, rules),
                              source=SimpleNamespace(tomtom_mapping=lambda s: {"approaches": {"a1": {"street": "Swanston Street", "direction": "S"}}}))
        now = {"4393": {"a1": {"control_delay_s": 96.0, "vehicles": 7, "multi_stop_rate": 0.4, "stops_per_vehicle": 1.57,
                               "quarters_by": {"control_delay": 2}},
                        "a2": {"control_delay_s": 30.0, "vehicles": 3, "quarters_by": {"control_delay": 2}}}}
        with mock.patch.object(gfs, "delays", return_value=now), \
                mock.patch.object(gfs, "cycles", return_value={"4393": (80.0, "subsystem active cycle")}), \
                mock.patch.object(gfs, "usual_delays", return_value={("4393", "a1"): {"control_delay_s": 58.2, "weeks": 6}}):
            rows = gfs.scan(svc, [("0800", "2026-11-24T08:30")], progress=lambda *a: None)
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r["approach"], r["delay_over_cycle"], r["category"], r["usual_control_delay_s"]),
                         ("Swanston Street [S]", 1.2, "Detector Health Issue", 58.2))
        self.assertEqual((r["trend"], r["kind"]), ("borderline", "green_failure"))     # usual 58.2 of 80; 40% twice
        self.assertEqual(gfs.classify({"usual_control_delay_s": 44, "cycle_s": 130, "multi_stop_rate": 0.11}),
                         ("new", "blocking"))                                     # 4387-like: one long stop
        self.assertEqual(gfs.classify({"usual_control_delay_s": 187, "cycle_s": 120, "multi_stop_rate": 0.8}),
                         ("chronic", "green_failure"))                            # 2860 CityLink ramp
        self.assertEqual(gfs.classify({"usual_control_delay_s": None, "cycle_s": 120, "multi_stop_rate": None}),
                         ("unknown", "unknown"))
        text = gfs.markdown(rows, 1.0, [("0800", "")])
        self.assertIn("| Borderline | 1 | 0 | 0 | 1 |", text)
        self.assertIn("| 4393 Elgin Street / Swanston Street | Swanston Street [S] | 96.0 | 58.2 (6 wk) | 80 (subsystem) | 1.20 |", text)
        with tempfile.TemporaryDirectory() as d:
            folder = gfs.save(rows, 1.0, [("0800", "")], d)
            self.assertTrue((folder / "scan.csv").exists() and (folder / "scan.html").exists())


if __name__ == "__main__":
    unittest.main()
