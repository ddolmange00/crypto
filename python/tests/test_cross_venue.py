"""Pure tests for :mod:`crypto_etl.cross_venue` (PLAN I38-e C90-22). No network."""

from __future__ import annotations

import pytest

from crypto_etl import cross_venue as cv


def test_compute_premium_pct_e8_sign_and_magnitude():
    e8 = 100_000_000
    assert cv.compute_premium_pct_e8(100 * e8, 101 * e8) == 1 * e8
    assert cv.compute_premium_pct_e8(100 * e8, 99 * e8) == -1 * e8
    assert cv.compute_premium_pct_e8(100 * e8, 100 * e8) == 0


def test_compute_premium_pct_e8_refuses_non_positive_reference():
    with pytest.raises(ValueError):
        cv.compute_premium_pct_e8(0, 100_000_000)
    with pytest.raises(ValueError):
        cv.compute_premium_pct_e8(-1, 100_000_000)


def test_build_premium_row_computes_both_legs():
    row = cv.build_premium_row("BTC", 1_000, coinbase_price=101.0, binance_spot_price=100.0, binance_perp_price=100.5)
    assert row["symbol"] == "BTC"
    assert row["premium_vs_spot_pct_e8"] == 100_000_000  # (101-100)/100*100 = 1%
    e8 = 100_000_000
    assert row["premium_vs_perp_pct_e8"] == cv.compute_premium_pct_e8(int(100.5 * e8), int(101.0 * e8))


def test_build_bybit_oi_rows_normalizes_timestamp_to_microseconds():
    raw = [{"openInterest": "123.45", "timestamp": "1700000000000"}]
    rows = cv.build_bybit_oi_rows("BTC", raw)
    assert rows == [{
        "venue": "bybit", "symbol": "BTC", "kind": "OI", "at_us": 1_700_000_000_000_000,
        "open_interest_base_e8": 12_345_000_000, "open_interest_usd_e8": None,
    }]


def test_build_okx_oi_row_none_without_a_snapshot():
    assert cv.build_okx_oi_row("BTC", None) is None


def test_build_oi_funding_document_deduplicates_and_sorts():
    rows = [
        {"venue": "bybit", "symbol": "BTC", "kind": "OI", "at_us": 2, "open_interest_base_e8": 1, "open_interest_usd_e8": None},
        {"venue": "bybit", "symbol": "BTC", "kind": "OI", "at_us": 1, "open_interest_base_e8": 1, "open_interest_usd_e8": None},
        {"venue": "bybit", "symbol": "BTC", "kind": "OI", "at_us": 1, "open_interest_base_e8": 9, "open_interest_usd_e8": None},  # dup key
    ]
    document = cv.build_oi_funding_document(rows)
    assert document["schema"] == cv.OI_FUNDING_SCHEMA
    assert [r["at_us"] for r in document["rows"]] == [1, 2]


def test_merge_oi_funding_documents_unions_rows():
    first = cv.build_oi_funding_document([
        {"venue": "okx", "symbol": "BTC", "kind": "FUNDING", "at_us": 1, "funding_rate_e8": 10_000},
    ])
    second = cv.build_oi_funding_document([
        {"venue": "okx", "symbol": "BTC", "kind": "FUNDING", "at_us": 2, "funding_rate_e8": 20_000},
    ])
    merged = cv.merge_oi_funding_documents(first, second)
    assert [r["at_us"] for r in merged["rows"]] == [1, 2]


def test_append_premium_row_dedups_by_symbol_and_time():
    doc = cv.append_premium_row(None, cv.build_premium_row("BTC", 1, coinbase_price=1, binance_spot_price=1, binance_perp_price=1))
    doc = cv.append_premium_row(doc, cv.build_premium_row("ETH", 1, coinbase_price=2, binance_spot_price=2, binance_perp_price=2))
    doc = cv.append_premium_row(doc, cv.build_premium_row("BTC", 1, coinbase_price=1.5, binance_spot_price=1, binance_perp_price=1))
    assert len(doc["rows"]) == 2
    btc_row = next(r for r in doc["rows"] if r["symbol"] == "BTC")
    assert btc_row["coinbase_price_e8"] == 150_000_000  # last write wins for the same key


def test_build_candle_rows_scales_ohlcv_to_e8():
    raw = [[1_700_000_000, 99.5, 101.25, 100.0, 100.75, 12.5]]
    rows = cv.build_candle_rows("BTC", raw)
    assert rows == [{
        "symbol": "BTC", "at_us": 1_700_000_000_000_000,
        "low_e8": 9_950_000_000, "high_e8": 10_125_000_000,
        "open_e8": 10_000_000_000, "close_e8": 10_075_000_000, "volume_e8": 1_250_000_000,
    }]


def test_build_candle_document_deduplicates_and_sorts():
    rows = cv.build_candle_rows("BTC", [[2, 1, 1, 1, 1, 1], [1, 2, 2, 2, 2, 2], [1, 3, 3, 3, 3, 3]])
    document = cv.build_candle_document(rows)
    assert document["schema"] == cv.CANDLE_SCHEMA
    assert [r["at_us"] for r in document["rows"]] == [1_000_000, 2_000_000]
    assert document["rows"][0]["open_e8"] == 300_000_000  # de-duplication keeps the last row of a repeated day


def test_merge_candle_documents_unions_by_day():
    first = cv.build_candle_document(cv.build_candle_rows("BTC", [[1, 1, 1, 1, 1, 1]]))
    second = cv.build_candle_document(cv.build_candle_rows("BTC", [[2, 2, 2, 2, 2, 2]]))
    merged = cv.merge_candle_documents(first, second)
    assert [r["at_us"] for r in merged["rows"]] == [1_000_000, 2_000_000]
    assert cv.merge_candle_documents(None, second) == second
