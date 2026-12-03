"""Shorter, clearer Red reports (review of 1 Dec 2026: 307 Red reports over six periods of 24-29 Nov 2026)."""
import unittest

from diagnostics.report import compact_tables
from diagnostics.templates import d001, d002


class ConciseReportTests(unittest.TestCase):
    def test_lower_volume_said_to_rise_is_rejected(self):
        """SCATS 4882, 24 Nov 17:00: City Road [SW] 243 against a usual 284.5 veh/30 min, worded as "volume rose"."""
        ev = {"traffic": {"abnormal_approaches": [{"approach": "City Road [SW]", "direction": "LOW"}]},
              "signal": {"cycle_length_s": {}, "cycle_stability": {}}}
        bad = {"diagnosis": "Unusual demand: City Road [SW] volume rose from 120 to 123 vehicles per 15 minutes."}
        good = {"diagnosis": "City Road [SW] volume was lower than usual, at 243 against 284.5 veh/30 min."}
        self.assertTrue(any("rose" in p for p in d001.contradictions(bad, ev)))
        self.assertEqual(d001.contradictions(good, ev), [])

    def test_detector_caveat_is_in_the_draft(self):
        """Review of 2 Dec 2026: with the other readings named only, the draft lost the detector caveat the LLM must
        keep, and 58 LLM answers were rejected for it; it is now stated in "What the data show"."""
        from tests import site_4864 as s
        ev = d001.evidence(s.SITE, {"local": "p"}, s.DETAIL, None, None)
        ev["tolerated_detectors"] = [{"detector": "3", "count_60min": 4, "threshold": 10}]
        w = d001.written(ev)
        self.assertIn("Detector 3 counted fewer than 10 vehicles in 60 minutes, so the volume of its approach may be "
                      "under-counted.", w["diagnosis"].split("\n")[0])
        self.assertEqual(d001.kept_points(w, ev), [])

    def test_tomtom_against_usual_has_no_percentage(self):
        """A usual near 0 gave "6900% higher" in 91 of 307 reports; now the usual value is given instead."""
        self.assertEqual(d002._vs(7.0, 0.1, " s"), "7.0 s (usual 0.1 s)")
        ev = {"scats_approaches": {"L1": {}}, "approaches": [
            {"link": "L1", "approach": "City Road [SW]", "control_delay_s": 6.9, "stops_per_vehicle": 0.74, "vehicles": 19,
             "queue_adequate": False, "usual": {"control_delay_s": 0.0, "stops_per_vehicle": 0.63},
             "usual_weeks": {"control_delay_s": 8}},
            {"link": "L2", "approach": "Moray Street [N]", "control_delay_s": 47.8, "vehicles": 7, "queue_adequate": False}]}
        line = d002.usual_line(ev)
        self.assertEqual(line, "Against usual: City Road [SW] (19 vehicles): control delay 6.9 s (usual 0.0 s), stops per "
                               "vehicle 0.74 (usual 0.63) (usual = median of 8 reference weeks).")   # flagged ones only

    def test_tables_show_every_row_again(self):
        """Review of 3 Dec 2026: the usual rows are part of the finding (4449 Albert Street [W]: usual volume, queue
        doubled), so every approach is shown with its values."""
        tables = [{"title": "Approach volume (veh/30 min)", "columns": ["Approach", "Status"],
                   "rows": [["A St [N]", "High"], ["B St [E]", "Normal"]]}]
        self.assertEqual(compact_tables(tables), (tables, []))

    def test_tables_keep_the_rows_outside_their_range(self):
        tables = [{"title": "Approach volume (veh/30 min)", "columns": ["Approach", "Status"],
                   "rows": [["A St [N]", "High"], ["B St [E]", "Normal"], ["C St [S]", "Normal"]]},
                  {"title": "Signal operation", "columns": ["Measure", "Status"], "rows": [["Cycle length (s)", "Normal"]]}]
        shown, notes = compact_tables(tables, all_rows=False)
        self.assertEqual(shown[0]["rows"], [["A St [N]", "High"]])
        self.assertEqual(shown[1]["rows"], [["Cycle length (s)", "Normal"]])
        self.assertEqual(notes, ["Other approaches (volume within its normal range or not assessed): B St [E], C St [S]."])


if __name__ == "__main__":
    unittest.main()
