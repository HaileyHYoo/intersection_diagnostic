import unittest
from datetime import date, datetime, timedelta, timezone

from diagnostics import ids, stats, timewin
from diagnostics.series import Aligner, grid_point, window_values
from diagnostics.settings import Settings, load_rules

UTC = timezone.utc
RULES = load_rules()


def utc(*args):
    return datetime(*args, tzinfo=UTC)


class PeriodTests(unittest.TestCase):
    def test_latest_period_is_latest_completed_after_latency(self):
        # 14:12 local (AEDT, UTC+11) minus 10 min latency -> 14:02 -> period 13:30-14:00
        now = utc(2026, 10, 30, 3, 12)
        p = timewin.latest_period(RULES, now)
        self.assertEqual(p.local_start.strftime("%H:%M"), "13:30")
        self.assertEqual(p.local_end.strftime("%H:%M"), "14:00")

    def test_analysis_period_is_the_latest_completed_clock_slot(self):
        # methodology: latest completed 30-minute period, slots of :00/:30 (48 a day)
        zone = timewin.zone(RULES)
        for now, slot in (("16:19", "15:30"), ("16:39", "15:30"), ("16:40", "16:00"), ("16:59", "16:00")):
            local = datetime.fromisoformat(f"2026-10-30T{now}").replace(tzinfo=zone)
            self.assertEqual(timewin.latest_period(RULES, local).slot, slot, now)

    def test_latency_can_step_back_a_period(self):
        p = timewin.latest_period(RULES, utc(2026, 10, 30, 3, 8))   # 14:08 local -> 13:58
        self.assertEqual(p.slot, "13:00")

    def test_end_labelled_quarters(self):
        p = timewin.period_ending("2026-10-30T14:00:00+11:00", RULES)
        ends = [e.astimezone(timewin.zone(RULES)).strftime("%H:%M") for e in p.interval_ends(15)]
        self.assertEqual(ends, ["13:45", "14:00"])
        five = p.interval_ends(5, 60)
        self.assertEqual(len(five), 12)
        self.assertEqual(five[0].astimezone(timewin.zone(RULES)).strftime("%H:%M"), "13:05")
        self.assertEqual(five[-1], p.end)

    def test_period_must_be_on_boundary(self):
        with self.assertRaises(ValueError):
            timewin.period_ending("2026-10-30T14:15:00+11:00", RULES)

    def test_naive_period_end_is_local(self):
        p = timewin.period_ending("2026-05-12T08:30", RULES)
        self.assertEqual(p.end, utc(2026, 5, 11, 22, 30))          # AEST, UTC+10
        self.assertEqual(p.slot, "08:00")

    def test_midnight_period_belongs_to_previous_day(self):
        p = timewin.period_ending("2026-05-13T00:00", RULES)
        self.assertEqual(p.day, date(2026, 5, 12))
        self.assertEqual(p.slot, "23:30")

    def test_reference_periods_go_back_eight_weeks_from_the_chosen_day(self):
        p = timewin.period_ending("2026-05-12T08:30", RULES)       # Tuesday in May
        used, skipped = timewin.reference_periods(p, RULES)
        days = [r.day for r in used] + [date.fromisoformat(d) for d in skipped]
        self.assertEqual(sorted(days), [date(2026, 5, 12) - timedelta(weeks=k) for k in range(8, 0, -1)])
        self.assertTrue(all(r.slot == "08:00" and r.weekday == 1 for r in used))
        self.assertTrue(all(r.day < p.day for r in used))

    def test_reference_periods_keep_local_clock_across_dst(self):
        p = timewin.period_ending("2026-04-14T08:30", RULES)       # after DST ended on 5 Apr
        used, _ = timewin.reference_periods(p, RULES)
        self.assertTrue(all(r.local_start.strftime("%H:%M") == "08:00" for r in used))
        offsets = {r.local_start.utcoffset() for r in used}
        self.assertEqual(len(offsets), 2)                          # AEDT and AEST weeks

    def test_holiday_and_dst_weeks_are_skipped_not_replaced(self):
        p = timewin.period_ending("2026-04-12T10:00", RULES)       # Sunday; 5 Apr = Easter Sunday and DST day
        used, skipped = timewin.reference_periods(p, RULES)
        self.assertIn("2026-04-05", skipped)
        self.assertEqual(len(used) + len(skipped), 8)

    def test_year_end_is_excluded(self):
        p = timewin.period_ending("2026-01-07T10:00", RULES)       # Wednesday; 31 Dec is year-end
        _, skipped = timewin.reference_periods(p, RULES)
        self.assertTrue(skipped["2025-12-31"].startswith("year-end"))


