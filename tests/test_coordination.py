"""The subsystem's control state from the subsystem_status files (scats_files.py, coordination.py, 7 Dec 2026).
Synthetic day folders in the shape of the files of 26 Nov 2026; one test reads three records of the real file."""
import json
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from diagnostics import coordination as co
from diagnostics import scats_files as sf
from diagnostics.settings import load_rules
from diagnostics.templates import d001
from diagnostics.templates import d001_led
from diagnostics.timewin import period_ending
from tests.test_patterns import approach, control, measure, site

FIXTURE = Path(__file__).parent / "fixtures" / "subsystem_status_sample.json"


def record(stamp: datetime, region=3, sub=39, married=1, link_plan=1, offset=20, link_site=6819, nominal=90,
           ss_plan=4, ua_cl=0, ua_cl_dur=0, cl_lock=0, critical=6827):
    return {"HeaderSize": 29, "Timestamp": stamp.strftime("%Y-%m-%dT%H:%M:%S"), "RegionNo": region,
            "SubsystemNo": sub, "CriticalSite": critical, "DegreeOfSaturation": 80, "FallbackTime": 0,
            "CycleLengthData": {"NominalCycleLength": nominal, "FixedTimeFlag": 0, "TrimFlag": 0, "LockFlag": cl_lock},
            "ActiveCycleLength": nominal, "RequiredCycleLength": nominal,
            "SubsystemPlanData": {"ActiveSubsystemPlanNo": ss_plan, "FixedTimeFlag": 0, "TrimFlag": 0, "LockFlag": 0},
            "VotedSubsystemPlan": 0,
            "LinkPlanData": {"ActiveLinkPlan": link_plan, "FixedTimeFlag": 0, "TrimFlag": 0, "LockFlag": 0},
            "VotedLinkPlan": 2, "OffsetData": {"LockFlag": 0, "TrimFlag": 0, "OffsetType": 0},
            "LinkPlanOffset": str(offset), "LinkPlanPhase": {"Phase": "A" if link_site else "", "OffsetTypeFlag": 1},
            "LinkPlanSite": link_site,
            "MarriageStatus": {"MarriageDivorceStatus": married, "MarriageDivorceVote": married, "LockFlag": 0,
                               "TrimFlag": 0, "MarriageCounter": 2 if married else 0},
            "UserAppliedCycleLength": ua_cl, "CycleLengthDuration": ua_cl_dur, "CycleLengthTimeRemaining": 0,
            "UserAppliedSubsystemPlan": 0, "SubsystemPlanDuration": 0, "SubsystemPlanRemaining": 0,
            "UserAppliedLinkPlan": 0, "LinkPlanDuration": 0, "LinkPlanRemaining": 0, "UserAppliedLinkPlanOffset": 0,
            "LinkPlanOffsetDuration": 0, "LinkPlanOffsetRemaining": 0, "UserAppliedMarriageDivorce": 0,
            "MarriageDivorceDuration": 0, "MarriageDivorceTimeRemaining": 0, "UserAppliedFixedTimePlan": 0,
            "FixedTimePlanDuration": 0, "FixedTimePlanRemaining": 0, "NoOfMinorSites": 0, "RawData": "00"}


def write_day(root: Path, day: date, state, start="07:40", end="08:35"):
    """One file a minute; each holds the subsystem's record stamped 30 s before the file name. state(t) -> kwargs."""
    folder = root / f"subsystem_status_{day.isoformat()}"
    folder.mkdir(parents=True, exist_ok=True)
    t = datetime.combine(day, datetime.strptime(start, "%H:%M").time())
    stop = datetime.combine(day, datetime.strptime(end, "%H:%M").time())
    while t <= stop:
        stamp = t - timedelta(seconds=30)
        recs = [record(stamp, **state(stamp)), record(stamp, sub=40, married=0, offset=0, link_site=0)]
        (folder / t.strftime("%Y-%m-%d_%H-%M-%S.json")).write_text(json.dumps(recs))
        t += timedelta(minutes=1)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "data"
        self.root.mkdir()
        self.env = mock.patch.dict(os.environ, {"SCATS_SUBSYSTEM_STATUS_DIR": str(self.root),
                                                "SCATS_INDEX_DIR": str(Path(self.tmp.name) / "idx")})
        self.env.start()
        self.rules = load_rules()
        self.settings = SimpleNamespace(rules=self.rules)
        self.period = period_ending("2026-11-26T08:30", self.rules)
        self.member = {"region": "FT3", "region_no": 3, "subsystem": 39}

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()


