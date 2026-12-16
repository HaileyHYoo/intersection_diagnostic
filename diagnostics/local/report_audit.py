"""Every Red and Amber report of several periods, saved for a full review (read only for the data).

    python main.py audit-reports --end "AM peak=2026-11-10T08:30" "Midday=2026-11-10T12:30" \
        "PM peak=2026-11-10T17:30" "Weekend midday=2026-11-08T12:30" [--no-llm] [--no-amber-speed] [--resume]

For each period: the screening (reused when already stored), then every Red report (D001 + D002 + link speed,
as on a click) and every Amber evidence page (Q1/Q3 tables + link speed). Written to out/report_audit/<batch>/:

    index.csv              one row per Red/Amber site and period: findings, Q5 result, automatic review flags
    details.jsonl          the same sites in full (every approach, measure, TomTom value, link speed, D001 pattern
                           and checks), for the statistical review
    summary.md             counts per period and category, Q5 verdicts, flag counts, LLM use
    <period>/red.md|html   every Red report of the period
    <period>/amber.md|html every Amber evidence page of the period

The flags only point at what deserves a look; they change nothing in the screening.
"""
from __future__ import annotations

import csv
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path

from ..screening import CATEGORIES
from . import examples

RED, AMBERS = "red", ("amber_traffic", "amber_signal")
COLUMNS = ["period", "period_local", "run_id", "site", "name", "category",
           "q1_flagged", "q1_not_assessed", "cycle_length", "cycle_stability", "q3c_flagged", "q3c_not_assessed",
           "q5_available", "q5_verdict", "q5_per_approach", "q5_reason", "queue_status",
           "speed_links", "speed_without_reference", "wording", "llm_rejected", "flags", "notes"]


def parse_periods(values: list[str]) -> list[tuple[str, str]]:
    """["AM peak=2026-11-10T08:30", "2026-11-08T12:30"] -> [(label, end)]."""
    out = []
    for v in values:
        label, _, end = v.rpartition("=")
        out.append((label.strip() or end.strip(), end.strip()))
    return out


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").lower() or "period"


def _v(x) -> str:
    return "-" if x is None else f"{x:.1f}"


def _pct(x) -> str:
    return "" if x is None else f"{x:+.1f}%"


def _approaches(rows: list[dict], status: str, pp: bool = False) -> str:
    from ..names import approach_label
    out = []
    for a in rows:
        if a["status"] != status:
            continue
        if pp and a.get("current") is not None and a.get("usual") is not None:
            diff = f"{round(a['current'], 1) - round(a['usual'], 1):+.1f} pp"
        else:
            diff = _pct(a.get("pct_difference"))
        out.append(f"{approach_label(a)} {a.get('direction') or ''} {_v(a.get('current'))} vs {_v(a.get('usual'))} "
                   f"({diff}, {a.get('n_history')} wk)".replace("  ", " "))
    return "; ".join(out)


def _measure(c: dict) -> str:
    if c["status"] == "INSUFFICIENT DATA":
        return "not assessed"
    return f"{c['status'].lower()} {_v(c.get('current'))} vs {_v(c.get('usual'))} ({_pct(c.get('pct_difference'))}, {c.get('n_history')} wk)"


