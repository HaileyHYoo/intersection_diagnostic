"""SCATS minute files read from the SCATS store on AWS S3 (16 Dec 2026).

The subsystem_status and strategic_monitor files are kept in the S3 bucket scats-recent-signal (AWS, ap-southeast-2):

    s3://scats-recent-signal/subsystem-status/2025-09-05 12-20-42.json      one file per report, flat (no day folders)
    s3://scats-recent-signal/strategic-monitor/...                          the same layout

File names are local (Melbourne) time; the files start on 22 Aug 2025. The minutes a report needs are listed by the
day's name prefix ("subsystem-status/2026-12-08"), read into memory a few at a time and condensed into the SQLite
index; nothing else is written and an indexed minute is not read again (keep_files true keeps the files in a local
cache folder instead). With the store unreachable, the minutes already indexed still count. The local folders (SCATS_SUBSYSTEM_STATUS_DIR, ...) stay the
fallback when the store cannot be reached (no or expired credentials).

Credentials: SCATS_S3_ACCESS_KEY_ID / SCATS_S3_SECRET_ACCESS_KEY (/ SCATS_S3_SESSION_TOKEN) when set (in the host the
usual AWS_* keys belong to the chatbot's operational-sheet store), else AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY (and
AWS_SESSION_TOKEN for temporary keys) from .env or the usual AWS chain. Configuration (the environment wins over rules.json "scats_files"."s3"):

    SCATS_S3_BUCKET                      default scats-recent-signal
    SCATS_S3_ENDPOINT_URL                default AWS S3 ("aws"); a URL for another S3-compatible store
    SCATS_S3_REGION                      default ap-southeast-2
    SCATS_S3_SUBSYSTEM_STATUS_PREFIX     default subsystem-status ("off" switches the store off for this kind)
    SCATS_S3_STRATEGIC_MONITOR_PREFIX    default strategic-monitor
    SCATS_CACHE_DIR                      where downloaded files are kept (default: scats_cache next to the index)

day_folder "" (the default) is the flat layout; "{date}" reads day folders under the prefix instead.
main.py scats-s3 --tree / --find / --end looks at the bucket and downloads periods.
"""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

DEFAULTS = {
    "bucket": "scats-recent-signal",
    "endpoint_url": "aws",
    "region": "ap-southeast-2",
    "prefix": {"subsystem_status": "subsystem-status", "strategic_monitor": "strategic-monitor"},
    "day_folder": "",
    "cache_dir": "",
    "workers": 16,
    "keep_files": False,      # False: files are read into memory, indexed and dropped; True: kept in cache_dir
}
ENV_PREFIX = {"subsystem_status": "SCATS_S3_SUBSYSTEM_STATUS_PREFIX",
              "strategic_monitor": "SCATS_S3_STRATEGIC_MONITOR_PREFIX"}
CACHE_FOLDER = {"subsystem_status": "subsystem_status_{date}", "strategic_monitor": "strategic-monitor_{date}"}

_clients: dict = {}
DOWN_SECONDS = 600            # after a failed listing (no or wrong credentials, no network) the store is skipped
_down: dict = {}              # bucket -> (until monotonic time, error text)


def _skip(c: dict) -> str | None:
    import time
    until, err = _down.get(c["bucket"], (0.0, ""))
    return f"{err} (not retried for {DOWN_SECONDS // 60} min)" if time.monotonic() < until else None


def _mark_down(c: dict, err: str) -> None:
    import time
    _down[c["bucket"]] = (time.monotonic() + DOWN_SECONDS, err)
_day_keys: dict = {}          # (bucket, prefix, day) -> [(local time, key)], listed once per run


def _env(*names, default=""):
    for n in names:
        if os.environ.get(n):
            return os.environ[n]
    return default


def config(scats_cfg: dict) -> dict:
    """The store settings from scats_files' config (rules.json scats_files.s3) and the environment."""
    raw = (scats_cfg or {}).get("s3") or {}
    c = {**DEFAULTS, **raw, "prefix": {**DEFAULTS["prefix"], **(raw.get("prefix") or {})}}
    c["bucket"] = _env("SCATS_S3_BUCKET", default=c["bucket"])
    c["endpoint_url"] = _env("SCATS_S3_ENDPOINT_URL", default=c["endpoint_url"])
    if str(c["endpoint_url"] or "").strip().lower() in ("aws", "none", "-", ""):   # plain AWS S3
        c["endpoint_url"] = ""
    c["region"] = _env("SCATS_S3_REGION", default=c["region"])
    for kind, var in ENV_PREFIX.items():
        if os.environ.get(var):
            c["prefix"][kind] = os.environ[var]
        c["prefix"][kind] = (c["prefix"][kind] or "").strip("/")
        if c["prefix"][kind].lower() in ("off", "none", "-"):
            c["prefix"][kind] = ""
    c["cache_dir"] = (os.environ.get("SCATS_CACHE_DIR") or c.get("cache_dir")
                      or str(Path(scats_cfg.get("index_dir") or "scats_index").resolve().parent / "scats_cache"))
    return c


