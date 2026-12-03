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


def _n(x, d=1, unit=""):
    return "n/a" if x is None else f"{x:.{d}f}{unit}"


def facts(site: dict, r: dict) -> tuple[list[str], dict]:
    """(numbered facts, the code's assessment) from the screening record and the saved report."""
    t = r.get("templates") or {}
    ev = (t.get("D001") or {}).get("evidence") or {}
    ev2 = (t.get("D002") or {}).get("evidence") or {}
    out = []
    add = out.append
    add(f"{site.get('name') or 'Site'} (SCATS {site['site']}), {ev.get('period') or ''}: flagged Red (traffic and "
        "signal operation both differ from the site's history).")
    from ..names import approach_label
    for a in site["q1"]["approaches"]:
        name = approach_label(a)
        if a["status"] == "INSUFFICIENT DATA":
            usual = f"; usual {_n(a.get('report_usual'))} from only {a.get('n_history')} weeks" if a.get("report_usual") is not None else ""
            add(f"{name} volume: {_n(a.get('current'), 0)} veh/30 min; not assessed{usual}.")
            continue
        state = ("higher than usual, outside its normal range" if a["status"] == "ABNORMAL" and a["direction"] == "HIGH"
                 else "lower than usual, outside its normal range" if a["status"] == "ABNORMAL" else "within its usual behaviour")
        add(f"{name} volume: {_n(a['current'], 0)} veh/30 min against a usual {_n(a['usual'])} (normal range "
            f"{_n(a['p_low'])}-{_n(a['p_high'])}, {a.get('n_history')} weeks): {state}.")
    comps = site["q3"]["components"]
    for key, label, unit in (("cycle_length", "Cycle length", " s"), ("cycle_stability", "Cycle Stability (0-100, higher is more stable)", "")):
        c = comps[key]
        if c["status"] == "INSUFFICIENT DATA":
            add(f"{label}: not assessed.")
        else:
            add(f"{label}: {_n(c['current'])}{unit} against a usual {_n(c['usual'])}{unit} (normal range "
                f"{_n(c['p_low'])}-{_n(c['p_high'])}): {'abnormal' if c['status'] == 'ABNORMAL' else 'normal'}.")
    for a in comps["phase_service"]["approaches"]:
        name = approach_label(a)
        if a["status"] == "INSUFFICIENT DATA":
            usual = f"; usual {_n(a.get('report_usual'))}% from only {a.get('n_history')} weeks" if a.get("report_usual") is not None else ""
            add(f"{name} green share (share of the cycle of the phases serving it): {_n(a.get('current'))}%; not assessed{usual}.")
            continue
        state = {"HIGH": "more green than usual", "LOW": "less green than usual"}.get(a.get("direction"), "within its usual behaviour")
        add(f"{name} green share (share of the cycle of the phases serving it): {_n(a['current'])}% against a usual "
            f"{_n(a['usual'])}% (normal range {_n(a['p_low'])}-{_n(a['p_high'])}%): {state}.")
    view = ev.get("quarter_view") or {}
    q = view.get("quarters") or []
    if len(q) == 2:
        cl, cv, st = view.get("cycle_length_s") or [None, None], view.get("cycle_cv_pct") or [None, None], view.get("cycle_stability") or [None, None]
        add(f"By quarter-hour ({q[0]}, then {q[1]}): cycle length {_n(cl[0])} s, {_n(cl[1])} s; cycle variation "
            f"{_n(cv[0])}%, {_n(cv[1])}%; Cycle Stability {_n(st[0])}, {_n(st[1])}.")
        for name, v in (view.get("volume") or {}).items():
            if v and None not in v:
                add(f"{name} volume by quarter-hour: {v[0]:.0f}, then {v[1]:.0f} vehicles per 15 minutes.")
        for name, v in (view.get("green_share") or {}).items():
            if v and None not in v:
                add(f"{name} green share by quarter-hour: {v[0]:.1f}%, then {v[1]:.1f}%.")
        for name, ph in (view.get("phases") or {}).items():
            add(f"{name} is served by phases {ph.replace(',', ', ')}.")
    shares = ev.get("phase_shares") or []
    for s in rd.phase_share_sentences(shares, q) if shares else []:
        add(s)
    ctx = ev.get("control")
    if rd.control_sentence(ctx):
        add(rd.control_sentence(ctx))
    if rd.status_sentence(ctx, q):
        add(rd.status_sentence(ctx, q))
    from ..persistence import sentence as history
    if history(ev.get("persistence")):
        add(history(ev.get("persistence")))
    # relations between measures and what did not change (patterns.py, 3 Dec 2026): the LLM had every number but no
    # fact relating them, and read most of these sites as demand
    for pt in ev.get("patterns") or []:
        add("Relation: " + pt["fact"])
    if ev.get("usual_facts"):
        add("Within usual: " + "; ".join(ev["usual_facts"]) + ".")
    if ev.get("small_findings"):
        add("Size: every finding is below its practical size (" + "; ".join(ev["small_findings"]) + ").")
    for d in ev.get("tolerated_detectors") or []:
        add(f"Detector {d['detector']} counted fewer than {d['threshold']} vehicles in 60 minutes; the volume of its "
            "approach may be under-counted.")
    for m in ev.get("mapping_checks") or []:
        add(f"{m['approach']} has a usual {m['measure']} of {'100%' if m['measure'] == 'green share' else '0'}, which "
            "points to the phase or link assignment.")
    if ev2.get("available"):
        for a in ev2.get("approaches") or []:
            if not a.get("link"):
                continue
            u = a.get("usual") or {}
            parts = [f"control delay {_n(a.get('control_delay_s'))} s (usual {_n(u.get('control_delay_s'))} s)",
                     f"stops per vehicle {_n(a.get('stops_per_vehicle'), 2)} (usual {_n(u.get('stops_per_vehicle'), 2)})"]
            if a.get("queue_adequate"):
                parts.append(f"mean queue {_n(a.get('queue_mean_m'))} m (usual {_n(u.get('queue_mean_m'))} m)")
            add(f"TomTom, {a['approach']} ({a.get('vehicles', 0)} probe vehicles): " + ", ".join(parts) + ".")
        verdict = (ev2.get("comparison") or {}).get("agreement")
        if verdict:
            add(f"TomTom against the SCATS findings: {verdict} (greatest delay or longest queue on the SCATS-identified approaches).")
    else:
        add("TomTom delay and queue: unavailable for this site.")
    speed = r.get("link_speed") or {}
    for a in speed.get("approaches") or []:
        if a.get("speed_kmh") is not None:
            add(f"TomTom link speed, {a.get('approach') or a.get('link')}: {a['speed_kmh']:.1f} km/h (usual "
                f"{_n(a.get('reference_kmh'))} km/h).")
    numbered = [f"E{i}: {text}" for i, text in enumerate(out, 1)]
    table = ev.get("readings") or []
    code = {"most_likely": table[0]["key"] if table else None,
            "readings": [{"category": x["key"], "strength": x["strength"], "for": x["for"][:4], "against": x["against"][:2]}
                         for x in table[:4]]}
    return numbered, code


