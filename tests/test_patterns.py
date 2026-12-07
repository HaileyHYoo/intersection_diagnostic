"""Relations between measures in the Red diagnosis (patterns.py), from cases of the review of 307 Red reports
(24-29 Nov 2026, reviewed 3 Dec 2026). Values copied from the audit; the sites are reduced to what each case needs."""
import unittest

from diagnostics import patterns as pt
from diagnostics.templates import d001


def approach(street, bound, now, usual, lo, hi, status="NORMAL", direction=None, link=None):
    return {"link": link or f"{street[:4].upper()}{bound}", "street": street, "bound": bound, "status": status,
            "direction": direction, "current": now, "usual": usual, "p_low": lo, "p_high": hi, "n_history": 7,
            "pct_difference": round(100 * (now - usual) / usual, 2)}


def measure(now, usual, lo, hi, status="NORMAL", direction=None):
    return {"status": status, "direction": direction, "current": now, "usual": usual, "p_low": lo, "p_high": hi,
            "n_history": 5, "pct_difference": round(100 * (now - usual) / usual, 2)}


def site(no, volumes, green=(), cycle=None, stability=None):
    abnormal = [a for a in volumes if a["status"] == "ABNORMAL"]
    return {"site": no, "name": f"site {no}", "label": "Red - Needs Attention",
            "q1": {"status": "ABNORMAL" if abnormal else "NORMAL", "approaches": volumes, "not_evaluated": []},
            "q2": {},
            "q3": {"status": "ABNORMAL", "abnormal_count": 2, "components": {
                "cycle_length": cycle or measure(100.0, 100.0, 98.0, 102.0),
                "cycle_stability": stability or measure(80.0, 90.0, 88.0, 95.0, "ABNORMAL", "POORER"),
                "phase_service": {"status": "ABNORMAL" if green else "NORMAL", "approaches": list(green)}}}}


def control(no, ds, ds_u, records, at100=0, below=0, above=0, cl=100.0, rl=100.0, cl_u=100.0, single=True):
    return {"region": "R", "subsystem": 1, "single_site": single, "others": [], "members": [no],
            "status": {"now": {"ds_mean": ds, "ds_median": ds, "records": records, "ds_at_least_100": at100,
                               "cl_below_rl": below, "cl_above_rl": above, "cl_with_rl": 0, "cl_mean": cl,
                               "rl_mean": rl, "cl_min": cl, "cl_max": cl, "cl_sd": 0.0, "critical_site": no},
                       "usual": {"ds_mean": ds_u, "ds_median": ds_u, "cl_mean": cl_u, "cl_sd": 0.0}}}


def road(rows):
    """rows: {label: (queue, usual queue, speed, usual speed)}"""
    tt = {"approaches": [{"approach": k, "on_site": True, "link": "x", "queue_adequate": q is not None,
                          "queue_mean_m": q, "control_delay_s": None, "usual": {"queue_mean_m": qu}}
                         for k, (q, qu, _, _) in rows.items()]}
    ls = {"approaches": [{"approach": k, "speed_kmh": s, "reference_kmh": su} for k, (_, _, s, su) in rows.items()
                         if s is not None]}
    return {"tomtom": tt, "link_speed": ls}


def keys(ev):
    return [p["key"] for p in ev["patterns"]]


