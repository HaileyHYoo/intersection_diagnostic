"""D002 (Q5): TomTom road-user performance for the same 30-minute period, compared with the SCATS findings.

Code computes every number, the rankings and the agreement:

    approach delay    mean ApproachDelaySec over the observed quarter-hours   (InfluxDB IntersectionTurnKpi)
    control delay     SampleCount-weighted ControlDelaySec over the approach's movements
    multi-stop rate   SampleCount-weighted MultiStopRate
    movements         per exit, named left / through / right / u_turn from the mapping's travel directions
    queue length      mean of the per-minute queue in the period, and its maximum
                      (Junction Analytics archive; only when rules tomtom.api_enabled)

An approach is adequately observed when it has records in both quarter-hours (tomtom.adequate_quarters); its
queue when at least tomtom.queue_min_minutes minutes have a value. Only adequately observed approaches are
ranked. TomTom approaches are matched to the screening approaches through the ApproachId -> EGRESS link
mapping. A SCATS-identified approach agrees when it has the greatest delay or the longest queue, disagrees
when it is observed without either, and has insufficient coverage when it is not observed. The site verdict
(methodology owner's review, 3 Nov 2026): agreement when every SCATS-identified approach agrees, partial
agreement when some do and others disagree or are not covered, disagreement when none agrees and at least one
is observed, insufficient coverage when none is observed. TomTom shows road-user impact, never its cause.
"""
from __future__ import annotations

import json
from collections import defaultdict
from statistics import mean

from .. import layout
from .. import llm as llm_mod
from ..series import Aligner
from ..stats import ABNORMAL
from ..timewin import Period
from ..tomtom_map import movement
from . import definition
from .d001 import approach_label, r1

TEMPLATE = "D002"
UNAVAILABLE = "TomTom confirmation unavailable for this intersection or analysis period."
AGREE, DISAGREE, NO_COVERAGE = "agreement", "disagreement", "insufficient coverage"
DEFAULT_NOTE = "all mapped approaches observed in both quarter-hours"
PARTIAL = "partial agreement"           # site level only: some SCATS-identified approaches agree, others do not


DELAY_FIELDS = {"approach_delay", "control_delay"}

def scats_approaches(site: dict) -> dict[str, dict]:
    """{link: {approach, findings}} for the approaches the screening flagged, Q1 first."""
    out = {}
    for a in site["q1"]["approaches"]:
        if a["status"] == ABNORMAL:
            out.setdefault(a["link"], {"approach": approach_label(a), "findings": []})["findings"].append(
                f"Q1 {a['direction'].lower()}")
    for a in site["q3"]["components"]["phase_service"]["approaches"]:
        if a["status"] == ABNORMAL:
            out.setdefault(a["link"], {"approach": approach_label(a), "findings": []})["findings"].append(
                f"Q3C abnormal_{a['direction'].lower()}")
    return out


def _weighted(pairs):
    if not pairs:
        return None
    total = sum(w for _, w in pairs)
    return sum(v * w for v, w in pairs) / total if total else mean(v for v, _ in pairs)


def _queue(source, site: str, period: Period, rules: dict) -> tuple[dict, str]:
    """({tomtom approach: {mean, max, minutes}}, status text)."""
    try:
        rows = source.tomtom_queue(site, period.start, period.end)
    except Exception as exc:  # noqa: BLE001 - the queue is optional evidence; the reason is reported
        return {}, "unavailable - " + str(exc)
    per_minute = defaultdict(dict)
    for r in rows:
        minute = r["time"].replace(second=0, microsecond=0)
        per_minute[r["approach"]][minute] = max(per_minute[r["approach"]].get(minute, 0.0), r["queue_m"])
    out = {a: {"mean_m": mean(v.values()), "max_m": max(v.values()), "minutes": len(v)} for a, v in per_minute.items() if v}
    return out, "available" if out else "unavailable - the queue archive returned no rows for this period"


def _street(name) -> str:
    return " ".join(str(name or "").lower().split())


def resolve_stubs(approaches: dict, names: dict) -> dict[str, str]:
    """{TomTom approach: site EGRESS link} for approaches the mapping file ties to a link upstream of the site's
    approach link (stub_hops > 0; the approach link itself is a short stub). Such an approach is the site's
    approach on the same street when exactly one approach of the site on that street has no other TomTom
    approach; otherwise it stays unmatched (never guessed)."""
    taken = {info.get("link") for info in approaches.values() if info.get("link") in names}
    out = {}
    for approach_id, info in approaches.items():
        if info.get("link") in names or not info.get("stub_hops") or not info.get("street"):
            continue
        candidates = [l for l, row in names.items() if l not in taken and _street(row.get("street")) == _street(info["street"])]
        if len(candidates) == 1:
            out[approach_id] = candidates[0]
            taken.add(candidates[0])
    return out


