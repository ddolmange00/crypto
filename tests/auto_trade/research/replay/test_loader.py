"""S12 local-input seam: temporary archives/captures only, no network or runtime."""
from __future__ import annotations

import hashlib
import io
import json
import tracemalloc
import zipfile
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.research.replay.dataset import (
    CapturedDepthFile, CapturedFundingFile, DatasetFile, DatasetIntegrityError, DatasetManifest, FileStatus,
)
from auto_trade.research.replay.loader import AGG_TRADES_CSV_HEADER, load_dataset
from auto_trade.research.replay.clock import VirtualClock
from auto_trade.research.replay.transport import (
    AGG_TRADES_SERIES, CAPTURED_DEPTH_SERIES, HistoricalDatasetGap, HistoricalTransport,
    FUNDING_RATE_SERIES, CAPTURED_FUNDING_REPLAY_SOURCE, SeriesKey, captured_depth_content_digest,
)
from auto_trade.market_data.sources.binance_rest import BinancePublicRestSource

START = datetime(2026, 9, 1, tzinfo=timezone.utc)
SYMBOL = "BTCUSDT"


def _manifest(root, entries=(), attachment=None, funding=None):
    root.mkdir(parents=True, exist_ok=True)
    manifest = DatasetManifest(
        dataset_id="local-seam-test", symbol=SYMBOL, start_date=START.date(),
        end_date=(START + timedelta(days=20)).date(), intervals=("1m",), files=tuple(entries),
        captured_depth=attachment,
        captured_funding=funding,
    )
    manifest.write(root / "manifest.json", built_at=START)
    return manifest


def _archive(root, day=0, first_id=10, count=3, *, header=True, mutate=None):
    when = START + timedelta(days=day)
    rows = [[str(first_id + n), "60000.001", "1.500", str(first_id + n),
             str(first_id + n), str(int(when.timestamp() * 1000) + n), "true"]
            for n in range(count)]
    if mutate:
        mutate(rows)
    body = (",".join(AGG_TRADES_CSV_HEADER) + "\n") if header else ""
    body += "\n".join(",".join(row) for row in rows)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("aggTrades.csv", body)
    payload = buffer.getvalue()
    name = f"aggTrades-{when.date()}.zip"
    root.mkdir(parents=True, exist_ok=True)
    (root / name).write_bytes(payload)
    return DatasetFile(
        series="aggTrades", interval="", partition=str(when.date()), relative_path=name,
        status=FileStatus.PRESENT, sha256=hashlib.sha256(payload).hexdigest(), size_bytes=len(payload),
    )


def _capture(root, *, event=None, receipt=None, mutate=None):
    source = "passive_measurement_decision_book"
    receipt = receipt or START + timedelta(seconds=3, microseconds=123456)
    payload = {"lastUpdateId": 99, "bids": [["60000", "2"]], "asks": [["60001", "3"]]}
    row = {"symbol": SYMBOL, "source": source, "event_time": None if event is None else event.isoformat(),
           "received_at": receipt.isoformat(), "payload": payload,
           "content_sha256": captured_depth_content_digest(
               symbol=SYMBOL, source=source, event_time=event, received_at=receipt, payload=payload)}
    if mutate:
        mutate(row)
    body = json.dumps({"schema": "captured_depth.v1", "symbol": SYMBOL,
                       "source": source, "snapshots": [row]}).encode()
    (root / "captured-depth.json").write_bytes(body)
    return CapturedDepthFile("captured-depth.json", hashlib.sha256(body).hexdigest(), len(body), SYMBOL, source)


@pytest.mark.parametrize("header", [False, True])
def test_archive_wire_quantity_and_native_typed_legacy_basis(tmp_path, header):
    _manifest(tmp_path, [_archive(tmp_path, header=header)])
    loaded = load_dataset(tmp_path)
    rows = loaded.provider(SeriesKey(AGG_TRADES_SERIES, SYMBOL))
    assert rows[0]["q"] == "1.500" and "nq" not in rows[0]
    clock = VirtualClock(START)
    clock.advance(0.001)
    source = BinancePublicRestSource(HistoricalTransport(clock=clock, dataset=loaded.provider))
    trades = source.agg_trades(SYMBOL, start_time=START)
    assert [trade.aggregate_id for trade in trades] == [10, 11]
    assert trades[0].quantity == 1.5 and trades[0].normal_quantity is None
    assert trades[0].queue_quantity_basis == "legacy_total_quantity_assumed"
    assert trades[0].reception_basis == "archive_event_time_assumed"


