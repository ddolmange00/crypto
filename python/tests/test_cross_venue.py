"""Pure tests for :mod:`crypto_etl.cross_venue` (PLAN I38-e C90-22). No network."""

from __future__ import annotations

import math

import pytest

from crypto_etl import cross_venue as cv


def test_compute_premium_pct_sign_and_magnitude():
    assert math.isclose(cv.compute_premium_pct(100.0, 101.0), 1.0)
    assert math.isclose(cv.compute_premium_pct(100.0, 99.0), -1.0)
    assert cv.compute_premium_pct(100.0, 100.0) == 0.0


def test_compute_premium_pct_refuses_non_positive_reference():
    with pytest.raises(ValueError):
        cv.compute_premium_pct(0.0, 100.0)
    with pytest.raises(ValueError):
        cv.compute_premium_pct(-1.0, 100.0)


def test_build_premium_row_computes_both_legs():
    row = cv.build_premium_row("BTC", 1_000, coinbase_price=101.0, binance_spot_price=100.0, binance_perp_price=100.5)
    assert row["symbol"] == "BTC"
    assert math.isclose(row["premium_vs_spot_pct"], 1.0)
    assert math.isclose(row["premium_vs_perp_pct"], (101.0 - 100.5) / 100.5 * 100.0)


def test_build_bybit_oi_rows_normalizes_timestamp_to_microseconds():
    raw = [{"openInterest": "123.45", "timestamp": "1700000000000"}]
    rows = cv.build_bybit_oi_rows("BTC", raw)
    assert rows == [{
        "venue": "bybit", "symbol": "BTC", "kind": "OI", "at_us": 1_700_000_000_000_000,
        "open_interest_base": 123.45, "open_interest_usd": None,
    }]


def test_build_okx_oi_row_none_without_a_snapshot():
    assert cv.build_okx_oi_row("BTC", None) is None


def test_build_oi_funding_document_deduplicates_and_sorts():
    rows = [
        {"venue": "bybit", "symbol": "BTC", "kind": "OI", "at_us": 2, "open_interest_base": 1.0, "open_interest_usd": None},
        {"venue": "bybit", "symbol": "BTC", "kind": "OI", "at_us": 1, "open_interest_base": 1.0, "open_interest_usd": None},
        {"venue": "bybit", "symbol": "BTC", "kind": "OI", "at_us": 1, "open_interest_base": 9.0, "open_interest_usd": None},  # dup key
    ]
    document = cv.build_oi_funding_document(rows)
    assert document["schema"] == cv.OI_FUNDING_SCHEMA
    assert [r["at_us"] for r in document["rows"]] == [1, 2]


def test_merge_oi_funding_documents_unions_rows():
    first = cv.build_oi_funding_document([
        {"venue": "okx", "symbol": "BTC", "kind": "FUNDING", "at_us": 1, "funding_rate": 0.0001},
    ])
    second = cv.build_oi_funding_document([
        {"venue": "okx", "symbol": "BTC", "kind": "FUNDING", "at_us": 2, "funding_rate": 0.0002},
    ])
    merged = cv.merge_oi_funding_documents(first, second)
    assert [r["at_us"] for r in merged["rows"]] == [1, 2]


def test_append_premium_row_dedups_by_symbol_and_time():
    doc = cv.append_premium_row(None, cv.build_premium_row("BTC", 1, coinbase_price=1, binance_spot_price=1, binance_perp_price=1))
    doc = cv.append_premium_row(doc, cv.build_premium_row("ETH", 1, coinbase_price=2, binance_spot_price=2, binance_perp_price=2))
    doc = cv.append_premium_row(doc, cv.build_premium_row("BTC", 1, coinbase_price=1.5, binance_spot_price=1, binance_perp_price=1))
    assert len(doc["rows"]) == 2
    btc_row = next(r for r in doc["rows"] if r["symbol"] == "BTC")
    assert btc_row["coinbase_price"] == 1.5  # last write wins for the same key
