"""What SCATS measured and decided for a site's subsystem in the period, from the strategic_monitor files (14 Dec 2026).

Without the mapping of strategic approaches (SA) to the report's approaches, the summary stays at the level SCATS
records it:

    cycle set by     the SA that set the subsystem's cycle (SACrlCycleTime), with its site; an SA that is not among
                     the subsystem's own SAs belongs to another subsystem (called married only when the
                     subsystem was married for most of the period: 11/26 showed such SAs while not married)
    the site's SAs   for each SA of this site: the share of its reports with a lane degree of saturation of 100 or
                     more, its highest lane DS, its phases (when listed) and its mean PhaseTime
    split            the split plan in force most of the time, as percent per phase (A, B, C ...)

Read from scats_files.sm_quarters (quarter-hour totals). The usual state needs the files of the reference weeks;
without them only the period itself is described. Nothing here changes the screening category.
"""
from __future__ import annotations

import json
import sqlite3
from collections import Counter
from datetime import timezone

from . import scats_files as sf

PHASES = "ABCDEFGHIJ"
DEFAULTS = {"enabled": True, "min_reports": 10, "saturated_share": 0.5}


def settings(rules: dict | None) -> dict:
    return {**DEFAULTS, **((rules or {}).get("strategic") or {})}


def _sa_sites(cfg: dict, region: str, numbers: set[int], lo: int, hi: int) -> dict[int, tuple[int, int]]:
    """{SA number: (site, subsystem)} in the region over the period (an SA number is unique within a region)."""
    out = {}
    if not numbers:
        return out
    from datetime import datetime
    zone = sf.ZoneInfo(cfg["timestamp_zone"])
    days = {datetime.fromtimestamp(lo, zone).date(), datetime.fromtimestamp(hi - 1, zone).date()}
    for d in days:
        path = sf.sm_index_file(cfg, d)
        if not path.exists():
            continue
        con = sqlite3.connect(path)
        try:
            marks = ",".join("?" * len(numbers))
            for sa, site, sub in con.execute(f"SELECT sa, site, subsystem FROM sa WHERE region=? AND q>=? AND q<? AND "
                                             f"sa IN ({marks}) GROUP BY sa, site, subsystem", (region, lo, hi, *numbers)):
                out.setdefault(sa, (site, sub))
        finally:
            con.close()
    return out


def summary(q: dict, site: str, region: str, subsystem: int, cfg: dict | None = None, lo: int = 0, hi: int = 0) -> dict | None:
    hdr = q["hdr"]
    n = sum(h["n"] for h in hdr)
    if not n:
        return None
    crl = Counter()
    for h in hdr:
        crl.update({int(k): v for k, v in json.loads(h["crl"] or "{}").items()})
    own_sas = {r["sa"] for r in q["sa"]}
    sites = _sa_sites(cfg, region, set(crl) - own_sas, lo, hi) if cfg else {}
    controlled = []
    for sa, k in crl.most_common(3):
        where = ("this site" if any(r["sa"] == sa and str(r["site"]) == str(site) for r in q["sa"]) else
                 "this subsystem" if sa in own_sas else "another subsystem")
        s = next((r["site"] for r in q["sa"] if r["sa"] == sa), None) or (sites.get(sa) or (None,))[0]
        controlled.append({"sa": sa, "site": str(s) if s else None, "where": where, "share": round(k / n, 2)})
    per = {}
    for r in q["sa"]:
        if str(r["site"]) != str(site):
            continue
        e = per.setdefault(r["sa"], {"sa": r["sa"], "n": 0, "ds100": 0, "ds_max": 0, "ds_sum": 0, "pt_sum": 0, "pt_n": 0,
                                     "phases": set()})
        for k in ("n", "ds100", "ds_sum", "pt_sum", "pt_n"):
            e[k] += r[k]
        e["ds_max"] = max(e["ds_max"], r["ds_max"])
        e["phases"].update(x for x in (r["phases"] or "").split(",") if x)
    sas = [{"sa": e["sa"], "reports": e["n"], "saturated_share": round(e["ds100"] / e["n"], 2) if e["n"] else 0,
            "ds_max": e["ds_max"], "ds_mean": round(e["ds_sum"] / e["n"]) if e["n"] else None,
            "phase_time_mean": round(e["pt_sum"] / e["pt_n"]) if e["pt_n"] else None, "phases": sorted(e["phases"])}
           for e in sorted(per.values(), key=lambda e: e["sa"])]
    plans = Counter()
    for s in q["split"]:
        plans[json.dumps(s["plan"])] += s["n"]
    split = None
    if plans:
        plan, k = plans.most_common(1)[0]
        split = {"percent": dict(zip(PHASES, json.loads(plan))), "share": round(k / sum(plans.values()), 2)}
    return {"reports": n, "ds_mean": round(sum(h["ds_sum"] for h in hdr) / n), "ds_max": max(h["ds_max"] for h in hdr),
            "cycle_mean": round(sum(h["cycle_sum"] for h in hdr) / n, 1), "married_share": round(sum(h["married"] for h in hdr) / n, 2),
            "cycle_set_share": round(sum(crl.values()) / n, 2), "controlled_by": controlled, "site_sas": sas, "split": split}


