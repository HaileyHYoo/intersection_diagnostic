"""SCATS files exported once a minute: subsystem_status and strategic_monitor (7 Dec 2026).

Where they are is set by the production team, never in code:

    SCATS_SUBSYSTEM_STATUS_DIR    the folder that holds the day folders of subsystem_status
    SCATS_STRATEGIC_MONITOR_DIR   the folder that holds the day folders of strategic_monitor
    SCATS_INDEX_DIR               where the condensed index is written (default: "scats_index" next to DIAGNOSTICS_DB)

or rules.json "scats_files" (the environment wins). A day folder is named by "day_folder" ({date} = YYYY-MM-DD; ""
for files directly in the folder) and holds one file per minute named by "file_name" (a strptime format, local
time). Locally both kinds sit in C:\\ints_diagnostics\\subsystem_status_2026-11-26 and ...\\strategic-monitor_2026-11-26.

Nothing here is required: when a folder, a day or a minute is missing the caller gets no records and the report is
written as before ("not available for this period").

A day of subsystem_status is about 1,440 files of 10 MB (about 3,900 subsystems, each reporting every 0.7 min), so
the files are condensed once into a small SQLite index per day: for each subsystem, one row per run of records with
the same control state (cycle, plans, offset, marriage, flags, operator-applied values). A run keeps the count of its
records and the records whose votes differ from the state in force. The index is built for the minutes a report
needs (build_index_on_read) or for whole days in advance (main.py scats-index, e.g. nightly).
"""
from __future__ import annotations

import gzip
import json
import os
import re
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from . import scats_s3

KINDS = ("subsystem_status", "strategic_monitor")
DEFAULTS = {
    "subsystem_status_dir": "",
    "strategic_monitor_dir": "",
    "index_dir": "",
    "day_folder": {"subsystem_status": "subsystem_status_{date}", "strategic_monitor": "strategic-monitor_{date}"},
    "file_name": "%Y-%m-%d_%H-%M-%S.json",
    "timestamp_zone": "Australia/Melbourne",
    "build_index_on_read": True,
    "minutes_before": 16,          # a state is valid until the next report, at most 15 min: read the files before
    "minutes_after": 2,            # records are stamped up to a minute before the file's name
    "state_valid_minutes": 15,
}
ENV = {"subsystem_status": "SCATS_SUBSYSTEM_STATUS_DIR", "strategic_monitor": "SCATS_STRATEGIC_MONITOR_DIR"}
INDEX_VERSION = 2          # 2 (8 Dec 2026): the nominal cycle is a range per run, not part of the state

# the control state of a subsystem record: (column, path in the record, kind)
STATE = (
    ("cl_fixed", ("CycleLengthData", "FixedTimeFlag"), int),
    ("cl_lock", ("CycleLengthData", "LockFlag"), int),
    ("cl_trim", ("CycleLengthData", "TrimFlag"), int),
    ("ss_plan", ("SubsystemPlanData", "ActiveSubsystemPlanNo"), int),
    ("ss_fixed", ("SubsystemPlanData", "FixedTimeFlag"), int),
    ("ss_lock", ("SubsystemPlanData", "LockFlag"), int),
    ("ss_trim", ("SubsystemPlanData", "TrimFlag"), int),
    ("link_plan", ("LinkPlanData", "ActiveLinkPlan"), int),
    ("lp_fixed", ("LinkPlanData", "FixedTimeFlag"), int),
    ("lp_lock", ("LinkPlanData", "LockFlag"), int),
    ("lp_trim", ("LinkPlanData", "TrimFlag"), int),
    ("off_lock", ("OffsetData", "LockFlag"), int),
    ("off_trim", ("OffsetData", "TrimFlag"), int),
    ("off_type", ("OffsetData", "OffsetType"), int),
    ("offset", ("LinkPlanOffset",), int),
    ("phase", ("LinkPlanPhase", "Phase"), str),
    ("phase_flag", ("LinkPlanPhase", "OffsetTypeFlag"), int),
    ("link_site", ("LinkPlanSite",), int),
    ("married", ("MarriageStatus", "MarriageDivorceStatus"), int),
    ("md_lock", ("MarriageStatus", "LockFlag"), int),
    ("md_trim", ("MarriageStatus", "TrimFlag"), int),
    ("fallback", ("FallbackTime",), "flag"),
    ("ua_cl", ("UserAppliedCycleLength",), int),
    ("ua_cl_dur", ("CycleLengthDuration",), int),
    ("ua_ss", ("UserAppliedSubsystemPlan",), int),
    ("ua_ss_dur", ("SubsystemPlanDuration",), int),
    ("ua_lp", ("UserAppliedLinkPlan",), int),
    ("ua_lp_dur", ("LinkPlanDuration",), int),
    ("ua_off", ("UserAppliedLinkPlanOffset",), int),
    ("ua_off_dur", ("LinkPlanOffsetDuration",), int),
    ("ua_md", ("UserAppliedMarriageDivorce",), int),
    ("ua_md_dur", ("MarriageDivorceDuration",), int),
    ("ua_ft", ("UserAppliedFixedTimePlan",), int),
    ("ua_ft_dur", ("FixedTimePlanDuration",), int),
)
STATE_COLS = tuple(c for c, _, _ in STATE)
# NominalCycleLength moves every one or two minutes in some subsystems (CA2-20, 26 Nov 2026: 75-100 s within 30 min),
# so it is kept as the range of each run, not as part of the state
COUNT_COLS = ("lp_vote_other", "ss_vote_other", "md_vote_other", "fallback_max", "critical", "nominal_min",
              "nominal_max")


