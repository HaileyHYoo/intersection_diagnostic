"""Strategic approach (SA) to approach mapping, through the detectors (format given on 14 Dec 2026; file not yet received).

Three pieces, one inference:

    1. Detector -> strategic approach, per site (the file below, from SCATS configuration)
    2. Detector -> link (already known: the detectors of a site and the road link each one counts, as used for the
       approach volumes; read here through `detector_links`, see below)
    3. => strategic approach -> link (the link that most of the SA's detectors sit on), and so the report's approach
       name ("City Road [NE]") for every SA named in strategic_monitor (SALKNo)

The file, as described (one object per site; a list of them, a JSON object keyed by site, or one object per line):

    {"SiteNo": 3226,
     "DetectorCount": 2,
     "Detectors": [
        {"DetectorNo": 1, "StrategicApproachNo": 0},
        {"DetectorNo": 2, "StrategicApproachNo": 1}
     ]}

Numbers may come as strings or with leading zeros ("00"); they are read as integers. A detector with no strategic
approach (missing, negative, or null) is left out. To confirm with the first real file: whether StrategicApproachNo is
the region-wide SA number used in strategic_monitor (SALKNo, 1-900) or a number local to the site (then it has to be
matched to SALKNo by order or by another table).

Where it is: SCATS_SA_DETECTOR_FILE (environment) or rules.json "scats_files.sa_detector_file". Without it, SAs stay
named by number and nothing else changes.

Detector -> link: `detector_links(source, sites)` uses the source's `detector_links` method when it has one, or the
schema's graph query "detector_links" (returning site, detector, link_id) when the production team adds one. Until then
the mapping cannot be completed and `labels` returns {}.
"""
from __future__ import annotations

import json
import os
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path

from . import ids


def _int(v) -> int | None:
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


def parse(text: str) -> dict[str, dict[int, int]]:
    """{site: {detector: strategic approach}} from the file's text (a list, an object keyed by site, or lines)."""
    text = text.strip()
    try:
        data = json.loads(text)
        items = data if isinstance(data, list) else list(data.values()) if isinstance(data, dict) and "SiteNo" not in data \
            else [data]
    except json.JSONDecodeError:
        items = [json.loads(line) for line in text.splitlines() if line.strip()]
    out: dict[str, dict[int, int]] = {}
    for e in items:
        if not isinstance(e, dict):
            continue
        site = ids.site(e.get("SiteNo"))
        if not site:
            continue
        m = out.setdefault(site, {})
        for d in e.get("Detectors") or []:
            det, sa = _int((d or {}).get("DetectorNo")), _int((d or {}).get("StrategicApproachNo"))
            if det is not None and sa is not None and sa >= 0:
                m[det] = sa
    return out


def path(rules: dict | None) -> Path | None:
    p = os.environ.get("SCATS_SA_DETECTOR_FILE") or ((rules or {}).get("scats_files") or {}).get("sa_detector_file")
    return Path(p) if p and Path(p).is_file() else None


@lru_cache(maxsize=4)
def _load(p: str, mtime: float) -> dict[str, dict[int, int]]:
    return parse(Path(p).read_text(encoding="utf-8-sig"))


def detector_sa(rules: dict | None) -> dict[str, dict[int, int]]:
    p = path(rules)
    return _load(str(p), p.stat().st_mtime) if p else {}


def detector_links(source, sites: list[str]) -> dict[str, dict[int, str]]:
    """{site: {detector: link}}; {} when the source cannot tell which link a detector is on."""
    fn = getattr(source, "detector_links", None)
    rows = []
    if callable(fn):
        rows = fn(sites)
    elif "detector_links" in ((getattr(source, "schema", None) or {}).get("graph") or {}) and hasattr(source, "_graph_rows"):
        # Detector.intersect_id is stored without the "S" of Intersection.intersect_id: pass both forms
        plain = [str(s).strip().upper().lstrip("S") for s in sites]
        rows = source._graph_rows("detector_links", {"sites": plain + ["S" + s for s in plain]})
    out: dict[str, dict[int, str]] = defaultdict(dict)
    for r in rows or []:
        det, link = _int(r.get("detector")), r.get("link_id") or r.get("link")
        if det is not None and link:
            out[ids.site(r.get("site"))][det] = str(link)
    return dict(out)


def sa_links(det_sa: dict[int, int], det_link: dict[int, str]) -> dict[int, dict]:
    """{SA: {"link", "share", "detectors"}}: the link most of the SA's detectors sit on."""
    per = defaultdict(Counter)
    for det, sa in det_sa.items():
        if det in det_link:
            per[sa][det_link[det]] += 1
    out = {}
    for sa, c in per.items():
        link, k = c.most_common(1)[0]
        out[sa] = {"link": link, "share": round(k / sum(c.values()), 2), "detectors": sum(c.values())}
    return out


def labels(rules: dict | None, source, site: dict, sheet: dict | None = None) -> dict[int, str]:
    """{SA number: name} for a screened site; {} without the file. An SA is named by the report's approach name of the
    road link most of its detectors sit on (graph, the chatbot's link rule), else by its arm on the site's operational
    sheet ("Victoria Street (arm 3, W)"), else it keeps its number."""
    det_sa = detector_sa(rules).get(ids.site(site["site"]))
    if not det_sa:
        return {}
    try:
        det_link = detector_links(source, [site["site"]]).get(ids.site(site["site"]), {})
    except Exception:  # noqa: BLE001 - supplementary
        det_link = {}
    from .names import approach_label
    names = {a["link"]: approach_label(a) for a in (site.get("q1") or {}).get("approaches", [])
             + ((site.get("q3") or {}).get("components") or {}).get("phase_service", {}).get("approaches", [])}
    out = {sa: names[v["link"]] for sa, v in sa_links(det_sa, det_link).items() if v["link"] in names}
    left = {sa for sa in set(det_sa.values()) if sa not in out}
    if left:
        from . import operational_sheet as ops
        doc = sheet if sheet is not None else ops.load(site["site"])
        if doc:
            arms = ops.detector_arms(doc)
            per: dict[int, Counter] = defaultdict(Counter)
            for det, sa in det_sa.items():
                if sa in left and det in arms:
                    per[sa][arms[det]["arm"]] += 1
            for sa, c in per.items():
                out[sa] = ops.arm_label(doc, c.most_common(1)[0][0])
    return out