class TimeZoneTests(unittest.TestCase):
    def test_zone_comes_from_the_region_tag(self):
        self.assertEqual(timewin.tz_name(RULES), "Australia/Melbourne")
        brisbane = load_rules(overrides={"region": "AU-QLD-Brisbane1"})
        p = timewin.period_ending("2026-10-27T08:30", brisbane)          # Brisbane has no daylight saving
        self.assertEqual(p.end, utc(2026, 10, 26, 22, 30))
        with self.assertRaises(ValueError):
            timewin.tz_name(load_rules(overrides={"region": "XX-Nowhere"}))

    def test_local_input_is_queried_in_utc(self):
        from diagnostics.sources.live import LiveSource

        class Capture:
            queries = []

            def rows(self, flux):
                self.queries.append(flux)
                return []
        src = LiveSource(Settings(), influx=Capture(), graph=object())
        p = timewin.period_ending("2026-10-30T14:30", RULES)            # Melbourne local (AEDT)
        src.site_kpi(p.start, p.end)
        self.assertIn('time(v: "2026-10-30T02:59:00Z")', src.influx.queries[0])   # 03:00Z minus tolerance
        self.assertIn('time(v: "2026-10-30T03:31:01Z")', src.influx.queries[0])


class AlignmentTests(unittest.TestCase):
    def test_on_grid_snapped_and_dropped(self):
        a = Aligner({**RULES["alignment"], "off_grid": "drop"})
        points = [(utc(2026, 1, 1, 1, 15), 10), (utc(2026, 1, 1, 1, 30, 40), 11),
                  (utc(2026, 1, 1, 1, 40), 99), (utc(2026, 1, 1, 1, 45), "12")]
        series = a.align(points, 15)
        self.assertEqual(series, {utc(2026, 1, 1, 1, 15): 10, utc(2026, 1, 1, 1, 30): 11, utc(2026, 1, 1, 1, 45): 12})
        self.assertEqual(a.stats["off_grid_dropped"], 1)
        self.assertEqual(a.stats["snapped"], 1)

    def test_live_offsets_go_to_the_interval_they_fall_in(self):
        # default "ceil": PerfKpi written at :07/:22, detector counts at :03/:08 (30 Oct 2026 inspection)
        a = Aligner(RULES["alignment"])
        kpi = a.align([(utc(2026, 10, 30, 3, 7, 4), 72), (utc(2026, 10, 30, 3, 22, 5), 74)], 15)
        self.assertEqual(sorted(kpi), [utc(2026, 10, 30, 3, 15), utc(2026, 10, 30, 3, 30)])
        det = a.align([(utc(2026, 10, 30, 2, 33) + timedelta(minutes=5 * k), 3) for k in range(12)], 5)
        self.assertEqual(sorted(det), [utc(2026, 10, 30, 2, 35) + timedelta(minutes=5 * k) for k in range(12)])

    def test_start_labelled_feed_is_shifted(self):
        a = Aligner(RULES["alignment"])
        self.assertEqual(list(a.align([(utc(2026, 10, 30, 3, 15), 1)], 15, "start")), [utc(2026, 10, 30, 3, 30)])

    def test_record_is_never_moved_into_the_next_interval(self):
        # 01:10 is 5 minutes before 01:15: not snapped, dropped (does not become the 01:15 record)
        self.assertIsNone(grid_point(utc(2026, 1, 1, 1, 10), 15, 60, "drop"))
        self.assertEqual(grid_point(utc(2026, 1, 1, 1, 10), 15, 60, "ceil"), utc(2026, 1, 1, 1, 15))

    def test_duplicates_keep_latest(self):
        a = Aligner(RULES["alignment"])
        series = a.align([(utc(2026, 1, 1, 1, 14, 30), 1), (utc(2026, 1, 1, 1, 15, 20), 2)], 15)
        self.assertEqual(series[utc(2026, 1, 1, 1, 15)], 2)
        self.assertEqual(a.stats["duplicates"], 1)

    def test_missing_is_not_zero(self):
        a = Aligner(RULES["alignment"])
        series = a.align([(utc(2026, 1, 1, 1, 15), None), (utc(2026, 1, 1, 1, 30), "n/a")], 15)
        self.assertEqual(series, {})
        self.assertIsNone(window_values(series, [utc(2026, 1, 1, 1, 15), utc(2026, 1, 1, 1, 30)]))
        self.assertEqual(a.stats["invalid_values"], 2)