def test_archive_pages_cross_partition_and_missing_day_does_not_prove_coverage(tmp_path):
    entries = [_archive(tmp_path, 0), _archive(tmp_path, 1, 13), _archive(tmp_path, 3, 16)]
    _manifest(tmp_path, entries)
    loaded = load_dataset(tmp_path)
    rows = loaded.provider(SeriesKey(AGG_TRADES_SERIES, SYMBOL))
    assert [row["a"] for row in rows[2:5]] == [12, 13, 14]
    assert len(rows.coverage_intervals_ms) == 2
    clock = VirtualClock(START)
    clock.advance(86400 + 0.002)
    source = BinancePublicRestSource(HistoricalTransport(clock=clock, dataset=loaded.provider))
    assert [row.aggregate_id for row in source.agg_trades(SYMBOL, from_id=12)] == [12, 13, 14, 15]
    clock.advance(86400)
    with pytest.raises(HistoricalDatasetGap, match="coverage"):
        source.agg_trades(SYMBOL, from_id=16)


@pytest.mark.parametrize("mutate", [
    lambda rows: rows[1].__setitem__(0, "999"),
    lambda rows: rows[1].__setitem__(5, str(int(START.timestamp() * 1000) - 1)),
    lambda rows: rows[0].__setitem__(6, "1"),
    lambda rows: rows[0].__setitem__(2, "NaN"),
    lambda rows: rows[0].append("0"),
])
def test_malformed_archive_never_becomes_empty_tape(tmp_path, mutate):
    _manifest(tmp_path, [_archive(tmp_path, mutate=mutate)])
    with pytest.raises(DatasetIntegrityError):
        load_dataset(tmp_path).provider(SeriesKey(AGG_TRADES_SERIES, SYMBOL))


def test_full_daily_header_proves_empty_but_zero_byte_csv_does_not(tmp_path):
    entry = _archive(tmp_path, count=0)
    _manifest(tmp_path, [entry])
    loaded = load_dataset(tmp_path)
    clock = VirtualClock(START)
    source = BinancePublicRestSource(HistoricalTransport(clock=clock, dataset=loaded.provider))
    assert source.agg_trades(SYMBOL, start_time=START) == ()
    _manifest(tmp_path, [_archive(tmp_path, count=0, header=False)])
    with pytest.raises(DatasetIntegrityError, match="empty archive"):
        load_dataset(tmp_path)


def test_adjacent_partition_id_gap_and_wrong_day_are_rejected(tmp_path):
    _manifest(tmp_path, [_archive(tmp_path, 0), _archive(tmp_path, 1, 50)])
    with pytest.raises(DatasetIntegrityError, match="ID gap"):
        load_dataset(tmp_path).provider(SeriesKey(AGG_TRADES_SERIES, SYMBOL))
    misplaced = replace(_archive(tmp_path), partition="2026-09-02")
    _manifest(tmp_path, [misplaced])
    with pytest.raises(DatasetIntegrityError, match="outside"):
        load_dataset(tmp_path).provider(SeriesKey(AGG_TRADES_SERIES, SYMBOL))


def test_partition_checksum_rechecked_after_eviction(tmp_path):
    entries = [_archive(tmp_path, day, 10 + 3 * day) for day in range(3)]
    _manifest(tmp_path, entries)
    rows = load_dataset(tmp_path).provider(SeriesKey(AGG_TRADES_SERIES, SYMBOL))
    for index in (0, 3, 6):
        assert rows[index]["a"] == 10 + index
    assert rows.resident_partitions == 2
    target = tmp_path / entries[0].relative_path
    damaged = bytearray(target.read_bytes())
    damaged[-1] ^= 1
    target.write_bytes(damaged)
    with pytest.raises(DatasetIntegrityError, match="checksum mismatch"):
        rows[0]


def test_small_multi_partition_peak_is_bounded_by_partition_not_history(tmp_path):
    def peak(days):
        root = tmp_path / str(days)
        _manifest(root, [_archive(root, day, 10 + 1500 * day, 1500) for day in range(days)])
        tracemalloc.start()
        try:
            rows = load_dataset(root).provider(SeriesKey(AGG_TRADES_SERIES, SYMBOL))
            for day in range(days):
                page = rows[day * 1500:day * 1500 + 1000]
                assert len(page) == 1000 and rows.resident_partitions <= 2
                del page
            return tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
    two, eight = peak(2), peak(8)
    print(f"aggTrades tracemalloc peak: 2x1500={two:,} B; 8x1500={eight:,} B")
    assert eight < two * 1.8  # history grew 4x; resident rows must not.


