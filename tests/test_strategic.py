"""The strategic_monitor summary (strategic.py, 14 Dec 2026): synthetic minute files in the shape of 26 Nov 2026."""
import json
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from diagnostics import scats_files as sf
from diagnostics import strategic
from diagnostics.settings import load_rules
from diagnostics.templates import d001
from diagnostics.timewin import period_ending
from tests.test_patterns import approach, control, measure, site


def block(stamp, sub, crl, sas, ds, married=1):
    """Header, SA records [(site, sa, lane DS list, phases)], SplitPlan, End."""
    out = [{"Region": "FT3", "Type": "Header", "SubSystem": sub, "DateTime": stamp.strftime("%Y-%m-%dT%H:%M:00"),
            "Married": married, "ActualCycleTime": 120, "NormalCycleTime": 120, "RequiredCycleTime": 120,
            "SACrlCycleTime": crl, "DS": ds}]
    for s, n, lanes, phases in sas:
        out.append({"Region": "FT3", "Type": "SALK", "SubType": "SA", "SiteNo": s, "SALKNo": n, "PhaseTime": 40,
                    "LaneData": [{"DS": x, "MeasuredFlow": 5, "ReconstitutedFlow": 5} for x in lanes],
                    "SAContributes": "CTSP", **({"Phases": phases} if phases else {})})
    out.append({"Region": "FT3", "Type": "SplitPlan", "TimeForPhases": [128 + 50, 30, 20]})
    out.append({"Region": "FT3", "Type": "End"})
    return out


def write_day(root: Path, day: date, crl_own: bool):
    folder = root / f"strategic-monitor_{day.isoformat()}"
    folder.mkdir(parents=True, exist_ok=True)
    t = datetime.combine(day, datetime.strptime("07:59", "%H:%M").time())
    while t <= datetime.combine(day, datetime.strptime("08:46", "%H:%M").time()):
        stamp = t - timedelta(minutes=1)
        recs = block(stamp, 39, 101 if crl_own else 205, [(4881, 101, [110, 95], ["A"]), (4881, 102, [40], None),
                                                         (4882, 103, [30], None)], 110)
        recs += block(stamp, 40, 205, [(4890, 205, [120], ["B"])], 120)
        (folder / t.strftime("%Y-%m-%d %H-%M-%S.json")).write_text(json.dumps(recs))
        t += timedelta(minutes=1)


class StrategicTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {"SCATS_STRATEGIC_MONITOR_DIR": str(self.root),
                                                "SCATS_SUBSYSTEM_STATUS_DIR": "", "SCATS_INDEX_DIR": str(self.root / "idx")})
        self.env.start()
        self.rules = load_rules()
        self.settings = SimpleNamespace(rules=self.rules)
        self.period = period_ending("2026-11-26T08:30", self.rules)
        self.member = {"region": "FT3", "region_no": 33, "subsystem": 39}

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_split_plan_is_percent(self):
        self.assertEqual(sf.split_percent([178, 30, 20]), [50, 30, 20])
        self.assertIsNone(sf.split_percent([171, 98, 10, 14, 10]))           # 175: not a split in percent

    def test_own_sa_sets_the_cycle_and_is_saturated(self):
        write_day(self.root, date(2026, 11, 26), crl_own=True)
        c = strategic.context(self.settings, "4881", self.member, self.period)
        self.assertTrue(c["available"])
        n = c["now"]
        self.assertEqual(n["reports"], 30)
        self.assertEqual(n["controlled_by"][0], {"sa": 101, "site": "4881", "where": "this site", "share": 1.0})
        self.assertEqual([s["sa"] for s in n["site_sas"]], [101, 102])
        self.assertEqual(n["split"]["percent"], {"A": 50, "B": 30, "C": 20})
        text = strategic.sentence(c)
        self.assertIn("the cycle was set by SA 101 of site 4881 (this site) in 100% of the reports", text)
        self.assertIn("this site's SA 101, phases A: lane degree of saturation 100 or more in 100% of its reports", text)
        self.assertIn("this site's other 1 SA: highest lane degree of saturation 40", text)
        self.assertEqual(strategic.points(c, self.rules)["saturated_sas"],
                         ["this site's SA 101 (phases A) had a lane degree of saturation of 100 or more in 100% of its reports"])

    def test_cycle_set_by_a_married_subsystem_is_a_plan_relation(self):
        write_day(self.root, date(2026, 11, 26), crl_own=False)
        c = strategic.context(self.settings, "4881", self.member, self.period)
        self.assertEqual(c["now"]["controlled_by"][0], {"sa": 205, "site": "4890", "where": "another subsystem", "share": 1.0})
        self.assertIn("(a married subsystem)", strategic.sentence(c))
        ctx = control("4881", 80, 80, 40)
        ctx["status"]["now"]["ds_max"] = 95
        ctx["strategic"] = c
        s = site("4881", [approach("City Road", "NE", 450, 440, 400, 480)], cycle=measure(120.0, 90.0, 86.0, 94.0, "ABNORMAL", "HIGH"))
        ev = d001.evidence(s, {"local": "p"}, control=ctx, rules=self.rules)
        p = [x for x in ev["patterns"] if x["key"] == "cycle_set_elsewhere"][0]
        self.assertEqual(p["reading"], "plan")
        self.assertTrue(p["fact"].startswith("The subsystem's cycle was set in 100% of the reports by SA 205 of site 4890"))

    def test_another_subsystem_while_not_married_is_not_a_relation(self):
        """2101 and 4524 on 26 Nov 2026: another subsystem's SA named while the subsystem was not married."""
        folder = self.root / "strategic-monitor_2026-11-26"
        write_day(self.root, date(2026, 11, 26), crl_own=False)
        for f in folder.iterdir():
            recs = json.loads(f.read_text())
            for r in recs:
                if r.get("Type") == "Header":
                    r["Married"] = 0
            f.write_text(json.dumps(recs))
        c = strategic.context(self.settings, "4881", self.member, self.period)
        self.assertIn("(another subsystem)", strategic.sentence(c))
        self.assertIsNone(strategic.points(c, self.rules)["partner_set_cycle"])

    def test_subsystem_status_marriage_wins_over_the_header(self):
        """2101 on 26 Nov 2026: strategic headers married, subsystem_status married 0 of 30 minutes."""
        write_day(self.root, date(2026, 11, 26), crl_own=False)
        c = strategic.context(self.settings, "4881", self.member, self.period)
        c["married_status"] = 0.0
        self.assertIn("(another subsystem)", strategic.sentence(c))
        self.assertIsNone(strategic.points(c, self.rules)["partner_set_cycle"])

    def test_a_region_without_strategic_records_is_named(self):
        """5092 (Region FT4) on 26 Nov 2026: the region sends no strategic_monitor records."""
        write_day(self.root, date(2026, 11, 26), crl_own=True)
        c = strategic.context(self.settings, "5092", {"region": "FT4", "region_no": 34, "subsystem": 163}, self.period)
        self.assertEqual(c["reason"], "Region FT4 sends no strategic_monitor records")

    def test_absent_files_say_so_and_unset_folder_says_nothing(self):
        c = strategic.context(self.settings, "4881", self.member, self.period)
        self.assertEqual(c["reason"], "no strategic_monitor files for this period")
        with mock.patch.dict(os.environ, {"SCATS_STRATEGIC_MONITOR_DIR": ""}):
            self.assertIsNone(strategic.sentence(strategic.context(self.settings, "4881", self.member, self.period)))


class ControlSentenceTests(unittest.TestCase):
    def test_single_site_married_runs_a_common_cycle(self):
        """338 on 26 Nov 2026: the only site of DON-60, married all period, cycle set by another subsystem's SA."""
        from diagnostics.templates import readings
        ctx = {"region": "DON", "subsystem": 60, "single_site": True, "others": [],
               "coordination": {"available": True, "now": {"married": 1.0}}}
        self.assertEqual(readings.control_sentence(ctx), "Control: the site is the only site of subsystem 60 of Region DON, "
                         "married to a neighbouring subsystem for 30 of 30 minutes, so it runs a common cycle.")
        ctx["coordination"]["now"]["married"] = 0.0
        self.assertIn("so its cycle is set from its own measurements", readings.control_sentence(ctx))


if __name__ == "__main__":
    unittest.main()
