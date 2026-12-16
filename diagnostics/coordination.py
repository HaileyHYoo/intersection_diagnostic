"""The control state of a site's subsystem in the period, from the subsystem_status files (7 Dec 2026).

SCATS links (marries) neighbouring subsystems so that they run a common cycle with set offsets, chooses link and
subsystem plans, and lets an operator lock values or apply them for a time. None of this was in the diagnosis: the
cycle and saturation came from subsystem_status in InfluxDB, which holds DS, required and active cycle only. Read from
the files (scats_files.py), each state holds until the next report of the subsystem (at most 15 minutes), and the
period's summary gives the share of the 30 minutes in each state:

    married            the subsystem was married (MarriageDivorceStatus 1)
    applied offset     married, linked to a site (LinkPlanSite) and with a non-zero LinkPlanOffset (seconds)
    link plan, subsystem plan, nominal cycle      the values in force most of the time
    locked / fixed     a lock or fixed-time flag on the cycle, a plan, the offset or the marriage
    operator-applied   a value applied by an operator (UserApplied*), with its duration
    changes            when one of these changed inside the period

The usual state is the same summary in the reference weeks whose files exist (at least report_min_observations);
without them only the period's own state and its changes are used. Nothing here changes the screening category.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
from statistics import median
from zoneinfo import ZoneInfo

from . import scats_files as sf

MANUAL = (("ua_cl", "ua_cl_dur", "cycle length", " s"), ("ua_ss", "ua_ss_dur", "subsystem plan", ""),
          ("ua_lp", "ua_lp_dur", "link plan", ""), ("ua_off", "ua_off_dur", "link plan offset", " s"),
          ("ua_md", "ua_md_dur", "marriage or divorce", ""), ("ua_ft", "ua_ft_dur", "fixed-time plan", ""))
LOCKS = {"cl_lock": "cycle length", "ss_lock": "subsystem plan", "lp_lock": "link plan", "off_lock": "offset",
         "md_lock": "marriage"}
FIXED = {"cl_fixed": "cycle length", "ss_fixed": "subsystem plan", "lp_fixed": "link plan"}
DEFAULTS = {"enabled": True, "min_coverage": 0.5, "married_change": 0.5, "offset_change_s": 5, "locked_share": 0.5}


def settings(rules: dict | None) -> dict:
    return {**DEFAULTS, **((rules or {}).get("coordination") or {})}


def applied(r: dict) -> bool:
    return bool(r["married"] == 1 and r["link_site"] and r["offset"])


def _intervals(rows: list[dict], lo: int, hi: int, valid_s: int) -> list[tuple[dict, int, int]]:
    """(row, from, to) clipped to [lo, hi): a state holds until the next report of another state, at most valid_s
    after its last record."""
    out = []
    for i, r in enumerate(rows):
        nxt = rows[i + 1]["start"] if i + 1 < len(rows) else None
        end = nxt if nxt is not None and nxt - r["last"] <= valid_s else r["last"] + min(60, valid_s)
        a, b = max(r["start"], lo), min(end, hi)
        if b > a:
            out.append((r, a, b))
    return out


def _clock(t: int, zone: ZoneInfo) -> str:
    return datetime.fromtimestamp(t, zone).strftime("%H:%M")


def summary(rows: list[dict], start_utc: datetime, end_utc: datetime, zone: ZoneInfo, valid_s: int = 900) -> dict | None:
    """The period's control state from the state runs of one subsystem (scats_files.segments)."""
    lo, hi = int(start_utc.timestamp()), int(end_utc.timestamp())
    iv = _intervals(rows, lo, hi, valid_s)
    covered = sum(b - a for _, a, b in iv)
    if not covered:
        return None
    share = lambda f: round(sum(b - a for r, a, b in iv if f(r)) / covered, 2)

    def dominant(col):
        c = Counter()
        for r, a, b in iv:
            c[r[col]] += b - a
        v, s = c.most_common(1)[0]
        return v, round(s / covered, 2)

    offs = Counter()
    for r, a, b in iv:
        if applied(r):
            offs[(r["offset"], r["phase"], r["link_site"])] += b - a
    off = offs.most_common(1)[0] if offs else None
    manual = []
    for col, dur, what, unit in MANUAL:
        seen = {}
        for r, a, b in iv:
            if r[col]:
                e = seen.setdefault((r[col], r[dur]), {"what": what, "value": r[col], "unit": unit,
                                                       "duration_min": r[dur] or None,
                                                       "from": _clock(r["start"], zone) if r["start"] >= lo else None,
                                                       "s": 0})
                e["s"] += b - a
        manual += [{**e, "minutes": round(e.pop("s") / 60)} for e in seen.values()]
    changes = []
    for (r0, _, _), (r1, a, _) in zip(iv, iv[1:]):
        for col, what in (("married", "marriage"), ("link_plan", "link plan"), ("ss_plan", "subsystem plan")):
            if r0[col] != r1[col]:
                changes.append({"time": _clock(a, zone), "what": what, "from": r0[col], "to": r1[col]})
        o0 = r0["offset"] if applied(r0) else None
        o1 = r1["offset"] if applied(r1) else None
        if o0 != o1 and r0["married"] == r1["married"] and r0["link_plan"] == r1["link_plan"]:
            changes.append({"time": _clock(a, zone), "what": "applied offset", "from": o0, "to": o1})
    n = sum(r["n"] for r, _, _ in iv)
    lp, lp_share = dominant("link_plan")
    ss, ss_share = dominant("ss_plan")
    noms = [x for r, _, _ in iv for x in (r["nominal_min"], r["nominal_max"]) if x is not None]
    return {
        "coverage": round(covered / (hi - lo), 2), "records": n,
        "married": share(lambda r: r["married"] == 1),
        "applied_offset": share(applied),
        "offset": ({"value": off[0][0], "phase": off[0][1] or None, "link_site": off[0][2],
                    "share": round(off[1] / covered, 2)} if off else None),
        "offsets": sorted({k[0] for k in offs}),
        "link_plan": lp, "link_plan_share": lp_share,
        "ss_plan": ss, "ss_plan_share": ss_share,
        "nominal_min": min(noms) if noms else None, "nominal_max": max(noms) if noms else None,
        "locked": {name: share(lambda r, c=col: r[c] == 1) for col, name in LOCKS.items()
                   if any(r[col] for r, _, _ in iv)},
        "fixed": {name: share(lambda r, c=col: r[c] == 1) for col, name in FIXED.items()
                  if any(r[col] for r, _, _ in iv)},
        "fallback": share(lambda r: r["fallback"] == 1),
        "manual": manual,
        "changes": changes,
        "votes_other_link_plan": round(sum(r["lp_vote_other"] for r, _, _ in iv) / n, 2) if n else 0,
        "critical_site": next((str(r["critical"]) for r, _, _ in reversed(iv) if r["critical"]), None),
    }