POOLED = ("approach_delay", "control_delay", "stops", "stop_rate", "multi_stop_rate")


def aggregate(rows: list[dict], period: Period, rules: dict, label: str = "end") -> dict[str, dict]:
    """{TomTom approach: values for the period} from the 15-minute movement records (IntersectionTurnKpi).

    Each record is the mean over the probe vehicles of one movement (approach -> exit) in one quarter-hour, with
    their number in SampleCount. An approach's value is the mean over all its observed vehicles: the records pooled
    by SampleCount, over its movements and both quarter-hours (decision with the methodology owner, 20 Nov 2026;
    tomtom.delay_mean "sample_weighted"). "plain" gives every record the same weight (the chatbot's tomtom/los.py).
    A negative delay counts as 0 before pooling. A record without SampleCount weighs 1."""
    tt = rules["tomtom"]
    weighted = tt.get("delay_mean", "sample_weighted") == "sample_weighted"
    aligner = Aligner(rules["alignment"])
    ends = set(period.interval_ends(15))
    series = defaultdict(list)
    for r in rows:
        series[(r["approach"], r["exit"], r["field"])].append((r["time"], r["value"]))
    aligned = {k: {t: v for t, v in aligner.align(points, 15, label).items() if t in ends} for k, points in series.items()}
    if tt.get("negative_delay", "zero") == "zero":                     # the chatbot's delay_policy: faster than
        aligned = {k: ({t: max(v, 0.0) for t, v in s.items()} if k[2] in DELAY_FIELDS else s)   # free flow = no delay
                   for k, s in aligned.items()}
    acc = defaultdict(lambda: {"sums": defaultdict(lambda: [0.0, 0.0]), "quarters": defaultdict(set), "vehicles": 0.0,
                               "movements": defaultdict(lambda: {"sums": defaultdict(lambda: [0.0, 0.0]), "vehicles": 0.0})})
    for (approach, exit_id, field), s in aligned.items():
        if field not in POOLED:
            continue
        counts = aligned.get((approach, exit_id, "sample_count"), {})
        a, mv = acc[approach], acc[approach]["movements"][exit_id]
        for t, v in s.items():
            n = counts.get(t)
            w = (n if n and n > 0 else 1.0) if weighted else 1.0
            for target in (a, mv):
                target["sums"][field][0] += w * v
                target["sums"][field][1] += w
            a["quarters"][field].add(t)
            if field == "control_delay":
                vehicles = n if n and n > 0 else 0
                a["vehicles"] += vehicles
                mv["vehicles"] += vehicles
    pooled = lambda sums, f, d=1: round(sums[f][0] / sums[f][1], d) if sums[f][1] else None
    out = {}
    for approach, a in acc.items():
        out[approach] = {"approach_delay_s": pooled(a["sums"], "approach_delay"),
                         "control_delay_s": pooled(a["sums"], "control_delay"),
                         "stops_per_vehicle": pooled(a["sums"], "stops", 2),
                         "stop_rate": pooled(a["sums"], "stop_rate", 2),
                         "multi_stop_rate": pooled(a["sums"], "multi_stop_rate", 3),
                         "vehicles": int(round(a["vehicles"])),
                         "quarters_by": {f: len(a["quarters"][f]) for f in DELAY_FIELDS},
                         "movements": {e: {"control_delay_s": pooled(m["sums"], "control_delay"),
                                           "approach_delay_s": pooled(m["sums"], "approach_delay"),
                                           "stops_per_vehicle": pooled(m["sums"], "stops", 2),
                                           "vehicles": int(round(m["vehicles"]))}
                                       for e, m in a["movements"].items() if m["sums"]["control_delay"][1]}}
    return out


USUAL = ("approach_delay_s", "control_delay_s", "stops_per_vehicle", "queue_mean_m", "multi_stop_rate")