# ------------------------------------------------------------------ configuration
def config(rules: dict | None = None) -> dict:
    c = {**DEFAULTS, **((rules or {}).get("scats_files") or {})}
    c["day_folder"] = {**DEFAULTS["day_folder"], **(c.get("day_folder") or {})}
    for kind, var in ENV.items():
        if os.environ.get(var):
            c[f"{kind}_dir"] = os.environ[var]
    c["index_dir"] = (os.environ.get("SCATS_INDEX_DIR") or c.get("index_dir")
                      or str(Path(os.environ.get("DIAGNOSTICS_DB", "diagnostics.sqlite3")).resolve().parent / "scats_index"))
    return c


def root(cfg: dict, kind: str) -> Path | None:
    p = cfg.get(f"{kind}_dir")
    return Path(p) if p and Path(p).is_dir() else None


KEYWORD = {"subsystem_status": "subsystem", "strategic_monitor": "strategic"}
STAMP = re.compile(r"(\d{4})-(\d{2})-(\d{2})[_T ](\d{2})[-_:.]?(\d{2})[-_:.]?(\d{2})")


def roots(cfg: dict, kind: str) -> list[Path]:
    """Where day folders are looked for: the cache of files downloaded from the store (scats_s3.py) first, then the
    local folder (the fallback)."""
    out = []
    if scats_s3.enabled(cfg, kind) and scats_s3.config(cfg).get("keep_files"):
        c = scats_s3.cache_root(cfg, kind)
        c.mkdir(parents=True, exist_ok=True)
        out.append(c)
    base = root(cfg, kind)
    if base is not None:
        out.append(base)
    return out


def day_dir(cfg: dict, kind: str, day: date) -> Path | None:
    """The day folder: the configured name, else a folder under the root whose name holds the date and the kind
    ("subsystem" / "strategic", any case; seen: folders unpacked inside a folder of the same name). The store's
    cache is looked at first, then the local folder."""
    for base in roots(cfg, kind):
        name = cfg["day_folder"].get(kind, "")
        if base != root(cfg, kind):
            name = scats_s3.CACHE_FOLDER[kind]
        if not name:
            return base
        p = base / name.format(date=day.isoformat())
        if p.is_dir() and any(p.iterdir()):
            return p
        key = KEYWORD[kind]
        for q in sorted(base.iterdir()):
            if q.is_dir() and day.isoformat() in q.name and key in q.name.lower().replace("-", "_"):
                return q
    return None


def _stamp(name: str, fmt: str) -> datetime | None:
    try:
        return datetime.strptime(name, fmt)
    except ValueError:
        m = STAMP.search(name)
        try:
            return datetime(*map(int, m.groups())) if m else None
        except ValueError:
            return None


