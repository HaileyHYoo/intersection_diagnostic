"""SCATS minute files from the object store: listing a day, downloading a period into the cache, local fallback."""
import io
from datetime import date, datetime

from diagnostics import scats_files as sf
from diagnostics import scats_s3


class FakeS3:
    def __init__(self, objects):
        self.objects = objects            # key -> bytes
        self.downloads = []

    def list_objects_v2(self, Bucket, Prefix, Delimiter=None, ContinuationToken=None):
        keys = sorted(k for k in self.objects if k.startswith(Prefix))
        if Delimiter:
            dirs, files = set(), []
            for k in keys:
                rest = k[len(Prefix):]
                if Delimiter in rest:
                    dirs.add(Prefix + rest.split(Delimiter)[0] + Delimiter)
                else:
                    files.append(k)
            return {"CommonPrefixes": [{"Prefix": d} for d in sorted(dirs)], "Contents": [{"Key": k} for k in files]}
        return {"Contents": [{"Key": k} for k in keys]}

    def get_object(self, Bucket, Key):
        self.downloads.append(Key)
        return {"Body": io.BytesIO(self.objects[Key])}

    def download_file(self, bucket, key, dest):
        self.downloads.append(key)
        with open(dest, "wb") as f:
            f.write(self.objects[key])


def _cfg(tmp_path, monkeypatch, local="", day_folder="{date}", keep=True):
    monkeypatch.setenv("SCATS_S3_SUBSYSTEM_STATUS_PREFIX", "scats/subsystem_status")
    monkeypatch.setenv("SCATS_S3_STRATEGIC_MONITOR_PREFIX", "off")
    monkeypatch.setenv("SCATS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("SCATS_INDEX_DIR", str(tmp_path / "index"))
    if local:
        monkeypatch.setenv("SCATS_SUBSYSTEM_STATUS_DIR", local)
    else:
        monkeypatch.delenv("SCATS_SUBSYSTEM_STATUS_DIR", raising=False)
    scats_s3._day_keys.clear()
    return sf.config({"scats_files": {"s3": {"day_folder": day_folder, "keep_files": keep}}})


def test_period_downloaded_into_cache(tmp_path, monkeypatch):
    objs = {f"scats/subsystem_status/2026-12-08/2026-12-08 08-{m:02d}-50.json": b"[]" for m in range(0, 40)}
    objs["scats/subsystem_status/2026-12-08/readme.txt"] = b""
    fake = FakeS3(objs)
    monkeypatch.setattr(scats_s3, "client", lambda c, s3=None: fake)
    cfg = _cfg(tmp_path, monkeypatch)
    assert sf.available(cfg, "subsystem_status") and not sf.available(cfg, "strategic_monitor")
    files = sf.files_between(cfg, "subsystem_status", datetime(2026, 12, 8, 8, 10), datetime(2026, 12, 8, 8, 20))
    assert len(files) == 10 and len(fake.downloads) == 10
    assert sf.LAST_FETCH["subsystem_status"] == {"found": 10, "downloaded": 10, "error": None}
    sf.files_between(cfg, "subsystem_status", datetime(2026, 12, 8, 8, 10), datetime(2026, 12, 8, 8, 20))
    assert len(fake.downloads) == 10                     # cached: not downloaded again


def test_date_folder_found_by_name(tmp_path, monkeypatch):
    fake = FakeS3({"scats/subsystem_status/subsystem_status_2026-12-08/2026-12-08_08-05-00.json.gz": b""})
    monkeypatch.setattr(scats_s3, "client", lambda c, s3=None: fake)
    cfg = _cfg(tmp_path, monkeypatch)
    keys = scats_s3.day_keys(scats_s3.config(cfg), "subsystem_status", date(2026, 12, 8),
                             lambda n: sf._stamp(n, cfg["file_name"]))
    assert [k for _, k in keys] == ["scats/subsystem_status/subsystem_status_2026-12-08/2026-12-08_08-05-00.json.gz"]


def test_store_error_falls_back_to_local(tmp_path, monkeypatch):
    local = tmp_path / "local" / "subsystem_status_2026-11-26"
    local.mkdir(parents=True)
    (local / "2026-11-26 08-05-50.json").write_text("[]")

    def broken(c, s3=None):
        raise RuntimeError("no credentials")
    monkeypatch.setattr(scats_s3, "client", broken)
    cfg = _cfg(tmp_path, monkeypatch, local=str(tmp_path / "local"))
    files = sf.files_between(cfg, "subsystem_status", datetime(2026, 11, 26, 8, 0), datetime(2026, 11, 26, 8, 10))
    assert len(files) == 1 and "no credentials" in sf.LAST_FETCH["subsystem_status"]["error"]


def test_tree_outlines_folders_and_picks_samples():
    objs = {f"scats-recent-signal/2026-12-{d:02d}/{h:02d}.json": b"x" * (100 + h) for d in range(1, 16) for h in range(3)}
    objs["signal_config/sites.json"] = b"{}"
    fake = FakeS3(objs)
    c = {**scats_s3.DEFAULTS, "prefix": dict(scats_s3.DEFAULTS["prefix"])}
    lines, samples = scats_s3.tree(c, "", depth=2, show=4, s3=_Sized(fake))
    text = "\n".join(lines)
    assert "scats-recent-signal/  15 folders" in text and "2026-12-01 ... " not in text
    assert "folders: 2026-12-01, 2026-12-02, 2026-12-03 ... 2026-12-13, 2026-12-14, 2026-12-15" in text
    assert ("signal_config/sites.json", 2) in samples


class _Sized(FakeS3):
    def __init__(self, inner):
        super().__init__(inner.objects)

    def list_objects_v2(self, **kw):
        page = super().list_objects_v2(**kw)
        for x in page.get("Contents", []):
            x["Size"] = len(self.objects[x["Key"]])
        return page


def test_find_by_name_across_folders():
    objs = {f"scats-recent-signal/subsystem-status/2026-12-{d:02d}/2026-12-{d:02d} 08-00-50.json": b"[]"
            for d in range(1, 30)}
    objs["scats-recent-signal/StrategicMonitor/2026-12-08/a.json"] = b"[]"
    objs["site_graphics/AU-VIC-Melbourne/2026-12-07/4881.json"] = b"{}"
    r = scats_s3.find({**scats_s3.DEFAULTS}, ["subsystem_status", "strategic"], s3=FakeS3(objs))
    assert r["folders"] == ["scats-recent-signal/StrategicMonitor/", "scats-recent-signal/subsystem-status/"]
    assert r["errors"] == []


def test_endpoint_aws_means_plain_s3(monkeypatch):
    monkeypatch.setenv("SCATS_S3_ENDPOINT_URL", "aws")
    assert scats_s3.config({})["endpoint_url"] == ""


def test_credential_report_shows_shell_winning(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("AWS_ACCESS_KEY_ID=ASIAFILEKEY1234\nAWS_SESSION_TOKEN=tok\n")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "ASIASHELLKEY8FZ6")
    monkeypatch.delenv("AWS_SESSION_TOKEN", raising=False)
    text = "\n".join(scats_s3.credential_report(env))
    assert "SHELL VALUE WINS" in text and "only in .env" in text and "no AWS_SESSION_TOKEN" in text
    assert "tok" not in text.replace("token", "")


def test_credential_report_temporary_key_with_token(tmp_path, monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "ASIAKEYQS2M")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "tok")
    text = "\n".join(scats_s3.credential_report(tmp_path / ".env"))
    assert "temporary AWS key" in text and "not an AWS-style" not in text