def flags(s: dict, d002: dict | None, speed: dict | None) -> list[str]:
    """What deserves a look in the review (not a judgement)."""
    out = []
    q1, comps = s.get("q1") or {}, (s.get("q3") or {}).get("components") or {}
    flagged_q1 = [a for a in q1.get("approaches", []) if a["status"] == "ABNORMAL"]
    if any((a.get("usual") or 0) < 20 for a in flagged_q1):
        out.append("q1_low_volume_usual_lt_20")                   # usual below 20 veh/30 min (no spaces: one token)
    if any(a.get("usual") == 0 for a in flagged_q1):
        out.append("q1_usual_zero")
    if any(abs(a.get("pct_difference") or 0) >= 50 for a in flagged_q1):
        out.append("q1_change>=50%")
    if q1.get("not_evaluated"):
        out.append("q1_approach_not_assessed")
    ps = (comps.get("phase_service") or {}).get("approaches", [])
    flagged_ps = [a for a in ps if a["status"] == "ABNORMAL"]
    if any((a.get("usual") or 0) >= 99.5 for a in flagged_ps):
        out.append("q3c_usual_100%")
    if any(a.get("usual") == 0 for a in flagged_ps):
        out.append("q3c_usual_zero")
    if any(a.get("current") is not None and a.get("usual") is not None and abs(a["current"] - a["usual"]) >= 30
           for a in flagged_ps):
        out.append("q3c_change>=30pp")
    cl = comps.get("cycle_length") or {}
    if cl.get("status") == "ABNORMAL" and abs(cl.get("pct_difference") or 0) >= 50:
        out.append("cycle_change>=50%")
    values = flagged_q1 + flagged_ps + [c for c in (cl, comps.get("cycle_stability") or {}) if c.get("status") == "ABNORMAL"]
    if any(v.get("n_history") == 5 for v in values):
        out.append("flagged_on_minimum_5_weeks")
    if (s.get("q2") or {}).get("tolerated"):
        out.append("one_detector_tolerated")
    if d002 is not None:
        ev = d002.get("evidence") or {}
        if not ev.get("available"):
            out.append("q5_unavailable")
        elif (ev.get("comparison") or {}).get("agreement") in ("disagreement", "insufficient coverage"):
            out.append("q5_" + ev["comparison"]["agreement"].replace(" ", "_"))
    if speed and speed.get("approaches"):
        if all(a.get("reference_kmh") is None for a in speed["approaches"] if a.get("speed_kmh") is not None):
            out.append("speed_no_reference")
    return out


def _row(label: str, p: dict, run_id: str, s: dict, d002: dict | None, speed: dict | None, templates: dict) -> dict:
    q1, comps = s.get("q1") or {}, (s.get("q3") or {}).get("components") or {}
    ps = (comps.get("phase_service") or {}).get("approaches", [])
    ev = (d002 or {}).get("evidence") or {}
    comp = ev.get("comparison") or {}
    return {
        "period": label, "period_local": p["period"]["local"], "run_id": run_id, "site": s["site"],
        "name": s.get("name") or "", "category": CATEGORIES.get(s["category"], s["category"]),
        "q1_flagged": _approaches(q1.get("approaches", []), "ABNORMAL"),
        "q1_not_assessed": len(q1.get("not_evaluated", [])) + sum(a["status"] == "INSUFFICIENT DATA" for a in q1.get("approaches", [])),
        "cycle_length": _measure(comps["cycle_length"]) if comps else "",
        "cycle_stability": _measure(comps["cycle_stability"]) if comps else "",
        "q3c_flagged": _approaches(ps, "ABNORMAL", pp=True),
        "q3c_not_assessed": sum(a["status"] == "INSUFFICIENT DATA" for a in ps),
        "q5_available": "" if d002 is None else ev.get("available"),
        "q5_verdict": comp.get("agreement", "" if d002 is None else "unavailable"),
        "q5_per_approach": "; ".join(f"{x['approach']}: {x['agreement']}" for x in comp.get("per_approach", [])),
        "q5_reason": "" if d002 is None or ev.get("available") else ev.get("coverage_note", ""),
        "queue_status": ev.get("queue", ""),
        "speed_links": "" if not speed else sum(a.get("speed_kmh") is not None for a in speed.get("approaches", [])),
        "speed_without_reference": "" if not speed else sum(a.get("speed_kmh") is not None and a.get("reference_kmh") is None
                                                            for a in speed.get("approaches", [])),
        "wording": ", ".join(f"{k}: {v.get('generated_by')}" for k, v in templates.items()),
        "llm_rejected": "; ".join(f"{k}: {v['rejected']}" for k, v in templates.items() if v.get("rejected")),
        "flags": " ".join(flags(s, d002, speed)),
        "notes": " | ".join(s.get("notes", [])),
    }


def _round(x, n=1):
    return None if x is None else round(x, n)


def _rows(rows: list[dict]) -> list[dict]:
    from ..names import approach_label
    keep = ("link", "status", "direction", "current", "usual", "p_low", "p_high", "n_history", "pct_difference")
    return [{"approach": approach_label(a), **{k: (_round(a.get(k), 2) if isinstance(a.get(k), float) else a.get(k))
                                              for k in keep}} for a in rows]


def _measure_row(c: dict | None) -> dict | None:
    if not c:
        return None
    return {k: (_round(c.get(k), 2) if isinstance(c.get(k), float) else c.get(k))
            for k in ("status", "direction", "current", "usual", "p_low", "p_high", "n_history", "pct_difference")}