class IdTests(unittest.TestCase):
    def test_sites(self):
        self.assertEqual(ids.site("S4397"), "4397")
        self.assertEqual(ids.site(4397), "4397")
        self.assertEqual(ids.site_tag("4397", "S"), "S4397")
        self.assertEqual(ids.site_tag("S4397", "plain"), "4397")

    def test_links_strip_only_the_ends(self):
        self.assertEqual(ids.link("'MSMJ835J8C7"), "MSMJ835J8C7")
        self.assertEqual(ids.link(" ‘LONSQ9R9Q9XR’ "), "LONSQ9R9Q9XR")
        self.assertEqual(ids.link("'BW`82W283W5"), "BW`82W283W5")
        self.assertIsNone(ids.link("''"))


class CompareTests(unittest.TestCase):
    hist = [100, 102, 98, 101, 99, 100, 103, 97]

    def env(self, values=None):
        return stats.envelope(self.hist if values is None else values, RULES)

    def test_envelope_needs_five(self):
        self.assertIsNone(self.env([1, 2, 3, 4])["usual"])
        self.assertEqual(self.env([1, 2, 3, 4, 5])["usual"], 3)

    def test_two_sided_needs_range_and_percentage(self):
        self.assertEqual(stats.two_sided(130, self.env(), 10)["status"], stats.ABNORMAL)
        self.assertEqual(stats.two_sided(130, self.env(), 10)["direction"], "HIGH")
        self.assertEqual(stats.two_sided(105, self.env(), 10)["status"], stats.NORMAL)   # outside, < 10%
        self.assertEqual(stats.two_sided(None, self.env(), 10)["status"], stats.INSUFFICIENT)

    def test_poorer_only(self):
        e = self.env()
        self.assertEqual(stats.poorer_only(80, e, True)["status"], stats.ABNORMAL)
        self.assertEqual(stats.poorer_only(120, e, True)["status"], stats.NORMAL)       # better is not flagged
        self.assertEqual(stats.poorer_only(120, e, False)["status"], stats.ABNORMAL)

    def test_range_only_has_no_percentage(self):
        e = self.env()
        self.assertEqual(stats.range_only(96.5, e)["direction"], "LOW")
        self.assertEqual(stats.range_only(104, e)["direction"], "HIGH")
        self.assertEqual(stats.range_only(100, e)["status"], stats.NORMAL)


class SettingsTests(unittest.TestCase):
    def test_baseline_version_changes_with_rules(self):
        a = Settings()
        b = Settings(rules=load_rules(overrides={"history": {"weeks": 6}}))
        self.assertNotEqual(a.baseline_version, b.baseline_version)
        c = Settings(rules=load_rules(overrides={"q2": {"min_vehicles": 20}}))
        self.assertEqual(a.baseline_version, c.baseline_version)