def enabled(scats_cfg: dict, kind: str) -> bool:
    c = config(scats_cfg)
    return bool(c["bucket"] and c["prefix"].get(kind))


def cache_root(scats_cfg: dict, kind: str) -> Path:
    return Path(config(scats_cfg)["cache_dir"]) / kind


def client(c: dict, s3=None):
    if s3 is not None:
        return s3
    key = (c["endpoint_url"], c["region"])
    if key not in _clients:
        import boto3                                                  # only needed when the store is used
        kw = {"region_name": c["region"] or None}
        if c["endpoint_url"]:
            kw["endpoint_url"] = c["endpoint_url"]
        # own keys for the SCATS store when set: in the host the usual AWS_* keys are the chatbot's, for another store
        if os.environ.get("SCATS_S3_ACCESS_KEY_ID"):
            kw.update(aws_access_key_id=os.environ["SCATS_S3_ACCESS_KEY_ID"],
                      aws_secret_access_key=os.environ.get("SCATS_S3_SECRET_ACCESS_KEY"),
                      aws_session_token=os.environ.get("SCATS_S3_SESSION_TOKEN") or None)
        _clients[key] = boto3.client("s3", **kw)
    return _clients[key]


def folders(c: dict, prefix: str = "", s3=None) -> tuple[list[str], list[str]]:
    """(sub-folders, first object keys) directly under a prefix: to find where the files are."""
    cl = client(c, s3)
    p = f"{prefix.strip('/')}/" if prefix.strip("/") else ""
    dirs, keys, token = [], [], None
    while True:
        kw = {"Bucket": c["bucket"], "Prefix": p, "Delimiter": "/"}
        if token:
            kw["ContinuationToken"] = token
        page = cl.list_objects_v2(**kw)
        dirs += [x["Prefix"] for x in page.get("CommonPrefixes", [])]
        keys += [x["Key"] for x in page.get("Contents", [])][:20 - len(keys)]
        if not page.get("IsTruncated") or len(dirs) > 2000:
            return dirs, keys
        token = page["NextContinuationToken"]


def _keys(cl, bucket: str, prefix: str) -> list[str]:
    out, token = [], None
    while True:
        kw = {"Bucket": bucket, "Prefix": prefix}
        if token:
            kw["ContinuationToken"] = token
        page = cl.list_objects_v2(**kw)
        out += [x["Key"] for x in page.get("Contents", [])]
        if not page.get("IsTruncated"):
            return out
        token = page["NextContinuationToken"]


def _is_file(key: str) -> bool:
    k = key.lower()
    return k.endswith(".json") or k.endswith(".json.gz")


def day_keys(c: dict, kind: str, day: date, stamp, s3=None) -> list[tuple[datetime, str]]:
    """[(local time from the name, key)] of one day of one kind in the store."""
    prefix = c["prefix"][kind]
    memo = (c["bucket"], prefix, day)
    if memo in _day_keys:
        return _day_keys[memo]
    cl = client(c, s3)
    iso = day.isoformat()
    if not c.get("day_folder"):                                       # flat: names start with the date
        keys = _keys(cl, c["bucket"], f"{prefix}/{iso}")
    else:
        keys = _keys(cl, c["bucket"], f"{prefix}/{c['day_folder'].format(date=iso)}/")
        if not keys:                                                  # a folder whose name holds the date
            dirs, _ = folders(c, prefix, s3)
            for d in dirs:
                name = d.rstrip("/").rsplit("/", 1)[-1]
                if iso in name or iso.replace("-", "") in name:
                    keys += _keys(cl, c["bucket"], d)
    out = []
    for k in keys:
        if _is_file(k):
            t = stamp(k.rsplit("/", 1)[-1])
            if t is not None and t.date() == day:
                out.append((t, k))
    _day_keys[memo] = sorted(out)
    return _day_keys[memo]


