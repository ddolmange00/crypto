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


def test_v2_bybit_both_sides_is_halved_and_receipt_is_pit():
    rows = cv.build_bybit_oi_rows_v2("BTC", [{"timestamp": "1700000000000", "openInterest": "123.45"}],
                                     received_at_us=1_700_000_000_000_007)
    assert rows[0]["raw_open_interest_e8"] == 12_345_000_000
    assert rows[0]["side_convention"] == "BOTH_SIDES"
    assert rows[0]["open_interest_single_base_e8"] == 6_172_500_000
    assert rows[0]["available_at_us"] == 1_700_000_000_000_007
    assert cv.build_oi_funding_document_v2(rows)["schema"] == "crypto.v3.cross_venue_oi_funding.v2"


def test_v2_okx_unknown_sides_and_missing_values_stay_null():
    row = cv.build_okx_oi_row_v2("BTC", {"ts": "1", "oiCcy": "10", "oiUsd": ""}, received_at_us=2000)
    assert row["raw_open_interest_e8"] == 1_000_000_000
    assert row["side_convention"] == "UNVERIFIED"
    assert row["open_interest_single_base_e8"] is None
    assert row["open_interest_usd_e8"] is None
    assert cv.build_okx_oi_row_v2("BTC", {"ts": "1", "oiCcy": ""}, received_at_us=2000) is None
    assert cv.build_bybit_oi_rows_v2("BTC", [{"timestamp": "1", "openInterest": ""}], received_at_us=2000) == []


def test_v2_funding_uses_actual_settlement_and_omits_unknown_or_future():
    rows = cv.build_okx_funding_rows_v2("BTC", [
        {"fundingTime": "1", "fundingRate": "0.9", "realizedRate": "0.00008"},
        {"fundingTime": "2", "fundingRate": "0.9", "realizedRate": ""},
        {"fundingTime": "9", "realizedRate": "0.1"},
    ], received_at_us=8000)
    assert rows == [{"venue": "okx", "symbol": "BTC", "kind": "FUNDING", "at_us": 1000,
                     "available_at_us": 8000, "funding_rate_e8": 8000}]


def test_v2_append_only_reports_changed_source_values_not_receipt_changes():
    row = cv.build_bybit_oi_rows_v2("BTC", [{"timestamp": "1", "openInterest": "10"}], received_at_us=2000)[0]
    first = cv.build_oi_funding_document_v2([row])
    received_again = cv.build_oi_funding_document_v2([{**row, "available_at_us": 4000}])
    merged, changed = cv.merge_oi_funding_documents_v2(first, received_again)
    assert merged == first and changed == 0
    revised = cv.build_bybit_oi_rows_v2("BTC", [{"timestamp": "1", "openInterest": "12"}], received_at_us=4000)
    merged, changed = cv.merge_oi_funding_documents_v2(first, cv.build_oi_funding_document_v2(revised))
    assert merged == first and changed == 1
    with pytest.raises(ValueError, match="schema"):
        cv.merge_oi_funding_documents_v2(cv.build_oi_funding_document([]), first)


def test_v2_rejects_premature_availability_and_invalid_numbers():
    rows = cv.build_bybit_oi_rows_v2("BTC", [{"timestamp": "1", "openInterest": "10"}], received_at_us=2000)
    with pytest.raises(ValueError, match="available_at_us"):
        cv.build_oi_funding_document_v2([{**rows[0], "available_at_us": 999}])
    for value in ("NaN", "Infinity", "-1"):
        with pytest.raises(ValueError):
            cv.build_bybit_oi_rows_v2("BTC", [{"timestamp": "1", "openInterest": value}], received_at_us=2000)


def test_v2_single_side_rounding_uses_integer_half_even():
    rows = cv.build_bybit_oi_rows_v2("BTC", [
        {"timestamp": "1", "openInterest": "0.00000001"},
        {"timestamp": "2", "openInterest": "0.00000003"},
    ], received_at_us=3000)
    assert [row["open_interest_single_base_e8"] for row in rows] == [0, 2]


def test_oi_funding_cli_writes_v2_and_keeps_v1_bytes(tmp_path, monkeypatch, capsys):
    import argparse
    import json
    from crypto_etl import cross_venue_cli as cli, cross_venue_fetch as fetch, options

    relative_v1 = tmp_path / "cross_venue/oi_funding_btc.v1.json"
    options.write_canonical_json(relative_v1, cv.build_oi_funding_document(cv.build_bybit_oi_rows(
        "BTC", [{"timestamp": "1", "openInterest": "10"}],
    )))
    original = relative_v1.read_bytes()
    raw = [{"timestamp": "1", "openInterest": "10"}]

    def fetch_fixture(symbol, *, schema_version, **kwargs):
        assert schema_version == 2
        return cv.build_bybit_oi_rows_v2(symbol, raw, received_at_us=2000), []

    monkeypatch.setattr(fetch, "fetch_bybit_oi_funding", fetch_fixture)
    monkeypatch.setattr(fetch, "fetch_okx_oi_funding", lambda *args, **kwargs: (None, []))
    args = argparse.Namespace(symbol="BTC", lake_root=str(tmp_path), start=None, end=None, interval="1h")
    assert cli.run_oi_funding(args) == 0
    capsys.readouterr()
    v2_path = tmp_path / "cross_venue/oi_funding_btc.v2.json"
    first_v2 = v2_path.read_bytes()
    raw[0]["openInterest"] = "20"
    assert cli.run_oi_funding(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["changed_rows"] == 1
    assert v2_path.read_bytes() == first_v2
    assert relative_v1.read_bytes() == original


def test_v2_fetch_retains_separate_response_receipt_times(monkeypatch):
    from crypto_etl import cross_venue_fetch as fetch

    receipt_ns = iter([2000000, 3000000])
    monkeypatch.setattr(fetch.time, "time_ns", lambda: next(receipt_ns))
    monkeypatch.setattr(fetch.bybit, "fetch_open_interest", lambda *args, **kwargs: [{"timestamp": "1", "openInterest": "10"}])
    monkeypatch.setattr(fetch.bybit, "fetch_funding_history", lambda *args, **kwargs: [{"fundingRateTimestamp": "1", "fundingRate": "0.1"}])
    oi, funding = fetch.fetch_bybit_oi_funding("BTC", schema_version=2)
    assert oi[0]["available_at_us"] == 2000
    assert funding[0]["available_at_us"] == 3000