class PatternTests(unittest.TestCase):
    def test_4449_queue_doubled_where_volume_was_usual(self):
        """Albert / Simpson Street, Tue 24 Nov 08:00: the Red was on Albert Street [E]; the problem was on [W]."""
        s = site("4449", [approach("Albert Street", "W", 344, 359, 348, 375.2),
                          approach("Albert Street", "E", 117, 78, 68.2, 84.4, "ABNORMAL", "HIGH")])
        ev = d001.evidence(s, {"local": "p"}, road=road({"Albert Street [W]": (112.0, 62.0, 13.7, 19.3)}))
        p = ev["patterns"][0]
        self.assertEqual((p["key"], p["reading"], p["approach"]), ("road_worse_without_demand", "capacity",
                                                                    "Albert Street [W]"))
        self.assertIn("Albert Street [W] carried no more vehicles than usual (344 against 359 veh/30 min) while its "
                      "TomTom mean queue was 112 m against a usual 62 m and its link speed 13.7 km/h against a usual "
                      "19.3 km/h", p["fact"])
        w = d001.written(ev)
        self.assertIn("throughput was limited by something other than demand", w["diagnosis"].split("\n")[0])
        self.assertTrue(w["suggested_checks"][0].startswith("Check Albert Street [W] for the period: whether its queue "
                                                            "reached back from the downstream junction"))
        self.assertEqual(d001.kept_points(w, ev), [])

    def test_4881_saturated_with_lower_volumes_is_a_capacity_limit_not_demand(self):
        """City Road / Power Street: DS 127 (usual 114), cycle below required in 15 of 15 records, volumes lower."""
        s = site("4881", [approach("City Road", "SW", 646, 757, 712, 813, "ABNORMAL", "LOW"),
                          approach("Power Street", "NW", 408, 471, 443, 522, "ABNORMAL", "LOW")])
        ev = d001.evidence(s, {"local": "p"}, control=control("4881", 127, 114, 15, at100=15, below=15, cl=120.6,
                                                               rl=136.9, cl_u=120.0))
        self.assertEqual(keys(ev), ["saturated_below_required"])
        self.assertTrue(ev["demand_not_rising"])
        self.assertEqual(ev["readings"][0]["key"], "capacity")
        self.assertNotIn("demand", [r["key"] for r in ev["readings"][:1]])

    def test_314_fewer_counts_with_more_saturation_is_read_as_data(self):
        s = site("314", [approach("Springvale Road", "N", 206, 390, 364, 432, "ABNORMAL", "LOW"),
                         approach("Reynolds Road", "E", 677, 658, 599, 686)],
                 cycle=measure(83.0, 73.0, 60.0, 76.0, "ABNORMAL", "HIGH"))
        ev = d001.evidence(s, {"local": "p"}, control=control("314", 92, 77, 24, cl=78, rl=78, cl_u=70),
                           road=road({"Springvale Road [N]": (None, None, 46.2, 51.2)}))
        self.assertEqual(keys(ev), ["counts_vs_saturation"])
        self.assertEqual(ev["readings"][0]["key"], "data")
        self.assertTrue(d001.written(ev)["suggested_checks"][0].startswith("Verify the detectors of Springvale Road [N]"))

    def test_2958_cycle_halved_with_saturation_unchanged(self):
        s = site("2958", [approach("Huntingdale Road", "S", 234, 271, 243, 300, "ABNORMAL", "LOW")],
                 cycle=measure(56.5, 114.1, 84.0, 130.0, "ABNORMAL", "LOW"))
        ev = d001.evidence(s, {"local": "p"}, control=control("2958", 38, 38, 33, cl=58, rl=58, cl_u=116))
        self.assertEqual(keys(ev), ["cycle_without_demand"])
        self.assertIn("The cycle was 56.5 s against a usual 114.1 s while the degree of saturation did not change "
                      "(mean 38 against a usual 38): the cycle change did not come from demand.", ev["patterns"][0]["fact"])
        self.assertEqual(ev["readings"][0]["key"], "plan")

    def test_4626_cycle_held_below_required(self):
        s = site("4626", [approach("Park Road", "E", 232, 275, 247, 304, "ABNORMAL", "LOW")],
                 cycle=measure(92.0, 140.0, 125.0, 145.0, "ABNORMAL", "LOW"))
        ev = d001.evidence(s, {"local": "p"}, control=control("4626", 98, 82, 23, at100=11, below=18, cl=78.4, rl=87.3,
                                                               cl_u=140.0, single=False))
        self.assertEqual(keys(ev), ["cycle_held_below_required"])

    def test_a_volume_rise_with_its_queue_is_adaptation_and_fires_nothing(self):
        s = site("3110", [approach("Brunswick Road", "W", 342, 300, 292, 325, "ABNORMAL", "HIGH"),
                          approach("Brunswick Road", "E", 593, 610, 590, 629)])
        ev = d001.evidence(s, {"local": "p"}, road=road({"Brunswick Road [W]": (60.0, 50.0, 26.0, 25.0)}))
        self.assertEqual(ev["patterns"], [])
        self.assertFalse(ev["demand_not_rising"])

    def test_switched_off(self):
        s = site("4449", [approach("Albert Street", "W", 344, 359, 348, 375.2)])
        ev = d001.evidence(s, {"local": "p"}, road=road({"Albert Street [W]": (112.0, 62.0, 13.7, 19.3)}),
                           rules={"patterns": {"enabled": False}})
        self.assertEqual(ev["patterns"], [])


class OppositeSentenceTests(unittest.TestCase):
    def test_sentence_follows_the_directions(self):
        """Review of 3 Dec 2026: "Less green ... while its volume is higher" was printed where the volume was lower and
        the green higher (12 of 56 reports, e.g. City Road [SW] at 4881)."""
        green = [approach("City Road", "SW", 78.2, 70.0, 70.5, 77.5, "ABNORMAL", "HIGH")]
        s = site("4881", [approach("City Road", "SW", 646, 757, 712, 813, "ABNORMAL", "LOW")], green)
        shown = d001.findings(d001.evidence(s, {"local": "p"}))[0]
        self.assertIn("More green to City Road [SW] while its volume is lower is the opposite of a demand response for "
                      "that approach.", shown)
        self.assertNotIn("Less green to City Road [SW]", shown)


