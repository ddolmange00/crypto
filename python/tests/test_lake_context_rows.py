"""Context archives → staging (PLAN I38-a, ``crypto_etl.lake_context_rows``): the PIT label of a settlement, the
unsorted metrics day, and the aggTrades 1m fold. Synthetic zips under tmp_path only; contracts read from the repo."""

from __future__ import annotations

import shutil

import pyarrow as pa
import pytest

from crypto_etl import lake_staging as ls
from crypto_etl.lake_context_rows import AGGTRADES_HEADER, FUNDING_HEADER, METRICS_HEADER, TRADE_MINUTES_ID_HOLE, funding_coverage
from crypto_etl.lake_schema import SCHEMA_DIR
from lake_testkit import REPO, build_lake_root, plenty, write_zip

MINUTE_US = 60_000_000
AUG_01_US = 1_785_542_400_000_000  # 2026-08-01T00:00Z
SEP_01_US = 1_788_220_800_000_000


def _root(tmp_path):
    root = build_lake_root(tmp_path)
    for name in ("funding_rate.v1.json", "positioning.v1.json", "agg_trade_flow.v1.json", "open_interest_hist.v1.json"):
        shutil.copyfile(REPO / SCHEMA_DIR / name, root / SCHEMA_DIR / name)
    return root


def _source(path, csv_format, coverage):
    return ls.StagingSource(uri=f"https://data.binance.vision/data/futures/um/x/{path.name}", path=path, csv_format=csv_format, source_revision="test", coverage=coverage)


def _rows(result):
    """Rows of every part of the job, file order; timestamps as epoch µs integers."""
    rows = []
    for item in result.job["files"]:
        with pa.OSFile(str(result.job_dir / item["path"])) as source:
            table = pa.ipc.open_stream(source).read_all()
        columns = {f.name: table.column(f.name).cast(pa.int64()) if pa.types.is_timestamp(f.type) else table.column(f.name) for f in table.schema}
        rows.extend(pa.table(columns).to_pylist())
    return rows


def _us(value):
    return value


def test_a_settlement_is_labelled_by_the_bar_that_closes_at_or_after_it(tmp_path):
    root = _root(tmp_path)
    lines = [",".join(FUNDING_HEADER), f"{AUG_01_US // 1000},8,0.00004123", f"{(AUG_01_US + 8 * 60 * MINUTE_US) // 1000 + 4},8,-0.0000167"]
    path = write_zip(root / "src" / "BTCUSDT-fundingRate-2026-08.zip", "BTCUSDT-fundingRate-2026-08.csv", "\n".join(lines) + "\n")
    result = ls.create_staging_job(root, "binance_um", "BTC", "funding_1m", [_source(path, "binance_funding", funding_coverage(AUG_01_US, SEP_01_US))], created_at_us=7, free_space=plenty)
    rows = _rows(result)
    assert [_us(row["open_time"]) for row in rows] == [AUG_01_US - MINUTE_US, AUG_01_US + 8 * 60 * MINUTE_US]
    assert [row["funding_rate_e8"] for row in rows] == [4123, -1670]
    for row in rows:
        assert _us(row["available_at"]) == _us(row["open_time"]) + MINUTE_US + 3_000_000 >= _us(row["funding_time"])
    assert result.job["window"] == {"t0_us": AUG_01_US - MINUTE_US, "t1_us": SEP_01_US - MINUTE_US}


def _metrics_line(minutes, crowd="2.20090658", top="1.61198300"):
    hour, minute = divmod(minutes, 60)
    return f"2026-08-01 {hour:02d}:{minute:02d}:00,BTCUSDT,1.0,2.0,2.36265734,{top},{crowd},1.79"


def test_an_unsorted_metrics_day_stages_in_time_order_and_a_conflicting_duplicate_refuses(tmp_path):
    root = _root(tmp_path)
    day = (AUG_01_US, AUG_01_US + 24 * 60 * MINUTE_US)
    text = "\n".join([",".join(METRICS_HEADER), _metrics_line(10), _metrics_line(0), _metrics_line(5), _metrics_line(5)]) + "\n"
    path = write_zip(root / "src" / "BTCUSDT-metrics-2026-08-01.zip", "BTCUSDT-metrics-2026-08-01.csv", text)
    result = ls.create_staging_job(root, "binance_um", "BTC", "positioning_1m", [_source(path, "binance_metrics", day)], created_at_us=7, free_space=plenty)
    rows = _rows(result)
    assert [_us(row["open_time"]) for row in rows] == [AUG_01_US, AUG_01_US + 5 * MINUTE_US, AUG_01_US + 10 * MINUTE_US]
    assert all(_us(row["available_at"]) == _us(row["open_time"]) + 5 * MINUTE_US for row in rows), "snapshot T visible at T + 5m"
    assert (rows[0]["global_long_short_ratio_e8"], rows[0]["top_position_long_short_ratio_e8"]) == (220090658, 161198300)
    assert result.report["metrics_duplicate_rows"] == 1
    conflict = "\n".join([",".join(METRICS_HEADER), _metrics_line(0), _metrics_line(0, crowd="2.3")]) + "\n"
    path = write_zip(root / "src2" / "BTCUSDT-metrics-2026-08-01.zip", "BTCUSDT-metrics-2026-08-01.csv", conflict)
    with pytest.raises(ls.StagingRefused) as refused:
        ls.create_staging_job(root, "binance_um", "BTC", "positioning_1m", [_source(path, "binance_metrics", day)], created_at_us=7, free_space=plenty)
    assert refused.value.report["violations"] == {"sort_unique": 1}


