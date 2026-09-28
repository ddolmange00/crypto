"""Surprise z-score math (PLAN I38-f, ``crypto_etl.macro_surprise``): sigma from strictly prior events only (no
lookahead), the minimum-sample gate, sign convention, and the join helper. Pure (no network)."""

from __future__ import annotations

from crypto_etl import macro_surprise as surprise
from crypto_etl import macro_surprise_fetch as surprise_fetch


def _e8(x: float) -> int:
    return round(x * surprise.E8)


def test_sigma_uses_only_strictly_prior_diffs_no_lookahead():
    # six prior events with diffs -1,-1,1,1,-1,1 (E8), a 7th with a large diff must not affect its own sigma.
    diffs = [_e8(-1), _e8(-1), _e8(1), _e8(1), _e8(-1), _e8(1)]
    # actual = implied + diff for the first six (implied fixed at 0), then a big surprise on the 7th.
    releases = []
    for month, diff in enumerate(diffs, start=1):
        releases.append((f"2020-{month:02d}-01", month, diff, 0))
    releases.append(("2020-07-01", 7, _e8(50), 0))
    rows = surprise.compute_kind_series("CPI", releases)
    assert rows[0]["status"] == "UNMEASURED" and rows[0]["reason"] == "INSUFFICIENT_SIGMA_SAMPLE"
    assert rows[5]["status"] == "UNMEASURED"  # only 5 prior, MIN_SIGMA_SAMPLE=6
    seventh = rows[6]
    assert seventh["status"] == "MEASURED"
    assert seventh["sample_n"] == 6
    expected_sigma = surprise.stdev_e8(diffs)
    assert seventh["sigma_e8"] == expected_sigma
    assert seventh["z_e8"] == _e8(50) * surprise.E8 // expected_sigma


def test_sign_convention_cpi_pce_fomc_and_nfp_mixed():
    assert surprise.sign_convention("CPI", 1) == "SUPPORTS_SHORT"
    assert surprise.sign_convention("CPI", -1) == "SUPPORTS_LONG"
    assert surprise.sign_convention("CPI", 0) == "NEUTRAL"
    assert surprise.sign_convention("FOMC", 1) == "SUPPORTS_SHORT"
    assert surprise.sign_convention("PCE", -1) == "SUPPORTS_LONG"
    assert surprise.sign_convention("NFP", 999) == "MIXED"
    assert surprise.sign_convention("NFP", -999) == "MIXED"


def test_missing_actual_or_implied_is_unmeasured_not_zero():
    row = surprise.build_surprise_row("CPI", "2022-01-01", 1, None, _e8(1), [_e8(0)] * 10)
    assert row["status"] == "UNMEASURED" and row["reason"] == "NO_ACTUAL_OR_IMPLIED"
    row = surprise.build_surprise_row("CPI", "2022-01-01", 1, _e8(1), None, [_e8(0)] * 10)
    assert row["status"] == "UNMEASURED"


def test_zero_sigma_is_unmeasured():
    row = surprise.build_surprise_row("CPI", "2022-01-01", 1, _e8(1), _e8(0), [_e8(0)] * 10)
    assert row["status"] == "UNMEASURED" and row["reason"] == "ZERO_SIGMA"


def test_join_releases_pairs_actual_and_implied_by_kind_and_release_and_drops_unmeasured_sides():
    actual_rows = [
        {"kind": "CPI", "date_et": "2022-07-13", "release_at_us": 100, "status": "MEASURED", "value_e8": _e8(1.3)},
        {"kind": "CPI", "date_et": "2022-06-10", "release_at_us": 50, "status": "UNMEASURED", "value_e8": None},
    ]
    expectation_events = [
        {"kind": "CPI", "release_at_us": 100, "status": "MEASURED", "implied_mean_e8": _e8(1.0)},
        {"kind": "CPI", "release_at_us": 50, "status": "UNMEASURED"},
    ]
    joined = surprise_fetch.join_releases(actual_rows, expectation_events)
    assert joined["CPI"] == [
        ("2022-06-10", 50, None, None),
        ("2022-07-13", 100, _e8(1.3), _e8(1.0)),
    ]