def context(settings_obj, site: str, membership: dict | None, period, labels: dict | None = None) -> dict:
    rules = settings_obj.rules
    cfg = sf.config(rules)
    if not settings(rules)["enabled"]:
        return {"available": False, "configured": False, "reason": "switched off (rules.json strategic.enabled)"}
    if not membership or not membership.get("region"):
        return {"available": False, "configured": False, "reason": "the site is not in a subsystem"}
    if not sf.available(cfg, "strategic_monitor"):
        return {"available": False, "configured": False,
                "reason": "no strategic_monitor folder or store prefix is configured"}
    region, sub = str(membership["region"]), int(membership["subsystem"])
    s, e = period.start.astimezone(timezone.utc), period.end.astimezone(timezone.utc)
    q = sf.sm_quarters(cfg, region, sub, s, e)
    now = summary(q, site, region, sub, cfg, int(s.timestamp()), int(e.timestamp())) if q["hdr"] else None
    if now is None or now["reports"] < settings(rules)["min_reports"]:
        day = period.start.astimezone(sf.ZoneInfo(cfg["timestamp_zone"])).date()
        err = (sf.LAST_FETCH.get("strategic_monitor") or {}).get("error")
        why = (f"no strategic_monitor files for this period (store: {err})" if not q["files"] and err else
               "no strategic_monitor files for this period" if not q["files"] else
               f"{q['missing']} of {q['files']} files not indexed" if q["missing"] else
               f"Region {region} sends no strategic_monitor records" if sf.sm_has_region(cfg, region, day) is False else
               "the subsystem is not in the strategic_monitor files for this period")
        return {"available": False, "reason": why, "region": region, "subsystem": sub}
    return {"available": True, "region": region, "subsystem": sub, "site": str(site), "now": now,
            "labels": {str(k): v for k, v in (labels or {}).items()}}


def safe_context(settings_obj, site: str, membership: dict | None, period, labels: dict | None = None) -> dict:
    try:
        return context(settings_obj, site, membership, period, labels)
    except Exception as exc:  # noqa: BLE001 - supplementary only
        return {"available": False, "reason": f"{type(exc).__name__}: {str(exc)[:160]}"}


def _name(st: dict, sa) -> str:
    """"SA 109 (City Road [NE])" with the SA-to-approach mapping (sa_mapping.py), else "SA 109"."""
    label = (st.get("labels") or {}).get(str(sa))
    return f"SA {sa} ({label})" if label else f"SA {sa}"


