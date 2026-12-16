"""Phase operation from the SCATS phase records (phase_ops.py, 16 Dec 2026), shaped as the records of 5092 and 4881."""
import unittest
from datetime import datetime, timedelta

from diagnostics import phase_ops as po
from diagnostics.templates import d001
from tests.test_patterns import approach, measure, site

T0 = datetime(2026, 11, 26, 9, 0)


def cycles(n, plan, gap=()):
    """plan: [(phase, allotted s, used s)]; a phase in `gap` ends early (used < allotted) with PhaseGappedStatus 1."""
    recs, t = [], T0
    for _ in range(n):
        for ph, allotted, used in plan:
            g = ph in gap
            used = used if g else allotted
            recs += [{"time": t, "phase": ph, "interval": "Minimum green", "elapsed": 1, "remaining": allotted - 1, "gapped": 0},
                     {"time": t + timedelta(seconds=used - 6), "phase": ph, "interval": "Yellow", "elapsed": used - 6,
                      "remaining": allotted - used + 6, "gapped": int(g)}]
            t += timedelta(seconds=used)
    return recs


class PhaseOpsTests(unittest.TestCase):
    def test_full_time_and_gap_out_per_cycle(self):
        s = po.summary(cycles(6, [("A", 65, 65), ("D", 26, 26)]), po.DEFAULTS)
        self.assertEqual((s["phases"]["A"]["full"], s["phases"]["A"]["cycles"]), (5, 5))   # first run cut by the period
        u = po.summary(cycles(6, [("A", 55, 33), ("D", 27, 27)], gap=("A",)), po.DEFAULTS)
        self.assertEqual((u["phases"]["A"]["full_share"], u["phases"]["A"]["gapped_share"], u["phases"]["A"]["green"]),
                         (0.0, 1.0, 27.0))

    def ctx(self, now_gap=(), usual_gap=("A",)):
        now = po.summary(cycles(14, [("A", 65, 40), ("D", 26, 26)], gap=now_gap), po.DEFAULTS)
        usual = po.summary(cycles(14, [("A", 55, 33), ("D", 27, 27)], gap=usual_gap), po.DEFAULTS)
        return {"available": True, "now": now, "weeks": 3,
                "usual": {k: {**{x: v[x] for x in ("full_share", "gapped_share", "green", "allotted")}, "weeks": 3}
                          for k, v in usual["phases"].items()}}

    def test_sentence_and_saturated(self):
        c = self.ctx()
        self.assertEqual(po.saturated(c, {}), ["A"])
        text = po.sentence(c)
        self.assertIn("phase A ran its full time in 13 of 13 cycles (usually 0%), gapped out in 0 (usually 100%), green 59 s (usual 27 s)", text)

    def red(self, nw_volume):
        s = site("5092", [approach("Werribee Street", "NW", nw_volume, 372.5, 333.5, 418,
                                   "ABNORMAL", "LOW" if nw_volume < 372 else "HIGH")],
                 cycle=measure(130.0, 90.0, 90.0, 96.9, "ABNORMAL", "HIGH"))
        view = {"quarters": ["20:00", "20:15"], "phases": {"Werribee Street [NW]": "A"}}
        return s, view

    def test_saturated_phases_are_a_capacity_relation(self):
        s, view = self.red(332)
        ev = d001.evidence(s, {"local": "p"}, road={"phase_ops": self.ctx()})
        ev2 = dict(ev)
        from diagnostics import patterns
        ev2["quarter_view"] = view
        p = [x for x in patterns.find(s, ev2) if x["key"] == "phases_saturated"][0]
        self.assertEqual((p["reading"], p["approach"]), ("capacity", "Werribee Street [NW]"))
        self.assertIn("Phase A, serving Werribee Street [NW], ran their full time in every or nearly every cycle "
                      "(A 13 of 13) against usually A 0%: the phases used all the time SCATS gave them.", p["fact"])

    def test_queue_with_spare_green_points_downstream(self):
        s, view = self.red(332)
        c = self.ctx(now_gap=("A",), usual_gap=("A",))
        tt = {"approaches": [{"approach": "Werribee Street [NW]", "on_site": True, "link": "x", "adequate": True,
                              "queue_adequate": True, "queue_mean_m": 576.0, "control_delay_s": 212.3, "vehicles": 11,
                              "multi_stop_rate": 1.0, "usual": {"queue_mean_m": 70.1, "control_delay_s": 31.8,
                                                                "multi_stop_rate": 0.1}}]}
        ev = d001.evidence(s, {"local": "p"}, road={"tomtom": tt, "phase_ops": c})
        from diagnostics import patterns
        ev["quarter_view"] = view
        keys = [x["key"] for x in patterns.find(s, ev, tt)]
        self.assertIn("queue_with_spare_green", keys)

    def test_saturated_when_one_serving_phase_is_new_at_full_time(self):
        """5092 on 26 Nov 2026: Werribee Street [NW] is served by A (newly full) and F (full most weeks too)."""
        s, view = self.red(332)
        view = {"quarters": ["20:00", "20:15"], "phases": {"Werribee Street [NW]": "A,F"}}
        now = po.summary(cycles(14, [("A", 65, 40), ("F", 13, 13)]), po.DEFAULTS)
        c = {"available": True, "now": now, "weeks": 3,
             "usual": {"A": {"full_share": 0.1, "gapped_share": 0.9, "green": 32, "allotted": 55},
                       "F": {"full_share": 0.8, "gapped_share": 0.2, "green": 9, "allotted": 11}}}
        ev = d001.evidence(s, {"local": "p"}, road={"phase_ops": c})
        from diagnostics import patterns
        ev["quarter_view"] = view
        p = [x for x in patterns.find(s, ev) if x["key"] == "phases_saturated"][0]
        self.assertTrue(p["fact"].startswith("Phase A, serving Werribee Street [NW], ran their full time"))

    def test_a_falling_volume_beside_rising_green_is_not_a_contradiction(self):
        s, _ = self.red(332)
        ev = d001.evidence(s, {"local": "p"})
        text = "Werribee Street [NW] volume fell as green rose, while its queue worsened."
        self.assertEqual(d001.contradictions({"diagnosis": text}, ev), [])
        self.assertTrue(d001.contradictions({"diagnosis": "Werribee Street [NW] volume rose sharply."}, ev))

    def test_no_phase_records_say_nothing(self):
        self.assertIsNone(po.sentence({"available": False, "reason": "no phase records in this source"}))
        self.assertIn("not available for this period", po.sentence({"available": False, "reason": "no phase records for this period"}))


if __name__ == "__main__":
    unittest.main()
