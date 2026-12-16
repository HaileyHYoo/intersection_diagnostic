"""`python main.py phase-dump --site 4449 --end 2026-11-19T08:30`: every scats/site_phase and site_signal_group record
of a site in a period (16 Dec 2026), to learn whether they give the actual phase times per cycle and how each phase
ended (gapped out, ran to its maximum, skipped). Reads InfluxDB only; nothing is changed.

Outputs (out/phase_dump/): site_phase_<site>_<stamp>.csv (one row per record, fields side by side),
site_signal_group_<site>_<stamp>.csv, and phase_runs_<site>_<stamp>.csv (consecutive records of the same phase
joined: start, end, seconds, the last ElapsedPhaseTime / RemainingPhaseTime and the gap flags seen), with a summary.
"""
from __future__ import annotations

import csv
from collections import Counter, defaultdict
from datetime import timedelta
from pathlib import Path
from statistics import median

from .. import ids
from ..sources.influx import flux_string, flux_time


def _rows(influx, measurement: str, site: str, region: str, period) -> list[dict]:
    flux = (f'from(bucket: "scats")\n  |> range(start: {flux_time(period.start)}, stop: {flux_time(period.end)})\n'
            f"  |> filter(fn: (r) => r._measurement == {flux_string(measurement)})\n"
            f"  |> filter(fn: (r) => r.SiteNo == {flux_string(site)})\n"
            f"  |> filter(fn: (r) => r.Region == {flux_string(region)})\n"
            "  |> map(fn: (r) => ({r with _value: string(v: r._value)}))\n"
            '  |> group()\n  |> sort(columns: ["_time"])')
    return influx.rows(flux)


def _wide(rows: list[dict], keys: tuple) -> tuple[list[dict], list[str]]:
    """One row per (time, tags) with the fields side by side."""
    out, fields = {}, set()
    for r in rows:
        k = (str(r["time"]),) + tuple(str(r.get(t) or "") for t in keys)
        e = out.setdefault(k, {"time": k[0], **dict(zip(keys, k[1:]))})
        e[r["field"]] = r["value"]
        fields.add(r["field"])
    return [out[k] for k in sorted(out)], sorted(fields)


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def runs(phase_rows: list[dict]) -> list[dict]:
    """Consecutive records with the same CurrentPhase joined into one phase run."""
    out, cur = [], None
    for r in phase_rows:
        ph = r.get("CurrentPhase")
        if cur is None or ph != cur["phase"]:
            if cur:
                out.append(cur)
            cur = {"phase": ph, "start": r["time"], "end": r["time"], "records": 0, "elapsed_max": None,
                   "remaining_last": None, "calculated": None, "gapped": 0, "gap_done": 0, "extension": 0,
                   "intervals": Counter(), "next": r.get("NextPhase")}
        cur["end"], cur["records"] = r["time"], cur["records"] + 1
        e = _num(r.get("ElapsedPhaseTime"))
        if e is not None:
            cur["elapsed_max"] = e if cur["elapsed_max"] is None else max(cur["elapsed_max"], e)
        cur["remaining_last"] = _num(r.get("RemainingPhaseTime")) if r.get("RemainingPhaseTime") is not None else cur["remaining_last"]
        cur["calculated"] = _num(r.get("PhaseTimeCalculated")) if r.get("PhaseTimeCalculated") is not None else cur["calculated"]
        cur["gapped"] += int(str(r.get("PhaseGappedStatus")) == "1")
        cur["gap_done"] += int(str(r.get("GapDone")) == "1")
        cur["extension"] += int(str(r.get("ExtensionGreenStatus")) == "1")
        if r.get("CurrentPhaseInterval"):
            cur["intervals"][r["CurrentPhaseInterval"]] += 1
    if cur:
        out.append(cur)
    for x in out:
        x["intervals"] = "; ".join(f"{k} {v}" for k, v in x["intervals"].most_common())
    return out


def dump(source, settings, site: str, period, out_dir) -> tuple[str, list[Path]]:
    site = ids.site(site)
    region = settings.region
    influx = source.influx
    stamp = period.local_end.strftime("%Y%m%d_%H%M") if hasattr(period, "local_end") else \
        period.end.strftime("%Y%m%d_%H%M")              # the local end of the period (08:30, not 21:30 UTC)
    folder = Path(out_dir) / "phase_dump"
    folder.mkdir(parents=True, exist_ok=True)
    phase, pf = _wide(_rows(influx, "site_phase", site, region, period), ("CurrentPhase", "NextPhase"))
    sg, sf_ = _wide(_rows(influx, "site_signal_group", site, region, period), ("SignalGroups",))
    paths = []
    for name, rows, cols in (("site_phase", phase, ["time", "CurrentPhase", "NextPhase"] + pf),
                             ("site_signal_group", sg, ["time", "SignalGroups"] + sf_)):
        p = folder / f"{name}_{site}_{stamp}.csv"
        with p.open("w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)
        paths.append(p)
    rs = runs(phase)
    p = folder / f"phase_runs_{site}_{stamp}.csv"
    cols = ["phase", "next", "start", "end", "records", "elapsed_max", "remaining_last", "calculated", "gapped",
            "gap_done", "extension", "intervals"]
    with p.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        w.writerows(rs)
    paths.append(p)
    # summary
    times = sorted({r["time"] for r in phase})
    from datetime import datetime
    ts = [datetime.fromisoformat(t) for t in times]
    gaps = [(b - a).total_seconds() for a, b in zip(ts, ts[1:])]
    per = defaultdict(list)
    for x in rs[1:-1]:                                  # the first and last runs are cut by the period
        if x["elapsed_max"] is not None:
            per[x["phase"]].append(x["elapsed_max"])
    lines = [f"site_phase for site {site}, {period.label()} (Region {region})",
             f"  records: {len(phase)} at {len(times)} times; seconds between records: median "
             f"{median(gaps) if gaps else None}, max {max(gaps) if gaps else None}",
             f"  fields: {', '.join(pf)}",
             f"  phase runs: {len(rs)}; per phase (count, median / max ElapsedPhaseTime): " + "; ".join(
                 f"{k} {len(v)}, {median(v):.0f} / {max(v):.0f}" for k, v in sorted(per.items())),
             f"  site_signal_group: {len(sg)} records; fields: {', '.join(sf_)}"]
    return "\n".join(lines), paths