class UsualFactsTests(unittest.TestCase):
    def test_what_did_not_change_is_said(self):
        s = site("4449", [approach("Albert Street", "W", 344, 359, 348, 375.2),
                          approach("Albert Street", "E", 117, 78, 68.2, 84.4, "ABNORMAL", "HIGH")],
                 cycle=measure(160.1, 159.8, 159.2, 160.5))
        ev = d001.evidence(s, {"local": "p"}, control=control("4449", 82, 77, 22, cl=159.7, rl=147.9, cl_u=160.2))
        self.assertEqual(ev["usual_facts"], ["cycle length (160.1 s against 159.8 s, normal range 159.2-160.5 s)",
                                             "the degree of saturation (mean 82 against 77)"])
        labels = d001.d001_labels(ev["readings"][0]["strength"])
        first = d001.kept_sentences(d001.written(ev)["diagnosis"], ev, labels).split("\n")[0]
        self.assertTrue(first.endswith("Within usual: cycle length (160.1 s against 159.8 s, normal range 159.2-160.5 "
                                       "s) and the degree of saturation (mean 82 against 77)."))      # kept by the code, last


class PhaseNotRunTests(unittest.TestCase):
    def test_a_usual_phase_that_did_not_run(self):
        """1741 Dunnings / Hacketts Road, 24 Nov midday: phase C usually runs and took no share of the cycle (the LLM
        saw it in three periods; the code did not say it)."""
        s = site("1741", [approach("Hacketts Road", "N", 108, 64, 55, 71, "ABNORMAL", "HIGH")])
        ev = {"control": None, "quarter_view": {"phases": {}},
              "phase_shares": [{"phases": "A", "current": 79.2, "usual": 48.6, "serves": ["Dunnings Road [W]"]},
                               {"phases": "B", "current": 20.8, "usual": 31.0, "serves": ["Hacketts Road [N]"]},
                               {"phases": "C", "current": 0.0, "usual": 20.4, "serves": ["Hacketts Road [N]"]}]}
        p = [x for x in pt.find(s, ev) if x["key"] == "phase_not_run"]
        self.assertEqual(p[0]["fact"], "Phase C, serving Hacketts Road [N], took 0.0% of the cycle against a usual "
                                       "20.4%: the phase did not run (skipped or not called).")


class SmallChangeTests(unittest.TestCase):
    """SCATS 944 Centre / Lower Dandenong Road, Tue 24 Nov 17:00 (review of the PM peak, 3 Dec 2026): every finding
    below its practical size and every link speed usual, yet 'Unusual demand' and three generic checks."""

    def ev(self):
        s = site("944", [approach("Centre Dandenong Road", "S", 198, 170, 152, 181.8, "ABNORMAL", "HIGH"),
                         approach("Lower Dandenong Road", "W", 820, 761, 654.8, 815.4),
                         approach("Lower Dandenong Road", "E", 860, 759, 755.6, 858.0, "ABNORMAL", "HIGH")],
                 [approach("Lower Dandenong Road", "E", 72.7, 76.2, 73.9, 78.9, "ABNORMAL", "LOW")],
                 cycle=measure(128.5, 130.0, 130.0, 130.0), stability=measure(92.1, 100.0, 100.0, 100.0, "ABNORMAL", "POORER"))
        speeds = {"Centre Dandenong Road [S]": (None, None, 42.1, 42.9), "Lower Dandenong Road [W]": (None, None, 34.2, 36.3),
                  "Lower Dandenong Road [E]": (None, None, 56.3, 57.3)}
        return d001.evidence(s, {"local": "p"}, road=road(speeds))

    def test_small_changes_are_said_and_monitored(self):
        ev = self.ev()
        self.assertEqual(ev["small_findings"], ["Centre Dandenong Road [S] +28 veh/30 min (+16%)",
                                                "Lower Dandenong Road [E] +101 veh/30 min (+13%)",
                                                "green to Lower Dandenong Road [E] -3.5 percentage points",
                                                "Cycle Stability -7.9 points"])
        self.assertEqual(ev["road_unaffected"], "the link speed on every approach with one (3) was within 10% of usual "
                                                "or faster")
        self.assertTrue(all(r["strength"] == "Weak" for r in ev["readings"]))
        self.assertEqual(d001.opposite_approaches(ev), [])            # -3.5 pp is too small to oppose its demand
        w = d001.written(ev)
        self.assertEqual(len(w["suggested_checks"]), 1)
        self.assertTrue(w["suggested_checks"][0].startswith("No signal action is indicated by these data: monitor"))
        first = d001.kept_sentences(w["diagnosis"], ev, d001.d001_labels("Weak")).split("\n")[0]
        self.assertTrue(first.startswith("What the data show: The changes are small (Centre Dandenong Road [S] +28 "
                                         "veh/30 min (+16%); "))
        self.assertIn("and road users were not worse off.", first)
        self.assertIn("Within usual: road users (the link speed on every approach with one (3) was within 10% of usual "
                      "or faster).", first)                         # the cycle is outside its zero-width range: not usual



