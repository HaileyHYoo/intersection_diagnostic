"""D001 (Q4): SCATS diagnostic interpretation of a Red site from its saved Q1/Q3 results.

No data is retrieved. The evidence is the screening run's own record, rounded for reading; the code
writes a complete answer from it, and the LLM (when available) may only re-word that evidence.
"""
from __future__ import annotations

import json
import re

from .. import llm as llm_mod
from ..stats import ABNORMAL, INSUFFICIENT, NORMAL
from . import definition
from . import readings as rd_mod
from ..layout import D001_LABELS, d001_labels, lines
from ..names import approach_label  # noqa: F401 - re-exported for report.py, d002, link_speed

TEMPLATE = "D001"


def r1(x):
    return None if x is None else round(float(x), 1)


def decimals(row: dict) -> int:
    """1 decimal, or more when the current value rounds onto a range bound it is not equal to (e.g. 67.56 against a
    10th percentile of 67.63 would both read 67.6 and look like a value on the range)."""
    current = row.get("current")
    for d in (1, 2, 3):
        if current is None or not any(b is not None and b != current and round(b, d) == round(current, d)
                                      for b in (row.get("p_low"), row.get("p_high"))):
            return d
    return 3


def evidence(site: dict, period: dict, detail: dict | None = None, schema: dict | None = None,
             control: dict | None = None, persistence: dict | None = None, road: dict | None = None,
             rules: dict | None = None) -> dict:
    """The diagnosis evidence: the saved 30-minute results and, when read on click (detail.py), the quarter-hour
    view, the phases serving each approach and the table of readings. road: {"tomtom": D002's measure,
    "link_speed": link_speed()} for the relations between measures (patterns.py, 3 Dec 2026)."""
    q1, q3 = site["q1"], site["q3"]
    comps = q3["components"]
    traffic = [{"approach": approach_label(a), "link": a["link"], "current_volume": r1(a["current"]),
                "usual_volume": r1(a["usual"]), "normal_range": [r1(a["p_low"]), r1(a["p_high"])],
                "direction": a["direction"], "pct_difference": r1(a["pct_difference"])}
               for a in q1["approaches"] if a["status"] == ABNORMAL]
    service = [{"approach": approach_label(a), "link": a["link"], "current_green_share_pct": r1(a["current"]),
                "usual_green_share_pct": r1(a["usual"]), "normal_range": [r1(a["p_low"]), r1(a["p_high"])],
                "difference_pp": r1(r1(a["current"]) - r1(a["usual"])), "direction": a["direction"]}
               for a in comps["phase_service"]["approaches"] if a["status"] == ABNORMAL]

    def measure(c, normal_outside: str):
        d = decimals(c)
        rd = lambda x: None if x is None else round(float(x), d)
        out = {"status": c["status"], "current": rd(c["current"]), "usual": rd(c["usual"]),
               "normal_range": [rd(c["p_low"]), rd(c["p_high"])], "pct_difference": r1(c["pct_difference"]), "decimals": d,
               "direction": c["direction"], "reason": c.get("reason"), "position": position(c)}
        if c["status"] == NORMAL and out["position"] not in (None, "within its normal range"):
            out["why_normal"] = normal_outside
        return out

    t_links, s_links = {a["link"] for a in traffic}, {a["link"] for a in service}
    labels = {a["link"]: a["approach"] for a in traffic + service}
    q2 = site.get("q2") or {}
    counts = {r["detector"]: r.get("count_60min") for r in q2.get("detectors") or []}
    view = rd_mod.quarter_view(site, detail, schema)
    weeks = [a.get("n_history") for a in q1["approaches"] + comps["phase_service"]["approaches"]
             if a["status"] == ABNORMAL and a.get("n_history")]
    weeks += [comps[k].get("n_history") for k in ("cycle_length", "cycle_stability")
              if comps[k]["status"] == ABNORMAL and comps[k].get("n_history")]
    ev = {
        "site": site["site"], "intersection": site.get("name"), "period": period["local"],
        "classification": site["label"],
        "traffic": {"status": q1["status"], "approaches_assessed": len(q1["approaches"]), "abnormal_approaches": traffic},
        "signal": {"status": q3["status"], "abnormal_measures": q3["abnormal_count"],
                   "cycle_length_s": measure(comps["cycle_length"], "outside its normal range but less than 10% from "
                                             "usual, so it is not flagged (methodology: both conditions are needed)"),
                   "cycle_stability": {**measure(comps["cycle_stability"], "more stable than usual; only poorer "
                                                 "stability is flagged"),
                                       "meaning": "higher is more stable; only poorer stability is flagged"},
                   "phase_service": {"status": comps["phase_service"]["status"], "abnormal_approaches": service}},
        "same_approach": sorted(labels[k] for k in t_links & s_links),
        "traffic_only_approaches": sorted(labels[k] for k in t_links - s_links),
        "signal_only_approaches": sorted(labels[k] for k in s_links - t_links),
        "phase_groups": phase_groups(service, view),
        "mapping_checks": mapping_checks(traffic, service, view),
        "tolerated_detectors": [{"detector": d, "count_60min": r1(counts.get(d)), "threshold": q2.get("threshold")}
                                for d in q2.get("tolerated") or []],
        "min_history": min(weeks) if weeks else None,
        "quarter_view": view,
        "control": control,
        "persistence": persistence,
        # every approach with a usual value: from 5 weeks as screened, or from 2-4 weeks for the report
        # (history.report_min_observations, 20 Nov 2026), so the phase shares can still be solved
        "phase_service_all": [{"approach": approach_label(a), "current": r1(a["current"]),
                               "usual": r1(a["usual"] if a.get("usual") is not None else a.get("report_usual")),
                               "normal_range": [r1(a.get("p_low") if a.get("usual") is not None else a.get("report_p_low")),
                                                r1(a.get("p_high") if a.get("usual") is not None else a.get("report_p_high"))],
                               "report_only": a["status"] == INSUFFICIENT}
                              for a in comps["phase_service"]["approaches"]
                              if a["status"] != INSUFFICIENT or a.get("report_usual") is not None],
    }
    from .. import patterns as pt
    road = road or {}
    ev["shared_minor"] = shared_minor(site, view)
    ev["phase_shifts"] = rd_mod.phase_shifts(ev, view)
    ev["phase_shares"] = rd_mod.phase_shares(ev, view)
    ev["phase_ops"] = road.get("phase_ops")             # SCATS phase records (phase_ops.py, 16 Dec 2026)
    ev["patterns"] = pt.find(site, ev, road.get("tomtom"), road.get("link_speed"), rules)
    # an approach whose phase group has a relation is stated once, by the relation
    ev["shared_minor"] += [k for p in ev["patterns"] if p["key"] == "green_against_group" for k in p.get("group", [])
                           if k not in ev["shared_minor"]]
    ev["demand_not_rising"] = pt.not_rising(site, rules)
    ev["green_pp"] = pt.settings(rules)["minor_green_pp"]
    ev["persistent_volume_pct"] = pt.settings(rules)["persistent_volume_pct"]
    ev["road_unaffected"] = pt.road_unaffected(road.get("tomtom"), road.get("link_speed"), rules)
    ev["small_findings"] = None if ev["patterns"] else pt.small_findings(site, rules)
    ev["usual_facts"] = usual_facts(site, ev)
    ev["readings"] = rd_mod.readings(ev)
    return ev


