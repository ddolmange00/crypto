"""Ladder primitive — grade-differentiated split + structure-anchored ADD rung geometry.

Asserts the 대표님 2026-07-21 conditional-2nd-entry contract at the geometry layer: a higher-
confidence setup reserves MORE of the fixed per-trade budget for the (better-priced) 2nd entry
(expressed as a SMALLER LEG1 fraction, which IS consumed at entry sizing — not a facade), and the
ADD rung is a pullback zone anchored strictly BETWEEN the entry and the invalidation boundary
(never a chase, never adding into the break, never a fabricated level).
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from auto_trade.scenario.geometry_primitives.ladder import (
    LADDER_ADD_TRIGGER_KEY,
    LadderConfig,
    add_rung_band,
    ladder_add_trigger,
    ladder_legs_and_allocation,
    ladder_split,
    opinion_confidence,
)
from auto_trade.scenario.models import LegRole, LegSpec, PriceBand, TriggerSpec
from auto_trade.strategy.models import EvidenceGroup, Side

CONFIG = LadderConfig()


class _FakeOpinion:
    def __init__(self, group_scores):
        self.group_scores = group_scores


def _leg1(*, band=PriceBand(99.0, 101.0, 100.0), frac=0.90):
    return LegSpec(
        leg_id="leg1",
        role=LegRole.LEG1,
        anchor_id="entry-anchor",
        band=band,
        trigger=TriggerSpec("touch", "reclaim", 900, "1h", None),
        allocation_frac=frac,
        on_fail="cancel_leg",
    )


def _trigger():
    return ladder_add_trigger(timeframe="1h", max_wait_seconds=900, not_before=None)


# ── grade-differentiated split ────────────────────────────────────────────────


def test_higher_confidence_reserves_more_for_the_second_entry() -> None:
    leg1_high, add_high = ladder_split(1.0, CONFIG)
    leg1_low, add_low = ladder_split(0.0, CONFIG)
    # A stronger setup commits LESS at the first (worse) price and reserves MORE for the pullback.
    assert leg1_high < leg1_low
    assert add_high > add_low
    # Both legs are positive fractions and, with the cash reserve, never exceed one trade budget.
    for leg1_frac, add_frac in ((leg1_high, add_high), (leg1_low, add_low)):
        assert 0 < leg1_frac <= 1
        assert 0 < add_frac <= 1
        assert leg1_frac + add_frac + CONFIG.cash_reserve_frac <= 1.0 + 1e-12


def test_split_is_monotonic_and_reserve_exactly_complements_cash() -> None:
    prev = None
    for c in (0.0, 0.25, 0.5, 0.75, 1.0):
        leg1_frac, add_frac = ladder_split(c, CONFIG)
        assert leg1_frac + add_frac == pytest.approx(1.0 - CONFIG.cash_reserve_frac)
        if prev is not None:
            assert leg1_frac <= prev  # non-increasing in confidence
        prev = leg1_frac


def test_opinion_confidence_is_mean_of_present_group_scores() -> None:
    op = _FakeOpinion({EvidenceGroup.STRUCTURE: 0.8, EvidenceGroup.TREND_MOMENTUM: 0.4})
    assert opinion_confidence(op) == pytest.approx(0.6)
    assert opinion_confidence(_FakeOpinion({})) == 0.5  # empty -> neutral, never fabricated


def test_unvalidated_macro_group_cannot_silently_change_allocation_confidence() -> None:
    native = _FakeOpinion(
        {EvidenceGroup.STRUCTURE: 0.8, EvidenceGroup.TREND_MOMENTUM: 0.4}
    )
    with_macro = _FakeOpinion(
        {
            **native.group_scores,
            EvidenceGroup.CROSS_ASSET_MACRO: 0.0,
        }
    )

    assert opinion_confidence(native) == pytest.approx(0.6)
    assert opinion_confidence(with_macro) == pytest.approx(0.6)


# ── structure-anchored ADD rung geometry ─────────────────────────────────────


def test_long_rung_is_a_pullback_between_entry_and_invalidation() -> None:
    band = add_rung_band(Side.LONG, PriceBand(99.0, 101.0, 100.0), 90.0, CONFIG)
    assert band is not None
    low, high, ref = band
    assert 0 < low < high
    assert high < 99.0  # strictly below the entry low (a pullback, not a chase)
    assert low > 90.0  # strictly above the invalidation boundary (not adding into the break)


def test_short_rung_mirrors_above_entry_below_boundary() -> None:
    band = add_rung_band(Side.SHORT, PriceBand(99.0, 101.0, 100.0), 110.0, CONFIG)
    assert band is not None
    low, high, ref = band
    assert low > 101.0  # strictly above the entry high (a SHORT rally-retest)
    assert high < 110.0  # strictly below the invalidation boundary


def test_degenerate_gap_returns_none_never_a_fabricated_rung() -> None:
    # Boundary above entry.low for a LONG (no room) -> no rung.
    assert add_rung_band(Side.LONG, PriceBand(99.0, 101.0, 100.0), 100.5, CONFIG) is None
    # Non-finite boundary -> no rung.
    assert add_rung_band(Side.LONG, PriceBand(99.0, 101.0, 100.0), float("nan"), CONFIG) is None


# ── legs + allocation assembly ───────────────────────────────────────────────


def test_ladder_attaches_two_legs_with_matching_allocation() -> None:
    op = _FakeOpinion({EvidenceGroup.STRUCTURE: 1.0})  # confidence 1.0 -> max reserve
    legs, allocation = ladder_legs_and_allocation(
        leg1=_leg1(),
        side=Side.LONG,
        invalidation_boundary=90.0,
        opinion=op,
        config=CONFIG,
        add_trigger=_trigger(),
        add_anchor_id="invalidation-anchor",
        fallback_reserve_frac=0.10,
        single_leg_reason="single",
        ladder_reason="ladder",
    )
    assert len(legs) == 2
    assert legs[0].role is LegRole.LEG1
    assert legs[1].role is LegRole.ADD
    assert legs[1].trigger.event == LADDER_ADD_TRIGGER_KEY[0]
    # Allocation keys/roles match the legs and each leg fraction equals its allocation entry.
    assert set(allocation.leg_fractions) == {LegRole.LEG1, LegRole.ADD}
    assert allocation.leg_fractions[LegRole.LEG1] == pytest.approx(legs[0].allocation_frac)
    assert allocation.leg_fractions[LegRole.ADD] == pytest.approx(legs[1].allocation_frac)
    # High confidence -> LEG1 smaller than the original single-leg 0.90 (reserve moved to the ADD).
    assert legs[0].allocation_frac < 0.90
    # grok+quant S2 정합: the ladder declares a 0.0 cash reserve so the DECLARED plan matches the
    # realized full-R deployment (the 08 ADD sizes to the full remaining per-trade R via
    # allocation_frac=1.0 — a non-zero declared reserve would misstate realization). LEG1 + ADD
    # therefore sum to exactly one trade budget in the declaration.
    assert allocation.add_reserve_frac == pytest.approx(0.0)
    assert (
        allocation.leg_fractions[LegRole.LEG1] + allocation.leg_fractions[LegRole.ADD]
        == pytest.approx(1.0)
    )


def test_degenerate_geometry_falls_back_to_original_single_leg() -> None:
    legs, allocation = ladder_legs_and_allocation(
        leg1=_leg1(frac=0.90),
        side=Side.LONG,
        invalidation_boundary=100.5,  # no room for a rung
        opinion=_FakeOpinion({EvidenceGroup.STRUCTURE: 0.5}),
        config=CONFIG,
        add_trigger=_trigger(),
        add_anchor_id="invalidation-anchor",
        fallback_reserve_frac=0.10,
        single_leg_reason="single",
        ladder_reason="ladder",
    )
    assert len(legs) == 1
    assert legs[0].role is LegRole.LEG1
    assert legs[0].allocation_frac == pytest.approx(0.90)  # byte-identical original split
    assert set(allocation.leg_fractions) == {LegRole.LEG1}
    assert allocation.add_reserve_frac == pytest.approx(0.10)