def detail(label: str, p: dict, run_id: str, s: dict, r: dict | None, speed: dict | None) -> dict:
    """One site in full, for the statistical review (details.jsonl): every approach, measure, TomTom value and
    link speed, and for Red the D001 pattern and the code's checks (the deterministic ones, whatever the wording)."""
    from ..templates import d001
    q1, comps = s.get("q1") or {}, (s.get("q3") or {}).get("components") or {}
    out = {"period": label, "period_local": p["period"]["local"], "run_id": run_id, "site": s["site"],
           "name": s.get("name") or "", "category": s["category"], "reasons": s.get("reasons") or [],
           "q2": {"tolerated": (s.get("q2") or {}).get("tolerated", []),
                  "detectors": len((s.get("q2") or {}).get("detectors", []))},
           "q1": {"status": q1.get("status"), "approaches": _rows(q1.get("approaches", [])),
                  "not_evaluated": [a["link"] for a in q1.get("not_evaluated", [])]},
           "q3": {"status": (s.get("q3") or {}).get("status"),
                  "cycle_length": _measure_row(comps.get("cycle_length")),
                  "cycle_stability": _measure_row(comps.get("cycle_stability")),
                  "phase_service": _rows((comps.get("phase_service") or {}).get("approaches", []))},
           "notes": s.get("notes", [])}
    if speed:
        out["link_speed"] = [{"approach": a["approach"], "speed_kmh": a.get("speed_kmh"), "reference_kmh": a.get("reference_kmh"),
                              "minutes": a.get("minutes"), "reference_weeks": a.get("reference_weeks")}
                             for a in speed.get("approaches", [])]
    if r:
        t = r.get("templates") or {}
        one, two = t.get("D001") or {}, t.get("D002") or {}
        ev1 = one.get("evidence") or {}
        out["d001"] = {"same_approach": ev1.get("same_approach", []), "traffic_only": ev1.get("traffic_only_approaches", []),
                       "signal_only": ev1.get("signal_only_approaches", []),
                       "code_checks": d001.written(ev1)["suggested_checks"] if ev1 else [],
                       "code_diagnosis": d001.written(ev1)["diagnosis"] if ev1 else "",
                       "answer": {k: (one.get("answer") or {}).get(k) for k in ("diagnosis", "suggested_checks")},
                       "generated_by": one.get("generated_by"), "rejected": one.get("rejected"),
                       "led_rejected": one.get("led_rejected"), "led_agrees": (one.get("led") or {}).get("agrees"),
                       "led_repaired": (one.get("led") or {}).get("repaired"),
                       # readings (17-18 Nov 2026): the ranked table, the inputs it had, the control context
                       "readings": [{"key": x["key"], "strength": x["strength"], "for": len(x["for"]),
                                     "against": len(x["against"]), "score": x.get("score")}
                                    for x in ev1.get("readings") or []],
                       "quarter_view": bool(ev1.get("quarter_view")),
                       "phase_shares": ("mixed" if any(x.get("usual") is None for x in ev1.get("phase_shares") or [])
                                        else len(ev1.get("phase_shares") or [])),
                       "history": ({k: (ev1.get("persistence") or {}).get(k) for k in ("weeks_screened", "weeks_flagged")}
                                   if ev1.get("persistence") else None),
                       "subsystem": ({"single_site": (ev1.get("control") or {}).get("single_site"),
                                      "status": bool((ev1.get("control") or {}).get("status"))}
                                     if ev1.get("control") else None),
                       # subsystem_status files (7 Dec 2026): available or why not, and the relations they gave
                       "coordination": _coordination(ev1),
                       "phase_ops": ({"available": (ev1.get("phase_ops") or {}).get("available"),
                                      "reason": (ev1.get("phase_ops") or {}).get("reason"),
                                      "weeks": (ev1.get("phase_ops") or {}).get("weeks")}
                                     if ev1.get("phase_ops") else None),
                       "patterns": [p["key"] + (f" ({p['approach']})" if p.get("approach") else "")
                                    for p in ev1.get("patterns") or []]}
        ev2 = two.get("evidence") or {}
        comp = ev2.get("comparison") or {}
        out["d002"] = {"available": ev2.get("available"), "queue": ev2.get("queue"),
                       "agreement": comp.get("agreement"), "coverage_note": ev2.get("coverage_note"),
                       "per_approach": [{k: x.get(k) for k in ("approach", "scats_findings", "agreement", "has_largest_delay",
                                                               "has_largest_queue", "observed")}
                                        for x in comp.get("per_approach", [])],
                       "approaches": [{k: a.get(k) for k in ("approach", "link", "mapped", "adequate", "quarters_observed",
                                                             "control_delay_s", "approach_delay_s", "multi_stop_rate",
                                                             "queue_mean_m", "queue_max_m", "queue_minutes", "queue_adequate",
                                                             "vehicles", "usual", "usual_vehicles")}
                                      for a in ev2.get("approaches", [])],
                       "answer": (two.get("answer") or {}).get("road_user_impact"),
                       "code_answer": _d002_code(ev2),
                       "generated_by": two.get("generated_by"), "rejected": two.get("rejected")}
    return out