def _json_files(folder: Path, depth: int = 2):
    for p in folder.iterdir():
        if p.is_dir() and depth > 0:
            yield from _json_files(p, depth - 1)
        elif p.is_file() and (p.name.lower().endswith(".json") or p.name.lower().endswith(".json.gz")):
            yield p


def files_of_day(cfg: dict, kind: str, day: date) -> list[tuple[datetime, Path]]:
    """[(local time from the name, path)] of one day, in time order; [] when the day is missing. A name that does not
    match file_name is read by the date and time in it (YYYY-MM-DD_HH-MM-SS); a folder inside the day folder is read
    too (one level deeper)."""
    folder = day_dir(cfg, kind, day)
    if folder is None:
        return []
    out = []
    for p in _json_files(folder):
        t = _stamp(p.name, cfg["file_name"])
        if t is not None and (t.date() == day or not cfg["day_folder"].get(kind)):
            out.append((t, p))
    return sorted(out)


def check(cfg: dict, kind: str, day: date) -> dict:
    """What the code finds for one day: to see why a report says "no files" (main.py scats-files)."""
    base = cfg.get(f"{kind}_dir") or ""
    out = {"kind": kind, "root": base, "root_exists": bool(base) and Path(base).is_dir(), "day_folder": None,
           "files": 0, "first": None, "last": None, "unread_names": [], "folders_under_root": []}
    if scats_s3.enabled(cfg, kind):
        c = scats_s3.config(cfg)
        out["store"] = f"s3://{c['bucket']}/{c['prefix'][kind]} ({c['endpoint_url']})"
        out["cache"] = str(scats_s3.cache_root(cfg, kind))
        try:
            keys = scats_s3.day_keys(c, kind, day, lambda name: _stamp(name, cfg["file_name"]))
            out["store_files"] = len(keys)
            out["store_first"] = keys[0][1] if keys else None
            out["store_last"] = keys[-1][1] if keys else None
        except Exception as exc:  # noqa: BLE001
            out["store_error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
    if out["root_exists"]:
        out["folders_under_root"] = sorted(q.name for q in Path(base).iterdir() if q.is_dir())[:20]
    folder = day_dir(cfg, kind, day)
    if folder is None:
        return out
    files = files_of_day(cfg, kind, day)
    out.update(day_folder=str(folder), files=len(files), first=files[0][1].name if files else None,
               last=files[-1][1].name if files else None)
    read = {p for _, p in files}
    out["unread_names"] = [q.name for q in list(folder.iterdir())[:200] if q.is_file() and q not in read][:10]
    return out


LAST_FETCH: dict = {}       # kind -> the last scats_s3.fetch result (for messages)


def files_between(cfg: dict, kind: str, start_local: datetime, end_local: datetime) -> list[tuple[datetime, Path]]:
    """The files named between two naive local times (the day folders of both ends). With the store configured, the
    missing minutes are downloaded into the cache first."""
    if scats_s3.enabled(cfg, kind):
        stamp = lambda name: _stamp(name, cfg["file_name"])          # noqa: E731
        if not scats_s3.config(cfg).get("keep_files"):
            remote, LAST_FETCH[kind] = scats_s3.listed(cfg, kind, start_local, end_local, stamp)
            if remote:                                                # read into memory when indexed
                return remote
            if LAST_FETCH[kind]["error"]:                             # store unreachable: what is indexed still counts
                done = _indexed(cfg, kind, start_local, end_local)
                if done:
                    return done
        else:
            LAST_FETCH[kind] = scats_s3.fetch(cfg, kind, start_local, end_local, stamp)
    days = {start_local.date() + timedelta(days=i) for i in range((end_local.date() - start_local.date()).days + 1)}
    out = []
    for d in sorted(days):
        out += [(t, p) for t, p in files_of_day(cfg, kind, d) if start_local <= t <= end_local]
    return out


class _Indexed:
    """A file already condensed into the index (its name is all that is needed; it is never read again)."""
    remote = False

    def __init__(self, name: str):
        self.name = name


def _indexed(cfg: dict, kind: str, start_local: datetime, end_local: datetime) -> list:
    """[(local time, _Indexed)] of the files named in the window that the day indexes already hold."""
    out, d = [], start_local.date()
    while d <= end_local.date():
        path = index_file(cfg, d) if kind == "subsystem_status" else sm_index_file(cfg, d)
        if path.exists():
            con = sqlite3.connect(path)
            try:
                for (name,) in con.execute("SELECT name FROM files"):
                    t = _stamp(name, cfg["file_name"])
                    if t is not None and start_local <= t <= end_local:
                        out.append((t, _Indexed(name)))
            finally:
                con.close()
        d += timedelta(days=1)
    return sorted(out, key=lambda x: x[0])


def unavailable(name: str, reason: str | None) -> str:
    """The report's line when a SCATS source has nothing for the period (a region that sends no records, a gap in the
    store, missing credentials): short, without the technical error (kept in the details), and saying that the
    diagnosis stands on the other data (18 Dec 2026)."""
    short = re.sub(r"\s*\(store: .*", "", str(reason or "")).strip() or "no records"
    return f"{name}: not available for this period ({short}); the diagnosis is made from the other data."


def available(cfg: dict, kind: str) -> bool:
    return scats_s3.enabled(cfg, kind) or root(cfg, kind) is not None


# ------------------------------------------------------------------ records
def load(path) -> list:
    if getattr(path, "remote", False):                                # a file of the store, read into memory
        raw = path.read_bytes()
        data = json.loads(gzip.decompress(raw) if path.name.lower().endswith(".gz") else raw)
    else:
        opener = gzip.open if path.name.lower().endswith(".gz") else open
        with opener(path, "rb") as f:
            data = json.loads(f.read())
    return data if isinstance(data, list) else list(data.values()) if isinstance(data, dict) else []


def _get(rec: dict, path: tuple, kind):
    v = rec
    for k in path:
        if not isinstance(v, dict):
            return None
        v = v.get(k)
    if kind is str:
        return "" if v is None else str(v)
    if kind == "flag":
        try:
            return int(bool(int(v or 0)))
        except (TypeError, ValueError):
            return 0
    try:
        return int(float(v)) if v not in (None, "") else 0
    except (TypeError, ValueError):
        return 0


def epoch(stamp: str, zone: ZoneInfo) -> int | None:
    try:
        t = datetime.fromisoformat(str(stamp))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=zone)
    return int(t.timestamp())


