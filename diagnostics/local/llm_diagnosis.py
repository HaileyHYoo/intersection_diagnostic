"""Experiment (2 Dec 2026): the LLM diagnoses a Red site itself, and the code verifies it.

The production diagnosis is written by code (readings.py ranks the readings) and only worded by the LLM. Here the LLM
gets every fact of the same click, numbered E1, E2 ..., decides the most likely explanation, the alternatives and the
checks itself, and cites the facts behind every claim. The code's own assessment is given as a second opinion that the
LLM may disagree with. The code then checks the answer, without judging the diagnosis:

- the JSON has the requested parts; the category is one of the catalogue's or "other";
- every cited fact exists, and the reasoning cites at least one fact per sentence;
- every number is a number of the facts (as in llm.check);
- no certain cause ("caused", "due to", "because of", "proves"; negated forms allowed) and no forbidden wording;
- at most 3 checks, each starting with an allowed verb and without timing values to set.

Used by `python main.py audit-reports --llm-diagnosis`, beside the production report of the same site. Reads nothing
new: the facts come from the evidence of the saved report (D001, D002, link speed) and the screening record.
"""
from __future__ import annotations

import json
import re

from .. import llm as llm_mod
from ..templates import readings as rd
from ..templates import d001_led as led

CATEGORIES = {**{k: v for k, v in rd.CATALOGUE.items()}, "other": "another explanation (stated)"}
VERBS = ("verify", "check", "review", "confirm", "compare", "investigate", "monitor", "inspect")
CITE = re.compile(r"\[E(\d+)\]")
CAUSAL = re.compile(r"\b(caused|causes|because of|due to|proves?|proven)\b", re.I)

SYSTEM = """You are a senior SCATS traffic-signal engineer. Deterministic screening flagged one intersection Red: its
traffic and its signal operation both differ from the site's own history for this weekday and time. Diagnose it.

Use only the numbered facts. Decide yourself which explanation is most consistent with them; the code's assessment is
a second opinion that you may disagree with (say why in one sentence). Explanation categories (pick the key):
- demand: SCATS adapting cycle and phase service to higher or lower demand
- other_phases: a local controller response (phase extensions, skips or pedestrian calls) within the plan
- plan: a subsystem decision (cycle, plan or coordination) for the whole subsystem
- event: unusual demand (incident, event or diversion) that the signal data do not explain
- data: a data or mapping issue (detector counts, link or phase assignment, reference data)
- capacity: a capacity limit (a queue from downstream, works, an incident or a cycle at its maximum)
- other: anything else, named in the summary

Rules:
- Cite the facts behind every claim as [E3], at the end of each sentence.
- Copy numbers from the facts; do not compute new ones.
- A value outside its normal range is unusual, not a fault. Never state a cause as certain: no "caused", "because
  of", "due to", "proves"; write "is consistent with", "suggests", "points to".
- Facts starting "Relation:" relate two measures (e.g. a queue that doubled on an approach whose volume did not
  rise): they separate a real problem from SCATS adapting to demand, so weigh them first. Facts starting "Within
  usual:" say what did not change; use them. Read "demand" only when some approach carried more vehicles than usual.
- Weigh the evidence: quarter-hour timing, which approaches gained or lost green, the subsystem's saturation and
  cycle, the history at this time, TomTom delay and queue against their usual values, and data caveats.
- Checks: at most 3, the most useful first, each starting with Verify, Check, Review, Confirm, Compare, Investigate
  or Monitor, naming the approach, phases or time; never prescribe timing values.
- Name approaches exactly as in the facts. Plain English; no field names or codes.

Return JSON only:
{"what_the_data_show": "at most 3 sentences with citations",
 "most_likely": {"category": "<key>", "summary": "at most 15 words", "confidence": "High|Medium|Low",
                 "reasoning": "at most 3 sentences with citations"},
 "alternatives": [{"category": "<key>", "why_less_likely": "one sentence of at most 20 words with citations"}],
 "checks": [{"action": "...", "facts": ["E3"]}],
 "agrees_with_code": true,
 "difference": "one sentence when you disagree with the code's assessment, else empty"}"""


def facts(site: dict, r: dict) -> tuple[list[str], dict]:
    """(numbered facts, the code's assessment) from the saved report (production: templates.d001_led.facts)."""
    t = r.get("templates") or {}
    return led.facts(site, (t.get("D001") or {}).get("evidence") or {}, (t.get("D002") or {}).get("evidence") or {},
                     r.get("link_speed"))


def validate(answer, numbered):
    return led.validate(answer, numbered)


def diagnose(llm, site: dict, r: dict) -> dict:
    """The production LLM-led diagnosis (templates.d001_led) of a saved report, for the side-by-side pages."""
    t = r.get("templates") or {}
    return led.diagnose(llm, site, (t.get("D001") or {}).get("evidence") or {}, (t.get("D002") or {}).get("evidence") or {},
                        r.get("link_speed"))