def reference(source, site: str, period: Period, rules: dict, label: str = "end") -> dict:
    """The usual TomTom values of the site: each measure in each reference week of the screening (same weekday and
    slot, holidays left out; timewin.reference_periods), and the median of the weeks that have a value, shown when
    at least tomtom.reference_min_weeks (2) weeks have one (methodology owner, 20 Nov 2026). Read on the click,
    one small query per week; the queue history is one archive call per week (tomtom.queue_reference)."""
    from statistics import median
    from ..timewin import reference_periods
    tt = rules["tomtom"]
    need = tt.get("reference_min_weeks", 2)
    weeks, _ = reference_periods(period, rules)
    per = defaultdict(lambda: defaultdict(list))            # approach -> measure -> weekly values
    site_per = defaultdict(list)
    errors = []
    for p in weeks:
        try:
            for ap, v in aggregate(source.tomtom_turn_kpi(site, p.start, p.end), p, rules, label).items():
                for m in ("approach_delay_s", "control_delay_s", "stops_per_vehicle", "multi_stop_rate"):
                    if v[m] is not None:
                        per[ap][m].append(v[m])
                if v["vehicles"]:
                    per[ap]["vehicles"].append(v["vehicles"])
            rows = source.tomtom_site_kpi(site, p.start, p.end)
            for f in ("control_delay", "stops", "speed"):
                vals = [max(float(r["value"]), 0.0) if f == "control_delay" else float(r["value"])
                        for r in rows if r["field"] == f and r.get("value") is not None]
                if vals:
                    site_per[f].append(mean(vals))
        except Exception as exc:  # noqa: BLE001 - the usual values are supplementary
            errors.append(f"{p.label()}: {type(exc).__name__}")
        if tt.get("queue_reference", True):
            q, status = _queue(source, site, p, rules)
            for ap, v in q.items():
                if v["minutes"] >= tt["queue_min_minutes"]:
                    per[ap]["queue_mean_m"].append(v["mean_m"])
    usual = lambda vals, d=1: round(median(vals), d) if len(vals) >= need else None
    return {"weeks_read": len(weeks), "min_weeks": need, "errors": errors,
            "approaches": {ap: {**{m: usual(v[m], {"stops_per_vehicle": 2, "multi_stop_rate": 3}.get(m, 1)) for m in USUAL},
                                "weeks": {m: len(v[m]) for m in USUAL},
                                "vehicles_median": round(median(v["vehicles"])) if v["vehicles"] else None}
                           for ap, v in per.items()},
            "site": {f: {"usual": usual(v, 2), "weeks": len(v)} for f, v in site_per.items()}}