def state_of(rec: dict) -> tuple:
    return tuple(_get(rec, path, kind) for _, path, kind in STATE)


# ------------------------------------------------------------------ the condensed index of subsystem_status
def index_file(cfg: dict, day: date) -> Path:
    return Path(cfg["index_dir"]) / f"subsystem_status_{day.isoformat()}.v{INDEX_VERSION}.sqlite"


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=60)
    cols = ", ".join(f"{c} {'TEXT' if c == 'phase' else 'INTEGER'}" for c in STATE_COLS)
    con.executescript(
        "CREATE TABLE IF NOT EXISTS files (name TEXT PRIMARY KEY, records INTEGER, error TEXT);"
        f"CREATE TABLE IF NOT EXISTS seg (region INTEGER, subsystem INTEGER, start INTEGER, last INTEGER, n INTEGER, "
        f"{cols}, {', '.join(c + ' INTEGER' for c in COUNT_COLS)});"
        "CREATE INDEX IF NOT EXISTS seg_key ON seg (region, subsystem, start);")
    return con


def _condense(paths: list[Path], zone: ZoneInfo) -> tuple[list[tuple], dict[str, tuple[int, str | None]]]:
    """Runs of equal state per subsystem over files in time order -> (seg rows, {file name: (records, error)})."""
    open_runs: dict[tuple, list] = {}
    rows, done = [], {}
    a = STATE_COLS.index

    def close(key):
        r = open_runs.pop(key)
        rows.append((key[0], key[1], r[0], r[1], r[2], *r[3], *r[4]))

    for p in scats_s3.ahead(paths):
        try:
            recs = load(p)
        except Exception as exc:  # noqa: BLE001 - a broken file is recorded and skipped
            done[p.name] = (0, f"{type(exc).__name__}: {str(exc)[:120]}")
            continue
        recs = [r for r in recs if isinstance(r, dict) and "SubsystemNo" in r]
        stamped = sorted(((epoch(r.get("Timestamp"), zone), r) for r in recs), key=lambda x: x[0] or 0)
        for t, r in stamped:
            if t is None:
                continue
            key = (_get(r, ("RegionNo",), int), _get(r, ("SubsystemNo",), int))
            st = state_of(r)
            run = open_runs.get(key)
            if run is not None and t <= run[1]:
                continue                                           # the same record in two files, or older
            if run is not None and run[3] != st:
                close(key)
                run = None
            if run is None:
                run = open_runs[key] = [t, t, 0, st, [0, 0, 0, 0, 0, None, None]]
            run[1], run[2] = t, run[2] + 1
            c = run[4]
            lp, ss = _get(r, ("VotedLinkPlan",), int), _get(r, ("VotedSubsystemPlan",), int)
            c[0] += int(lp not in (0, st[a("link_plan")]))
            c[1] += int(ss not in (0, st[a("ss_plan")]))
            c[2] += int(_get(r, ("MarriageStatus", "MarriageDivorceVote"), int) != st[a("married")])
            c[3] = max(c[3], _get(r, ("FallbackTime",), int))
            c[4] = _get(r, ("CriticalSite",), int) or c[4]
            nom = _get(r, ("CycleLengthData", "NominalCycleLength"), int)
            c[5] = nom if c[5] is None else min(c[5], nom)
            c[6] = nom if c[6] is None else max(c[6], nom)
        done[p.name] = (len(recs), None)
    for key in list(open_runs):
        close(key)
    return rows, done


