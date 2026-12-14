"""What the values of the SCATS files look like (7 Dec 2026): a small summary to read field meanings from, so that
a day of files (about 14 GB) need not be sent anywhere.

    python main.py scats-profile --kind subsystem_status --date 2026-11-26 [--every 5] [--out profile.md]
    python main.py scats-profile --kind strategic_monitor --date 2026-11-26 --every 30

For every field (nested fields as Parent.Field): distinct values, the most frequent ones, the share of non-zero
values and the range; for subsystem_status also how often each field changes between two reports of the same
subsystem, the time between reports, the lag of the record time behind the file name, the relation between
marriage, LinkPlanSite and LinkPlanOffset, and short sequences around changes of the fields whose meaning is open
(FallbackTime, MarriageCounter, the operator-applied durations). Every value is counted; no record is copied out
except the sequences of numbers.
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path
from statistics import median

from .. import scats_files as sf

SKIP = {"RawData"}
SEQUENCE_FIELDS = ("FallbackTime", "MarriageStatus.MarriageCounter", "MarriageStatus.MarriageDivorceStatus",
                   "MarriageStatus.MarriageDivorceVote", "CycleLengthTimeRemaining", "SubsystemPlanRemaining",
                   "LinkPlanRemaining", "LinkPlanOffsetRemaining", "MarriageDivorceTimeRemaining",
                   "FixedTimePlanRemaining", "LinkPlanOffset", "LinkPlanData.ActiveLinkPlan", "VotedLinkPlan")


def _flat(rec: dict, prefix: str = ""):
    for k, v in rec.items():
        if k in SKIP:
            continue
        if isinstance(v, dict):
            yield from _flat(v, prefix + k + ".")
        elif isinstance(v, list):
            yield prefix + k + "[len]", len(v)
            for x in v[:1]:
                if isinstance(x, dict):
                    yield from _flat(x, prefix + k + "[].")
                else:
                    yield prefix + k + "[]", x
        else:
            yield prefix + k, v


def _num(v):
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (int, float)):
        return v
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _q(xs: list, p: float):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(p * len(xs)))] if xs else None


class Blocks:
    """strategic_monitor checks across the records of one subsystem: a Header, its SA and LK records, a SplitPlan and an
    End, in that order in a file (14 Dec 2026)."""

    def __init__(self):
        self.c = Counter()
        self.lag_by_region = defaultdict(list)
        self.phase_time_ratio = []
        self.lanes = Counter()

    def add(self, block: dict, file_time):
        h, c = block["h"], self.c
        c["blocks"] += 1
        try:
            self.lag_by_region[h.get("Region")].append((file_time - datetime.fromisoformat(h["DateTime"])).total_seconds())
        except (KeyError, TypeError, ValueError):
            pass
        cyc = _num(h.get("ActualCycleTime")) or 0
        crl = h.get("SACrlCycleTime")
        if crl:
            c["controlling_sa_set"] += 1
            sa = [x for x in block["sa"] if x.get("SALKNo") == crl]
            if sa:
                c["controlling_sa_in_block"] += 1
                ds = [l.get("DS") or 0 for l in sa[0].get("LaneData") or []]
                if ds and max(ds) == h.get("DS"):
                    c["header_ds_is_its_highest_lane_ds"] += 1
        for x in block["sa"]:
            c["sa"] += 1
            c["sa_with_phases_list"] += int(bool(x.get("Phases")))
            pt = _num(x.get("PhaseTime"))
            if pt and cyc:
                self.phase_time_ratio.append(pt / cyc)
            for l in x.get("LaneData") or []:
                self.lanes["lanes"] += 1
                ds, mf, rf = l.get("DS") or 0, l.get("MeasuredFlow") or 0, l.get("ReconstitutedFlow") or 0
                self.lanes["ds_0"] += int(ds == 0)
                self.lanes["ds_over_100"] += int(ds > 100)
                self.lanes["ds_set_flow_0"] += int(ds > 0 and mf == 0)
                self.lanes["reconstituted_above_measured"] += int(rf > mf)
                self.lanes["reconstituted_below_measured"] += int(rf < mf)
        for sp in block["sp"]:
            t = sp.get("TimeForPhases") or []
            if len(t) < 2:
                continue
            c["splitplans"] += 1
            c["splitplan_first_has_bit_128"] += int(t[0] >= 128)
            total = (t[0] & 127) + sum(t[1:])
            c["splitplan_sums_to_98_104_as_percent"] += int(98 <= total <= 104)
            c["splitplan_rest_sums_to_cycle"] += int(abs(sum(t[1:]) - cyc) <= 2)

    def result(self) -> dict:
        r = self.phase_time_ratio
        return {"counts": dict(self.c), "lanes": dict(self.lanes),
                "sa_phase_time_over_cycle": {"p10": _q(r, 0.1), "median": _q(r, 0.5), "p90": _q(r, 0.9),
                                             "share_above_1": round(sum(x > 1 for x in r) / len(r), 3) if r else None},
                "file_minus_header_time_s_by_region": {k: {"median": _q(v, 0.5), "p90": _q(v, 0.9), "max": max(v)}
                                                       for k, v in sorted(self.lag_by_region.items()) if v}}


class Fields:
    def __init__(self):
        self.values = defaultdict(Counter)
        self.count = Counter()

    def add(self, group: str, rec: dict):
        for k, v in _flat(rec):
            key = f"{group}:{k}" if group else k
            self.count[key] += 1
            c = self.values[key]
            if len(c) < 5000 or v in c:
                c[v if not isinstance(v, list) else str(v)] += 1

    def table(self) -> list[dict]:
        out = []
        for k in sorted(self.values):
            c, n = self.values[k], self.count[k]
            nums = [(_num(v), m) for v, m in c.items() if _num(v) is not None]
            nz = sum(m for v, m in c.items() if v not in (0, "0", "", None, 0.0))
            out.append({"field": k, "records": n, "distinct": len(c) if len(c) < 5000 else "5000+",
                        "non_zero_share": round(nz / n, 4) if n else None,
                        "min": min(x for x, _ in nums) if nums else None, "max": max(x for x, _ in nums) if nums else None,
                        "top": [[v, m] for v, m in c.most_common(8)]})
        return out


def profile(cfg: dict, kind: str, day: date, every: int = 1, limit: int | None = None, progress=None) -> dict:
    files = sf.files_of_day(cfg, kind, day)
    if not files:
        raise SystemExit(f"No {kind} files for {day} under {cfg.get(kind + '_dir') or '(no folder configured)'}; set "
                         f"{sf.ENV[kind]} or rules.json scats_files.{kind}_dir.")
    picked = files[::max(1, every)][:limit] if limit else files[::max(1, every)]
    fields = Fields()
    per_file, lags, groups = [], [], Counter()
    last: dict[tuple, dict] = {}
    changes, compared = Counter(), 0
    intervals = []
    sequences = defaultdict(list)
    blocks = Blocks()
    joint = Counter()
    phase_vs_type = Counter()
    offsets_by_flag = defaultdict(Counter)
    for i, (t, p) in enumerate(picked):
        try:
            recs = sf.load(p)
        except Exception as exc:  # noqa: BLE001
            per_file.append({"file": p.name, "error": f"{type(exc).__name__}"})
            continue
        subs = set()
        block = None
        for r in recs:
            if kind == "strategic_monitor" and isinstance(r, dict):
                typ = r.get("Type")
                if typ == "Header":
                    if block:
                        blocks.add(block, t)
                    block = {"h": r, "sa": [], "lk": [], "sp": []}
                elif block is not None and typ == "SALK":
                    block["sa" if r.get("SubType") == "SA" else "lk"].append(r)
                elif block is not None and typ == "SplitPlan":
                    block["sp"].append(r)
                elif block is not None and typ == "End":
                    blocks.add(block, t)
                    block = None
            if not isinstance(r, dict):
                continue
            if kind == "strategic_monitor":
                g = r.get("Type", "?") + (f"/{r['SubType']}" if r.get("SubType") else "")
                groups[g] += 1
                fields.add(g, r)
                if r.get("Type") == "Header" and r.get("DateTime"):
                    try:
                        lags.append((t - datetime.fromisoformat(r["DateTime"])).total_seconds())
                    except ValueError:
                        pass
                continue
            groups["keys:" + ",".join(sorted(r))] += 1
            fields.add("", r)
            key = (r.get("RegionNo"), r.get("SubsystemNo"))
            subs.add(key)
            try:
                ts = datetime.fromisoformat(r["Timestamp"])
                lags.append((t - ts).total_seconds())
            except (KeyError, ValueError):
                ts = None
            flat = dict(_flat(r))
            m, ls, off = flat.get("MarriageStatus.MarriageDivorceStatus"), flat.get("LinkPlanSite"), flat.get("LinkPlanOffset")
            joint[(f"married={m}", f"link_site={'set' if ls else 0}", f"offset={'non-zero' if str(off) not in ('0', '') else 0}")] += 1
            phase_vs_type[(f"phase={'set' if flat.get('LinkPlanPhase.Phase') else 'empty'}",
                           f"OffsetTypeFlag={flat.get('LinkPlanPhase.OffsetTypeFlag')}")] += 1
            if str(off) not in ("0", ""):
                offsets_by_flag[f"OffsetTypeFlag={flat.get('LinkPlanPhase.OffsetTypeFlag')}"][_num(off)] += 1
            prev = last.get(key)
            if prev is not None and ts is not None and prev["_ts"] is not None and ts > prev["_ts"]:
                compared += 1
                intervals.append((ts - prev["_ts"]).total_seconds())
                for k, v in flat.items():
                    if k != "Timestamp" and prev.get(k) != v:
                        changes[k] += 1
                        if k in SEQUENCE_FIELDS and len(sequences[k]) < 12:
                            sequences[k].append({"subsystem": f"{key[0]}-{key[1]}", "time": r["Timestamp"],
                                                 "from": prev.get(k), "to": v,
                                                 **({"counter": flat.get("MarriageStatus.MarriageCounter"),
                                                     "vote": flat.get("MarriageStatus.MarriageDivorceVote")}
                                                    if k.startswith("MarriageStatus") else {})})
            if ts is not None:
                last[key] = {**flat, "_ts": ts}
        if block:
            blocks.add(block, t)
        per_file.append({"file": p.name, "records": len(recs), "subsystems": len(subs)})
        if progress:
            progress(i + 1, len(picked))
    ok = [f for f in per_file if "records" in f]
    out = {
        "kind": kind, "day": day.isoformat(), "files_in_day": len(files), "files_read": len(picked), "every": every,
        "first_file": files[0][1].name, "last_file": files[-1][1].name,
        "records_per_file": {"min": min((f["records"] for f in ok), default=None),
                             "median": median([f["records"] for f in ok]) if ok else None,
                             "max": max((f["records"] for f in ok), default=None)},
        "broken_files": [f for f in per_file if "error" in f][:20],
        "record_groups": groups.most_common(30),
        "file_name_minus_record_time_s": {"min": min(lags, default=None), "p10": _q(lags, 0.1), "median": _q(lags, 0.5),
                                          "p90": _q(lags, 0.9), "max": max(lags, default=None)},
        "fields": fields.table(),
    }
    if kind == "strategic_monitor":
        out["blocks"] = blocks.result()
    if kind == "subsystem_status":
        out["subsystems_per_file"] = {"median": median([f["subsystems"] for f in ok]) if ok else None}
        out["report_interval_s"] = {"median": _q(intervals, 0.5), "p90": _q(intervals, 0.9), "max": max(intervals, default=None),
                                    "note": "between two reports of a subsystem in the files read (with --every > 1, "
                                            "only within a file)"}
        out["changes_between_reports"] = {"pairs": compared,
                                          "share_changed": {k: round(v / compared, 4) for k, v in changes.most_common()}
                                          if compared else {}}
        out["married_link_site_offset"] = [[list(k), v] for k, v in joint.most_common()]
        out["phase_and_offset_type_flag"] = [[list(k), v] for k, v in phase_vs_type.most_common()]
        out["offset_values_by_offset_type_flag"] = {k: {"min": min(c), "max": max(c), "top": c.most_common(10)}
                                                     for k, c in offsets_by_flag.items()}
        out["sequences_at_changes"] = sequences
    return out


def markdown(p: dict) -> str:
    L = [f"# SCATS {p['kind']} profile, {p['day']}", "",
         f"- files in the day: {p['files_in_day']} ({p['first_file']} to {p['last_file']}); read: {p['files_read']} "
         f"(every {p['every']})",
         f"- records per file: {p['records_per_file']}",
         f"- file name minus record time (s): {p['file_name_minus_record_time_s']}"]
    for k in ("subsystems_per_file", "report_interval_s"):
        if k in p:
            L.append(f"- {k.replace('_', ' ')}: {p[k]}")
    if p["broken_files"]:
        L.append(f"- broken files: {p['broken_files']}")
    L += ["", "## Record groups", ""] + [f"- {g}: {n}" for g, n in p["record_groups"]]
    L += ["", "## Fields", "", "| field | records | distinct | non-zero | min | max | most frequent (value: count) |",
          "|---|---:|---:|---:|---:|---:|---|"]
    for f in p["fields"]:
        top = ", ".join(f"{v!r}: {n}" for v, n in f["top"])
        L.append(f"| {f['field']} | {f['records']} | {f['distinct']} | {f['non_zero_share']} | {f['min']} | {f['max']} | {top} |")
    if "blocks" in p:
        b = p["blocks"]
        L += ["", "## Checks across a subsystem's records (Header, SA, LK, SplitPlan)", "",
              f"- counts: {b['counts']}", f"- lanes of the SA records (every lane): {b['lanes']}",
              f"- SA PhaseTime / the header's ActualCycleTime: {b['sa_phase_time_over_cycle']}",
              "- file time minus header DateTime (s) by region: " + "; ".join(
                  f"{k} {v['median']}/{v['p90']}/{v['max']}" for k, v in b["file_minus_header_time_s_by_region"].items())]
    if "changes_between_reports" in p:
        c = p["changes_between_reports"]
        L += ["", f"## Changes between two reports of a subsystem ({c['pairs']} pairs)", ""]
        L += [f"- {k}: {v}" for k, v in c["share_changed"].items()]
        L += ["", "## Marriage, LinkPlanSite and LinkPlanOffset together", ""]
        L += [f"- {', '.join(k)}: {v}" for k, v in p["married_link_site_offset"]]
        L += ["", "## LinkPlanPhase and OffsetTypeFlag", ""]
        L += [f"- {', '.join(k)}: {v}" for k, v in p["phase_and_offset_type_flag"]]
        L += ["", "## Non-zero offsets by OffsetTypeFlag", ""]
        L += [f"- {k}: min {v['min']}, max {v['max']}, most frequent {v['top']}" for k, v in
              p["offset_values_by_offset_type_flag"].items()]
        L += ["", "## Sequences at changes (fields whose meaning is open)", ""]
        for k, xs in p["sequences_at_changes"].items():
            L.append(f"- {k}: " + "; ".join(f"{x['subsystem']} {x['time'][11:]} {x['from']}->{x['to']}"
                                             + (f" (counter {x['counter']}, vote {x['vote']})" if "counter" in x else "")
                                             for x in xs))
    return "\n".join(L) + "\n"


def save(p: dict, out: str | None) -> Path:
    path = Path(out or f"scats_profile_{p['kind']}_{p['day']}.md")
    if path.suffix == ".json":
        path.write_text(json.dumps(p, indent=1, default=str), encoding="utf-8")
    else:
        path.write_text(markdown(p), encoding="utf-8")
        path.with_suffix(".json").write_text(json.dumps(p, indent=1, default=str), encoding="utf-8")
    return path