class FilesTests(Base):
    def test_paths_come_from_the_environment_and_absence_is_not_an_error(self):
        cfg = sf.config(self.rules)
        self.assertEqual(cfg["subsystem_status_dir"], str(self.root))
        self.assertTrue(sf.available(cfg, "subsystem_status"))
        self.assertFalse(sf.available(cfg, "strategic_monitor"))
        c = co.context(self.settings, self.member, self.period)
        self.assertEqual((c["available"], c["reason"]), (False, "no subsystem_status files for this period"))
        with mock.patch.dict(os.environ, {"SCATS_SUBSYSTEM_STATUS_DIR": str(self.root / "missing")}):
            c = co.context(self.settings, self.member, self.period)
        self.assertEqual(c["reason"], "no subsystem_status folder or store prefix is configured")
        self.assertEqual(co.context(self.settings, None, self.period)["reason"], "the site is not in a subsystem")
        self.assertIsNone(co.sentence(c))                    # not set up: nothing in the report
        c = co.context(self.settings, self.member, self.period)
        self.assertIn("not available for this period (no subsystem_status files for this period)", co.sentence(c))

    def test_index_condenses_equal_states_and_is_built_once(self):
        write_day(self.root, date(2026, 11, 26), lambda t: {"link_plan": 1 if t.minute < 10 or t.hour < 8 else 3})
        cfg = sf.config(self.rules)
        first = sf.build(cfg, date(2026, 11, 26))
        self.assertEqual((first["files"], first["indexed"]), (56, 56))
        self.assertEqual(sf.build(cfg, date(2026, 11, 26))["indexed"], 0)
        seg = sf.segments(cfg, 3, 39, self.period.start, self.period.end)
        self.assertEqual([r["link_plan"] for r in seg["rows"]], [1, 3])
        self.assertEqual(seg["missing"], 0)

    def test_a_nested_day_folder_and_other_file_names_are_found(self):
        nested = self.root / "subsystem_status_2026-11-26" / "subsystem_status_2026-11-26"
        nested.mkdir(parents=True)
        (nested / "subsystem_status_2026-11-26_08-00-50.json").write_text("[]")
        (nested / "notes.txt").write_text("")
        c = sf.check(sf.config(self.rules), "subsystem_status", date(2026, 11, 26))
        self.assertEqual((c["files"], c["first"], c["unread_names"]), (1, "subsystem_status_2026-11-26_08-00-50.json", []))

    def test_real_records_are_read(self):
        recs = json.loads(FIXTURE.read_text())
        st = dict(zip(sf.STATE_COLS, sf.state_of(recs[0])))
        self.assertEqual((st["married"], st["offset"], st["phase"], st["link_site"]), (1, -20, "A", 6819))
        self.assertTrue(all(len(sf.state_of(r)) == len(sf.STATE) for r in recs))   # incl. LockTrimFlags records


class SummaryTests(Base):
    def test_operator_applied_cycle_and_a_link_plan_change_inside_the_period(self):
        write_day(self.root, date(2026, 11, 26),
                  lambda t: {"link_plan": 1 if t < datetime(2026, 11, 26, 8, 15) else 3,
                             "ua_cl": 120 if t >= datetime(2026, 11, 26, 8, 5) else 0,
                             "ua_cl_dur": 1800 if t >= datetime(2026, 11, 26, 8, 5) else 0})
        c = co.context(self.settings, self.member, self.period)
        self.assertTrue(c["available"])
        n = c["now"]
        self.assertEqual((n["married"], n["applied_offset"], n["offset"]["value"]), (1.0, 1.0, 20))
        self.assertEqual([(x["what"], x["time"]) for x in n["changes"]], [("link plan", "08:15")])
        self.assertEqual([(m["what"], m["value"], m["from"]) for m in n["manual"]], [("cycle length", 120, "08:05")])
        self.assertEqual(c["usual"], {})
        text = co.sentence(c)
        self.assertIn("married for 30 of 30 minutes", text)
        self.assertIn("applied offset +20 s on phase A from site 6819", text)
        self.assertIn("an operator applied the cycle length (120 s, for 30 min) from 08:05", text)
        self.assertIn("In the period: link plan selected 1 time (SCATS plan selection).", text)
        self.assertEqual(co.differences(c, self.rules)["changes"], [])     # plan selection is not a coordination change
        self.assertIn("Usual state: not known", text)

    def test_usual_weeks_show_a_divorce_and_another_offset(self):
        day = date(2026, 11, 26)
        write_day(self.root, day, lambda t: {"married": 0, "offset": 0})
        for weeks in (1, 2, 3):
            write_day(self.root, day - timedelta(weeks=weeks), lambda t: {"offset": 35})
        c = co.context(self.settings, self.member, self.period)
        self.assertEqual(c["weeks"], 3)
        self.assertEqual((c["usual"]["married"], c["usual"]["offset"]), (1.0, 35))
        d = co.differences(c, self.rules)
        self.assertEqual(d["coordination"], ["the subsystem was married for 0 of 30 minutes against a usual 30 of 30 "
                                             "minutes"])
        self.assertIn("no applied offset (usual +35 s)", co.sentence(c))

    def test_as_usual(self):
        day = date(2026, 11, 26)
        for weeks in (0, 1, 2):
            write_day(self.root, day - timedelta(weeks=weeks), lambda t: {})
        c = co.context(self.settings, self.member, self.period)
        d = co.differences(c, self.rules)
        self.assertEqual(d["as_usual"], ["the subsystem's marriage, link plan 1 and offset were as usual (2 weeks)"])
        self.assertIsNone(co.brief(c))


