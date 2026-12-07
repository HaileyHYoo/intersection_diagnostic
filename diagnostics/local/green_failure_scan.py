"""Every TomTom approach whose mean control delay is longer than the site's cycle (8 Dec 2026).

    python main.py green-failure-scan --end "0800=2026-11-24T08:30" "1700=2026-11-24T17:30" [--ratio 1.0] [--report]

A mean delay longer than the cycle means the average probe vehicle waited more than a whole cycle: it was not cleared
in one green. The Red diagnosis sees this only at Red sites; a site that is always congested is Normal (its usual
state), and a Detector Health or Grey site is never diagnosed. This scan reads, for each period, the TomTom movement
records of the whole network in one query (and of each reference week for the usual delay), the cycle length of every
site (IntersectionPerfKpi AvgCycle, else the subsystem's active cycle from subsystem_status), and lists the approaches
with delay / cycle at or above --ratio, with the site's category and why. --report then writes the audit reports
(audit-reports --only) of the sites found, so the Red reports can be read beside the list.

Outputs (out/green_failure_scan/<stamp>/): scan.md, scan.html, scan.csv.
"""
from __future__ import annotations

import csv
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import median

from .. import subsystems
from ..measures import Measures
from ..templates import d002
from ..timewin import reference_periods

COLUMNS = ["period", "site", "name", "category", "why", "approach", "control_delay_s", "usual_control_delay_s",
           "usual_weeks", "cycle_s", "cycle_from", "delay_over_cycle", "vehicles", "multi_stop_rate", "stops_per_vehicle",
           "small_sample"]


def _turn_rows(source, start, end) -> dict[str, list[dict]]:
    """{site: TomTom movement rows} of the whole network in one query."""
    feed = source._feed("tomtom_turn_kpi")
    rows = source._query("tomtom_turn_kpi", start, end, fields=list(feed["fields"].values()))
    out = defaultdict(list)
    for r in source._logical(feed, rows, {"approach": (feed["approach_tag"], str), "exit": (feed["exit_tag"], str)}):
        if r["site"]:
            out[r["site"]].append(r)
    return out


def delays(source, period, rules) -> dict[str, dict[str, dict]]:
    """{site: {TomTom approach: aggregate values}} for one period."""
    label = source.schema["influx"]["sources"]["tomtom_turn_kpi"].get("timestamp_label", "end")
    return {site: d002.aggregate(rows, period, rules, label) for site, rows in _turn_rows(source, period.start, period.end).items()}


def usual_delays(source, period, rules, progress=print) -> dict[tuple, dict]:
    """{(site, approach): {"control_delay_s": median, "weeks": n}} over the reference weeks (at least 2 weeks)."""
    per = defaultdict(list)
    for p in reference_periods(period, rules)[0]:
        try:
            for site, aps in delays(source, p, rules).items():
                for ap, v in aps.items():
                    if v.get("control_delay_s") is not None:
                        per[(site, ap)].append(v["control_delay_s"])
        except Exception as exc:  # noqa: BLE001 - a week that cannot be read is left out
            progress(f"  reference week {p.label()} not read ({type(exc).__name__})")
    need = rules["tomtom"].get("reference_min_weeks", 2)
    return {k: {"control_delay_s": round(median(v), 1), "weeks": len(v)} for k, v in per.items() if len(v) >= need}


def cycles(source, settings, period) -> dict[str, tuple[float, str]]:
    """{site: (cycle s, where from)}: the site's AvgCycle, else its subsystem's mean active cycle."""
    m = Measures(source, settings.rules, settings.schema)
    kpi, _ = m.site_kpi([period])
    out = {site: (round(v["cycle_length"], 1), "site KPI") for site, v in kpi.get(period.key, {}).items()
           if v.get("cycle_length")}
    try:
        feed = dict(settings.schema["influx"]["fallbacks"]["cycle_length"])
        feed.pop("filters", None)
        rows = source._query("subsystem_status", period.start, period.end, fields=["ActiveCycleLength"], feed=feed)
        acc = defaultdict(list)
        for r in rows:
            try:
                acc[(int(r[feed["region_no_tag"]]), int(r[feed["subsystem_no_tag"]]))].append(float(r["value"]))
            except (KeyError, TypeError, ValueError):
                continue
        sites, _ = subsystems._map()
        for site, e in sites.items():
            v = acc.get((e.get("region_no"), e.get("subsystem_no")))
            if site not in out and v and e.get("subsystem_no"):
                out[site] = (round(sum(v) / len(v), 1), "subsystem active cycle")
    except Exception:  # noqa: BLE001 - the site KPI alone
        pass
    return out


