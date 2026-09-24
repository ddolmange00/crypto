"""crypto_research.oracle_parity + dumps bars reader (PLAN I23 C30-04): every bar class of the derived ↔ native
comparison (1d roll-up for W1 included) and the period-level SQL check on an in-memory stand-in of the catalog VIEW."""

from __future__ import annotations

import json

import duckdb
import pytest

from crypto_etl import holdout
from crypto_etl.sources.binance_oracle import OracleBar
from crypto_research import oracle_parity as op
from crypto_research.dumps import DumpBar, DumpError, MapMember, read_bars_dump

DAY = 86_400_000_000
AUG1 = holdout.utc_us(2021, 8, 1)  # a Sunday
AUG2 = AUG1 + DAY  # Monday


def _native(open_us: int, span: int, volume: int = 700, close: int = 150) -> OracleBar:
    return OracleBar(open_us, open_us + span, 100, 200, 50, close, volume, True, "k")


def _derived(open_us: int, span: int, tf: str = "D1", status: str = "FINALIZED", volume: int = 700, close: int = 150) -> DumpBar:
    prices = (None, None, None, None) if status == "GAPPED" else (100, 200, 50, close)
    return DumpBar("binance_um", "BTC", tf, open_us, open_us + span, status, *prices, None if status == "GAPPED" else volume, 1440, 1440, 0)


def test_bar_series_classes_and_w1_rollup():
    native = {AUG1 + d * DAY: _native(AUG1 + d * DAY, DAY) for d in (0, 1, 2, 3, 9)}
    derived = [
        _derived(AUG1, DAY),  # match
        _derived(AUG1 + DAY, DAY, volume=701),  # volume differs
        _derived(AUG1 + 2 * DAY, DAY, status="GAPPED"),
        _derived(AUG1 + 4 * DAY, DAY),  # no native bar
        _derived(AUG1 + 5 * DAY + 3_600_000_000, DAY),  # not a UTC day open
        _derived(AUG1 + 6 * DAY, DAY),  # inside the lock
    ]
    locks = [(AUG1 + 6 * DAY, AUG1 + 7 * DAY)]
    result = op.compare_bar_series("BTC", "D1", derived, native, native, locks)
    assert result.counts == {"compared_native": 2, "mismatch_native": 1, "gapped": 1, "oracle_missing": 1, "anchor_error": 1, "derived_in_lock": 1, "derived_missing": 1}
    assert result.mismatch == 3  # volume + anchor + native day 4 (08-04) with no derived line; 08-10 is past the span
    assert next(example for example in result.examples if example["class"] == "mismatch_native")["fields"] == {"volume_e8": [701, 700]}
    days = {AUG2 + d * DAY: _native(AUG2 + d * DAY, DAY) for d in range(7)}
    week = [_derived(AUG2, 7 * DAY, tf="W1", volume=4900)]
    rolled = op.compare_bar_series("BTC", "W1", week, {}, days, [])
    assert rolled.counts == {"compared_rollup": 1} and rolled.mismatch == 0
    stale_native = {AUG2: _native(AUG2, 7 * DAY, volume=4899)}  # Binance's 1w file disagrees with its own 1d files
    split = op.compare_bar_series("BTC", "W1", week, stale_native, days, [])
    assert split.counts == {"compared_native": 1, "oracle_inconsistent": 1} and split.mismatch == 0
    wrong = op.compare_bar_series("BTC", "W1", [_derived(AUG2, 7 * DAY, tf="W1", volume=4901)], stale_native, days, [])
    assert wrong.counts == {"compared_native": 1, "mismatch_native": 1}
    del days[AUG2 + 3 * DAY]
    assert op.compare_bar_series("BTC", "W1", week, {}, days, []).counts == {"oracle_missing": 1}
    assert op.compute_period_close("MO1", holdout.utc_us(2024, 2, 1)) == holdout.utc_us(2024, 3, 1)


