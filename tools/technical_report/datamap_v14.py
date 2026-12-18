"""Figure 1 of the technical design v1.4 (18 Dec 2026): data sources -> measurements / files -> what uses them.

Writes datamap_v14.svg and, with Playwright, datamap_v14.png (the style of the v1.2 figure: sources on the left,
measurements in the middle, uses on the right; items new since v1.2 are marked "new").

    python3 datamap_v14.py
"""
from pathlib import Path

HERE = Path(__file__).parent
W = 1470
C_SRC, C_MID, C_USE = 255, 600, 1098           # x of the three columns
BOX_W, MID_W, USE_W = 103, 256, 103

SOURCES = [   # key, title, subtitle lines, colour, new
    ("neo", "Neo4j graph", ["sites, detectors,", "approach links"], "#3A6EA5", False),
    ("scats", "InfluxDB scats", ["detector counts, subsystem", "status, phase records"], "#D9822B", False),
    ("agg", "InfluxDB scats-aggregation", ["link volume, PerfKpi, PerfApproach,", "TomTom KPIs and queue"], "#C0504D", False),
    ("aimes", "InfluxDB aimes", ["TomTom link speed"], "#4E9A6A", False),
    ("tt", "TomTom Junction Analytics", ["queue archive (API)"], "#7E5FA8", False),
    ("store", "SCATS store (S3)", ["scats-recent-signal:", "minute files"], "#2A8C8C", True),
    ("sheet", "Operational sheets", ["site layout: arms,", "lanes, detectors"], "#8C6D46", True),
    ("pkg", "Package and config files", ["subsystem map, TomTom", "mapping, detector→SA"], "#6B7280", False),
    ("arch", "Archive (S3)", ["screening logs,", "baseline snapshots"], "#4B5563", False),
]
MIDS = [      # key, label, source, new
    ("det", "Detector / BELONG_TO", "neo", False),
    ("egress", "EGRESS approach links", "neo", False),
    ("has", "Road–HAS–Detector (stop line)", "neo", True),
    ("vol5", "scats/volume d[n]", "scats", False),
    ("ss", "subsystem_status", "scats", False),
    ("phase", "site_phase", "scats", True),
    ("vol15", "volume (15 min)", "agg", False),
    ("kpi", "IntersectionPerfKpi", "agg", False),
    ("appr", "IntersectionPerfApproach", "agg", False),
    ("turn", "IntersectionTurnKpi / Kpi", "agg", False),
    ("qinf", "TomTom queue (InfluxDB)", "agg", True),
    ("speed", "speed (aimes)", "aimes", False),
    ("queue", "queue per minute (API)", "tt", False),
    ("ssf", "subsystem-status files", "store", True),
    ("smf", "strategic-monitor files", "store", True),
    ("arms", "arms and detectors", "sheet", True),
    ("map", "site_subsystem_map.json", "pkg", False),
    ("ttmap", "TomTom link mapping .json", "pkg", False),
    ("safile", "detector → SA file (when received)", "pkg", True),
    ("logs", "screening-logs/", "arch", False),
]
USES = [("q2", "Q2 detector gate"), ("q1", "Q1 traffic"), ("q3", "Q3 signal operation"),
        ("d001", "D001 / Q4 diagnosis"), ("d002", "D002 / Q5 TomTom"), ("ls", "Link speed (Amber, Red)"),
        ("rank", "Ranking")]
EDGES = [("det", "q2"), ("egress", "q1"), ("egress", "ls"), ("has", "d001"), ("vol5", "q2"), ("ss", "d001"),
         ("phase", "d001"), ("vol15", "q1"), ("vol15", "d001"), ("kpi", "q3"), ("kpi", "d001"), ("appr", "q3"),
         ("appr", "d001"), ("turn", "d002"), ("turn", "d001"), ("speed", "ls"), ("speed", "d001"), ("queue", "d002"), ("qinf", "d002"),
         ("ssf", "d001"), ("smf", "d001"), ("arms", "d001"), ("arms", "ls"), ("map", "d001"), ("map", "rank"),
         ("ttmap", "d002"), ("safile", "d001"), ("logs", "d001"), ("logs", "rank")]

TOP, MID_H, MID_GAP = 70, 40, 16
mid_y = {k: TOP + i * (MID_H + MID_GAP) for i, (k, *_r) in enumerate(MIDS)}
H = TOP + len(MIDS) * (MID_H + MID_GAP) + 30
colour = {k: c for k, _t, _s, c, _n in SOURCES}
mid_src = {k: s for k, _l, s, _n in MIDS}

# sources: centred on their measurements
src_box = {}
for k, *_r in SOURCES:
    ys = [mid_y[m] for m, s in mid_src.items() if s == k]
    top, bottom = min(ys), max(ys) + MID_H         # the span of its measurements: groups stay MID_GAP apart
    src_box[k] = (top, bottom - top)
# uses: evenly spread
use_h = 74
use_gap = (H - TOP - 30 - len(USES) * use_h) / (len(USES) - 1)
use_y = {k: TOP + i * (use_h + use_gap) for i, (k, _l) in enumerate(USES)}

