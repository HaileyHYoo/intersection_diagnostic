"""Engineering patterns of a Red site: measures that move against each other (review of 3 Dec 2026).

When volume rises, SCATS lengthens the cycle and gives more green, and queues grow a little: that is adaptation, not
a problem. The review of 307 Red reports (24-29 Nov 2026) found the sites worth an engineer's time were the ones
whose measures moved against each other, and that neither the code reading nor the LLM found them, because each
measure was a separate fact. This module states those relations as facts, each with the reading it supports and a
check that fits it:

  road_worse_without_demand   queue or speed worse on an approach whose volume did not rise     -> capacity
  saturated_below_required    saturation at 100 or more and the cycle below the required cycle  -> capacity
  demand_reached_capacity     volume higher and the queue doubled or the speed fell sharply     -> demand
  cycle_without_demand        the cycle changed with the saturation unchanged                    -> plan
  cycle_held_below_required   saturation rose, the cycle stayed below the required cycle         -> plan
  green_against_group         a phase group's green moved against its approaches' demand        -> other_phases
  counts_vs_saturation        fewer vehicles counted while the site's own saturation rose       -> data
  counts_vs_road              the count moved strongly while the road data show the opposite    -> data

Thresholds are in rules.json "patterns" (defaults below); a pattern needs every value it compares, so a site without
TomTom, link speed or subsystem data simply fires fewer patterns.
"""
from __future__ import annotations

from .names import approach_label
from .stats import ABNORMAL, INSUFFICIENT

DEFAULTS = {
    "enabled": True,
    "volume_not_higher_pct": 5,          # "did not rise": at most 5% above usual
    "queue_ratio": 1.5, "queue_rise_m": 50,
    "speed_ratio": 0.75, "speed_min_usual_kmh": 10,
    "capacity_queue_ratio": 2.0, "capacity_queue_rise_m": 100, "capacity_speed_ratio": 0.7,
    "saturated_share": 0.5, "below_required_share": 0.5, "ds_rise": 5, "ds_rise_held": 10,
    "cycle_change_s": 15, "cycle_change_pct": 20, "ds_unchanged": 5,
    "green_pp": 5, "group_volume_gap_pct": 15,
    "count_drop_pct": 30, "count_drop_veh": 40, "count_collapse_pct": 60, "speed_usual_tolerance": 0.1,
    "count_rise_pct": 30, "count_rise_veh": 100, "queue_fell_ratio": 0.5,
    "min_volume": 50,
    # practical size of a finding (review of the PM peak, 3 Dec 2026): below these, a finding outside its range is small
    "minor_volume_veh": 40, "minor_volume_pct": 20, "minor_green_pp": 5, "minor_stability": 10, "minor_cycle_s": 10,
    "road_speed_tolerance": 0.1,
    "phase_usual_min": 5, "phase_now_max": 1,        # a phase usually 5% of the cycle or more, now 1% or less
    "persistent_volume_pct": 50,                     # a volume this far above usual at a recurring site
    # green failure (7 Dec 2026): TomTom's share of probe vehicles that stopped more than once on the approach
    "multi_stop_rate": 0.2, "multi_stop_rise": 0.1, "multi_stop_min_vehicles": 10,
    # 5-9 probe vehicles are enough when the control delay rose too (24 Nov 2026: 4235, 3065, 4816 had 5-6 vehicles,
    # 60-67% stopping more than once against 0-29% usual and twice the usual delay)
    "multi_stop_min_vehicles_with_delay": 5, "multi_stop_delay_rise_s": 15,
    "delay_over_cycle": 1.0,                         # or a mean control delay at least this many cycles

}
READING = {"road_worse_without_demand": "capacity", "saturated_below_required": "capacity",
           "demand_reached_capacity": "demand", "cycle_without_demand": "plan", "cycle_held_below_required": "plan",
           "green_against_group": "other_phases", "counts_vs_saturation": "data", "counts_vs_road": "data",
           "phase_not_run": "other_phases", "operator_applied": "plan", "control_held": "plan",
           "coordination_not_usual": "plan", "coordination_switched": "plan", "green_failure": "capacity", "cycle_set_elsewhere": "plan",
           "phases_saturated": "capacity", "queue_with_spare_green": "capacity"}
COORDINATION = ("operator_applied", "control_held", "coordination_not_usual", "coordination_switched", "cycle_set_elsewhere")


