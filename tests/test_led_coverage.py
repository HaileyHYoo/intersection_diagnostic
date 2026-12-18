"""LLM-led D001: what an answer must deal with, and one repair round (16 Dec 2026, review of 5092 at 26 Nov 20:00)."""
import json
import unittest
from types import SimpleNamespace

from diagnostics.templates import d001_led
from tests.test_patterns import approach, measure, site

FACTS = ["E1: Werribee Street [SE] volume: 523 veh/30 min against a usual 343.",
         "E2: Cycle length: 130.0 s against a usual 90.0 s (normal range 90.0-96.9): abnormal.",
         "E3: TomTom, Werribee Street [NW] (11 probe vehicles): control delay 212.3 s (usual 31.8 s)."]


def answer(data, alternatives):
    return {"what_the_data_show": data,
            "most_likely": {"category": "capacity", "confidence": "Medium",
                            "reasoning": "The queue and delay on Werribee Street [NW] point to a limited throughput [E3]."},
            "alternatives": alternatives,
            "checks": [{"action": "Check Werribee Street [NW] for a downstream queue during the period.", "facts": ["E3"]}]}


class CoverageTests(unittest.TestCase):
    def setUp(self):
        self.site = site("5092", [approach("Werribee Street", "SE", 523, 343, 328, 391.5, "ABNORMAL", "HIGH"),
                                  approach("Werribee Street", "NW", 332, 372.5, 333.5, 418, "ABNORMAL", "LOW")],
                         cycle=measure(130.0, 90.0, 90.0, 96.9, "ABNORMAL", "HIGH"))
        self.must = d001_led.coverage(self.site)

    def test_what_must_be_dealt_with(self):
        self.assertEqual(self.must, {"cycle_usual": 90.0, "rises": ["Werribee Street [SE]"], "control": []})

    def test_no_other_reading_and_no_usual_cycle_are_problems(self):
        bad = answer("The cycle was 130.0 s and the delay 212.3 s [E2] [E3].", [])
        problems = d001_led.validate(bad, FACTS, self.must)
        self.assertIn("what the data show does not give the cycle against its usual 90.0 s", problems)
        self.assertIn("no other reading although Werribee Street [SE] carried 30% or more above usual", problems)
        good = answer("The cycle was 130.0 s against a usual 90.0 s, and the delay 212.3 s [E2] [E3].",
                      [{"category": "demand", "why_less_likely": "Werribee Street [SE] rose to 523 veh/30 min, but that does not explain [NW] [E1]."}])
        self.assertEqual([p for p in d001_led.validate(good, FACTS, self.must) if "cycle" in p or "other reading" in p], [])

    def test_one_repair_round_sends_the_problems_back(self):
        sent = []
        fixed = answer("The cycle was 130.0 s against a usual 90.0 s [E2].",
                       [{"category": "demand", "why_less_likely": "Werribee Street [SE] rose [E1]."}])
        llm = SimpleNamespace(complete=lambda system, user: (sent.append(user), json.dumps(fixed))[1])
        x = {"answer": answer("The cycle was 130.0 s [E2].", []), "user": "facts", "facts": FACTS, "must": self.must,
             "code": {"most_likely": "capacity"}, "problems": ["no other reading although Werribee Street [SE] carried 30% or more above usual"]}
        y = d001_led.repair(llm, x)
        self.assertTrue(y["repaired"])
        self.assertIn("Your previous answer was rejected for: no other reading", sent[0])
        self.assertEqual([p for p in y["problems"] if "cycle" in p or "other reading" in p], [])


if __name__ == "__main__":
    unittest.main()