def measure(source, site: dict, period: Period, rules: dict) -> dict:
    mapping = source.tomtom_mapping(site["site"])
    feed = source.schema["influx"]["sources"]["tomtom_turn_kpi"] if hasattr(source, "schema") else {}
    label = feed.get("timestamp_label", "end")
    current = aggregate(source.tomtom_turn_kpi(site["site"], period.start, period.end), period, rules, label)

    names = {a["link"]: a for a in site["q1"]["approaches"] + site["q1"].get("not_evaluated", [])}
    names.update({a["link"]: a for a in site["q3"]["components"]["phase_service"]["approaches"]})
    tt = rules["tomtom"]
    metric = tt.get("delay_metric", "control_delay")
    queue, queue_status = _queue(source, site["site"], period, rules)
    min_minutes = rules["tomtom"]["queue_min_minutes"]
    approaches, exits = mapping.get("approaches", {}), mapping.get("exits", {})
    ref = reference(source, site["site"], period, rules, label) if (approaches or current) else \
        {"weeks_read": 0, "min_weeks": tt.get("reference_min_weeks", 2), "errors": [], "approaches": {}, "site": {}}
    via_stub = resolve_stubs(approaches, names)
    out = []
    for approach_id in sorted(set(current) | set(queue)):
        a, info = current.get(approach_id) or {}, approaches.get(approach_id, {})
        mapped_link = info.get("link")
        link = via_stub.get(approach_id, mapped_link)
        on_site = link in names                         # one of the site's screened (EGRESS) approaches
        base = names.get(link, {"link": link, "street": info.get("street"), "bound": info.get("direction")})
        label_ = approach_label(base) if on_site else \
            f"{info.get('street') or 'TomTom approach'} ({(info.get('direction') or '?').lower()}bound, link {link})"
        q = queue.get(approach_id)
        movements = []
        for exit_id, mv in sorted((a.get("movements") or {}).items()):
            out_arm = exits.get(exit_id, {})
            turn = movement(info.get("direction"), out_arm.get("direction"))
            movements.append({"exit": exit_id, "movement": turn or "unknown", "to_street": out_arm.get("street"),
                              "to_direction": out_arm.get("direction"), **mv})
        quarters_by = a.get("quarters_by") or {m: 0 for m in DELAY_FIELDS}
        quarters = quarters_by.get(metric, 0)
        usual = ref["approaches"].get(approach_id, {})
        out.append({"tomtom_approach": approach_id, "link": link, "mapped": link is not None, "on_site": on_site,
                    "mapped_link": mapped_link, "via_stub": approach_id in via_stub,
                    "stub_hops": info.get("stub_hops", 0),
                    "approach": label_ if link else f"TomTom approach {approach_id} (not mapped)",
                    "delay_s": a.get("control_delay_s") if metric == "control_delay" else a.get("approach_delay_s"),
                    "approach_delay_s": a.get("approach_delay_s"), "control_delay_s": a.get("control_delay_s"),
                    "stops_per_vehicle": a.get("stops_per_vehicle"), "stop_rate": a.get("stop_rate"),
                    "multi_stop_rate": a.get("multi_stop_rate"), "vehicles": a.get("vehicles", 0),
                    "quarters_observed": quarters,
                    "adequate": quarters >= tt["adequate_quarters"],
                    "quarters_by": quarters_by,
                    "queue_mean_m": r1(q["mean_m"]) if q else None, "queue_max_m": r1(q["max_m"]) if q else None,
                    "queue_minutes": q["minutes"] if q else 0,
                    "queue_adequate": bool(q) and q["minutes"] >= min_minutes,
                    "usual": {m: usual.get(m) for m in USUAL}, "usual_weeks": usual.get("weeks") or {m: 0 for m in USUAL},
                    "usual_vehicles": usual.get("vehicles_median"),
                    "movements": movements})
    # The mapping file can tie two TomTom approaches to one link (seen at SCATS 4566); each is named by its
    # TomTom approach ID as well, so the two rows can be told apart. Nothing is merged or re-assigned.
    per_link = defaultdict(list)
    for r in out:
        if r["link"]:
            per_link[r["link"]].append(r)
    for link, same in per_link.items():
        if len(same) > 1:
            for r in same:
                tag = f"TomTom approach {r['tomtom_approach']}"
                r["approach"] = (r["approach"][:-1] + f", {tag})") if r["approach"].endswith(")") else f"{r['approach']} ({tag})"
                r["shares_link"] = True
    out.sort(key=lambda r: -(r["delay_s"] if r["delay_s"] is not None else -1))
    site_rows = source.tomtom_site_kpi(site["site"], period.start, period.end)
    site_now = {}
    for f in ("control_delay", "stops", "speed"):
        vals = [max(float(r["value"]), 0.0) if f == "control_delay" else float(r["value"])
                for r in site_rows if r["field"] == f and r.get("value") is not None]
        site_now[f] = round(mean(vals), 2) if vals else None
    return {"approaches": out, "mapping_size": len(approaches), "queue_status": queue_status, "delay_metric": metric,
            "ranked_delays": tt.get("ranked_delays", [metric]), "adequate_quarters": tt["adequate_quarters"],
            "site_control_delay_s": r1(site_now["control_delay"]) if site_now["control_delay"] is not None else None,
            "site": {f: {"now": site_now[f], **ref["site"].get(f, {"usual": None, "weeks": 0})} for f in site_now},
            "reference": {"weeks_read": ref["weeks_read"], "min_weeks": ref["min_weeks"], "errors": ref["errors"]}}


DELAY_NAMES = {"control_delay": "control delay", "approach_delay": "approach delay"}
CAVEAT = "Highest among the observed approaches does not mean historically abnormal delay."
FINDINGS = {"Q1 high": "volume above its normal range", "Q1 low": "volume below its normal range",
            "Q3C abnormal_high": "phase service above its normal range",
            "Q3C abnormal_low": "phase service below its normal range"}


def _delay(a: dict, metric: str):
    return a["control_delay_s"] if metric == "control_delay" else a["approach_delay_s"]