def _coordination(ev: dict) -> dict | None:
    from .. import coordination
    from ..patterns import COORDINATION
    co = (ev.get("control") or {}).get("coordination")
    if not co:
        return None
    from .. import strategic
    sm = (ev.get("control") or {}).get("strategic") or {}
    return {"available": co.get("available"), "reason": co.get("reason"), "weeks": co.get("weeks"),
            "statement": coordination.sentence(co),
            "relations": [p["key"] for p in ev.get("patterns") or [] if p["key"] in COORDINATION],
            "strategic": {"available": sm.get("available"), "reason": sm.get("reason"),
                          "statement": strategic.sentence(sm)} if sm else None}


def _d002_code(ev: dict) -> str | None:
    """The code's D002 answer for the same evidence (the deterministic draft), to set beside the LLM wording."""
    from ..templates import d002
    try:
        return d002.written(ev)["road_user_impact"] if ev else None
    except Exception:  # noqa: BLE001 - review aid only
        return None


def _llm_failed(r: dict) -> bool:
    return any("LLM call failed" in str(t.get("rejected") or "") for t in (r.get("templates") or {}).values())


def screen_history(svc, end, weeks: int = 4, earlier: int = 2, progress=print) -> None:
    """Screen (and archive) the same weekday and time in the previous weeks and the earlier periods of the same day,
    so that the Red diagnoses can say whether the condition recurs (persistence.py). Stored runs are reused."""
    from datetime import timedelta
    from ..timewin import period_ending
    period = period_ending(end, svc.settings.rules)
    ends = [period.end - timedelta(days=7 * k) for k in range(1, weeks + 1)]
    ends += [period.end - timedelta(minutes=period.minutes * j) for j in range(1, earlier + 1)]
    for e in ends:
        try:
            svc.screen(e)
        except Exception as exc:  # noqa: BLE001 - a missing period is reported as not screened
            progress(f"  history period ending {e:%Y-%m-%d %H:%M} UTC not screened ({type(exc).__name__}: {exc})")