class Ca2Tests(Base):
    """Subsystem CA2-20 (critical site 4393), 26 Nov 2026 08:00-08:30: the nominal cycle moved every one or two
    minutes, the link plan was locked and a user-applied link plan of 249 had a duration of -1."""

    def test_moving_nominal_cycle_is_a_range_not_a_change(self):
        write_day(self.root, date(2026, 11, 26), lambda t: {"nominal": 75 + 5 * (t.minute % 6)})
        c = co.context(self.settings, self.member, self.period)
        self.assertEqual((c["now"]["nominal_min"], c["now"]["nominal_max"]), (75, 100))
        self.assertEqual(c["now"]["changes"], [])
        self.assertIn("nominal cycle 75-100 s", co.sentence(c))

    def test_a_lock_is_a_difference_only_against_usual_weeks(self):
        """A link plan lock is a standing setting at many subsystems (2.5% of records on 26 Nov 2026)."""
        day = date(2026, 11, 26)
        write_day(self.root, day, lambda t: {"cl_lock": 1})
        c = co.context(self.settings, self.member, self.period)
        self.assertIn("cycle length locked for 30 of 30 minutes", co.sentence(c))
        self.assertEqual(co.differences(c, self.rules)["held"], [])                  # no usual weeks
        for weeks in (1, 2):
            write_day(self.root, day - timedelta(weeks=weeks), lambda t: {})
        c = co.context(self.settings, self.member, self.period)
        self.assertEqual(co.differences(c, self.rules)["held"], ["the cycle length was locked for 30 of 30 minutes"])

    def test_negative_duration_is_no_end_time(self):
        write_day(self.root, date(2026, 11, 26), lambda t: {"ua_cl": 249, "ua_cl_dur": -1})   # code 249: a command
        c = co.context(self.settings, self.member, self.period)
        self.assertIn("an operator command on the cycle length (code 249, with no end time) from before the period", co.sentence(c))
        self.assertEqual(co.differences(c)["manual"],
                         ["an operator command on the cycle length (code 249, with no end time) from before the period"])


class SwitchTests(Base):
    def test_a_divorce_inside_the_period_is_a_coordination_change(self):
        """11/26 AM: subsystem and link plan selections fired the relation at 47 of 63 Red sites; a divorce still does."""
        write_day(self.root, date(2026, 11, 26),
                  lambda t: {"married": 1 if t < datetime(2026, 11, 26, 8, 10) else 0,
                             "ss_plan": 3 if t.minute % 4 else 2})
        c = co.context(self.settings, self.member, self.period)
        self.assertIn("divorced at 08:10", co.sentence(c))
        self.assertIn("subsystem plan selected", co.sentence(c))
        self.assertEqual(co.differences(c, self.rules)["changes"], [{"time": "08:10", "text": "the subsystem divorced at 08:10"}])


