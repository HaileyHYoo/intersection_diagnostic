"""D001, LLM-led (4 Dec 2026): the LLM diagnoses the Red site and the code verifies the answer.

The methodology owner's aim: the LLM judges the site as a senior engineer would, at the length of the current report.
The LLM gets every fact of the click, numbered E1, E2 ... (the screening values, the quarter-hours, the phases and
their shares, the subsystem, the history, the relations between measures, what did not change, TomTom and link
speed) and the code's own reading as a second opinion. It decides the most likely explanation, at most two others and
at most three checks, citing the facts. The code does not judge the diagnosis; it rejects an answer that

- is not the requested JSON, or names a category outside the catalogue;
- cites a fact that does not exist, or has a part (data, reasoning) that cites none;
- writes a number that is not in the facts, a certain cause ("caused", "due to" ...), or forbidden wording;
- is longer than the report allows (sentences and words per part), or has more than three checks or two other readings;
- starts a check without an allowed verb.

A rejected answer falls back to the code's reading, worded by the LLM as before (d001.run). Used for the report when
rules.json "d001.mode" is "llm_led" (the default); "code" keeps the code's reading.
"""
from __future__ import annotations

import json
import re

from .. import llm as llm_mod
from . import readings as rd

CATEGORIES = {**{k: v for k, v in rd.CATALOGUE.items()}, "other": "another explanation (stated)"}
VERBS = ("verify", "check", "review", "confirm", "compare", "investigate", "monitor", "inspect")
CITE = re.compile(r"\s*\[E(\d+)\](?:\s*\[E\d+\])*")
CITE_ONE = re.compile(r"E(\d+)")
CAUSAL = re.compile(r"\b(caused|causes|because of|due to|proves?|proven)\b", re.I)
STRENGTH = {"High": "Strong", "Medium": "Moderate", "Low": "Weak"}
# the report's length (review of 4 Dec 2026: the current diagnosis is about 200 words, its checks about 100)
# what the data show: 70 words (16 Dec 2026), since it must now give the cycle against its usual value
LIMITS = {"what_the_data_show": (3, 70), "reasoning": (2, 60), "alternative": (1, 25), "check": (1, 40)}

