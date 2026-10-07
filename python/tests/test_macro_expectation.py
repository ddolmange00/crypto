"""Kalshi-implied expectation math (PLAN I38-f, ``crypto_etl.macro_expectation``): isotonic survival, ladder
moments, FOMC categorical moments, PIT snapshot selection and threshold parsing. Pure (no network)."""

from __future__ import annotations

import pytest

from crypto_etl import macro_expectation as e


def test_isotonic_projection_pools_a_monotonicity_violation_and_leaves_the_rest():
    assert e.isotonic_nonincreasing([90, 95, 80, 60, 60, 10]) == [92, 92, 80, 60, 60, 10]
    assert e.isotonic_nonincreasing([100, 90, 80]) == [100, 90, 80]


def test_implied_moments_of_a_two_rung_ladder_concentrates_mass_at_the_midpoint():
    mean, stdev = e.implied_moments([0, 100 * e.E8], [e.E8, 0])
    assert mean == 50 * e.E8
    assert stdev == 0


def test_implied_moments_needs_ascending_thresholds_and_a_non_increasing_survival():
    with pytest.raises(e.ExpectationBuildError):
        e.implied_moments([0, 0], [e.E8, 0])
    with pytest.raises(e.ExpectationBuildError):
        e.implied_moments([0, 100], [0, e.E8])  # survival increasing


def test_a_three_rung_ladder_matches_hand_computed_moments():
    # thresholds 0 / 1 / 2 (E8 units), survival 90% / 50% / 10%: tail width = median gap = 1.
    thresholds = [0, 1 * e.E8, 2 * e.E8]
    survival = [90_000_000, 50_000_000, 10_000_000]
    mean, stdev = e.implied_moments(thresholds, survival)
    # probs: left tail 10% at -1, mid-low 40% at 0.5, mid-high 40% at 1.5, right tail 10% at 3.
    expected_mean = (
        10_000_000 * (-1 * e.E8) + 40_000_000 * (e.E8 // 2) + 40_000_000 * (3 * e.E8 // 2) + 10_000_000 * (3 * e.E8)
    ) // e.E8
    assert mean == expected_mean


def test_fomc_implied_moments_renormalises_and_weights_by_bp():
    mids = {"H0": 60_000_000, "H25": 30_000_000, "C25": 10_000_000}
    mean, stdev = e.fomc_implied_moments(mids)
    # bp × E8 like every other *_e8 field: 0.3 × 25bp + 0.1 × −25bp = 5bp
    assert mean == 5 * 100_000_000
    assert stdev > 0
    assert e.fomc_implied_moments({}) is None
    assert e.fomc_implied_moments({"UNKNOWN_CODE": 100}) is None


def test_parse_threshold_reads_the_ladder_suffix_and_both_negative_spellings():
    assert e.parse_threshold_e8("CPI-22JUN-T0.7") == 70_000_000
    assert e.parse_threshold_e8("KXPAYROLLS-26NOV-T-25000") == -2_500_000_000_000
    assert e.parse_threshold_e8("KXPCECORE-26NOV-TN0.4") == -40_000_000
    with pytest.raises(e.ExpectationBuildError):
        e.parse_threshold_e8("KXCPI-26AUG")


def test_snapshot_selection_takes_the_last_candle_at_or_before_release_minus_lead():
    candles = [{"end_period_ts": 100}, {"end_period_ts": 200}, {"end_period_ts": 400}]
    release_at_us = (400 + 3600) * 1_000_000  # 1h after the last candle: cutoff = release - 1h = 400
    assert e.select_snapshot_candle(candles, release_at_us) == {"end_period_ts": 400}
    too_early = (100 - 1) * 1_000_000 + e.SNAPSHOT_LEAD
    assert e.select_snapshot_candle(candles, too_early - 1_000_000) is None


def test_candle_mid_reads_either_field_naming_and_a_missing_side_is_unmeasured():
    assert e.candle_mid_e8({"yes_bid": {"close": "0.9000"}, "yes_ask": {"close": "0.9100"}}) == 90_500_000
    assert e.candle_mid_e8({"yes_bid": {"close_dollars": "0.90"}, "yes_ask": {"close_dollars": "0.94"}}) == 92_000_000
    assert e.candle_mid_e8({"yes_bid": {"close": None}, "yes_ask": {"close": "0.9"}}) is None


def test_ladder_document_is_unmeasured_below_the_minimum_rung_count():
    rungs = [e.LadderRung(0, 90_000_000), e.LadderRung(1 * e.E8, 10_000_000)]
    doc = e.build_ladder_document("CPI", "CPI-22JUN", "2022-06", 1_000_000, rungs, 900_000)
    assert doc["status"] == "UNMEASURED"
    assert doc["exclusion_reason"] == "THIN_LADDER"


def test_upgrade_units_converts_pre_rev2_fomc_and_nfp():
    # the lake values of 2026-09-16 FOMC (21 = plain bp) and 2026-10-02 NFP (78,100 jobs × E8)
    fomc = {"kind": "FOMC", "status": "MEASURED", "implied_mean_e8": 21, "implied_stdev_e8": 10}
    nfp = {"kind": "NFP", "status": "MEASURED", "implied_mean_e8": 7_810_000_000_000, "implied_stdev_e8": 5_412_037_509_108}
    assert e.upgrade_units(fomc)["implied_mean_e8"] == 21 * 100_000_000
    assert e.upgrade_units(nfp)["implied_mean_e8"] == 7_810_000_000  # 78.1 thousand jobs
    current = e.upgrade_units(nfp)
    assert e.upgrade_units(current) == current
    cpi = {"kind": "CPI", "status": "MEASURED", "implied_mean_e8": 31_550_000}
    assert e.upgrade_units(cpi)["implied_mean_e8"] == 31_550_000