def _usual(weeks: list[dict]) -> dict:
    mode = lambda xs: Counter(xs).most_common(1)[0][0] if xs else None
    offs = [w["offset"]["value"] for w in weeks if w.get("offset")]
    return {
        "married": round(median(w["married"] for w in weeks), 2),
        "applied_offset": round(median(w["applied_offset"] for w in weeks), 2),
        "offset": mode(offs) if len(offs) * 2 > len(weeks) else None,
        "offsets": sorted(set(offs)),
        "link_plan": mode([w["link_plan"] for w in weeks]),
        "link_plans": sorted({w["link_plan"] for w in weeks}),
        "ss_plan": mode([w["ss_plan"] for w in weeks]),
        "nominal_min": median(w["nominal_min"] for w in weeks if w["nominal_min"] is not None)
        if any(w["nominal_min"] is not None for w in weeks) else None,
        "nominal_max": median(w["nominal_max"] for w in weeks if w["nominal_max"] is not None)
        if any(w["nominal_max"] is not None for w in weeks) else None,
        "manual_weeks": sum(bool(w["manual"]) for w in weeks),
        "locked_weeks": sum(bool(w["locked"]) for w in weeks),
        "fixed_weeks": sum(bool(w["fixed"]) for w in weeks),
    }


def context(settings_obj, membership: dict | None, period, reference: bool = True) -> dict:
    """{"available": bool, "reason", "now", "usual", "weeks", "region", "subsystem"} for the site's subsystem."""
    rules = settings_obj.rules
    cfg = sf.config(rules)
    if not settings(rules)["enabled"]:
        return {"available": False, "configured": False, "reason": "switched off (rules.json coordination.enabled)"}
    if not membership:
        return {"available": False, "configured": False, "reason": "the site is not in a subsystem"}
    if not sf.available(cfg, "subsystem_status"):
        return {"available": False, "configured": False,
                "reason": "no subsystem_status folder or store prefix is configured"}
    zone = ZoneInfo(cfg["timestamp_zone"])
    valid = int(cfg["state_valid_minutes"] * 60)
    region, sub = int(membership["region_no"]), int(membership["subsystem"])

    def read(p):
        seg = sf.segments(cfg, region, sub, p.start.astimezone(timezone.utc), p.end.astimezone(timezone.utc))
        s = summary(seg["rows"], p.start, p.end, zone, valid) if seg["rows"] else None
        if s is None or s["coverage"] < settings(rules)["min_coverage"]:
            return None, seg
        return s, seg

    now, seg = read(period)
    if now is None:
        part = (summary(seg["rows"], period.start, period.end, zone, valid) if seg["rows"] else None) or {}
        err = (sf.LAST_FETCH.get("subsystem_status") or {}).get("error")
        why = (f"no subsystem_status files for this period (store: {err})" if not seg["files"] and err else
               "no subsystem_status files for this period" if not seg["files"] else
               f"{seg['missing']} of {seg['files']} files not indexed" if seg["missing"] else
               f"the files cover {part['coverage'] * 100:.0f}% of the period" if part else
               "the subsystem is not in the files for this period")
        return {"available": False, "reason": why, "region": region, "subsystem": sub}
    weeks = []
    if reference:
        from .timewin import reference_periods
        for p in reference_periods(period, rules)[0]:
            try:
                s, _ = read(p)
            except Exception:  # noqa: BLE001 - a broken reference week is left out
                s = None
            if s:
                weeks.append(s)
    need = rules["history"].get("report_min_observations", rules["history"]["min_observations"])
    return {"available": True, "region": region, "subsystem": sub, "region_name": membership.get("region"),
            "now": now, "usual": _usual(weeks) if len(weeks) >= need else {}, "weeks": len(weeks)}