SYSTEM = """You are a senior SCATS traffic-signal engineer. Deterministic screening flagged one intersection Red: its
traffic and its signal operation both differ from the site's own history for this weekday and time. Diagnose it for
the engineer who will act on it.

Use only the numbered facts. Decide yourself which explanation is most consistent with them; the code's reading is a
second opinion that you may disagree with. Explanation categories (pick the key):
- demand: SCATS adapting cycle and phase service to higher or lower demand
- other_phases: a local controller response (phase extensions, skips or pedestrian calls) within the plan
- plan: a subsystem decision (cycle, plan or coordination) for the whole subsystem
- event: unusual demand (incident, event or diversion) that the signal data do not explain
- data: a data or mapping issue (detector counts, link or phase assignment, reference data)
- capacity: a capacity limit (a queue from downstream, works, an incident or a cycle at its maximum)
- other: anything else, named in the summary

How to judge:
- When volume rises, SCATS lengthens the cycle and gives more green, and queues grow a little: that is adaptation,
  not a problem. What matters is measures that move against each other. Facts starting "Relation:" state such a
  relation (a queue that doubled where volume did not rise; fewer counts with more saturation; a cycle change with
  unchanged saturation; a phase that did not run): weigh them first.
- "Within usual:" facts say what did not change; "Size:" says every finding is small. When the changes are small and
  road users were not worse off, say so and give Low confidence: the right check is to monitor.
- Read "demand" when some approach carried more vehicles than usual, or when volumes were below usual and the cycle
  was shorter with them while road users were not worse off: SCATS adapting to lower demand (end of the school year,
  holidays) is a demand reading, not a local controller response. A detector's low count cannot explain a volume
  above usual.
- Use the quarter-hours for timing, the phases and their shares for who gained or lost green, the subsystem's
  saturation against its required and active cycle, the history at this time, and TomTom against its usual values.
- A "Coordination:" fact is the subsystem's control state from SCATS: married to a neighbouring subsystem (a common
  cycle), the link plan, the applied offset in seconds from a site of the neighbouring subsystem, and any locked,
  fixed-time or operator-applied value, with the usual state when known. An operator-applied value, a locked setting
  or a coordination unlike the usual one points to plan; coordination as usual makes a coordination change unlikely.
  SCATS selects subsystem and link plans every few minutes: such selections inside the period are normal adaptive
  operation, not a cause; only a marriage or divorce, or a state unlike the usual weeks, counts.
- A "Phase operation:" fact says, per phase, in how many cycles the phase ran its full allotted time (saturated) or
  gapped out (ended early for lack of traffic: spare green), with the usual shares. Phases at full time where they
  usually gapped out support capacity or demand at that approach; a queue on an approach whose phases still gapped out
  points downstream or outside the signal, not to too little green.
- A "Strategic monitor:" fact is what SCATS measured at its strategic approaches (SA): which SA set the subsystem's
  cycle, how saturated this site's SAs were (lane DS 100 or more means the lane ran at or over capacity), and the split
  plan in percent per phase. SAs are named by number: which approach an SA is on is not known.
- An active cycle below the required cycle means saturation asked for more cycle than it got (at its maximum, or held
  down). An active cycle above the required cycle means the cycle was held longer than saturation needed (a plan,
  coordination or a minimum), not that the site was at capacity.

Write plainly, as in a short engineering report (UK spelling, no field names or codes):
- What the data show: only the findings that decide the reading, with their key numbers (a few, with units such as
  veh/30 min, s, m, km/h); the full tables are in the report.
- Reasoning: start with the evidence, not with the name of the reading or "X is most consistent" (the report prints
  the name). Each other reading: only why it is less likely, without its name.
- Other readings must deal with every large change that the most likely reading leaves unexplained: a cycle
  length outside its range, an approach volume outside its range (above all a rise of 30% or more), a phase-service
  change. Say why each is less likely or what it adds. Write no other reading only when every such change is
  explained by the most likely reading.
- When the cycle length is outside its normal range, What the data show gives it against its usual value.
- A "Queues:" fact (several approaches with queues several times usual, screened or not) points to a wider cause;
  weigh it in the reasoning or an other reading.
- Checks: only those that would confirm or rule out the reading (one to three), the first for the most likely
  reading; each names the approach, phase or detector and the time, and what to review if confirmed. The code
  assessment's relation_checks are the checks for the "Relation:" facts: when your reading rests on a relation, base
  its check on that one (shortened to the limit).
- Cite facts as [E3] at the end of each sentence. Copy numbers from the facts; do not compute new ones.
- Never state a cause as certain: no "caused", "because of", "due to", "proves"; write "is consistent with",
  "points to". A value outside its range is unusual, not a fault; never write fault, faulty, failure or malfunction.
- Do not write a "Within usual" sentence or say that the changes are small: the report adds both.
- Name approaches exactly as in the facts.

Return JSON only:
{"what_the_data_show": "the findings that matter, most important first: at most 3 sentences, 70 words",
 "most_likely": {"category": "<key>", "confidence": "High|Medium|Low",
                 "reasoning": "why this reading, from the facts: at most 2 sentences, 60 words"},
 "alternatives": [{"category": "<key>", "why_less_likely": "one sentence of at most 25 words"}],
 "checks": [{"action": "what to check, where and when, and what to review if confirmed: one sentence of at most 40 words, starting with Verify, Check, Review, Confirm, Compare, Investigate or Monitor; never a timing value to set",
             "facts": ["E3"]}]}
At most 2 alternatives and 3 checks, the most useful check first."""


def _n(x, d=1, unit=""):
    return "n/a" if x is None else f"{x:.{d}f}{unit}"