def shared_minor(site: dict, view: dict | None) -> list[str]:
    """Approaches served by the same phases as an approach carrying more vehicles: their green is set by the busier
    one, so less green with more volume on them is not "the opposite of a demand response" (13 of 56 such sentences
    in the review of 3 Dec 2026)."""
    from .. import patterns as pt
    sets, vols = pt.phase_sets(site, view), pt.volumes(site)
    out = []
    for k, ph in sets.items():
        mates = [m for m, p in sets.items() if p == ph and m != k and m in vols]
        if k in vols and any(vols[m]["now"] > vols[k]["now"] for m in mates):
            out.append(k)
    return out


def usual_facts(site: dict, ev: dict) -> list[str]:
    """What did not change, where it matters for reading the findings (review of 3 Dec 2026: a report that names only
    the measures outside their range cannot show that the queue grew on an approach whose volume was usual, or that the
    cycle changed while the saturation did not). At most three: the cycle length when the signal findings are about
    stability or green; the saturation when it is near usual; the volume of normal approaches that share phases with
    a phase-service finding. Measures already stated in a relation are left out."""
    from .. import patterns as pt
    out = [f"road users ({ev['road_unaffected']})"] if ev.get("road_unaffected") else []
    said = " ".join(p["fact"] for p in ev.get("patterns") or [])
    cl = ev["signal"]["cycle_length_s"]
    if cl["status"] == NORMAL and cl.get("position") == "within its normal range" and cl.get("usual") is not None \
            and "The cycle was" not in said:
        lo, hi = cl.get("normal_range") or (None, None)
        rng = f", normal range {lo:.1f}-{hi:.1f} s" if lo is not None and hi is not None and hi > lo else ""
        out.append(f"cycle length ({cl['current']:.1f} s against {cl['usual']:.1f} s{rng})")   # 4119: 75.8 against 68.1
    st = ((ev.get("control") or {}).get("status")) or {}
    n, u = st.get("now") or {}, st.get("usual") or {}
    lv = rd_mod.ds_levels(n, u) if n else {}
    if lv.get("now") is not None and lv.get("usual") is not None and abs(lv["now"] - lv["usual"]) <= 5 \
            and "saturation" not in said:
        out.append(f"the degree of saturation ({lv['word']} {lv['now']:.0f} against {lv['usual']:.0f})")
    sets, vols = pt.phase_sets(site, ev.get("quarter_view")), pt.volumes(site)
    flagged = [a["approach"] for a in ev["signal"]["phase_service"]["abnormal_approaches"]]
    named = {p.get("approach") for p in ev.get("patterns") or []}
    for k in flagged:
        for m, p in sets.items():
            v = vols.get(m)
            inside = v and v.get("p_low") is not None and v["p_low"] <= v["now"] <= v["p_high"]
            if p == sets.get(k) and inside and v["status"] == NORMAL and m not in named and len(out) < 3 \
                    and not any(m in x for x in out):
                out.append(f"the volume on {m} ({vols[m]['now']:.0f} against {vols[m]['usual']:.0f} veh/30 min, normal "
                           f"range {vols[m]['p_low']:.0f}-{vols[m]['p_high']:.0f})")
    from .. import coordination
    # the subsystem's coordination as usual (subsystem_status files, 7 Dec 2026): beyond the three, since it is the
    # one fact that speaks against a coordination or plan change
    return out[:3] + coordination.differences((ev.get("control") or {}).get("coordination"))["as_usual"]


def phase_groups(service: list[dict], view: dict | None = None) -> list[list[str]]:
    """Abnormal phase-service approaches served by the same phases, reported once instead of once per approach: the
    same IntersectionPerfApproach "Phases" when read, otherwise identical current, usual and range (15 % of sites)."""
    phases = (view or {}).get("phases") or {}
    use_phases = bool(service) and all(a["approach"] in phases for a in service)
    groups: dict[tuple, list[str]] = {}
    for a in service:
        key = ((phases[a["approach"]], a["direction"]) if use_phases else
               (a["current_green_share_pct"], a["usual_green_share_pct"], tuple(a["normal_range"]), a["direction"]))
        groups.setdefault(key, []).append(a["approach"])
    return [g for g in groups.values()]


