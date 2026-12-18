"""v1.2 (23 Nov 2026) -> v1.3 (18 Dec 2026) of the technical design, edited in place with the document's own styles."""
import copy
import sys

import docx
from docx.oxml.ns import qn

SRC, OUT, FIG = sys.argv[1], sys.argv[2], sys.argv[3]
d = docx.Document(SRC)
P = d.paragraphs


def para(prefix):
    hits = [p for p in d.paragraphs if p.text.startswith(prefix)]
    assert len(hits) == 1, (prefix, len(hits))
    return hits[0]


TB = list(d.tables)                     # the v1.2 tables, fixed before anything is inserted
BLUE = "0000FF"                         # v1.2 marked its changes in blue; v1.4 marks its own and clears the old ones
for c in d.element.body.iter(qn("w:color")):
    if c.get(qn("w:val")) == BLUE:
        c.getparent().remove(c)

TPL = {"h1": copy.deepcopy(para("1. Purpose and Scope")._p), "h2": copy.deepcopy(para("1.2 Data map")._p),
       "h3": copy.deepcopy(para("Step 0 — Period and reference weeks")._p),
       "body": copy.deepcopy(P[19]._p), "bullet": copy.deepcopy(P[20]._p)}


def blue(r_el):
    """Mark a run (w:r element) as changed in v1.3, in the body font (no code style inherited from a template)."""
    rpr = r_el.find(qn("w:rPr"))
    if rpr is not None:
        for tag in ("w:rStyle", "w:rFonts", "w:shd", "w:sz", "w:szCs"):
            for x in rpr.findall(qn(tag)):
                rpr.remove(x)
    if rpr is None:
        rpr = r_el.makeelement(qn("w:rPr"), {})
        r_el.insert(0, rpr)
    for c in rpr.findall(qn("w:color")):
        rpr.remove(c)
    col = rpr.makeelement(qn("w:color"), {qn("w:val"): BLUE})
    order = ("rStyle", "rFonts", "b", "bCs", "i", "iCs", "caps", "smallCaps", "strike", "dstrike", "outline",
             "shadow", "emboss", "imprint", "noProof", "snapToGrid", "vanish", "webHidden")
    pos = 0
    for i, ch in enumerate(list(rpr)):
        if ch.tag.split("}")[1] in order:
            pos = i + 1
    rpr.insert(pos, col)


def _runs_of(el):
    return el.findall(qn("w:r"))


def make(kind, text, lead=None):
    """A paragraph like the template: a bold lead (bullets) and the text."""
    el = copy.deepcopy(TPL[kind])
    runs = _runs_of(el)
    bold_r = copy.deepcopy(runs[0])
    plain_r = copy.deepcopy(runs[1] if len(runs) > 1 else runs[0])
    for r in runs:
        el.remove(r)
    for h in el.findall(qn("w:hyperlink")) + el.findall(qn("w:bookmarkStart")) + el.findall(qn("w:bookmarkEnd")):
        el.remove(h)

    def add(r, t):
        r = copy.deepcopy(r)
        for x in r.findall(qn("w:t")):
            r.remove(x)
        tt = r.makeelement(qn("w:t"), {})
        tt.text = t
        tt.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        r.append(tt)
        if kind not in ("h1", "h2", "h3"):
            blue(r)
        el.append(r)
    if kind == "bullet" and lead:
        add(bold_r, lead)
        add(plain_r, " " + text)
    elif kind == "bullet":
        add(plain_r, text)
    elif kind in ("h1", "h2", "h3"):
        add(runs[0], text)
    else:
        add(plain_r, text)
    return el


def set_text(p, text):
    """Replace a paragraph's text, keeping the first run's format."""
    runs = p.runs
    runs[0].text = text
    blue(runs[0]._r)
    for r in runs[1:]:
        r._r.getparent().remove(r._r)


def set_cell(cell, text, blue_=False, blue=None):
    mark = blue if blue is not None else blue_
    ps = cell.paragraphs
    for extra in ps[1:]:
        extra._p.getparent().remove(extra._p)
    p = ps[0]
    if not p.runs:
        p.add_run(text)
    else:
        p.runs[0].text = text
        for r in p.runs[1:]:
            r._r.getparent().remove(r._r)
    if mark:
        globals()["blue"](p.runs[0]._r)


def table_like(index, head, rows):
    """A copy of table `index` (same columns and look) with these rows."""
    t = copy.deepcopy(TB[index]._tbl)
    trs = t.findall(qn("w:tr"))
    header, sample = trs[0], trs[1]
    for tr in trs[1:]:
        t.remove(tr)
    tbl = docx.table.Table(t, TB[index]._parent)
    for c, txt in zip(tbl.rows[0].cells, head):
        set_cell(c, txt)
    for row in rows:
        tr = copy.deepcopy(sample)
        t.append(tr)
        for c, txt in zip(docx.table._Row(tr, tbl).cells, row):
            set_cell(c, txt, blue=True)
    return t