def facts(site: dict, ev: dict, ev2: dict | None = None, link_speed: dict | None = None) -> tuple[list[str], dict]:
    """(numbered facts, the code's assessment) from the screening record, D001's evidence, D002's evidence and the
    link speed of the same click."""
    ev2 = ev2 or {}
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
    from .. import coordination
    co = (ctx or {}).get("coordination")
    if co and co.get("available"):
        add(coordination.sentence(co))
    from .. import phase_ops
    if (ev.get("phase_ops") or {}).get("available"):
        add(phase_ops.sentence(ev["phase_ops"]))
    from .. import strategic
    sm = (ctx or {}).get("strategic")
    if sm and sm.get("available"):
        add(strategic.sentence(sm))
        for t in strategic.points(sm)["saturated_sas"]:
            add(f"Strategic approach: {t[0].upper() + t[1:]}.")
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
            if a.get("multi_stop_rate") is not None:
                parts.append(f"share stopping more than once {_n(100 * a['multi_stop_rate'], 0)}%"
                             + (f" (usual {_n(100 * u['multi_stop_rate'], 0)}%)" if u.get("multi_stop_rate") is not None else ""))
            add(f"TomTom, {a['approach']} ({a.get('vehicles', 0)} probe vehicles): " + ", ".join(parts) + ".")
        # queues several times usual on two or more approaches, screened or not (5092 on 26 Nov 2026: Werribee Street
        # [NW] 576 m against 70 m and Watton Street westbound 526 m against 93 m): a wider cause is possible
        wide = []
        for a in ev2.get("approaches") or []:
            u = (a.get("usual") or {}).get("queue_mean_m")
            q = a.get("queue_mean_m")
            if a.get("queue_adequate") and q is not None and u is not None and q >= 3 * max(u, 1) and q - u >= 150:
                wide.append(f"{a['approach']} {_n(q)} m against {_n(u)} m")
        if len(wide) >= 2:
            add("Queues: " + "; ".join(wide) + ": several approaches had a mean queue at least three times usual, so a "
                "wider cause (an incident, an event or a blocked road downstream) is possible.")
        verdict = (ev2.get("comparison") or {}).get("agreement")
        if verdict:
            add(f"TomTom against the SCATS findings: {verdict} (greatest delay or longest queue on the SCATS-identified approaches).")
    else:
        add("TomTom delay and queue: unavailable for this site.")
    speed = link_speed or {}
    for a in speed.get("approaches") or []:
        if a.get("speed_kmh") is not None:
            add(f"TomTom link speed, {a.get('approach') or a.get('link')}: {a['speed_kmh']:.1f} km/h (usual "
                f"{_n(a.get('reference_kmh'))} km/h).")
    numbered = [f"E{i}: {text}" for i, text in enumerate(out, 1)]
    table = ev.get("readings") or []
    code = {"most_likely": table[0]["key"] if table else None,
            "readings": [{"category": x["key"], "strength": x["strength"], "for": x["for"][:4], "against": x["against"][:2]}
                         for x in table[:4]],
            # the check written for each relation (7 Dec 2026: with green failure found, the LLM's checks named the
            # detectors rather than whether the phases ran to their maximum)
            "relation_checks": [{"relation": p["key"], "approach": p.get("approach"), "check": p["check"]}
                                for p in (ev.get("patterns") or [])[:3]]}
    return numbered, code


def coverage(site: dict, ev: dict | None = None) -> dict:
    """What the answer must deal with (review of 5092, 26 Nov 2026): the cycle when outside its range, and approach
    volumes 30% or more above usual outside their range; and (review of 4506, 16 Dec 2026: an operator command on the
    link plan from 17:06, answered "no other reading") an operator-applied or held setting, as the main or an other
    reading."""
    from ..names import approach_label
    c = site["q3"]["components"]["cycle_length"]
    rises = [approach_label(a) for a in site["q1"]["approaches"]
             if a["status"] == "ABNORMAL" and a.get("direction") == "HIGH" and (a.get("pct_difference") or 0) >= 30]
    control = [p["key"] for p in (ev or {}).get("patterns") or [] if p["key"] in ("operator_applied", "control_held")]
    return {"cycle_usual": c.get("usual") if c["status"] == "ABNORMAL" else None, "rises": rises,
            "control": sorted(set(control))}