def build(cfg: dict, day: date, files: list[tuple[datetime, Path]] | None = None, progress=None) -> dict:
    """Index the files of one day that are not indexed yet (all of the day's files unless files are given)."""
    files = files_of_day(cfg, "subsystem_status", day) if files is None else files
    if not files:
        return {"day": day.isoformat(), "files": 0, "indexed": 0}
    zone = ZoneInfo(cfg["timestamp_zone"])
    con = _connect(index_file(cfg, day))
    try:
        have = {r[0] for r in con.execute("SELECT name FROM files")}
        todo = [p for _, p in files if p.name not in have]
        step = 60                                                   # an hour of files per transaction
        for i in range(0, len(todo), step):
            rows, done = _condense(todo[i:i + step], zone)
            with con:
                con.executemany(f"INSERT INTO seg VALUES ({', '.join('?' * (5 + len(STATE_COLS) + len(COUNT_COLS)))})", rows)
                con.executemany("INSERT OR REPLACE INTO files VALUES (?, ?, ?)",
                                [(k, v[0], v[1]) for k, v in done.items()])
            if progress:
                progress(min(i + step, len(todo)), len(todo))
        return {"day": day.isoformat(), "files": len(files), "indexed": len(todo)}
    finally:
        con.close()


def segments(cfg: dict, region: int, subsystem: int, start_utc: datetime, end_utc: datetime,
             build_missing: bool | None = None) -> dict:
    """The state runs of one subsystem around a period: {"files": n found, "missing": n not indexed, "rows": [...]}
    with rows in time order (start, last as epoch seconds). Reads the files before the period too: the state at the
    start is the last one reported before it."""
    zone = ZoneInfo(cfg["timestamp_zone"])
    a = start_utc.astimezone(zone).replace(tzinfo=None) - timedelta(minutes=cfg["minutes_before"])
    b = end_utc.astimezone(zone).replace(tzinfo=None) + timedelta(minutes=cfg["minutes_after"])
    files = files_between(cfg, "subsystem_status", a, b)
    out = {"files": len(files), "missing": 0, "rows": []}
    if not files:
        return out
    build_missing = cfg["build_index_on_read"] if build_missing is None else build_missing
    by_day: dict[date, list] = {}
    for t, p in files:
        by_day.setdefault(t.date(), []).append((t, p))
    lo, hi = int(a.replace(tzinfo=zone).timestamp()), int(b.replace(tzinfo=zone).timestamp())
    cols = ("start", "last", "n", *STATE_COLS, *COUNT_COLS)
    seen = set()
    for day, fs in sorted(by_day.items()):
        if build_missing:
            build(cfg, day, fs)
        path = index_file(cfg, day)
        if not path.exists():
            out["missing"] += len(fs)
            continue
        con = _connect(path)
        try:
            have = {r[0] for r in con.execute("SELECT name FROM files")}
            out["missing"] += sum(p.name not in have for _, p in fs)
            for r in con.execute(f"SELECT {', '.join(cols)} FROM seg WHERE region = ? AND subsystem = ? AND last >= ? "
                                 "AND start <= ? ORDER BY start", (region, subsystem, lo, hi)):
                if r[:2] not in seen:
                    seen.add(r[:2])
                    out["rows"].append(dict(zip(cols, r)))
        finally:
            con.close()
    out["rows"].sort(key=lambda r: r["start"])
    return out