class RemoteFile:
    """A file in the store, read into memory when indexed (nothing is written to disk)."""
    remote = True

    def __init__(self, c: dict, key: str, s3=None):
        self.c, self.key, self.s3 = c, key, s3
        self.name = key.rsplit("/", 1)[-1]
        self._data: bytes | None = None

    def __repr__(self):
        return f"RemoteFile(s3://{self.c['bucket']}/{self.key})"

    def fetch(self) -> "RemoteFile":
        if self._data is None:
            self._data = client(self.c, self.s3).get_object(Bucket=self.c["bucket"], Key=self.key)["Body"].read()
        return self

    def read_bytes(self) -> bytes:
        data = self.fetch()._data
        self._data = None                                             # read once: the memory is freed at once
        return data


def ahead(items, workers: int = 16):
    """Yield items in order, reading the store's files a few at a time in parallel ahead of use (local paths are
    yielded as they are). At most `workers` files are held in memory."""
    items = list(items)
    if not any(getattr(x, "remote", False) for x in items):
        yield from items
        return
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futs = {}
        for i in range(min(workers, len(items))):
            if getattr(items[i], "remote", False):
                futs[i] = pool.submit(items[i].fetch)
        for i, x in enumerate(items):
            j = i + workers
            if j < len(items) and getattr(items[j], "remote", False):
                futs[j] = pool.submit(items[j].fetch)
            if i in futs:
                try:
                    futs.pop(i).result()
                except Exception:  # noqa: BLE001 - the error comes back when the file is read, and is recorded
                    pass
            yield x