def mapping_checks(traffic: list[dict], service: list[dict], view: dict | None = None) -> list[dict]:
    """Usual values that point to the phase-to-approach or link assignment rather than to operation: a usual green
    share of 100 % (the approach is never stopped) or a usual volume of 0. An approach served in every phase of the
    site (its "Phases" lists them all, e.g. Bell Street [W] at SCATS 3055) is green all cycle by design: not a check."""
    out = [{"approach": a["approach"], "measure": "green share", "usual": a["usual_green_share_pct"]}
           for a in service if a["usual_green_share_pct"] is not None and a["usual_green_share_pct"] >= 100
           and not rd_mod.served_in_every_phase(view, a["approach"])]
    out += [{"approach": a["approach"], "measure": "volume", "usual": a["usual_volume"]}
            for a in traffic if a["usual_volume"] is not None and a["usual_volume"] == 0]
    return out


def position(c: dict) -> str | None:
    """Where the current value lies against the 10th-90th range, from the unrounded values."""
    if c.get("current") is None or c.get("p_low") is None or c.get("p_high") is None:
        return None
    if c["current"] < c["p_low"]:
        return "below its normal range"
    if c["current"] > c["p_high"]:
        return "above its normal range"
    return "within its normal range"


def contradictions(answer: dict, ev: dict) -> list[str]:
    """A statement that calls a measure 'within' its range when it is outside it (seen live from the LLM).
    Each "within" is read against the measure named last before it, so "stability is below its range and cycle
    length is within it" is not taken as a claim about stability."""
    names = {"cycle_length_s": "cycle length", "cycle_stability": "stability"}
    texts = [answer.get("diagnosis") or ""] + list(answer.get("supporting_evidence") or [])
    sentences = [s.lower() for t in texts for s in re.split(r"(?<=[.;])\s+", str(t))]
    problems = []
    for key, name in names.items():
        m = ev["signal"][key]
        if m.get("position") in (None, "within its normal range"):
            continue
        for s in sentences:
            claimed = False
            for hit in re.finditer(r"\bwithin\b", s):
                if s[max(0, hit.start() - 4):hit.start()].strip() == "not":
                    continue
                before = s[:hit.start()]
                last = max(names.values(), key=lambda n: before.rfind(n))
                if before.rfind(last) >= 0 and last == name:
                    claimed = True
            if claimed:
                problems.append(f"says {name} is within its normal range; it is {m['position']}")
                break
    # A volume lower than usual said to rise, or higher than usual said to fall (seen in 8 of 307 reports, review of
    # 1 Dec 2026: the within-period quarter-hour change written as if it were the change from usual)
    diagnosis = str(answer.get("diagnosis") or "")
    wrong = {"LOW": r"\b(rose|rises|risen|increased|increases|increasing|rising)\b",
             "HIGH": r"\b(fell|falls|fallen|decreased|decreases|decreasing|dropped|falling)\b"}
    # read by sub-clause (5092 on 26 Nov 2026: "Werribee Street [NW] volume fell as green rose" was taken as "rose")
    parts = re.split(r"[.;:,]|\b(?:while|whereas|but|as|and|yet)\b", diagnosis)
    for a in (ev.get("traffic") or {}).get("abnormal_approaches") or []:
        for clause in parts:
            if clause and a["approach"] in clause and "volume" in clause.lower() and re.search(wrong[a["direction"]], clause):
                problems.append(f"says the volume of {a['approach']} {'rose' if a['direction'] == 'LOW' else 'fell'}; "
                                f"it is {'lower' if a['direction'] == 'LOW' else 'higher'} than usual")
                break
    return problems


def kept_points(answer: dict, ev: dict) -> list[str]:
    """Points of the draft the LLM must keep (seen live: 9 of 81 LLM answers softened the opposite-direction finding)."""
    text = (answer.get("diagnosis") or "").lower()
    problems = []
    if opposite_approaches(ev) and OPPOSITE not in text:
        problems.append(f'drops "{OPPOSITE}"')
    if ev.get("mapping_checks") and "mapping" not in text:
        problems.append("drops the mapping caveat")
    if ev.get("tolerated_detectors") and not re.search(r"under-?count", text):
        problems.append("drops the detector caveat")
    for p in ev.get("patterns") or []:                  # the conclusion of each relation, word for word
        end = p["fact"].rsplit(": ", 1)[-1].rstrip(".").lower()
        if end not in text:
            problems.append(f'drops the relation "{end}"')

    table = ev.get("readings") or []
    if table:
        label = d001_labels(table[0]["strength"])[1].lower()
        if label not in text:
            problems.append(f'drops the label "{d001_labels(table[0]["strength"])[1]}"')
        main = text.split(label, 1)[-1].split("other readings:", 1)[0]
        if table[0]["name"].lower() not in main:
            problems.append(f'the most likely reading is not "{table[0]["name"]}"')
    return problems


def _window(ev: dict) -> str:
    """The quarter-hour where the signal change starts, or the whole period."""
    view = ev.get("quarter_view")
    on = rd_mod.onset(view, ev)
    if view and on["signal"] is not None:
        return view["quarters"][on["signal"]]
    return "the period"


def _pct(x):
    return f"{abs(x):.1f}% {'above' if x > 0 else 'below'}"


