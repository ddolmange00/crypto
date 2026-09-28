"""Pure tests for :mod:`crypto_etl.options` document builders (PLAN I38-e C90-22). No network."""

from __future__ import annotations

from crypto_etl import options
from crypto_etl.options_gamma import GammaProfile


def test_build_dvol_document_dedups_and_sorts_by_timestamp():
    rows = [(2000, 1.0, 2.0, 0.5, 1.5), (1000, 1.0, 1.0, 1.0, 1.0), (1000, 9.0, 9.0, 9.0, 9.0)]
    document = options.build_dvol_document("BTC", rows)
    assert document["schema"] == options.DVOL_SCHEMA
    assert document["currency"] == "BTC"
    assert [r["at_us"] for r in document["rows"]] == [1_000_000, 2_000_000]
    assert document["rows"][0]["open_e8"] == 900_000_000  # de-duplication keeps the last row of a repeated timestamp


def test_merge_dvol_documents_unions_by_timestamp():
    first = options.build_dvol_document("BTC", [(1000, 1, 1, 1, 1)])
    second = options.build_dvol_document("BTC", [(2000, 2, 2, 2, 2)])
    merged = options.merge_dvol_documents(first, second)
    assert [r["at_us"] for r in merged["rows"]] == [1_000_000, 2_000_000]
    assert options.merge_dvol_documents(None, second) == second


def _profile(**overrides):
    base = dict(
        currency="BTC", spot=100.0, gex_total=1.0, gamma_notional_total=2.0,
        sign_convention="dealer_long_call_short_put", gamma_flip_level=99.0, max_pain=100.0,
        max_pain_expiry_tenor_years=0.05, call_wall=110.0, put_wall=90.0, walls=(),
        instrument_count=2, expiry_count=1,
    )
    base.update(overrides)
    return GammaProfile(**base)


def test_build_gamma_snapshot_row_carries_every_field():
    row = options.build_gamma_snapshot_row(1_000_000, _profile())
    assert row["snapshot_at_us"] == 1_000_000
    assert row["currency"] == "BTC"
    assert row["gamma_flip_level_e8"] == 9_900_000_000
    assert row["walls"] == []


def test_append_gamma_snapshot_dedups_by_snapshot_instant_and_keeps_other_currencies():
    row_btc_1 = options.build_gamma_snapshot_row(1, _profile(currency="BTC"))
    row_eth_1 = options.build_gamma_snapshot_row(1, _profile(currency="ETH", spot=4.0))
    row_btc_1_again = options.build_gamma_snapshot_row(1, _profile(currency="BTC", spot=200.0))
    document = options.append_gamma_snapshot(None, "BTC", row_btc_1)
    document = options.append_gamma_snapshot(document, "ETH", row_eth_1)
    document = options.append_gamma_snapshot(document, "BTC", row_btc_1_again)
    assert document["schema"] == options.GAMMA_SCHEMA
    assert len(document["rows"]) == 2
    btc_row = next(r for r in document["rows"] if r["currency"] == "BTC")
    assert btc_row["spot_e8"] == 20_000_000_000  # re-fetch of the same snapshot instant overwrites, not duplicates