def listed(scats_cfg: dict, kind: str, start_local: datetime, end_local: datetime, stamp, s3=None) -> tuple[list, dict]:
    """([(local time, RemoteFile)] named between two naive local times, {"found", "error"}) without downloading."""
    c = config(scats_cfg)
    out, info = [], {"found": 0, "error": None, "mode": "index only"}
    if _skip(c):
        info["error"] = _skip(c)
        return [], info
    try:
        d = start_local.date()
        while d <= end_local.date():
            out += [(t, RemoteFile(c, k, s3)) for t, k in day_keys(c, kind, d, stamp, s3) if start_local <= t <= end_local]
            d += timedelta(days=1)
    except Exception as exc:  # noqa: BLE001 - the store is optional: the local files are read instead
        info["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
        _mark_down(c, info["error"])
        return [], info
    info["found"] = len(out)
    return out, info


def fetch(scats_cfg: dict, kind: str, start_local: datetime, end_local: datetime, stamp, s3=None) -> dict:
    """Download the files named between two naive local times that are not in the cache yet.
    {"found": n in the store, "downloaded": n, "error": text or None}. Errors are returned, not raised: the local
    files (if any) are read as before."""
    c = config(scats_cfg)
    out = {"found": 0, "downloaded": 0, "error": None}
    try:
        cl = client(c, s3)
        todo = []
        d = start_local.date()
        while d <= end_local.date():
            folder = cache_root(scats_cfg, kind) / CACHE_FOLDER[kind].format(date=d.isoformat())
            for t, k in day_keys(c, kind, d, stamp, s3):
                if start_local <= t <= end_local:
                    out["found"] += 1
                    dest = folder / k.rsplit("/", 1)[-1]
                    if not dest.exists():
                        todo.append((k, dest))
            d += timedelta(days=1)

        def get(item):
            k, dest = item
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_name(dest.name + ".part")
            cl.download_file(c["bucket"], k, str(tmp))
            tmp.replace(dest)

        if todo:
            with ThreadPoolExecutor(max_workers=max(1, int(c["workers"]))) as pool:
                list(pool.map(get, todo))
        out["downloaded"] = len(todo)
    except Exception as exc:  # noqa: BLE001 - the store is optional: report and read what is local
        out["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
    return out


# ------------------------------------------------------------------ looking around the bucket
def level(c: dict, prefix: str, s3=None, max_dirs: int = 5000, max_files: int = 2000) -> dict:
    """Folders and files directly under a prefix, with file sizes and times."""
    cl = client(c, s3)
    p = f"{prefix.strip('/')}/" if prefix.strip("/") else ""
    out, token = {"prefix": p, "dirs": [], "files": [], "more_files": 0}, None
    while True:
        kw = {"Bucket": c["bucket"], "Prefix": p, "Delimiter": "/"}
        if token:
            kw["ContinuationToken"] = token
        page = cl.list_objects_v2(**kw)
        out["dirs"] += [x["Prefix"] for x in page.get("CommonPrefixes", [])]
        for x in page.get("Contents", []):
            if len(out["files"]) < max_files:
                out["files"].append((x["Key"], int(x.get("Size", 0)), str(x.get("LastModified", ""))[:19]))
            else:
                out["more_files"] += 1
        if not page.get("IsTruncated") or len(out["dirs"]) >= max_dirs:
            return out
        token = page["NextContinuationToken"]


def _mb(n: int) -> str:
    return f"{n / 1e6:.1f} MB" if n >= 1e5 else f"{n / 1e3:.1f} kB"


def tree(c: dict, prefix: str = "", depth: int = 3, show: int = 8, s3=None) -> tuple[list[str], list[tuple[str, int]]]:
    """A readable outline of the bucket under a prefix: per folder the number of sub-folders (first and last names,
    so date folders show their range), the files with sizes and times. Walks the first and the last sub-folders of a
    level only (date folders are alike). Returns (lines, one sample file per folder: (key, size))."""
    lines, samples = [], []

    def walk(p: str, d: int, indent: str):
        lv = level(c, p, s3)
        dirs, files = lv["dirs"], lv["files"]
        size = sum(s for _, s, _ in files)
        head = f"{indent}{lv['prefix'] or '/'}  {len(dirs)} folders, {len(files) + lv['more_files']} files"
        lines.append(head + (f" ({_mb(size)} listed)" if files else ""))
        for k, s, t in files[:show]:
            lines.append(f"{indent}    {k.rsplit('/', 1)[-1]}  {_mb(s)}  {t}")
        if len(files) > show:
            k, s, t = files[-1]
            lines.append(f"{indent}    ... {len(files) - show - 1 + lv['more_files']} more ... "
                         f"{k.rsplit('/', 1)[-1]}  {_mb(s)}  {t}")
        if files:
            small = min(files, key=lambda f: f[1])
            samples.append((small[0], small[1]))
        if dirs and d > 0:
            names = [x.rstrip("/").rsplit("/", 1)[-1] for x in dirs]
            if len(dirs) > show:
                lines.append(f"{indent}    folders: {', '.join(names[:3])} ... {', '.join(names[-3:])}")
            pick = dirs if len(dirs) <= show else [dirs[0], dirs[-1]]
            for x in pick:
                walk(x, d - 1, indent + "  ")
        elif dirs:
            names = [x.rstrip("/").rsplit("/", 1)[-1] for x in dirs]
            lines.append(f"{indent}    folders: {', '.join(names[:show])}" + (" ..." if len(names) > show else ""))

    walk(prefix, depth, "")
    return lines, samples


def buckets(c: dict, s3=None) -> list[str]:
    """The buckets these credentials can see at the endpoint (some stores refuse the call)."""
    return [b["Name"] for b in client(c, s3).list_buckets().get("Buckets", [])]


def _norm(text: str) -> str:
    return text.lower().replace("-", "_").replace(" ", "_")


def find(c: dict, words: list[str], prefix: str = "", depth: int = 4, wide: int = 20, max_levels: int = 400,
         s3=None, progress=None) -> dict:
    """Folders and files whose names hold any of the words (case, "-" and "_" ignored), walking the folders a few
    levels deep. A level with more than `wide` sub-folders (date folders) is matched by name in full but only its
    first two and last two are opened. {"folders": [...], "files": [(key, size, time)], "levels": n read,
    "errors": [...]}."""
    keys = [_norm(w) for w in words]
    hit = lambda name: any(k in _norm(name) for k in keys)            # noqa: E731
    out = {"folders": [], "files": [], "levels": 0, "errors": []}
    queue = [(prefix.strip("/"), 0)]
    while queue and out["levels"] < max_levels:
        p, d = queue.pop(0)
        try:
            lv = level(c, p, s3, max_files=200)
        except Exception as exc:  # noqa: BLE001 - a refused folder is noted, the walk goes on
            out["errors"].append(f"{p}: {type(exc).__name__}: {str(exc)[:120]}")
            continue
        out["levels"] += 1
        if progress:
            progress(out["levels"], p)
        for k, s, t in lv["files"]:
            if hit(k.rsplit("/", 1)[-1]):
                out["files"].append((k, s, t))
        for x in lv["dirs"]:
            if hit(x.rstrip("/").rsplit("/", 1)[-1]):
                out["folders"].append(x)
        if d < depth:
            pick = lv["dirs"] if len(lv["dirs"]) <= wide else lv["dirs"][:2] + lv["dirs"][-2:]
            queue += [(x.rstrip("/"), d + 1) for x in pick]
    return out


def whoami(c: dict) -> str:
    """Which credentials are in use (key id ending, session token or not) and, on AWS, the account they belong to."""
    import boto3
    cred = boto3.Session().get_credentials()
    if cred is None:
        return "no credentials found (AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY)"
    f = cred.get_frozen_credentials()
    text = f"key ...{f.access_key[-4:]} ({'with' if f.token else 'without'} a session token, from {cred.method})"
    if not c["endpoint_url"]:
        try:
            ident = boto3.client("sts", region_name=c["region"] or None).get_caller_identity()
            text += f"; AWS account {ident['Account']}, {ident['Arn'].rsplit('/', 1)[-1]}"
        except Exception as exc:  # noqa: BLE001
            text += f"; AWS identity check failed: {type(exc).__name__}: {str(exc)[:160]}"
    return text


AWS_VARS = ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_PROFILE", "AWS_DEFAULT_PROFILE")


def _tail(v: str | None, n: int = 4) -> str:
    return f"...{v[-n:]}" if v else "-"


def credential_report(env_file: Path) -> list[str]:
    """Where the AWS credentials come from, without showing them: for each variable whether the .env file has it,
    whether the running environment has it, and whether the two agree (python-dotenv does not override a variable
    already set in the shell). Key ids starting AKIA are long-term keys; ASIA are temporary keys that need
    AWS_SESSION_TOKEN."""
    try:
        from dotenv import dotenv_values
        file_vals = dotenv_values(env_file) if env_file.exists() else {}
    except ImportError:
        file_vals = {}
    lines = [f".env file: {env_file} ({'found' if env_file.exists() else 'NOT FOUND'})"]
    for v in AWS_VARS:
        f, e = file_vals.get(v), os.environ.get(v)
        if not f and not e:
            continue
        state = ("same" if f == e else "SHELL VALUE WINS over .env" if f and e else
                 "only in .env (not loaded?)" if f else "only in the shell, not in .env")
        show = (lambda x: f"{x[:4]}{_tail(x)}") if v == "AWS_ACCESS_KEY_ID" else (lambda x: f"set ({len(x)} chars)")
        lines.append(f"  {v}: .env {show(f) if f else '-'}; in use {show(e) if e else '-'}; {state}")
    key = os.environ.get("AWS_ACCESS_KEY_ID", "")
    if key.startswith("ASIA") and not os.environ.get("AWS_SESSION_TOKEN"):
        lines.append("  the key id starts ASIA (temporary) but no AWS_SESSION_TOKEN is in use: it will be refused")
    elif key.startswith("ASIA"):
        lines.append("  the key id starts ASIA (temporary AWS key) and a session token is in use: it expires in hours")
    elif key.startswith("AKIA"):
        lines.append("  the key id starts AKIA (long-term AWS key): no session token is needed")
    elif key:
        lines.append("  the key id is not an AWS-style id (AKIA/ASIA): it may be a key of another store (e.g. unimelb)")
    home = Path.home() / ".aws" / "credentials"
    if home.exists():
        lines.append(f"  {home} exists too (used only when the variables are not set)")
    return lines


def months_between(first: str = "2025-01", last: str | None = None) -> list[str]:
    y, m = map(int, first.split("-"))
    ly, lm = map(int, (last or datetime.now().strftime("%Y-%m")).split("-"))
    out = []
    while (y, m) <= (ly, lm):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def date_range(c: dict, prefix: str, months: list[str], s3=None) -> dict:
    """What dates a flat folder holds: per month the first file name and up to 1,000 files counted (one call per
    month), the last file of the folder, and the first names that do not start with a date (another naming)."""
    cl = client(c, s3)
    p = f"{prefix.strip('/')}/"
    out = {"prefix": p, "months": {}, "first": None, "last": None, "other_names": []}
    for mo in months:
        page = cl.list_objects_v2(Bucket=c["bucket"], Prefix=p + mo, MaxKeys=1000)
        keys = [x["Key"] for x in page.get("Contents", [])]
        if keys:
            out["months"][mo] = {"first": keys[0].rsplit("/", 1)[-1], "count": f"{len(keys)}+" if page.get(
                "IsTruncated") else str(len(keys))}
    page = cl.list_objects_v2(Bucket=c["bucket"], Prefix=p, MaxKeys=50)
    first = [x["Key"] for x in page.get("Contents", []) if x["Key"] != p]
    out["first"] = first[0].rsplit("/", 1)[-1] if first else None
    out["other_names"] = [k.rsplit("/", 1)[-1] for k in first if not k.rsplit("/", 1)[-1][:4].isdigit()][:10]
    if out["months"]:                                                 # the last file: page through the last month
        last_mo = sorted(out["months"])[-1]
        token, last = None, None
        while True:
            kw = {"Bucket": c["bucket"], "Prefix": p + last_mo}
            if token:
                kw["ContinuationToken"] = token
            page = cl.list_objects_v2(**kw)
            if page.get("Contents"):
                last = page["Contents"][-1]
            if not page.get("IsTruncated"):
                break
            token = page["NextContinuationToken"]
        if last:
            out["last"] = f"{last['Key'].rsplit('/', 1)[-1]} (stored {str(last.get('LastModified', ''))[:19]} UTC)"
    # names after the dated ones (e.g. "subsystem_status_...", "Subsystem..."), which a date prefix would never find
    page = cl.list_objects_v2(Bucket=c["bucket"], Prefix=p, StartAfter=p + "9", MaxKeys=20)
    out["other_names"] += [x["Key"].rsplit("/", 1)[-1] for x in page.get("Contents", [])][:10]
    return out


def day_counts(c: dict, prefix: str, month: str, s3=None) -> dict:
    """Per day of a month (YYYY-MM): {day: (files, first time, last time, largest gap in minutes)} of a flat folder."""
    cl = client(c, s3)
    p = f"{prefix.strip('/')}/"
    y, m = map(int, month.split("-"))
    out = {}
    d = date(y, m, 1)
    while d.month == m:
        keys, token = [], None
        while True:
            kw = {"Bucket": c["bucket"], "Prefix": p + d.isoformat()}
            if token:
                kw["ContinuationToken"] = token
            page = cl.list_objects_v2(**kw)
            keys += [x["Key"].rsplit("/", 1)[-1] for x in page.get("Contents", [])]
            if not page.get("IsTruncated"):
                break
            token = page["NextContinuationToken"]
        if keys:
            times = sorted(k[11:19].replace("-", ":") for k in keys if len(k) >= 19)
            mins = [int(t[:2]) * 60 + int(t[3:5]) for t in times]
            gaps = [b - a for a, b in zip([0] + mins, mins + [24 * 60])]
            out[d.isoformat()] = (len(keys), times[0] if times else "", times[-1] if times else "", max(gaps))
        else:
            out[d.isoformat()] = (0, "", "", 24 * 60)
        d += timedelta(days=1)
    return out


_times: dict = {}           # (bucket, prefix, day) -> sorted minutes of the day with a file


def day_minutes(c: dict, prefix: str, day: date, s3=None) -> list[float]:
    """Sorted times (minutes of the local day) of the files of one day in a flat folder."""
    memo = (c["bucket"], prefix, day)
    if memo not in _times:
        names = [k.rsplit("/", 1)[-1] for k in _keys(client(c, s3), c["bucket"], f"{prefix.strip('/')}/{day.isoformat()}")]
        out = []
        for n in names:
            try:
                out.append(int(n[11:13]) * 60 + int(n[14:16]) + int(n[17:19]) / 60)
            except (ValueError, IndexError):
                pass
        _times[memo] = sorted(out)
    return _times[memo]


def covered(c: dict, prefix: str, start_local: datetime, end_local: datetime, max_gap: float = 5.0, s3=None) -> bool:
    """Whether the folder has files across a window (naive local times) with no gap over max_gap minutes."""
    pts = []
    d = start_local.date()
    while d <= end_local.date():
        base = (d - start_local.date()).days * 1440
        pts += [base + m for m in day_minutes(c, prefix, d, s3)]
        d += timedelta(days=1)
    a = start_local.hour * 60 + start_local.minute + start_local.second / 60
    b = a + (end_local - start_local).total_seconds() / 60
    inside = [m for m in pts if a - max_gap <= m <= b + max_gap]
    if not inside:
        return False
    edges = [a] + [m for m in inside if a <= m <= b] + [b]
    near = min(abs(m - a) for m in inside) <= max_gap and min(abs(m - b) for m in inside) <= max_gap
    return near and max(y - x for x, y in zip(edges, edges[1:])) <= max_gap