def add_rows(index, rows):
    t = TB[index]._tbl
    sample = t.findall(qn("w:tr"))[-1]
    for row in rows:
        tr = copy.deepcopy(sample)
        t.append(tr)
        for c, txt in zip(docx.table._Row(tr, TB[index]).cells, row):
            set_cell(c, txt, blue=True)


def after(anchor, *els):
    """Insert elements after anchor (a paragraph, table or element) in order; return the last."""
    a = getattr(anchor, "_p", None)
    a = a if a is not None else getattr(anchor, "_tbl", None)
    a = a if a is not None else anchor
    for e in els:
        a.addnext(e)
        a = e
    return a


def before(anchor, *els):
    a = getattr(anchor, "_p", None)
    a = a if a is not None else getattr(anchor, "_tbl", None)
    a = a if a is not None else anchor
    for e in els:
        a.addprevious(e)


def next_table(p):
    el = p._p.getnext()
    while el is not None and el.tag != qn("w:tbl"):
        el = el.getnext()
    return el


B = lambda lead, text=None: make("bullet", text, lead) if text else make("bullet", lead)   # noqa: E731
T = lambda text: make("body", text)                                                         # noqa: E731

# ------------------------------------------------------------------ cover
set_text(para("Architecture v1.2"), "Architecture v1.4 — Neo4j + SCATS InfluxDB + TomTom + SCATS control files "
         "(subsystem status, strategic monitor, phase records), with Ranking rules")
set_text(para("Document version: 1.2"), "Document version: 1.4")
set_text(para("Date: 23 November 2026"), "Date: 18 December 2026")

# ------------------------------------------------------------------ 1
intro = para("This document specifies the design")
after(intro, T(
    "Version 1.4 (18 December 2026) describes the package of 18 December 2026; with the package of 8 December (v1.3) it adds the SCATS control files – each subsystem's control state (subsystem_status: "
    "marriage, link plan, offset, locks, operator commands) and its strategic approaches (strategic_monitor) – read "
    "from the SCATS store, the phase records of each site (site_phase), relations between measures (including "
    "vehicles not cleared in one green), an LLM-led diagnosis checked by code, strategic approaches named through "
    "the graph and the operational sheet, and a proposed InfluxDB storage for the control files (Section 11). None "
    "of these changes a category: the screening (Q1–Q3) and its six categories are as in v1.2."))
set_text(para("There are five kinds of data source"), "There are seven kinds of data source:")
arch = para("The archive (S3) keeps")
after(arch,
      B("The SCATS control files", "(new since v1.2): the minute files of subsystem_status and strategic_monitor in the "
        "SCATS store (S3 bucket scats-recent-signal), read into memory and condensed into a small index per day "
        "(Section 3.5)."),
      B("The SCATS operational sheets", "(new since v1.2): the configured layout of each site (arms, lanes, detectors, "
        "phases), read as the chatbot reads it, to name strategic approaches by arm (Section 3.6)."))

datamap = para("1.2 Data map")
set_text(datamap, "1.3 Data map")
before(datamap, make("h2", "1.2 What changed since v1.2 (packages of 8 and 18 December 2026)"), table_like(0, [
    "Area", "23 Nov 2026 (v1.2)", "18 Dec 2026 (v1.4)"], [
    ["SCATS control state", "subsystem_status in InfluxDB: degree of saturation, required and active cycle",
     "Also the full control state from the subsystem_status minute files: marriage, link plan, applied offset, "
     "subsystem plan, nominal cycle, locks, fixed time and operator commands, now and in the reference weeks "
     "(coordination.py)"],
    ["Strategic approaches", "None", "strategic_monitor minute files: which SA set the cycle, the site's SA lane "
     "saturation, split plans (strategic.py); SAs named by approach once the detector-to-SA file is configured"],
    ["Phase operation", "None", "InfluxDB site_phase: per phase how often it ran its full allotted time or gapped "
     "out, and its green, against the reference weeks (phase_ops.py)"],
    ["Relations", "None", "17 relations between measures (patterns.py), each supporting one reading with its own "
     "check: e.g. queue worse without more vehicles, saturation at 100 with the cycle below the required cycle, "
     "vehicles not cleared in one green (TomTom multi-stop share), a locked cycle, an operator command"],
    ["Readings", "Five", "Six: a capacity limit added (a queue from downstream, works, an incident or a cycle at "
     "its maximum)"],
    ["Diagnosis wording", "Code answer, LLM rewording", "LLM-led: the LLM diagnoses from numbered facts and the "
     "code's assessment; code checks every number, citation, cause word, length and coverage; one repair round; "
     "the code's answer when it still fails"],
    ["Reduced demand", "Read as demand only when volume rose", "A shorter cycle with lower volume is read as "
     "SCATS adapting to lower demand (the classification is unchanged: open item 10.1)"],
    ["Data sources", "InfluxDB, Neo4j, TomTom, package files, archive", "Also the SCATS store (S3) and the "
     "operational sheets; each is optional and the report states in one line when it has nothing for the period"],
]))

