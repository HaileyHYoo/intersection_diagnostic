"""Local command line for Intersections Diagnostics V1.

    python main.py demo [--serve]                    synthetic network: screen, check, export map
    python main.py inspect --site 4397 [--end ...]   check the live feeds for one site
    python main.py screen [--end 2026-10-27T08:30]   screen the network (latest completed period by default)
    python main.py diagnose --run ID --site 4397     D001 + D002 report for a Red site
    python main.py summary [--run ID]                why sites got their category (stored run)
    python main.py map [--fake]                      local map viewer (http://127.0.0.1:8765)
    python main.py export-html --run ID --out out/map.html
    python main.py baseline [--start 2026-10-30] [--days 7]   weekly baseline job (+ weekly baseline snapshot)
    python main.py archive --run ID                  write a run's screening JSON log if it is missing
    python main.py contract-check [--run ID]         validate a stored run against the production contract
    python main.py contract-report --site 1037       the SiteReport the production page receives (JSON + page view)
    python main.py audit-reports --end "AM peak=2026-11-10T08:30" ...   every Red/Amber report of several periods
    python main.py rank --end "AM peak=2026-11-10T08:30" ...   screening only and the ranking of Red / Amber sites
    python main.py green-failure-scan --end "0800=2026-11-24T08:30" [--report]   delay longer than the cycle, network-wide
    python main.py bundle-report out/report_audit/<folder> [--amber]   the audit folder in one HTML file, to send
    python main.py examples [--run ID | --end ...]   example outputs per category (Markdown + HTML) for review
    python main.py queue-probe --site 719 --end 2026-11-02T15:30   which TomTom queue-archive request works
    python main.py audit --end 2026-10-30T15:30      Q1-Q3 input audit: problem types with example intersections (read only)
    python main.py stats --end 2026-10-30T15:30      every check counted on its own for every site (no gates), JSON + CSV
    python main.py export-run --run ID               the run's screening log and baseline snapshot as plain JSON files
    python main.py kpi-check --site 707 --end 2026-10-30T15:30 [--references 3]   every stored PerfKpi/PerfApproach field
    python main.py tomtom-check --site 4397 --end 2026-11-10T08:30      TomTom delay, queue and speed, now and usual
    python main.py subsystem-check --site 4864 --end 2026-11-10T08:30   subsystem_status fields and SCATS measurements
    python main.py measure-check --site 4864 --end 2026-11-10T08:30     unused SCATS measurements: keys and the site's records
    python main.py scats-profile --kind subsystem_status --date 2026-11-26 [--every 5]   value summary of the SCATS files
    python main.py scats-files --date 2026-11-26    which SCATS folders and files are found for a day
    python main.py scats-index --date 2026-11-26 [--to 2026-11-30]   condensed index of the subsystem_status files
    python main.py coordination-check --site 4449 --end 2026-11-26T08:30   the subsystem's control state from the files
    python main.py site-history --site 4397 --from 2026-10-01 --to 2026-10-31   categories over screened periods
    python main.py watch                             (later extension) screen every new period as it completes
    python main.py backfill --from ... --to ...      (later extension) screen past periods one by one

Every completed screening writes one JSON log, and every baseline it uses is in that week's baseline
snapshot, under DIAGNOSTICS_ARCHIVE (a folder or s3://bucket/prefix; default: "archive" next to the database).

Times without an offset are Melbourne local time. Connections come from .env (see .env.example).
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def load_env(path: str | None) -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(Path(path) if path else ROOT / ".env")


def make_llm(args):
    if getattr(args, "no_llm", False):
        return None
    from diagnostics.llm import LLMUnavailable, OpenAIChat
    from diagnostics.settings import connection_env
    env = connection_env()
    try:
        return OpenAIChat(env["openai_api_key"], env["openai_model"])
    except (LLMUnavailable, ImportError) as exc:
        print(f"LLM wording off ({exc}); reports are written by code.")
        return None


def make_service(args, fake: bool = False, scenario_end=None):
    from diagnostics.archive import open_archive
    from diagnostics.service import DiagnosticsService
    from diagnostics.settings import Settings
    from diagnostics.store import SQLiteStore
    settings = Settings()
    if fake:
        from diagnostics.local.fake import FakeSource
        source = FakeSource(settings.rules, settings.schema, scenario_end, n_sites=args.sites)
        db = args.db or str(ROOT / "out" / "demo.sqlite3")
        archive = open_archive(str(Path(db).parent / "demo_archive"))      # never mixed with live records
    else:
        from diagnostics.sources.live import LiveSource
        source = LiveSource(settings)
        db = args.db or settings.db_path
        settings.db_path = db
        archive = open_archive(settings.archive_location)
    Path(db).parent.mkdir(parents=True, exist_ok=True)
    return DiagnosticsService(source, settings, SQLiteStore(db), make_llm(args), archive=archive)


def print_counts(view: dict) -> None:
    print(f"Run {view['run_id']} ({'cached' if view['cached'] else 'new'})  {view['period']['local']}")
    for key, label in view["categories"].items():
        print(f"  {label:40} {view['counts'].get(key, 0):5}")
    for n in view["notes"]:
        print("  note:", n)


def cmd_demo(args):
    from diagnostics.local.viewer import export_html, serve
    from diagnostics.timewin import period_ending
    from diagnostics.settings import load_rules
    end = args.end or "2026-10-27T08:30"
    period = period_ending(end, load_rules())
    svc = make_service(args, fake=True, scenario_end=period.end)
    view = svc.screen(end, force=True)
    print_counts(view)
    expected = svc.source.expected()
    wrong = [(s["site"], expected[s["site"]], s["category"]) for s in view["sites"] if expected[s["site"]] != s["category"]]
    print(f"Synthetic scenarios: {len(view['sites']) - len(wrong)}/{len(view['sites'])} classified as built"
          + ("" if not wrong else f"; mismatches {wrong}"))
    reds = [s["site"] for s in view["sites"] if s["category"] == "red"]
    if reds:
        report = svc.diagnose(view["run_id"], reds[0], reuse=False)
        print("\n" + report["report"]["markdown"])
    path = export_html(svc, view["run_id"], args.out or ROOT / "out" / "demo_map.html")
    print(f"\nMap (evidence only): {path}")
    if args.serve:
        serve(svc, port=args.port)
    return 1 if wrong else 0


def cmd_inspect(args):
    from diagnostics.local import inspect_data
    from diagnostics.settings import Settings
    from diagnostics.sources.live import LiveSource
    settings = Settings()
    source = LiveSource(settings)
    report = inspect_data.inspect(source, settings, args.site, args.end, args.hours)
    print(inspect_data.summary(report))
    if args.history:
        report["history"] = inspect_data.history(source, settings, args.site, args.end)
        print(inspect_data.history_text(report["history"]))
    print("Saved:", inspect_data.save(report, args.out_dir))


def cmd_screen(args):
    import time
    svc = make_service(args)
    started = time.monotonic()
    view = svc.screen(args.end, force=args.force)
    print_counts(view)
    print(f"  took {time.monotonic() - started:.0f} s")
    if args.json:
        Path(args.json).write_text(json.dumps(view, indent=2, default=str), encoding="utf-8")
        print("Saved:", args.json)


def cmd_diagnose(args):
    svc = make_service(args)
    result = svc.diagnose(args.run, args.site, reuse=not args.fresh)
    if result["mode"] == "report":
        print(result["report"]["markdown"])
    else:
        print(json.dumps(result["site"], indent=2, default=str))


def cmd_summary(args):
    from diagnostics.local import summary
    svc = make_service(args, fake=args.fake)
    run_id = args.run or next((r["run_id"] for r in svc.store.list_runs(50) if r["status"] == "complete"), None)
    if not run_id:
        print("No complete screening run in the store; run `python main.py screen` first.")
        return 1
    result = summary.summarise({**svc.store.get_run(run_id)["payload"], "run_id": run_id})
    print(summary.text(result))
    print("Saved:", summary.save(result, args.out_dir))


def cmd_map(args):
    from diagnostics.local.viewer import serve
    scenario = None
    if args.fake and args.end:
        from diagnostics.settings import load_rules
        from diagnostics.timewin import period_ending
        scenario = period_ending(args.end, load_rules()).end
    serve(make_service(args, fake=args.fake, scenario_end=scenario), port=args.port)


def cmd_export(args):
    from diagnostics.local.viewer import export_html
    print("Saved:", export_html(make_service(args), args.run, args.out))


def cmd_baseline(args):
    svc = make_service(args)
    start = date.fromisoformat(args.start) if args.start else datetime.now().date()
    days = [start + timedelta(days=i) for i in range(args.days)]
    n = svc.refresh_baselines(days, progress=lambda d, c: print(f"  {d}: {c} baselines"))
    print(f"Stored {n} baselines ({svc.settings.baseline_version}).")


def cmd_examples(args):
    from diagnostics import tomtom_map
    from diagnostics.local import examples
    from diagnostics.settings import package_file
    svc = make_service(args, fake=args.fake)
    if args.end:
        run_id = svc.screen(args.end)["run_id"]
    else:
        run_id = args.run or next((r["run_id"] for r in svc.store.list_runs(50) if r["status"] == "complete"), None)
    if not run_id:
        print("No complete screening run in the store; run `python main.py screen` first or pass --end.")
        return 1
    mapped = {s for s, m in tomtom_map.load(str(package_file(svc.settings.schema["tomtom_mapping"]["file"]))).items()
              if m.get("uuid")} if not args.fake else None
    text = examples.build(svc, run_id, red=args.red, sites=args.site, tomtom_sites=mapped, synthetic=args.fake)
    print("Saved:", examples.save(text, run_id, args.out_dir))
    print("Saved:", examples.save_html(text, run_id, args.out_dir))


def cmd_queue_probe(args):
    """Tries the queue-archive request variants for one site and period and shows which return queue rows,
    so the TOMTOM_QUEUE_* settings are set from evidence (as the chatbot's probe_queue_archive.py):
    the daily archive (from/to) and the hourly archive (day/hour[/quarterHour], archiveType LIVE/HISTORICAL)."""
    import urllib.parse
    import zipfile
    from datetime import timedelta
    from diagnostics.settings import Settings
    from diagnostics.sources.base import DataUnavailable
    from diagnostics.sources.live import LiveSource
    from diagnostics.sources.tomtom_queue import download, parse_archive
    from diagnostics.timewin import period_ending
    settings = Settings()
    source = LiveSource(settings)
    period = period_ending(args.end, settings.rules)
    uuid = source.tomtom_mapping(args.site)["uuid"]
    if not uuid:
        print(f"Site {args.site} has no TomTom junction in the mapping file.")
        return 1
    spec = settings.schema["tomtom_queue"]
    daily = spec["url_template"].replace("{junction_uuid}", urllib.parse.quote(uuid, safe=""))
    hourly = daily.replace("/data/flat/daily", "/data/flat/hourly")

    def attempt(url, params):
        try:
            blob = download(url, params)
        except DataUnavailable as exc:
            return str(exc)
        try:
            rows = parse_archive(blob, spec)
        except (zipfile.BadZipFile, DataUnavailable) as exc:
            text = blob[:160].decode("utf-8", "replace").replace("\n", " ")
            return f"returned {len(blob)} bytes, not a queue archive ({type(exc).__name__}): {text}"
        inside = [r for r in rows if period.start < r["time"] <= period.end]
        span = f"{min(r['time'] for r in rows):%m-%d %H:%M}..{max(r['time'] for r in rows):%m-%d %H:%M} UTC" if rows else "-"
        return f"OK: {len(rows)} rows ({span}), {len(inside)} in the period"

    day = period.day
    print(f"Site {args.site}, junction {uuid}, period {period.label()} ({period.start:%Y-%m-%d %H:%M}-{period.end:%H:%M} UTC)")
    if args.arrival:
        return _arrival_probe(uuid, period, args)
    print("\nDaily archive (.../data/flat/daily)")
    for first, last in ((day, day), (day - timedelta(days=1), day)):
        params = {"from": first.isoformat(), "to": last.isoformat()}
        print(f"  {params}  ->  {attempt(daily, params)}")
    print("\nHourly archive (.../data/flat/hourly)")
    utc, local = period.start, period.local_start
    for zone, t in (("UTC", utc), ("Melbourne", local)):
        for kind in ("LIVE", "HISTORICAL"):
            for quarter in (None, t.minute // 15):
                params = {"day": t.date().isoformat(), "hour": t.hour, "archiveType": kind}
                if quarter is not None:
                    params["quarterHour"] = quarter
                print(f"  {zone:9} {params}  ->  {attempt(hourly, params)}")
    print("\nSend this output back; the working variant becomes the setting for recent and older periods.")


def _arrival_probe(uuid, period, args):
    """The raw-data arrival-times archive (hourly; day/hour/quarterHour/archiveType as the chatbot's
    fetch_tomtom_archive.py), saved as received, to see whether it holds a queue length at all."""
    import json
    import urllib.parse
    from diagnostics.sources.base import DataUnavailable
    from diagnostics.sources.tomtom_queue import download
    url = ("https://api.tomtom.com/junction-analytics/junctions/1/archive/" + urllib.parse.quote(uuid, safe="")
           + "/raw-data/arrival-times/hourly")
    start = period.start
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for kind in ("LIVE", "HISTORICAL"):
        params = {"day": start.strftime("%Y-%m-%d"), "hour": start.hour, "quarterHour": start.minute // 15, "archiveType": kind}
        try:
            blob = download(url, params)
        except DataUnavailable as exc:
            print(f"  arrival-times {kind:10} {params}: {exc}")
            continue
        path = out / f"arrival_{args.site}_{start:%Y%m%dT%H%M}Z_{kind}.bin"
        path.write_bytes(blob)
        text = blob[:200000].decode("utf-8", "replace")
        try:
            data = json.loads(blob)
            keys = list(data)[:15] if isinstance(data, dict) else f"list of {len(data)}"
        except ValueError:
            keys = "not JSON (first bytes: " + repr(blob[:12]) + ")"
        print(f"  arrival-times {kind:10} {params}: OK {len(blob)} bytes, top-level {keys}, "
              f"mentions queue: {'queue' in text.lower()}  -> saved {path}")
    print("Send the saved file(s); they hold no API key.")


def cmd_audit_reports(args):
    """Every Red report and Amber evidence page of several periods, with an index for a full review."""
    from diagnostics.local import report_audit
    svc = make_service(args, fake=args.fake)
    periods = report_audit.parse_periods(args.end)
    if args.llm_diagnosis and svc.llm is None:
        print("--llm-diagnosis needs the LLM (OPENAI_API_KEY and OPENAI_MODEL in .env).")
        return 1
    batch = report_audit.run(svc, periods, args.out_dir, amber_speed=not args.no_amber_speed, resume=args.resume,
                             rescreen=args.rescreen, persistence=args.persistence, llm_diagnosis=args.llm_diagnosis,
                             only=args.only)
    print("Saved:", batch)
    return 0


def cmd_green_failure_scan(args):
    """Every TomTom approach whose mean control delay is longer than the cycle, with the site's category; --report
    also writes the audit reports of the sites found."""
    from diagnostics.local import green_failure_scan as gfs, report_audit
    if args.reclassify:
        print("Rewritten:", gfs.reclassify(args.reclassify))
        return 0
    if not args.end:
        raise SystemExit("--end is needed (or --reclassify <scan folder>).")
    svc = make_service(args)
    periods = report_audit.parse_periods(args.end)
    rows = gfs.scan(svc, periods, ratio=args.ratio, usual=not args.no_usual)
    folder = gfs.save(rows, args.ratio, periods, args.out_dir)
    print("Saved:", folder)
    sites = sorted({r["site"] for r in rows}, key=lambda x: int(x) if x.isdigit() else x)
    if args.report and sites:
        print(f"Reports of the {len(sites)} sites found:")
        batch = report_audit.run(svc, periods, folder, only=sites)
        print("Saved:", batch)
    elif sites:
        print("Sites found:", " ".join(sites))
    return 0


def cmd_bundle_report(args):
    """Everything of a report-audit folder in one self-contained HTML file."""
    from diagnostics.local import bundle
    path = bundle.save(args.folder, amber=args.amber, out=args.out)
    print(f"Saved: {path} ({path.stat().st_size / 1e6:.1f} MB)")
    return 0


def cmd_rank(args):
    """Screening only (no LLM) and the ranking within Red and Amber, for review."""
    from diagnostics.local import rank_run, report_audit
    args.no_llm = args.no_llm or not args.reports          # the LLM is used only for the reports of the top sites
    svc = make_service(args, fake=args.fake)
    batch = rank_run.run(svc, report_audit.parse_periods(args.end), args.out_dir, top=args.top,
                         persistence=not args.no_persistence, rescreen=args.rescreen, report_top=args.reports)
    print("Saved:", batch)
    return 0


def cmd_compare_runs(args):
    """Category of every site in two runs of the same period (e.g. default against --switches all)."""
    from diagnostics.local import compare_runs
    svc = make_service(args)
    path = compare_runs.write(svc, args.run[0], args.run[1], args.out_dir)
    print("Saved:", path)
    return 0


def cmd_contract_report(args):
    """The production contract's SiteReport for Red/Amber sites of a stored run, as JSON and as a page view."""
    from diagnostics.local import contract_view
    svc = make_service(args, fake=args.fake)
    run_id = args.run or next((r["run_id"] for r in svc.store.list_runs(50) if r["status"] == "complete"), None)
    if not run_id:
        print("No complete screening run in the store; run `python main.py screen` first.")
        return 1
    for site in args.site:
        try:
            report = contract_view.site_report(svc, run_id, site)
        except Exception as exc:  # noqa: BLE001 - e.g. a Normal or Grey site has no report
            print(f"SCATS {site}: no SiteReport ({exc})")
            continue
        wording = contract_view.wording(svc, report)
        for key, w in wording.items():
            print(f"SCATS {site} {key}: written by {w['generated_by']}"
                  + (f"; LLM answer rejected: {w['rejected']}" if w["rejected"] else ""))
        for path in contract_view.save(report, run_id, args.out_dir, wording):
            print("Saved:", path)
    return 0


def cmd_contract_check(args):
    """Every site of a stored run through the production contract's models and validators."""
    from collections import Counter
    from diagnostics.contract import adapter
    svc = make_service(args, fake=args.fake)
    run_id = args.run or next((r["run_id"] for r in svc.store.list_runs(50) if r["status"] == "complete"), None)
    if not run_id:
        print("No complete screening run in the store; run `python main.py screen` first.")
        return 1
    payload = svc.store.get_run(run_id)["payload"]
    result = adapter.screening_result(payload, svc.settings, run=run_id)
    S = adapter.S
    counts = Counter(s.category.value for s in result.sites)
    print(f"Run {run_id}  {payload['period']['local']}: {len(result.sites)} of {len(payload['sites'])} sites valid "
          f"under the contract, {len(result.errors)} not representable")
    print("  categories:", dict(counts))
    grey = [s for s in result.sites if s.category == S.SiteCategory.GREY]
    print(f"  Grey with insufficient_data_reason: {sum(bool(s.insufficient_data_reason) for s in grey)} of {len(grey)}")
    print(f"  Grey because of no green (site_grey_no_green): "
          f"{sum(bool(s.q3 and s.q3.phase_service and s.q3.phase_service.site_grey_no_green) for s in grey)}")
    for site, error in list(result.errors.items())[:20]:
        print(f"  ERROR {site}: {error}")
    log = S.ScreeningLog.from_run(S.ScreeningRun(
        run_id=run_id, status=S.RunStatus.COMPLETED, started_at=result.completed_at, result=result,
        key=S.ScreeningCacheKey(region=result.region, period_end=result.period.end, baseline_version=result.baseline_version)))
    print(f"  ScreeningLog summary: {log.summary.model_dump()}  ({len(log.model_dump_json()) / 1e6:.1f} MB as JSON)")
    return 1 if result.errors else 0


def cmd_archive(args):
    svc = make_service(args)
    key = svc.archive_run(args.run)
    print(f"{svc.archive}: {key}" if key else "Not written (see the warning above, or no archive configured).")


def cmd_export_run(args):
    from diagnostics.archive import read_json
    svc = make_service(args)
    if svc.archive is None:
        print("No archive configured (DIAGNOSTICS_ARCHIVE=off).")
        return 1
    run_id = args.run or next((r["run_id"] for r in svc.store.list_runs(50) if r["status"] == "complete"), None)
    find = lambda: [k for k in svc.archive.keys("screening-logs/") if k.endswith(f"_{run_id}.json")]
    keys = find() or ([svc.archive_run(run_id)] if svc.store.get_run(run_id) else [])
    keys = [k for k in keys if k]
    if not keys:
        print(f"No screening log for run {run_id} in {svc.archive}.")
        return 1
    log = read_json(svc.archive, keys[0])
    out = Path(args.out_dir) / f"export_{run_id}"
    out.mkdir(parents=True, exist_ok=True)
    (out / "screening_log.json").write_text(json.dumps(log, indent=2, default=str), encoding="utf-8")
    print(f"Screening log  {keys[0]} -> {out / 'screening_log.json'}")
    snap_key = (log.get("metadata") or {}).get("baseline_snapshot") or log.get("baseline_snapshot")
    snap = read_json(svc.archive, snap_key) if snap_key else None
    if snap is None:
        print(f"Baseline snapshot {snap_key or '(not referenced by the log)'} not found in {svc.archive}.")
        return 1
    (out / "baseline_snapshot.json").write_text(json.dumps(snap, indent=2, default=str), encoding="utf-8")
    print(f"Baseline snapshot {snap_key} -> {out / 'baseline_snapshot.json'}")
    return 0


def cmd_audit(args):
    from diagnostics.local import audit
    svc = make_service(args, fake=args.fake)
    result = audit.run(svc, args.end, args.run)
    stamp = svc.period(args.end).key.replace(":", "")
    for path in audit.save(result, args.out_dir, stamp):
        print("Saved:", path)
    print(audit.markdown(result)[:4000])


def cmd_stats(args):
    from diagnostics.local import independent
    svc = make_service(args, fake=args.fake)
    summary, rows = independent.run(svc, args.end)
    print(independent.text(summary))
    stamp = svc.period(args.end).key.replace(":", "")
    for path in independent.save(summary, rows, args.out_dir, stamp):
        print("Saved:", path)


def cmd_subsystem_check(args):
    """Every stored subsystem_status field for the site's subsystem in the period, and the measurements of the SCATS
    buckets: to see which subsystem measures (DS, required/active cycle, plans, critical site) can be used."""
    from diagnostics import subsystems
    from diagnostics.settings import Settings
    from diagnostics.sources.live import LiveSource
    from diagnostics.timewin import latest_period, period_ending
    settings = Settings()
    period = period_ending(args.end, settings.rules) if args.end else latest_period(settings.rules)
    source = LiveSource(settings)
    for site in args.site:
        p = subsystems.status_probe(source, settings, site, period)
        print(subsystems.status_probe_text(p))
        path = Path(args.out_dir) / f"subsystem_check_{p['site']}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(p, indent=2, default=str), encoding="utf-8")
        print("Saved:", path)


def _progress(label):
    def show(i, n):
        if i == n or i % 20 == 0:
            print(f"  {label}: {i}/{n} files", flush=True)
    return show


def cmd_scats_profile(args):
    """Field value summary of one day of SCATS files (subsystem_status or strategic_monitor), to send for review."""
    from diagnostics import scats_files as sf
    from diagnostics.local import scats_profile
    from diagnostics.settings import Settings
    cfg = sf.config(Settings().rules)
    p = scats_profile.profile(cfg, args.kind, date.fromisoformat(args.date), args.every, args.limit,
                              _progress(args.kind))
    print("Saved:", scats_profile.save(p, args.out))


def cmd_scats_files(args):
    """Which folder and files the code finds for a day (why a report says "no subsystem_status files")."""
    from diagnostics import scats_files as sf
    from diagnostics.settings import Settings
    cfg = sf.config(Settings().rules)
    for kind in sf.KINDS:
        c = sf.check(cfg, kind, date.fromisoformat(args.date))
        print(f"{kind}:")
        for k, v in c.items():
            if k != "kind":
                print(f"  {k}: {v}")


def cmd_scats_index(args):
    """Build the condensed subsystem_status index for whole days (e.g. nightly, so reports read it at once)."""
    from diagnostics import scats_files as sf
    from diagnostics.settings import Settings
    cfg = sf.config(Settings().rules)
    if not sf.available(cfg, "subsystem_status") and not sf.available(cfg, "strategic_monitor"):
        raise SystemExit("No SCATS folder: set SCATS_SUBSYSTEM_STATUS_DIR / SCATS_STRATEGIC_MONITOR_DIR, the store "
                         "prefixes SCATS_S3_SUBSYSTEM_STATUS_PREFIX / SCATS_S3_STRATEGIC_MONITOR_PREFIX, or rules.json "
                         "scats_files.")
    day, last = date.fromisoformat(args.date), date.fromisoformat(args.to or args.date)
    while day <= last:
        a, b = datetime.combine(day, datetime.min.time()), datetime.combine(day, datetime.max.time())
        files = {}
        for kind in sf.KINDS:
            if sf.scats_s3.enabled(cfg, kind):                       # the day's files in the store (or the cache)
                files[kind] = [x for x in sf.files_between(cfg, kind, a, b) if x[0].date() == day]
                print(day, kind, "store:", sf.LAST_FETCH.get(kind))
        if sf.available(cfg, "subsystem_status"):
            print(day, sf.build(cfg, day, files.get("subsystem_status"), progress=_progress(str(day))), "->",
                  sf.index_file(cfg, day))
        if sf.available(cfg, "strategic_monitor"):
            print(day, sf.sm_build(cfg, day, files.get("strategic_monitor"), progress=_progress(f"{day} strategic")),
                  "->", sf.sm_index_file(cfg, day))
        day += timedelta(days=1)


def cmd_scats_s3(args):
    """The SCATS minute files in the chatbot's object store: list folders (to find the prefixes) or download a
    period's files into the cache."""
    from diagnostics import scats_files as sf
    from diagnostics import scats_s3
    from diagnostics.settings import Settings
    cfg = sf.config(Settings().rules)
    c = scats_s3.config(cfg)
    print(f"store: s3://{c['bucket']} at {c['endpoint_url'] or 'AWS'} (region {c['region']})")
    for kind in sf.KINDS:
        print(f"  {kind}: prefix {c['prefix'][kind] or '(not set)'}; cache {scats_s3.cache_root(cfg, kind)}")
    if args.endpoint is not None:
        c["endpoint_url"] = "" if args.endpoint.lower() in ("aws", "none", "-", "") else args.endpoint
        scats_s3._clients.clear()
        print(f"endpoint for this run: {c['endpoint_url'] or 'AWS S3'}")
    for line in scats_s3.credential_report(Path(getattr(args, "env", None) or ROOT / ".env")):
        print(line)
    print("credentials:", scats_s3.whoami(c))
    if args.bucket:
        c["bucket"] = args.bucket
        print(f"bucket for this run: {c['bucket']}")
    if args.buckets:
        try:
            print("buckets these keys can see:", ", ".join(scats_s3.buckets(c)) or "(none)")
        except Exception as exc:  # noqa: BLE001 - some stores refuse to list buckets
            print(f"listing buckets refused: {type(exc).__name__}: {str(exc)[:200]}")
    if args.periods:
        _scats_periods(args, cfg, c)
        return
    if args.days:
        for pre in [c["prefix"]["subsystem_status"], c["prefix"]["strategic_monitor"]]:
            if not pre:
                continue
            print(f"{pre}/ in {args.days}: files, first - last, longest gap")
            for day, (n, a, b, gap) in scats_s3.day_counts(c, pre, args.days).items():
                wd = date.fromisoformat(day).strftime("%a")
                flag = "" if n and gap <= 30 else "  <- missing" if not n else f"  <- gap {gap} min"
                print(f"    {day} {wd}: {n:5d}  {a or '-':>8} - {b or '-':<8}{flag}")
    if args.range is not None:
        prefixes = args.range or [d.rstrip("/") for d in scats_s3.folders(c, "")[0]]
        months = scats_s3.months_between(args.since)
        for pre in prefixes:
            try:
                r = scats_s3.date_range(c, pre, months)
            except Exception as exc:  # noqa: BLE001
                print(f"{pre}/: ERROR {type(exc).__name__}: {str(exc)[:200]}")
                continue
            print(f"{r['prefix']}  first {r['first']}  last {r['last']}")
            for mo, v in r["months"].items():
                print(f"    {mo}: {v['count']:>6} files  first {v['first']}")
            if not r["months"]:
                print(f"    no file name starts with a month from {months[0]} to {months[-1]}")
            if r["other_names"]:
                print(f"    names not starting with a date: {', '.join(r['other_names'])}")
    if args.find:
        r = scats_s3.find(c, args.find, args.list or "", depth=args.depth,
                          progress=lambda n, p: print(f"\r  {n} folders read ({p[:60]})".ljust(90), end="", flush=True))
        print()
        print(f"names holding {', '.join(args.find)} in s3://{c['bucket']} ({r['levels']} folders read):")
        for x in r["folders"]:
            print("  [dir] ", x)
        for k, sz, t in r["files"][:200]:
            print(f"  [file] {k}  {sz / 1e6:.1f} MB  {t}")
        if not r["folders"] and not r["files"]:
            print("  nothing found (try --depth 6, other words, or another --bucket)")
        for e in r["errors"][:20]:
            print("  [refused]", e)
        out = Path(args.out_dir) / "scats_s3"
        out.mkdir(parents=True, exist_ok=True)
        (out / "find.json").write_text(json.dumps({"bucket": c["bucket"], **r}, indent=1, default=str), encoding="utf-8")
        print("Saved:", out / "find.json")
    if args.list is not None and not args.find:
        dirs, keys = scats_s3.folders(c, args.list)
        print(f"under '{args.list or '/'}': {len(dirs)} folders, first files {len(keys)}")
        for d in dirs[:args.top]:
            print("  [dir]", d)
        if len(dirs) > args.top:
            print(f"  ... {len(dirs) - args.top} more (last: {dirs[-1]})")
        for k in keys:
            print("  [file]", k)
    from zoneinfo import ZoneInfo
    from diagnostics.timewin import period_ending
    rules = Settings().rules
    if args.tree is not None:
        out = Path(args.out_dir) / "scats_s3"
        out.mkdir(parents=True, exist_ok=True)
        roots = [args.tree] if args.tree else [d.rstrip("/") for d in scats_s3.folders(c, "")[0]]
        all_lines = []
        for r in roots:
            print(f"reading {r or '/'} ...", flush=True)
            try:
                lines, samples = scats_s3.tree(c, r, depth=args.depth, show=args.show)
            except Exception as exc:  # noqa: BLE001 - one folder refused: note it and go on
                lines, samples = [f"{r}/  ERROR {type(exc).__name__}: {str(exc)[:200]}"], []
            all_lines += lines + [""]
            print("\n".join(lines) + "\n")
            if args.samples:
                for key, size in samples:
                    if size <= args.sample_mb * 1e6:
                        dest = out / "samples" / key.replace("/", "__")
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        scats_s3.client(c).download_file(c["bucket"], key, str(dest))
                    else:
                        all_lines.append(f"sample not downloaded (larger than {args.sample_mb} MB): {key}")
        (out / "tree.txt").write_text("\n".join(all_lines), encoding="utf-8")
        print("Saved:", out / "tree.txt", "and samples in", out / "samples" if args.samples else "(no samples)")
    for end in args.end or []:
        p = period_ending(end, rules)
        zone = ZoneInfo(cfg["timestamp_zone"])
        a = p.start.astimezone(zone).replace(tzinfo=None) - timedelta(minutes=cfg["minutes_before"])
        b = p.end.astimezone(zone).replace(tzinfo=None) + timedelta(minutes=16)
        for kind in sf.KINDS:
            if not scats_s3.enabled(cfg, kind):
                print(f"{end} {kind}: no prefix set")
                continue
            files = sf.files_between(cfg, kind, a, b)
            print(f"{end} {kind}: store {sf.LAST_FETCH.get(kind)}; files for the period {len(files)} "
                  f"({a:%Y-%m-%d %H:%M} - {b:%H:%M} local)")
            if not files and not (sf.LAST_FETCH.get(kind) or {}).get("error"):
                try:
                    dk = scats_s3.day_keys(c, kind, a.date(), lambda n: sf._stamp(n, cfg["file_name"]))
                    print(f"  that day in the store: {len(dk)} files"
                          + (f", {dk[0][0]:%H:%M} - {dk[-1][0]:%H:%M}" if dk else ""))
                except Exception as exc:  # noqa: BLE001
                    print(f"  that day could not be listed: {type(exc).__name__}: {str(exc)[:160]}")
            by_day = {}
            for t, f in files:
                by_day.setdefault(t.date(), []).append((t, f))
            build = sf.build if kind == "subsystem_status" else sf.sm_build
            for day, fs in sorted(by_day.items()):
                print(f"  {day} index:", build(cfg, day, fs, progress=_progress(f"  {day} {kind}")))


def _scats_periods(args, cfg, c):
    """The periods of some months that the store covers in both folders (and how many reference weeks it covers):
    a ready --end list for rank / audit-reports / green-failure-scan."""
    from zoneinfo import ZoneInfo
    from diagnostics import scats_s3
    from diagnostics.settings import Settings
    from diagnostics.timewin import period_ending, reference_periods
    rules = Settings().rules
    zone = ZoneInfo(cfg["timestamp_zone"])
    pre = {k: c["prefix"][k] for k in ("subsystem_status", "strategic_monitor") if c["prefix"][k]}
    late = 15                                                          # strategic_monitor headers lag up to 14 min

    def ok(p):
        a = p.start.astimezone(zone).replace(tzinfo=None)
        b = p.end.astimezone(zone).replace(tzinfo=None)
        res = {}
        if "subsystem_status" in pre:
            res["subsystem_status"] = scats_s3.covered(c, pre["subsystem_status"], a - timedelta(minutes=cfg["minutes_before"]),
                                                       b + timedelta(minutes=cfg["minutes_after"]))
        if "strategic_monitor" in pre:
            res["strategic_monitor"] = scats_s3.covered(c, pre["strategic_monitor"], a, b + timedelta(minutes=late))
        return res

    rows, good = [], []
    for month in args.periods:
        y, m = map(int, month.split("-"))
        d = date(y, m, 1)
        while d.month == m:
            if args.weekdays_only and d.weekday() >= 5:
                d += timedelta(days=1)
                continue
            for hhmm in args.at:
                end = f"{d.isoformat()}T{hhmm}"
                try:
                    p = period_ending(end, rules)
                except ValueError:
                    continue
                if p.end > datetime.now(zone):
                    continue
                now = ok(p)
                if not all(now.values()):
                    continue
                refs = reference_periods(p, rules)[0]
                ref_ok = sum(all(ok(r).values()) for r in refs)
                rows.append((end, d.strftime("%a"), ref_ok, len(refs)))
                if ref_ok >= args.min_refs:
                    good.append(end)
            d += timedelta(days=1)
    print(f"periods covered by {' and '.join(pre)} (window with no gap over 5 min):")
    for end, wd, r, n in rows:
        print(f"    {end} {wd}: reference weeks covered {r}/{n}" + ("" if r >= args.min_refs else
                                                                         f"  (fewer than {args.min_refs}: no usual)"))
    if not rows:
        print("    none")
    out = Path(args.out_dir) / "scats_s3"
    out.mkdir(parents=True, exist_ok=True)
    label = {"08:30": "AM", "12:30": "Mid", "17:30": "PM", "20:30": "Eve"}
    ends = " ".join(f'"{date.fromisoformat(e[:10]):%a%d%b} {label.get(e[11:], e[11:])}={e}"' for e in good)
    text = (f"# {len(good)} periods with the SCATS files and at least {args.min_refs} covered reference weeks\n"
            f"python main.py --switches all rank --end {ends} --top 30\n\n"
            f"python main.py --switches all green-failure-scan --end {ends}\n")
    (out / "periods.txt").write_text(text, encoding="utf-8")
    print(f"{len(good)} periods with at least {args.min_refs} covered reference weeks; commands saved:", out / "periods.txt")


def cmd_coordination_check(args):
    """The control state of a site's subsystem in a period and its reference weeks, from the subsystem_status files."""
    from diagnostics import coordination, strategic, subsystems
    from diagnostics.settings import Settings
    from diagnostics.timewin import period_ending
    settings = Settings()
    period = period_ending(args.end, settings.rules)
    for site in args.site:
        co = coordination.safe_context(settings, subsystems.membership(site), period)
        print(f"Site {site}, {period.label()}")
        print("  " + (coordination.sentence(co) or "not in a subsystem"))
        sm = strategic.safe_context(settings, site, subsystems.membership(site), period)
        print("  " + (strategic.sentence(sm) or "strategic_monitor: not set up"))
        for t in strategic.points(sm, settings.rules)["saturated_sas"]:
            print("  saturated: " + t)
        d = coordination.differences(co, settings.rules)
        for k, v in d.items():
            if v:
                print(f"  {k}: {v}")
        path = Path(args.out_dir) / f"coordination_check_{site}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(co, indent=2, default=str), encoding="utf-8")
        print("  Saved:", path)


def cmd_phase_dump(args):
    """Every scats/site_phase and site_signal_group record of sites in a period, with phase runs (CSV)."""
    from diagnostics.local import phase_dump
    from diagnostics.settings import Settings
    from diagnostics.sources.live import LiveSource
    from diagnostics.timewin import period_ending
    settings = Settings()
    source = LiveSource(settings)
    period = period_ending(args.end, settings.rules)
    for site in args.site:
        text, paths = phase_dump.dump(source, settings, site, period, args.out_dir)
        print(text)
        for p in paths:
            print("  Saved:", p)


def cmd_tomtom_check(args):
    """What TomTom data a site has now and in its reference weeks (delay, site KPIs, queue, link speed)."""
    from diagnostics.local import tomtom_check
    from diagnostics.settings import Settings
    from diagnostics.timewin import latest_period, period_ending
    settings = Settings()
    period = period_ending(args.end, settings.rules) if args.end else latest_period(settings.rules)
    if args.fake:
        from diagnostics.local.fake import FakeSource
        source = FakeSource(settings.rules, settings.schema, period.end.isoformat(), n_sites=48)
    else:
        from diagnostics.sources.live import LiveSource
        source = LiveSource(settings)
    for site in args.site:
        c = tomtom_check.check(source, settings, site, period, queue_history=args.queue_history)
        print(tomtom_check.text(c))
        if args.raw:
            c["raw"] = tomtom_check.raw_stamps(source, site, period, settings.rules)
            print(tomtom_check.raw_text(c["raw"]))
        if args.dump:
            text, paths = tomtom_check.raw_dump(source, settings, site, period, args.out_dir)
            print(text)
            for p in paths:
                print("Saved:", p)
        path = Path(args.out_dir) / f"tomtom_check_{site}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(c, indent=2, default=str), encoding="utf-8")
        print("Saved:", path)


def cmd_measure_check(args):
    from diagnostics.local import measure_check
    from diagnostics.settings import Settings
    from diagnostics.sources.live import LiveSource
    from diagnostics.timewin import latest_period, period_ending
    settings = Settings()
    period = period_ending(args.end, settings.rules) if args.end else latest_period(settings.rules)
    source = LiveSource(settings)
    for site in args.site:
        c = measure_check.check(source, settings, site, period)
        print(measure_check.text(c))
        path = Path(args.out_dir) / f"measure_check_{c['site']}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(c, indent=2, default=str), encoding="utf-8")
        print("Saved:", path)


def cmd_kpi_check(args):
    from diagnostics.local import inspect_data
    from diagnostics.settings import Settings
    from diagnostics.sources.live import LiveSource
    settings = Settings()
    k = inspect_data.kpi_check(LiveSource(settings), settings, args.site, args.end, args.references)
    print(inspect_data.kpi_check_text(k))
    path = Path(args.out_dir) / f"kpi_check_{k['site']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(k, indent=2, default=str), encoding="utf-8")
    print("Saved:", path)


def cmd_site_history(args):
    from diagnostics.archive import site_history
    svc = make_service(args, fake=args.fake)
    if svc.archive is None:
        print("No archive configured (DIAGNOSTICS_ARCHIVE=off).")
        return 1
    h = site_history(svc.archive, svc.settings.region, args.site, args.start, args.end)
    print(f"Site {h['site']} {h['from']}..{h['to']}: {h['screened_periods']} screened periods, "
          f"counts {h['counts']}, Red share {h['red_share']}")
    print("  Periods without a screening are not counted; the site was in no run for "
          f"{h['periods_without_this_site']} screened period(s).")
    for period, category in h["timeline"][-args.last:]:
        print(f"  {period}  {category}")


def cmd_watch(args):
    import logging
    from diagnostics.schedule import run_scheduled
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    svc = make_service(args)
    print("Screening every new period; Ctrl+C to stop.")
    try:
        run_scheduled(svc, max_runs=args.runs, on_run=print_counts)
    except KeyboardInterrupt:
        pass


def cmd_backfill(args):
    from diagnostics.schedule import backfill
    n = backfill(make_service(args), args.start, args.end, on_run=print_counts)
    print(f"{n} periods screened.")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--env", help=".env file (default: ./.env)")
    parser.add_argument("--db", help="SQLite file (default: DIAGNOSTICS_DB or diagnostics.sqlite3)")
    parser.add_argument("--no-llm", action="store_true", help="reports written by code only")
    parser.add_argument("--switches", default="none",
                        help="methodology switches for a sensitivity run (off in rules.json): all, none, or a comma "
                             "list of backfill (earlier weeks fill left-out weeks, up to 12 weeks back), school "
                             "(school-term and school-holiday days compared separately), noise (volume difference "
                             "of at least 2 x sqrt(usual)). The runs are kept apart from the default ones.")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("demo", help="synthetic network end to end")
    p.add_argument("--end", help="period end, default 2026-10-27T08:30")
    p.add_argument("--sites", type=int, default=48)
    p.add_argument("--out")
    p.add_argument("--serve", action="store_true")
    p.add_argument("--port", type=int, default=8765)
    p.set_defaults(func=cmd_demo)

    p = sub.add_parser("inspect", help="check the live feeds for one site")
    p.add_argument("--site", required=True)
    p.add_argument("--end")
    p.add_argument("--hours", type=float, default=2.0)
    p.add_argument("--history", action="store_true", help="also show the reference periods behind the baseline")
    p.add_argument("--out-dir", default=str(ROOT / "out"))
    p.set_defaults(func=cmd_inspect)

    p = sub.add_parser("screen", help="screen the network")
    p.add_argument("--end")
    p.add_argument("--force", action="store_true")
    p.add_argument("--json")
    p.set_defaults(func=cmd_screen)

    p = sub.add_parser("diagnose", help="D001 + D002 for one site of a run")
    p.add_argument("--run", required=True)
    p.add_argument("--site", required=True)
    p.add_argument("--fresh", action="store_true")
    p.set_defaults(func=cmd_diagnose)

    p = sub.add_parser("summary", help="why sites got their category, for a stored run")
    p.add_argument("--run", help="run id (default: the latest complete run)")
    p.add_argument("--fake", action="store_true", help="read the demo store")
    p.add_argument("--sites", type=int, default=48)
    p.add_argument("--out-dir", default=str(ROOT / "out"))
    p.set_defaults(func=cmd_summary)

    p = sub.add_parser("map", help="local map viewer")
    p.add_argument("--fake", action="store_true")
    p.add_argument("--end", help="with --fake: the scenario period end")
    p.add_argument("--sites", type=int, default=48)
    p.add_argument("--port", type=int, default=8765)
    p.set_defaults(func=cmd_map)

    p = sub.add_parser("export-html", help="one run as a single HTML file")
    p.add_argument("--run", required=True)
    p.add_argument("--out", default=str(ROOT / "out" / "map.html"))
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("baseline", help="weekly baseline job")
    p.add_argument("--start")
    p.add_argument("--days", type=int, default=7)
    p.set_defaults(func=cmd_baseline)

    p = sub.add_parser("queue-probe", help="which TomTom queue-archive request works for a site and period")
    p.add_argument("--site", required=True)
    p.add_argument("--end", required=True, help="period end, e.g. 2026-11-02T15:30")
    p.add_argument("--arrival", action="store_true", help="try the raw-data arrival-times archive instead")
    p.add_argument("--out-dir", default=str(ROOT / "out"))
    p.set_defaults(func=cmd_queue_probe)

    p = sub.add_parser("examples", help="example outputs per category (Markdown + HTML) for review")
    p.add_argument("--run", help="run id (default: the latest complete run)")
    p.add_argument("--end", help="screen this period first (e.g. 2026-11-02T15:30) and use it")
    p.add_argument("--red", type=int, default=2, help="number of Red reports")
    p.add_argument("--site", nargs="*", help="prefer these sites as the examples")
    p.add_argument("--fake", action="store_true", help="use the demo store")
    p.add_argument("--sites", type=int, default=48)
    p.add_argument("--out-dir", default=str(ROOT / "out"))
    p.set_defaults(func=cmd_examples)

    p = sub.add_parser("audit-reports", help="every Red/Amber report of several periods, for a full review")
    p.add_argument("--end", nargs="+", required=True,
                   help='period ends, optionally labelled: "AM peak=2026-11-10T08:30" "Weekend midday=2026-11-08T12:30"')
    p.add_argument("--no-amber-speed", action="store_true", help="skip link speed on Amber pages (much faster)")
    p.add_argument("--resume", action="store_true", help="reuse Red reports already saved for the same run")
    p.add_argument("--rescreen", action="store_true", help="screen the periods again instead of reusing stored runs")
    p.add_argument("--persistence", action="store_true",
                   help="first screen the previous 4 weeks and the 2 earlier periods, so the Red diagnoses can say "
                        "whether the condition recurs (slower the first time; stored runs are reused)")
    p.add_argument("--llm-diagnosis", action="store_true",
                   help="experiment: beside every Red report, the LLM's own diagnosis from the numbered facts of the "
                        "same click, verified by code (one more LLM call per Red site; <period>/llm_diagnosis.html)")
    p.add_argument("--only", nargs="+", metavar="SITE",
                   help="report only these SCATS sites, in every period (the network is still screened); writes "
                        "by_site.html with each site's category and report in every period")
    p.add_argument("--fake", action="store_true", help="use the demo store")
    p.add_argument("--sites", type=int, default=48)
    p.add_argument("--out-dir", default=str(ROOT / "out"))
    p.set_defaults(func=cmd_audit_reports)

    p = sub.add_parser("green-failure-scan", help="TomTom approaches whose mean delay is longer than the cycle")
    p.add_argument("--end", nargs="+", help='periods as "label=2026-11-24T08:30" (or just the end)')
    p.add_argument("--reclassify", default=None, help="an earlier scan folder: rewrite its pages with the classes")
    p.add_argument("--ratio", type=float, default=1.0, help="delay / cycle at or above this (default 1.0)")
    p.add_argument("--no-usual", action="store_true", help="skip the reference weeks (faster)")
    p.add_argument("--report", action="store_true", help="also write the audit reports of the sites found")
    p.add_argument("--out-dir", default="out")
    p.set_defaults(func=cmd_green_failure_scan)

    p = sub.add_parser("bundle-report", help="one HTML file of a report-audit folder, to send on its own")
    p.add_argument("folder", help="the audit folder, e.g. out/report_audit/20261204_1537")
    p.add_argument("--amber", action="store_true", help="include the Amber evidence pages (much larger)")
    p.add_argument("--out", help="the file to write (default: <folder>/report_bundle.html)")
    p.set_defaults(func=cmd_bundle_report)

    p = sub.add_parser("rank", help="screening only (no LLM) and the ranking of Red / Amber sites, for review")
    p.add_argument("--end", nargs="+", required=True,
                   help='period ends, optionally labelled: "AM peak=2026-11-10T08:30" "Weekend midday=2026-11-08T12:30"')
    p.add_argument("--top", type=int, default=20, help="sites listed per category (all are in ranked.csv)")
    p.add_argument("--reports", type=int, default=0, metavar="N",
                   help="also write the full report (SiteReport, with the LLM wording) of the top N Red sites")
    p.add_argument("--no-persistence", action="store_true",
                   help="do not screen the previous 4 weeks (faster; persistence factor 1)")
    p.add_argument("--rescreen", action="store_true", help="screen again instead of reusing stored runs")
    p.add_argument("--fake", action="store_true", help="use the demo store")
    p.add_argument("--sites", type=int, default=48)
    p.add_argument("--out-dir", default=str(ROOT / "out"))
    p.set_defaults(func=cmd_rank)

    p = sub.add_parser("compare-runs", help="category changes between two runs of the same period")
    p.add_argument("--run", nargs=2, required=True, metavar=("BASE", "OTHER"))
    p.add_argument("--out-dir", default=str(ROOT / "out"))
    p.set_defaults(func=cmd_compare_runs)

    p = sub.add_parser("contract-report", help="the production SiteReport for sites of a stored run (JSON + page view)")
    p.add_argument("--site", nargs="+", required=True, help="Red or Amber SCATS site numbers")
    p.add_argument("--run", help="run id (default: the latest complete run)")
    p.add_argument("--fake", action="store_true", help="read the demo store")
    p.add_argument("--sites", type=int, default=48)
    p.add_argument("--out-dir", default=str(ROOT / "out"))
    p.set_defaults(func=cmd_contract_report)

    p = sub.add_parser("contract-check", help="validate a stored run against the production contract")
    p.add_argument("--run", help="run id (default: the latest complete run)")
    p.add_argument("--fake", action="store_true", help="read the demo store")
    p.add_argument("--sites", type=int, default=48)
    p.set_defaults(func=cmd_contract_check)

    p = sub.add_parser("archive", help="write a run's screening JSON log if it is missing")
    p.add_argument("--run", required=True)
    p.set_defaults(func=cmd_archive)

    p = sub.add_parser("export-run", help="a run's screening log and baseline snapshot as plain JSON files")
    p.add_argument("--run")
    p.add_argument("--out-dir", default=str(ROOT / "out"))
    p.set_defaults(func=cmd_export_run)

    p = sub.add_parser("audit", help="Q1-Q3 input audit with problem types and example intersections (read only)")
    p.add_argument("--end", help="period end (default: the latest completed period)")
    p.add_argument("--run", help="screening run of that period (default: the latest one)")
    p.add_argument("--fake", action="store_true", help="use the synthetic network")
    p.add_argument("--sites", type=int, default=48, help=argparse.SUPPRESS)
    p.add_argument("--out-dir", default=str(ROOT / "out"))
    p.set_defaults(func=cmd_audit)

    p = sub.add_parser("stats", help="every check counted on its own for every site (no gates)")
    p.add_argument("--end", help="period end (default: the latest completed period)")
    p.add_argument("--fake", action="store_true", help="use the synthetic network")
    p.add_argument("--sites", type=int, default=48, help=argparse.SUPPRESS)
    p.add_argument("--out-dir", default=str(ROOT / "out"))
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("tomtom-check", help="TomTom delay, site KPIs, queue and link speed of a site, now and usual")
    p.add_argument("--site", nargs="+", required=True)
    p.add_argument("--end", help="period end (default: the latest completed period)")
    p.add_argument("--queue-history", action="store_true", help="also read the queue archive for each reference week")
    p.add_argument("--raw", action="store_true", help="also print the record stamps of the TomTom feeds around the period")
    p.add_argument("--dump", action="store_true", help="every TomTom record (all fields and tags, no filter) around the "
                   "period, the mapping and the EGRESS links side by side; CSV per measurement")
    p.add_argument("--fake", action="store_true", help="synthetic network")
    p.add_argument("--out-dir", default=str(ROOT / "out"))
    p.set_defaults(func=cmd_tomtom_check)

    p = sub.add_parser("subsystem-check", help="subsystem_status fields of a site's subsystem, and the SCATS measurements")
    p.add_argument("--site", nargs="+", required=True)
    p.add_argument("--end", help="period end (default: the latest completed period)")
    p.add_argument("--out-dir", default=str(ROOT / "out"))
    p.set_defaults(func=cmd_subsystem_check)

    p = sub.add_parser("scats-profile", help="value summary of a day of SCATS files, to read field meanings")
    p.add_argument("--kind", choices=["subsystem_status", "strategic_monitor"], default="subsystem_status")
    p.add_argument("--date", required=True, help="YYYY-MM-DD (the day folder)")
    p.add_argument("--every", type=int, default=1, help="read every Nth file (default: every file)")
    p.add_argument("--limit", type=int, default=None, help="read at most this many files")
    p.add_argument("--out", default=None, help="output .md (a .json is written beside it) or .json")
    p.set_defaults(func=cmd_scats_profile)

    p = sub.add_parser("scats-s3", help="SCATS minute files in the chatbot's object store (list / download)")
    p.add_argument("--list", nargs="?", const="", default=None, metavar="PREFIX",
                   help="list the folders under PREFIX (none: the bucket's top level)")
    p.add_argument("--end", nargs="+", help="download the files of these periods into the cache")
    p.add_argument("--top", type=int, default=60, help="folders shown")
    p.add_argument("--tree", nargs="?", const="", default=None, metavar="PREFIX",
                   help="outline every top folder (or PREFIX) a few levels deep into out/scats_s3/tree.txt")
    p.add_argument("--depth", type=int, default=4, help="levels walked by --tree / --find")
    p.add_argument("--show", type=int, default=8, help="files and folders shown per level by --tree")
    p.add_argument("--samples", action="store_true", help="with --tree: download the smallest file of each folder")
    p.add_argument("--sample-mb", type=float, default=20, help="largest sample downloaded (MB)")
    p.add_argument("--find", nargs="+", metavar="WORD",
                   help="folders and files whose names hold these words, walking --depth levels (with --list PREFIX: "
                        "only under it), e.g. --find subsystem strategic")
    p.add_argument("--range", nargs="*", default=None, metavar="PREFIX",
                   help="which months each folder holds (none: every top folder), with the first and last file")
    p.add_argument("--since", default="2025-01", help="first month checked by --range (YYYY-MM)")
    p.add_argument("--days", metavar="YYYY-MM", help="files per day of a month in both folders, with gaps")
    p.add_argument("--periods", nargs="+", metavar="YYYY-MM",
                   help="the periods of these months that both folders cover, with their reference weeks; writes "
                        "out/scats_s3/periods.txt with ready rank / green-failure-scan commands")
    p.add_argument("--at", nargs="+", default=["08:30", "12:30", "17:30", "20:30"], help="period ends checked")
    p.add_argument("--min-refs", type=int, default=2, help="covered reference weeks needed (default 2)")
    p.add_argument("--weekdays-only", action="store_true", help="leave out Saturdays and Sundays")
    p.add_argument("--bucket", help="another bucket at the same endpoint, for this run")
    p.add_argument("--buckets", action="store_true", help="the buckets these credentials can see")
    p.add_argument("--endpoint", help='the store for this run: a URL, or "aws" for plain AWS S3 (default: unimelb)')
    p.add_argument("--out-dir", default="out")
    p.set_defaults(func=cmd_scats_s3)

    p = sub.add_parser("scats-files", help="which SCATS folders and files are found for a day")
    p.add_argument("--date", required=True, help="YYYY-MM-DD")
    p.set_defaults(func=cmd_scats_files)

    p = sub.add_parser("scats-index", help="condensed index of the subsystem_status files of whole days")
    p.add_argument("--date", required=True, help="YYYY-MM-DD")
    p.add_argument("--to", default=None, help="last day (YYYY-MM-DD) to index a range")
    p.set_defaults(func=cmd_scats_index)

    p = sub.add_parser("coordination-check", help="a site's subsystem control state from the subsystem_status files")
    p.add_argument("--site", nargs="+", required=True)
    p.add_argument("--end", required=True, help="period end, e.g. 2026-11-26T08:30")
    p.add_argument("--out-dir", default="out/coordination_check")
    p.set_defaults(func=cmd_coordination_check)

    p = sub.add_parser("phase-dump", help="scats site_phase / site_signal_group records of a site in a period (CSV)")
    p.add_argument("--site", nargs="+", required=True)
    p.add_argument("--end", required=True, help="period end, e.g. 2026-11-26T08:30")
    p.add_argument("--out-dir", default=str(ROOT / "out"))
    p.set_defaults(func=cmd_phase_dump)

    p = sub.add_parser("measure-check", help="unused SCATS measurements: tag/field keys and a site's records")
    p.add_argument("--site", nargs="+", required=True)
    p.add_argument("--end", help="period end (default: the latest completed period)")
    p.add_argument("--out-dir", default=str(ROOT / "out"))
    p.set_defaults(func=cmd_measure_check)

    p = sub.add_parser("kpi-check", help="every stored IntersectionPerfKpi / IntersectionPerfApproach field for a site")
    p.add_argument("--site", required=True)
    p.add_argument("--end")
    p.add_argument("--references", type=int, default=0, help="also show this many reference periods")
    p.add_argument("--out-dir", default=str(ROOT / "out"))
    p.set_defaults(func=cmd_kpi_check)

    p = sub.add_parser("site-history", help="a site's categories over the screened periods in the archive")
    p.add_argument("--site", required=True)
    p.add_argument("--from", dest="start", required=True, help="first local date, e.g. 2026-10-01")
    p.add_argument("--to", dest="end", required=True, help="last local date")
    p.add_argument("--last", type=int, default=20, help="timeline rows to print")
    p.add_argument("--fake", action="store_true", help="read the demo archive")
    p.add_argument("--sites", type=int, default=48)
    p.set_defaults(func=cmd_site_history)

    p = sub.add_parser("watch", help="(later extension) screen every new period as it completes")
    p.add_argument("--runs", type=int, help="stop after this many periods")
    p.set_defaults(func=cmd_watch)

    p = sub.add_parser("backfill", help="(later extension) screen past periods one by one")
    p.add_argument("--from", dest="start", required=True, help="first period end, e.g. 2026-10-26T07:00")
    p.add_argument("--to", dest="end", required=True, help="last period end")
    p.set_defaults(func=cmd_backfill)

    args = parser.parse_args(argv)
    load_env(args.env)
    from diagnostics.settings import switch_overrides
    overrides = switch_overrides(args.switches)
    if overrides:
        import os
        os.environ["DIAGNOSTICS_RULES_OVERRIDES"] = json.dumps(overrides)
        print(f"Switches on: {args.switches} -> {overrides}")
    return args.func(args) or 0


if __name__ == "__main__":
    sys.exit(main())
