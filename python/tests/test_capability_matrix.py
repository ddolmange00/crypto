"""crypto_etl coverage (PLAN I21 C20-03): the open_time-only coverage matrix per symbol × stream × year × tier, H2 rows from
a replay inventory, the common coverage start ~ lock boundary span, staging-only input with the collected-window split
(GAP vs not collected), source-defect minutes, the excluded Kraken BNB series, and fail-closed on a bad ledger."""

from __future__ import annotations

import json

import pyarrow.parquet as pq

from crypto_etl import capability_matrix as cm
from crypto_etl import lake_read
from crypto_etl.__main__ import main
from crypto_etl.holdout import LEDGER_PATH, utc_us
from crypto_etl.lake_staging import StagingSource, create_staging_job
from lake_testkit import (
    bar_columns, binance_line, build_lake_root, build_series_entry, burned, final_lock, mark_columns, plenty, write_defects, write_lake_file, write_manifest, write_zip,
)

MINUTE = 60_000_000
NYE = utc_us(2021, 12, 31, 23, 57)  # bars start; the year turns 3 minutes later
AUG_31_MS = 1_630_368_000_000  # 2021-08-31T00:00Z
DAY_MS = 86_400_000


def _lake(tmp_path):
    lock_t0, lock_t1 = utc_us(2021, 12, 31, 23, 58), utc_us(2022, 1, 1, 0, 2)
    root = build_lake_root(tmp_path, [burned("B-X", ("BTC",), lock_t1, utc_us(2022, 2, 1)), final_lock("HF1-PERP-BTC", ("BTC",), lock_t0, lock_t1)])
    bars_dec = write_lake_file(root, "binance_um", "BTC", "bars_1m", bar_columns([NYE, NYE + MINUTE, NYE + 2 * MINUTE]))
    bars_jan = write_lake_file(root, "binance_um", "BTC", "bars_1m", bar_columns([NYE + 3 * MINUTE, NYE + 5 * MINUTE, NYE + 6 * MINUTE]))
    mark_dec = write_lake_file(root, "binance_um", "BTC", "mark_1m", mark_columns([NYE + MINUTE, NYE + 2 * MINUTE]))
    mark_jan = write_lake_file(root, "binance_um", "BTC", "mark_1m", mark_columns([NYE + 3 * MINUTE + index * MINUTE for index in range(4)]))
    series = [build_series_entry(root, "BTC", "bars_1m", [bars_dec, bars_jan]), build_series_entry(root, "BTC", "mark_1m", [mark_dec, mark_jan])]
    return root, write_manifest(root, "binance_um", series)


def _matrix(root, manifests=(), staging=()):
    files = lake_read.collect_series_files(root, list(manifests), list(staging))
    return cm.build_coverage_matrix(root, files, lake_read.load_series_windows(root, list(manifests), list(staging)), None, {})


def test_rows_count_minutes_per_year_and_name_the_overlapping_ledger_rows(tmp_path, monkeypatch):
    root, manifest = _lake(tmp_path)
    projections = []
    real_read_table = lake_read.pq.read_table
    monkeypatch.setattr(lake_read.pq, "read_table", lambda path, columns=None: projections.append(columns) or real_read_table(path, columns=columns))
    matrix = _matrix(root, manifests=[manifest])
    assert projections and all(columns == ["open_time"] for columns in projections)  # no price column is ever read
    bars = {row["year"]: row for row in matrix["h1"] if row["stream"] == "bars_1m"}
    assert (bars[2021]["expected_minutes"], bars[2021]["present_minutes"], bars[2021]["absent_minutes"]) == (3, 3, 0)
    assert (bars[2022]["expected_minutes"], bars[2022]["present_minutes"], bars[2022]["absent_minutes"]) == (4, 3, 1)
    assert bars[2022]["absent_meaning"] == "GAP" and bars[2022]["tier"] == "H1_CORE_HISTORY" and bars[2022]["start"] == "2022-01-01T00:00:00Z"
    assert bars[2021]["final_lock_rows"] == ["HF1-PERP-BTC"] and bars[2022]["burned_rows"] == ["B-X"] and bars[2022]["hours_without_minute"] == 0
    span = matrix["spans"][0]
    assert (span["common_coverage_start"], span["lock_boundary"], span["coverage_end"]) == ("2021-12-31T23:58:00Z", "2022-01-01T00:02:00Z", "2022-01-01T00:04:00Z")
    assert [(segment["status"], segment["final_lock_rows"], segment["burned_rows"]) for segment in span["segments"]] == [("FINAL_LOCK", ["HF1-PERP-BTC"], []), ("BURNED", [], ["B-X"])]