def validate(answer: dict | None, numbered: list[str], must: dict | None = None) -> list[str]:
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
    cited = {int(x) for t in texts for m in CITE.finditer(t) for x in CITE_ONE.findall(m.group(0))}
    cited |= {int(f[1:]) for c in answer.get("checks") or [] for f in c.get("facts") or [] if re.fullmatch(r"E\d+", str(f))}
    must = must or {}
    if must.get("cycle_usual") is not None:
        u = float(must["cycle_usual"])
        marks = {f"{u:.1f}", f"{u:.0f} s", f"{u:.0f}s", f"{u:.0f} seconds"}
        if not any(m in str(answer.get("what_the_data_show") or "") for m in marks):
            problems.append(f"what the data show does not give the cycle against its usual {u:.1f} s")
    if must.get("rises") and not answer.get("alternatives") and ml.get("category") != "demand":
        problems.append("no other reading although " + ", ".join(must["rises"]) + " carried 30% or more above usual")
    if must.get("control") and "plan" not in [ml.get("category")] + [a.get("category") for a in
                                                                     answer.get("alternatives") or []]:
        what = {"operator_applied": "an operator-applied value", "control_held": "a locked or fixed setting"}
        problems.append("the subsystem decision (" + " and ".join(what[k] for k in must["control"]) + ") is neither "
                        "the main nor an other reading")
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
    # the report's length
    def size(text):
        plain = CITE.sub("", str(text or "")).strip()
        return len([s for s in re.split(r"(?<=[.!?])\s+", plain) if s.strip()]), len(plain.split())
    parts = [("what_the_data_show", answer.get("what_the_data_show"), "what the data show"),
             ("reasoning", ml.get("reasoning"), "reasoning")]
    parts += [("alternative", a.get("why_less_likely"), "an other reading") for a in answer.get("alternatives") or []]
    parts += [("check", c.get("action"), "a check") for c in answer.get("checks") or []]
    for key, text, name in parts:
        n_s, n_w = size(text)
        max_s, max_w = LIMITS[key]
        tol = 1.6 if key == "what_the_data_show" else 1.4    # 1.6 (16 Dec 2026): 101-111 words with the new facts
        if n_s > max_s + 1 or n_w > max_w * tol:          # 85-87 words rejected at 4449 with 1.3 (4 Dec 2026)
            problems.append(f"{name} too long ({n_s} sentences, {n_w} words)")
    if len(answer.get("alternatives") or []) > 2:
        problems.append("more than 2 other readings")
    for a in answer.get("alternatives") or []:
        if a.get("category") not in CATEGORIES:
            problems.append(f"unknown category {a.get('category')!r}")
    if not (answer.get("checks") or []):
        problems.append("no check")
    if any(w in whole.lower() for w in ("fault", "failure", "malfunction")):
        problems.append("forbidden wording")
    checks = answer.get("checks") or []
    if len(checks) > 3:
        problems.append(f"{len(checks)} checks (at most 3)")
    bad = [c.get("action", "")[:40] for c in checks if not str(c.get("action", "")).strip().lower().startswith(VERBS)]
    if bad:
        problems.append("checks not starting with an allowed verb: " + "; ".join(bad))
    return problems