def compare(measured: dict, flagged: dict[str, dict]) -> dict:
    """Rank the adequately observed approaches by each delay in ranked_delays (decision: control and approach
    delay) and by queue; a SCATS-identified approach agrees when it has the greatest of any of them."""
    rows = measured["approaches"]
    primary = measured.get("delay_metric", "control_delay")
    metrics = measured.get("ranked_delays") or [primary]
    need = measured.get("adequate_quarters", 2)
    seen = lambda a, m: bool(a and a["link"] and _delay(a, m) is not None
                             and a.get("quarters_by", {}).get(m, a["quarters_observed"]) >= need)
    tops = {m: max((a for a in rows if seen(a, m)), key=lambda a, m=m: _delay(a, m), default=None) for m in metrics}
    queue_rank = sorted((a for a in rows if a["queue_adequate"] and a["link"]), key=lambda a: -a["queue_mean_m"])
    top_queue = queue_rank[0] if queue_rank else None
    queue_known = measured["queue_status"] == "available"
    by_link = {}
    for a in sorted((a for a in rows if a["link"]), key=lambda a: not a.get("adequate", True)):
        by_link.setdefault(a["link"], a)                 # one row per link: an adequately observed one first
    per_approach = []
    for link, f in flagged.items():
        a = by_link.get(link)
        largest_by = {m: (bool(tops[m] and tops[m]["link"] == link) if seen(a, m) else None) for m in metrics}
        delay_seen = any(v is not None for v in largest_by.values())
        largest_delay = any(largest_by.values()) if delay_seen else None
        largest_queue = (bool(top_queue and top_queue["link"] == link) if a and a["queue_adequate"] else None) if queue_known else None
        # Observed by delay or by queue: an approach whose queue was adequately observed but is not the longest
        # disagrees, rather than lacking coverage (seen live, 10 Nov 2026: queue 30 of 30 minutes, delay 15 of 30).
        observed = delay_seen or largest_queue is not None
        if largest_delay or largest_queue:
            verdict = AGREE
        elif observed:
            verdict = DISAGREE
        else:
            verdict = NO_COVERAGE
        per_approach.append({"link": link, "approach": f["approach"], "scats_findings": f["findings"], "observed": observed,
                             "has_largest_delay": largest_delay, "largest_by_delay": largest_by,
                             "has_largest_queue": largest_queue, "agreement": verdict})
    overall = site_verdict([p["agreement"] for p in per_approach])
    top = lambda m: {"approach": tops[m]["approach"], "link": tops[m]["link"], "metric": m,
                     "delay_s": _delay(tops[m], m)} if tops.get(m) else None
    return {"agreement": overall, "per_approach": per_approach,
            "greatest_delay": top(primary) if primary in tops else None,
            "greatest_delays": {m: top(m) for m in metrics},
            "longest_queue": {"approach": top_queue["approach"], "link": top_queue["link"],
                              "queue_mean_m": top_queue["queue_mean_m"]} if top_queue else None,
            "uncovered_scats_approaches": [p["approach"] for p in per_approach if not p["observed"]]}


def site_verdict(verdicts: list[str]) -> str:
    if verdicts and all(v == AGREE for v in verdicts):
        return AGREE
    if AGREE in verdicts:
        return PARTIAL
    return DISAGREE if DISAGREE in verdicts else NO_COVERAGE


def coverage(rows: list[dict], flagged: dict[str, dict], queue_status: str, period_minutes: int = 30,
             quarters: int = 2) -> dict:
    """How much of the 30 minutes TomTom delay and queue cover on each SCATS-identified approach."""
    by_link = {}
    for a in sorted((a for a in rows if a["link"]), key=lambda a: not a.get("adequate", True)):
        by_link.setdefault(a["link"], a)                 # one row per link: an adequately observed one first
    parts, full = [], True
    queue = queue_status == "available"
    for link, f in flagged.items():
        a = by_link.get(link)
        delay_q = a["quarters_observed"] if a else 0
        queue_m = a["queue_minutes"] if a else 0
        step = period_minutes // quarters                  # minutes per stored turn record (15)
        part = f"{f['approach']}: delay in {delay_q * step} of {period_minutes} minutes"
        if queue:
            part += f", queue in {queue_m} of {period_minutes} minutes"
            full = full and queue_m >= period_minutes
        full = full and delay_q >= quarters
        parts.append(part)
    if not flagged:
        statement = "No SCATS-identified approach to compare."
    elif full and queue:
        statement = "Delay and queue are available for the full 30 minutes on every SCATS-identified approach."
    else:
        statement = "SCATS-identified approaches: " + "; ".join(parts) + "."
        if not queue:
            statement += " Junction Analytics queue: " + queue_status + "."
    return {"per_approach": parts, "full_period": bool(flagged) and full and queue, "statement": statement}