def test_cli_writes_json_and_markdown_and_stops_on_a_bad_ledger(tmp_path):
    root, manifest = _lake(tmp_path)
    out = tmp_path / "out"
    assert main(["coverage", "--out", str(out), "--manifest", str(manifest), "--root", str(root)]) == 0
    matrix = json.loads((out / "coverage_matrix.json").read_text(encoding="utf-8"))
    assert matrix["schema"] == cm.MATRIX_SCHEMA and "공통 coverage 시작일 ~ 잠금 경계" in (out / "coverage_matrix.md").read_text(encoding="utf-8")
    ledger = root / LEDGER_PATH
    ledger.write_bytes(ledger.read_bytes().replace(b'"id":"B-X"', b'"id":"B-Y"', 1))  # line 1 edited → line 2 prev_sha256 breaks
    bad_out = tmp_path / "bad"
    assert main(["coverage", "--out", str(bad_out), "--manifest", str(manifest), "--root", str(root)]) == 2
    assert not bad_out.exists()


def _stage_day(root, day_ms, minutes, symbol="ETH"):
    lines = [binance_line(day_ms + minute * 60_000) for minute in minutes]
    name = f"{symbol}USDT-1m-{day_ms}"
    archive = write_zip(root / "src" / f"{name}.zip", f"{name}.csv", "\n".join(lines) + "\n")
    source = StagingSource(f"data/replay/datasets/x/{name}.zip", archive, "binance_kline", "test", coverage=(day_ms * 1000, (day_ms + DAY_MS) * 1000))
    return create_staging_job(root, "binance_um", symbol, "bars_1m", [source], free_space=plenty).job_dir


def test_job_windows_split_gap_from_not_collected_and_an_unrecorded_window_is_unknown(tmp_path):
    """Manifest jobs[].window / staging window: absent minutes inside a window are GAP, outside are not collected."""
    root = build_lake_root(tmp_path / "staging", [burned("B-X", ("ETH",), utc_us(2020, 1, 1), utc_us(2020, 2, 1))])
    first = _stage_day(root, AUG_31_MS, [minute for minute in range(1440) if minute != 5])  # 00:05 missing inside the window
    second = _stage_day(root, AUG_31_MS + 2 * DAY_MS, range(1440))  # 2021-09-01 was never staged
    write_defects(root, [{"venue": "binance_um", "symbol": "ETH", "stream": "bars_1m", "open_time_us": (AUG_31_MS + 5 * 60_000) * 1000, "rule": "taker_buy_volume_e8 <= volume_e8"}])
    out = tmp_path / "out"
    assert main(["coverage", "--out", str(out), "--staging", "--root", str(root)]) == 0
    row = json.loads((out / "coverage_matrix.json").read_text(encoding="utf-8"))["h1"][0]
    assert (row["venue"], row["symbol"], row["year"], row["expected_minutes"], row["present_minutes"], row["absent_minutes"]) == ("binance_um", "ETH", 2021, 4320, 2879, 1441)
    assert (row["collected_minutes"], row["absent_in_collected"], row["absent_not_collected"]) == (2880, 1, 1440)
    assert row["source_defect_minutes"] == ["2021-08-31T00:05:00Z"] and row["absent_meaning"] == "GAP"
    assert {first.name, second.name} <= set(json.loads((out / "coverage_matrix.json").read_text(encoding="utf-8"))["inputs"]["staging_jobs"])
    root, manifest = _lake(tmp_path / "manifest")
    declared = "window" in json.loads((root / "rust/crypto-domain/schemas/lake/manifest.v1.json").read_text(encoding="utf-8"))["properties"]["series"]["items"]["properties"]["jobs"]["items"]["properties"]
    row = next(row for row in _matrix(root, manifests=[manifest])["h1"] if row["stream"] == "bars_1m" and row["year"] == 2022)
    if declared:  # the testkit writes jobs[].window when the schema has it: the absent minute lies inside it
        assert (row["absent_in_collected"], row["absent_not_collected"]) == (1, 0)
    else:
        assert (row["collected_minutes"], row["absent_in_collected"], row["absent_not_collected"]) == (None, None, None)


def test_h2_rows_come_from_the_inventory_files():
    inventory = {"series": [{"symbol": "BTC", "stream": "fundingRate", "tf": "", "cadence": "monthly", "first": "2021-11", "last": "2022-02", "absent_ranges": [["2022-01", "2022-01"]]}]}
    rows = cm.build_h2_rows(inventory)
    assert [(row["year"], row["expected_files"], row["present_files"], row["absent_files"]) for row in rows] == [(2021, 2, 2, 0), (2022, 2, 1, 1)]
    assert all(row["tier"] == "H2_DERIVATIVES_HISTORY" for row in rows)


def test_parquet_reads_are_real_lake_files(tmp_path):
    root, manifest = _lake(tmp_path)
    files = lake_read.collect_series_files(root, [manifest], [])
    assert all(pq.ParquetFile(file.path).metadata.num_rows == file.rows for file in files)
