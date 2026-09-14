"""S1a OHLC range volatility — Garman-Klass / Rogers-Satchell organ + facts.

The estimators read the high/low a close-to-close volatility discards (research basis:
Sun & Kristoufek 2025 — GK beats every GARCH spec on Binance 5m bars; crypto's continuous
tape removes the gap-blindness that makes equity desks distrust range estimators). These
tests lock: the exact single-bar math (hand-computed literals), the 0.0-is-a-reading /
None-is-absence distinction, member-wise abstention below the smoothing period, the
prior-only percentile (current reading EXCLUDED from its own baseline), the constants'
parity with the VOL_SHOCK pair in ``conditions``, and the builder mount over the
watermark-TRUNCATED closed window.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.market_data import conditions as conditions_module
from auto_trade.market_data.builder import build_symbol_snapshot
from auto_trade.market_data.health import FieldRequirement
from auto_trade.market_data.indicators import (
    RANGE_VOL_BASELINE,
    RANGE_VOL_MIN_SAMPLES,
    RANGE_VOL_PERIOD,
    TREND_ATR_PERIOD,
    build_range_vol_facts,
    garman_klass_variance,
    midrank_percentile,
    rogers_satchell_variance,
)
from auto_trade.market_data.models import (
    CandleBar,
    DataHealth,
    DataHealthState,
    MarketConditionSet,
    MarketRegime,
    RangeVolFacts,
    SymbolSnapshot,
    Timeframe,
)
from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed

NOW = datetime(2026, 7, 16, 12, tzinfo=timezone.utc)


def _bar(index: int = 0, *, open_=102.0, high=103.0, low=99.5, close=101.5) -> CandleBar:
    close_at = NOW + timedelta(hours=index)
    return CandleBar(close_at - timedelta(hours=1), close_at, open_, high, low, close, 10.0)


def _flat_bar(index: int = 0, price: float = 100.0) -> CandleBar:
    return _bar(index, open_=price, high=price, low=price, close=price)


# ── single-bar estimators: exact math, hand-computed off-line ──


def test_garman_klass_matches_the_hand_computed_literal() -> None:
    # O=102 H=103 L=99.5 C=101.5: 0.5·ln(103/99.5)² − (2ln2−1)·ln(101.5/102)²
    assert garman_klass_variance(_bar()) == pytest.approx(5.882608561253226e-4, rel=1e-12)


def test_rogers_satchell_matches_the_hand_computed_literal() -> None:
    # ln(103/101.5)·ln(103/102) + ln(99.5/101.5)·ln(99.5/102)
    assert rogers_satchell_variance(_bar()) == pytest.approx(6.369754477225708e-4, rel=1e-12)


def test_flat_bar_reads_zero_not_absent() -> None:
    # H == L forces O == C == H == L (CandleBar invariants): a genuinely zero-range bar is the
    # REAL reading 0.0, never None — "0.0 ≠ unknown" (models.py flow-facts rule).
    assert garman_klass_variance(_flat_bar()) == 0.0
    assert rogers_satchell_variance(_flat_bar()) == 0.0


# ── window facts: member-wise abstention + prior-only percentile ──


def test_build_range_vol_facts_abstains_member_wise_below_the_period() -> None:
    facts = build_range_vol_facts(tuple(_bar(i) for i in range(5)))
    assert facts.gk_vol is None and facts.rs_vol is None and facts.gk_pct is None
    assert facts.samples == 5  # records WHY it abstained (window < period)
    assert facts.baseline_bars == 0


def test_full_period_window_smooths_but_needs_a_prior_for_the_percentile() -> None:
    facts = build_range_vol_facts(tuple(_bar(i) for i in range(RANGE_VOL_PERIOD)))
    assert facts.gk_vol == pytest.approx((5.882608561253226e-4) ** 0.5, rel=1e-9)
    assert facts.rs_vol == pytest.approx((6.369754477225708e-4) ** 0.5, rel=1e-9)
    assert facts.samples == RANGE_VOL_PERIOD
    assert facts.gk_pct is None  # exactly one smoothed reading exists -> no prior at all
    assert facts.baseline_bars == 0


def test_degenerate_prior_yields_no_percentile() -> None:
    # 150 identical bars: every prior smoothed reading is equal (max == min) — a rank inside a
    # zero-width distribution carries no position information, so the percentile abstains. The
    # baseline count is still recorded (a FULL baseline beside an absent percentile is what
    # distinguishes "zero-dispersion prior" from the min-sample floor).
    facts = build_range_vol_facts(tuple(_bar(i) for i in range(150)))
    assert facts.gk_vol is not None
    assert facts.gk_pct is None
    assert facts.baseline_bars == RANGE_VOL_BASELINE


def test_percentile_ranks_against_prior_readings_only() -> None:
    # 120 calm bars then a run of wide ones: every prior smoothed reading is STRICTLY below the
    # newest all-wide window, so midrank == exactly 100.0. Had the current reading leaked into
    # its own baseline (equal=1), the midrank would read (n−0.5)/n < 100 — this literal locks
    # the exclusion.
    calm = [_bar(i, open_=100.0, high=100.5, low=99.5, close=100.0) for i in range(120)]
    wide = [
        _bar(120 + i, open_=100.0, high=110.0, low=91.0, close=100.0)
        for i in range(RANGE_VOL_PERIOD)
    ]
    facts = build_range_vol_facts(tuple(calm + wide))
    assert facts.gk_pct == 100.0
    assert facts.baseline_bars == RANGE_VOL_BASELINE


def test_short_prior_below_the_sample_floor_abstains() -> None:
    # period + a prior shorter than the min-sample floor: smoothed reading exists, rank refused.
    calm = [_bar(i, open_=100.0, high=100.5, low=99.5, close=100.0) for i in range(10)]
    wide = [
        _bar(10 + i, open_=100.0, high=110.0, low=91.0, close=100.0)
        for i in range(RANGE_VOL_PERIOD)
    ]
    facts = build_range_vol_facts(tuple(calm + wide))
    assert facts.gk_vol is not None
    assert facts.gk_pct is None
    assert facts.baseline_bars < RANGE_VOL_MIN_SAMPLES


def test_build_range_vol_facts_rejects_degenerate_parameters() -> None:
    bars = tuple(_bar(i) for i in range(3))
    with pytest.raises(ValueError, match="period"):
        build_range_vol_facts(bars, period=1)
    with pytest.raises(ValueError, match="min_samples"):
        build_range_vol_facts(bars, min_samples=0)
    with pytest.raises(ValueError, match="baseline"):
        build_range_vol_facts(bars, baseline=True)  # bool is not an int here


# ── constants: locked to the VOL_SHOCK pair (restated by value — import cycle) ──


def test_constants_are_locked_to_the_conditions_pair() -> None:
    # RANGE_VOL_* restates the conditions values rather than importing them (conditions imports
    # indicators — a name import would close the cycle); this lock is what keeps them from drifting.
    assert RANGE_VOL_PERIOD == TREND_ATR_PERIOD == conditions_module._ATR_PERIOD
    assert RANGE_VOL_BASELINE == conditions_module._VOL_LOOKBACK
    assert RANGE_VOL_MIN_SAMPLES == conditions_module._VOL_MIN_SAMPLE


def test_midrank_percentile_relocation_preserved_the_legacy_contract() -> None:
    # Relocated VERBATIM from conditions._percentile_rank (single definition, no drift copy).
    assert not hasattr(conditions_module, "_percentile_rank")
    assert midrank_percentile((), 1.0) == 50.0  # legacy empty-input floor
    assert midrank_percentile((1.0, 2.0, 2.0, 3.0), 2.0) == 50.0  # ties split their rank
    assert midrank_percentile((1.0, 2.0, 3.0), 4.0) == 100.0


# ── RangeVolFacts invariants ──


def test_range_vol_facts_rejects_malformed_members() -> None:
    with pytest.raises(ValueError, match="gk_vol"):
        RangeVolFacts(gk_vol=-0.1, rs_vol=None, gk_pct=None, samples=0, baseline_bars=0)
    with pytest.raises(ValueError, match="percentile"):
        RangeVolFacts(gk_vol=0.1, rs_vol=0.1, gk_pct=100.5, samples=14, baseline_bars=20)
    with pytest.raises(ValueError, match="empty baseline"):
        RangeVolFacts(gk_vol=0.1, rs_vol=0.1, gk_pct=50.0, samples=14, baseline_bars=0)
    with pytest.raises(ValueError, match="samples"):
        RangeVolFacts(gk_vol=None, rs_vol=None, gk_pct=None, samples=-1, baseline_bars=0)
    with pytest.raises(ValueError, match="non-negative integer"):
        RangeVolFacts(gk_vol=None, rs_vol=None, gk_pct=None, samples=True, baseline_bars=0)


def test_snapshot_rejects_range_vol_facts_for_a_timeframe_with_no_candles() -> None:
    observed = Observed(
        100.0,
        FieldMeta(
            source="binance_futures_public",
            event_time=NOW,
            received_time=NOW,
            received_monotonic=1.0,
            sequence=None,
            quality=FieldQuality.VALID,
        ),
    )
    with pytest.raises(ValueError, match="range_vol_facts"):
        SymbolSnapshot(
            frame_id="frame-x",
            symbol="BTCUSDT",
            captured_at=NOW,
            coherent_watermark=NOW,
            fields={"mark": observed},
            candles={},
            data_health=DataHealth(DataHealthState.HEALTHY),
            market_conditions=MarketConditionSet(
                MarketRegime.TREND, frozenset(), ("trend",), NOW, 1
            ),
            range_vol_facts={
                Timeframe.H1: RangeVolFacts(
                    gk_vol=None, rs_vol=None, gk_pct=None, samples=0, baseline_bars=0
                )
            },
        )


# ── builder mount: truncated closed window only ──


def test_builder_mounts_range_vol_facts_on_the_truncated_window() -> None:
    # One bar closes before the watermark, one after: the facts must be derived from the
    # TRUNCATED window (1 bar), proving a still-forming/late bar's repainting range can never
    # leak into the recorded volatility (lookahead class).
    observed = Observed(
        101.0,
        FieldMeta(
            source="binance_futures_public",
            event_time=NOW - timedelta(minutes=5),
            received_time=NOW,
            received_monotonic=10.0,
            sequence=1,
            quality=FieldQuality.VALID,
        ),
    )
    snapshot = build_symbol_snapshot(
        symbol="BTCUSDT",
        fields={"mark": observed},
        candles={
            Timeframe.H1: (
                _bar(-1),  # closes 11:00, before the 11:55 watermark -> kept
                CandleBar(NOW - timedelta(minutes=61), NOW - timedelta(minutes=1),
                          102.0, 103.0, 99.5, 101.5, 10.0),  # closes 11:59 -> truncated
            )
        },
        requirements=(FieldRequirement("mark", 600, 600),),
        market_conditions=MarketConditionSet(
            MarketRegime.TREND, frozenset(), ("trend",), NOW, 1
        ),
        captured_at=NOW,
        monotonic_now=11.0,
    )
    assert len(snapshot.candles[Timeframe.H1]) == 1
    facts = snapshot.range_vol_facts[Timeframe.H1]
    assert facts.samples == 1  # only the closed-before-watermark bar was consumed
    assert set(snapshot.range_vol_facts) == set(snapshot.candles)
