"""Tests for the pure soft-conviction synthesizer (manage/conviction.py).

Covers the slice-42d contract: boundary clamp, missingness renormalization,
half-life freshness decay, all-missing -> neutral, LONG/SHORT (sign) symmetry,
and corrupt (NaN/inf) input handling.
"""
from __future__ import annotations

import math

import pytest

from auto_trade.position.conviction import (
    DEFAULT_GROUP_WEIGHTS,
    Conviction,
    ConvictionGroup,
    GroupEvidence,
    synthesize_conviction,
)

G = ConvictionGroup


def _ev(value, age_sec=None, half_life_sec=None):
    return GroupEvidence(value=value, age_sec=age_sec, half_life_sec=half_life_sec)


# ------------------------------------------------------------ boundary clamp

def test_delta_clamped_within_unit_interval_from_overrange_inputs():
    out = synthesize_conviction({
        G.MOMENTUM: _ev(5.0),      # out of [-1, 1]
        G.STRUCTURE: _ev(3.0),
    })
    assert isinstance(out, Conviction)
    assert -1.0 <= out.delta <= 1.0
    # both inputs clamp to +1 -> weighted avg is exactly +1
    assert out.delta == pytest.approx(1.0)


def test_negative_overrange_clamps_to_minus_one():
    out = synthesize_conviction({
        G.MOMENTUM: _ev(-9.0),
        G.STRUCTURE: _ev(-2.0),
    })
    assert out.delta == pytest.approx(-1.0)


# --------------------------------------------------- missingness renormalize

def test_missing_group_is_excluded_and_weights_renormalized():
    # Only momentum present -> delta equals momentum value regardless of weights.
    out = synthesize_conviction({
        G.MOMENTUM: _ev(0.4),
        G.STRUCTURE: _ev(None),
        G.VOLUME_FLOW: _ev(None),
    })
    assert out.n_groups == 1
    assert out.delta == pytest.approx(0.4)


def test_missing_does_not_dilute_toward_zero():
    # momentum=+1, structure missing. If missing counted as 0 the delta would
    # drop below 1; renormalization keeps it at +1.
    out = synthesize_conviction({
        G.MOMENTUM: _ev(1.0),
        G.STRUCTURE: _ev(None),
    })
    assert out.delta == pytest.approx(1.0)


def test_two_present_groups_use_prior_weight_ratio():
    # momentum(w=1.0)=+1, event(w=0.3)=-1 -> (1*1 + 0.3*-1)/(1+0.3)
    w_m = DEFAULT_GROUP_WEIGHTS[G.MOMENTUM]
    w_e = DEFAULT_GROUP_WEIGHTS[G.EVENT]
    expected = (w_m * 1.0 + w_e * -1.0) / (w_m + w_e)
    out = synthesize_conviction({
        G.MOMENTUM: _ev(1.0),
        G.EVENT: _ev(-1.0),
    })
    assert out.delta == pytest.approx(expected)
    assert out.n_groups == 2


# ----------------------------------------------------- half-life decay

def test_half_life_decays_group_contribution():
    # One half-life of age halves the effective weight. With a lone present
    # group the delta is unchanged (single group), so pair it against another.
    fresh = synthesize_conviction({
        G.MOMENTUM: _ev(1.0),
        G.STRUCTURE: _ev(-1.0),
    })
    # Age momentum by exactly one half-life -> its weight halves, pulling the
    # blend toward structure (negative).
    decayed = synthesize_conviction({
        G.MOMENTUM: _ev(1.0, age_sec=100.0, half_life_sec=100.0),
        G.STRUCTURE: _ev(-1.0),
    })
    assert decayed.delta < fresh.delta


def test_half_life_exact_halving_matches_formula():
    w_m = DEFAULT_GROUP_WEIGHTS[G.MOMENTUM]
    w_s = DEFAULT_GROUP_WEIGHTS[G.STRUCTURE]
    eff_m = w_m * 0.5  # one half-life
    expected = (eff_m * 1.0 + w_s * -1.0) / (eff_m + w_s)
    out = synthesize_conviction({
        G.MOMENTUM: _ev(1.0, age_sec=30.0, half_life_sec=30.0),
        G.STRUCTURE: _ev(-1.0),
    })
    assert out.delta == pytest.approx(expected)


def test_deeply_stale_group_is_reweighted_away():
    # Ten half-lives -> weight ~1e-3 of base, effectively removed.
    out = synthesize_conviction({
        G.MOMENTUM: _ev(-1.0, age_sec=1000.0, half_life_sec=100.0),
        G.STRUCTURE: _ev(0.5),
    })
    # structure dominates; momentum's stale -1 barely moves the blend.
    assert out.delta > 0.45


def test_no_age_means_no_decay():
    out = synthesize_conviction({G.MOMENTUM: _ev(0.7)})
    assert out.delta == pytest.approx(0.7)


def test_zero_age_is_fresh_even_without_half_life():
    # age=0 = observed *now* -> full weight regardless of a missing half-life;
    # the group must be kept, not dropped as "aged with no usable half-life".
    out = synthesize_conviction({G.MOMENTUM: _ev(0.6, age_sec=0.0, half_life_sec=None)})
    assert out.n_groups == 1
    assert out.delta == pytest.approx(0.6)


# ------------------------------------------------------ all-missing neutral

def test_all_groups_missing_is_neutral_zero():
    out = synthesize_conviction({
        G.MOMENTUM: _ev(None),
        G.STRUCTURE: _ev(None),
        G.EVENT: _ev(None),
    })
    assert out.delta == 0.0
    assert out.n_groups == 0