if __name__ == "__main__":         # production: python -m <package>.scats_files --date 2026-11-26 [--to 2026-11-30]
    import argparse
    from .settings import load_rules
    ap = argparse.ArgumentParser(description="Build the condensed subsystem_status and strategic_monitor indexes of whole days.")
    ap.add_argument("--date", required=True)
    ap.add_argument("--to", default=None)
    a = ap.parse_args()
    cfg = config(load_rules())
    d, last = date.fromisoformat(a.date), date.fromisoformat(a.to or a.date)
    while d <= last:
        if available(cfg, "subsystem_status"):
            print(build(cfg, d), "->", index_file(cfg, d))
        if available(cfg, "strategic_monitor"):
            print(sm_build(cfg, d), "->", sm_index_file(cfg, d))
        d += timedelta(days=1)


# ------------------------------------------------------------------ the condensed index of strategic_monitor (14 Dec 2026)
# A file lists, per subsystem, a Header, its SA and LK records, a SplitPlan and an End. Headers are stamped to the minute
# and reach the files up to about 14 minutes late, so a quarter-hour is read from the files up to 15 minutes after it.
# Each built chunk of files adds per-quarter-hour totals (headers, per SA, per split plan); totals of the same
# quarter-hour from two chunks add up (a subsystem's minute is in one file only).
SM_VERSION = 1
LATE_MINUTES = 15


def sm_index_file(cfg: dict, day: date) -> Path:
    return Path(cfg["index_dir"]) / f"strategic_monitor_{day.isoformat()}.v{SM_VERSION}.sqlite"


def _sm_connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=60)
    con.executescript(
        "CREATE TABLE IF NOT EXISTS files (name TEXT PRIMARY KEY, records INTEGER, error TEXT);"
        "CREATE TABLE IF NOT EXISTS hdr (region TEXT, subsystem INTEGER, q INTEGER, n INTEGER, ds_sum INTEGER, "
        "ds_max INTEGER, cycle_sum INTEGER, married INTEGER, crl TEXT);"
        "CREATE TABLE IF NOT EXISTS sa (region TEXT, subsystem INTEGER, q INTEGER, site INTEGER, sa INTEGER, n INTEGER, "
        "ds_max INTEGER, ds100 INTEGER, ds_sum INTEGER, pt_sum INTEGER, pt_n INTEGER, phases TEXT, contributes TEXT);"
        "CREATE TABLE IF NOT EXISTS split (region TEXT, subsystem INTEGER, q INTEGER, plan TEXT, n INTEGER);"
        "CREATE INDEX IF NOT EXISTS hdr_key ON hdr (region, subsystem, q);"
        "CREATE INDEX IF NOT EXISTS sa_key ON sa (region, subsystem, q);"
        "CREATE INDEX IF NOT EXISTS sa_site ON sa (site, q);"
        "CREATE INDEX IF NOT EXISTS split_key ON split (region, subsystem, q);")
    return con


def split_percent(t: list) -> list[int] | None:
    """SplitPlan.TimeForPhases as phase shares in percent: the first value carries a flag (128) and the first phase's
    share (profile of 26 Nov 2026: 90% of split plans sum to 98-104)."""
    if not t or len(t) < 2:
        return None
    vals = [int(t[0]) & 127] + [int(x) for x in t[1:]]
    return vals if 95 <= sum(vals) <= 105 else None