def diagnose(llm, site: dict, ev: dict, ev2: dict | None = None, link_speed: dict | None = None) -> dict:
    """{'facts', 'code', 'answer', 'raw', 'problems', 'agrees'}: the LLM's diagnosis of one Red site, verified."""
    numbered, code = facts(site, ev, ev2, link_speed)
    user = json.dumps({"facts": numbered, "code_assessment": code}, ensure_ascii=False)
    try:
        raw = llm.complete(SYSTEM, user)
    except Exception as exc:  # noqa: BLE001 - the report falls back to the code's reading
        return {"facts": numbered, "code": code, "answer": None, "raw": None,
                "problems": [f"LLM call failed ({type(exc).__name__})"], "agrees": None}
    answer = llm_mod.parse_json(raw)
    if answer is None:                                  # broken JSON (10 of 307 on 2 Dec): one retry
        try:
            raw = llm.complete(SYSTEM + "\nReturn one valid JSON object only.", user)
            answer = llm_mod.parse_json(raw)
        except Exception:  # noqa: BLE001
            pass
    must = coverage(site, ev)
    problems = validate(answer, numbered, must)
    top = ((answer or {}).get("most_likely") or {}).get("category")
    return {"facts": numbered, "code": code, "answer": answer, "raw": raw if answer is None else None,
            "problems": problems, "agrees": (top == code["most_likely"]) if top and code["most_likely"] else None,
            "user": user, "must": must}


def repair(llm, x: dict) -> dict:
    """One more call with the problems found (16 Dec 2026: an answer rejected for one wrong word, e.g. 2869 "the
    volume of Western Avenue [E] fell", fell back to the long code report)."""
    if x.get("answer") is None or not x.get("user"):
        return x
    note = ("Your previous answer was rejected for: " + "; ".join(x["problems"]) + ". Return the corrected JSON only, "
            "keeping what was right.\nPrevious answer: " + json.dumps(x["answer"], ensure_ascii=False))
    try:
        raw = llm.complete(SYSTEM, x["user"] + "\n" + note)
    except Exception:  # noqa: BLE001
        return x
    answer = llm_mod.parse_json(raw)
    if answer is None:
        return x
    top = (answer.get("most_likely") or {}).get("category")
    code = x["code"]
    return {**x, "answer": answer, "problems": validate(answer, x["facts"], x.get("must")), "repaired": True,
            "agrees": (top == code["most_likely"]) if top and code["most_likely"] else None}


def plain(text) -> str:
    """The text without its citations, with one space after each sentence."""
    out = re.sub(r"\s+", " ", CITE.sub("", str(text or ""))).strip()     # one paragraph (527: lines in a part)
    out = re.sub(r"\s+([.,;:])", r"\1", out)
    return re.sub(r"\s{2,}", " ", out)


def name_of(key: str) -> str:
    n = CATEGORIES.get(key, key)
    return n[0].upper() + n[1:]


def report(answer: dict, small: bool = False) -> tuple[str, str, list[str]]:
    """(strength, the diagnosis in the report's three labelled parts, the checks) from a verified answer."""
    from ..layout import d001_labels
    ml = answer["most_likely"]
    strength = "Weak" if small else STRENGTH.get(str(ml.get("confidence")).capitalize(), "Moderate")
    labels = d001_labels(strength)
    def why(text):
        # "Demand is less likely: ..." / "A local phase response is less likely because ..." after the name (4 Dec 2026)
        t = re.sub(r"^[^:;]{0,70}?\bis less likely(?: as the main explanation)?(?: because| as)?[:,]?\s*", "",
                   plain(text)).rstrip(".")
        if re.match(r"(since|as|because|given)\b", t, re.I):     # "Since all three link speeds ..." (527, 4 Dec 2026)
            t = "less likely, " + t[0].lower() + t[1:]
        return t[0].upper() + t[1:] if t else t
    others = [f"{name_of(a['category'])}: {why(a.get('why_less_likely'))}" for a in (answer.get("alternatives") or [])[:2]]
    diagnosis = "\n".join([
        f"{labels[0]} {plain(answer['what_the_data_show'])}",
        f"{labels[1]} {name_of(ml['category'])}: {plain(ml.get('reasoning'))}",
        f"{labels[2]} " + ("; ".join(others) + "." if others else "No other reading is supported by these data.")])
    checks = []
    for c in (answer.get("checks") or [])[:3]:
        text = plain(c.get("action"))
        checks.append(text[0].upper() + text[1:] if text else text)
    return strength, diagnosis, checks