# ------------------------------------------------------------------ 2.1 modules, 2.2 files
add_rows(1, [
    ["patterns.py", "New. Relations between measures (Step 6b): each a fact, the reading it supports and its check."],
    ["coordination.py", "New. The subsystem's control state from the subsystem_status files for the period and the "
     "reference weeks; differences from the usual state (operator, held, coordination, changes, as usual)."],
    ["strategic.py", "New. Quarter-hour summary of strategic_monitor: the SA that set the cycle, the site's SA lane "
     "saturation, split plans."],
    ["phase_ops.py", "New. Phase runs from site_phase: full time, gap-out and green per phase, against usual."],
    ["scats_files.py, scats_s3.py", "New. The minute files (local folders or the SCATS store), condensed into a SQLite "
     "index per day; only the index is kept."],
    ["sa_mapping.py, operational_sheet.py", "New. Strategic approach names: detector-to-SA file, the graph's "
     "detector-to-link rule, else the arm on the site's operational sheet."],
    ["templates/d001_led.py", "New. LLM-led diagnosis: numbered facts, prompt, validation, coverage rules, one repair."],
])
add_rows(2, [
    ["SCATS_SA_DETECTOR_FILE (or rules scats_files.sa_detector_file)", "Detector-to-strategic-approach file from "
     "the SCATS configuration (format in Section 3.6); optional."],
    ["scats_index/ (SCATS_INDEX_DIR)", "The condensed daily index of the control files; rebuilt from the store when "
     "missing."],
])

# ------------------------------------------------------------------ 3.1, 3.2
add_rows(4, [["(r:Road)-[:HAS]->(d:Detector {intersect_id, detector_number, position})",
              "New use since v1.2: each link's active detectors at its lowest position (the stop line) name the link of "
              "a detector at the site – the chatbot's link rule (schema graph query detector_links)."]])
add_rows(5, [["Phase records", "scats / site_phase: CurrentPhase, CurrentPhaseInterval, ElapsedPhaseTime, "
              "RemainingPhaseTime, PhaseGappedStatus; tag SiteNo", "Per site, at each phase interval change",
              "D001 (phase operation)"]])

# ------------------------------------------------------------------ 3.4 -> 3.5, 3.6, join keys 3.7
sub = para("Subsystem state. subsystem_status for the period")
after(sub,
      B("Control state (new since v1.2).", "From the subsystem_status files: marriage, applied offset (on a married "
        "subsystem with a link site and a non-zero offset), link plan, subsystem plan, nominal cycle (as a range), "
        "lock and fixed-time flags and operator-applied values with their duration, for the period and each reference "
        "week. A lock or fixed-time flag counts as a difference only when it is not usual; plan selection is counted, "
        "not a change; only a marriage or divorce counts as a coordination change."),
      B("Strategic monitor (new since v1.2).", "Per quarter-hour: which SA set the subsystem cycle (and whether at this "
        "site, this subsystem or a married subsystem), the site's SAs with lane degree of saturation 100 or more, "
        "and the split plans."),
      B("Phase operation (new since v1.2).", "From site_phase: a phase ran its full time when the next phase started "
        "within 1.5 s of its allotted end (elapsed + remaining); PhaseGappedStatus = 1 means it ended early."))