def _sm_condense(paths: list[Path], zone: ZoneInfo):
    from collections import Counter, defaultdict
    hdr = defaultdict(lambda: {"n": 0, "ds_sum": 0, "ds_max": 0, "cycle_sum": 0, "married": 0, "crl": Counter()})
    sa = defaultdict(lambda: {"n": 0, "ds_max": 0, "ds100": 0, "ds_sum": 0, "pt_sum": 0, "pt_n": 0, "phases": set(),
                              "contributes": Counter()})
    split = Counter()
    seen, done = set(), {}

    def flush(block):
        h = block["h"]
        try:
            t = datetime.fromisoformat(str(h["DateTime"])).replace(tzinfo=zone)
        except (KeyError, ValueError):
            return
        region, sub = str(h.get("Region")), _get(h, ("SubSystem",), int)
        if (region, sub, t) in seen:
            return
        seen.add((region, sub, t))
        q = int(t.timestamp()) // 900 * 900
        e = hdr[(region, sub, q)]
        ds = _get(h, ("DS",), int)
        e["n"] += 1
        e["ds_sum"] += ds
        e["ds_max"] = max(e["ds_max"], ds)
        e["cycle_sum"] += _get(h, ("ActualCycleTime",), int)
        e["married"] += _get(h, ("Married",), int)
        if _get(h, ("SACrlCycleTime",), int):
            e["crl"][_get(h, ("SACrlCycleTime",), int)] += 1
        for r in block["sa"]:
            k = (region, sub, q, _get(r, ("SiteNo",), int), _get(r, ("SALKNo",), int))
            s = sa[k]
            lanes = [(_get(l, ("DS",), int)) for l in r.get("LaneData") or [] if isinstance(l, dict)]
            top = max(lanes) if lanes else 0
            s["n"] += 1
            s["ds_max"] = max(s["ds_max"], top)
            s["ds100"] += int(top >= 100)
            s["ds_sum"] += top
            pt = _get(r, ("PhaseTime",), int)
            if pt:
                s["pt_sum"] += pt
                s["pt_n"] += 1
            s["phases"].update(str(p) for p in r.get("Phases") or [])
            s["contributes"][str(r.get("SAContributes") or "")] += 1
        for r in block["sp"]:
            pc = split_percent(r.get("TimeForPhases") or [])
            if pc:
                split[(region, sub, q, json.dumps(pc))] += 1

    for p in scats_s3.ahead(paths):
        try:
            recs = load(p)
        except Exception as exc:  # noqa: BLE001
            done[p.name] = (0, f"{type(exc).__name__}: {str(exc)[:120]}")
            continue
        block = None
        for r in recs:
            if not isinstance(r, dict):
                continue
            typ = r.get("Type")
            if typ == "Header":
                if block:
                    flush(block)
                block = {"h": r, "sa": [], "sp": []}
            elif block is not None and typ == "SALK" and r.get("SubType") == "SA":
                block["sa"].append(r)
            elif block is not None and typ == "SplitPlan":
                block["sp"].append(r)
            elif block is not None and typ == "End":
                flush(block)
                block = None
        if block:
            flush(block)
        done[p.name] = (len(recs), None)
    rows_h = [(k[0], k[1], k[2], v["n"], v["ds_sum"], v["ds_max"], v["cycle_sum"], v["married"], json.dumps(v["crl"]))
              for k, v in hdr.items()]
    rows_s = [(*k, v["n"], v["ds_max"], v["ds100"], v["ds_sum"], v["pt_sum"], v["pt_n"], ",".join(sorted(v["phases"])),
               json.dumps(v["contributes"])) for k, v in sa.items()]
    rows_p = [(*k, n) for k, n in split.items()]
    return rows_h, rows_s, rows_p, done


