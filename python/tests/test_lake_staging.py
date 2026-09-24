"""crypto_etl lake staging (PLAN I21 C20-02): Binance kline / markPriceKlines and Kraken OHLCVT CSV → Arrow IPC
staging job per ``staging_job.v1.json``. Synthetic zips under tmp_path only; the repository is read for the contracts."""

from __future__ import annotations

import hashlib
import json

import pyarrow as pa
import pytest

from crypto_etl import lake_staging as ls
from crypto_etl.lake_read import JOB_FILE, STAGING_DIR, load_staging_job
from crypto_etl.lake_rows import BINANCE_HEADER
from crypto_etl.lake_schema import STAGING_JOB_FILE, load_json_schema, load_lake_table, validate_document
from lake_testkit import binance_line, build_lake_root, plenty, sha256_of, write_defects, write_zip

DAY_MS = 86_400_000
AUG_31_MS = 1_630_368_000_000  # 2021-08-31T00:00Z
SEP_01_MS = AUG_31_MS + DAY_MS
ZSTD_FRAME_MAGIC = b"\x28\xb5\x2f\xfd"


def _kline_zip(root, name, lines, header=False):
    text = "\n".join(([",".join(BINANCE_HEADER)] if header else []) + lines) + "\n"
    return write_zip(root / "src" / f"{name}.zip", f"{name}.csv", text)


def _day_source(path, day_ms, csv_format="binance_kline", **overrides):
    values = {"uri": f"data/replay/datasets/x/{path.name}", "path": path, "csv_format": csv_format, "source_revision": "test", "coverage": (day_ms * 1000, (day_ms + DAY_MS) * 1000)}
    return ls.StagingSource(**{**values, **overrides})


def _read_part(path):
    with pa.OSFile(str(path)) as source:
        return pa.ipc.open_stream(source).read_all()


def _no_partials(root):
    staging = root / STAGING_DIR
    return not staging.exists() or not any(entry.name.startswith(".partial-") for entry in staging.iterdir())


def test_arrow_schema_is_read_from_the_contract_file(tmp_path):
    root = build_lake_root(tmp_path)
    table = load_lake_table(root, "bars_1m")
    document = json.loads(table.path.read_text(encoding="utf-8"))
    assert table.sha256 == hashlib.sha256(table.path.read_bytes()).hexdigest()
    schema = table.build_arrow_schema()
    assert [(field.name, field.nullable) for field in schema] == [(column["name"], column["nullable"]) for column in document["columns"]]
    assert schema.field("open_time").type == pa.timestamp("us", tz="UTC") and schema.field("volume_e8").type == pa.decimal128(38, 8)


def test_binance_days_with_and_without_header_stage_one_zstd_part_per_month(tmp_path):
    root = build_lake_root(tmp_path)
    day_a = _kline_zip(root, "BTCUSDT-1m-2021-08-31", [binance_line(AUG_31_MS), binance_line(AUG_31_MS + 60_000)])
    day_b = _kline_zip(root, "BTCUSDT-1m-2021-09-01", [binance_line(SEP_01_MS, volume="0.12345678", quote="12.5", taker="0.1", taker_quote="1.25")], header=True)
    result = ls.create_staging_job(root, "binance_um", "BTC", "bars_1m", [_day_source(day_b, SEP_01_MS), _day_source(day_a, AUG_31_MS)], created_at_us=7, free_space=plenty)

    job = result.job
    shas = sorted([sha256_of(day_a), sha256_of(day_b)])
    assert job["job_id"] == "binance_um-BTC-bars_1m-" + hashlib.sha256("\n".join(shas).encode()).hexdigest()[:16]
    assert result.job_dir.name == job["job_id"] and not result.reused
    assert validate_document(json.loads((result.job_dir / JOB_FILE).read_text(encoding="utf-8")), load_json_schema(root, STAGING_JOB_FILE)) == []
    assert job["window"] == {"t0_us": AUG_31_MS * 1000, "t1_us": (SEP_01_MS + DAY_MS) * 1000}
    assert job["source_time_unit"] == "MILLIS" and job["empty_interval_semantics"] == "GAP" and job["publish_lag_us"] == 250_000
    assert job["lake_schema_sha256"] == load_lake_table(root, "bars_1m").sha256
    assert [item["path"] for item in job["files"]] == ["part-000000.arrows", "part-000001.arrows"]
    august, september = (_read_part(result.job_dir / item["path"]) for item in job["files"])
    assert august.schema.equals(load_lake_table(root, "bars_1m").build_arrow_schema())
    assert august.column("open_time").cast(pa.int64()).to_pylist() == [AUG_31_MS * 1000, (AUG_31_MS + 60_000) * 1000]
    assert august.column("available_at").cast(pa.int64()).to_pylist()[0] == AUG_31_MS * 1000 + 60_000_000 + 250_000
    assert august.column("revision").to_pylist() == [0, 0] and august.column("close_e8").to_pylist()[0] == 10_075_000_000
    row = september.select(["volume_e8", "trade_count", "taker_buy_quote_volume_e8"]).to_pylist()[0]  # no tz conversion needed
    assert str(row["volume_e8"]) == "0.12345678" and row["trade_count"] == 7 and str(row["taker_buy_quote_volume_e8"]) == "1.25000000"
    for item in job["files"]:
        data = (result.job_dir / item["path"]).read_bytes()
        assert ZSTD_FRAME_MAGIC in data and item["sha256"] == hashlib.sha256(data).hexdigest() and item["bytes"] == len(data)
    assert {source["uri"] for source in job["sources"]} == {f"data/replay/datasets/x/{day_a.name}", f"data/replay/datasets/x/{day_b.name}"}
    assert all(source["retrieved_at_us"] == 7 for source in job["sources"]) and _no_partials(root)