def safe_context(settings_obj, membership: dict | None, period) -> dict:
    try:
        return context(settings_obj, membership, period)
    except Exception as exc:  # noqa: BLE001 - supplementary only: the report is written without it
        return {"available": False, "reason": f"{type(exc).__name__}: {str(exc)[:160]}"}


# ------------------------------------------------------------------ wording
def _mins(share: float) -> str:
    return f"{round(share * 30)} of 30 minutes"


def _off(v: int | None) -> str:
    return "none" if v is None else f"{v:+d} s"


def sentence(co: dict | None) -> str | None:
    """The supporting-evidence statement."""
    if not co or co.get("configured") is False:
        return None                       # the files are not set up here: the report says nothing about them
    if not co.get("available"):
        return f"Coordination (subsystem_status files): not available for this period ({co.get('reason')})."
    n, u = co["now"], co.get("usual") or {}
    name = f"Subsystem {co.get('region_name') or co['region']}-{co['subsystem']}"
    if n.get("critical_site"):
        name += f" (critical site {n['critical_site']})"
    parts = [f"married for {_mins(n['married'])}" + (f" (usual {_mins(u['married'])})" if u else "")]
    if n["offset"]:
        o = n["offset"]
        ph = f" on phase {o['phase']}" if o.get("phase") else ""
        parts.append(f"applied offset {_off(o['value'])}{ph} from site {o['link_site']} for {_mins(o['share'])}"
                     + (f" (usual {_off(u['offset'])})" if u and u.get("offset") is not None else
                        " (usually none)" if u and not u.get("offsets") else ""))
    elif u and u.get("offset") is not None:
        parts.append(f"no applied offset (usual {_off(u['offset'])})")
    lp = f"link plan {n['link_plan']}" + (f" for {_mins(n['link_plan_share'])}" if n["link_plan_share"] < 0.95 else "")
    if u:
        lp += f" (usual {_and_or(u['link_plans'])})"
    parts.append(lp)
    parts.append(f"subsystem plan {n['ss_plan']}" + (f" (usual {u['ss_plan']})" if u else ""))
    if n.get("nominal_min") is not None:
        rng = lambda a, b: f"{a:.0f} s" if a == b else f"{a:.0f}-{b:.0f} s"
        parts.append(f"nominal cycle {rng(n['nominal_min'], n['nominal_max'])}"
                     + (f" (usual {rng(u['nominal_min'], u['nominal_max'])})" if u and u.get("nominal_min") is not None else ""))
    flags = [f"{k} locked for {_mins(v)}" for k, v in n["locked"].items() if v]
    flags += [f"{k} on fixed time for {_mins(v)}" for k, v in n["fixed"].items() if v]
    flags += [_applied(m, brackets=True) for m in n["manual"]]
    parts.append("; ".join(flags) if flags else "no locked, fixed-time or operator-applied values")
    text = f"Coordination (subsystem_status files): {name}: " + "; ".join(parts) + "."
    # plan selection every few minutes is SCATS's normal adaptive operation (11/26 AM: 59 of 63 Red sites changed their
    # subsystem or link plan inside the period); it is counted, a marriage or divorce is timed
    mar = [c for c in n["changes"] if c["what"] == "marriage"]
    sel = Counter(c["what"] for c in n["changes"] if c["what"] in ("subsystem plan", "link plan"))
    bits = [f"{'married' if c['to'] == 1 else 'divorced'} at {c['time']}" for c in mar[:3]]
    bits += [f"{w} selected {k} time{'s' if k > 1 else ''} (SCATS plan selection)" for w, k in sel.items()]
    if bits:
        text += " In the period: " + ", ".join(bits) + "."
    if not u:
        text += (f" Usual state: not known (subsystem_status files for {co['weeks']} reference week"
                 f"{'' if co['weeks'] == 1 else 's'})." if co.get("weeks") is not None else "")
    return text