def test_capture_attachment_exposes_declared_key_and_preserves_original_evidence(tmp_path):
    attachment = _capture(tmp_path)
    _manifest(tmp_path, attachment=attachment)
    loaded = load_dataset(tmp_path)
    key = SeriesKey(CAPTURED_DEPTH_SERIES, SYMBOL)
    assert key in loaded.planned_series
    row = loaded.provider(key)[0]
    assert row.event_time is None
    assert row.received_at == START + timedelta(seconds=3, microseconds=123456)
    assert row.source == "passive_measurement_decision_book"


@pytest.mark.parametrize("mutate", [
    lambda row: row.__setitem__("received_at", (START + timedelta(seconds=4)).isoformat()),
    lambda row: row["payload"]["bids"][0].__setitem__(1, "9"),
    lambda row: row.__setitem__("symbol", "ETHUSDT"),
])
def test_capture_rehashed_export_cannot_hide_changed_canonical_record(tmp_path, mutate):
    # File checksum is valid after mutation; per-record evidence still rejects it.
    _manifest(tmp_path, attachment=_capture(tmp_path, mutate=mutate))
    with pytest.raises(DatasetIntegrityError, match="captured depth"):
        load_dataset(tmp_path)


def test_capture_bytes_are_reverified_between_load_and_first_consumer(tmp_path):
    _manifest(tmp_path, attachment=_capture(tmp_path))
    loaded = load_dataset(tmp_path)
    (tmp_path / "captured-depth.json").write_text("{}")
    with pytest.raises(DatasetIntegrityError, match="size mismatch"):
        loaded.provider(SeriesKey(CAPTURED_DEPTH_SERIES, SYMBOL))


def _funding_row(day, *, rate="-0.00001000", mark="2466.98020155"):
    return {"symbol": SYMBOL, "fundingTime": int((START + timedelta(days=day)).timestamp() * 1000),
            "fundingRate": rate, "markPrice": mark}


def _funding_capture(root, rows=None, *, mutate=None, limit=100):
    rows = [_funding_row(0), _funding_row(1), _funding_row(2)] if rows is None else rows
    receipt = START + timedelta(days=3, microseconds=123456)
    body = json.dumps(rows, separators=(",", ":"))
    body_sha = hashlib.sha256(body.encode()).hexdigest()
    source = "binance_usdm_funding_history"
    document = {
        "schema": "funding_history_capture.v1", "symbol": SYMBOL, "source": source,
        "request_url": f"https://fapi.binance.com/fapi/v1/fundingRate?limit={limit}&symbol={SYMBOL}",
        "status_code": 200, "received_at": receipt.isoformat(), "body": body,
        "body_sha256": body_sha, "hash_scope": "decoded_utf8_response_body",
        "facts": [{"settlement_at": datetime.fromtimestamp(row["fundingTime"] / 1000, timezone.utc).isoformat(),
                   "funding_rate": float(row["fundingRate"]), "mark_price": float(row["markPrice"]),
                   "available_at": receipt.isoformat(), "source": source} for row in rows],
    }
    if mutate:
        mutate(document)
    payload = json.dumps(document).encode()
    path = root / "funding-history.json"
    path.write_bytes(payload)
    return CapturedFundingFile(path.name, hashlib.sha256(payload).hexdigest(), len(payload),
                               SYMBOL, source, receipt, document["body_sha256"])


def _missing_month(month="2026-09", *, series=FUNDING_RATE_SERIES):
    return DatasetFile(series=series, interval="", partition=month,
                       relative_path=f"monthly/{series}/{SYMBOL}/{month}.zip", status=FileStatus.MISSING)


def _funding_archive(root, rows):
    body = "calc_time,funding_interval_hours,last_funding_rate\n"
    body += "\n".join(f"{row['fundingTime']},8,{row['fundingRate']}" for row in rows)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("funding.csv", body)
    payload = buffer.getvalue()
    path = root / "monthly-funding.zip"
    path.write_bytes(payload)
    return DatasetFile(FUNDING_RATE_SERIES, "", "2026-09", path.name, FileStatus.PRESENT,
                       hashlib.sha256(payload).hexdigest(), len(payload))