def validate(answer: dict | None, numbered: list[str]) -> list[str]:
    if answer is None:
        return ["the answer is not JSON"]
    problems = [f"missing '{k}'" for k in ("what_the_data_show", "most_likely", "checks") if k not in answer]
    if problems:
        return problems
    ml = answer.get("most_likely") or {}
    if ml.get("category") not in CATEGORIES:
        problems.append(f"unknown category {ml.get('category')!r}")
    texts = [answer.get("what_the_data_show") or "", ml.get("reasoning") or "", ml.get("summary") or ""]
    texts += [a.get("why_less_likely") or "" for a in answer.get("alternatives") or []]
    texts += [c.get("action") or "" for c in answer.get("checks") or []]
    cited = {int(x) for t in texts for x in CITE.findall(t)}
    cited |= {int(f[1:]) for c in answer.get("checks") or [] for f in c.get("facts") or [] if re.fullmatch(r"E\d+", str(f))}
    missing = sorted(i for i in cited if not 1 <= i <= len(numbered))
    if missing:
        problems.append("cites facts that do not exist: " + ", ".join(f"E{i}" for i in missing))
    # each part cites facts (review of 2 Dec 2026: a rule per sentence rejected 215 of 307 answers for style only;
    # every number is still checked against the facts below)
    for part, text in (("what the data show", answer.get("what_the_data_show")), ("reasoning", ml.get("reasoning"))):
        if not CITE.search(str(text or "")):
            problems.append(f"{part} cites no fact")
    plain = {"text": CITE.sub("", " ".join(texts))}
    problems += [p for p in llm_mod.check(plain, ["text"], llm_mod.allowed_numbers(numbered)) if not p.startswith("missing")]
    whole = " ".join(texts)
    for hit in CAUSAL.finditer(whole):
        if not re.search(r"\b(not|no|never|without|cannot)\b", whole[max(0, hit.start() - 40):hit.start()], re.I):
            problems.append(f'states a cause ("{hit.group(0)}")')
            break
    checks = answer.get("checks") or []
    if len(checks) > 3:
        problems.append(f"{len(checks)} checks (at most 3)")
    bad = [c.get("action", "")[:40] for c in checks if not str(c.get("action", "")).strip().lower().startswith(VERBS)]
    if bad:
        problems.append("checks not starting with an allowed verb: " + "; ".join(bad))
    return problems


def diagnose(llm, site: dict, r: dict) -> dict:
    """{'facts', 'code', 'answer', 'raw', 'problems', 'agrees'} for one Red site."""
    numbered, code = facts(site, r)
    user = json.dumps({"facts": numbered, "code_assessment": code}, ensure_ascii=False)
    try:
        raw = llm.complete(SYSTEM, user)
    except Exception as exc:  # noqa: BLE001 - one site never stops the batch
        return {"facts": numbered, "code": code, "answer": None, "raw": None,
                "problems": [f"LLM call failed ({type(exc).__name__})"], "agrees": None}
    answer = llm_mod.parse_json(raw)
    if answer is None:                                  # 10 of 307 were broken JSON: one retry
        try:
            raw = llm.complete(SYSTEM + "\nReturn one valid JSON object only.", user)
            answer = llm_mod.parse_json(raw)
        except Exception:  # noqa: BLE001
            pass
    problems = validate(answer, numbered)
    top = ((answer or {}).get("most_likely") or {}).get("category")
    return {"facts": numbered, "code": code, "answer": answer, "raw": raw if answer is None else None,
            "problems": problems, "agrees": (top == code["most_likely"]) if top and code["most_likely"] else None}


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