# UserApplied* values of 249 and 252 are command codes, not values (profile of 26 Nov 2026: they make up nearly all
# non-zero values, link plans run 1-4, and each comes with the matching LockTrimFlags flag and, mostly, a duration of
# -1 or 86400 s); the other values (a cycle of 23, 37 or 67 s, an offset of 35 s) are applied values.
COMMAND_CODES = (249, 252)


def _duration(m: dict, lead: str = ", ") -> str:
    """The duration of an applied value, in seconds in the files (86400, 7200, 600 ...); -1 is no end time."""
    d = m.get("duration_min")              # (the key name predates the profile: the value is in seconds)
    if not d:
        return ""
    if d < 0:
        return f"{lead}with no end time"
    return f"{lead}for {d / 3600:g} h" if d >= 3600 else f"{lead}for {round(d / 60)} min"


def _applied(m: dict, brackets: bool = False) -> str:
    when = f"from {m['from']}" if m.get("from") else "from before the period"
    if m["value"] in COMMAND_CODES:
        return f"an operator command on the {m['what']} (code {m['value']}{_duration(m)}) {when}"
    if brackets:
        return f"an operator applied the {m['what']} ({m['value']}{m['unit']}{_duration(m)}) {when}"
    return f"an operator applied the {m['what']} ({m['value']}{m['unit']}) {when}{_duration(m, lead=' ')}"


def _and_or(xs: list, unit: str = "") -> str:
    xs = [f"{x}{unit}" for x in xs]
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " or " + xs[-1] if xs else "unknown"


def differences(co: dict | None, rules: dict | None = None) -> dict:
    """What in the period's control state is not its usual state (only with usual weeks), and what is unusual in
    itself (operator-applied, locked or fixed-time values; changes inside the period)."""
    out = {"manual": [], "held": [], "coordination": [], "changes": [], "as_usual": []}
    if not co or not co.get("available"):
        return out
    c = settings(rules)
    n, u = co["now"], co.get("usual") or {}
    for m in n["manual"]:
        out["manual"].append(_applied(m))
    # a lock flag is a standing setting at many subsystems (26 Nov 2026: link plan locked in 2.5% of records, against
    # 0.02% with an operator command): it is a difference only against usual weeks
    for k, v in n["locked"].items():
        if u and v >= c["locked_share"] and not u["locked_weeks"] * 2 > co["weeks"]:
            out["held"].append(f"the {k} was locked for {_mins(v)}")
    for k, v in n["fixed"].items():
        if u and v >= c["locked_share"] and not u["fixed_weeks"] * 2 > co["weeks"]:
            out["held"].append(f"the {k} ran on fixed time for {_mins(v)}")
    if u:
        if abs(n["married"] - u["married"]) >= c["married_change"]:
            out["coordination"].append(f"the subsystem was married for {_mins(n['married'])} against a usual "
                                       f"{_mins(u['married'])}")
        if n["link_plan_share"] >= 0.5 and n["link_plan"] not in u["link_plans"]:
            out["coordination"].append(f"it ran link plan {n['link_plan']} against a usual "
                                       f"{_and_or(u['link_plans'])}")
        o = (n.get("offset") or {}).get("value")
        if (n.get("offset") or {}).get("share", 0) >= 0.5 and u.get("offset") is not None \
                and abs(o - u["offset"]) >= c["offset_change_s"] and o not in u["offsets"]:
            out["coordination"].append(f"its applied offset was {_off(o)} against a usual {_off(u['offset'])}")
        if not out["coordination"] and not out["manual"] and not out["held"]:
            out["as_usual"].append(f"the subsystem's marriage, link plan {n['link_plan']} and offset "
                                   f"were as usual ({co['weeks']} weeks)")
    # only a marriage or divorce is a coordination change inside the period; subsystem and link plans are selected by
    # SCATS every few minutes (they count against usual weeks only, above)
    for ch in n["changes"]:
        if ch["what"] == "marriage":
            word = {1: "married", 0: "divorced"}.get(ch["to"], "changed marriage")
            out["changes"].append({"time": ch["time"], "text": f"the subsystem {word} at {ch['time']}"})
    return out


def brief(co: dict | None) -> str | None:
    """One clause for the code's findings: only what differs from usual or is unusual in itself."""
    if not co or not co.get("available"):
        return None
    d = differences(co)
    said = d["manual"] + d["held"] + d["coordination"] + [x["text"] for x in d["changes"][:2]]
    if not said:
        return None
    text = "; ".join(said)
    return f"Coordination: {text[0].lower() + text[1:]}."