joinkeys = para("3.5 Join keys")
set_text(joinkeys, "3.7 Join keys")
before(joinkeys,
       make("h2", "3.5 SCATS control files (new since v1.2)"),
       T("SCATS exports two kinds of minute file. Neither is in InfluxDB (only three subsystem_status fields are), so "
         "they are read from the SCATS store. The minutes a report needs are read into memory, condensed and dropped; "
         "only a small SQLite index per day is kept (scats_index/), and a minute already indexed is not read again."),
       table_like(6, ["Source", "Location and form", "Used for"], [
           ["subsystem_status", "s3://scats-recent-signal/subsystem-status/<local time>.json, one file a minute "
            "(about 3,900 subsystems, each reporting every 0.7 min, up to about 7 MB), flat, names in Melbourne time",
            "Control state and its usual value (coordination.py)"],
           ["strategic_monitor", "s3://scats-recent-signal/strategic-monitor/<local time>.json; per subsystem a "
            "Header, its SA and LK records and a SplitPlan; headers reach the files up to 14 minutes late",
            "Controlling SA, SA lane saturation, split plans (strategic.py)"],
           ["Local folders", "SCATS_SUBSYSTEM_STATUS_DIR, SCATS_STRATEGIC_MONITOR_DIR (day folders)",
            "Fallback when the store cannot be reached"],
       ]),
       B("Credentials.", "SCATS_S3_ACCESS_KEY_ID / SCATS_S3_SECRET_ACCESS_KEY (/ SCATS_S3_SESSION_TOKEN), so that the "
         "host's AWS_* keys (the chatbot's operational-sheet store) are not used for it; provided by the production "
         "team."),
       B("Gaps.", "Regions FT4 and SK2 send no strategic_monitor records; strategic_monitor starts on 20 Oct 2026; "
         "subsystem-status has missing days (e.g. 2–10 Dec 2026, Oct 2026, Apr 2026)."),
       B("Without them.", "The report says in one line that the source is not available for the period and that the "
         "diagnosis is made from the other data; relations that need the source are not made, the LLM receives no "
         "fact from it, and the category is unchanged."),
       make("h2", "3.6 Strategic approach names (new since v1.2)"),
       T("strategic_monitor names an approach by its SA number. The name comes from three pieces, as the chatbot's "
         "operational sheet joins arms to links:"),
       B("Detector → SA:", "the SCATS configuration file, one object per site: {\"SiteNo\", \"DetectorCount\", "
         "\"Detectors\": [{\"DetectorNo\", \"StrategicApproachNo\"}]} (SCATS_SA_DETECTOR_FILE)."),
       B("Detector → road link:", "the graph's rule (the chatbot's LINK_CYPHER): for each road link, its active "
         "detectors with position ≥ 0 in the link's region, kept at the link's lowest position (the stop line), "
         "name the link's detectors at the site. Detector.intersect_id is stored without the \"S\" prefix."),
       B("Detector → arm:", "the site's operational sheet (Detectors: DetectorNo → ArmNo, LaneNo), read with the "
         "backend's own OperationalSheetClient in production (as LinkSpeed.arm), or a local folder."),
       T("An SA is named by the report's approach name of the link most of its detectors sit on; when no link carries "
         "them (e.g. an arm without a matched link), by its arm on the sheet (\"Victoria Street (arm 3, W)\"; the "
         "sheet's angle runs clockwise from west); otherwise it keeps its number. Example, site 4388 Elizabeth St / "
         "Victoria St (sheet of 12 Dec 2026): 10 arms, 16 detectors, 5 of 10 arms matched to a link through their "
         "stop-line detectors; arm 10 carries detector 16 but no link, so an SA on detector 16 would read \"arm 10 (S)\". "
         "To confirm with the first file: whether StrategicApproachNo is the region-wide SA number of strategic_monitor "
         "(SALKNo) or a number local to the site."))
add_rows(7, [
    ["Subsystem (files)", "subsystem_status RegionNo + SubsystemNo ↔ the subsystem map's region_no + subsystem; "
     "strategic_monitor Region (name) + SubSystem"],
    ["Strategic approach", "strategic_monitor SALKNo ↔ detector-to-SA file ↔ detector ↔ link (graph rule) or arm "
     "(operational sheet)"],
    ["Phase letter (site_phase)", "site_phase CurrentPhase ↔ PerfApproach Phases"],
])

# ------------------------------------------------------------------ 4: overview, Step 6, 6b, 7, 9
set_text(para("Steps 6–9 (D001)."), "Steps 6–9 (D001). Evidence assembly, relations between measures, readings, "
         "LLM-led diagnosis and validation (code-written answer as the fallback).")
s6 = para("Control context and subsystem state (Section 3.4)")
s6x = after(s6,
            B("SCATS control files and phase records (new since v1.2).", "The control state, the strategic monitor and "
              "the phase operation of Section 3.4, each with its usual value where the reference weeks have it."),
            B("TomTom per approach (from Step 10).", "Delay, multi-stop share and queue against usual, used by the "
              "relations."))
s7 = para("Step 7 — Readings and strength")
before(s7,
       make("h3", "Step 6b — Relations between measures (new since v1.2)"),
       T("A review of 307 Red reports (24–29 Nov 2026) found that the sites worth an engineer's time were those whose "
         "measures moved against each other, and that separate facts hid them. patterns.py states each such relation "
         "as one fact with the reading it supports and a check that fits it. A relation needs every value it compares; "
         "a site without TomTom, link speed or control files simply has fewer."),
       table_like(6, ["Relation", "When (defaults in rules.json patterns, phase_ops)", "Reading"], [
           ["road_worse_without_demand", "Queue ≥ 1.5× and +50 m, or speed ≤ 0.75× usual, on an approach whose volume "
            "is at most 5% above usual", "capacity"],
           ["saturated_below_required", "DS ≥ 100 in half the records and the active cycle below the required cycle "
            "in half (plan when the cycle length was locked)", "capacity"],
           ["demand_reached_capacity", "Volume higher and queue ≥ 2× and +100 m or speed ≤ 0.7× usual", "demand"],
           ["green_failure", "TomTom multi-stop share ≥ 0.2 and ≥ usual + 0.1 from 10 vehicles (5 with a delay rise of "
            "15 s), or mean control delay ≥ the cycle: vehicles not cleared in one green", "capacity (demand with "
            "more volume)"],
           ["phases_saturated", "A serving phase newly at full time (≥ 90% of cycles, usually ≤ 50%) and none gapping "
            "out", "capacity (demand with more volume)"],
           ["queue_with_spare_green", "A road worse or green failure on an approach whose phases gap out in ≥ 50% of "
            "cycles: the queue is not from too little green", "capacity"],
           ["cycle_without_demand / cycle_held_below_required", "Cycle changed ≥ 15 s or 20% with DS unchanged; DS "
            "rose ≥ 10 with the cycle held below the required cycle", "plan"],
           ["green_against_group", "A phase group's green moved against its approaches' demand", "other_phases"],
           ["phase_not_run", "A phase usually run (≥ 5 times) ran at most once", "other_phases"],
           ["counts_vs_saturation / counts_vs_road", "Counts fell while the site's saturation rose; counts moved "
            "strongly while TomTom queue and delay moved the other way", "data"],
           ["operator_applied / control_held", "An operator command or applied value; a lock or fixed time not usual "
            "in the reference weeks", "plan"],
           ["coordination_not_usual / coordination_switched", "Marriage, link plan or offset unlike the usual state; "
            "a marriage or divorce inside the period", "plan"],
           ["cycle_set_elsewhere", "A married subsystem's cycle set by an SA elsewhere, when demand did not rise",
            "plan"],
       ]))