def _per_approach_sentence(p: dict) -> str:
    """One SCATS-identified approach against the TomTom rankings (methodology 13: report any mismatch)."""
    if p["agreement"] == NO_COVERAGE:
        return f"{p['approach']}, identified by the SCATS screening, has no adequate TomTom coverage in this period."
    who = f"{p['approach']}, identified by the SCATS screening ({'; '.join(FINDINGS.get(f, f) for f in p['scats_findings'])}),"
    by = p.get("largest_by_delay") or {"delay": p["has_largest_delay"]}
    names = {m: "the greatest " + DELAY_NAMES.get(m, "delay") for m in by}
    has = [names[m] for m, v in by.items() if v]
    lacks = [names[m] for m, v in by.items() if v is False]
    if p["has_largest_queue"]:
        has.append("the longest queue")
    elif p["has_largest_queue"] is False:
        lacks.append("the longest queue")
    unknown = [] if p["has_largest_queue"] is not None else ["queue not known"]
    unknown += [DELAY_NAMES.get(m, "delay") + " not adequately observed" for m, v in by.items() if v is None]
    tail = f" ({'; '.join(unknown)})" if unknown else ""
    if has:
        return f"{who} has {_and(has)}" + (f" but not {_or(lacks)}" if lacks else "") + tail + "."
    return f"{who} has neither {_or(lacks, 'nor')}{tail}." if len(lacks) > 1 else f"{who} does not have {_or(lacks)}{tail}."