def _and(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


ADAPTIVE = ("SCATS adapts cycle length and phase service to demand and coordination, so a value outside its "
            "historical range does not by itself show a signal problem.")
# Said once per report (Q4Output.limitations and the local report), no longer in every diagnosis (17 Nov 2026).
METHOD_NOTE = (ADAPTIVE + " The readings are ranked by the evidence in these data (strength of evidence: Strong, "
               "Moderate or Weak); they are not proven causes.")
MORE_LESS = {"HIGH": ("higher", "longer", "more green"), "LOW": ("lower", "shorter", "less green")}


OPPOSITE = "the opposite of a demand response"


def service_groups(ev: dict) -> list[tuple[list[str], str]]:
    """(approach labels, direction) per phase: approaches with identical phase-service values are one phase."""
    direction = {a["approach"]: a["direction"] for a in ev["signal"]["phase_service"]["abnormal_approaches"]}
    return [(g, direction[g[0]]) for g in ev.get("phase_groups") or [[k] for k in direction]]


def group_name(labels: list[str]) -> str:
    return _and(labels) + (" (one phase)" if len(labels) > 1 else "")


def opposite_approaches(ev: dict) -> list[str]:
    """Approaches whose phase service moved the other way from their volume (diagnosis type A1), except an approach
    whose phases also serve a busier approach (its green follows that one)."""
    traffic = {a["approach"]: a["direction"] for a in ev["traffic"]["abnormal_approaches"]}
    minor = set(ev.get("shared_minor") or [])
    pp = ev.get("green_pp", 0)
    return [a["approach"] for a in ev["signal"]["phase_service"]["abnormal_approaches"]
            if traffic.get(a["approach"]) not in (None, a["direction"]) and a["approach"] not in minor
            and abs(a.get("difference_pp") or 0) >= pp]


def findings(ev: dict) -> tuple[str, str, str, str]:
    """(what the data show, strength of the main reading, the main reading, the other readings). The readings come
    from the table in readings.py: ranked by the evidence, never stated as a proven cause."""
    t, s = ev["traffic"], ev["signal"]
    cl, cs = s["cycle_length_s"], s["cycle_stability"]
    traffic = {a["approach"]: a["direction"] for a in t["abnormal_approaches"]}
    groups = service_groups(ev)

    shown = []
    if traffic:
        shown.append("Traffic differs from history on " + _and([f"{k} ({MORE_LESS[d][0]} volume than usual)"
                                                               for k, d in traffic.items()]) + ".")
    signal = []
    if cl["status"] == ABNORMAL:
        signal.append(f"cycle length ({MORE_LESS[cl['direction']][1]} than usual)")
    if cs["status"] == ABNORMAL:
        signal.append("Cycle Stability (poorer than usual)")
    signal += [f"phase service to {group_name(g)} ({MORE_LESS[d][2]} than usual)" for g, d in groups]
    if signal:
        shown.append("Signal operation differs from history in " + _and(signal) + ".")
    if ev["same_approach"]:
        shown.append(f"The traffic and phase-service findings are on the same approach ({_and(ev['same_approach'])}), "
                     "an association, not proof of cause.")
    elif groups and traffic:
        shown.append("The phase-service finding is on a different approach from the traffic finding.")

    # one sentence per approach, worded from its own directions (review of 3 Dec 2026: the sentence always read "less
    # green ... higher volume", wrong in 12 of 56 reports where the volume was lower and the green higher)
    service = {a["approach"]: a["direction"] for a in s["phase_service"]["abnormal_approaches"]}
    for k in opposite_approaches(ev):
        shown.append(f"{MORE_LESS[service[k]][2].capitalize()} to {k} while its volume is {MORE_LESS[traffic[k]][0]} "
                     f"is {OPPOSITE} for that approach.")
    # relations between measures, then what did not change (review of 3 Dec 2026)
    shown += [p["fact"] for p in ev.get("patterns") or []]
    # Review of 1 Dec 2026 (reports too long): the findings only. The quarter-hour timing, the phase shares and the
    # subsystem state are in the supporting evidence and enter the reading's points where they discriminate.
    # caveats the LLM must keep (kept_points): stated here, since the other readings are now named only (1 Dec 2026)
    for d in ev.get("tolerated_detectors") or []:
        shown.append(f"Detector {d['detector']} counted fewer than {d['threshold']} vehicles in 60 minutes, so the volume "
                     "of its approach may be under-counted.")
    for m in ev.get("mapping_checks") or []:
        shown.append(f"The usual {m['measure']} of {'100%' if m['measure'] == 'green share' else '0'} on {m['approach']} "
                     "points to the mapping rather than to operation.")
    if rd_mod.control_sentence(ev.get("control"), brief=True):
        shown.append(rd_mod.control_sentence(ev.get("control"), brief=True))
    from .. import coordination
    from ..patterns import COORDINATION
    if coordination.brief((ev.get("control") or {}).get("coordination")) \
            and not any(p["key"] in COORDINATION for p in ev.get("patterns") or []):
        shown.append(coordination.brief((ev.get("control") or {}).get("coordination")))
    from ..persistence import sentence as history_sentence
    if history_sentence(ev.get("persistence")):
        shown.append(history_sentence(ev.get("persistence")))
    if "readings" not in ev:                            # evidence built without evidence() (tests, old records)
        ev["phase_shifts"] = rd_mod.phase_shifts(ev, ev.get("quarter_view"))
        ev["phase_shares"] = rd_mod.phase_shares(ev, ev.get("quarter_view"))
        ev["readings"] = rd_mod.readings(ev)
    strength, main, others = rd_mod.reading_lines(ev["readings"])
    main = main[0].upper() + main[1:]
    others = others[0].upper() + others[1:]
    return " ".join(shown), strength, main, others


def written(ev: dict) -> dict:
    """The code-written answer: diagnosis (what the data show, then possible explanations), supporting evidence
    (the measurements behind the findings) and checks (in order of priority), from the evidence alone."""
    t, s = ev["traffic"], ev["signal"]
    cl, cs, ps = s["cycle_length_s"], s["cycle_stability"], s["phase_service"]
    shown, strength, main, others = findings(ev)
    labels = d001_labels(strength)
    diagnosis = f"{labels[0]} {shown}\n{labels[1]} {main}\n{labels[2]} {others}"

    support = []
    for a in t["abnormal_approaches"]:
        lo, hi = a["normal_range"]
        support.append(f"{a['approach']}: {a['current_volume']:.0f} veh in 30 min against a usual {a['usual_volume']:.1f} "
                       f"(normal range {lo:.1f}-{hi:.1f}), {_pct(a['pct_difference'])}.")
    for name, m, unit in (("Cycle length", cl, " s"), ("Cycle Stability", cs, "")):
        if m["current"] is None:
            support.append(f"{name}: not assessed ({m.get('reason') or 'insufficient data'}).")
            continue
        if m["status"] != ABNORMAL and not m.get("why_normal"):
            continue                                       # a plain normal value is in the table only
        lo, hi = m["normal_range"]
        d = m.get("decimals", 1)
        rng = f" (normal range {lo:.{d}f}-{hi:.{d}f}{unit})" if lo is not None else ""
        usual = f"{m['usual']:.{d}f}{unit}" if m["usual"] is not None else "not available"
        why = f" ({m['position']}; {m['why_normal']})" if m.get("why_normal") else ""
        support.append(f"{name}: {m['current']:.{d}f}{unit} against a usual {usual}{rng} - {m['status'].lower()}{why}.")
    rows = {a["approach"]: a for a in ps["abnormal_approaches"]}
    for g, _ in service_groups(ev):
        a = rows[g[0]]
        lo, hi = a["normal_range"]
        side = "below" if a["direction"] == "LOW" else "above"
        support.append(f"Phase service {group_name(g)}: green share {a['current_green_share_pct']:.1f}% against a usual "
                       f"{a['usual_green_share_pct']:.1f}% (normal range {lo:.1f}-{hi:.1f}%) - {side} its normal range.")

    # quarter-hour view and phases (read on click), in the same evidence list
    view = ev.get("quarter_view")
    if view and len(view["quarters"]) == 2:
        q = view["quarters"]
        cl_q, cv_q, st_q = view["cycle_length_s"], view["cycle_cv_pct"], view["cycle_stability"]
        if None not in cl_q:
            text = f"By quarter-hour ({q[0]}, {q[1]}): cycle length {cl_q[0]:.1f} s, {cl_q[1]:.1f} s"
            if None not in cv_q:
                text += f"; cycle variation {cv_q[0]:.1f}%, {cv_q[1]:.1f}%"
            if None not in st_q:
                text += f"; Cycle Stability {st_q[0]:.1f}, {st_q[1]:.1f}"
            support.append(text + ".")
        flagged = [a["approach"] for a in t["abnormal_approaches"]]
        vols = [f"{k} {v[0]:.0f}, {v[1]:.0f}" for k, v in view["volume"].items() if k in flagged and None not in v]
        if vols:
            support.append(f"Volume by quarter-hour ({q[0]}, {q[1]}; vehicles per 15 minutes): " + "; ".join(vols) + ".")
    support += (rd_mod.phase_share_sentences(ev["phase_shares"], (view or {}).get("quarters")) if ev.get("phase_shares")
                else rd_mod.shift_sentences(ev.get("phase_shifts") or [], view))

    traffic = {a["approach"]: a["direction"] for a in t["abnormal_approaches"]}
    service = {a["approach"]: a["direction"] for a in ps["abnormal_approaches"]}
    found = []                                          # (kind, check), in the order written below
    # 0. a usual value that points to the mapping: settle it before reading the finding as operation
    for m in ev.get("mapping_checks") or []:
        found.append(("data", f"Verify the {'phase-to-approach' if m['measure'] == 'green share' else 'detector and link'} "
                              f"assignment of {m['approach']}: its usual {m['measure']} is "
                              f"{'100%' if m['measure'] == 'green share' else '0'}."))
    # 1. a phase-service change on an approach whose traffic moved the other way, then the same approach otherwise
    same = sorted(ev["same_approach"], key=lambda k: service.get(k) == traffic.get(k))
    for label in same:
        found.append(("other_phases" if service.get(label) != traffic.get(label) else "demand",
                      f"Verify phase service on {label} against its demand: compare its green time and phase calls "
                      "cycle by cycle with the detector counts for the period."))
    # 2. cycle length: adaptive response or plan / coordination
    if cl["status"] == ABNORMAL:
        found.append(("plan", f"Verify whether the {MORE_LESS[cl['direction']][1]} cycle was SCATS's adaptive response "
                              "or a plan or coordination change: check the plan, the subsystem cycle length and the "
                              "coordination (linking and offsets) in force for the period."))
    # 3. phase service on approaches without a traffic finding, once per phase
    signal_only = set(ev["signal_only_approaches"])
    only = [group_name([k for k in g if k in signal_only]) for g, _ in service_groups(ev) if any(k in signal_only for k in g)]
    if only:                                            # one check for all of them (review of 1 Dec 2026)
        found.append(("other_phases", f"Check phase service to {_and(only)}: phase calls, skipped or extended phases, "
                                      "and demand on the competing phases."))
    # 4. stability
    if cs["status"] == ABNORMAL:
        found.append(("plan", "Review cycle-by-cycle cycle lengths in Signal Performance for the period to confirm "
                              "the poorer stability and whether it follows changing demand."))
    # 5. traffic without a signal finding on the same approach: one check for all of them
    if ev["traffic_only_approaches"]:
        found.append(("event", "Check for incidents, events, roadworks or diversions that could explain the unusual "
                               f"volume on {_and(ev['traffic_only_approaches'])}, and monitor whether it persists."))
    # 6. a detector tolerated by the detector check
    for d in ev.get("tolerated_detectors") or []:
        count = f" ({d['count_60min']:.0f} vehicles in 60 minutes)" if d["count_60min"] is not None else ""
        found.append(("data", f"Check detector {d['detector']}{count}: a fault would under-count the volume of the "
                              "approach it serves."))
    # Order: mapping first; then, reading by reading (most supported first), its targeted check in place of the
    # generic checks of the same kind; then whatever is left.
    window = _window(ev)
    checks = [c for k, c in found if k == "data" and "assignment" in c]
    # the check of each relation between measures comes first (review of 3 Dec 2026: the generic checks were the
    # same at most sites), at most two
    kinds = set()
    for p in ev.get("patterns") or []:
        if len(kinds) == 2 or p["key"] in kinds:        # at most two, one per kind of relation (1741: two green checks)
            continue
        kinds.add(p["key"])
        if p["check"].replace("the period", window) not in checks:
            checks.append(p["check"].replace("the period", window))
    # a volume far above usual at a site flagged again and again: the counts or the reference, before the signals
    # (1741 Hacketts Road [N]: about twice its usual volume in 5 of 6 periods, review of 4 Dec 2026)
    hist = ev.get("persistence") or {}
    far = [a for a in t["abnormal_approaches"] if a["direction"] == "HIGH"
           and (a.get("pct_difference") or 0) >= (ev.get("persistent_volume_pct") or 50)]
    if far and hist.get("weeks_flagged", 0) >= 2:
        a = far[0]
        checks.insert(0, f"{a['approach']} carried {a['current_volume']:.0f} veh/30 min against a usual "
                         f"{a['usual_volume']:.0f} and the site was Red or Amber at this time in {hist['weeks_flagged']} "
                         f"of the previous {hist['weeks_screened']} screened weeks: verify its detectors and lane "
                         "assignment, or whether its demand has changed for good (a development, a diversion); if it "
                         "has, the reference weeks no longer describe this time.")
    covered = set()
    table = ev.get("readings") or []
    # small changes: one check, to monitor (review of the PM peak, 3 Dec 2026: 13 of 35 Red sites had only findings
    # below their practical size and still got three generic checks)
    if ev.get("small_findings"):
        hist = ev.get("persistence") or {}
        again = (f" (it was Red or Amber at this time in {hist['weeks_flagged']} of the previous {hist['weeks_screened']} "
                 "screened weeks)") if hist.get("weeks_flagged") else ""
        checks.append("No signal action is indicated by these data: monitor this site at this time" + again + "; if it "
                      "is flagged again on the same weekday, compare the reference weeks with current demand and review "
                      "whether the plan's maximums and splits fit it.")
        checks += [c for k, c in found if k == "data" and c not in checks and "detector" in c]
        return {"diagnosis": diagnosis, "supporting_evidence": support, "suggested_checks": checks[:MAX_CHECKS]}
    # SCATS following a demand change, with no relation between measures: the check depends on whether it recurs
    if table and table[0]["key"] == "demand" and not ev.get("patterns"):
        hist = ev.get("persistence") or {}
        busier = _and([a["approach"] for a in t["abnormal_approaches"] if a["direction"] == "HIGH"] or ["the site"])
        if hist.get("weeks_flagged", 0) >= 2:
            checks.append(f"The signals followed the demand on {busier}, and the site was Red or Amber at this time in "
                          f"{hist['weeks_flagged']} of the previous {hist['weeks_screened']} screened weeks: confirm in SCATS "
                          f"History for {window} which phases ran to their maximum, and review whether the plan's maximum "
                          "cycle and splits for this time fit the higher demand.")
        else:
            checks.append(f"The signals followed the demand on {busier}"
                          + (" and road users were not worse off" if ev.get("road_unaffected") else "")
                          + ": no signal action is indicated; monitor whether it recurs on the same weekday.")
        covered.add("demand")
        table = table[1:]
    for i, r in enumerate(table):
        if r["strength"] == "Weak" and (i > 0 or covered):
            covered.add(r["key"])                       # a weak other reading brings no check of its own
            continue
        targeted = rd_mod.check_for(r, ev, window) if view else None
        if targeted:
            if targeted not in checks:
                checks.append(targeted)
            covered.add(r["key"])
        else:
            checks += [c for k, c in found if k == r["key"] and c not in checks]
    strong = {r["key"] for r in table if r["strength"] != "Weak"} | {"data"}
    checks += [c for k, c in found if c not in checks and k not in covered and k in strong]
    return {"diagnosis": diagnosis, "supporting_evidence": support, "suggested_checks": checks[:MAX_CHECKS]}


MAX_CHECKS = 3                                          # the most supported readings' checks (review of 1 Dec 2026)


SYSTEM = """You write the SCATS diagnostic interpretation for one intersection flagged Red by deterministic screening.
Use only the evidence JSON and the draft answer. The evidence has a table of readings ("readings"), ranked by the
code with a strength of evidence; the first one is the most likely reading. Rules:
- The diagnosis is returned in three parts, without their labels (the code adds them): what_the_data_show,
  most_likely_reading (starting with the name of the first reading, e.g. "Green given to ..."), other_readings.
  * What the data show: the findings in the draft, most important first. At most three sentences, plus the draft's
    detector or mapping caveat when it has one (keep it); no quarter-hour values and no phase-by-phase shares here
    (they are in the supporting evidence). Keep every sentence that relates two measures and ends with a conclusion
    after a colon (e.g. "...: throughput was limited by something other than demand.") with that conclusion word for
    word. Do not write a "Within usual" sentence or say that the changes are small: the code adds both.
  * Most likely reading: name the first reading exactly as written in the table (e.g. "green given to other
    phases") and explain it from its points "for", connecting them in time order where the evidence allows (e.g. the
    volume rose in the first quarter-hour, then the cycle varied and the green moved in the second). Mention its
    points "against" if any; when it has none, do not mention points against at all. Be direct: "is most consistent with", "points to". Never state a cause as proven and
    never use "caused", "because of", "due to" or "proves". At most two sentences.
  * Other readings: one sentence naming the other readings with their strength, as in the draft.
- Do not add a reading that is not in the table, change the order or the strength, or add causes that are not in the
  evidence or the draft.
- supporting_evidence: the measurements only (current, usual, normal range, difference, quarter-hour values, phase
  shares), no interpretation.
- suggested_checks: keep the draft's checks (at most three) and their order. You may make a check more specific with the evidence
  (the quarter-hour, the phases, the approaches), keeping its form "verify ...; if confirmed, review ...". Verbs:
  review, verify, check, confirm, compare, investigate, monitor. Do not prescribe timing values.
- Report every abnormal approach and say which measure is unusual. Connect a traffic finding and a phase-service
  finding only when the approach is the same.
- Never use the words fault, faulty or malfunction (the answer is rejected).
- Every number you write must appear in the evidence or in the draft answer. Do not recalculate figures.
- Name every abnormal approach exactly as written in the evidence (e.g. "Swanston Street [N]").
- For cycle length and cycle stability, state the position given in the evidence ("position"); never call a value
  within its normal range unless the position says so.
- If the draft says "The evidence is close", keep that point in most_likely_reading.
- The change from usual is the 30-minute value against its usual value (e.g. 420 against 215.5 veh/30 min).
  Quarter-hour values show when a change happened within the period; never present the difference between the two
  quarter-hours as the change from usual. Never write that the volume of an approach that is lower than usual rose or
  increased, or that one that is higher than usual fell or decreased (the answer is rejected).
- Keep the exact words "the opposite of a demand response" where the draft uses them; keep a mapping caveat and a
  detector under-count caveat where the draft has them.
- Write every volume with its unit (veh/30 min or vehicles per 15 minutes), times in s and shares in %; write phase
  groups as "phases A and C", not "phases A,C".
- Write plain English: no field names or codes such as HIGH, LOW, POORER, abnormal_high, Q3C or other_phases, and do
  not mention "the table", "the evidence JSON" or "the draft".
Return JSON with keys: what_the_data_show (string), most_likely_reading (string), other_readings (string),
supporting_evidence (list of strings), suggested_checks (list of strings)."""


def run(site: dict, period: dict, llm=None, detail: dict | None = None, schema: dict | None = None,
        control: dict | None = None, persistence: dict | None = None, road: dict | None = None,
        rules: dict | None = None, tomtom_evidence: dict | None = None) -> dict:
    """detail: the quarter-hour records read on click (detail.safe_detail); control: the subsystem context
    (subsystems.context); road: TomTom and link speed for the relations (patterns.py). Without them the report is
    written from the 30-minute values."""
    spec = definition(TEMPLATE)
    ev = evidence(site, period, detail, schema, control, persistence, road, rules)
    draft = written(ev)
    # LLM-led (4 Dec 2026): the LLM diagnoses from the numbered facts and the code verifies; on rejection, the code's
    # reading worded by the LLM as before
    led_rejected = None
    if llm is not None and ((rules or {}).get("d001") or {}).get("mode", "llm_led") == "llm_led":
        from . import d001_led
        x = d001_led.diagnose(llm, site, ev, tomtom_evidence, (road or {}).get("link_speed"))
        for attempt in (0, 1):
            if not x["problems"]:
                strength, text, checks = d001_led.report(x["answer"], small=bool(ev.get("small_findings")))
                if ev.get("small_findings"):            # 4119, 4882 (4 Dec 2026): three checks for small changes
                    checks = draft["suggested_checks"]
                labels = d001_labels(strength)
                answer = {"diagnosis": kept_sentences(text, ev, labels),
                          "supporting_evidence": draft["supporting_evidence"], "suggested_checks": checks}
                problems = contradictions(answer, ev) + causal(answer)
                if not problems:
                    return {"template_id": TEMPLATE, "template_version": spec["version"], "question": spec["question"],
                            "evidence": ev, "method_note": METHOD_NOTE, "answer": answer,
                            "generated_by": f"llm-led:{getattr(llm, 'model', '')}", "rejected": None,
                            "led": {"facts": x["facts"], "answer": x["answer"], "code_reading": x["code"],
                                    "agrees": x["agrees"], "repaired": bool(x.get("repaired"))},
                            "code_draft": draft}
                x["problems"] = problems
            if attempt == 0:
                x = d001_led.repair(llm, x)
        led_rejected = "; ".join(x["problems"])
    labels = d001_labels((ev["readings"][0]["strength"]) if ev["readings"] else "Weak")
    parts = split_parts(draft["diagnosis"], labels)
    shown = {**{k: v for k, v in draft.items() if k != "diagnosis"}, **parts}
    user = json.dumps({"question": spec["question"], "evidence": ev, "draft_answer": shown}, ensure_ascii=False)
    named = [a["approach"] for a in ev["traffic"]["abnormal_approaches"] + ev["signal"]["phase_service"]["abnormal_approaches"]]
    worded = llm_mod.word(llm, SYSTEM, user, ["diagnosis", "supporting_evidence", "suggested_checks"], ev, draft,
                          required={"diagnosis": named + labels, "supporting_evidence": named},
                          validate=lambda answer: contradictions(answer, ev) + kept_points(answer, ev) + causal(answer),
                          prepare=lambda answer: assemble_parts(answer, labels))
    worded["answer"]["diagnosis"] = kept_sentences(lines(worded["answer"]["diagnosis"], labels), ev, labels)
    worded["answer"]["suggested_checks"] = [c[0].upper() + c[1:] if isinstance(c, str) and c else c
                                            for c in worded["answer"].get("suggested_checks") or []]
    if led_rejected:
        worded["led_rejected"] = led_rejected
    return {"template_id": TEMPLATE, "template_version": spec["version"], "question": spec["question"],
            "evidence": ev, "method_note": METHOD_NOTE, **worded}


def small_sentence(ev: dict) -> str | None:
    if not ev.get("small_findings"):
        return None
    return ("The changes are small (" + "; ".join(ev["small_findings"]) + ")"
            + (" and road users were not worse off" if ev.get("road_unaffected") else "") + ".")


def kept_sentences(diagnosis: str, ev: dict, labels: list[str]) -> str:
    """The sentences the code keeps word for word, added to "What the data show" after the wording (review of the PM
    peak, 3 Dec 2026: the LLM merged "Within usual" with other findings, and once called a value outside its range
    usual): the small-change sentence first, "Within usual: ..." last."""
    head, sep, rest = diagnosis.partition("\n")
    if not head.startswith(labels[0]):
        return diagnosis
    body = head[len(labels[0]):].strip()
    small = small_sentence(ev)
    if small:
        body = small + " " + body
    if ev.get("usual_facts"):
        body = body.rstrip() + " Within usual: " + _and(ev["usual_facts"]) + "."
    return f"{labels[0]} {body}" + sep + rest


MAIN_LABEL = re.compile(r"most\s+likely\s+reading\s*(?:\(\s*(?:strength\s+of\s+)?(?:evidence\s*[:=-]?\s*)?"
                        r"(strong|moderate|weak)(?:\s+evidence)?\s*\))?\s*[:\-–]", re.I)
OTHER_LABEL = re.compile(r"other\s+readings\s*[:\-–]", re.I)
DATA_LABEL = re.compile(r"what\s+the\s+data\s+show\s*[:\-–]", re.I)


PARTS = ("what_the_data_show", "most_likely_reading", "other_readings")


def split_parts(diagnosis: str, labels: list[str]) -> dict:
    """The code's diagnosis as the three parts the LLM rewrites (without labels)."""
    text = lines(diagnosis, labels)
    out, keys = {}, dict(zip(labels, PARTS))
    for line in text.split("\n"):
        for label, key in keys.items():
            if line.startswith(label):
                out[key] = line[len(label):].strip()
    return out


def assemble_parts(answer: dict, labels: list[str]) -> dict:
    """The LLM's three parts joined under the code's labels (no label for the LLM to misspell; seen live at SCATS
    4864, where answers were rejected for their labels only). An answer with a single 'diagnosis' is normalised."""
    if all(isinstance(answer.get(k), str) and answer[k].strip() for k in PARTS):
        clean = {}
        for k, label, pattern in zip(PARTS, labels, (DATA_LABEL, MAIN_LABEL, OTHER_LABEL)):
            v = answer[k].strip()
            m = pattern.match(v)                        # a label written anyway at the start is dropped
            clean[k] = sentence_case(v[m.end():].strip() if m else v)
        answer = {**answer, "diagnosis": "\n".join(f"{label} {clean[k]}" for k, label in zip(PARTS, labels))}
        return answer
    return normalise_labels(answer, labels)


def sentence_case(text: str) -> str:
    """A capital at the start of each sentence (the reading names start in lower case and were seen live after a full
    stop: "... two approaches. a data or mapping issue is weaker")."""
    if text:
        text = text[0].upper() + text[1:]
    return re.sub(r"(?<!\be\.g)(?<!\bi\.e)(\. )([a-z])", lambda m: m.group(1) + m.group(2).upper(), text)


def normalise_labels(answer: dict, labels: list[str]) -> dict:
    """The three labels as written by the code when the LLM spelled them differently (seen live at SCATS 4864:
    the answer was rejected for its labels only). A different strength of evidence is left as written, so it is
    still rejected."""
    text = answer.get("diagnosis")
    if isinstance(text, list):
        text = "\n".join(str(x) for x in text)
    if not isinstance(text, str):
        return answer
    strength = labels[1].split(": ", 1)[1].rstrip("):").lower()

    def main(m):
        return labels[1] if m.group(1) is None or m.group(1).lower() == strength else m.group(0)
    text = DATA_LABEL.sub(labels[0], text, count=1)
    text = MAIN_LABEL.sub(main, text, count=1)
    text = OTHER_LABEL.sub(labels[2], text, count=1)
    return {**answer, "diagnosis": text}


CAUSAL = re.compile(r"\b(caused|causes|because of|due to|proves?|proven)\b", re.I)


def causal(answer: dict) -> list[str]:
    """The readings are ranked, not proven: causal wording is rejected (the draft never uses it)."""
    text = answer.get("diagnosis") or ""
    for hit in CAUSAL.finditer(text):
        # a negated claim ("not proof that one caused the other", "does not prove") is the caveat, not a cause
        if re.search(r"\b(not|no|never|without|cannot)\b", text[max(0, hit.start() - 40):hit.start()], re.I):
            continue
        return [f'states a cause ("{hit.group(0)}")']
    return []