def run(svc, periods: list[tuple[str, str]], out_dir, amber_speed: bool = True, resume: bool = False,
        progress=print, rescreen: bool = False, persistence: bool = False, llm_diagnosis: bool = False,
        only: list[str] | None = None) -> Path:
    """only: report these sites alone (every period; the screening still covers the network), and write by_site.md
    with each site's category and report in every period, for a review of chosen sites (3 Dec 2026)."""
    only = [str(x) for x in only] if only else None
    by_site: dict[str, list[str]] = {x: [] for x in only or []}
    batch = Path(out_dir) / "report_audit" / datetime.now().strftime("%Y%m%d_%H%M")
    batch.mkdir(parents=True, exist_ok=True)
    index = batch / "index.csv"
    rows, counts, verdicts = [], {}, Counter()
    details = (batch / "details.jsonl").open("w", encoding="utf-8")
    red_details = []
    from . import llm_diagnosis as lld
    dx_rows = []
    dx_file = (batch / "llm_diagnosis.jsonl").open("w", encoding="utf-8") if llm_diagnosis else None
    with index.open("w", newline="", encoding="utf-8-sig") as fh:            # utf-8-sig: opens cleanly in Excel
        writer = csv.DictWriter(fh, fieldnames=COLUMNS)
        writer.writeheader()
        for label, end in periods:
            if persistence:
                progress(f"{label}: screening the previous 4 weeks and the 2 earlier periods for the history")
                screen_history(svc, end, progress=progress)
            view = svc.screen(end, force=rescreen)
            run_id = view["run_id"]
            p = svc.store.get_run(run_id)["payload"]
            folder = batch / _slug(label)
            folder.mkdir(exist_ok=True)
            by_cat = Counter(s["category"] for s in p["sites"])
            counts[label] = (p["period"]["local"], run_id, by_cat)
            progress(f"{label}: {p['period']['local']} run {run_id} - Red {by_cat[RED]}, "
                     f"Amber {by_cat['amber_traffic'] + by_cat['amber_signal']}")

            red = [f"# {label} - Red reports", "", f"Run `{run_id}` - **{p['period']['local']}**", ""]
            dx = [f"# {label} - LLM diagnosis beside the current report", "", f"Run `{run_id}` - **{p['period']['local']}**",
                  "", "A: the current report (code diagnosis, LLM wording). B: the LLM's own diagnosis from the numbered "
                  "facts of the same click, verified by code (citations, numbers, no certain cause, at most 3 checks).",
                  ""]
            reds = [s for s in p["sites"] if s["category"] == RED and (not only or s["site"] in only)]
            if only:
                cats = {s["site"]: s for s in p["sites"]}
                for x in only:
                    s = cats.get(x)
                    if s is None:
                        by_site[x] += [f"### {label}: not in the run", ""]
                    elif s["category"] != RED and s["category"] not in AMBERS:
                        why = [f"- Why: {r}" for r in s.get("reasons") or []] + [f"- Note: {n}" for n in s.get("notes") or []]
                        by_site[x] += [f"### {label}: {s.get('label') or s['category']}", ""] + why + ([""] if why else [])
            for k, s in enumerate(reds, 1):
                try:
                    r = svc.diagnose(run_id, s["site"], reuse=resume)
                    if resume and svc.llm and _llm_failed(r):        # a saved report whose LLM call failed: redo it
                        r = svc.diagnose(run_id, s["site"], reuse=False)
                except Exception as exc:  # noqa: BLE001 - one site never stops the batch
                    red += [f"## SCATS {s['site']} - report failed: {type(exc).__name__}: {exc}", "", "---", ""]
                    continue
                md = r["report"]["markdown"].replace("\n### ", "\n#### ").replace("\n## ", "\n### ")
                red += ["## " + md[2:] if md.startswith("# ") else md, ""]
                if only:
                    by_site[s["site"]] += [f"### {label}: Red", "", md.split("\n", 1)[-1].replace("\n### ", "\n#### "), ""]
                rejected = [f"{t['template_id']}: {t['rejected']}" for t in (r.get("templates") or {}).values() if t.get("rejected")]
                rejected += [f"{t['template_id']} LLM-led diagnosis not used (code reading shown): {t['led_rejected']}"
                             for t in (r.get("templates") or {}).values() if t.get("led_rejected")]
                red += [f"- LLM answer not used (code wording shown) - {x}" for x in rejected] + ["", "---", ""]
                d002 = (r.get("templates") or {}).get("D002")
                row = _row(label, p, run_id, s, d002, r.get("link_speed"), r.get("templates") or {})
                d = detail(label, p, run_id, s, r, r.get("link_speed"))
                d["length"] = report_length(r)
                red_details.append(d)
                if llm_diagnosis:
                    x = lld.diagnose(svc.llm, s, r)
                    dx += lld.markdown(s, r, x)
                    row_dx = {"period": label, "site": s["site"], "current_words": d["length"]["diagnosis_words"], **x}
                    dx_rows.append(row_dx)
                    dx_file.write(json.dumps(row_dx, default=str) + "\n")
                details.write(json.dumps(d, default=str) + "\n")
                writer.writerow(row)
                rows.append(row)
                verdicts[(label, row["q5_verdict"])] += 1
                if k % 10 == 0:
                    progress(f"  Red {k}/{len(reds)}")
                    fh.flush()
            (folder / "red.md").write_text("\n".join(red), encoding="utf-8")
            if llm_diagnosis:
                (folder / "llm_diagnosis.md").write_text("\n".join(dx), encoding="utf-8")
                (folder / "llm_diagnosis.html").write_text(examples.to_html("\n".join(dx), f"{label} - LLM diagnosis"),
                                                           encoding="utf-8")
            (folder / "red.html").write_text(examples.to_html("\n".join(red), f"{label} - Red reports"), encoding="utf-8")

            amber = [f"# {label} - Amber evidence", "", f"Run `{run_id}` - **{p['period']['local']}**", ""]
            ambers = [s for s in p["sites"] if s["category"] in AMBERS and (not only or s["site"] in only)]
            for k, s in enumerate(ambers, 1):
                speed = None
                if amber_speed:
                    try:
                        speed = svc.site_evidence(run_id, s["site"]).get("link_speed")
                    except Exception as exc:  # noqa: BLE001
                        amber += [f"- SCATS {s['site']}: link speed failed ({type(exc).__name__})"]
                amber += examples._evidence(s) + examples._speed(speed) + ["---", ""]
                if only:
                    by_site[s["site"]] += [f"### {label}: {s.get('label') or s['category']}", ""] + \
                        [x.replace("## ", "#### ", 1) if x.startswith("## ") else x for x in examples._evidence(s)] + [""]
                row = _row(label, p, run_id, s, None, speed, {})
                details.write(json.dumps(detail(label, p, run_id, s, None, speed), default=str) + "\n")
                writer.writerow(row)
                rows.append(row)
                if k % 50 == 0:
                    progress(f"  Amber {k}/{len(ambers)}")
                    fh.flush()
            for s in p["sites"]:                               # every other site, for network-wide distributions
                if only and s["site"] not in only:
                    continue
                if s["category"] != RED and s["category"] not in AMBERS:
                    details.write(json.dumps(detail(label, p, run_id, s, None, None), default=str) + "\n")
            (folder / "amber.md").write_text("\n".join(amber), encoding="utf-8")
            (folder / "amber.html").write_text(examples.to_html("\n".join(amber), f"{label} - Amber evidence"), encoding="utf-8")
    details.close()
    if only:
        page = ["# Chosen sites in every period", ""]
        for x in only:
            reds_n = sum(1 for line in by_site[x] if line.startswith("### ") and line.endswith(": Red"))
            page += [f"## SCATS {x} - Red in {reds_n} of {len(periods)} periods", ""] + by_site[x] + ["---", ""]
        (batch / "by_site.md").write_text("\n".join(page), encoding="utf-8")
        (batch / "by_site.html").write_text(examples.to_html("\n".join(page), "Chosen sites in every period"),
                                            encoding="utf-8")
    if dx_file:
        dx_file.close()
    (batch / "summary.md").write_text(summary(counts, rows, verdicts, svc) + readings_summary(red_details)
                                      + length_summary(red_details) + coordination_summary(red_details)
                                      + ("\n" + lld.summary(dx_rows) if dx_rows else ""),
                                      encoding="utf-8")
    (batch / "summary.html").write_text(examples.to_html((batch / "summary.md").read_text(encoding="utf-8"),
                                                         "Report audit - summary"), encoding="utf-8")
    write_index(batch, [(label, _slug(label), counts[label]) for label, _ in periods])
    from . import bundle                                 # one file to send on its own (4 Dec 2026)
    bundle.save(batch)
    return batch