def _and(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _or(items: list[str], word: str = "or") -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + f" {word} " + items[-1]


def _vs(now, usual, unit: str, d: int = 1) -> str:
    """"44.6 s (usual 49.5 s)": no percentage, which reads absurdly against a usual near 0 ("6900% higher", 91 of 307
    Red reports in the review of 1 Dec 2026)."""
    text = f"{now:.{d}f}{unit}"
    return text if usual is None else f"{text} (usual {usual:.{d}f}{unit})"


def usual_line(ev: dict) -> str | None:
    """The SCATS-identified approaches and the whole junction against their usual values (code-written). The other
    approaches are in the TomTom table (shortened 1 Dec 2026)."""
    flagged = set((ev.get("scats_approaches") or {}).keys())
    parts, weeks = [], 0
    for a in ev.get("approaches") or []:
        if not a.get("link") or a["link"] not in flagged or (a.get("control_delay_s") is None and not a.get("queue_adequate")):
            continue
        u, w = a.get("usual") or {}, a.get("usual_weeks") or {}
        weeks = max(weeks, w.get("control_delay_s") or w.get("queue_mean_m") or 0)
        items = []
        if a.get("control_delay_s") is not None:
            items.append("control delay " + _vs(a["control_delay_s"], u.get("control_delay_s"), " s"))
        if a.get("stops_per_vehicle") is not None:
            items.append("stops per vehicle " + _vs(a["stops_per_vehicle"], u.get("stops_per_vehicle"), "", 2))
        if a.get("queue_adequate"):
            items.append("mean queue " + _vs(a["queue_mean_m"], u.get("queue_mean_m"), " m"))
        n = a.get("vehicles", 0)
        parts.append(f"{a['approach']} ({n} vehicle{'s' if n != 1 else ''}): " + ", ".join(items))
    site = ev.get("site") or {}
    whole = []
    for f, name, unit, d in (("control_delay", "control delay", " s", 1), ("stops", "stops per vehicle", "", 2),
                             ("speed", "speed", " km/h", 1)):
        v = site.get(f) or {}
        if v.get("now") is not None:
            whole.append(f"{name} " + _vs(v["now"], v.get("usual"), unit, d))
            weeks = max(weeks, v.get("weeks") or 0)
    if whole:
        parts.append("whole junction: " + ", ".join(whole))
    if not parts:
        return None
    return "Against usual: " + "; ".join(parts) + f" (usual = median of {weeks} reference weeks)."


def written(ev: dict) -> dict:
    if not ev["available"]:
        return {"road_user_impact": UNAVAILABLE, "agreement": NO_COVERAGE, "coverage": ev["coverage_note"]}
    comp = ev["comparison"]
    lines, largest, by = [], [], []
    tops = {m: t for m, t in (comp.get("greatest_delays") or {"x": comp["greatest_delay"]}).items() if t}
    longest = comp["longest_queue"]
    found = [(f"the greatest TomTom {DELAY_NAMES.get(t['metric'], 'delay')} ({t['delay_s']:.1f} s)", t)
             for t in tops.values()]
    if longest:
        found.append((f"the longest mean queue ({longest['queue_mean_m']:.1f} m)", longest))
    by_approach = {}
    for text, t in found:
        by_approach.setdefault(t["approach"], []).append(text)
    for approach, texts in by_approach.items():
        verb = "are all on" if len(texts) > 2 else "are both on" if len(texts) == 2 else "is on"
        sentence = f"{_and(texts)} among the adequately observed approaches {verb} {approach}."
        largest.append(sentence[0].upper() + sentence[1:])
    by = [_per_approach_sentence(p) for p in comp["per_approach"]]
    group = lambda v: [p["approach"] for p in comp["per_approach"] if p["agreement"] == v]
    agreeing, differing, uncovered = group(AGREE), group(DISAGREE), group(NO_COVERAGE)
    verdict = comp["agreement"]
    if verdict == AGREE:
        lines.append(f"Overall: agreement - TomTom matches the SCATS findings on {_and(agreeing)}. This supports a "
                     "road-user impact there without establishing its cause.")
    elif verdict == PARTIAL:
        rest = ([f"differs on {_and(differing)}"] if differing else []) + \
               ([f"does not cover {_and(uncovered)}"] if uncovered else [])
        lines.append(f"Overall: partial agreement - TomTom matches the SCATS findings on {_and(agreeing)} but "
                     f"{' and '.join(rest)}. This supports a road-user impact on {_and(agreeing)} only, without "
                     "establishing its cause.")
    elif verdict == DISAGREE:
        lines.append(f"Overall: disagreement - the TomTom data do not confirm a road-user impact on {_and(differing)}"
                     + (f" ({_and(uncovered)} not covered)" if uncovered else "") + ".")
    else:
        lines.append("Overall: insufficient coverage - the SCATS-identified approaches are not adequately covered by "
                     "TomTom for this period, so no comparison is possible.")
    statement = (ev.get("coverage") or {}).get("statement", "")
    text = "\n".join([f"Largest values: {' '.join(largest)}" if largest else "",
                      f"By approach: {' '.join(by)}", usual_line(ev) or ""] + lines
                     + [f"Coverage: {statement} {CAVEAT}".replace("  ", " ")])
    return {"road_user_impact": "\n".join(x for x in text.split("\n") if x), "agreement": verdict,
            "coverage": "; ".join(x for x in (statement, ev["coverage_note"]) if x)}


SYSTEM = """You explain the TomTom road-user evidence for one intersection flagged Red by SCATS screening.
Use only the evidence JSON. State whether the greatest delay and the longest queue are on a SCATS-identified approach
and report any mismatch. Highest among observed approaches is not historically abnormal delay. Missing approaches
are partial coverage, never zero. Do not say that signal settings caused congestion, queues or delay. Every number
must appear in the evidence or the draft. Keep one statement for every SCATS-identified approach (agreement, mismatch
or no coverage), naming it exactly as in the evidence, and keep the draft's overall verdict (agreement, partial
agreement, disagreement or insufficient coverage) with the approaches that match and those that differ. Keep the
draft's coverage statement (how much of the 30 minutes delay and queue cover). Keep the draft's lines and their
labels exactly: "Largest values:", "By approach:", "Against usual:", "Overall:", "Coverage:"; the "Against usual:" line
(each approach against its usual value, with its number of vehicles) is kept as written. TomTom shows road-user impact, never
proof of cause. State the findings only: no interpretation such as "despite", "as expected" or reasons. Write plain
English, not codes such as abnormal_high or Q3C. Name approaches as in the evidence ("approach" or
"missing_approaches"), never by a bare link ID. Rank and cite delay and queue values only for adequately observed
approaches (adequate / queue_adequate true): when the greatest delay is not established, say so and give no delay value
for the approaches that are not adequately observed. State the caveat on historically abnormal delay once.
Return JSON with keys: road_user_impact (string), agreement (copy the evidence value), coverage (string)."""


def run(source, site: dict, period: Period, rules: dict, llm=None, measured: dict | None = None) -> dict:
    """measured: the values already read for D001's relations (service.diagnose), so nothing is read twice."""
    spec = definition(TEMPLATE)
    flagged = scats_approaches(site)
    try:
        measured = measured if measured is not None else measure(source, site, period, rules)
        error = None
    except Exception as exc:  # noqa: BLE001 - Q4 still runs; the report states the missing confirmation
        measured = {"approaches": [], "mapping_size": 0, "site_control_delay_s": None, "queue_status": "unavailable"}
        error = f"{type(exc).__name__}: {exc}"
    rows = measured["approaches"]
    available = any(a["delay_s"] is not None for a in rows)
    notes = []
    if not measured["mapping_size"]:
        notes.append("the site has no TomTom approach mapping")
    elif not available and not error:
        # Mapped, but no delay to rank (seen live: the fixed message with no reason). Name what is missing,
        # and the queue's own status, since the queue is not shown when the confirmation is unavailable.
        notes.append("no TomTom delay records (IntersectionTurnKpi) for the mapped approaches in this period")
        queued = [a["approach"] for a in rows if a.get("queue_minutes")]
        notes.append("Junction Analytics queue: " + (f"recorded for {', '.join(queued)}, but Q5 needs delay to compare"
                                                     if queued else measured.get("queue_status") or "unavailable"))
    partial = [a["approach"] for a in rows if a["delay_s"] is not None and not a["adequate"]]
    if partial:
        notes.append("delay observed in only part of the period: " + ", ".join(partial))
    partial_queue = [a["approach"] for a in rows if a["queue_minutes"] and not a["queue_adequate"]]
    if partial_queue:
        notes.append("queue observed in too few minutes: " + ", ".join(partial_queue))
    unmapped = [a["tomtom_approach"] for a in rows if not a["mapped"]]
    if unmapped:
        notes.append("TomTom approaches without a link mapping: " + ", ".join(unmapped))
    stubbed = [f"{a['approach']} (mapping link {a['mapped_link']}, {a['stub_hops']} link(s) upstream)"
               for a in rows if a.get("via_stub")]
    if stubbed:
        notes.append("TomTom approaches matched through the mapping's upstream link (same street): " + ", ".join(stubbed))
    off_site = [a["approach"] for a in rows if a["mapped"] and not a.get("on_site", True)]
    if off_site:
        notes.append("TomTom approaches mapped to a link that is not one of the site's screened approaches: "
                     + ", ".join(off_site))
    if error:
        notes.append("TomTom data could not be read (" + error[:120] + ")")
    comparison = compare(measured, flagged) if available else None
    observed_links = {a["link"] for a in rows if a["adequate"] and a["link"]}
    missing = [a["link"] for a in site["q1"]["approaches"] if a["link"] not in observed_links]
    missing_names = [approach_label(a) for a in site["q1"]["approaches"] if a["link"] not in observed_links]
    shared = sorted({f"{a['link']}: TomTom approaches " + ", ".join(sorted(r["tomtom_approach"] for r in rows
                                                                          if r["link"] == a["link"]))
                     for a in rows if a.get("shares_link")})
    if shared:
        notes.append("several TomTom approaches are mapped to one link in the mapping file (for review): " + "; ".join(shared))
    if comparison and comparison["uncovered_scats_approaches"]:
        notes.append("SCATS-identified approaches without adequate TomTom data: " + ", ".join(comparison["uncovered_scats_approaches"]))
    ev = {"site": site["site"], "period": period.label(), "available": available, "approaches": rows,
          "site_control_delay_s": measured["site_control_delay_s"], "site": measured.get("site"),
          "reference": measured.get("reference"), "scats_approaches": flagged, "comparison": comparison,
          "queue": measured["queue_status"], "missing_approach_links": missing, "missing_approaches": missing_names,
          "coverage": coverage(rows, flagged, measured["queue_status"]),
          "coverage_note": "; ".join(notes) or DEFAULT_NOTE}
    others = [n for n, link in zip(missing_names, missing) if link not in flagged]
    if others and ev["coverage"]["statement"]:                 # approaches with no TomTom data, not SCATS-identified
        ev["coverage"]["statement"] += (f" No adequate TomTom data on the other approach"
                                        f"{'es' if len(others) > 1 else ''}: {', '.join(others)}.")
    draft = written(ev)
    if not available:
        return {"template_id": TEMPLATE, "template_version": spec["version"], "question": spec["question"], "evidence": ev,
                "answer": draft, "generated_by": "code", "rejected": None}
    user = json.dumps({"question": spec["question"], "evidence": ev, "draft_answer": draft}, ensure_ascii=False)
    named = [p["approach"] for p in comparison["per_approach"]]
    worded = llm_mod.word(llm, SYSTEM, user, ["road_user_impact", "agreement", "coverage"], ev, draft,
                          required={"road_user_impact": named + ["By approach:", f"Overall: {draft['agreement']}"]})
    worded["answer"]["agreement"] = draft["agreement"]          # the verdict is code's, never re-worded
    # The LLM may re-word "Largest values" and "By approach"; the verdict and the coverage lines are always the
    # code's (seen live: an LLM named the wrong link as missing, SCATS 4566), with the caveat of methodology 13.
    worded["answer"]["road_user_impact"] = layout.keep_code_lines(
        worded["answer"]["road_user_impact"], draft["road_user_impact"], layout.D002_LABELS,
        ["Against usual:", "Overall:", "Coverage:"])
    return {"template_id": TEMPLATE, "template_version": spec["version"], "question": spec["question"], "evidence": ev,
            **worded}