def markdown(site: dict, r: dict, x: dict) -> list[str]:
    """Side by side: the production report's diagnosis and checks, then the LLM's diagnosis and the facts it cited."""
    a1 = (((r.get("templates") or {}).get("D001") or {}).get("answer")) or {}
    lines = [f"## {site.get('name') or ''} (SCATS {site['site']})", ""]
    lines += ["### A. Current report (code diagnosis, LLM wording)", "", str(a1.get("diagnosis") or "").replace("\n", "\n\n"), ""]
    lines += [f"{i}. {c}" for i, c in enumerate(a1.get("suggested_checks") or [], 1)] + [""]
    ans = x.get("answer")
    status = "passed the checks" if not x["problems"] else "NOT VALIDATED - " + "; ".join(x["problems"])
    lines += [f"### B. LLM diagnosis ({status})", ""]
    if not ans:
        lines += ["No usable answer." + (f" Raw: {str(x.get('raw'))[:400]}" if x.get("raw") else ""), ""]
    else:
        ml = ans.get("most_likely") or {}
        lines += [f"**What the data show:** {ans.get('what_the_data_show', '')}", "",
                  f"**Most likely ({ml.get('confidence', '?')} confidence): {CATEGORIES.get(ml.get('category'), ml.get('category'))}** "
                  f"- {ml.get('summary', '')}", "", ml.get("reasoning", ""), ""]
        alts = ans.get("alternatives") or []
        if alts:
            lines += ["**Alternatives:** " + " ".join(f"{CATEGORIES.get(a.get('category'), a.get('category'))}: "
                                                      f"{a.get('why_less_likely', '')}" for a in alts), ""]
        lines += [f"{i}. {c.get('action', '')}" for i, c in enumerate(ans.get("checks") or [], 1)] + [""]
        agree = {True: "agrees with the code", False: "differs from the code", None: "no comparison"}[x["agrees"]]
        code_name = CATEGORIES.get(x["code"]["most_likely"], x["code"]["most_likely"])
        lines += [f"_Code's most likely reading: {code_name}; the LLM {agree}._"
                  + (f" {ans.get('difference')}" if x["agrees"] is False and ans.get("difference") else ""), ""]
        cited = sorted({int(i) for i in CITE.findall(json.dumps(ans))}
                       | {int(f[1:]) for c in ans.get("checks") or [] for f in c.get("facts") or []
                          if re.fullmatch(r"E\d+", str(f))})
        if cited:
            lines += ["<details><summary>Facts cited</summary>", ""]
            lines += [f"- {x['facts'][i - 1]}" for i in cited if 1 <= i <= len(x["facts"])]
            lines += ["", "</details>", ""]
    return lines + ["---", ""]


def summary(rows: list[dict]) -> str:
    """Per period: validation, agreement with the code, categories and length, LLM against code."""
    from collections import Counter, defaultdict
    by = defaultdict(list)
    for row in rows:
        by[row["period"]].append(row)
    lines = ["## LLM diagnosis experiment (LLM diagnoses, code verifies)", "",
             "| Period | Red | Passed the checks | Agrees with the code's most likely reading | LLM categories | Code categories | "
             "LLM confidence | Words: LLM diagnosis / current diagnosis (median) |", "|---" * 8 + "|"]
    from statistics import median
    words = lambda t: len(re.findall(r"[A-Za-z0-9][\w.%/-]*", str(t or "")))
    problems = Counter()
    for period, rs in by.items():
        n = len(rs)
        ok = sum(not r["problems"] for r in rs)
        agree = sum(r["agrees"] is True for r in rs)
        cats = Counter(((r["answer"] or {}).get("most_likely") or {}).get("category") for r in rs if r["answer"])
        code = Counter(r["code"]["most_likely"] for r in rs)
        conf = Counter(((r["answer"] or {}).get("most_likely") or {}).get("confidence") for r in rs if r["answer"])
        llm_words = [words(json.dumps({k: (r["answer"] or {}).get(k) for k in ("what_the_data_show", "most_likely", "alternatives")}))
                     for r in rs if r["answer"]]
        lines.append(f"| {period} | {n} | {ok} ({ok / n:.0%}) | {agree} ({agree / n:.0%}) | "
                     + "; ".join(f"{k}: {v}" for k, v in cats.most_common()) + " | "
                     + "; ".join(f"{k}: {v}" for k, v in code.most_common()) + " | "
                     + "; ".join(f"{k}: {v}" for k, v in conf.most_common()) + " | "
                     f"{median(llm_words) if llm_words else 0:.0f} / {median(r['current_words'] for r in rs):.0f} |")
        for r in rs:
            for p in r["problems"]:
                problems[re.sub(r"[:(].*", "", p).strip()] += 1
    if problems:
        lines += ["", "Why answers did not pass the checks:", ""] + [f"- {k}: {v}" for k, v in problems.most_common()]
    return "\n".join(lines) + "\n"