def _words(text) -> int:
    return len(re.findall(r"[A-Za-z0-9][\w.%/-]*", str(text or "")))


def report_length(r: dict) -> dict:
    """How long a Red report reads: words per part of the diagnosis, evidence statements, checks, TomTom text."""
    t = r.get("templates") or {}
    a1 = (t.get("D001") or {}).get("answer") or {}
    a2 = (t.get("D002") or {}).get("answer") or {}
    parts = {"data": 0, "main": 0, "other": 0}
    for line in str(a1.get("diagnosis") or "").split("\n"):
        key = "data" if line.startswith("What the data show") else "main" if line.startswith("Most likely") else \
            "other" if line.startswith("Other readings") else None
        if key:
            parts[key] = _words(line)
    return {"diagnosis_words": sum(parts.values()), **{f"{k}_words": v for k, v in parts.items()},
            "evidence_items": len(a1.get("supporting_evidence") or []), "checks": len(a1.get("suggested_checks") or []),
            "check_words": sum(_words(c) for c in a1.get("suggested_checks") or []),
            "tomtom_words": _words(a2.get("road_user_impact")),
            "report_words": _words((r.get("report") or {}).get("markdown"))}


def coordination_summary(reds: list[dict]) -> str:
    """How many Red reports had the subsystem_status files, why the others did not, and the relations they gave."""
    cs = [((r.get("d001") or {}).get("coordination")) for r in reds]
    cs = [c for c in cs if c]
    if not cs:
        return ""
    ok = [c for c in cs if c["available"]]
    why = Counter(c["reason"] for c in cs if not c["available"])
    rel = Counter(k for c in ok for k in c["relations"])
    lines = ["", "## Coordination (subsystem_status files)", "",
             f"- Available for {len(ok)} of {len(cs)} Red reports in a subsystem; with usual weeks: "
             f"{sum(1 for c in ok if c.get('weeks'))}."]
    lines += [f"- Not available: {k} ({n})" for k, n in why.most_common()]
    lines += [f"- Relation {k}: {n}" for k, n in rel.most_common()]
    po = [(r.get("d001") or {}).get("phase_ops") for r in reds if (r.get("d001") or {}).get("phase_ops")]
    if po:
        lines.append(f"- SCATS phase records available for {sum(1 for x in po if x['available'])} of {len(po)}; "
                     f"with usual weeks: {sum(1 for x in po if x['available'] and x.get('weeks'))}")
    rel2 = Counter(k.split(" (")[0] for r in reds for k in ((r.get("d001") or {}).get("patterns") or [])
                   if k.startswith(("phases_saturated", "queue_with_spare_green", "green_failure")))
    lines += [f"- Relation {k}: {n}" for k, n in rel2.most_common()]
    sm = [c.get("strategic") for c in cs if c.get("strategic")]
    if sm:
        lines.append(f"- strategic_monitor available for {sum(1 for x in sm if x['available'])} of {len(sm)}"
                     + "".join(f"; not available: {k} ({n})" for k, n in
                               Counter(x["reason"] for x in sm if not x["available"]).most_common()))
    return "\n".join(lines) + "\n"