def test_funding_attachment_uses_existing_parser_and_keeps_original_mark_and_receipt(tmp_path):
    attachment = _funding_capture(tmp_path)
    missing = _missing_month()
    _manifest(tmp_path, [missing], funding=attachment)
    loaded = load_dataset(tmp_path)
    rows = loaded.provider(SeriesKey(FUNDING_RATE_SERIES, SYMBOL))
    assert len(rows) == 3
    assert rows[0]["markPrice"] == "2466.98020155"
    assert rows[0]["_captureReceivedAt"] == attachment.received_at.isoformat()
    assert rows[0]["_captureBodySha256"] == attachment.body_sha256
    assert rows[0]["_markPriceSource"] == CAPTURED_FUNDING_REPLAY_SOURCE
    assert rows[0]["_replayAvailability"] == "eventtime_assumed"
    assert loaded.manifest.missing_files == (missing,)
    assert loaded.captured_funding_coverage.start == START
    assert loaded.captured_funding_coverage.end == START + timedelta(days=2)


def test_funding_coverage_only_excuses_its_missing_months_proven_run_span(tmp_path):
    missing = _missing_month()
    unrelated = _missing_month(series="metrics")
    _manifest(tmp_path, [missing, unrelated], funding=_funding_capture(tmp_path))
    loaded = load_dataset(tmp_path)
    assert not loaded.captured_funding_covers_missing(missing)  # manifest extends past last fact
    assert loaded.captured_funding_covers_missing(missing, start=START, end=START + timedelta(days=2))
    assert not loaded.captured_funding_covers_missing(
        missing, start=START, end=START + timedelta(days=2, microseconds=1))
    assert not loaded.captured_funding_covers_missing(
        unrelated, start=START, end=START + timedelta(days=1))
    assert not loaded.captured_funding_covers_missing(_missing_month("2026-10"))
    assert not loaded.captured_funding_covers_missing(
        missing, start=START - timedelta(microseconds=1), end=START)
    with pytest.raises(ValueError, match="both"):
        loaded.captured_funding_covers_missing(missing, start=START)
    with pytest.raises(ValueError, match="aware"):
        loaded.captured_funding_covers_missing(missing, start=START.replace(tzinfo=None), end=START)
    manifest = replace(loaded.manifest, end_date=(START + timedelta(days=1)).date())
    manifest.write(tmp_path / "manifest.json", built_at=START)
    assert load_dataset(tmp_path).captured_funding_covers_missing(missing)


def test_funding_limited_page_does_not_prove_a_preceding_window_or_receipt_tail(tmp_path):
    missing = _missing_month()
    _manifest(tmp_path, [missing], funding=_funding_capture(tmp_path, [_funding_row(1)], limit=1))
    loaded = load_dataset(tmp_path)
    at = START + timedelta(days=1)
    assert loaded.captured_funding_covers_missing(missing, start=at, end=at)
    assert not loaded.captured_funding_covers_missing(missing, start=START, end=at)
    assert not loaded.captured_funding_covers_missing(missing, start=at, end=at + timedelta(microseconds=1))


def test_funding_proof_clips_manifest_window_per_month_without_excusing_other_missing_months(tmp_path):
    august, september = _missing_month("2026-08"), _missing_month()
    original = _manifest(tmp_path, [august, september], funding=_funding_capture(tmp_path))
    manifest = replace(original, start_date=START.date().replace(month=8, day=2), end_date=START.date())
    manifest.write(tmp_path / "manifest.json", built_at=START)
    loaded = load_dataset(tmp_path)
    assert loaded.captured_funding_covers_missing(september)
    assert not loaded.captured_funding_covers_missing(august)
    assert loaded.manifest.missing_files == (august, september)


