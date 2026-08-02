"""O5 market-condition producer: regime 2-axis matrix, overlay specs, hysteresis,
Hurst parity, dial coherence and the no-policy boundary."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from auto_trade.infra.config import NUMERIC_TUNING_BOUNDS, NUMERIC_TUNING_KEYS
from auto_trade.observe import conditions
from auto_trade.observe.conditions import (
    CONDITION_DIAL_DEFAULTS,
    _hysteresis_step,
    classify_market_conditions,
)
from auto_trade.observe.indicators import hurst_exponent, wilder_adx
from auto_trade.observe.models import CandleBar, MarketOverlay, MarketRegime
from auto_trade.observe.quality import FieldMeta, FieldQuality, Observed

BASE = datetime(2026, 7, 1, 0, 0, tzinfo=timezone.utc)
CAPTURED_AT = BASE + timedelta(hours=1000)


def _candles_from_closes(closes, wiggle=0.4):
    bars = []
    previous = closes[0]
    for index, close in enumerate(closes):
        open_price = previous
        high = max(open_price, close) + wiggle
        low = min(open_price, close) - wiggle
        bars.append(
            CandleBar(
                open_time=BASE + timedelta(hours=index),
                close_time=BASE + timedelta(hours=index + 1),
                open=open_price,
                high=high,
                low=low,
                close=close,
                volume=10.0,
            )
        )
        previous = close
    return tuple(bars)


def _vol_candles(ranges, price=100.0):
    """Flat-close bars whose per-bar half-range drives the ATR% series."""
    return tuple(
        CandleBar(
            open_time=BASE + timedelta(hours=index),
            close_time=BASE + timedelta(hours=index + 1),
            open=price,
            high=price + half_range,
            low=price - half_range,
            close=price,
            volume=10.0,
        )
        for index, half_range in enumerate(ranges)
    )


def _funding(value, quality=FieldQuality.VALID):
    return Observed(
        value=value,
        meta=FieldMeta(
            source="binance_rest",
            event_time=BASE,
            received_time=BASE,
            received_monotonic=1.0,
            sequence=1,
            quality=quality,
        ),
    )


# Regime cell fixtures (validated: strong uptrend adx=100 hurst=1.0; sine oscillation
# adx=15.7 hurst=0.20; drift+sine adx=21.9(mid) hurst=0.60(trend)=disagree; n=10 -> both None).
_TREND = [100.0 + i * 0.7 for i in range(130)]
_RANGE = [100.0 + 4.0 * math.sin(i / 2.0) for i in range(130)]
_TRANSITION = [100.0 + 0.05 * i + 2.0 * math.sin(i / 3.0) for i in range(130)]
_TINY = [100.0 + i for i in range(10)]


@pytest.mark.parametrize(
    ("closes", "expected"),
    [
        (_TREND, MarketRegime.TREND),
        (_RANGE, MarketRegime.RANGE),
        (_TRANSITION, MarketRegime.TRANSITION),
        (_TINY, MarketRegime.UNKNOWN),
    ],
)
def test_regime_two_axis_consensus_matrix(closes, expected):
    result = classify_market_conditions(
        candles_1h=_candles_from_closes(closes), funding=None, captured_at=CAPTURED_AT
    )
    assert result.primary_regime is expected


def test_hurst_reads_increments_not_price_levels():
    """가격 레벨을 R/S 에 넣으면 무엇이든 H≈1(적분 포화) — 2026-08-02 실사고 재발 방지.

    랜덤워크 가격 캔들이 H=1.0 근방으로 오판되면 hurst_state 가 항상 "trend" 가 되어
    합의제에서 RANGE 합의가 구조적으로 불가능해진다(30d replay 분포 range 12/2880 의 정체).
    """
    import random

    rng = random.Random(7)
    closes = [100.0]
    for _ in range(200):
        closes.append(max(1.0, closes[-1] + rng.gauss(0, 0.8)))
    def _hurst_from_evidence(conditions) -> float:
        line = next(e for e in conditions.evidence if e.startswith("regime="))
        token = next(part for part in line.split() if part.startswith("hurst="))
        return float(token.split("=", 1)[1])

    result = classify_market_conditions(
        candles_1h=_candles_from_closes(closes[1:]), funding=None, captured_at=CAPTURED_AT
    )
    hurst = _hurst_from_evidence(result)
    assert hurst < 0.95, f"price-level saturation regressed: H={hurst}"
    # 평균회귀(사인) 픽스처는 range 쪽으로 실제 변별되어야 한다(항상-trend 결함의 부정)
    range_result = classify_market_conditions(
        candles_1h=_candles_from_closes(_RANGE), funding=None, captured_at=CAPTURED_AT
    )
    assert _hurst_from_evidence(range_result) < 0.45


def test_regime_unknown_only_on_inability_not_disagreement():
    # Disagreement (adx middle, hurst trend) must be TRANSITION, never UNKNOWN — an
    # over-eager UNKNOWN would silence every downstream weapon.
    result = classify_market_conditions(
        candles_1h=_candles_from_closes(_TRANSITION), funding=None, captured_at=CAPTURED_AT
    )
    assert result.primary_regime is MarketRegime.TRANSITION
    assert result.primary_regime is not MarketRegime.UNKNOWN


def test_regime_single_axis_when_adx_needs_more_bars_than_hurst():
    # n=28: ADX(14) needs 29 bars (None) but Hurst is computable -> single-axis label,
    # not UNKNOWN.
    result = classify_market_conditions(
        candles_1h=_candles_from_closes([100.0 + i * 0.5 for i in range(28)]),
        funding=None,
        captured_at=CAPTURED_AT,
    )
    assert result.primary_regime is not MarketRegime.UNKNOWN


# ── Hurst parity: legacy R/S values recomputed by hand this session (byte-port proof) ──
def test_hurst_parity_against_legacy_hand_calc():
    trend = [100.0 + i * 0.7 + 3.0 * math.sin(i / 5.0) for i in range(100)]
    revert = [100.0 + 5.0 * math.sin(i / 2.0) for i in range(100)]
    monotone26 = [100.0 + i * 0.5 for i in range(26)]
    short25 = [100.0 + i * 0.5 for i in range(25)]

    def adaptive(series):
        n = len(series)
        return hurst_exponent(series, max_lag=min(50, max(1, n // 2)))

    assert adaptive(trend) == pytest.approx(1.0, abs=1e-12)
    assert adaptive(revert) == pytest.approx(0.19994112873308903, abs=1e-12)
    assert adaptive(monotone26) == pytest.approx(0.9810053403183232, abs=1e-12)
    assert adaptive(short25) is None  # 3 usable lags < 4 -> insufficient


def test_hurst_classification_boundaries():
    trend = [100.0 + i * 0.7 + 3.0 * math.sin(i / 5.0) for i in range(100)]
    revert = [100.0 + 5.0 * math.sin(i / 2.0) for i in range(100)]
    assert hurst_exponent(trend, max_lag=50) > 0.55
    assert hurst_exponent(revert, max_lag=50) < 0.45


# ── ADX re-export: strategy path must resolve to the byte-same observe organ ──
def test_wilder_adx_reexport_is_the_observe_organ():
    from auto_trade.strategy import pattern_primitives

    assert pattern_primitives.wilder_adx is wilder_adx
    assert "wilder_adx" in pattern_primitives.__all__


def test_wilder_adx_value_on_trend_series():
    value = wilder_adx(_candles_from_closes(_TREND), 14)
    assert value is not None and value > 25.0


# ── VOL_SHOCK overlay: asymmetric percentile hysteresis + coverage ──
@pytest.mark.parametrize(
    ("state", "percentile", "expected"),
    [
        (False, 80.0, False),  # (70, 85] band: does not enter
        (False, 86.0, True),   # above enter (85): enters
        (True, 80.0, True),    # (70, 85] band: holds ON (asymmetry)
        (True, 85.0, True),    # at enter boundary while ON: holds
        (True, 70.0, False),   # at exit boundary: exits
        (True, 69.0, False),   # below exit: exits
    ],
)
def test_vol_shock_hysteresis_step_is_asymmetric(state, percentile, expected):
    assert _hysteresis_step(state, percentile) is expected


def test_vol_shock_fires_on_terminal_volatility_spike():
    ranges = [0.2] * 123 + [5.0]
    result = classify_market_conditions(
        candles_1h=_vol_candles(ranges), funding=None, captured_at=CAPTURED_AT
    )
    assert MarketOverlay.VOL_SHOCK in result.overlays


def test_vol_shock_absent_on_calm_series():
    result = classify_market_conditions(
        candles_1h=_vol_candles([0.2] * 124), funding=None, captured_at=CAPTURED_AT
    )
    assert MarketOverlay.VOL_SHOCK not in result.overlays


def test_vol_shock_insufficient_sample_records_coverage_not_overlay():
    result = classify_market_conditions(
        candles_1h=_vol_candles([0.2] * 30), funding=None, captured_at=CAPTURED_AT
    )
    assert MarketOverlay.VOL_SHOCK not in result.overlays
    assert any(
        e.startswith("vol_shock coverage=insufficient_sample") for e in result.evidence
    )


def test_vol_shock_carried_on_through_band_end_to_end():
    # Enter above 85, then decay into the (70,85] band: the timeline-level hysteresis must
    # CARRY ON (not re-enter, not exit), so the final bar reports the overlay active with
    # honest evidence (on / transition=held / in_band) — the crux of the asymmetry.
    ranges = [0.2] * 100 + [5.0] * 22 + [2.6] * 9  # 131 bars; final ATR% percentile 79.0
    result = classify_market_conditions(
        candles_1h=_vol_candles(ranges), funding=None, captured_at=CAPTURED_AT
    )
    assert MarketOverlay.VOL_SHOCK in result.overlays
    held = [e for e in result.evidence if e.startswith("vol_shock on transition=held")]
    assert held and "in_band(exit70,enter85]" in held[0]


def test_vol_shock_evidence_is_honest_about_transition_and_band():
    # Regression (grok S2): evidence must state the true state/transition/band position and
    # never stamp ">enter" while merely holding in-band. A fresh terminal spike is entered
    # above the enter boundary.
    spike = classify_market_conditions(
        candles_1h=_vol_candles([0.2] * 123 + [5.0]), funding=None, captured_at=CAPTURED_AT
    )
    ev = next(e for e in spike.evidence if e.startswith("vol_shock"))
    assert "on transition=entered" in ev
    assert ">enter85" in ev


# ── DERIVATIVE_DISLOCATION overlay: funding magnitude + missing-data coverage ──
@pytest.mark.parametrize("funding_value", [0.003, 0.0031, -0.004])
def test_derivative_dislocation_fires_at_or_above_enter(funding_value):
    result = classify_market_conditions(
        candles_1h=_vol_candles([0.2] * 124),
        funding=_funding(funding_value),
        captured_at=CAPTURED_AT,
    )
    assert MarketOverlay.DERIVATIVE_DISLOCATION in result.overlays


@pytest.mark.parametrize("funding_value", [0.0029, 0.001, 0.0])
def test_derivative_dislocation_absent_below_enter(funding_value):
    result = classify_market_conditions(
        candles_1h=_vol_candles([0.2] * 124),
        funding=_funding(funding_value),
        captured_at=CAPTURED_AT,
    )
    assert MarketOverlay.DERIVATIVE_DISLOCATION not in result.overlays


@pytest.mark.parametrize(
    "funding",
    [None, _funding(0.01, FieldQuality.STALE), _funding(None), _funding(math.inf)],
)
def test_derivative_dislocation_unavailable_records_coverage(funding):
    result = classify_market_conditions(
        candles_1h=_vol_candles([0.2] * 124), funding=funding, captured_at=CAPTURED_AT
    )
    assert MarketOverlay.DERIVATIVE_DISLOCATION not in result.overlays
    assert any(
        e == "derivative_dislocation coverage=funding_unavailable" for e in result.evidence
    )


# ── Five unimplemented overlays: contract skeleton + coverage telemetry only ──
# (EVENT_WINDOW left this set on 2026-07-26 — P2-O6 gave it a credential-free feed; its own
# contract is locked in ``test_conditions_event_window.py``.)
def test_unimplemented_overlays_never_active_but_report_coverage():
    result = classify_market_conditions(
        candles_1h=_candles_from_closes(_TREND),
        funding=_funding(0.01),
        captured_at=CAPTURED_AT,
    )
    # B1 (2026-07-27): LIQUIDATION_CASCADE graduated from this set (collector + classifier now
    # judge it — its coverage line is fact-carried, locked in test_cascade.py). DROUGHT stays,
    # with its reason CORRECTED to the true absence (formula, not feed).
    unimplemented = {
        MarketOverlay.CONTAGION,
        MarketOverlay.DATA_DEGRADED,
        MarketOverlay.LIQUIDITY_DROUGHT,
        MarketOverlay.EXCHANGE_DEGRADED,
    }
    assert not (result.overlays & unimplemented)
    assert MarketOverlay.LIQUIDATION_CASCADE not in result.overlays  # fact absent -> off
    coverage = [e for e in result.evidence if "coverage=unimplemented" in e]
    assert len(coverage) == len(unimplemented)
    assert any(
        "liquidity_drought coverage=unimplemented:no_formula_source" in line
        for line in result.evidence
    )
    assert MarketOverlay.EVENT_WINDOW not in unimplemented


# ── Replay determinism + entered_at/revision contract ──
def test_replay_is_deterministic():
    candles = _vol_candles([0.2] * 123 + [5.0])
    first = classify_market_conditions(
        candles_1h=candles, funding=_funding(0.004), captured_at=CAPTURED_AT
    )
    second = classify_market_conditions(
        candles_1h=candles, funding=_funding(0.004), captured_at=CAPTURED_AT
    )
    assert first == second


def test_entered_at_never_after_captured_at_and_revision_non_negative():
    for closes in (_TREND, _RANGE, _TINY):
        result = classify_market_conditions(
            candles_1h=_candles_from_closes(closes), funding=None, captured_at=CAPTURED_AT
        )
        assert result.entered_at <= CAPTURED_AT
        assert result.revision >= 0


def test_no_candles_stamps_captured_at_with_zero_revision():
    result = classify_market_conditions(
        candles_1h=(), funding=None, captured_at=CAPTURED_AT
    )
    assert result.entered_at == CAPTURED_AT
    assert result.revision == 0
    assert result.primary_regime is MarketRegime.UNKNOWN


def test_lookahead_guard_rejects_candle_closing_after_captured_at():
    # Producer-side defense-in-depth (quant S2#1): a bar whose close_time exceeds
    # captured_at must raise regardless of the builder's watermark truncation — a wiring
    # mistake must not leak a future bar into the regime / CellKey (an S0-class leak).
    late = _candles_from_closes([100.0 + i for i in range(30)])
    captured = late[-1].close_time - timedelta(hours=1)  # last bar closes AFTER captured_at
    with pytest.raises(ValueError, match="lookahead guard"):
        classify_market_conditions(candles_1h=late, funding=None, captured_at=captured)


def test_revision_counts_only_flips_inside_the_48_bar_window():
    # A single VOL_SHOCK ON->OFF flip lands at ATR candle_index 132->133. It is counted in
    # ``revision`` only while the ON bar 132 sits inside the trailing _REPLAY_WINDOW (48)
    # ATR bars; appending one more calm bar slides bar 132 out of the window, dropping the
    # flip from revision, while entered_at (the window-local final-run start) stays pinned
    # to bar 133 in both cases.
    candles = _vol_candles([0.2] * 100 + [5.0] * 22 + [0.2] * 90)
    inside = classify_market_conditions(
        candles_1h=candles[:180], funding=None, captured_at=CAPTURED_AT
    )
    outside = classify_market_conditions(
        candles_1h=candles[:181], funding=None, captured_at=CAPTURED_AT
    )
    assert inside.revision == 1
    assert outside.revision == 0
    assert inside.entered_at == outside.entered_at == candles[133].close_time


# ── Dial coherence: every consumer default sits inside its registered config bounds ──
def test_condition_dials_registered_and_within_bounds():
    for key, default in CONDITION_DIAL_DEFAULTS.items():
        assert key in NUMERIC_TUNING_KEYS
        lower, upper = NUMERIC_TUNING_BOUNDS[key]
        assert lower < default <= upper


def test_removed_derivative_dislocation_exit_is_not_a_registered_dial():
    # The dead exit dial (no funding series to run hysteresis over) is removed from both the
    # config registry and the consumer defaults so the two cannot drift.
    assert "conditions.derivative_dislocation_exit" not in NUMERIC_TUNING_KEYS
    assert "conditions.derivative_dislocation_exit" not in NUMERIC_TUNING_BOUNDS
    assert "conditions.derivative_dislocation_exit" not in CONDITION_DIAL_DEFAULTS


# ── Dial injection: overrides are consumed, band coherence is enforced ──
def test_dial_injection_overrides_thresholds():
    # A calm constant series sits at percentile 50 (VOL_SHOCK off by default). Injecting a
    # lower enter/exit band makes the same series fire, proving the dials are consumed.
    calm = _vol_candles([0.2] * 124)
    off = classify_market_conditions(candles_1h=calm, funding=None, captured_at=CAPTURED_AT)
    assert MarketOverlay.VOL_SHOCK not in off.overlays
    on = classify_market_conditions(
        candles_1h=calm,
        funding=None,
        captured_at=CAPTURED_AT,
        dials={
            "conditions.vol_shock_enter_pct": 40.0,
            "conditions.vol_shock_exit_pct": 30.0,
        },
    )
    assert MarketOverlay.VOL_SHOCK in on.overlays


def test_dial_injection_ignores_foreign_namespace_keys():
    # I-2 may forward the shared numeric_tuning map; non-conditions.* keys belong to other
    # consumers and must be ignored here (not raise, not alter conditions thresholds).
    result = classify_market_conditions(
        candles_1h=_vol_candles([0.2] * 124),
        funding=None,
        captured_at=CAPTURED_AT,
        dials={"entry.buffer_atr": 0.15, "risk.edge_slope": 0.01},
    )
    assert MarketOverlay.VOL_SHOCK not in result.overlays


@pytest.mark.parametrize(
    "bad_dials",
    [
        {"conditions.vol_shock_exit_pct": 90.0, "conditions.vol_shock_enter_pct": 85.0},
        {"conditions.regime_adx_range": 30.0, "conditions.regime_adx_trend": 25.0},
        {"conditions.regime_hurst_range": 0.60, "conditions.regime_hurst_trend": 0.55},
    ],
)
def test_dial_injection_rejects_incoherent_bands(bad_dials):
    # Cross-key coherence: exit < enter and range < trend on every axis, else the overlay /
    # regime logic would invert — fail closed.
    with pytest.raises(ValueError, match="must be below"):
        classify_market_conditions(
            candles_1h=_vol_candles([0.2] * 30),
            funding=None,
            captured_at=CAPTURED_AT,
            dials=bad_dials,
        )


def test_dial_injection_rejects_unknown_conditions_key():
    # A conditions.* typo or the removed dead dial must not pass silently.
    with pytest.raises(ValueError, match="unknown conditions dial"):
        classify_market_conditions(
            candles_1h=_vol_candles([0.2] * 30),
            funding=None,
            captured_at=CAPTURED_AT,
            dials={"conditions.derivative_dislocation_exit": 0.002},
        )


# ── no-policy boundary (plan Task 6.2): the fact layer carries no action vocabulary ──
def test_conditions_module_has_no_policy_vocabulary():
    source = Path(conditions.__file__).read_text(encoding="utf-8")
    forbidden = (
        "ALLOW",
        "HALT",
        "REDUCE",
        "kill_switch",
        "leverage",
        "sizing",
        "kelly",
        "notional",
        "position",
        "order",
    )
    hits = [token for token in forbidden if token in source]
    assert not hits, hits