def length_summary(reds: list[dict]) -> str:
    """Median length of the Red reports per period (to see what to shorten)."""
    from statistics import median
    from collections import defaultdict
    by = defaultdict(list)
    for d in reds:
        if d.get("length"):
            by[d["period"]].append(d["length"])
    if not by:
        return ""
    keys = [("report_words", "Whole report (words)"), ("diagnosis_words", "Diagnosis"), ("data_words", "What the data show"),
            ("main_words", "Most likely reading"), ("other_words", "Other readings"), ("evidence_items", "Evidence statements"),
            ("checks", "Checks"), ("check_words", "Check words"), ("tomtom_words", "TomTom text")]
    lines = ["", "## Red report length (median per report; max in brackets)", "",
             "| Period | " + " | ".join(name for _, name in keys) + " |", "|---" * (len(keys) + 1) + "|"]
    for period, ls in by.items():
        cell = lambda k: f"{median(x[k] for x in ls):.0f} ({max(x[k] for x in ls)})"
        lines.append(f"| {period} | " + " | ".join(cell(k) for k, _ in keys) + " |")
    return "\n".join(lines) + "\n"


def write_index(batch: Path, periods: list) -> None:
    """index.html: one page linking the summary and every period's Red and Amber pages, for browsing locally."""
    import html
    rows = []
    for label, slug, (local, run_id, by_cat) in periods:
        rows.append(f"<tr><td>{html.escape(label)}</td><td>{html.escape(local)}</td><td><code>{run_id}</code></td>"
                    f"<td><a href='{slug}/red.html'>Red ({by_cat[RED]})</a></td>"
                    f"<td><a href='{slug}/amber.html'>Amber ({by_cat['amber_traffic'] + by_cat['amber_signal']})</a></td>"
                    + (f"<td><a href='{slug}/llm_diagnosis.html'>LLM diagnosis</a></td>"
                       if (batch / slug / "llm_diagnosis.html").exists() else "<td>-</td>")
                    + "".join(f"<td>{by_cat[c]}</td>" for c in ("normal", "grey", "detector_health_issue")) + "</tr>")
    page = ("<!doctype html><meta charset='utf-8'><title>Report audit</title>"
            "<style>body{font-family:system-ui,sans-serif;margin:24px;max-width:1100px}table{border-collapse:collapse}"
            "td,th{border:1px solid #ccc;padding:6px 10px;text-align:left}th{background:#1F3864;color:#fff}</style>"
            f"<h1>Report audit {html.escape(batch.name)}</h1><p><a href='summary.html'>Summary</a> · "
            "<a href='report_bundle.html'>Everything in one file (to send)</a> · "
            "<a href='index.csv'>index.csv</a> (one row per Red/Amber site)</p><table><tr><th>Period</th><th>Local time"
            "</th><th>Run</th><th>Red reports</th><th>Amber pages</th><th>LLM diagnosis</th><th>Normal</th><th>Grey</th><th>Detector health</th>"
            "</tr>" + "".join(rows) + "</table>")
    (batch / "index.html").write_text(page, encoding="utf-8")