def sm_build(cfg: dict, day: date, files: list[tuple[datetime, Path]] | None = None, progress=None) -> dict:
    """Index the strategic_monitor files of one day folder that are not indexed yet."""
    files = files_of_day(cfg, "strategic_monitor", day) if files is None else files
    if not files:
        return {"day": day.isoformat(), "files": 0, "indexed": 0}
    zone = ZoneInfo(cfg["timestamp_zone"])
    con = _sm_connect(sm_index_file(cfg, day))
    try:
        have = {r[0] for r in con.execute("SELECT name FROM files")}
        todo = [p for _, p in files if p.name not in have]
        step = 30
        for i in range(0, len(todo), step):
            h, s, sp, done = _sm_condense(todo[i:i + step], zone)
            with con:
                con.executemany("INSERT INTO hdr VALUES (?,?,?,?,?,?,?,?,?)", h)
                con.executemany("INSERT INTO sa VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", s)
                con.executemany("INSERT INTO split VALUES (?,?,?,?,?)", sp)
                con.executemany("INSERT OR REPLACE INTO files VALUES (?, ?, ?)", [(k, v[0], v[1]) for k, v in done.items()])
            if progress:
                progress(min(i + step, len(todo)), len(todo))
        return {"day": day.isoformat(), "files": len(files), "indexed": len(todo)}
    finally:
        con.close()


def sm_has_region(cfg: dict, region: str, day: date) -> bool | None:
    """Whether the day's strategic_monitor index holds any header of the region (None without an index). Some regions
    send no strategic_monitor records at all (SK2 and FT4 on 26 Nov 2026)."""
    path = sm_index_file(cfg, day)
    if not path.exists():
        return None
    con = sqlite3.connect(path)
    try:
        return con.execute("SELECT 1 FROM hdr WHERE region = ? LIMIT 1", (region,)).fetchone() is not None
    finally:
        con.close()


def sm_quarters(cfg: dict, region: str, subsystem: int, start_utc: datetime, end_utc: datetime,
                build_missing: bool | None = None) -> dict:
    """{"files", "missing", "hdr": [...], "sa": [...], "split": [...]} of one subsystem for the quarter-hours of a
    period (the files from the period's start to LATE_MINUTES after its end)."""
    zone = ZoneInfo(cfg["timestamp_zone"])
    a = start_utc.astimezone(zone).replace(tzinfo=None)
    b = end_utc.astimezone(zone).replace(tzinfo=None) + timedelta(minutes=LATE_MINUTES)
    files = files_between(cfg, "strategic_monitor", a, b)
    out = {"files": len(files), "missing": 0, "hdr": [], "sa": [], "split": []}
    if not files:
        return out
    build_missing = cfg["build_index_on_read"] if build_missing is None else build_missing
    by_day: dict[date, list] = {}
    for t, p in files:
        by_day.setdefault(t.date(), []).append((t, p))
    lo, hi = int(start_utc.timestamp()), int(end_utc.timestamp())
    for day, fs in sorted(by_day.items()):
        if build_missing:
            sm_build(cfg, day, fs)
        path = sm_index_file(cfg, day)
        if not path.exists():
            out["missing"] += len(fs)
            continue
        con = _sm_connect(path)
        try:
            have = {r[0] for r in con.execute("SELECT name FROM files")}
            out["missing"] += sum(p.name not in have for _, p in fs)
            key = (region, subsystem, lo, hi)
            cols = ("q", "n", "ds_sum", "ds_max", "cycle_sum", "married", "crl")
            out["hdr"] += [dict(zip(cols, r)) for r in con.execute(
                f"SELECT {', '.join(cols)} FROM hdr WHERE region=? AND subsystem=? AND q>=? AND q<?", key)]
            cols = ("q", "site", "sa", "n", "ds_max", "ds100", "ds_sum", "pt_sum", "pt_n", "phases", "contributes")
            out["sa"] += [dict(zip(cols, r)) for r in con.execute(
                f"SELECT {', '.join(cols)} FROM sa WHERE region=? AND subsystem=? AND q>=? AND q<?", key)]
            out["split"] += [{"q": r[0], "plan": json.loads(r[1]), "n": r[2]} for r in con.execute(
                "SELECT q, plan, n FROM split WHERE region=? AND subsystem=? AND q>=? AND q<?", key)]
        finally:
            con.close()
    return out
