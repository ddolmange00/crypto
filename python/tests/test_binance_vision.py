"""crypto_etl.sources (PLAN I21 C20-01): replay inventory, download plan, CHECKSUM-verified download, prune (DP-9) and
staging source selection. No network: the public archive is a fake ``open_url``; every file lives under tmp_path."""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import urllib.error
from pathlib import Path

import pytest

from crypto_etl.sources import binance_vision as bv
from crypto_etl.sources import replay_inventory as ri
from lake_testkit import bar_columns, build_lake_root, build_series_entry, write_lake_file, write_manifest

LISTED_AT = "2026-09-01T05:03:43.000Z"


class FakeResponse:
    def __init__(self, body: bytes, headers: dict[str, str] | None = None) -> None:
        self._stream, self.headers = io.BytesIO(body), headers or {}

    def read(self, size: int = -1) -> bytes:
        return self._stream.read(size)

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *_exc: object) -> None:
        return None


class FakeArchive:
    """Serves ``objects`` (key → bytes) as data.binance.vision objects and as S3 listing pages of ``page_size`` keys."""

    def __init__(self, objects: dict[str, bytes], page_size: int = 1000, modified: dict[str, str] | None = None) -> None:
        self.objects, self.page_size, self.urls, self.modified = objects, page_size, [], modified or {}

    def __call__(self, request, timeout):
        url = request.full_url
        self.urls.append(url)
        assert request.get_method() == "GET" and request.headers["User-agent"] == bv.USER_AGENT and timeout > 0
        if url.startswith(bv.LISTING_URL):
            return FakeResponse(self._listing(url))
        key = url[len(bv.OBJECT_URL) + 1 :]
        if key not in self.objects:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        return FakeResponse(self.objects[key], {"Last-Modified": "Mon, 01 Sep 2026 05:03:43 GMT", "ETag": '"etag"'})

    def _listing(self, url: str) -> bytes:
        from urllib.parse import parse_qs, urlsplit

        query = {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}
        keys = sorted(key for key in self.objects if key.startswith(query["prefix"]) and key > query.get("marker", ""))
        page, truncated = keys[: self.page_size], len(keys) > self.page_size
        contents = "".join(
            f"<Contents><Key>{key}</Key><LastModified>{self.modified.get(key, LISTED_AT)}</LastModified><Size>{len(self.objects[key])}</Size></Contents>" for key in page
        )
        return (
            '<?xml version="1.0" encoding="UTF-8"?><ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
            f"<Prefix>{query['prefix']}</Prefix><IsTruncated>{'true' if truncated else 'false'}</IsTruncated>{contents}</ListBucketResult>"
        ).encode()


def _archive_object(objects: dict[str, bytes], key: str, body: bytes, checksum: bool = True) -> None:
    objects[key] = body
    if checksum:
        objects[key + ".CHECKSUM"] = f"{hashlib.sha256(body).hexdigest()}  {key.rsplit('/', 1)[-1]}\n".encode()


def _client(archive: FakeArchive, sleeps: list[float] | None = None) -> bv.ArchiveClient:
    return bv.ArchiveClient(archive, sleep=(sleeps.append if sleeps is not None else lambda _s: None))


def _daily_key(pair: str, stream_dir: str, day: str) -> str:
    return f"data/futures/um/daily/{stream_dir}/{pair}/1m/{pair}-1m-{day}.zip"


def _monthly_key(pair: str, stream_dir: str, month: str) -> str:
    return f"data/futures/um/monthly/{stream_dir}/{pair}/1m/{pair}-1m-{month}.zip"


def _local_day(root: Path, dataset: str, pair: str, day: str, body: bytes = b"x") -> Path:
    path = root / ri.REPLAY_DATASETS / dataset / "daily/klines" / pair / "1m" / f"{pair}-1m-{day}.zip"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)
    return path


# ---------------------------------------------------------------- inventory