def readings_summary(reds: list[dict]) -> str:
    """How the Red diagnoses read across the batch: which reading leads and how strongly, how often the evidence is
    close, what the readings had to work with, and how often the LLM wording was used and why it was not."""
    reds = [d for d in reds if d.get("d001")]
    if not reds:
        return ""
    from collections import defaultdict
    lines = ["", "## Red diagnoses: readings", "",
             "| Period | Red | Leading reading (strength) | Close to the second | Quarter-hour data | Phase shares solved | "
             "Subsystem state read | History (2+ weeks screened) | Recurring (2+ weeks Red/Amber) | LLM wording used |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    by = defaultdict(list)
    for d in reds:
        by[d["period"]].append(d["d001"])
    reasons = Counter()
    for period, ds in by.items():
        lead = Counter(f"{x['readings'][0]['key']} ({x['readings'][0]['strength']})" if x.get("readings") else "none"
                       for x in ds)
        close = 0
        for x in ds:
            r = x.get("readings") or []
            gap = ((r[0]["score"] - r[1]["score"]) if len(r) > 1 and r[0].get("score") is not None
                   else (r[0]["for"] - r[0]["against"]) - (r[1]["for"] - r[1]["against"]) if len(r) > 1 else 99)
            if len(r) > 1 and r[0]["strength"] == r[1]["strength"] and gap <= 1:
                close += 1
        n = len(ds)
        pct = lambda k: f"{k} ({k / n:.0%})"
        lines.append(f"| {period} | {n} | " + "; ".join(f"{k}: {v}" for k, v in lead.most_common()) + f" | {pct(close)} | "
                     f"{pct(sum(bool(x.get('quarter_view')) for x in ds))} | "
                     f"{pct(sum(isinstance(x.get('phase_shares'), int) and x['phase_shares'] > 0 for x in ds))} "
                     f"(mixed splits {sum(x.get('phase_shares') == 'mixed' for x in ds)}) | "
                     f"{pct(sum(bool((x.get('subsystem') or {}).get('status')) for x in ds))} | "
                     f"{pct(sum(((x.get('history') or {}).get('weeks_screened') or 0) >= 2 for x in ds))} | "
                     f"{pct(sum(((x.get('history') or {}).get('weeks_flagged') or 0) >= 2 for x in ds))} | "
                     f"{pct(sum(str(x.get('generated_by') or '').startswith('llm') for x in ds))} |")
        for x in ds:
            if x.get("rejected"):
                for part in str(x["rejected"]).split("; "):
                    reasons[re.sub(r"[:(].*", "", part).strip()] += 1
    if reasons:
        lines += ["", "LLM answers not used, by reason:", ""] + [f"- {k}: {v}" for k, v in reasons.most_common()]
    return "\n".join(lines) + "\n"


def summary(counts: dict, rows: list[dict], verdicts: Counter, svc) -> str:
    order = ["red", "amber_traffic", "amber_signal", "grey", "detector_health", "normal"]
    lines = ["# Report audit - summary", "",
             f"Wording: {'LLM (' + str(getattr(svc.llm, 'model', '') or 'host client') + '), code where rejected' if svc.llm else 'code only'}", "",
             "| Period | Local time | Run | " + " | ".join(CATEGORIES[c] for c in order) + " |",
             "|---" * (3 + len(order)) + "|"]
    for label, (local, run_id, c) in counts.items():
        lines.append(f"| {label} | {local} | `{run_id}` | " + " | ".join(str(c[x]) for x in order) + " |")
    lines += ["", "## Q5 (Red) verdicts", "", "| Period | Verdict | Sites |", "|---|---|---|"]
    lines += [f"| {lab} | {v} | {n} |" for (lab, v), n in sorted(verdicts.items())]
    lines += ["", "## Review flags (Red + Amber)", "", "| Period | Category | Flag | Sites |", "|---|---|---|---|"]
    tally = Counter((r["period"], r["category"], f) for r in rows for f in r["flags"].split())
    lines += [f"| {p} | {c} | {f} | {n} |" for (p, c, f), n in sorted(tally.items())]
    rejected = sum(bool(r["llm_rejected"]) for r in rows)
    lines += ["", f"LLM answers not used (code wording shown instead): {rejected}", "",
              "Flags point at what deserves a look; they change nothing in the screening. index.csv has one row per site."]
    return "\n".join(lines) + "\n"