if __name__ == "__main__":
    unittest.main()


class SwitchTests(unittest.TestCase):
    """School holidays, lookback backfill and the count noise floor: off by default (13 Nov 2026)."""

    def test_defaults_keep_the_methodology_and_the_baseline_version(self):
        self.assertEqual(RULES["history"]["school_holidays"], "include")
        self.assertFalse(RULES["history"]["extend_beyond_weeks"])
        self.assertEqual(RULES["q1"]["min_count_noise_sd"], 0)
        self.assertEqual(Settings().baseline_version, "v1.1-f6389e86dc")
        on = Settings(rules=load_rules(overrides={"history": {"school_holidays": "match"}}))
        self.assertNotEqual(on.baseline_version, Settings().baseline_version)

    def test_school_holiday_days_are_matched(self):
        from diagnostics.vic_calendar import school_day_class
        self.assertEqual(school_day_class(date(2026, 9, 22)), "school holidays")
        self.assertEqual(school_day_class(date(2026, 11, 10)), "term")
        self.assertIsNone(school_day_class(date(2026, 11, 8)))                      # Sunday
        self.assertEqual(school_day_class(date(2027, 2, 9)), "term")                 # 2027 added (8 Dec 2026)
        self.assertEqual(school_day_class(date(2027, 1, 12)), "school holidays")
        rules = load_rules(overrides={"history": {"school_holidays": "match"}})
        p = timewin.period_at(date(2026, 11, 10), "08:00", rules)                  # term Tuesday
        used, skipped = timewin.reference_periods(p, rules)
        self.assertNotIn(date(2026, 9, 22), [u.day for u in used])
        self.assertIn("2026-09-29", skipped)
        self.assertIn("school holidays", skipped["2026-09-22"])
        self.assertIn("term days only", timewin.reference_span(p, rules))
        # the same day without the switch keeps the holiday weeks
        self.assertIn(date(2026, 9, 22), [u.day for u in timewin.reference_periods(p, RULES)[0]])

    def test_lookback_replaces_left_out_weeks(self):
        rules = load_rules(overrides={"history": {"school_holidays": "match", "extend_beyond_weeks": True}})
        p = timewin.period_at(date(2026, 11, 10), "08:00", rules)
        used, _ = timewin.reference_periods(p, rules)
        self.assertEqual(len(used), 8)                                             # 3 left out, 3 earlier weeks
        self.assertEqual(used[-1].day, date(2026, 8, 25))
        cands, _ = timewin.reference_periods(p, rules, candidates=True)
        self.assertGreater(len(cands), 8)
        self.assertLessEqual((p.day - cands[-1].day).days, 7 * rules["history"]["max_lookback_weeks"])

    def test_backfill_baseline_keeps_every_candidate_week(self):
        from diagnostics.baseline import BaselineBuilder, site_window

        class Builder(BaselineBuilder):
            def __init__(self, rules):
                self.rules, self.version = rules, "t"

            def slot_values(self, periods):
                # weeks 2 and 3 have no data; every other week has volume 100 + its week number
                out = {}
                for k, q in enumerate(periods, 1):
                    out[q.key] = {"volume": {} if k in (2, 3) else {"L": 100.0 + k}, "kpi": {}, "green": {}}
                return out

        off = timewin.period_at(date(2026, 11, 10), "08:00", RULES)
        b = Builder(RULES).build(off)
        self.assertEqual(b["volume"]["L"]["n"], 5)              # 7 calendar weeks, 2 without data, not replaced
        self.assertNotIn("by_week", b)
        rules = load_rules(overrides={"history": {"extend_beyond_weeks": True}})
        b = Builder(rules).build(off)
        self.assertEqual(len(b["reference_periods"]), 8)        # the first 8 usable weeks
        self.assertEqual(b["volume"]["L"]["n"], 6)
        self.assertEqual(len(b["by_week"]["volume"]["L"]), 9)    # every candidate week with a value is kept
        vol, _, _, info = site_window(b, "S", ["L"], rules)
        self.assertEqual((vol["L"]["n"], info["weeks"], info["extended_for"]), (6, 8, []))   # 6 >= 5: no extension

    def test_count_noise_floor(self):
        env = {"n": 7, "usual": 9.0, "p_low": 6.0, "p_high": 11.0}
        self.assertEqual(stats.two_sided(13.0, env, 10)["status"], stats.ABNORMAL)            # as written
        self.assertEqual(stats.two_sided(13.0, env, 10, noise_sd=2)["status"], stats.NORMAL)  # 4 < 2 x 3
        self.assertEqual(stats.two_sided(16.0, env, 10, noise_sd=2)["status"], stats.ABNORMAL)
        big = {"n": 7, "usual": 900.0, "p_low": 850.0, "p_high": 950.0}
        self.assertEqual(stats.two_sided(1000.0, big, 10, noise_sd=2)["status"], stats.ABNORMAL)


