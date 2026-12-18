"""The SCATS operational sheet of a site: its arms, lanes and detectors (18 Dec 2026).

The intersection chatbot reads the same sheets (one JSON per site, written weekly) to describe a site; here they give
the arm and lane of each detector, so that a strategic approach (SA) whose detectors sit on no matched road link can
still be named by its arm ("Victoria Street (arm 3, W)"). The road link itself comes from the graph (sa_mapping.py).

In the production backend the backend's own OperationalSheetClient is used (as arms.py does for LinkSpeed.arm),
so its configuration and credentials apply. Locally, where the sheets are, as in the chatbot (the environment wins; OPERATIONAL_SHEET_* or the older SITE_GRAPHICS_*):

    OPERATIONAL_SHEET_LOCAL_DIR      a folder of <site>.json files (offline; read first when set)
    OPERATIONAL_SHEET_S3_BUCKET      default 4320-aimes-ecosystem
    OPERATIONAL_SHEET_S3_PREFIX      default site_graphics
    OPERATIONAL_SHEET_S3_ENDPOINT_URL default https://objects.storage.unimelb.edu.au ("aws" for plain AWS S3)
    OPERATIONAL_SHEET_S3_REGION      default ap-southeast-2
    DEFAULT_REGION                   the region folder, default AU-VIC-Melbourne
    s3://{bucket}/{prefix}/{region}/{YYYY-MM-DD}/{site}.json   the newest snapshot that has the site (4 back)

Credentials: OPERATIONAL_SHEET_ACCESS_KEY_ID / OPERATIONAL_SHEET_SECRET_ACCESS_KEY (/ OPERATIONAL_SHEET_SESSION_TOKEN)
when set, else the usual AWS chain (the chatbot's AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY). Nothing here is
required: without a sheet the SA keeps its number.

The sheet's Angle runs clockwise from west (the chatbot's finding at 4391): bearing = (Angle + 270) % 360. The chatbot
re-measures the rotation from the neighbouring sites; here the default is used, and the direction is only part of a
label.
"""
from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from pathlib import Path

COMPASS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
GENERIC = {"STREET", "ST", "ROAD", "RD", "AVENUE", "AVE", "HIGHWAY", "HWY", "DRIVE", "DR", "PARADE", "PDE", "LANE",
           "BOULEVARD", "BVD", "CRESCENT", "CRES", "PLACE", "PL", "COURT", "CT", "WAY", "FREEWAY", "FWY"}


def _cfg(name: str, default: str = "") -> str:
    return os.environ.get(name) or os.environ.get(name.replace("OPERATIONAL_SHEET_", "SITE_GRAPHICS_", 1)) or default


def _i(v, default=None):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def site_key(site) -> str:
    return str(site).strip().upper().lstrip("S")


def parse(raw) -> dict | None:
    if raw is None:
        return None
    try:
        data = json.loads(raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw)
    except (ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) and "SiteNo" in data else None


_client = None


def _s3():
    global _client
    if _client is None:
        import boto3                                                  # only needed when the sheets are on S3
        kw = {"region_name": _cfg("OPERATIONAL_SHEET_S3_REGION", "ap-southeast-2")}
        url = _cfg("OPERATIONAL_SHEET_S3_ENDPOINT_URL", "https://objects.storage.unimelb.edu.au")
        if url.lower() not in ("aws", "none", "-", ""):
            kw["endpoint_url"] = url
        if os.environ.get("OPERATIONAL_SHEET_ACCESS_KEY_ID"):
            kw.update(aws_access_key_id=os.environ["OPERATIONAL_SHEET_ACCESS_KEY_ID"],
                      aws_secret_access_key=os.environ.get("OPERATIONAL_SHEET_SECRET_ACCESS_KEY"),
                      aws_session_token=os.environ.get("OPERATIONAL_SHEET_SESSION_TOKEN") or None)
        _client = boto3.client("s3", **kw)
    return _client