s7p = para("readings.readings() scores the five readings")
set_text(s7p, "readings.readings() scores the six readings of Section 6 from the evidence. Each point for or against "
         "carries a weight: 2 when it discriminates between readings, 1 when it restates a screening finding; each "
         "relation of Step 6b is a point for its reading, and a capacity, data or plan relation is a point against "
         "demand. Score = Σ weights for − Σ weights against. Strong: score 5 or more, nothing against and no tolerated "
         "detector; Moderate: 3 or more, or 2 with nothing against; Weak: the rest. A reading with no point for is "
         "left out. When the first two readings have the same strength and scores within 1, the answer says \"The "
         "evidence is close\". \"No approach carried more vehicles\" counts against demand except when the cycle was "
         "shorter with lower volume (SCATS adapting to lower demand).")
s9h = para("Step 9 — LLM wording and validation")
set_text(s9h, "Step 9 — LLM-led diagnosis and validation (changed since v1.2)")
s9p = para("The LLM receives the evidence JSON and the code-written answer.")
set_text(s9p, "rules.d001.mode \"llm_led\": the LLM receives the site's facts as a numbered list (E1, E2 …: "
         "findings, quarter-hours, relations, control state, strategic monitor, phase operation, TomTom against usual, "
         "recurrence, \"Within usual\" facts) and the code's assessment, and writes what the data show, the most "
         "likely reading with its reasoning, up to two other readings and up to three checks, citing the facts. The "
         "code then checks the answer (Section 8); one repair round is allowed with the problems listed; if it still "
         "fails, the code-written answer of Step 8 is shown and the rejection is recorded. The labels and the strength "
         "are added by code.")
after(s9p,
      B("Coverage rules.", "The answer must give the cycle against its usual value when the cycle is abnormal; must "
        "give another reading when an approach rose 30% or more and the main reading is not demand; and must name an "
        "operator-applied or held setting as the main or another reading."),
      B("Length.", "What the data show at most 3 sentences and about 70 words (tolerance 1.6); reasoning 2 sentences "
        "and 60 words; another reading 25 words; a check 40 words (tolerance 1.4)."))

# ------------------------------------------------------------------ 5.4
s6h = para("6. Readings Catalogue")
before(s6h, make("h2", "5.4 Rules added since v1.2"), table_like(10, ["Key", "Value", "Meaning"], [
    ["patterns.volume_not_higher_pct", "5", "\"Did not rise\": at most 5% above usual"],
    ["patterns.queue_ratio, queue_rise_m, speed_ratio", "1.5, 50, 0.75", "Road worse on an approach"],
    ["patterns.capacity_queue_ratio, capacity_queue_rise_m, capacity_speed_ratio", "2.0, 100, 0.7", "Extra demand "
     "reached the approach's capacity"],
    ["patterns.saturated_share, below_required_share, ds_rise", "0.5, 0.5, 5", "Saturated with the cycle below the "
     "required cycle"],
    ["patterns.multi_stop_rate, multi_stop_rise, multi_stop_min_vehicles(_with_delay), multi_stop_delay_rise_s, "
     "delay_over_cycle", "0.2, 0.1, 10 (5), 15, 1.0", "Vehicles not cleared in one green"],
    ["phase_ops.relations, slack_s, min_cycles, full_share, usual_full_max, gapped_share", "true, 1.5, 5, 0.9, 0.5, "
     "0.5", "Phase operation and its two relations (relations false keeps the statement and the fact)"],
    ["coordination.min_coverage, married_change, offset_change_s, locked_share", "0.5, 0.5, 5, 0.5", "Control-state "
     "differences from usual"],
    ["strategic.min_reports, saturated_share", "10, 0.5", "Strategic monitor summary and saturated SAs"],
    ["scats_files.s3.bucket, prefix, day_folder, keep_files", "scats-recent-signal, subsystem-status / "
     "strategic-monitor, \"\" (flat), false", "The SCATS store; only the index is kept"],
    ["scats_files.minutes_before, minutes_after, state_valid_minutes", "16, 2, 15", "Files read around a period"],
    ["d001.mode", "llm_led", "The LLM writes the diagnosis from numbered facts; code checks it"],
]))