def test_older_float_repr_ratios_round_half_even_and_rows_without_a_ratio_or_off_grid_are_counted(tmp_path):
    root = _root(tmp_path)
    day = (AUG_01_US, AUG_01_US + 24 * 60 * MINUTE_US)
    lines = [
        _metrics_line(0, crowd="2.8709342560553632", top="0.8615975064"),
        _metrics_line(5, crowd='""', top='""'),
        "2026-08-01 00:10:01,BTCUSDT,1.0,2.0,2.1,1.5,2.2,1.0",
        _metrics_line(15),
    ]
    path = write_zip(root / "src" / "BTCUSDT-metrics-2026-08-01.zip", "BTCUSDT-metrics-2026-08-01.csv", "\n".join(lines) + "\n")
    result = ls.create_staging_job(root, "binance_um", "BTC", "positioning_1m", [_source(path, "binance_metrics", day)], created_at_us=7, free_space=plenty)
    rows = _rows(result)
    assert [_us(row["open_time"]) for row in rows] == [AUG_01_US, AUG_01_US + 15 * MINUTE_US]
    assert (rows[0]["global_long_short_ratio_e8"], rows[0]["top_position_long_short_ratio_e8"]) == (287093426, 86159751)
    report = result.report
    assert (report["metrics_ratio_quantized"], report["metrics_rows_without_ratio"], report["metrics_rows_off_grid"]) == (2, 1, 1)


def test_metrics_open_interest_stages_exact_e8_and_rows_without_it_are_counted(tmp_path):
    """PLAN I38-b: the same metrics member → open_interest_hist_1m (sum_open_interest, 16-decimal archive text)."""
    root = _root(tmp_path)
    day = (AUG_01_US, AUG_01_US + 24 * 60 * MINUTE_US)
    lines = [
        ",".join(METRICS_HEADER),
        "2026-08-01 00:05:00,BTCUSDT,112149.6290000000000000,7074322410.33,2.15,1.47,2.08,2.01",
        "2026-08-01 00:00:00,BTCUSDT,112026.1090000000000000,7056681442.46,2.16,1.48,2.07,1.31",
        '2026-08-01 00:10:00,BTCUSDT,"",1.0,2.1,1.5,2.2,1.0',
        "2026-08-01 00:15:00,BTCUSDT,74930.491000004,2971533467.68,2.1,1.5,2.2,1.0",
    ]
    path = write_zip(root / "src" / "BTCUSDT-metrics-2026-08-01.zip", "BTCUSDT-metrics-2026-08-01.csv", "\n".join(lines) + "\n")
    result = ls.create_staging_job(root, "binance_um", "BTC", "open_interest_hist_1m", [_source(path, "binance_metrics_oi", day)], created_at_us=7, free_space=plenty)
    rows = _rows(result)
    assert [_us(row["open_time"]) for row in rows] == [AUG_01_US, AUG_01_US + 5 * MINUTE_US, AUG_01_US + 15 * MINUTE_US]
    assert [int(row["sum_open_interest_e8"].scaleb(8)) for row in rows] == [11202610900000, 11214962900000, 7493049100000]
    assert all(_us(row["available_at"]) == _us(row["open_time"]) + 5 * MINUTE_US for row in rows), "snapshot T visible at T + 5m"
    assert (result.report["metrics_rows_without_oi"], result.report["metrics_oi_quantized"]) == (1, 1)


def test_aggtrades_fold_per_minute_and_a_minute_with_an_id_hole_is_not_emitted(tmp_path):
    root = _root(tmp_path)
    ms = AUG_01_US // 1000
    trades = [(1, "0.5", ms + 10, "false"), (2, "0.25", ms + 20, "true"), (3, "1.125", ms + 59_999, "false"), (4, "2", ms + 60_000, "true"), (6, "1", ms + 60_500, "false"), (7, "0.001", ms + 120_000, "true")]
    lines = [",".join(AGGTRADES_HEADER)] + [f"{a},100.0,{q},{a},{a},{t},{m}" for a, q, t, m in trades]
    path = write_zip(root / "src" / "BTCUSDT-aggTrades-2026-08-01.zip", "BTCUSDT-aggTrades-2026-08-01.csv", "\n".join(lines) + "\n")
    day = (AUG_01_US, AUG_01_US + 24 * 60 * MINUTE_US)
    result = ls.create_staging_job(root, "binance_um", "BTC", "trades_1m", [_source(path, "binance_aggtrades", day)], created_at_us=7, free_space=plenty)
    rows = _rows(result)
    assert [_us(row["open_time"]) for row in rows] == [AUG_01_US, AUG_01_US + 2 * MINUTE_US]
    first = rows[0]
    assert (first["agg_trade_count"], first["first_agg_trade_id"], first["last_agg_trade_id"]) == (3, 1, 3)
    assert (int(first["taker_buy_volume_e8"].scaleb(8)), int(first["taker_sell_volume_e8"].scaleb(8)), int(first["cvd_e8"].scaleb(8))) == (162_500_000, 25_000_000, 137_500_000)
    assert _us(first["available_at"]) == AUG_01_US + MINUTE_US + 100_000
    assert result.report[TRADE_MINUTES_ID_HOLE] == 1