def settings(rules: dict | None) -> dict:
    return {**DEFAULTS, **((rules or {}).get("patterns") or {})}


def _f(x, d=0):
    return f"{x:.{d}f}"


def _and(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def volumes(site: dict) -> dict[str, dict]:
    """{approach: {now, usual, status, direction}} for every assessed approach (normal ones included)."""
    out = {}
    for a in site["q1"]["approaches"]:
        if a.get("current") is None or a.get("usual") is None or a["status"] == INSUFFICIENT:
            continue
        out[approach_label(a)] = {"now": float(a["current"]), "usual": float(a["usual"]), "status": a["status"],
                                  "direction": a.get("direction"), "p_low": a.get("p_low"), "p_high": a.get("p_high")}
    return out


def road(tomtom: dict | None, link_speed: dict | None) -> dict[str, dict]:
    """{approach: queue now/usual, delay now/usual, vehicles, speed now/usual} from D002's measure and link speed."""
    out: dict[str, dict] = {}
    for a in (tomtom or {}).get("approaches") or []:
        if not a.get("on_site", True) or not a.get("link"):
            continue
        u = a.get("usual") or {}
        r = out.setdefault(a["approach"], {})
        if a.get("queue_adequate") and a.get("queue_mean_m") is not None and u.get("queue_mean_m") is not None:
            r.update(queue=a["queue_mean_m"], queue_usual=u["queue_mean_m"])
        if a.get("control_delay_s") is not None and u.get("control_delay_s") is not None:
            r.update(delay=a["control_delay_s"], delay_usual=u["control_delay_s"], vehicles=a.get("vehicles"))
        if a.get("adequate") and (a.get("multi_stop_rate") is not None or a.get("control_delay_s") is not None):
            r.update(multi_stop=a["multi_stop_rate"], multi_stop_usual=u.get("multi_stop_rate"),
                     probe_vehicles=a.get("vehicles") or 0, control_delay=a.get("control_delay_s"))
    for a in (link_speed or {}).get("approaches") or []:
        if a.get("speed_kmh") is not None and a.get("reference_kmh") is not None:
            out.setdefault(a["approach"], {}).update(speed=a["speed_kmh"], speed_usual=a["reference_kmh"])
    return out


def phase_sets(site: dict, view: dict | None) -> dict[str, str]:
    """{approach: phases serving it}: IntersectionPerfApproach "Phases" when read, otherwise approaches with the same
    current and usual green share are taken as one phase group."""
    if view and view.get("phases"):
        return dict(view["phases"])
    out = {}
    for a in site["q3"]["components"]["phase_service"]["approaches"]:
        if a.get("current") is not None:
            out[approach_label(a)] = f"share {round(a['current'], 1)}/{round(a['usual'], 1) if a.get('usual') is not None else '-'}"
    return out


def _queue_worse(r: dict, c: dict, ratio: float, rise: float) -> bool:
    return "queue" in r and r["queue"] >= ratio * r["queue_usual"] and r["queue"] - r["queue_usual"] >= rise


def _speed_worse(r: dict, c: dict, ratio: float) -> bool:
    return "speed" in r and r["speed_usual"] >= c["speed_min_usual_kmh"] and r["speed"] <= ratio * r["speed_usual"]


def _speed_usual(r: dict, c: dict) -> bool:
    return "speed" in r and abs(r["speed"] - r["speed_usual"]) <= c["speed_usual_tolerance"] * r["speed_usual"]


def _road_text(r: dict, queue: bool, speed: bool) -> str:
    bits = []
    if queue:
        bits.append(f"its TomTom mean queue was {_f(r['queue'])} m against a usual {_f(r['queue_usual'])} m")
    if speed:
        bits.append(f"its link speed {_f(r['speed'], 1)} km/h against a usual {_f(r['speed_usual'], 1)} km/h")
    return _and(bits)


def find(site: dict, ev: dict, tomtom: dict | None = None, link_speed: dict | None = None,
         rules: dict | None = None) -> list[dict]:
    """[{key, reading, approach, fact, check}] in order of priority (data first, then capacity, control, demand)."""
    c = settings(rules)
    if not c["enabled"]:
        return []
    vols, rd = volumes(site), road(tomtom, link_speed)
    ctx = ev.get("control") or {}
    st = ctx.get("status") or {}
    n, u = st.get("now") or {}, st.get("usual") or {}
    own = bool(ctx) and (ctx.get("single_site") or str(n.get("critical_site")) == str(site["site"]))
    ds_key = "ds_mean" if n.get("ds_mean") is not None and u.get("ds_mean") is not None else "ds_median"
    ds, ds_u = n.get(ds_key), u.get(ds_key)
    ds_vals = f"({ds_key[3:]} {_f(ds or 0)} against a usual {_f(ds_u or 0)})"
    records = n.get("records") or 0
    window = "the period"
    out = []

    def add(key, approach, fact, check, **extra):
        out.append({"key": key, "reading": READING[key], "approach": approach, "fact": fact, "check": check, **extra})

    # ---- data: the count against the site's own saturation, then against the road data
    for label, v in vols.items():
        r = rd.get(label, {})
        drop = v["now"] - v["usual"]
        pct = 100 * drop / v["usual"] if v["usual"] else 0
        if (pct <= -c["count_drop_pct"] and -drop >= c["count_drop_veh"] and own and ds is not None and ds_u is not None
                and ds - ds_u >= 10 and _speed_usual(r, c)):
            add("counts_vs_saturation", label,
                f"{label} counted {_f(v['now'])} veh/30 min against a usual {_f(v['usual'])} while the site's own "
                f"degree of saturation rose {ds_vals} and its link speed was usual ({_f(r['speed'], 1)} against {_f(r['speed_usual'], 1)} "
                "km/h): fewer counted vehicles with more saturation is the pattern of a detector held occupied or "
                "miscounting, not of less traffic.",
                f"Verify the detectors of {label}: compare their counts and occupancy for {window} with the usual weekday "
                "and with the queue at the stop line (a detector held occupied raises the saturation and lowers the "
                "count); if confirmed, have them repaired and treat this period's volume as unreliable.")
        elif pct <= -c["count_collapse_pct"] and -drop >= c["count_drop_veh"] and _speed_usual(r, c) \
                and not _queue_worse(r, c, c["queue_ratio"], c["queue_rise_m"]):
            add("counts_vs_road", label,
                f"{label} counted {_f(v['now'])} veh/30 min against a usual {_f(v['usual'])} ({_f(pct)}%) while its "
                f"link speed was usual ({_f(r['speed'], 1)} against {_f(r['speed_usual'], 1)} km/h) and its queue did "
                "not grow: a closure upstream or a detector that stopped counting.",
                f"Verify whether {label} was closed or diverted upstream during {window}; if not, check its detectors' "
                "counts and occupancy against the usual weekday.")
        elif (pct >= c["count_rise_pct"] and drop >= c["count_rise_veh"] and "queue" in r and "delay" in r
              and r["queue"] <= c["queue_fell_ratio"] * r["queue_usual"] and r["delay"] < r["delay_usual"]):
            add("counts_vs_road", label,
                f"{label} counted {_f(v['now'])} veh/30 min against a usual {_f(v['usual'])} while its TomTom queue fell "
                f"({_f(r['queue'])} m against {_f(r['queue_usual'])} m) and its delay fell ({_f(r['delay'], 1)} s against "
                f"{_f(r['delay_usual'], 1)} s): more counted vehicles with a shorter queue points to the counts or to "
                "usual weeks that were blocked downstream.",
                f"Compare the detector counts of {label} for {window} with the usual weekday and with an upstream site; "
                "check whether the usual weeks were held up downstream (TomTom queue history).")

    # ---- capacity: road users worse without a demand rise; saturation with the cycle below required
    for label, r in rd.items():
        v = vols.get(label)
        if not v or v["now"] < c["min_volume"]:
            continue
        q = _queue_worse(r, c, c["queue_ratio"], c["queue_rise_m"])
        s = _speed_worse(r, c, c["speed_ratio"])
        if (q or s) and v["now"] <= v["usual"] * (1 + c["volume_not_higher_pct"] / 100):
            add("road_worse_without_demand", label,
                (f"{label} carried no more vehicles than usual ({_f(v['now'])} against {_f(v['usual'])} veh/30 min) while "
                 if v["now"] <= v["usual"] else
                 f"{label} carried about as many vehicles as usual ({_f(v['now'])} against {_f(v['usual'])} veh/30 min, "
                 f"{100 * (v['now'] / v['usual'] - 1):+.0f}%) while ")
                + f"{_road_text(r, q, s)}: throughput was limited by something other than demand (a queue from downstream, "
                "works, an incident, or the signal at its capacity).",
                f"Check {label} for {window}: whether its queue reached back from the downstream junction, and any works, "
                "lane closure or incident (TomTom queue, cameras, incident log); confirm in SCATS History whether its "
                "phases ran to their maximum; if it recurs, review the coordination with the downstream site.")
        elif v["now"] > v["usual"] * (1 + c["volume_not_higher_pct"] / 100) and (
                _queue_worse(r, c, c["capacity_queue_ratio"], c["capacity_queue_rise_m"])
                or _speed_worse(r, c, c["capacity_speed_ratio"])):
            q2 = _queue_worse(r, c, c["capacity_queue_ratio"], c["capacity_queue_rise_m"])
            add("demand_reached_capacity", label,
                f"{label} carried more vehicles than usual ({_f(v['now'])} against {_f(v['usual'])} veh/30 min) and "
                f"{_road_text(r, q2, not q2)}: the extra demand reached the approach's capacity.",
                f"Confirm in SCATS History for {window} that the phases serving {label} ran to their maximum; if the "
                "demand recurs on the same weekday, review their maximum times and the splits, and look for its source "
                "(an event or a diversion).")
    if (own and ds is not None and ds_u is not None and records and ds - ds_u >= c["ds_rise"]
            and (n.get("ds_at_least_100") or 0) >= c["saturated_share"] * records
            and (n.get("cl_below_rl") or 0) >= c["below_required_share"] * records):
        add("saturated_below_required", None,
            f"The degree of saturation was 100 or more in {n['ds_at_least_100']} of {records} records ({ds_key[3:]} "
            f"{_f(ds)} against a usual {_f(ds_u)}) and the active cycle stayed below the required cycle in "
            f"{n['cl_below_rl']} of {records} records (active mean {_f(n['cl_mean'], 1)} s, required mean "
            f"{_f(n['rl_mean'], 1)} s): the site ran out of capacity.",
            f"Check whether the cycle was at the subsystem's maximum during {window} and which approaches' phases ran to "
            "their maximum; if the saturation recurs, review the maximum cycle and the splits of the subsystem.")

    # ---- capacity or demand: vehicles not cleared in one green (green failure, 7 Dec 2026). The mean delay against the
    # cycle was too strict (1 of 257 Red approaches on 3 Dec) and the red time from the green share too loose (the
    # share counts every phase serving the approach); TomTom's multi-stop share measures it directly.
    cyc = site["q3"]["components"]["cycle_length"].get("current")
    for label, r in rd.items():
        ms, mu = r.get("multi_stop"), r.get("multi_stop_usual")
        cd, cu = r.get("control_delay"), r.get("delay_usual")
        delay_rose = cd is not None and cu is not None and cd >= cu + c["multi_stop_delay_rise_s"]
        need = c["multi_stop_min_vehicles_with_delay"] if delay_rose else c["multi_stop_min_vehicles"]
        by_stops = (ms is not None and ms >= c["multi_stop_rate"] and r["probe_vehicles"] >= need
                    and (mu is None or ms >= mu + c["multi_stop_rise"]))
        # the mean delay longer than the cycle (8 Dec 2026, green-failure-scan): the average vehicle waited more than a
        # whole cycle, whatever the multi-stop share
        by_delay = (cd is not None and cyc and cd >= c["delay_over_cycle"] * cyc
                    and r["probe_vehicles"] >= c["multi_stop_min_vehicles_with_delay"])
        if not (by_stops or by_delay):
            continue
        v = vols.get(label)
        # more vehicles: above the approach's normal range (4816 Church Street [N], 24 Nov: +5% within its range was
        # read as demand)
        more = bool(v) and v["status"] == ABNORMAL and v["direction"] == "HIGH"
        usual = f"usual {_f(100 * mu)}%" if mu is not None else "usual not known"
        stops = (f"{_f(100 * ms)}% of {r['probe_vehicles']} TomTom probe vehicles stopped more than once ({usual})"
                 if ms is not None else f"{r['probe_vehicles']} TomTom probe vehicles were observed")
        delay = ""
        if r.get("control_delay") is not None and cyc:
            delay = (f", with a mean control delay of {_f(r['control_delay'], 1)} s"
                     + (f" (usual {_f(cu, 1)} s)" if cu is not None else "") + " "
                     + ("longer than" if r["control_delay"] > cyc else "against")
                     + f" a cycle of {_f(cyc, 1)} s")
        vol = (f"; it carried more vehicles than usual ({_f(v['now'])} against {_f(v['usual'])} veh/30 min)" if more else
               f"; it carried no more vehicles than usual ({_f(v['now'])} against {_f(v['usual'])} veh/30 min)" if v else "")
        add("green_failure", label,
            f"On {label}, {stops}{delay}{vol}: vehicles were not cleared in one green.",
            f"Confirm in SCATS History for {window} whether the phases serving {label} ran to their maximum and how "
            "saturated its strategic approach was, and whether its queue reached back from the downstream junction "
            f"(TomTom queue, cameras); if it recurs, review the split and maximum times for {label}"
            + (" and the source of the extra demand." if more else " or the coordination with the downstream site."))
        if more:
            out[-1]["reading"] = "demand"

    # ---- phase operation (SCATS phase records, 16 Dec 2026): the phases serving an approach used all their time in
    # every cycle while they usually gapped out (5092 at 20:00 on 26 Nov: phase A full in 13 of 13 cycles, usually
    # gapping out in 18 of 20); or an approach's queue grew while its phases still gapped out (spare green)
    from . import phase_ops as po_mod
    po = ev.get("phase_ops")
    if po and po.get("available") and po_mod.settings(rules)["relations"]:
        psets = {k: p for k, p in phase_sets(site, ev.get("quarter_view")).items() if not p.startswith("share")}
        done = set()
        for label, ph in psets.items():
            phs = [x.strip() for x in ph.split(",") if x.strip()]
            if not phs or ph in done:
                continue
            # one of its phases newly at full time and none of them gapping out (5092 on 26 Nov 2026: Werribee Street
            # [NW] served by A, newly full in 14 of 14 cycles, and by a phase full most weeks)
            sat = po_mod.saturated(po, rules, phs)
            if not sat or po_mod.spare(po, rules, phs):
                continue
            done.add(ph)
            group = [k for k, p in psets.items() if p == ph]
            v = vols.get(label)
            more = any((vols.get(k) or {}).get("status") == ABNORMAL and (vols.get(k) or {}).get("direction") == "HIGH"
                       for k in group)
            n = po["now"]["phases"]
            full = ", ".join(f"{x} {n[x]['full']} of {n[x]['cycles']}" for x in sat)
            usual = ", ".join(f"{x} {100 * po['usual'][x]['full_share']:.0f}%" for x in sat)
            add("phases_saturated", label,
                f"{po_mod._ph(sat)[0].upper() + po_mod._ph(sat)[1:]}, serving {_and(group)}, ran their full time in "
                f"every or nearly every cycle ({full}) against usually {usual}: the phases used all the time SCATS gave "
                "them.",
                f"SCATS History for {window} should show {po_mod._ph(phs)} running to their allotted time in each cycle; "
                f"if so, review the split and maximum times for {_and(group)} and the cycle limit"
                + (", and the source of the extra demand." if more else ", and whether a queue from downstream held the "
                   "discharge."), group=group)
            if more:
                out[-1]["reading"] = "demand"
        for p in [x for x in out if x["key"] in ("road_worse_without_demand", "green_failure") and x.get("approach")]:
            ph = psets.get(p["approach"])
            if not ph:
                continue
            phs = [x.strip() for x in ph.split(",") if x.strip()]
            sp = po_mod.spare(po, rules, phs)
            if sp and len(sp) == len(phs) and not any(q["key"] == "queue_with_spare_green" and q["approach"] == p["approach"]
                                                      for q in out):
                n = po["now"]["phases"]
                gaps = ", ".join(f"{x} {n[x]['gapped']} of {n[x]['cycles']}" for x in phs)
                add("queue_with_spare_green", p["approach"],
                    f"{po_mod._ph(phs)[0].upper() + po_mod._ph(phs)[1:]}, serving {p['approach']}, gapped out in most "
                    f"cycles ({gaps}) while its road users were worse off: the queue was not from too little green.",
                    f"Look downstream of {p['approach']} first for {window}: its phases ended early for lack of traffic "
                    "while its queue grew, so check the downstream junction, works, lane closures or an incident "
                    "(cameras, incident log) before changing its green.")

    # ---- control: the cycle against the saturation
    cl = site["q3"]["components"]["cycle_length"]
    if ds is not None and ds_u is not None and cl.get("current") is not None and cl.get("usual") is not None:
        diff = cl["current"] - cl["usual"]
        pct = 100 * diff / cl["usual"] if cl["usual"] else 0
        if (abs(diff) >= c["cycle_change_s"] or abs(pct) >= c["cycle_change_pct"]) and abs(ds - ds_u) < c["ds_unchanged"]:
            held = ""
            if records and (n.get("cl_above_rl") or 0) >= 0.5 * records:
                held = (f"; the active cycle stayed above the required cycle in {n['cl_above_rl']} of {records} records "
                        f"(mean {_f(n['cl_mean'], 1)} s against {_f(n['rl_mean'], 1)} s)")
            add("cycle_without_demand", None,
                f"The cycle was {_f(cl['current'], 1)} s against a usual {_f(cl['usual'], 1)} s while the degree of "
                f"saturation did not change {ds_vals}{held}: the cycle change did not come from demand.",
                f"Check the plan, the maximum and minimum cycle and the linking (marriage or divorce) in force for "
                f"{window} against the usual weekday; a changed time-of-day plan or cycle limit gives a cycle change with "
                "unchanged saturation.")
    if (ds is not None and ds_u is not None and records and ds - ds_u >= c["ds_rise_held"]
            and (n.get("cl_below_rl") or 0) >= c["below_required_share"] * records
            and u.get("cl_mean") is not None and n.get("cl_mean") is not None and n["cl_mean"] <= u["cl_mean"]
            and not any(p["key"] == "saturated_below_required" for p in out)):
        add("cycle_held_below_required", None,
            f"The degree of saturation rose ({ds_key[3:]} {_f(ds)} against a usual {_f(ds_u)}) but the active cycle stayed "
            f"below the required cycle in {n['cl_below_rl']} of {records} records and ran no longer than usual "
            f"(mean {_f(n['cl_mean'], 1)} s against a usual {_f(u['cl_mean'], 1)} s): the cycle was held below what the "
            "saturation called for.",
            f"Check the maximum cycle and the plan in force for {window}: whether a lowered maximum, a fixed plan or "
            "the linking held the cycle down; if so, review that limit for this time of day.")

    # ---- control: a phase group's green against its approaches' demand (not when the reference weeks ran different
    # splits or the green-share range is very wide: the usual green is then not one operation)
    from .templates.readings import mixed_splits, WIDE_PP
    sets = phase_sets(site, ev.get("quarter_view"))
    for a in site["q3"]["components"]["phase_service"]["approaches"]:
        if a["status"] != ABNORMAL or a.get("usual") is None or mixed_splits(ev.get("phase_shares") or []):
            continue
        if a.get("p_low") is not None and a.get("p_high") is not None and a["p_high"] - a["p_low"] >= WIDE_PP:
            continue
        label = approach_label(a)
        pp = a["current"] - a["usual"]
        ph = sets.get(label)
        if abs(pp) < c["green_pp"] or not ph:
            continue
        group = [k for k, p in sets.items() if p == ph]
        if any(p["key"] == "green_against_group" and p["approach"] in group for p in out):
            continue                                      # one statement per phase group
        g = [vols[k] for k in group if k in vols]
        o = [v for k, v in vols.items() if k not in group]
        if not g or not o:
            continue
        g_pct = 100 * (sum(v["now"] for v in g) / sum(v["usual"] for v in g) - 1)
        o_pct = 100 * (sum(v["now"] for v in o) / sum(v["usual"] for v in o) - 1)
        gap = g_pct - o_pct
        if abs(gap) >= c["group_volume_gap_pct"] and (gap > 0) != (pp > 0):
            who = _and([k for k in group if k in vols])
            listed = ph.split(",")
            served = ("the phases" if ph.startswith("share") else
                      f"phase {listed[0]}" if len(listed) == 1 else f"phases {_and(listed)}")
            add("green_against_group", label,
                f"The green share of {who} (served by {served}) was {abs(pp):.1f} percentage points "
                f"{'lower' if pp < 0 else 'higher'} than usual while {'its volume' if len(g) == 1 else 'their volume together'} "
                f"changed {g_pct:+.0f}% "
                f"against {o_pct:+.0f}% on the other approaches: the green moved against demand.",
                f"In SCATS History for {window}, find which phases took or gave the green of {who} (phase calls, skips, "
                "pedestrian calls, early gap-out on detectors that miss traffic, a lowered maximum); if it recurs, review "
                "those phases' maximum times and the detector placement.", group=group)
    # ---- control: a phase that usually runs did not run (seen by the LLM at 1741 in three periods, 4 Dec 2026)
    from .templates.readings import UNLISTED
    for g in ev.get("phase_shares") or []:
        if mixed_splits(ev.get("phase_shares") or []) or g["phases"] == UNLISTED or g.get("usual") is None:
            continue
        if g["usual"] >= c["phase_usual_min"] and (g["current"] or 0) <= c["phase_now_max"]:
            listed = g["phases"].split(",")
            name = f"phase {listed[0]}" if len(listed) == 1 else f"phases {_and(listed)}"
            who = f", serving {_and(g['serves'])}," if g.get("serves") else ""
            add("phase_not_run", None,
                f"{name[0].upper() + name[1:]}{who} took {g['current'] or 0:.1f}% of the cycle against a usual "
                f"{g['usual']:.1f}%: the phase did not run (skipped or not called).",
                f"In SCATS History for the period, check whether {name} was skipped or never called (no demand on its "
                "detectors, a detector that stopped calling, a skip or plan setting); if its movement had traffic, "
                "review the detectors and the phase settings.")
    # ---- control: the subsystem's control state from the subsystem_status files (coordination.py, 7 Dec 2026)
    from . import coordination as co_mod
    co = ctx.get("coordination")
    diff = co_mod.differences(co, rules)
    if diff["manual"]:
        add("operator_applied", None,
            f"{_and(diff['manual'])[0].upper() + _and(diff['manual'])[1:]}"
            + ("" if (co.get("usual") or {}) else " (its usual state is not known)")
            + ": the subsystem ran on a value set by an operator.",
            f"Confirm in the SCATS operator log who applied the {co['now']['manual'][0]['what']}"
            + (f" at {co['now']['manual'][0]['from']}" if co["now"]["manual"][0].get("from") else "")
            + " and why, and whether it was removed; if it is applied at this time on other days, review it against "
            "the site's demand.")
    if diff["held"]:
        usual = "" if (co.get("usual") or {}) else " (its usual state is not known)"
        # a locked cycle with the active cycle below the required cycle: the lock, not the site's capacity, kept the
        # cycle short (3393 at 12:00 on 12 Dec 2026: cycle locked at 120 s against 139.7 s required, usual 160 s)
        below = next((p for p in out if p["key"] == "saturated_below_required"), None)
        cycle_locked = any("cycle length" in h for h in diff["held"])
        if below and cycle_locked:
            below["reading"] = "plan"
            below["fact"] = below["fact"].rstrip(".") + "; the cycle length was locked, so the cycle was held below " \
                "what the saturation called for."
        add("control_held", None,
            f"{_and(diff['held'])[0].upper() + _and(diff['held'])[1:]}{usual}: the setting was held rather than adapted"
            + (", which kept the active cycle below the required cycle." if below and cycle_locked else "."),
            f"Check in SCATS why {_and(diff['held'])} during {window} (an operator action, a schedule or a fallback) and "
            "whether it is still in force; if not intended, release it.")
    if diff["coordination"]:
        link = (co["now"].get("offset") or {}).get("link_site")
        add("coordination_not_usual", None,
            f"{_and(diff['coordination'])[0].upper() + _and(diff['coordination'])[1:]}: the subsystem's coordination "
            "differed from its usual state.",
            f"Compare the subsystem's marriage, link plan and offset for {window} with the usual weekday in SCATS "
            "History; if the difference recurs, review the link plan selection and the offsets"
            + (f" with the neighbouring subsystem of site {link}." if link else " with the neighbouring subsystems."))
    # ---- control: the cycle set by an SA of a married subsystem (strategic_monitor files, 14 Dec 2026)
    from . import strategic as sm_mod
    elsewhere = sm_mod.points(ctx.get("strategic"), rules)["partner_set_cycle"]
    # only when the site's own demand did not rise (338 on 26 Nov 2026: Mitcham Road +84% and the subsystem DS 98
    # against 60 were read as a subsystem decision because of "not at this site")
    if elsewhere and (cl["status"] == ABNORMAL or site["q3"]["components"]["cycle_stability"]["status"] == ABNORMAL) \
            and not_rising(site, rules):
        add("cycle_set_elsewhere", None,
            f"{elsewhere[0].upper() + elsewhere[1:]}: the cycle followed demand elsewhere, not at this site.",
            f"Check in SCATS History for {window} why the married subsystem's SA set the common cycle and whether the "
            "marriage suits this site at this time; if it recurs, review the marriage and the subsystem's cycle limits.")
    cs = site["q3"]["components"]["cycle_stability"]
    if diff["changes"] and (cl["status"] == ABNORMAL or cs["status"] == ABNORMAL):
        what = (f"the cycle was {_f(cl['current'], 1)} s against a usual {_f(cl['usual'], 1)} s"
                if cl["status"] == ABNORMAL else
                f"Cycle Stability was {_f(cs['current'], 1)} against a usual {_f(cs['usual'], 1)}")
        texts = [x["text"] for x in diff["changes"][:3]]
        add("coordination_switched", None,
            f"{_and(texts)[0].upper() + _and(texts)[1:]}, inside the period, and {what}: the change of coordination "
            "moved the cycle within the period.",
            f"In SCATS History, check the coordination changes at {_and([x['time'] for x in diff['changes'][:3]])} and "
            "what triggered them (subsystem votes, a schedule or an operator); if they recur at this time, review the "
            "marriage and link plan settings of the subsystem.")
    order = ["data", "capacity", "plan", "other_phases", "demand"]
    # within a reading, the most direct statement first: a phase that did not run, a value set by an operator or held
    out.sort(key=lambda p: (order.index(p["reading"]), p["key"] not in ("phase_not_run", "operator_applied", "control_held")))
    return out


def not_rising(site: dict, rules: dict | None = None) -> bool:
    """No assessed approach carries more vehicles than usual beyond the tolerance (demand did not rise)."""
    c = settings(rules)
    vols = volumes(site)
    return bool(vols) and all(v["now"] <= v["usual"] * (1 + c["volume_not_higher_pct"] / 100) or v["status"] != ABNORMAL
                              for v in vols.values()) \
        and sum(v["now"] for v in vols.values()) <= sum(v["usual"] for v in vols.values()) * (1 + c["volume_not_higher_pct"] / 100)


def road_unaffected(tomtom: dict | None, link_speed: dict | None, rules: dict | None = None) -> str | None:
    """A sentence when road users were not worse off: the link speed within 10% of usual (or faster) on every
    approach that has one, at least two of them, and no TomTom queue grown 1.5 times and by 50 m. None otherwise
    (review of the PM peak, 3 Dec 2026: at most small-change Red sites every link speed was usual, and nothing said so)."""
    c = settings(rules)
    rd = road(tomtom, link_speed)
    speeds = {k: r for k, r in rd.items() if "speed" in r}
    if len(speeds) < 2:
        return None
    if any(r["speed"] < (1 - c["road_speed_tolerance"]) * r["speed_usual"] for r in speeds.values()):
        return None
    if any(_queue_worse(r, c, c["queue_ratio"], c["queue_rise_m"]) for r in rd.values()):
        return None
    return (f"the link speed on every approach with one ({len(speeds)}) was within {c['road_speed_tolerance'] * 100:.0f}% of "
            "usual or faster")


def small_findings(site: dict, rules: dict | None = None) -> list[str] | None:
    """The findings in words when every one is below its practical size (volume under 40 veh/30 min or 20%, green
    under 5 percentage points, stability under 10 points lower, cycle under 10 s from usual); None when any is not."""
    c = settings(rules)
    out = []
    for a in site["q1"]["approaches"]:
        if a["status"] != ABNORMAL:
            continue
        d = a["current"] - a["usual"]
        if abs(d) >= c["minor_volume_veh"] and abs(100 * d / a["usual"]) >= c["minor_volume_pct"]:
            return None
        out.append(f"{approach_label(a)} {d:+.0f} veh/30 min ({100 * d / a['usual']:+.0f}%)")
    comps = site["q3"]["components"]
    for a in comps["phase_service"]["approaches"]:
        if a["status"] != ABNORMAL or a.get("usual") is None:
            continue
        d = a["current"] - a["usual"]
        if abs(d) >= c["minor_green_pp"]:
            return None
        out.append(f"green to {approach_label(a)} {d:+.1f} percentage points")
    st, cl = comps["cycle_stability"], comps["cycle_length"]
    if st["status"] == ABNORMAL:
        d = st["current"] - st["usual"]
        if -d >= c["minor_stability"]:
            return None
        out.append(f"Cycle Stability {d:+.1f} points")
    if cl["status"] == ABNORMAL:
        d = cl["current"] - cl["usual"]
        if abs(d) >= c["minor_cycle_s"]:
            return None
        out.append(f"cycle {d:+.1f} s")
    return out or None
