"""SA-to-approach mapping through the detectors (sa_mapping.py; format given on 14 Dec 2026, file not yet received)."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from diagnostics import sa_mapping as sm
from diagnostics import strategic

SAMPLE = """[
 {"SiteNo": 3226, "DetectorCount": 3,
  "Detectors": [{"DetectorNo": 1, "StrategicApproachNo": "00"},
                {"DetectorNo": 2, "StrategicApproachNo": 101},
                {"DetectorNo": 3, "StrategicApproachNo": 101}]},
 {"SiteNo": "S4881", "DetectorCount": 1, "Detectors": [{"DetectorNo": "07", "StrategicApproachNo": 109}]}
]"""


class MappingTests(unittest.TestCase):
    def test_parse_reads_numbers_as_given(self):
        m = sm.parse(SAMPLE)
        self.assertEqual(m, {"3226": {1: 0, 2: 101, 3: 101}, "4881": {7: 109}})
        self.assertEqual(sm.parse('{"SiteNo": 1, "Detectors": [{"DetectorNo": 4, "StrategicApproachNo": 2}]}'), {"1": {4: 2}})
        lines = '{"SiteNo": 5, "Detectors": [{"DetectorNo": 1, "StrategicApproachNo": 3}]}\n{"SiteNo": 6, "Detectors": []}'
        self.assertEqual(sm.parse(lines), {"5": {1: 3}, "6": {}})

    def test_three_pieces_give_the_approach_of_each_sa(self):
        links = {1: "CITY_NE", 2: "POWER_SE", 3: "POWER_SE", 4: "CITY_SW"}
        self.assertEqual(sm.sa_links({1: 0, 2: 101, 3: 101}, links),
                         {0: {"link": "CITY_NE", "share": 1.0, "detectors": 1},
                          101: {"link": "POWER_SE", "share": 1.0, "detectors": 2}})
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "sa.json"
            f.write_text(SAMPLE)
            source = SimpleNamespace(detector_links=lambda sites: [{"site": "3226", "detector": 2, "link_id": "POWER_SE"},
                                                                   {"site": "3226", "detector": 3, "link_id": "POWER_SE"}])
            site = {"site": "3226", "q1": {"approaches": [{"link": "POWER_SE", "street": "Power Street", "bound": "SE"}]}}
            with mock.patch.dict(os.environ, {"SCATS_SA_DETECTOR_FILE": str(f)}):
                self.assertEqual(sm.labels({}, source, site), {101: "Power Street [SE]"})
            self.assertEqual(sm.labels({}, source, site), {})                      # no file: SAs stay by number

    def test_strategic_wording_uses_the_approach_name(self):
        st = {"available": True, "region": "MC2", "subsystem": 22, "site": "3226", "labels": {"101": "Power Street [SE]"},
              "now": {"ds_mean": 120, "ds_max": 140, "cycle_mean": 120.0,
                      "controlled_by": [{"sa": 101, "site": "3226", "where": "this site", "share": 0.8}],
                      "site_sas": [{"sa": 101, "reports": 30, "saturated_share": 0.7, "ds_max": 140, "phases": []}],
                      "split": None}}
        text = strategic.sentence(st)
        self.assertTrue(text.startswith("Strategic monitor (strategic_monitor files): "))
        self.assertIn("the cycle was set by SA 101 (Power Street [SE]) of site 3226 (this site)", text)
        self.assertIn("this site's SA 101 (Power Street [SE]): lane degree of saturation 100 or more in 70%", text)


if __name__ == "__main__":
    unittest.main()


SHEET_4388 = {"SiteNo": 4388,
              "Streets": [{"Index": 1, "Name": "ELIZABETH STREET"}, {"Index": 2, "Name": "VICTORIA STREET"}],
              "Arms": [{"ArmNo": 2, "StIndex": 1, "Angle": 250}, {"ArmNo": 3, "StIndex": 2, "Angle": 8},
                       {"ArmNo": 10, "StIndex": 0, "Angle": 250}],
              "Detectors": [{"DetectorNo": 1, "ArmNo": 2, "LaneNo": 3}, {"DetectorNo": 13, "ArmNo": 3, "LaneNo": 3},
                            {"DetectorNo": 14, "ArmNo": 3, "LaneNo": 2}, {"DetectorNo": 16, "ArmNo": 10, "LaneNo": 1}]}


class SheetTests(unittest.TestCase):
    """The operational sheet of 4388 (snapshot 12 Dec 2026): an SA whose detectors are on no matched road link is
    named by its arm."""

    def test_arm_labels(self):
        from diagnostics import operational_sheet as ops
        self.assertEqual(ops.detector_arms(SHEET_4388)[14], {"arm": 3, "lane": 2})
        self.assertEqual(ops.compass(8), "W")
        self.assertEqual(ops.compass(250), "S")
        self.assertEqual(ops.arm_label(SHEET_4388, 3), "Victoria Street (arm 3, W)")
        self.assertEqual(ops.arm_label(SHEET_4388, 10), "arm 10 (S)")

    def test_labels_link_first_then_arm(self):
        import os
        from unittest import mock
        from diagnostics import sa_mapping as sm
        tmp = Path(tempfile.mkdtemp()) / "sa.json"
        tmp.write_text(json.dumps({"SiteNo": 4388, "Detectors": [
            {"DetectorNo": 1, "StrategicApproachNo": 101}, {"DetectorNo": 13, "StrategicApproachNo": 103},
            {"DetectorNo": 14, "StrategicApproachNo": 103}, {"DetectorNo": 16, "StrategicApproachNo": 110}]}))
        try:
            class Src:
                def detector_links(self, sites):
                    return [{"site": "4388", "detector": 1, "link_id": "ELIZV54WV5FQ"}]
            site = {"site": "4388", "q1": {"approaches": [{"link": "ELIZV54WV5FQ", "label": "Elizabeth Street [S]"}]}}
            with mock.patch.dict(os.environ, {"SCATS_SA_DETECTOR_FILE": str(tmp)}):
                got = sm.labels({}, Src(), site, sheet=SHEET_4388)
            self.assertEqual(got[101], "Elizabeth Street [S]")
            self.assertEqual(got[103], "Victoria Street (arm 3, W)")
            self.assertEqual(got[110], "arm 10 (S)")
        finally:
            tmp.unlink()