def test_inventory_collapses_hard_links_and_copies_and_reports_conflicts(tmp_path):
    root = build_lake_root(tmp_path)
    original = _local_day(root, "BTCUSDT_A", "BTCUSDT", "2021-08-01", b"same bytes")
    linked = root / ri.REPLAY_DATASETS / "BTCUSDT_B/daily/klines/BTCUSDT/1m/BTCUSDT-1m-2021-08-01.zip"
    linked.parent.mkdir(parents=True)
    os.link(original, linked)
    copied = root / ri.REPLAY_DATASETS / "BTCUSDT_C/daily/klines/BTCUSDT/1m/BTCUSDT-1m-2021-08-01.zip"
    copied.parent.mkdir(parents=True)
    shutil.copyfile(original, copied)
    _local_day(root, "BTCUSDT_A", "BTCUSDT", "2021-08-03", b"third day")
    _local_day(root, "BTCUSDT_B", "ETHUSDT", "2021-08-01", b"one content")
    _local_day(root, "BTCUSDT_C", "ETHUSDT", "2021-08-01", b"another content")
    manifest = {"digest": "d" * 64, "files": [{"relative_path": "daily/klines/BTCUSDT/1m/BTCUSDT-1m-2021-08-01.zip", "status": "present", "size_bytes": 999, "sha256": "0" * 64}]}
    (root / ri.REPLAY_DATASETS / "BTCUSDT_A/manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    document = ri.build_replay_inventory(root, created_at_us=1)
    totals = document["totals"]
    assert totals["files"] == 7 and totals["other_files"] == {"manifest.json": 1}
    assert totals["conflicts"] == 1 and document["conflicts"][0]["relative"].endswith("ETHUSDT-1m-2021-08-01.zip")
    assert totals["duplicates"] == 2 and totals["manifest_mismatches"] == 1  # link + copy of one object; listed size 999
    btc = next(series for series in document["series"] if series["symbol"] == "BTC")
    assert (btc["first"], btc["last"], btc["files"], btc["absent_ranges"]) == ("2021-08-01", "2021-08-03", 2, [["2021-08-02", "2021-08-02"]])
    manifest["files"][0]["size_bytes"] = len(b"same bytes")
    (root / ri.REPLAY_DATASETS / "BTCUSDT_A/manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    assert ri.build_replay_inventory(root, 1)["totals"]["manifest_mismatches"] == 0
    verified = ri.build_replay_inventory(root, 1, verify_sha256=True)
    assert verified["totals"]["manifest_mismatches"] == 1 and "sha256" in verified["manifest_mismatches"][0]["problem"]


# ---------------------------------------------------------------- plan


def test_plan_takes_complete_wanted_months_monthly_and_the_rest_daily(tmp_path):
    root = build_lake_root(tmp_path)
    for day in range(1, 31):
        _local_day(root, "BTCUSDT_X", "BTCUSDT", f"2026-07-{day:02d}")
    objects: dict[str, bytes] = {}
    for month in ("2026-07", "2026-08"):
        _archive_object(objects, _monthly_key("BTCUSDT", "klines", month), month.encode() * 10)
    for day in ["2026-07-29", "2026-07-30", "2026-07-31"] + [f"2026-08-{d:02d}" for d in range(1, 32)] + ["2026-09-01", "2026-09-02"]:
        _archive_object(objects, _daily_key("BTCUSDT", "klines", day), day.encode())
    _archive_object(objects, _daily_key("BTCUSDT", "klines", "2026-09-03"), b"no checksum", checksum=False)
    archive = FakeArchive(objects, page_size=7)
    plan = bv.build_download_plan(root, _client(archive), "2026-09-03", full_symbols=(), symbols=("BTC",), streams=("bars_1m",))
    chosen = [(item["cadence"], item["period"]) for item in plan["objects"]]
    assert chosen == [("daily", "2026-07-31"), ("monthly", "2026-08"), ("daily", "2026-09-01"), ("daily", "2026-09-02")]
    assert plan["unavailable_days"] == [{"symbol": "BTC", "stream": "bars_1m", "day": "2026-09-03", "reason": "no listed object"}]
    assert plan["monthly_superseded"] == []
    assert plan["planned_bytes"] == sum(len(objects[item["key"]]) + len(objects[item["key"] + ".CHECKSUM"]) for item in plan["objects"])
    assert any("marker=" in url for url in archive.urls) and all(url.startswith(bv.LISTING_URL) for url in archive.urls)


def test_a_monthly_file_older_than_a_daily_file_of_its_month_is_superseded_by_the_daily_files(tmp_path):
    root = build_lake_root(tmp_path)
    objects: dict[str, bytes] = {}
    _archive_object(objects, _monthly_key("BNBUSDT", "markPriceKlines", "2026-06"), b"monthly without a late day")
    for day in range(1, 31):
        _archive_object(objects, _daily_key("BNBUSDT", "markPriceKlines", f"2026-06-{day:02d}"), b"d")
    late = _daily_key("BNBUSDT", "markPriceKlines", "2026-06-29")
    modified = {key: "2026-07-01T10:31:50.000Z" for key in objects if "/daily/" in key}  # dailies published before the monthly ...
    modified |= {late: "2026-07-23T18:30:18.000Z", _monthly_key("BNBUSDT", "markPriceKlines", "2026-06"): "2026-07-02T11:47:55.000Z"}  # ... but one, after it
    archive = FakeArchive(objects, modified=modified)
    plan = bv.build_download_plan(root, _client(archive), "2026-06-30", full_symbols=("BNB",), symbols=("BNB",), streams=("mark_1m",))
    assert [item["cadence"] for item in plan["objects"]] == ["daily"] * 30
    assert plan["monthly_superseded"] == [
        {"symbol": "BNB", "stream": "mark_1m", "month": "2026-06", "monthly_last_modified": "2026-07-02T11:47:55.000Z", "newer_daily_files": 1, "days_without_daily_file": 0, "taken": "daily"}
    ]
    del objects[_daily_key("BNBUSDT", "markPriceKlines", "2026-06-10")]  # a day only the monthly holds → the monthly is kept
    kept = bv.build_download_plan(root, _client(FakeArchive(objects, modified=modified)), "2026-06-30", full_symbols=("BNB",), symbols=("BNB",), streams=("mark_1m",))
    assert [(item["cadence"], item["period"]) for item in kept["objects"]] == [("monthly", "2026-06")] and kept["unavailable_days"] == []
    assert kept["monthly_superseded"][0]["taken"] == "monthly" and kept["monthly_superseded"][0]["days_without_daily_file"] == 1


def test_full_symbol_plan_starts_at_the_first_listed_period(tmp_path):
    root = build_lake_root(tmp_path)
    objects: dict[str, bytes] = {}
    for month in ("2020-02", "2020-03"):
        _archive_object(objects, _monthly_key("BNBUSDT", "markPriceKlines", month), b"m" * 5)
    for day in ("2020-02-10", "2020-04-01", "2020-04-02"):
        _archive_object(objects, _daily_key("BNBUSDT", "markPriceKlines", day), b"d")
    plan = bv.build_download_plan(root, _client(FakeArchive(objects)), "2020-04-02", full_symbols=("BNB",), symbols=("BNB",), streams=("mark_1m",))
    assert [(item["cadence"], item["period"]) for item in plan["objects"]] == [("monthly", "2020-02"), ("monthly", "2020-03"), ("daily", "2020-04-01"), ("daily", "2020-04-02")]
    assert plan["objects"][0]["local_path"] == "monthly/markPriceKlines/BNBUSDT/1m/BNBUSDT-1m-2020-02.zip"


# ---------------------------------------------------------------- client


def test_client_refuses_other_hosts_and_schemes_before_any_request():
    archive = FakeArchive({})
    client = _client(archive)
    for url in ("https://example.com/data/futures/um/x.zip", "http://data.binance.vision/data/futures/um/x.zip", "ftp://data.binance.vision/x"):
        with pytest.raises(bv.ArchiveError, match="only https GET"):
            client.fetch_bytes(url)
    assert archive.urls == []


def test_client_retries_503_with_backoff_and_does_not_retry_404():
    calls: list[str] = []

    def flaky(request, timeout):
        calls.append(request.full_url)
        if len(calls) < 3:
            raise urllib.error.HTTPError(request.full_url, 503, "busy", {}, None)
        return FakeResponse(b"ok")

    sleeps: list[float] = []
    assert bv.ArchiveClient(flaky, sleep=sleeps.append).fetch_bytes(f"{bv.OBJECT_URL}/k")[0] == b"ok"
    assert sleeps == [2.0, 4.0]
    with pytest.raises(bv.ArchiveError, match="HTTP 404"):
        _client(FakeArchive({}), sleeps).fetch_bytes(f"{bv.OBJECT_URL}/missing")
    assert sleeps == [2.0, 4.0]


# ---------------------------------------------------------------- download · prune · sources


def _plan_for(root: Path, objects: dict[str, bytes], keys: list[tuple[str, str, str, str]]) -> dict:
    items = []
    for key, symbol, cadence, period in keys:
        item = bv.ListedObject(key, len(objects[key]), LISTED_AT)
        checksum = bv.ListedObject(key + ".CHECKSUM", len(objects[key + ".CHECKSUM"]), LISTED_AT)
        items.append(bv._build_plan_item(symbol, "bars_1m", cadence, period, (item, checksum)))
    return {"objects": items, "planned_bytes": 0}


def test_download_verifies_checksum_records_provenance_and_skips_present(tmp_path):
    root = build_lake_root(tmp_path)
    objects: dict[str, bytes] = {}
    key = _monthly_key("BNBUSDT", "klines", "2020-02")
    _archive_object(objects, key, b"zip bytes")
    archive = FakeArchive(objects)
    plan = _plan_for(root, objects, [(key, "BNB", "monthly", "2020-02")])
    assert bv.execute_download_plan(root, _client(archive), plan) == {
        "planned": 1, "downloaded": 1, "already_present": 0, "already_ingested": 0, "downloaded_bytes": 9, "retired_superseded_monthly": 0,
    }
    target = root / bv.DOWNLOAD_DIR / "monthly/klines/BNBUSDT/1m/BNBUSDT-1m-2020-02.zip"
    record = bv.load_download_manifest(root)["objects"][0]
    assert target.read_bytes() == b"zip bytes" and record["sha256"] == hashlib.sha256(b"zip bytes").hexdigest() == record["checksum_sha256"]
    assert record["last_modified"] == "Mon, 01 Sep 2026 05:03:43 GMT" and record["url"] == f"{bv.OBJECT_URL}/{key}" and record["pruned_at_us"] is None
    archive.urls.clear()
    assert bv.execute_download_plan(root, _client(archive), plan)["already_present"] == 1 and archive.urls == []
    objects[key + ".CHECKSUM"] = f"{'1' * 64}  BNBUSDT-1m-2020-02.zip\n".encode()
    target.unlink()
    with pytest.raises(bv.ArchiveError, match="differ from CHECKSUM"):
        bv.execute_download_plan(root, _client(archive), plan)
    assert not target.exists() and not target.with_name(target.name + ".part").exists()


def test_prune_deletes_only_downloads_the_lake_manifest_lists_as_ingested(tmp_path):
    root = build_lake_root(tmp_path)
    objects: dict[str, bytes] = {}
    kept_key, gone_key = _daily_key("BTCUSDT", "klines", "2026-09-01"), _daily_key("BTCUSDT", "klines", "2026-09-02")
    _archive_object(objects, kept_key, b"not ingested")
    _archive_object(objects, gone_key, b"ingested")
    bv.execute_download_plan(root, _client(FakeArchive(objects)), _plan_for(root, objects, [(kept_key, "BTC", "daily", "2026-09-01"), (gone_key, "BTC", "daily", "2026-09-02")]))
    lake_file = write_lake_file(root, "binance_um", "BTC", "bars_1m", bar_columns([1_788_220_800_000_000]))
    source = {"uri": f"{bv.OBJECT_URL}/{gone_key}", "sha256": hashlib.sha256(b"ingested").hexdigest(), "bytes": 8, "source_revision": "x", "retrieved_at_us": 1, "job_id": "j"}
    manifest = write_manifest(root, "binance_um", [build_series_entry(root, "BTC", "bars_1m", [lake_file], [source])])
    gone = root / bv.DOWNLOAD_DIR / "daily/klines/BTCUSDT/1m/BTCUSDT-1m-2026-09-02.zip"
    dry = bv.prune_downloads(root, manifest, dry_run=True)
    assert dry["deleted"] == ["daily/klines/BTCUSDT/1m/BTCUSDT-1m-2026-09-02.zip"] and gone.exists()
    real = bv.prune_downloads(root, manifest, dry_run=False)
    assert real["deleted"] == dry["deleted"] and real["kept_not_ingested"] == 1 and not gone.exists()
    assert (root / bv.DOWNLOAD_DIR / "daily/klines/BTCUSDT/1m/BTCUSDT-1m-2026-09-01.zip").exists()
    records = {record["period"]: record for record in bv.load_download_manifest(root)["objects"]}
    assert records["2026-09-02"]["pruned_reason"] == bv.PRUNED_INGESTED and records["2026-09-01"]["pruned_at_us"] is None
    assert bv.prune_downloads(root, manifest, dry_run=False)["already_pruned"] == 1
    replan = _plan_for(root, objects, [(gone_key, "BTC", "daily", "2026-09-02")])
    assert bv.execute_download_plan(root, _client(FakeArchive(objects)), replan)["already_ingested"] == 1 and not gone.exists()


def test_sources_prefer_monthly_downloads_and_collapse_local_hard_links(tmp_path):
    root = build_lake_root(tmp_path)
    first = _local_day(root, "BTCUSDT_A", "BTCUSDT", "2026-07-30", b"local day")
    second = root / ri.REPLAY_DATASETS / "BTCUSDT_B/daily/klines/BTCUSDT/1m/BTCUSDT-1m-2026-07-30.zip"
    second.parent.mkdir(parents=True)
    os.link(first, second)
    listed = {"digest": "d" * 64, "files": [{"relative_path": "daily/klines/BTCUSDT/1m/BTCUSDT-1m-2026-07-30.zip", "status": "present", "size_bytes": 9, "sha256": hashlib.sha256(b"local day").hexdigest()}]}
    (root / ri.REPLAY_DATASETS / "BTCUSDT_B/manifest.json").write_text(json.dumps(listed), encoding="utf-8")
    _local_day(root, "BTCUSDT_A", "BTCUSDT", "2026-08-05", b"superseded by the monthly download")
    objects: dict[str, bytes] = {}
    daily, monthly = _daily_key("BTCUSDT", "klines", "2026-07-31"), _monthly_key("BTCUSDT", "klines", "2026-08")
    _archive_object(objects, daily, b"daily")
    _archive_object(objects, monthly, b"monthly")
    bv.execute_download_plan(root, _client(FakeArchive(objects)), _plan_for(root, objects, [(daily, "BTC", "daily", "2026-07-31"), (monthly, "BTC", "monthly", "2026-08")]))
    sources = bv.resolve_binance_sources(root, "BTC", "bars_1m", "2026-07", "2026-08")
    assert [source.uri for source in sources] == [
        "data/replay/datasets/BTCUSDT_B/daily/klines/BTCUSDT/1m/BTCUSDT-1m-2026-07-30.zip",
        f"{bv.OBJECT_URL}/{daily}",
        f"{bv.OBJECT_URL}/{monthly}",
    ]
    assert "manifest.json digest" in sources[0].source_revision and sources[0].sha256 == hashlib.sha256(b"local day").hexdigest()
    assert sources[2].coverage == (1_785_542_400_000_000, 1_788_220_800_000_000) and sources[1].source_revision.startswith("CHECKSUM sha256")
    late = _daily_key("BTCUSDT", "klines", "2026-08-29")
    _archive_object(objects, late, b"late day")
    superseding = {**_plan_for(root, objects, [(late, "BTC", "daily", "2026-08-29")]), "monthly_superseded": [{"symbol": "BTC", "stream": "bars_1m", "month": "2026-08", "taken": "daily"}]}
    assert bv.execute_download_plan(root, _client(FakeArchive(objects)), superseding)["retired_superseded_monthly"] == 1
    assert not (root / bv.DOWNLOAD_DIR / "monthly/klines/BTCUSDT/1m/BTCUSDT-1m-2026-08.zip").exists()
    retired = next(record for record in bv.load_download_manifest(root)["objects"] if record["cadence"] == "monthly")
    assert retired["pruned_reason"] == bv.PRUNED_SUPERSEDED
    august = bv.resolve_binance_sources(root, "BTC", "bars_1m", "2026-08", "2026-08")
    assert bv.compute_source_month_range(root, "BTC", "bars_1m") == ("2026-07", "2026-08") and bv.compute_source_month_range(root, "SOL", "bars_1m") is None
    assert [source.uri.rsplit("/", 1)[-1] for source in august] == ["BTCUSDT-1m-2026-08-05.zip", "BTCUSDT-1m-2026-08-29.zip"]  # daily files supersede the monthly
    (root / bv.DOWNLOAD_DIR / "daily/klines/BTCUSDT/1m/BTCUSDT-1m-2026-08-29.zip").unlink()  # maintenance GC removed a download
    with pytest.raises(bv.ArchiveError, match="gone"):
        bv.resolve_binance_sources(root, "BTC", "bars_1m", "2026-08", "2026-08")