@pytest.mark.parametrize("mutate", [
    lambda doc: doc.__setitem__("body", doc["body"].replace("2466", "2467")),
    lambda doc: doc.__setitem__("received_at", (START + timedelta(days=4)).isoformat()),
    lambda doc: doc.__setitem__("source", "archive_funding"),
    lambda doc: doc.__setitem__("status_code", 500),
    lambda doc: doc.__setitem__("hash_scope", "original_http_bytes"),
    lambda doc: doc.__setitem__("request_url", doc["request_url"].replace("fundingRate", "premiumIndex")),
    lambda doc: doc.__setitem__("request_url", doc["request_url"] + "&startTime=0"),
    lambda doc: doc["facts"][0].__setitem__("mark_price", 999),
    lambda doc: doc["facts"][0].__setitem__("funding_rate", True),
    lambda doc: doc["facts"][0].__setitem__("available_at", START.isoformat()),
    lambda doc: doc["facts"].pop(),
])
def test_funding_valid_file_hash_cannot_hide_body_fact_receipt_or_source_corruption(tmp_path, mutate):
    _manifest(tmp_path, [_missing_month()], funding=_funding_capture(tmp_path, mutate=mutate))
    with pytest.raises(DatasetIntegrityError, match="captured funding"):
        load_dataset(tmp_path)


@pytest.mark.parametrize("rows", [
    [],
    [_funding_row(0), _funding_row(0)],
    [_funding_row(1), _funding_row(0)],
    [_funding_row(4)],  # event is after original receipt
    [{**_funding_row(0), "symbol": "ETHUSDT"}],
    [_funding_row(0, mark="0")],
])
def test_funding_parser_and_order_contract_reject_invalid_response_evidence(tmp_path, rows):
    _manifest(tmp_path, [_missing_month()], funding=_funding_capture(tmp_path, rows))
    with pytest.raises(DatasetIntegrityError, match="captured funding"):
        load_dataset(tmp_path)


def test_funding_matching_archive_overlap_is_one_charge_with_original_capture_mark(tmp_path):
    archive_rows = [_funding_row(0, rate="-0.00001"), _funding_row(1, rate="-0.00001")]
    archive = _funding_archive(tmp_path, archive_rows)
    _manifest(tmp_path, [archive], funding=_funding_capture(tmp_path))
    loaded = load_dataset(tmp_path)
    rows = loaded.provider(SeriesKey(FUNDING_RATE_SERIES, SYMBOL))
    assert len(rows) == 3 and len({row["fundingTime"] for row in rows}) == 3
    assert rows[0]["markPrice"] == "2466.98020155"
    assert rows[0]["_markPriceSource"] == CAPTURED_FUNDING_REPLAY_SOURCE
    assert not loaded.captured_funding_covers_missing(archive, start=START, end=START)


@pytest.mark.parametrize("archive_rows", [
    [_funding_row(0, rate="0.00001")],  # opposite cash sign
    [_funding_row(0), _funding_row(0.5), _funding_row(1)],  # different charge event set
    [_funding_row(0), _funding_row(2)],  # captured middle settlement absent in overlapping archive
])
def test_funding_archive_economic_or_event_conflict_is_rejected_before_guard(tmp_path, archive_rows):
    archive = _funding_archive(tmp_path, archive_rows)
    _manifest(tmp_path, [archive], funding=_funding_capture(tmp_path))
    with pytest.raises(DatasetIntegrityError, match="conflict"):
        load_dataset(tmp_path)


def test_funding_first_consumer_rechecks_file_before_coverage_proof(tmp_path):
    missing = _missing_month()
    _manifest(tmp_path, [missing], funding=_funding_capture(tmp_path))
    loaded = load_dataset(tmp_path)
    (tmp_path / "funding-history.json").write_text("{}")
    with pytest.raises(DatasetIntegrityError, match="size mismatch"):
        loaded.captured_funding_covers_missing(missing, start=START, end=START)


def test_funding_capture_flows_through_pit_transport_and_native_parser_without_mark_candles(tmp_path):
    _manifest(tmp_path, [_missing_month()], funding=_funding_capture(tmp_path))
    loaded = load_dataset(tmp_path)
    clock = VirtualClock(START - timedelta(microseconds=1))
    transport = HistoricalTransport(clock=clock, dataset=loaded.provider)
    source = BinancePublicRestSource(transport)
    assert source.funding_rate_history(SYMBOL) == ()
    clock.advance(0.000001)
    first = source.funding_rate_history(SYMBOL)
    assert len(first) == 1 and first[0].settlement_at == START
    assert first[0].source == CAPTURED_FUNDING_REPLAY_SOURCE
    assert first[0].mark_price == 2466.98020155
    assert first[0].available_at == START  # replay assumption; original receipt remains in attachment
    clock.advance(86400)
    second = source.funding_rate_history(SYMBOL)
    assert len(second) == 2 and second[0].digest == first[0].digest
    assert second[0].available_at == clock.now()
    assert loaded.manifest.captured_funding.received_at > clock.now()