def _name(source, site: str, ap: str) -> str:
    info = (source.tomtom_mapping(site).get("approaches") or {}).get(ap) or {}
    if info.get("street"):
        return f"{info['street']} [{info.get('direction') or '?'}]"
    return f"TomTom approach {ap}"


def scan(svc, periods: list[tuple[str, str]], ratio: float = 1.0, usual: bool = True, progress=print) -> list[dict]:
    rules, out = svc.settings.rules, []
    adequate = rules["tomtom"]["adequate_quarters"]
    for label, end in periods:
        view = svc.screen(end)
        run = svc.store.get_run(view["run_id"])["payload"]
        period = svc.period(end)
        sites = {s["site"]: s for s in run["sites"]}
        progress(f"{label}: {run['period']['local']} - reading TomTom for the network")
        now = delays(svc.source, period, rules)
        cyc = cycles(svc.source, svc.settings, period)
        ref = usual_delays(svc.source, period, rules, progress) if usual else {}
        found = 0
        for site, aps in now.items():
            if site not in cyc:
                continue
            c, origin = cyc[site]
            for ap, v in aps.items():
                d = v.get("control_delay_s")
                if d is None or not c or (v.get("quarters_by") or {}).get("control_delay", 0) < adequate:
                    continue
                if d / c < ratio:
                    continue
                s = sites.get(site) or {}
                u = ref.get((site, ap)) or {}
                out.append({"period": label, "site": site, "name": s.get("name") or "", "category": s.get("label") or "not screened",
                            "why": "; ".join(s.get("reasons") or []), "approach": _name(svc.source, site, ap),
                            "control_delay_s": d, "usual_control_delay_s": u.get("control_delay_s"),
                            "usual_weeks": u.get("weeks"), "cycle_s": c, "cycle_from": origin,
                            "delay_over_cycle": round(d / c, 2), "vehicles": v.get("vehicles"),
                            "multi_stop_rate": v.get("multi_stop_rate"), "stops_per_vehicle": v.get("stops_per_vehicle"),
                            "small_sample": (v.get("vehicles") or 0) < 5})
                found += 1
        progress(f"  {found} approaches with a mean control delay at or above {ratio:g} x the cycle")
    return sorted(out, key=lambda r: (r["period"], -r["delay_over_cycle"]))


def markdown(rows: list[dict], ratio: float, periods: list) -> str:
    from collections import Counter
    L = [f"# Mean TomTom control delay at or above {ratio:g} x the cycle", "",
         "Each row is one TomTom approach in one period (at least two quarter-hours observed). Delay / cycle above 1: "
         "the average probe vehicle waited longer than a whole cycle. Usual = median of the reference weeks. "
         "Small sample: fewer than 5 probe vehicles.", ""]
    for label, _ in periods:
        rs = [r for r in rows if r["period"] == label]
        cats = Counter(r["category"] for r in rs)
        L += [f"## {label}: {len(rs)} approaches at {len({r['site'] for r in rs})} sites", "",
              "Categories: " + (", ".join(f"{k} {v}" for k, v in cats.most_common()) or "none"), "",
              "| Site | Approach | Delay (s) | Usual (s) | Cycle (s) | Delay / cycle | Vehicles | Multi-stop | Category | Why |",
              "|---|---|---:|---:|---:|---:|---:|---:|---|---|"]
        for r in rs:
            u = "" if r["usual_control_delay_s"] is None else f"{r['usual_control_delay_s']:.1f} ({r['usual_weeks']} wk)"
            ms = "" if r["multi_stop_rate"] is None else f"{100 * r['multi_stop_rate']:.0f}%"
            veh = f"{r['vehicles']}" + (" (small)" if r["small_sample"] else "")
            cyc = f"{r['cycle_s']:.0f}" + ("" if r["cycle_from"] == "site KPI" else " (subsystem)")
            L.append(f"| {r['site']} {r['name']} | {r['approach']} | {r['control_delay_s']:.1f} | {u} | {cyc} | "
                     f"{r['delay_over_cycle']:.2f} | {veh} | {ms} | {r['category']} | {r['why']} |")
        L.append("")
    return "\n".join(L)


def save(rows: list[dict], ratio: float, periods: list, out_dir) -> Path:
    from .examples import to_html
    folder = Path(out_dir) / "green_failure_scan" / datetime.now().strftime("%Y%m%d_%H%M")
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "scan.csv").open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)
    text = markdown(rows, ratio, periods)
    (folder / "scan.md").write_text(text, encoding="utf-8")
    (folder / "scan.html").write_text(to_html(text, "Delay longer than the cycle"), encoding="utf-8")
    return folder