@lru_cache(maxsize=1)
def _dates() -> tuple[str, ...]:
    bucket = _cfg("OPERATIONAL_SHEET_S3_BUCKET", "4320-aimes-ecosystem")
    base = f"{_cfg('OPERATIONAL_SHEET_S3_PREFIX', 'site_graphics')}/{_cfg('DEFAULT_REGION', 'AU-VIC-Melbourne')}/"
    out = []
    for page in _s3().get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=base, Delimiter="/"):
        out += [cp["Prefix"].rstrip("/").rsplit("/", 1)[-1] for cp in page.get("CommonPrefixes", [])]
    return tuple(sorted((d for d in out if DATE.match(d)), reverse=True))


def _host_sheet(site) -> dict | None:
    """In the production backend: the backend's own OperationalSheetClient (as arms.py and its TomTom layer), with
    the chatbot's configuration and credentials. None outside it."""
    from . import arms
    modules = arms._modules()
    if modules is None:
        return None
    with arms._lock:
        if arms._client is None:
            arms._client = modules[0](region_tag=_cfg("DEFAULT_REGION", "AU-VIC-Melbourne"))
    found = arms._client.get_site(site_key(site))
    return found[0] if found else None


@lru_cache(maxsize=256)
def load(site) -> dict | None:
    """The site's sheet (dict) or None (no sheet, no access): never raises. In the production backend the backend's
    own client is used; locally the folder or the store below."""
    name = f"{site_key(site)}.json"
    try:
        host = _host_sheet(site)
        if host is not None:
            return host
        local = _cfg("OPERATIONAL_SHEET_LOCAL_DIR")
        if local:
            p = Path(local) / name
            return parse(p.read_bytes()) if p.is_file() else None
        bucket = _cfg("OPERATIONAL_SHEET_S3_BUCKET", "4320-aimes-ecosystem")
        base = f"{_cfg('OPERATIONAL_SHEET_S3_PREFIX', 'site_graphics')}/{_cfg('DEFAULT_REGION', 'AU-VIC-Melbourne')}"
        for d in _dates()[:4]:
            try:
                doc = parse(_s3().get_object(Bucket=bucket, Key=f"{base}/{d}/{name}")["Body"].read())
            except Exception:  # noqa: BLE001 - not in this snapshot
                doc = None
            if doc is not None:
                return doc
    except Exception:  # noqa: BLE001 - supplementary: the SA keeps its number
        return None
    return None


def compass(angle, offset: float = 270.0) -> str | None:
    if angle is None:
        return None
    return COMPASS[int(((float(angle) + offset) % 360 + 22.5) // 45) % 8]


def arm_streets(doc: dict) -> dict[int, str]:
    """{arm: street} from the sheet alone: a positive StIndex names the arm's street; a negative one is a fragment of
    a name written along the arm (a generic fragment such as "STREET" names nothing)."""
    names = {_i(s.get("Index")): str(s.get("Name") or "").strip() for s in doc.get("Streets") or []}
    named = {i: n for i, n in names.items() if (i or 0) > 0 and n}
    out = {}
    for a in doc.get("Arms") or []:
        arm, idx = _i(a.get("ArmNo")), _i(a.get("StIndex"))
        if arm is None:
            continue
        if (idx or 0) > 0 and named.get(idx):
            out[arm] = named[idx]
        elif (idx or 0) < 0:
            words = [w for w in str(names.get(idx) or "").upper().split() if w not in GENERIC]
            hits = {n for n in named.values() if words and n.upper().split()[0].startswith(words[0])}
            if len(hits) == 1:
                out[arm] = hits.pop()
    return out


def detector_arms(doc: dict) -> dict[int, dict]:
    """{detector: {"arm", "lane"}}."""
    out = {}
    for d in doc.get("Detectors") or []:
        det, arm = _i(d.get("DetectorNo")), _i(d.get("ArmNo"))
        if det is not None and arm:
            out[det] = {"arm": arm, "lane": _i(d.get("LaneNo"))}
    return out


def arm_label(doc: dict, arm: int) -> str:
    """"Victoria Street (arm 3, W)", or "arm 3 (W)" when the sheet names no street."""
    angle = {_i(a.get("ArmNo")): a.get("Angle") for a in doc.get("Arms") or []}
    d = compass(angle.get(arm))
    street = arm_streets(doc).get(arm)
    inner = f"arm {arm}" + (f", {d}" if d else "")
    return f"{street.title()} ({inner})" if street else f"arm {arm}" + (f" ({d})" if d else "")