# ------------------------------------------------------------------ 6
set_text(para("A Red site's findings admit several readings."), "A Red site's findings admit several readings. The "
         "diagnosis is a differential diagnosis: a fixed catalogue of six readings, each scored from the site's own "
         "data, ranked by the evidence. A reading is never stated as a proven cause.")
set_text(para("6.1 The five readings"), "6.1 The six readings")
add_rows(13, [["capacity", "a capacity limit (a queue from downstream, works, an incident or a cycle at its maximum)",
               "Throughput limited by something other than demand (new since v1.2)", "Check whether the queue reached "
               "back from the downstream junction, any works, lane closure or incident, and whether the phases ran to "
               "their maximum; review the coordination with the downstream site if it recurs"]])

# ------------------------------------------------------------------ 8
s8 = para("Every run and diagnosis records its configuration snapshot")
after(s8,
      B("LLM-led answers (since v1.2) are checked like the worded ones:", "valid JSON, every cited fact exists, each part "
        "cites a fact, every number is in the facts, no cause words, no forbidden wording, a known reading, at most "
        "two other readings and three checks starting with an allowed verb, the lengths, and the coverage rules of "
        "Step 9. A failed answer gets one repair round, then the code's answer."),
      B("Optional sources stay optional:", "the control files, strategic monitor, phase records and operational "
        "sheet add facts and relations only when they have data for the period; a missing source is stated, never "
        "inferred, and no category depends on them."))

# ------------------------------------------------------------------ 9
add_rows(17, [
    ["9", "The SCATS control files have gaps by region (no strategic_monitor in FT4 and SK2) and by time (missing "
     "days in the store).", "Stated in one line; the diagnosis uses the other data."],
    ["10", "The SCATS store needs credentials of its own in the host.", "SCATS_S3_* keys (production team)."],
    ["11", "Strategic approaches are named by number until the detector-to-SA file is configured.", "The graph rule "
     "and the operational sheet name them as soon as the file is set (Section 3.6)."],
    ["12", "site_phase can hold the same record under two Region tags (Melbourne and Geelong).", "Only the "
     "configured region is read."],
    ["13", "A uniform reduction in demand that SCATS followed is classified Red.", "Read as demand in the report; "
     "the classification is open item 10.1."],
])