BAND = 12
MARK_NEW = False                # True marks the items new since v1.2


def band(x1, y1, x2, y2, col, op=0.28):
    mx = (x1 + x2) / 2
    return (f'<path d="M{x1},{y1} C{mx},{y1} {mx},{y2} {x2},{y2}" stroke="{col}" stroke-width="{BAND}" '
            f'stroke-opacity="{op}" fill="none"/>')


parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
         'font-family="Inter, Segoe UI, Arial, sans-serif">', f'<rect width="{W}" height="{H}" fill="#fff"/>']
for x, t in ((C_SRC, "DATA SOURCE"), (C_MID, "MEASUREMENT / FILE"), (C_USE, "WHAT USES IT")):
    parts.append(f'<text x="{x}" y="28" font-size="14" font-weight="600" fill="#4B5563" letter-spacing="0.3">{t}</text>')

# source -> measurement bands (spread over the source box)
for k, *_r in SOURCES:
    y0, h = src_box[k]
    mids = [m for m, s in mid_src.items() if s == k]
    for i, m in enumerate(mids):
        ys = y0 + h * (i + 1) / (len(mids) + 1)
        parts.append(band(C_SRC + BOX_W, ys, C_MID, mid_y[m] + MID_H / 2, colour[k]))
# measurement -> use bands (spread over the use box)
into = {u: [e for e in EDGES if e[1] == u] for u, _l in USES}
outof = {m: [e for e in EDGES if e[0] == m] for m, *_r in MIDS}
for m, u in EDGES:
    i, n = outof[m].index((m, u)), len(outof[m])
    y1 = mid_y[m] + MID_H * (i + 1) / (n + 1)
    j, k = into[u].index((m, u)), len(into[u])
    y2 = use_y[u] + 10 + (use_h - 20) * (j + 0.5) / k
    parts.append(band(C_MID + MID_W, y1, C_USE, y2, colour[mid_src[m]], 0.25))

for k, title, sub, col, new in SOURCES:
    y0, h = src_box[k]
    parts.append(f'<rect x="{C_SRC}" y="{y0}" width="{BOX_W}" height="{h}" fill="{col}"/>')
    c = y0 + h / 2
    lift = 10 if len(sub) == 1 else 10 + 9
    parts.append(f'<text x="{C_SRC - 10}" y="{c - lift + (9 if len(sub) == 1 else 0)}" text-anchor="end" '
                 f'font-size="17" font-weight="700" fill="#1F3864">{title}</text>')
    for i, line in enumerate(sub):
        y_line = c + 17 if len(sub) == 1 else c + 9 + 18 * i
        parts.append(f'<text x="{C_SRC - 10}" y="{y_line}" text-anchor="end" font-size="14" '
                     f'fill="#4B5563">{line}</text>')
    if new and MARK_NEW:
        parts.append(f'<text x="{C_SRC + BOX_W / 2}" y="{c + 5}" text-anchor="middle" font-size="13" '
                     'font-weight="700" fill="#fff">new</text>')
for k, label, s, new in MIDS:
    y = mid_y[k]
    col = colour[s]
    parts.append(f'<rect x="{C_MID}" y="{y}" width="{MID_W}" height="{MID_H}" fill="{col}" fill-opacity="0.9"/>')
    parts.append(f'<text x="{C_MID + MID_W / 2}" y="{y + MID_H / 2 + 5}" text-anchor="middle" font-size="13.5" '
                 f'font-weight="600" fill="#fff">{label}</text>')
    if new and MARK_NEW:
        parts.append(f'<rect x="{C_MID + MID_W - 40}" y="{y - 7}" width="38" height="16" rx="3" fill="#0000FF"/>'
                     f'<text x="{C_MID + MID_W - 21}" y="{y + 5}" text-anchor="middle" font-size="11" '
                     'font-weight="700" fill="#fff">new</text>')
for k, label in USES:
    y = use_y[k]
    parts.append(f'<rect x="{C_USE}" y="{y}" width="{USE_W}" height="{use_h}" fill="#1F3864"/>')
    parts.append(f'<text x="{C_USE + USE_W + 12}" y="{y + use_h / 2 + 6}" font-size="17" font-weight="700" '
                 f'fill="#1F3864">{label}</text>')
parts.append("</svg>")
svg = "\n".join(parts)
(HERE / "datamap_v14.svg").write_text(svg, encoding="utf-8")

import subprocess   # noqa: E402

js = HERE / "_shot.js"
js.write_text(
    "const { chromium } = require('playwright');\n"
    "(async () => { const b = await chromium.launch();"
    f" const p = await b.newPage({{viewport: {{width: {W}, height: {int(H)}}}, deviceScaleFactor: 2}});"
    f" await p.goto('file://{(HERE / 'datamap_v14.svg').resolve()}');"
    f" await p.screenshot({{path: '{(HERE / 'datamap_v14.png').resolve()}'}}); await b.close(); }})();\n")
subprocess.run(["node", str(js)], check=True)
js.unlink()
print("written", HERE / "datamap_v14.png", W, int(H))
