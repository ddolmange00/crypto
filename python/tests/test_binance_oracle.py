"""crypto_etl.sources.binance_oracle (PLAN I23 C30-04): oracle kline plan (lake span, FINAL_LOCK cells skipped, 1w/1mo
monthly only), download through the shared CHECKSUM downloader, and the exact row reader (provisional rows flagged)."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from crypto_etl import holdout
from crypto_etl.sources import binance_oracle as bo
from crypto_etl.sources import binance_vision as bv
from lake_testkit import bar_columns, build_lake_root, build_series_entry, final_lock, write_lake_file, write_manifest
from test_binance_vision import FakeArchive, _archive_object, _client

AUG1_MS = holdout.utc_us(2021, 8, 1) // 1000
DAY_MS = 86_400_000
ETH_ONLY = final_lock("HF-ETH", ("ETH",), holdout.utc_us(2019, 9, 8), holdout.utc_us(2021, 5, 1))  # a seeded ledger with no BTC lock
HEADER = "open_time,open,high,low,close,volume,close_time,quote_volume,count,taker_buy_volume,taker_buy_quote_volume,ignore"


def _lake(tmp_path: Path, entries: list) -> Path:
    root = build_lake_root(tmp_path, entries)
    august = write_lake_file(root, "binance_um", "BTC", "bars_1m", bar_columns([holdout.utc_us(2021, 8, 1), holdout.utc_us(2021, 8, 31, 23, 59)]))
    september = write_lake_file(root, "binance_um", "BTC", "bars_1m", bar_columns([holdout.utc_us(2021, 9, 1), holdout.utc_us(2021, 9, 2, 23, 59)]), seq=1)
    write_manifest(root, "binance_um", [build_series_entry(root, "BTC", "bars_1m", [august, september])])
    return root


def _kline(open_ms: int, span_ms: int, prices: tuple[str, str, str, str], volume: str) -> str:
    return ",".join([str(open_ms), *prices, volume, str(open_ms + span_ms - 1), "1.0", "1", "0.5", "0.5", "0"])


def _zip(name: str, lines: list[str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(name, "\n".join(lines) + "\n")
    return buffer.getvalue()


def _key(cadence: str, interval: str, period: str) -> str:
    return f"data/futures/um/{cadence}/klines/BTCUSDT/{interval}/BTCUSDT-{interval}-{period}.zip"


def _archive() -> dict[str, bytes]:
    objects: dict[str, bytes] = {}
    august = [HEADER] + [_kline(AUG1_MS + day * DAY_MS, DAY_MS, ("43810", "43900.5", "43700.25", "43800.1"), "1484603.363") for day in range(31)]
    _archive_object(objects, _key("monthly", "1d", "2021-08"), _zip("BTCUSDT-1d-2021-08.csv", august))
    for day in range(1, 33):  # 2021-08-02 … 2021-09-02
        label = holdout.format_utc(holdout.utc_us(2021, 8, 1) + day * 86_400_000_000)[:10]
        _archive_object(objects, _key("daily", "1d", label), _zip(f"BTCUSDT-1d-{label}.csv", [_kline(AUG1_MS + day * DAY_MS, DAY_MS, ("1", "2", "0.5", "1.5"), "3")]))
    weeks = [_kline(AUG1_MS + (1 + 7 * week) * DAY_MS, 7 * DAY_MS, ("1", "2", "0.5", "1.5"), "7") for week in range(5)]
    weeks.append(_kline(holdout.utc_us(2026, 8, 31) // 1000, 7 * DAY_MS, ("1", "2", "0.5", "1.5"), "7"))  # closes after Last-Modified
    _archive_object(objects, _key("monthly", "1w", "2021-08"), _zip("BTCUSDT-1w-2021-08.csv", weeks))
    _archive_object(objects, _key("monthly", "1mo", "2021-08"), _zip("BTCUSDT-1mo-2021-08.csv", [_kline(AUG1_MS, 31 * DAY_MS, ("1", "2", "0.5", "1.5"), "31")]))
    return objects


def _chosen(plan: dict, stream: str) -> list[tuple[str, str]]:
    return [(item["cadence"], item["period"]) for item in plan["objects"] if item["stream"] == stream]


def test_plan_serves_lake_days_skips_locked_cells_and_keeps_1w_1mo_monthly(tmp_path):
    objects = _archive()
    locked_root = _lake(tmp_path / "locked", [final_lock("HF-T", ("BTC",), holdout.utc_us(2021, 8, 1), holdout.utc_us(2021, 8, 2))])
    locked = bo.build_oracle_plan(locked_root, _client(FakeArchive(objects)), "2021-09-02", symbols=("BTC",))
    assert locked["coverage"]["BTC"] | {"lake_span_us": None} == {"lake_span_us": None, "wanted_days": 32, "locked_days_skipped": 1, "first_day": "2021-08-02", "last_day": "2021-09-02"}
    assert _chosen(locked, "oracle_1d") == [("daily", f"2021-08-{day:02d}") for day in range(2, 32)] + [("daily", "2021-09-01"), ("daily", "2021-09-02")]
    reasons = {(entry["stream"], entry["month"]): entry["reason"] for entry in locked["unavailable_months"]}
    assert reasons == {
        ("oracle_1w", "2021-08"): "its bars touch a FINAL_LOCK window", ("oracle_1w", "2021-09"): "month not complete by --through",
        ("oracle_1mo", "2021-08"): "its bars touch a FINAL_LOCK window", ("oracle_1mo", "2021-09"): "month not complete by --through",
    }
    free = bo.build_oracle_plan(_lake(tmp_path / "free", [ETH_ONLY]), _client(FakeArchive(objects)), "2021-09-02", symbols=("BTC",))
    assert _chosen(free, "oracle_1d") == [("monthly", "2021-08"), ("daily", "2021-09-01"), ("daily", "2021-09-02")]
    assert _chosen(free, "oracle_1w") == [("monthly", "2021-08")] and _chosen(free, "oracle_1mo") == [("monthly", "2021-08")]
    assert free["objects"][0]["local_path"] == "monthly/klines/BTCUSDT/1d/BTCUSDT-1d-2021-08.zip" and free["unavailable_days"] == []
    with pytest.raises(bv.ArchiveError, match="no binance_um bars_1m lake series for ETH"):
        bo.build_oracle_plan(locked_root, _client(FakeArchive(objects)), "2021-09-02", symbols=("ETH",))


def test_download_and_read_are_exact_verified_and_flag_provisional_rows(tmp_path):
    root = _lake(tmp_path, [ETH_ONLY])
    client = _client(FakeArchive(_archive()))
    plan = bo.build_oracle_plan(root, client, "2021-09-02", symbols=("BTC",))
    counts = bv.execute_download_plan(root, client, plan)
    assert counts["downloaded"] == counts["planned"] == 5
    days, provenance = bo.read_oracle_bars(root, "BTC", "oracle_1d")
    assert len(days) == 33 and len(provenance) == 3 and all(bar.final for bar in days)
    first = min(days, key=lambda bar: bar.open_time_us)  # the reader returns rows object by object, not in time order
    assert (first.open_time_us, first.close_time_us) == (holdout.utc_us(2021, 8, 1), holdout.utc_us(2021, 8, 2))
    assert (first.open_e8, first.high_e8, first.low_e8, first.close_e8, first.volume_e8) == (4_381_000_000_000, 4_390_050_000_000, 4_370_025_000_000, 4_380_010_000_000, 148_460_336_300_000)
    weeks, _ = bo.read_oracle_bars(root, "BTC", "oracle_1w")
    assert [bar.final for bar in weeks] == [True] * 5 + [False]
    with pytest.raises(bv.ArchiveError, match="not on the e8 grid"):
        bo.parse_kline_decimal_e8("1.000000001")
    monthly = root / bv.DOWNLOAD_DIR / "monthly/klines/BTCUSDT/1mo/BTCUSDT-1mo-2021-08.zip"
    monthly.write_bytes(monthly.read_bytes() + b"x")
    with pytest.raises(bv.ArchiveError, match="sha256 differs"):
        bo.read_oracle_bars(root, "BTC", "oracle_1mo")
    monthly.unlink()
    with pytest.raises(bv.ArchiveError, match="is gone"):
        bo.read_oracle_bars(root, "BTC", "oracle_1mo")
    staged = bv.resolve_binance_sources(root, "BTC", "bars_1m", "2021-08", "2021-09")
    assert staged == []  # oracle records are never a staging source