# ------------------------------------------------------------------ 10, 11, 12
last = d.element.body.findall(qn("w:tbl"))[-1]
sect = d.element.body.find(qn("w:sectPr"))
new = [
    make("h1", "10. Open Items for the Methodology Owner"),
    make("h2", "10.1 Reduced demand classified as Red"),
    T("The screening flags a volume outside its normal range in either direction, and Q1 and Q3 together make a site "
      "Red. When demand falls across the network, SCATS shortens the cycle and moves green with it, so the same site "
      "shows an abnormal volume (lower) and an abnormal signal operation (shorter cycle, other shares) at once and is "
      "classified Red, although road users are not worse off. The intended direction is that a reduction in demand "
      "that SCATS followed is not Red; it is recorded here for decision and not yet applied."),
    table_like(9, ["Period (2026)", "Red sites", "Red with lower / higher volume", "Red with a shorter cycle"], [
        ["Thu 26 Nov 08:00–08:30", "63", "24 / 36", "4"],
        ["Sat 28 Nov 20:00–20:30", "125", "99 / 12", "53"],
        ["Mon 14 Dec 08:00–08:30", "249", "226 / 5", "61"],
        ["Tue 15 Dec 08:00–08:30", "346", "304 / 8", "151"],
        ["Wed 16 Dec 08:00–08:30", "325", "284 / 6", "141"],
    ]),
    T("Table 10.1 – Red sites by the direction of their first volume finding (rank runs of 17 Dec 2026). The term-day "
      "reference weeks of mid-December mornings are November term weeks; the last week of the school year (Year 12 "
      "finished, some schools closed early) has less morning demand. Midday and afternoon periods of the same days do "
      "not show the shift."),
    T("Example: SCATS 361 Gallaghers Road / High Street Road, Tue 15 Dec 2026 08:00–08:30 – every approach below usual "
      "(High Street Road [E] 200 against 302 veh/30 min, [W] 812 against 1016, Gallaghers Road [N] 161 against 261), "
      "the cycle 92.7 s against 118.2 s with the active cycle following the required cycle, link speeds usual or "
      "faster, coordination as usual. The report now reads it as a response to demand (Strong); before 17 Dec it read "
      "a local controller response (Weak)."),
    B("Direction rule:", "whether a volume finding counts towards Red only when it is higher than usual (or lower on "
      "one approach while another is higher), so that a uniform reduction is at most Amber or Normal."),
    B("A harmless reduction:", "every assessed approach lower or within range; the cycle shorter or within range with "
      "the active cycle following the required cycle; road users not worse (TomTom delay and queue within range, link "
      "speed within 10% of usual or faster); no lock, fixed time or operator command and coordination as usual."),
    B("A reduction that stays Red:", "lower volume with a longer queue or lower speed on the same approach "
      "(road_worse_without_demand), a phase not run, a detector that stopped counting (Q2), a lock or an operator "
      "command."),
    B("Calendar:", "whether the last school week before the summer holidays and other known low-demand days are "
      "compared with matching days (school matching separates term and holiday days; the end-of-year week is a term "
      "week)."),
    B("Where:", "in the screening (rules q1/q3), so that the map and the ranking change, not only the wording."),
    B("Evidence still to gather:", "the same count for the first weeks of the summer holidays and for public "
      "holidays, and the share of such sites an engineer would still want to see."),
    make("h2", "10.2 A strong count change with usual road data"),
    T("SCATS 777 Bayswater Road / Mountain Highway / Scoresby Road, Mon 14 Dec 2026 20:00–20:30: Bayswater Road [S] "
      "counted 1,180 veh/30 min against a usual 301 while link speeds were within 10% of usual, and the site was Red or "
      "Amber in all four previous weeks at this time. The report reads a response to demand (Strong). A count four "
      "times usual with unchanged road data, recurring, points rather to the detectors or the lane assignment; a "
      "relation for this case (data reading) is proposed, to be decided after the site's other weeks are checked."),
    make("h2", "10.3 Phase-operation relations"),
    T("phases_saturated and queue_with_spare_green were added on 16 Dec 2026 and behaved as intended in the December "
      "validation (Section 12): not made where a phase is always at full time (4951, 4506), made where a phase newly "
      "ran full (5092) or gapped out under a queue (2606, 2500). They stay on (phase_ops.relations) and are reviewed "
      "on more cases; switching them off keeps the phase statement and the fact."),
    make("h1", "11. Proposed InfluxDB Storage for the SCATS Control Files"),
    T("Reading the minute files from the store takes time and credentials. If the fields below are written to "
      "InfluxDB, the diagnosis reads them like site_phase (schema.json) and the store stays the fallback. The fields "
      "are those the code uses; nothing else is needed."),
    make("h2", "11.1 subsystem_status – control state"),
    T("Extend the existing measurement scats / subsystem_status (tags Region, RegionNo, SubsystemNo, CriticalSite), "
      "which today holds DegreeOfSaturation, RequiredCycleLength and ActiveCycleLength:"),
    table_like(6, ["Fields", "Priority", "Used for"], [
        ["MarriageDivorceStatus", "Required", "Marriage and divorce (coordination_switched, coordination_not_usual)"],
        ["LinkPlanSite, LinkPlanOffset, LinkPlanPhase", "Required", "Applied offset and its reference site"],
        ["ActiveLinkPlan, ActiveSubsystemPlanNo", "Required", "Plan differences from usual"],
        ["NominalCycleLength", "Required", "Nominal cycle range"],
        ["LockFlag of CycleLength, SubsystemPlan, LinkPlan, Offset, Marriage; FixedTimeFlag of each",
         "Required", "Held settings (control_held)"],
        ["UserAppliedCycleLength, …SubsystemPlan, …LinkPlan, …LinkPlanOffset, …MarriageDivorce, …FixedTimePlan, each "
         "with its Duration", "Required", "Operator commands and applied values (operator_applied)"],
        ["VotedLinkPlan, VotedSubsystemPlan, MarriageDivorceVote, FallbackTime, TrimFlags", "Useful",
         "Plan selection counts, fallback"],
    ]),
    T("About 3,900 subsystems report every 0.7 minute (about 10 million records a day). Writing a record when the "
      "control state changes, plus one every 5 minutes, keeps the series small and loses nothing the code uses (the "
      "code itself condenses the files into runs of equal state)."),
    make("h2", "11.2 strategic_monitor – strategic approaches"),
    table_like(6, ["Measurement and tags", "Fields", "Used for"], [
        ["strategic_subsystem: Region, SubsystemNo (per minute)", "DS, ActualCycleTime, Married, SACrlCycleTime (the "
         "SA that set the cycle), split plan shares phase_a … phase_g (%)", "Controlling SA, subsystem saturation, "
         "split plans"],
        ["strategic_approach: Region, SubsystemNo, SiteNo, SALKNo (per minute)", "Highest lane DS, lanes at DS 100 or "
         "more, PhaseTime, Phases (string), SAContributes", "Saturated SAs of the site"],
        ["scats-aggregation 15-minute aggregates (MinutesPast = 15)", "Per SA: reports, highest DS, share of reports "
         "at 100 or more, mean; per subsystem: mean DS, mean cycle, married share, cycle-setting counts per SA",
         "Everything the report uses, in the form of the existing KPIs"],
    ]),
    B("Timing:", "headers reach the files up to 14 minutes late, so a quarter-hour is final 15 minutes after it ends."),
    B("Split plans:", "the first value carries a flag (128) and phase A's share; subtract 128."),
    B("Time and regions:", "file names are Melbourne time; FT4 and SK2 send no strategic_monitor records."),
    B("Duplicates:", "as in site_phase, a record may come under two Region tags; write one."),
    B("Static mapping:", "the detector-to-SA table does not change with time and belongs with the configuration "
      "(Neo4j or a file), not in InfluxDB."),
    make("h1", "12. Validation in December 2026"),
    T("Periods were chosen where both control files cover the period with no gap over 5 minutes and at least 2 "
      "reference weeks (main.py scats-s3 --periods): 37 periods from 25 Nov to 16 Dec 2026. All 37 were ranked and "
      "scanned for approaches whose mean control delay reached the cycle (1,204 approaches, 50 at Red sites); 16 sites "
      "were reported, chosen by type."),
    table_like(9, ["Site", "Period", "Leading reading", "What the control files added"], [
        ["5092", "Wed 25 Nov 20:00", "capacity, Strong", "Married for 30 of 30 minutes (usually not), nominal cycle "
         "130 s against 90 s: explains the cycle; phase A newly at full time"],
        ["4001", "Wed 25 Nov 20:00", "plan, Moderate", "Subsystem plan 4 (usual 1), cycle 36–70 s (usual 94–99 s); "
         "before the files it read a local controller response"],
        ["3393", "Sat 12 Dec 12:00", "plan, Strong", "Cycle locked at 120 s against 139.7 s required (usual 160 s), "
         "divorced and marriage locked"],
        ["3408", "Sat 12 Dec 12:00", "plan, Moderate", "Divorced at 12:02, married at 12:26"],
        ["4477", "Mon 14 Dec 17:00", "plan, Moderate", "Divorced at 17:09, married at 17:27, cycle 51–120 s"],
        ["4506", "Wed 16 Dec 17:00", "capacity, Moderate", "Operator command on the link plan from 17:06 (another "
         "reading)"],
        ["361", "Tue 15 Dec 08:00", "demand, Strong", "Coordination as usual; lower demand followed by SCATS"],
        ["4881", "12–13 Dec", "(Amber, not Red)", "Always saturated: no false Red"],
    ]),
    T("All 20 Red reports were written by the LLM and passed the checks (one needed the repair round in an earlier "
      "run). The control files changed the leading reading at 4001, 3393, 3408 and 4477, and added the explanation of "
      "the cycle at 5092."),
]
a = last
for e in new:
    a.addnext(e)
    a = e