if __name__ == "__main__":
    unittest.main()


class GreenFailureTests(unittest.TestCase):
    """Vehicles not cleared in one green: TomTom's share stopping more than once (7 Dec 2026; 4881 City Road [NE],
    AM peak of 24 Nov 2026: 77% of probe vehicles stopped more than once, delay 94.7 s at a 120 s cycle)."""

    def ev(self, ms, usual, vehicles=40, volume=(646, 640, 600, 700, "NORMAL", None)):
        s = site("4881", [approach("City Road", "NE", *volume)], cycle=measure(119.6, 120.0, 118.0, 122.0))
        tt = {"approaches": [{"approach": "City Road [NE]", "on_site": True, "link": "x", "adequate": True,
                              "multi_stop_rate": ms, "vehicles": vehicles, "control_delay_s": 94.7,
                              "queue_adequate": False, "usual": {"multi_stop_rate": usual, "control_delay_s": 40.0}}]}
        return d001.evidence(s, {"local": "p"}, road={"tomtom": tt, "link_speed": None})

    def test_fires_on_capacity_when_volume_did_not_rise(self):
        ev = self.ev(0.769, 0.2)
        p = [x for x in ev["patterns"] if x["key"] == "green_failure"][0]
        self.assertEqual(p["reading"], "capacity")
        self.assertEqual(p["fact"], "On City Road [NE], 77% of 40 TomTom probe vehicles stopped more than once (usual "
                                    "20%), with a mean control delay of 94.7 s (usual 40.0 s) against a cycle of 119.6 s; it carried "
                                    "no more vehicles than usual (646 against 640 veh/30 min): vehicles were not "
                                    "cleared in one green.")
        self.assertEqual(ev["readings"][0]["key"], "capacity")

    def test_reads_demand_when_volume_rose(self):
        ev = self.ev(0.5, None, volume=(900, 640, 600, 700, "ABNORMAL", "HIGH"))
        p = [x for x in ev["patterns"] if x["key"] == "green_failure"][0]
        self.assertEqual(p["reading"], "demand")
        self.assertIn("(usual not known)", p["fact"])

    def test_five_vehicles_are_enough_when_the_delay_rose(self):
        """3065 Chifley Drive [N], midday of 24 Nov 2026: 3 of 5 vehicles, delay 67.3 s against a usual 20.8 s."""
        self.assertIn("green_failure", keys(self.ev(0.6, 0.0, vehicles=5)))          # delay 94.7 against 40.0
        ev = self.ev(0.6, 0.0, vehicles=5)
        self.assertIn("(usual 40.0 s)", ev["patterns"][0]["fact"])

    def test_a_mean_delay_longer_than_the_cycle_is_enough(self):
        """green-failure-scan, 8 Dec 2026: delay 125 s at a 119.6 s cycle, multi-stop share as usual."""
        s = site("4881", [approach("City Road", "NE", 646, 640, 600, 700)], cycle=measure(119.6, 120.0, 118.0, 122.0))
        tt = {"approaches": [{"approach": "City Road [NE]", "on_site": True, "link": "x", "adequate": True,
                              "multi_stop_rate": 0.1, "vehicles": 6, "control_delay_s": 125.0, "queue_adequate": False,
                              "usual": {"multi_stop_rate": 0.1, "control_delay_s": 110.0}}]}
        ev = d001.evidence(s, {"local": "p"}, road={"tomtom": tt, "link_speed": None})
        p = [x for x in ev["patterns"] if x["key"] == "green_failure"][0]
        self.assertIn("mean control delay of 125.0 s (usual 110.0 s) longer than a cycle of 119.6 s", p["fact"])

    def test_not_on_few_vehicles_or_a_usual_state(self):
        self.assertNotIn("green_failure", keys(self.ev(0.667, None, vehicles=3)))
        self.assertNotIn("green_failure", keys(self.ev(0.35, 0.3)))
        self.assertNotIn("green_failure", keys(self.ev(0.1, None)))