def test_restaging_the_same_sources_reuses_the_job(tmp_path):
    root = build_lake_root(tmp_path)
    day = _kline_zip(root, "ETHUSDT-1m-2021-08-31", [binance_line(AUG_31_MS)])
    first = ls.create_staging_job(root, "binance_um", "ETH", "bars_1m", [_day_source(day, AUG_31_MS)], free_space=plenty)
    before = {path.name: path.read_bytes() for path in first.job_dir.iterdir()}
    second = ls.create_staging_job(root, "binance_um", "ETH", "bars_1m", [_day_source(day, AUG_31_MS)], free_space=plenty)
    assert second.reused and second.job_dir == first.job_dir and second.job == load_staging_job(root, first.job_dir)
    assert {path.name: path.read_bytes() for path in first.job_dir.iterdir()} == before


@pytest.mark.parametrize(
    ("line", "rule"),
    [
        (binance_line(AUG_31_MS, prices=("100.5", "101.0", "100.0", "100.123456789")), "exact_decimal"),
        (binance_line(AUG_31_MS // 1000), "source_time_unit"),  # seconds in a MILLIS file (T01)
        (binance_line(AUG_31_MS, prices=("100.5", "101.0", "100.9", "100.75")), "ohlc_order"),
        (binance_line(AUG_31_MS, taker="3.0"), "volume_bounds"),
        (binance_line(AUG_31_MS + 1_000), "whole_minute"),
        (binance_line(AUG_31_MS + DAY_MS), "source_coverage"),
        (binance_line(AUG_31_MS, prices=("1e", "101.0", "100.0", "100.75")), "source_format"),
    ],
)
def test_a_breaking_row_refuses_the_whole_job_without_printing_values(tmp_path, line, rule):
    root = build_lake_root(tmp_path)
    day = _kline_zip(root, "BTCUSDT-1m-2021-08-31", [binance_line(AUG_31_MS + 120_000), line] if rule != "whole_minute" else [line])
    with pytest.raises(ls.StagingRefused) as refused:
        ls.create_staging_job(root, "binance_um", "BTC", "bars_1m", [_day_source(day, AUG_31_MS)], free_space=plenty)
    report = refused.value.report
    assert report["status"] == "REFUSED" and report["violations"].get(rule, 0) >= 1
    text = json.dumps(report)
    assert "100.5" not in text and "101.0" not in text and "100.123456789" not in text
    assert not any((root / STAGING_DIR).glob("binance_um-*")) and _no_partials(root)


def test_unsorted_and_duplicate_minutes_are_counted_per_rule(tmp_path):
    root = build_lake_root(tmp_path)
    lines = [binance_line(AUG_31_MS + 60_000), binance_line(AUG_31_MS), binance_line(AUG_31_MS + 60_000), binance_line(AUG_31_MS + 120_000, taker="9")]
    day = _kline_zip(root, "BTCUSDT-1m-2021-08-31", lines)
    with pytest.raises(ls.StagingRefused) as refused:
        ls.create_staging_job(root, "binance_um", "BTC", "bars_1m", [_day_source(day, AUG_31_MS)], free_space=plenty)
    assert refused.value.report["violations"] == {"sort_unique": 2, "volume_bounds": 1}
    assert [example["line"] for example in refused.value.report["examples"]] == [2, 3, 4]


def test_mark_price_klines_stage_mark_official_without_volume_columns(tmp_path):
    root = build_lake_root(tmp_path)
    mark = _kline_zip(root, "BNBUSDT-1m-2021-08-31", [binance_line(AUG_31_MS, prices=("41445.63000000", "41472.37000000", "41419.75319162", "41437.17000000"), volume="0", quote="0", taker="0", taker_quote="0")])
    result = ls.create_staging_job(root, "binance_um", "BNB", "mark_1m", [_day_source(mark, AUG_31_MS, csv_format="binance_mark")], free_space=plenty)
    part = _read_part(result.job_dir / result.job["files"][0]["path"])
    assert part.schema.names == list(load_lake_table(root, "mark_1m").column_names)
    assert part.column("mark_source").to_pylist() == ["MARK_OFFICIAL"] and part.column("low_e8").to_pylist() == [4_141_975_319_162]
    assert result.job["publish_lag_us"] == 1_000_000 and result.job["lake_schema"] == "crypto.v3.lake.mark_ohlc.v1"


def test_kraken_member_stages_seconds_with_null_binance_columns(tmp_path):
    root = build_lake_root(tmp_path)
    first_s = 1_381_095_240
    text = "\n".join([f"{first_s},122.0,122.0,122.0,122.0,0.1,1", f"{first_s + 180},123.61,123.61,123.61,123.61,0.1,1"]) + "\n"
    archive = write_zip(root / "research/lab/k.zip", "master_q4/XBTUSD_1.csv", text)
    source = ls.StagingSource(uri="research/lab/k.zip!master_q4/XBTUSD_1.csv", path=archive, csv_format="kraken_ohlcvt", source_revision="archive sha256 x", member="master_q4/XBTUSD_1.csv")
    result = ls.create_staging_job(root, "kraken", "BTC", "bars_1m", [source], free_space=plenty)
    job = result.job
    assert job["source_time_unit"] == "SECONDS" and job["empty_interval_semantics"] == "NO_TRADE" and job["publish_lag_us"] == 0
    assert job["window"] == {"t0_us": first_s * 1_000_000, "t1_us": (first_s + 240) * 1_000_000}
    assert job["sources"][0]["sha256"] == hashlib.sha256(text.encode()).hexdigest() and job["sources"][0]["bytes"] == len(text)
    part = _read_part(result.job_dir / job["files"][0]["path"])
    assert part.column("quote_volume_e8").null_count == 2 and part.column("taker_buy_volume_e8").null_count == 2
    assert part.column("trade_count").to_pylist() == [1, 1]


def test_storage_preflight_refuses_before_any_write(tmp_path):
    root = build_lake_root(tmp_path)
    day = _kline_zip(root, "BTCUSDT-1m-2021-08-31", [binance_line(AUG_31_MS)])
    with pytest.raises(ls.StagingError, match="required"):
        ls.create_staging_job(root, "binance_um", "BTC", "bars_1m", [_day_source(day, AUG_31_MS)], free_space=lambda _path: 1 << 30)
    assert not (root / STAGING_DIR).exists() or not any((root / STAGING_DIR).iterdir())


def test_recorded_sha256_mismatch_and_overlapping_sources_are_refused(tmp_path):
    root = build_lake_root(tmp_path)
    day = _kline_zip(root, "BTCUSDT-1m-2021-08-31", [binance_line(AUG_31_MS)])
    with pytest.raises(ls.StagingError, match="differs from the recorded"):
        ls.create_staging_job(root, "binance_um", "BTC", "bars_1m", [_day_source(day, AUG_31_MS, sha256="0" * 64)], free_space=plenty)
    other = _kline_zip(root, "BTCUSDT-1m-2021-08-31b", [binance_line(AUG_31_MS)])
    with pytest.raises(ls.StagingError, match="overlap"):
        ls.create_staging_job(root, "binance_um", "BTC", "bars_1m", [_day_source(day, AUG_31_MS), _day_source(other, AUG_31_MS)], free_space=plenty)


# ---------------------------------------------------------------- fix round: one test per decision


def test_kraken_float_noise_volume_is_quantized_and_every_other_long_value_refused(tmp_path):
    """Decision 1 (bar_ohlcv.v1 row_rules): only a Kraken volume that is its own shortest float64 repr and within 2^-40 is quantized."""
    root = build_lake_root(tmp_path)

    def stage(venue_rows, name):
        archive = write_zip(root / "research/lab" / name, "master_q4/XBTUSD_1.csv", "\n".join(venue_rows) + "\n")
        source = ls.StagingSource(uri=f"research/lab/{name}!master_q4/XBTUSD_1.csv", path=archive, csv_format="kraken_ohlcvt", source_revision="x", member="master_q4/XBTUSD_1.csv")
        return ls.create_staging_job(root, "kraken", "BTC", "bars_1m", [source], free_space=plenty)

    result = stage(["1381095240,122.0,122.0,122.0,122.0,0.30000000000000004,1", "1381095300,122.0,122.0,122.0,122.0,1.5,1"], "a.zip")
    volumes = _read_part(result.job_dir / result.job["files"][0]["path"]).column("volume_e8").to_pylist()
    assert [str(value) for value in volumes] == ["0.30000000", "1.50000000"] and result.report["kraken_volume_quantized"] == 1
    for index, row in enumerate(("1381095240,122.0,122.0,122.0,122.0,0.123456789,1", "1381095240,122.0,122.0,122.0,122.0,0.300000000000000040,1")):
        with pytest.raises(ls.StagingRefused) as refused:  # 1e-9 off the grid · not the shortest repr of itself
            stage([row], f"refused-{index}.zip")
        assert refused.value.report["violations"] == {"exact_decimal": 1}
    day = _kline_zip(root, "BTCUSDT-1m-2021-08-31", [binance_line(AUG_31_MS, volume="0.30000000000000004")])
    with pytest.raises(ls.StagingRefused):  # Binance values never take the Kraken exception
        ls.create_staging_job(root, "binance_um", "BTC", "bars_1m", [_day_source(day, AUG_31_MS)], free_space=plenty)


def test_listed_source_defects_are_excluded_and_a_stale_entry_refuses(tmp_path):
    """Decision 3: only a registry-listed row breaking exactly the listed condition is excluded; its minute stays empty."""
    root = build_lake_root(tmp_path)
    rule = "taker_buy_volume_e8 <= volume_e8"
    registry = write_defects(root, [{"venue": "binance_um", "symbol": "BTC", "stream": "bars_1m", "open_time_us": (AUG_31_MS + 60_000) * 1000, "rule": rule}])
    bad = binance_line(AUG_31_MS + 60_000, volume="2.0", taker="3.0")
    day = _kline_zip(root, "BTCUSDT-1m-2021-08-31", [binance_line(AUG_31_MS), bad, binance_line(AUG_31_MS + 120_000)])
    result = ls.create_staging_job(root, "binance_um", "BTC", "bars_1m", [_day_source(day, AUG_31_MS)], free_space=plenty)
    minutes = _read_part(result.job_dir / result.job["files"][0]["path"]).column("open_time").cast(pa.int64()).to_pylist()
    assert minutes == [AUG_31_MS * 1000, (AUG_31_MS + 120_000) * 1000]  # 00:01 is an empty interval (GAP), not a row
    assert result.report["excluded_rows"] == [{"open_time": "2021-08-31T00:01:00Z", "rule": rule, "uri": f"data/replay/datasets/x/{day.name}", "line": 2}]
    assert result.job["producer"] == f"{ls.PRODUCER} source_defects_sha256={sha256_of(registry)}"
    fixed = _kline_zip(root, "BTCUSDT-1m-2021-08-31-fixed", [binance_line(AUG_31_MS + 60_000)])
    with pytest.raises(ls.StagingRefused) as refused:  # the listed row now passes: stale entry
        ls.create_staging_job(root, "binance_um", "BTC", "bars_1m", [_day_source(fixed, AUG_31_MS)], free_space=plenty)
    assert refused.value.report["violations"] == {"stale_source_defect": 1}
    registry.write_text(registry.read_text(encoding="utf-8") + "# edited\n", encoding="utf-8")
    with pytest.raises(ls.StagingError, match="remove it to restage"):  # the job staged under the old registry is not reused
        ls.create_staging_job(root, "binance_um", "BTC", "bars_1m", [_day_source(day, AUG_31_MS)], free_space=plenty)


def test_a_part_with_a_revision_other_than_zero_fails_its_check(tmp_path):
    """Decision 4: historical staging carries revision 0 only; the part check refuses anything else."""
    schema = load_lake_table(build_lake_root(tmp_path), "mark_1m").build_arrow_schema()
    columns = {"open_time": [0], "revision": [1], "available_at": [60_000_000], "open_e8": [1], "high_e8": [1], "low_e8": [1], "close_e8": [1], "mark_source": ["MARK_OFFICIAL"]}
    path = tmp_path / "part-000000.arrows"
    batch = pa.RecordBatch.from_arrays([pa.array(columns[field.name], field.type) for field in schema], schema=schema)
    with pa.OSFile(str(path), "wb") as sink, pa.ipc.new_stream(sink, schema, options=ls.IPC_OPTIONS) as writer:
        writer.write_batch(batch)
    with pytest.raises(ls.StagingError, match="revisions"):
        ls._validate_part(path, schema, 1)