def married(st: dict) -> float:
    """The married share of the period: subsystem_status's when the service set it ("married_status"; 2101 on 26 Nov
    2026 was married 0 of 30 minutes there), else the strategic_monitor headers'."""
    m = st.get("married_status")
    return m if m is not None else (st.get("now") or {}).get("married_share", 0)


def _pct(x: float) -> str:
    return f"{100 * x:.0f}%"


def sentence(st: dict | None) -> str | None:
    if not st or st.get("configured") is False:
        return None
    if not st.get("available"):
        return f"Strategic monitor (strategic_monitor files): not available for this period ({st.get('reason')})."
    n = st["now"]
    parts = [f"subsystem {st['region']}-{st['subsystem']}: degree of saturation mean {n['ds_mean']} (up to {n['ds_max']}), "
             f"cycle mean {n['cycle_mean']:.0f} s"]
    if n["controlled_by"]:
        c = n["controlled_by"][0]
        where = ("a married subsystem" if c["where"] == "another subsystem" and married(st) >= 0.5
                 else c["where"])
        who = (_name(st, c["sa"]) if c["where"] == "this site" else f"SA {c['sa']}") \
            + (f" of site {c['site']}" if c.get("site") else "") + f" ({where})"
        parts.append(f"the cycle was set by {who} in {_pct(c['share'])} of the reports")
    lead = {c["sa"] for c in n["controlled_by"][:1]}
    ranked = sorted(n["site_sas"], key=lambda s: (s["sa"] not in lead, -s["saturated_share"], -s["ds_max"]))
    shown = [s for s in ranked if s["saturated_share"] > 0 or s["sa"] in lead][:3]
    for s in shown:
        ph = f", phases {''.join(s['phases'])}" if s["phases"] else ""
        parts.append(f"this site's {_name(st, s['sa'])}{ph}: lane degree of saturation 100 or more in {_pct(s['saturated_share'])} "
                     f"of its reports (highest {s['ds_max']})")
    rest = [s for s in n["site_sas"] if s not in shown]
    if rest:
        parts.append(f"this site's other {len(rest)} SA{'s' if len(rest) > 1 else ''}: highest lane degree of saturation "
                     f"{max(s['ds_max'] for s in rest)}")
    if n["split"]:
        sp = ", ".join(f"{k} {v}%" for k, v in n["split"]["percent"].items())
        parts.append(f"split plan {sp} ({_pct(n['split']['share'])} of the reports)")
    head = ("Strategic monitor (strategic_monitor files): " if st.get("labels") else
            "Strategic monitor (strategic_monitor files; approach mapping not available, so by SA number): ")
    return head + "; ".join(parts) + "."


def points(st: dict | None, rules: dict | None = None) -> dict:
    """Facts for the relations: {"partner_set_cycle": text or None, "saturated_sas": [texts]}."""
    out = {"partner_set_cycle": None, "saturated_sas": []}
    if not st or not st.get("available"):
        return out
    c = settings(rules)
    n = st["now"]
    top = n["controlled_by"][0] if n["controlled_by"] else None
    # a married subsystem's SA only when the subsystem was married for most of the period (2101 and 4524 on 26 Nov
    # 2026 named another subsystem's SA while not married: that is not read as a cause)
    if top and top["where"] == "another subsystem" and top["share"] >= 0.5 and married(st) >= 0.5:
        out["partner_set_cycle"] = (f"the subsystem's cycle was set in {_pct(top['share'])} of the reports by SA {top['sa']}"
                                    + (f" of site {top['site']}" if top.get("site") else "") + ", in a married subsystem")
    for s in n["site_sas"]:
        if s["reports"] and s["saturated_share"] >= c["saturated_share"]:
            out["saturated_sas"].append(f"this site's {_name(st, s['sa'])}" + (f" (phases {''.join(s['phases'])})" if s["phases"] else "")
                                        + f" had a lane degree of saturation of 100 or more in {_pct(s['saturated_share'])} "
                                        "of its reports")
    return out
