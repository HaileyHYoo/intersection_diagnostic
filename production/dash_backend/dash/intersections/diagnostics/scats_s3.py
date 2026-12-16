"""SCATS minute files read from the same object store as the chatbot (16 Dec 2026).

The chatbot reads its operational sheets from an S3-compatible bucket (default 4320-aimes-ecosystem on
objects.storage.unimelb.edu.au, credentials AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY), with a local folder as the
fallback. The subsystem_status and strategic_monitor minute files are read from the same store: the minutes a report
needs are downloaded once into a local cache folder (the day-folder layout scats_files.py already reads), and the
local folder stays the fallback when the store is not configured or cannot be reached.

Configuration (the environment wins over rules.json "scats_files"."s3"):

    SCATS_S3_BUCKET                      default: OPERATIONAL_SHEET_S3_BUCKET, else 4320-aimes-ecosystem
    SCATS_S3_ENDPOINT_URL                default: OPERATIONAL_SHEET_S3_ENDPOINT_URL, else the unimelb endpoint
    SCATS_S3_REGION                      default: OPERATIONAL_SHEET_S3_REGION, else ap-southeast-2
    SCATS_S3_SUBSYSTEM_STATUS_PREFIX     the folder of the subsystem_status files in the bucket
    SCATS_S3_STRATEGIC_MONITOR_PREFIX    the folder of the strategic_monitor files in the bucket
    SCATS_CACHE_DIR                      where downloaded files are kept (default: scats_cache next to the index)

A kind is read from the store only when its prefix is set. Under the prefix the code looks for the day by
"day_folder" ({date} = YYYY-MM-DD), else any folder whose name holds the date, else file names holding the date.
main.py scats-s3 --list shows the bucket's folders, to find the prefixes.
"""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

DEFAULTS = {
    "bucket": "4320-aimes-ecosystem",
    "endpoint_url": "https://objects.storage.unimelb.edu.au",
    "region": "ap-southeast-2",
    "prefix": {"subsystem_status": "", "strategic_monitor": ""},
    "day_folder": "{date}",
    "cache_dir": "",
    "workers": 16,
}
ENV_PREFIX = {"subsystem_status": "SCATS_S3_SUBSYSTEM_STATUS_PREFIX",
              "strategic_monitor": "SCATS_S3_STRATEGIC_MONITOR_PREFIX"}
CACHE_FOLDER = {"subsystem_status": "subsystem_status_{date}", "strategic_monitor": "strategic-monitor_{date}"}

_clients: dict = {}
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
    c["bucket"] = _env("SCATS_S3_BUCKET", "OPERATIONAL_SHEET_S3_BUCKET", "SITE_GRAPHICS_S3_BUCKET", default=c["bucket"])
    c["endpoint_url"] = _env("SCATS_S3_ENDPOINT_URL", "OPERATIONAL_SHEET_S3_ENDPOINT_URL",
                             "SITE_GRAPHICS_S3_ENDPOINT_URL", default=c["endpoint_url"])
    if str(c["endpoint_url"]).strip().lower() in ("aws", "none", "-"):   # plain AWS S3, not the unimelb store
        c["endpoint_url"] = ""
    c["region"] = _env("SCATS_S3_REGION", "OPERATIONAL_SHEET_S3_REGION", "SITE_GRAPHICS_S3_REGION",
                       default=c["region"])
    for kind, var in ENV_PREFIX.items():
        if os.environ.get(var):
            c["prefix"][kind] = os.environ[var]
        c["prefix"][kind] = (c["prefix"][kind] or "").strip("/")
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
    keys = []
    if c.get("day_folder"):
        keys = _keys(cl, c["bucket"], f"{prefix}/{c['day_folder'].format(date=iso)}/")
    if not keys:                                                      # a folder whose name holds the date
        dirs, _ = folders(c, prefix, s3)
        for d in dirs:
            name = d.rstrip("/").rsplit("/", 1)[-1]
            if iso in name or iso.replace("-", "") in name:
                keys += _keys(cl, c["bucket"], d)
    if not keys:                                                      # files directly under the prefix
        keys = _keys(cl, c["bucket"], f"{prefix}/{iso}")
    out = []
    for k in keys:
        if _is_file(k):
            t = stamp(k.rsplit("/", 1)[-1])
            if t is not None and t.date() == day:
                out.append((t, k))
    _day_keys[memo] = sorted(out)
    return _day_keys[memo]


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