class DiagnosisTests(Base):
    def red(self):
        return site("4449", [approach("Albert Street", "W", 344, 359, 348, 375.2),
                             approach("Albert Street", "E", 117, 78, 68.2, 84.4, "ABNORMAL", "HIGH")],
                    cycle=measure(120.0, 90.0, 86.0, 94.0, "ABNORMAL", "HIGH"))

    def test_operator_applied_value_is_a_plan_relation_with_its_own_check(self):
        write_day(self.root, date(2026, 11, 26), lambda t: {"ua_cl": 120, "ua_cl_dur": 3600})
        ctx = control("4449", 80, 80, 40)
        ctx["status"]["now"]["ds_max"] = 95
        ctx["coordination"] = co.context(self.settings, self.member, self.period)
        ev = d001.evidence(self.red(), {"local": "p"}, control=ctx, rules=self.rules)
        p = [x for x in ev["patterns"] if x["key"] == "operator_applied"][0]
        self.assertEqual(p["reading"], "plan")
        self.assertTrue(p["fact"].startswith("An operator applied the cycle length (120 s) from before the period for 1 h"))
        self.assertTrue(p["fact"].endswith("the subsystem ran on a value set by an operator."))
        self.assertTrue(p["check"].startswith("Confirm in the SCATS operator log who applied the cycle length and why"))
        self.assertEqual(ev["readings"][0]["key"], "plan")
        facts, _ = d001_led.facts(self.red(), ev)
        self.assertTrue(any(f.split(": ", 1)[1].startswith("Coordination (subsystem_status files): Subsystem FT3-39")
                            for f in facts))
        self.assertTrue(any("Relation: An operator applied" in f for f in facts))
        w = d001.written(ev)
        self.assertIn("the subsystem ran on a value set by an operator", w["diagnosis"])
        self.assertNotIn("Coordination: an operator applied", w["diagnosis"])        # stated once, by the relation
        self.assertTrue(w["suggested_checks"][0].startswith("Confirm in the SCATS operator log"))

    def test_a_locked_cycle_below_the_required_cycle_is_a_subsystem_decision(self):
        """3393 at 12:00 on 12 Dec 2026: the cycle locked at 120 s against 139.7 s required (usual 160 s), saturation
        100 or more in every record: the lock, not the site's capacity, kept the cycle short; and the LLM answer must
        name the held setting as the main or an other reading."""
        day = date(2026, 11, 26)
        write_day(self.root, day, lambda t: {"cl_lock": 1})
        for weeks in (1, 2):
            write_day(self.root, day - timedelta(weeks=weeks), lambda t: {})
        ctx = control("4449", 118, 100, 15, at100=15, below=15, cl=120.0, rl=140.0, cl_u=120.0)
        ctx["coordination"] = co.context(self.settings, self.member, self.period)
        ev = d001.evidence(self.red(), {"local": "p"}, control=ctx, rules=self.rules)
        below = [x for x in ev["patterns"] if x["key"] == "saturated_below_required"][0]
        held = [x for x in ev["patterns"] if x["key"] == "control_held"][0]
        self.assertEqual(below["reading"], "plan")
        self.assertIn("the cycle length was locked, so the cycle was held below what the saturation called for",
                      below["fact"])
        self.assertTrue(held["fact"].endswith("which kept the active cycle below the required cycle."))
        must = d001_led.coverage(self.red(), ev)
        self.assertEqual(must["control"], ["control_held"])
        answer = {"what_the_data_show": "x [E1]", "most_likely": {"category": "capacity", "reasoning": "y [E1]"},
                  "alternatives": [{"category": "demand", "why_less_likely": "z"}],
                  "checks": [{"action": "Check the lock.", "facts": ["E1"]}]}
        self.assertTrue(any("neither the main nor an other reading" in p
                            for p in d001_led.validate(answer, ["E1: f"], must)))
        answer["alternatives"] = [{"category": "plan", "why_less_likely": "z"}]
        self.assertFalse(any("neither the main nor an other reading" in p
                             for p in d001_led.validate(answer, ["E1: f"], must)))

    def test_without_files_the_report_is_as_before(self):
        ctx = control("4449", 80, 80, 40)
        before = d001.evidence(self.red(), {"local": "p"}, control=ctx, rules=self.rules)
        ctx2 = {**control("4449", 80, 80, 40), "coordination": co.context(self.settings, self.member, self.period)}
        after = d001.evidence(self.red(), {"local": "p"}, control=ctx2, rules=self.rules)
        self.assertEqual(before["patterns"], after["patterns"])
        self.assertEqual(before["readings"], after["readings"])
        self.assertEqual(d001.written(before)["diagnosis"], d001.written(after)["diagnosis"])


if __name__ == "__main__":
    unittest.main()
