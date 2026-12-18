"""Figure: the SCATS store fields the diagnosis uses -> the proposed InfluxDB storage -> where the diagnosis uses them.

    python3 scats_influx_v14.py      writes scats_influx_v14.svg and scats_influx_v14.png (Node Playwright)
"""
import subprocess
from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).parent
W = 1640
TEAL, ORANGE, RED, NAVY, GREY = "#2A8C8C", "#D9822B", "#C0504D", "#1F3864", "#4B5563"
X1, W1 = 20, 420          # SCATS store fields
X2, W2 = 545, 540         # InfluxDB
X3, W3 = 1195, 425        # used in the diagnosis
LINE = 17

LEFT = [   # key, file, title, lines
    ("cyc", "subsystem-status", "Cycle and saturation", ["DegreeOfSaturation, ActiveCycleLength,", "RequiredCycleLength (already in InfluxDB)",
                                                         "CycleLengthData.NominalCycleLength", "CriticalSite"]),
    ("coord", "subsystem-status", "Coordination", ["MarriageStatus.MarriageDivorceStatus", "LinkPlanSite, LinkPlanOffset,",
                                                   "LinkPlanPhase.Phase"]),
    ("plans", "subsystem-status", "Plans", ["LinkPlanData.ActiveLinkPlan", "SubsystemPlanData.ActiveSubsystemPlanNo",
                                            "VotedLinkPlan, VotedSubsystemPlan,", "MarriageStatus.MarriageDivorceVote"]),
    ("locks", "subsystem-status", "Locks and fixed time", ["LockFlag of CycleLengthData, SubsystemPlanData,",
                                                          "LinkPlanData, OffsetData, MarriageStatus", "FixedTimeFlag of the first three",
                                                          "FallbackTime"]),
    ("ops", "subsystem-status", "Operator commands", ["UserAppliedCycleLength, …SubsystemPlan,", "…LinkPlan, …LinkPlanOffset,",
                                                      "…MarriageDivorce, …FixedTimePlan", "each with its *Duration (s; −1 = no end)"]),
    ("hdr", "strategic-monitor", "Header (per subsystem)", ["DateTime, Region, SubSystem", "DS, ActualCycleTime, Married",
                                                            "SACrlCycleTime (the SA that set the cycle)"]),
    ("sa", "strategic-monitor", "SA records (per site and SA)", ["SiteNo, SALKNo", "LaneData[].DS (highest lane)",
                                                                 "PhaseTime, Phases, SAContributes"]),
    ("split", "strategic-monitor", "SplitPlan", ["TimeForPhases: phase shares in %", "(first value − 128 = phase A)"]),
]
MID = [   # key, colour, title, lines
    ("m1", ORANGE, "scats / subsystem_status  (extend)", [
        "tags: Region, RegionNo, SubsystemNo, CriticalSite",
        "now: DegreeOfSaturation, ActiveCycleLength, RequiredCycleLength",
        "add: NominalCycleLength, MarriageDivorceStatus,",
        "LinkPlanSite, LinkPlanOffset, LinkPlanPhase, ActiveLinkPlan,",
        "ActiveSubsystemPlanNo, the LockFlags and FixedTimeFlags,",
        "the UserApplied* values and their Durations,",
        "VotedLinkPlan, VotedSubsystemPlan, MarriageDivorceVote, FallbackTime",
        "write: when the control state changes + every 5 min"]),
    ("m2", ORANGE, "scats / strategic_subsystem  (new)", [
        "tags: Region, SubsystemNo",
        "fields: DS, ActualCycleTime, Married, SACrlCycleTime,",
        "SplitPhaseA … SplitPhaseG (%)",
        "write: one record per minute report (stamp = DateTime)"]),
    ("m3", ORANGE, "scats / strategic_approach  (new)", [
        "tags: Region, SubsystemNo, SiteNo, SALKNo",
        "fields: DSMax (highest lane DS), LanesAt100,",
        "PhaseTime, Phases (string), SAContributes (string)",
        "write: one record per SA per minute report"]),
    ("m4", RED, "scats-aggregation / StrategicKpi  (15 min, optional)", [
        "aggregated from the two measurements above;",
        "MinutesPast = 15, written 15 min after the quarter (late headers)",
        "per SA: Reports, DSMax, ShareAt100, DSMean",
        "per subsystem: DSMean, CycleMean, MarriedShare,",
        "CycleSetBy (SALKNo setting the cycle most), CycleSetShare"]),
]
USES = [
    ("u1", "Coordination statement and its usual state", ["married, offset, link and subsystem plans, nominal cycle"]),
    ("u2", "operator_applied · control_held", ["an operator command; a lock or fixed time not usual;", "a locked cycle below the required cycle"]),
    ("u3", "coordination_not_usual · coordination_switched", ["unlike the usual state; a marriage or divorce in the period"]),
    ("u4", "saturated / held below the required cycle", ["saturated_below_required, cycle_held_below_required:", "DS at 100 with the active below the required cycle"]),
    ("u5", "Strategic statement", ["the SA that set the cycle (this site / subsystem /", "married subsystem), split plans"]),
    ("u6", "Saturated SAs · cycle_set_elsewhere", ["the site's SAs at lane DS 100 or more;", "a married subsystem's cycle set elsewhere"]),
]
EDGES = [("cyc", "m1"), ("coord", "m1"), ("plans", "m1"), ("locks", "m1"), ("ops", "m1"),
         ("hdr", "m2"), ("split", "m2"), ("sa", "m3"),
         ("m1", "u1"), ("m1", "u2"), ("m1", "u3"), ("m1", "u4"),
         ("m2", "u5"), ("m2", "u6"), ("m3", "u5"), ("m3", "u6"), ("m4", "u5"), ("m4", "u6")]