def test_flat_layout_index_only(tmp_path, monkeypatch):
    """s3://scats-recent-signal/subsystem-status/<local time>.json, no day folders (the default): the files are read
    into memory and indexed, nothing is saved, an indexed minute is not read again, and with the store unreachable
    the indexed minutes still count."""
    objs = {"subsystem-status/": b"",
            "subsystem-status/2026-12-07 23-59-40.json": b"[]",
            "subsystem-status/2026-12-08 08-00-42.json": b"[]",
            "subsystem-status/2026-12-08 08-01-24.json.gz": __import__("gzip").compress(b"[]"),
            "subsystem-status/2026-12-08 09-00-00.json": b"[]"}
    fake = FakeS3(objs)
    monkeypatch.setattr(scats_s3, "client", lambda c, s3=None: fake)
    monkeypatch.delenv("SCATS_S3_SUBSYSTEM_STATUS_PREFIX")
    monkeypatch.setenv("SCATS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("SCATS_INDEX_DIR", str(tmp_path / "index"))
    monkeypatch.delenv("SCATS_SUBSYSTEM_STATUS_DIR", raising=False)
    scats_s3._day_keys.clear()
    cfg = sf.config({})
    c = scats_s3.config(cfg)
    assert (c["bucket"], c["endpoint_url"], c["prefix"]["subsystem_status"], c["keep_files"]) == (
        "scats-recent-signal", "", "subsystem-status", False)
    a, b = datetime(2026, 12, 8, 7, 59), datetime(2026, 12, 8, 8, 30)
    files = sf.files_between(cfg, "subsystem_status", a, b)
    assert [f.name for _, f in files] == ["2026-12-08 08-00-42.json", "2026-12-08 08-01-24.json.gz"]
    assert sf.build(cfg, date(2026, 12, 8), files)["indexed"] == 2
    assert len(fake.downloads) == 2 and not (tmp_path / "cache").exists()
    assert sf.build(cfg, date(2026, 12, 8), sf.files_between(cfg, "subsystem_status", a, b))["indexed"] == 0
    assert len(fake.downloads) == 2

    def broken(c, s3=None):
        raise RuntimeError("ExpiredToken")
    monkeypatch.setattr(scats_s3, "client", broken)
    scats_s3._day_keys.clear()
    left = sf.files_between(cfg, "subsystem_status", a, b)
    assert [f.name for _, f in left] == ["2026-12-08 08-00-42.json", "2026-12-08 08-01-24.json.gz"]
    assert "ExpiredToken" in sf.LAST_FETCH["subsystem_status"]["error"]


def test_date_range_by_month():
    objs = {"subsystem-status/": b"", "subsystem-status/2025-09-05 12-20-42.json": b"",
            "subsystem-status/2025-09-06 00-00-01.json": b"", "subsystem-status/2025-11-01 00-00-01.json": b"",
            "subsystem-status/latest.json": b""}
    r = scats_s3.date_range({**scats_s3.DEFAULTS, "bucket": "b"}, "subsystem-status",
                            scats_s3.months_between("2025-08", "2025-12"), s3=_Ranged(objs))
    assert r["months"] == {"2025-09": {"first": "2025-09-05 12-20-42.json", "count": "2"},
                           "2025-11": {"first": "2025-11-01 00-00-01.json", "count": "1"}}
    assert r["first"] == "2025-09-05 12-20-42.json" and r["last"].startswith("2025-11-01 00-00-01.json")
    assert "latest.json" in r["other_names"]


class _Ranged(FakeS3):
    def list_objects_v2(self, Bucket, Prefix, Delimiter=None, ContinuationToken=None, MaxKeys=1000, StartAfter=""):
        keys = sorted(k for k in self.objects if k.startswith(Prefix) and k > StartAfter)
        return {"Contents": [{"Key": k} for k in keys[:MaxKeys]], "IsTruncated": len(keys) > MaxKeys}


def test_day_counts_show_missing_days_and_gaps():
    objs = {"subsystem-status/2026-12-01 00-00-43.json": b"", "subsystem-status/2026-12-01 23-59-10.json": b"",
            "subsystem-status/2026-12-03 08-00-00.json": b""}
    r = scats_s3.day_counts({**scats_s3.DEFAULTS, "bucket": "b"}, "subsystem-status", "2026-12", s3=FakeS3(objs))
    assert len(r) == 31 and r["2026-12-02"][0] == 0
    assert r["2026-12-01"][:3] == (2, "00:00:43", "23:59:10") and r["2026-12-03"][3] == 960


def test_covered_window_needs_no_long_gap():
    objs = {f"subsystem-status/2026-12-14 {h:02d}-{m:02d}-30.json": b"" for h in range(7, 9) for m in range(60)}
    del objs["subsystem-status/2026-12-14 08-10-30.json"]
    c = {**scats_s3.DEFAULTS, "bucket": "b"}
    scats_s3._times.clear()
    f = FakeS3(objs)
    assert scats_s3.covered(c, "subsystem-status", datetime(2026, 12, 14, 7, 44), datetime(2026, 12, 14, 8, 32), s3=f)
    for k in [f"subsystem-status/2026-12-14 08-{m:02d}-30.json" for m in range(11, 20)]:
        del objs[k]
    scats_s3._times.clear()
    assert not scats_s3.covered(c, "subsystem-status", datetime(2026, 12, 14, 7, 44), datetime(2026, 12, 14, 8, 32), s3=f)
    assert not scats_s3.covered(c, "subsystem-status", datetime(2026, 12, 14, 17, 0), datetime(2026, 12, 14, 17, 30), s3=f)


def test_unavailable_line_is_short_and_says_the_diagnosis_stands():
    t = sf.unavailable("Strategic monitor (strategic_monitor files)",
                       "no strategic_monitor files for this period (store: ClientError: ExpiredToken ...)")
    assert t == ("Strategic monitor (strategic_monitor files): not available for this period (no strategic_monitor files "
                 "for this period); the diagnosis is made from the other data.")
    assert "Region FT4 sends no strategic_monitor records" in sf.unavailable("S", "Region FT4 sends no strategic_monitor records")


def test_a_failed_store_is_not_retried_for_a_while(tmp_path, monkeypatch):
    calls = []

    def broken(c, s3=None):
        calls.append(1)
        raise RuntimeError("InvalidAccessKeyId")
    monkeypatch.setattr(scats_s3, "client", broken)
    scats_s3._down.clear()
    cfg = _cfg(tmp_path, monkeypatch, keep=False)
    for day in (1, 8, 15):
        sf.files_between(cfg, "subsystem_status", datetime(2026, 12, day, 8, 0), datetime(2026, 12, day, 8, 30))
    assert len(calls) == 1 and "not retried" in sf.LAST_FETCH["subsystem_status"]["error"]
    scats_s3._down.clear()