def test_empty_evidence_is_neutral_zero():
    out = synthesize_conviction({})
    assert out.delta == 0.0
    assert out.n_groups == 0


# ------------------------------------------------------------ sign symmetry

def test_sign_symmetry_negating_all_inputs_negates_delta():
    ev = {
        G.MOMENTUM: _ev(0.8),
        G.STRUCTURE: _ev(-0.3),
        G.VOLUME_FLOW: _ev(0.5),
        G.DERIVATIVES: _ev(-0.9),
    }
    neg = {k: _ev(-v.value) for k, v in ev.items()}
    pos_out = synthesize_conviction(ev)
    neg_out = synthesize_conviction(neg)
    assert neg_out.delta == pytest.approx(-pos_out.delta)


def test_sign_symmetry_holds_under_freshness_decay():
    ev = {
        G.MOMENTUM: _ev(0.6, age_sec=50.0, half_life_sec=100.0),
        G.LIQUIDITY: _ev(-0.4, age_sec=10.0, half_life_sec=100.0),
    }
    neg = {k: GroupEvidence(-v.value, v.age_sec, v.half_life_sec) for k, v in ev.items()}
    assert synthesize_conviction(neg).delta == pytest.approx(
        -synthesize_conviction(ev).delta
    )


# ---------------------------------------------------- corrupt input handling

@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_corrupt_value_is_treated_as_missing(bad):
    # A NaN/inf value must not silently distort the blend; the group drops out
    # and the remaining group carries the delta.
    out = synthesize_conviction({
        G.MOMENTUM: _ev(0.5),
        G.STRUCTURE: _ev(bad),
    })
    assert out.n_groups == 1
    assert out.delta == pytest.approx(0.5)


@pytest.mark.parametrize("bad", [float("nan"), float("inf")])
def test_corrupt_age_drops_group(bad):
    # Unusable freshness -> cannot trust the evidence -> drop it.
    out = synthesize_conviction({
        G.MOMENTUM: _ev(-1.0, age_sec=bad, half_life_sec=100.0),
        G.STRUCTURE: _ev(0.3),
    })
    assert out.n_groups == 1
    assert out.delta == pytest.approx(0.3)


def test_negative_age_drops_group():
    out = synthesize_conviction({
        G.MOMENTUM: _ev(-1.0, age_sec=-5.0, half_life_sec=100.0),
        G.STRUCTURE: _ev(0.3),
    })
    assert out.n_groups == 1
    assert out.delta == pytest.approx(0.3)


@pytest.mark.parametrize("bad_hl", [0.0, -10.0, float("nan"), float("inf")])
def test_corrupt_half_life_drops_group_when_aged(bad_hl):
    out = synthesize_conviction({
        G.MOMENTUM: _ev(-1.0, age_sec=10.0, half_life_sec=bad_hl),
        G.STRUCTURE: _ev(0.3),
    })
    assert out.n_groups == 1
    assert out.delta == pytest.approx(0.3)


def test_all_corrupt_is_neutral_not_crash():
    out = synthesize_conviction({
        G.MOMENTUM: _ev(float("nan")),
        G.STRUCTURE: _ev(float("inf")),
    })
    assert out.delta == 0.0
    assert out.n_groups == 0


# ------------------------------------------------------ weight override / type

def test_custom_weights_override_prior():
    # Force equal weights -> simple mean of the two present groups.
    out = synthesize_conviction(
        {G.MOMENTUM: _ev(1.0), G.EVENT: _ev(-1.0)},
        weights={G.MOMENTUM: 1.0, G.EVENT: 1.0},
    )
    assert out.delta == pytest.approx(0.0)


# ------------------------------------------------ construction invariant (F1)

@pytest.mark.parametrize("bad_delta", [float("nan"), float("inf"), float("-inf"), 1.5, -1.5])
def test_conviction_rejects_out_of_band_delta(bad_delta):
    # A corrupt delta must fail closed at construction so no downstream soft
    # calculator (payoff trail/scaleout) can fail-open on a NaN/over-range value.
    with pytest.raises(ValueError):
        Conviction(delta=bad_delta, n_groups=1)


@pytest.mark.parametrize("bad_n", [-1, True, 1.0])
def test_conviction_rejects_bad_n_groups(bad_n):
    with pytest.raises(ValueError):
        Conviction(delta=0.0, n_groups=bad_n)


def test_conviction_boundary_deltas_are_accepted():
    for good in (-1.0, 0.0, 1.0):
        assert Conviction(delta=good, n_groups=0).delta == good


def test_synthesize_output_always_constructs():
    # Regression guard: the synthesizer's clamped output must remain constructible.
    out = synthesize_conviction({G.MOMENTUM: _ev(5.0), G.STRUCTURE: _ev(-5.0)})
    assert -1.0 <= out.delta <= 1.0 and out.n_groups >= 0


def test_default_weights_cover_all_six_groups():
    assert set(DEFAULT_GROUP_WEIGHTS.keys()) == set(ConvictionGroup)
    assert all(w >= 0 for w in DEFAULT_GROUP_WEIGHTS.values())


def test_contributions_reported_per_present_group():
    out = synthesize_conviction({
        G.MOMENTUM: _ev(0.8),
        G.STRUCTURE: _ev(None),
    })
    assert G.MOMENTUM.value in out.contributions
    assert G.STRUCTURE.value not in out.contributions


def test_output_is_frozen():
    out = synthesize_conviction({G.MOMENTUM: _ev(0.5)})
    with pytest.raises(Exception):
        out.delta = 0.9  # type: ignore[misc]
