"""How each phase of a Red site ran in the period, from the SCATS phase records (scats/site_phase; 16 Dec 2026).

A record is written each time a phase changes interval (late start, minimum green, rest or extension green, early
cut-off, yellow, all red), with the time elapsed since the phase started and the time remaining until its allotted end.
So, for every phase in every cycle:

    allotted time    elapsed + remaining at the phase's first record (the split SCATS gave it in that cycle)
    green            the elapsed time when the phase turned yellow
    ran full time    the next phase started within slack_s of the allotted end: the phase used all its time
    gapped out       PhaseGappedStatus was set: the phase ended early because the traffic stopped coming

(found on 4881 and 5092, 19 and 26 Nov 2026: Elapsed + Remaining is constant through a phase, and every early end
carries PhaseGappedStatus 1). Phases that run their full time in every cycle are saturated; phases that usually gap
out had spare time. The same summary over the reference weeks gives the usual state (from history.report_min_observations
weeks). The first and last phase of the period are left out (cut by the period).

This answers the check the reports used to leave to SCATS History ("whether the phases ran to their maximum"), and it
separates a queue that the green cannot clear (phases at full time) from a queue with spare green (phases gapping out:
the cause is downstream or outside the signal). Nothing here changes the screening category.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from statistics import median

from . import ids

DEFAULTS = {"enabled": True, "relations": True, "slack_s": 1.5, "min_cycles": 5, "full_share": 0.9, "usual_full_max": 0.5,
            "gapped_share": 0.5}


def settings(rules: dict | None) -> dict:
    return {**DEFAULTS, **((rules or {}).get("phase_ops") or {})}


def _feed(source) -> dict | None:
    schema = getattr(source, "schema", None) or {}
    return ((schema.get("influx") or {}).get("sources") or {}).get("site_phase")


def records(source, site: str, start, end) -> list[dict]:
    """[{time, phase, interval, elapsed, remaining, gapped}] in time order; [] when the source has no phase records."""
    feed = _feed(source)
    if not feed or not hasattr(source, "_query"):
        return []
    f = feed["fields"]
    tag = ids.site_tag(site, feed.get("site_format", "plain"))
    rows = source._query("site_phase", start, end, fields=list(f.values()), tag_in=(feed["site_tag"], [tag]), feed=feed)
    names = {v: k for k, v in f.items()}
    wide: dict[tuple, dict] = {}
    for r in rows:
        k = (str(r["time"]), str(r.get(feed.get("phase_tag", "CurrentPhase")) or ""))
        e = wide.setdefault(k, {"time": r["time"], "phase": k[1]})
        e[names.get(r["field"], r["field"])] = r["value"]
    return [wide[k] for k in sorted(wide, key=lambda k: k[0])]


def _num(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _t(v) -> datetime:
    return v if isinstance(v, datetime) else datetime.fromisoformat(str(v))


def runs(recs: list[dict], slack_s: float = 1.5) -> list[dict]:
    """One entry per phase run (a phase in one cycle), without the first and the last (cut by the period)."""
    out, cur = [], None
    for r in recs:
        if not r.get("phase"):
            continue
        if cur is None or r["phase"] != cur["phase"]:
            if cur:
                cur["next"] = _t(r["time"])
                out.append(cur)
            cur = {"phase": r["phase"], "start": _t(r["time"]), "allotted": None, "green": None, "gapped": False}
        e, rem = _num(r.get("elapsed")), _num(r.get("remaining"))
        if cur["allotted"] is None and e is not None and rem is not None:
            cur["allotted"] = e + rem
        if str(r.get("interval") or "").lower() == "yellow" and cur["green"] is None:
            cur["green"] = e
        cur["gapped"] = cur["gapped"] or str(r.get("gapped")) in ("1", "1.0", "True", "true")
    done = []
    for x in out[1:]:                                    # out[0] began before the period; cur (last) is not closed
        if x["allotted"] is None:
            continue
        used = (x["next"] - x["start"]).total_seconds()
        x["full"] = x["allotted"] - used <= slack_s and not x["gapped"]
        done.append(x)
    return done


def summary(recs: list[dict], c: dict) -> dict | None:
    rs = runs(recs, c["slack_s"])
    if not rs:
        return None
    per = defaultdict(list)
    for x in rs:
        per[x["phase"]].append(x)
    phases = {}
    for ph, xs in sorted(per.items()):
        greens = [x["green"] for x in xs if x["green"] is not None]
        phases[ph] = {"cycles": len(xs), "full": sum(x["full"] for x in xs), "gapped": sum(x["gapped"] for x in xs),
                      "full_share": round(sum(x["full"] for x in xs) / len(xs), 2),
                      "gapped_share": round(sum(x["gapped"] for x in xs) / len(xs), 2),
                      "green": round(median(greens), 1) if greens else None,
                      "allotted": round(median(x["allotted"] for x in xs), 1)}
    return {"phases": phases, "runs": len(rs)}


def context(source, settings_obj, site: str, period, reference: bool = True) -> dict:
    """{"available", "reason", "now": summary, "usual": {phase: {full_share, gapped_share, green, allotted}}, "weeks"}."""
    rules = settings_obj.rules
    c = settings(rules)
    if not c["enabled"]:
        return {"available": False, "reason": "switched off (rules.json phase_ops.enabled)"}
    if not _feed(source) or not hasattr(source, "_query"):
        return {"available": False, "reason": "no phase records in this source"}
    now = summary(records(source, site, period.start, period.end), c)
    if not now or max(p["cycles"] for p in now["phases"].values()) < c["min_cycles"]:
        return {"available": False, "reason": "no phase records for this period"}
    usual, weeks = {}, 0
    if reference:
        from .timewin import reference_periods
        per = defaultdict(list)
        for p in reference_periods(period, rules)[0]:
            try:
                s = summary(records(source, site, p.start, p.end), c)
            except Exception:  # noqa: BLE001 - a week that cannot be read is left out
                s = None
            if not s:
                continue
            weeks += 1
            for ph, v in s["phases"].items():
                per[ph].append(v)
        need = rules["history"].get("report_min_observations", rules["history"]["min_observations"])
        for ph, vs in per.items():
            if len(vs) >= need:
                usual[ph] = {k: round(median(v[k] for v in vs if v[k] is not None), 2)
                             for k in ("full_share", "gapped_share", "green", "allotted")
                             if any(v[k] is not None for v in vs)}
                usual[ph]["weeks"] = len(vs)
    return {"available": True, "now": now, "usual": usual, "weeks": weeks}


def safe_context(source, settings_obj, site: str, period) -> dict:
    try:
        return context(source, settings_obj, site, period)
    except Exception as exc:  # noqa: BLE001 - supplementary only
        return {"available": False, "reason": f"{type(exc).__name__}: {str(exc)[:160]}"}


# ------------------------------------------------------------------ wording
def _ph(phases: list[str]) -> str:
    return f"phase {phases[0]}" if len(phases) == 1 else "phases " + ", ".join(phases[:-1]) + " and " + phases[-1]


def phase_text(ph: str, v: dict, u: dict | None) -> str:
    t = f"phase {ph} ran its full time in {v['full']} of {v['cycles']} cycles"
    if u and u.get("full_share") is not None:
        t += f" (usually {100 * u['full_share']:.0f}%)"
    if v["gapped"] or (u and u.get("gapped_share")):
        t += f", gapped out in {v['gapped']}" + (f" (usually {100 * u['gapped_share']:.0f}%)" if u and u.get("gapped_share") is not None else "")
    if v.get("green") is not None:
        t += f", green {v['green']:.0f} s" + (f" (usual {u['green']:.0f} s)" if u and u.get("green") is not None else "")
    return t


def sentence(po: dict | None) -> str | None:
    if not po or po.get("reason") == "no phase records in this source":
        return None
    if not po.get("available"):
        from .scats_files import unavailable
        return unavailable("Phase operation (SCATS phase records)", po.get("reason"))
    n, u = po["now"]["phases"], po.get("usual") or {}
    parts = [phase_text(ph, v, u.get(ph)) for ph, v in n.items()]
    tail = "" if u else " Usual state: not known (fewer than 2 reference weeks with phase records)."
    return "Phase operation (SCATS phase records): " + "; ".join(parts) + "." + tail


def saturated(po: dict | None, rules: dict | None, phases: list[str] | None = None) -> list[str]:
    """Phases (of the given ones, or all) that ran their full time in at least full_share of the cycles while they
    usually did so in at most usual_full_max (only with usual weeks)."""
    if not po or not po.get("available") or not po.get("usual"):
        return []
    c = settings(rules)
    out = []
    for ph, v in po["now"]["phases"].items():
        u = po["usual"].get(ph)
        if (phases is None or ph in phases) and u and u.get("full_share") is not None \
                and v["full_share"] >= c["full_share"] and u["full_share"] <= c["usual_full_max"]:
            out.append(ph)
    return out


def spare(po: dict | None, rules: dict | None, phases: list[str]) -> list[str]:
    """Of the given phases, those that gapped out in at least gapped_share of the cycles (spare green now)."""
    if not po or not po.get("available"):
        return []
    c = settings(rules)
    return [ph for ph in phases if ph in po["now"]["phases"] and po["now"]["phases"][ph]["gapped_share"] >= c["gapped_share"]]