def test_bars_dump_reader_keeps_error_lines_and_refuses_contract_breaks(tmp_path):
    good = {"schema": "crypto.v3.bars_dump.v1", "venue": "binance_um", "symbol": "BTC", "tf": "D1", "open_time_us": AUG1, "close_time_us": AUG1 + DAY, "status": "FINALIZED",
            "open_e8": 1, "high_e8": 2, "low_e8": 1, "close_e8": 2, "volume_e8": "123456789012345678901", "present_minutes": 1440, "expected_minutes": 1440, "revision": 0}
    unread = {"schema": "crypto.v3.bars_dump.error.v1", "venue": "binance_um", "symbol": "BTC", "tf": "D1", "t0_us": 0, "t1_us": AUG1, "kind": "LOCKED", "error": "FINAL_LOCK window"}
    lines = [good, unread, {**good, "status": "PROVISIONAL", "open_e8": None, "volume_e8": None}, {"schema": "crypto.v3.bars_dump.summary.v1", "lines": 3}]
    path = tmp_path / "bars.jsonl"
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8")
    bars, errors, summaries = read_bars_dump(path)
    assert bars[0].volume_e8 == 123456789012345678901 and len(errors) == 1 and summaries == [lines[3]]
    assert bars[1].status == "PROVISIONAL" and bars[1].open_e8 is None
    assert op.compare_bar_series("BTC", "D1", bars[1:], {}, {}, []).counts == {"provisional": 1}
    path.write_text(json.dumps({**good, "open_e8": None}) + "\n", encoding="utf-8")
    with pytest.raises(DumpError, match="open_e8"):
        read_bars_dump(path)


def test_period_members_against_sql_over_the_lake_rows():
    connection = duckdb.connect()
    start_s = AUG1 // 1_000_000
    connection.execute(
        "CREATE TABLE binance_um_bars_1m AS SELECT 'BTC' AS symbol, to_timestamp(? + i * 60) AS open_time, 0 AS revision, "
        "CAST(1000 + i AS BIGINT) AS high_e8, CAST(900 - i AS BIGINT) AS low_e8, CAST(950 + i AS BIGINT) AS close_e8 FROM range(2880) r(i)",
        [start_s],
    )
    connection.execute("DELETE FROM binance_um_bars_1m WHERE epoch_us(open_time) = ?", [AUG1 + DAY + 60_000_000])  # day 2 loses one minute
    members: dict = {}
    batch = [
        MapMember("PERIOD_HIGH", "HIGH", "D1", 1000 + 1439, AUG1, AUG1 + DAY, "a"),  # match
        MapMember("PERIOD_LOW", "LOW", "D1", 1, AUG1, AUG1 + DAY, "a"),  # anchor mismatch (SQL 900 - 1439)
        MapMember("PERIOD_HIGH", "HIGH", "D1", 3000, AUG1 + DAY, AUG1 + 2 * DAY, "b"),  # lake day incomplete
        MapMember("PERIOD_CLOSE", "CENTER", "D1", 950, AUG1, AUG1 + DAY, "c"),  # no daily close level in the canon
        MapMember("PERIOD_HIGH", "HIGH", "W1", 1, AUG2, AUG2 + DAY, "d"),  # boundaries of a week
        MapMember("PERIOD_LOW", "LOW", "D1", 5, AUG1 + 5 * DAY, AUG1 + 6 * DAY, "e"),  # locked day
        MapMember("SWING_PIVOT", "HIGH", "H1", 5, AUG1, AUG1, "f"),  # not a period level
    ]
    op.collect_period_members("BTC", batch, members)
    results = op.compare_period_members(connection, members, {"BTC": [(AUG1 + 5 * DAY, AUG1 + 6 * DAY)]})
    assert results[("BTC", "D1", "PERIOD_HIGH")].counts == {"compared": 1, "match": 1, "unverified": 1}
    assert results[("BTC", "D1", "PERIOD_LOW")].counts == {"compared": 1, "mismatch": 1, "member_in_lock": 1}
    assert results[("BTC", "D1", "PERIOD_CLOSE")].counts == {"compared": 1, "mismatch": 1}
    assert results[("BTC", "W1", "PERIOD_HIGH")].counts == {"compared": 1, "mismatch": 1}
    assert op.compute_total_mismatch([], results.values()) == 3
    low = next(example for example in results[("BTC", "D1", "PERIOD_LOW")].examples if example["class"] == "mismatch")
    assert (low["anchor_e8"], low["sql_e8"]) == (1, 900 - 1439)
    assert "minutes 1439/1440" in results[("BTC", "D1", "PERIOD_HIGH")].examples[0]["reason"]