# ------------------------------------------------------------------ queue: two sources; Figure 1 redrawn
set_text(para("TomTom provides road-user measures"), "TomTom provides road-user measures: link speed, delay and stops "
         "stored in InfluxDB, and queue length, now from two sources: the Junction Analytics archive API (read by "
         "the code today) and InfluxDB, where it is now also stored (the code reads it once its measurement and "
         "fields are in schema.json; the API stays the fallback).")
for row in TB[6].rows:
    if row.cells[0].text == "Queue length":
        set_cell(row.cells[1], "Two sources: Junction Analytics archive API, per minute and approach (TOMTOM_API_KEY; "
                 "read today); InfluxDB (now also stored; read once its measurement and fields are set in "
                 "schema.json, the API then the fallback)", blue=True)
chg = d.tables[1]
tr = copy.deepcopy(chg.rows[-1]._tr)
chg._tbl.append(tr)
for c, txt in zip(docx.table._Row(tr, chg).cells, ["TomTom queue", "Junction Analytics archive API only",
                                                  "Two sources: the API and InfluxDB (InfluxDB to be connected once "
                                                  "its measurement name is confirmed; the API stays the fallback)"]):
    set_cell(c, txt, blue=True)
from PIL import Image
w, h = Image.open(FIG).size
blip = next(d.element.body.iter(qn("a:blip")))
d.part.related_parts[blip.get(qn("r:embed"))]._blob = open(FIG, "rb").read()
drawing = blip
while drawing.tag != qn("w:drawing"):
    drawing = drawing.getparent()
WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
for ext in list(drawing.iter(WP + "extent")) + list(drawing.iter(qn("a:ext"))):
    if ext.get("cx"):
        ext.set("cy", str(int(int(ext.get("cx")) * h / w)))

# Word refreshes the table of contents on opening
st = d.settings.element
if st.find(qn("w:updateFields")) is None:
    u = st.makeelement(qn("w:updateFields"), {qn("w:val"): "true"})
    later = [st.find(qn("w:" + k)) for k in ("hdrShapeDefaults", "footnotePr", "endnotePr", "compat", "docVars",
                                              "rsids", "mathPr", "attachedSchema", "themeFontLang",
                                              "clrSchemeMapping", "decimalSymbol", "listSeparator")]
    later = [x for x in later if x is not None]
    if later:
        later[0].addprevious(u)
    else:
        st.append(u)
d.core_properties.revision = (d.core_properties.revision or 0) + 1
d.save(OUT)
print("saved", OUT)