class SiteWindowTests(unittest.TestCase):
    def test_one_window_for_all_the_measures_of_a_site(self):
        """Decision of 18 Nov 2026: when one measure of a site has fewer than 5 values, the site's window is extended
        to earlier weeks for all its measures together (not measure by measure)."""
        from diagnostics.baseline import BaselineBuilder, site_window, window_note
        from diagnostics.settings import switch_overrides

        class Builder(BaselineBuilder):
            def __init__(self, rules):
                self.rules, self.version = rules, "t"

            def slot_values(self, periods):
                out = {}
                for k, q in enumerate(periods, 1):          # 9 term candidates, most recent first
                    out[q.key] = {"volume": {} if k in (3, 7) else {"L": 100.0 + k},
                                  "kpi": {"S": {"cycle_length": 90.0 + k}} if k in (1, 2, 3, 4, 9) else {},
                                  "green": {}}
                return out

        rules = load_rules(overrides=switch_overrides("all"))
        b = Builder(rules).build(timewin.period_at(date(2026, 11, 10), "08:00", rules))
        vol, kpi, _, info = site_window(b, "S", ["L"], rules)
        # cycle length has 4 values in the first 8 weeks: the window goes to the 9th week for every measure
        self.assertEqual((info["weeks"], info["extended_for"]), (9, ["kpi cycle_length"]))
        self.assertEqual(kpi["cycle_length"]["n"], 5)
        self.assertEqual(vol["L"]["n"], 7)                      # volume uses the same 9 weeks (7 with data)
        self.assertIn("extended from 8 weeks because these measures had fewer than the minimum: kpi cycle_length",
                      window_note(info))

    def test_a_measure_that_cannot_reach_the_minimum_does_not_extend_the_window(self):
        from diagnostics.baseline import site_window
        cands = [{"key": f"k{i}", "day": f"2026-10-{30 - i:02d}"} for i in range(12)]
        b = {"candidates": cands, "calendar_weeks": 8, "volume": {}, "kpi": {}, "green": {},
             "by_week": {"volume": {"L": {f"k{i}": 10.0 for i in range(8)}},
                         "kpi": {"S": {"cycle_length": {"k0": 1.0, "k1": 1.0}}}, "green": {}}}
        _, kpi, _, info = site_window(b, "S", ["L"], load_rules())
        self.assertEqual((info["weeks"], kpi["cycle_length"]["usual"]), (8, None))

    def test_window_method_reuses_the_cached_raw_values(self):
        from diagnostics.settings import switch_overrides
        s = Settings(rules=load_rules(overrides=switch_overrides("all")))
        self.assertNotEqual(s.baseline_version, s.slot_version)
        self.assertEqual(Settings().baseline_version, Settings().slot_version)
