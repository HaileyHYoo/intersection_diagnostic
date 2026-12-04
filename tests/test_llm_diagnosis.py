"""Experiment: the LLM diagnoses a Red site from numbered facts and the code verifies it (2 Dec 2026)."""
import json
import re
import tempfile
import unittest

from diagnostics.local import llm_diagnosis as lld
from diagnostics.local import report_audit
from diagnostics.local.fake import FakeSource
from diagnostics.service import DiagnosticsService
from diagnostics.settings import Settings
from diagnostics.store import SQLiteStore

END = "2026-10-27T08:30"


def red_report():
    st = Settings()
    svc = DiagnosticsService(FakeSource(st.rules, st.schema, END + ":00+11:00", n_sites=20), st, SQLiteStore(":memory:"))
    run = svc.screen(END)["run_id"]
    site = next(s for s in svc.store.get_run(run)["payload"]["sites"] if s["category"] == "red")
    return svc, run, site, svc.diagnose(run, site["site"])


class StubLLM:
    model = "stub"

    def __init__(self, make):
        self.make = make

    def complete(self, system, user):
        return json.dumps(self.make(json.loads(user)))


def good(user):
    """Cites the first volume fact and copies its numbers."""
    fact = next(f for f in user["facts"] if " volume: " in f and "outside its normal range" in f)
    k = fact.split(":")[0]
    nums = re.findall(r"\d+(?:\.\d+)?", fact.split(": ", 1)[1])[:2]
    return {"what_the_data_show": f"Volume was {nums[0]} veh/30 min against a usual {nums[1]} [{k}].",
            "most_likely": {"category": user["code_assessment"]["most_likely"], "summary": "Demand rose on one approach",
                            "confidence": "Medium", "reasoning": f"The volume rose well above its usual value [{k}]."},
            "alternatives": [{"category": "event", "why_less_likely": f"Only one approach changed [{k}]."}],
            "checks": [{"action": "Verify the phase calls on the approach in SCATS History.", "facts": [k]}],
            "agrees_with_code": True, "difference": ""}


class LLMDiagnosisTests(unittest.TestCase):
    def setUp(self):
        self.svc, self.run, self.site, self.r = red_report()

    def test_facts_are_numbered_from_the_saved_report(self):
        numbered, code = lld.facts(self.site, self.r)
        self.assertTrue(numbered[0].startswith("E1: "))
        self.assertTrue(any(" volume: " in f for f in numbered))
        self.assertEqual(code["most_likely"], self.r["templates"]["D001"]["evidence"]["readings"][0]["key"])

    def test_a_cited_answer_with_copied_numbers_passes(self):
        x = lld.diagnose(StubLLM(good), self.site, self.r)
        self.assertEqual(x["problems"], [])
        self.assertTrue(x["agrees"])

    def test_bad_answers_are_caught(self):
        def bad(user):
            a = good(user)
            a["most_likely"]["reasoning"] = "The higher volume was caused by an event. It reached 999 vehicles [E999]."
            a["checks"] = [{"action": "Set the green to 40 s.", "facts": []}] * 4
            return a
        problems = " | ".join(lld.diagnose(StubLLM(bad), self.site, self.r)["problems"])
        for expected in ("cites facts that do not exist: E999", "numbers not in the evidence",
                         "states a cause", "4 checks", "allowed verb"):
            self.assertIn(expected, problems)

    def test_a_reasoning_without_any_citation_fails(self):
        def bare(user):
            a = good(user)
            a["most_likely"]["reasoning"] = "The approach is busier than usual."
            return a
        self.assertIn("reasoning cites no fact", lld.diagnose(StubLLM(bare), self.site, self.r)["problems"])

    def test_audit_writes_the_side_by_side_pages(self):
        self.svc.llm = StubLLM(good)
        with tempfile.TemporaryDirectory() as d:
            batch = report_audit.run(self.svc, [("AM", END)], d, amber_speed=False, progress=lambda *_: None,
                                     llm_diagnosis=True)
            page = (batch / "am" / "llm_diagnosis.md").read_text(encoding="utf-8")
            self.assertIn("### A. Current report", page)
            self.assertIn("### B. LLM diagnosis (passed the checks)", page)
            self.assertIn("LLM diagnosis experiment", (batch / "summary.md").read_text(encoding="utf-8"))
            self.assertIn("llm_diagnosis.html", (batch / "index.html").read_text(encoding="utf-8"))


class LedReportTests(unittest.TestCase):
    """4 Dec 2026: the report's diagnosis is the LLM's own, verified by code, at the length of the code report."""

    def test_the_verified_llm_diagnosis_is_the_report(self):
        svc, run, site, _ = red_report()
        svc.llm = StubLLM(lambda user: {**good(user), "most_likely": {**good(user)["most_likely"], "confidence": "High"}}
                          if "facts" in user else {})
        r = svc.diagnose(run, site["site"], reuse=False)
        d1 = r["templates"]["D001"]
        self.assertEqual(d1["generated_by"], "llm-led:stub")
        text = d1["answer"]["diagnosis"]
        self.assertTrue(text.startswith("What the data show: Volume was "))
        self.assertIn("\nMost likely reading (evidence: Strong): ", text)
        self.assertNotIn("[E", text)                                  # citations are kept in the record, not shown
        self.assertEqual(d1["answer"]["suggested_checks"], ["Verify the phase calls on the approach in SCATS History."])

    def test_a_long_answer_falls_back_to_the_code_reading(self):
        svc, run, site, _ = red_report()

        def long(user):
            if "facts" not in user:
                return {}
            a = good(user)
            a["most_likely"]["reasoning"] = " ".join(["The volume rose well above its usual value [E2]."] * 6)
            return a
        svc.llm = StubLLM(long)
        d1 = svc.diagnose(run, site["site"], reuse=False)["templates"]["D001"]
        self.assertEqual(d1["generated_by"], "code")
        self.assertIn("reasoning too long", d1["led_rejected"])


class OnlyTests(unittest.TestCase):
    def test_only_chosen_sites_in_every_period(self):
        svc, run, site, _ = red_report()
        svc.llm = None
        other = next(s["site"] for s in svc.store.get_run(run)["payload"]["sites"] if s["category"] == "normal")
        with tempfile.TemporaryDirectory() as d:
            batch = report_audit.run(svc, [("AM", END)], d, amber_speed=False, progress=lambda *_: None,
                                     only=[site["site"], other])
            page = (batch / "by_site.md").read_text(encoding="utf-8")
            self.assertIn(f"## SCATS {site['site']} - Red in 1 of 1 periods", page)
            self.assertIn(f"## SCATS {other} - Red in 0 of 1 periods", page)
            red = (batch / "am" / "red.md").read_text(encoding="utf-8")
            self.assertEqual(red.count("(SCATS "), 1)
            # one file to send on its own (4 Dec 2026): written by the audit, no link to another file
            one = (batch / "report_bundle.html").read_text(encoding="utf-8")
            self.assertIn(f"SCATS {site['site']} - Red in 1 of 1 periods", one)
            self.assertIn("class=site", one)
            self.assertNotIn("href='am/red.html'", one)
            self.assertNotRegex(one, r"<(script|link)[^>]+src=")


if __name__ == "__main__":
    unittest.main()