DASHED = []


def card_h(lines):
    return 38 + LINE * len(lines) + 8


TOP = 92
pos = {}
y = TOP
last_file = None
for k, f, t, lines in LEFT:
    if last_file and f != last_file:
        y += 34
    if f != last_file:
        pos["label_" + f] = y - 22
    last_file = f
    h = card_h(lines)
    pos[k] = (X1, y, W1, h)
    y += h + 12
H = y + 20
total_mid = sum(card_h(l) for *_x, l in MID) + 40 * (len(MID) - 1)
y = TOP + (H - TOP - 20 - total_mid) / 2
y = TOP
gaps = (H - TOP - 20 - total_mid) / (len(MID) - 1) + 40
for k, c, t, lines in MID:
    h = card_h(lines)
    pos[k] = (X2, y, W2, h)
    y += h + gaps
use_h = [card_h(l) for *_x, l in USES]
ug = (H - TOP - 20 - sum(use_h)) / (len(USES) - 1)
y = TOP
for (k, t, lines), h in zip(USES, use_h):
    pos[k] = (X3, y, W3, h)
    y += h + ug


def band(a, b, col, dashed=False):
    xa, ya, wa, ha = pos[a]
    xb, yb, wb, hb = pos[b]
    if b == "m4":                                  # down the right side of the InfluxDB column
        x1, y1 = xa + wa, ya + ha / 2
        x2, y2 = xb + wb, yb + hb / 2
        return (f'<path d="M{x1},{y1} C{x1 + 70},{y1} {x2 + 70},{y2} {x2},{y2}" stroke="{col}" stroke-width="3" '
                f'stroke-dasharray="7 6" fill="none" marker-end="url(#arr)"/>')
    x1, y1, x2, y2 = xa + wa, ya + ha / 2, xb, yb + hb / 2
    mx = (x1 + x2) / 2
    return (f'<path d="M{x1},{y1} C{mx},{y1} {mx},{y2} {x2},{y2}" stroke="{col}" stroke-width="10" '
            f'stroke-opacity="0.25" fill="none"/>')


def card(k, col, title, lines, title_col="#fff", fill="#fff"):
    x, y, w, h = pos[k]
    out = [f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="5" fill="{fill}" stroke="{col}" stroke-width="2"/>',
           f'<rect x="{x}" y="{y}" width="{w}" height="30" rx="5" fill="{col}"/>',
           f'<rect x="{x}" y="{y + 20}" width="{w}" height="10" fill="{col}"/>',
           f'<text x="{x + 12}" y="{y + 21}" font-size="15" font-weight="700" fill="{title_col}">{escape(title)}</text>']
    for i, line in enumerate(lines):
        out.append(f'<text x="{x + 12}" y="{y + 50 + LINE * i}" font-size="13.5" fill="#1d2433">{escape(line)}</text>')
    return out


parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
         'font-family="Inter, Segoe UI, Arial, sans-serif">', f'<rect width="{W}" height="{H}" fill="#fff"/>',
         '<defs><marker id="arr" markerWidth="10" markerHeight="10" refX="8" refY="5" orient="auto">'
         f'<path d="M0,0 L10,5 L0,10 z" fill="{RED}"/></marker></defs>']
for x, t in ((X1, "SCATS STORE – FIELDS THE DIAGNOSIS USES"), (X2, "PROPOSED INFLUXDB STORAGE"),
             (X3, "USED IN THE RED DIAGNOSIS")):
    parts.append(f'<text x="{x}" y="30" font-size="14" font-weight="600" fill="{GREY}" letter-spacing="0.3">{t}</text>')
for f, sub in (("subsystem-status", "s3://scats-recent-signal/subsystem-status/  ·  ~3,900 subsystems, every 0.7 min"),
               ("strategic-monitor", "s3://scats-recent-signal/strategic-monitor/  ·  headers up to 14 min late")):
    parts.append(f'<text x="{X1}" y="{pos["label_" + f]}" font-size="15" font-weight="700" fill="{TEAL}">{f}'
                 f'<tspan font-size="12" font-weight="400" fill="{GREY}">   {escape(sub)}</tspan></text>')
colour = {k: TEAL for k, *_r in LEFT} | {k: c for k, c, *_r in MID}
for a, b in EDGES:
    parts.append(band(a, b, colour[a]))
for a, b in DASHED:
    parts.append(band(a, b, RED, dashed=True))
for k, f, t, lines in LEFT:
    parts += card(k, TEAL, t, lines)
for k, c, t, lines in MID:
    parts += card(k, c, t, lines)
for k, t, lines in USES:
    parts += card(k, NAVY, t, lines)
x, y, w, h = pos["m4"]
note_y = H - 6
parts.append("</svg>")
svg = "\n".join(parts)
(HERE / "scats_influx_v14.svg").write_text(svg, encoding="utf-8")
js = HERE / "_shot.js"
js.write_text(
    "const { chromium } = require('playwright');\n"
    "(async () => { const b = await chromium.launch();"
    f" const p = await b.newPage({{viewport: {{width: {W}, height: {int(H)}}}, deviceScaleFactor: 2}});"
    f" await p.goto('file://{(HERE / 'scats_influx_v14.svg').resolve()}');"
    f" await p.screenshot({{path: '{(HERE / 'scats_influx_v14.png').resolve()}'}}); await b.close(); }})();\n")
subprocess.run(["node", str(js)], check=True)
js.unlink()
print("written", HERE / "scats_influx_v14.png", W, int(H))
