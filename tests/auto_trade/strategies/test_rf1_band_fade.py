from __future__ import annotations

import math
from dataclasses import replace
from datetime import timedelta

import pytest

from auto_trade.setup.geometry_primitives.structural_stop import StructuralStopPolicy
from auto_trade.market_data.models import CandleBar, MarketOverlay, MarketRegime, OBSERVE_ONLY_OVERLAYS, Timeframe
from auto_trade.setup.materializer import MaterializationAction, materialize_scenario
from auto_trade.strategies.confluence import combine_detections
from auto_trade.strategies.detector import DetectionContext
from auto_trade.strategies.models import AnchorKind, Side
from auto_trade.strategies.pattern_primitives import (
    directional_reversal_pattern,
    vwap_sigma_band,
    wilder_rsi,
)
from auto_trade.strategies.mean_reversion.RF1_band_fade_scalp.blueprint import BandFadeReversionBlueprint
from auto_trade.strategies.mean_reversion.RF1_band_fade_scalp.detectors import (
    KeltnerRsiBandReentryDetector,
    VwapSigmaBandReversionDetector,
)
from auto_trade.strategies.mean_reversion.RF1_band_fade_scalp.manifest import SPEC, WEAPON
from tests.auto_trade.strategies.test_pilot_detectors import NOW, _book, _snapshot
from tests.auto_trade.weapon_fixtures import all_blueprints, assembly
from tests.auto_trade.strategies.warmup_support import prepend_flat_history

#: 이 파일의 픽스처는 무기 **기하 산술**을 보는 것이라 구조 질의가 뜻을 갖지 않는다(밴드가
#: 가격의 2% 폭이거나 캔들 창이 ATR warm-up 에 못 미친다). U13 구조-스탑 관문을 **명시적으로**
#: 끈 채 읽는다 — 기본값이 조용히 꺼지는 것이 아니라 호출부가 사유와 함께 선택한다
#: (U12 ``_NO_STRUCTURE_GATE`` 와 같은 규율). 관문 계약 =
#: ``tests/auto_trade/setup/test_structural_stop_gate.py``.
_NO_STOP_GATE = StructuralStopPolicy(enforced=False)


_REFLECT_AXIS = 200.0


# Overlays that still GATE this weapon. VOL_SHOCK was demoted to observe-only on 2026-07-21
# (observe/models.OBSERVE_ONLY_OVERLAYS) — it is recorded on the scenario instead of vetoing it,
# so it must be excluded here or this test would assert the very behaviour that was removed.
GATING_OVERLAYS = tuple(
    overlay for overlay in MarketOverlay if overlay not in OBSERVE_ONLY_OVERLAYS
)


def _candle(open_: float, high: float, low: float, close: float, volume: float, index: int, count: int, minutes: int) -> CandleBar:
    start = NOW - timedelta(minutes=minutes * count)
    open_time = start + timedelta(minutes=minutes * index)
    return CandleBar(
        open_time=open_time,
        close_time=open_time + timedelta(minutes=minutes),
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=volume,
    )


def _series_from_rows(rows, minutes: int = 15) -> tuple[CandleBar, ...]:
    return tuple(_candle(*row, index=i, count=len(rows), minutes=minutes) for i, row in enumerate(rows))


def _reflect(series: tuple[CandleBar, ...]) -> tuple[CandleBar, ...]:
    # Price reflection around a constant turns a long setup into its exact short
    # mirror (EMA/ATR reflect; RSI -> 100 - RSI; high<->low swap).
    return tuple(
        replace(
            bar,
            open=_REFLECT_AXIS - bar.open,
            close=_REFLECT_AXIS - bar.close,
            high=_REFLECT_AXIS - bar.low,
            low=_REFLECT_AXIS - bar.high,
        )
        for bar in series
    )


def _keltner_rows(*, dip: float = 98.6, trig: float = 99.91, wick: float = 0.02) -> list:
    # 60 oscillating bars (not 28) so the trigger-excluded window carries the EMA(20) warm-up the
    # channel middle now requires (ema_lookback(20) = 60). The count stays EVEN so the +/-0.06
    # phase of the final bars — and therefore ATR/RSI on the unchanged 30-bar analysis slice — is
    # byte-identical to the pre-warm-up fixture; only the EMA sees the extra history.
    closes = [100.0 + (0.06 if i % 2 else -0.06) for i in range(60)] + [dip, trig]
    rows = []
    prev = closes[0]
    for close in closes:
        rows.append((prev, max(prev, close) + wick, min(prev, close) - wick, close, 100.0))
        prev = close
    return rows


def _keltner_series(*, minutes: int = 15, **kwargs) -> tuple[CandleBar, ...]:
    return _series_from_rows(_keltner_rows(**kwargs), minutes=minutes)


def _vwap_osc_rows() -> list:
    osc = [100.0 + 2.0 * math.sin(index * 1.3) for index in range(29)]
    rows = []
    prev = osc[0]
    for close in osc:
        rows.append((prev, max(prev, close) + 0.3, min(prev, close) - 0.3, close, 100.0))
        prev = close
    return rows


def _vwap_rows(
    *, climax_volume: float = 400.0, trigger_shape: str = "hammer", band_offset: float = 0.4
) -> list:
    rows = _vwap_osc_rows()
    lower_band, _, _ = vwap_sigma_band(_series_from_rows(rows), 2.0)
    close = lower_band - band_offset
    if trigger_shape == "hammer":
        # Legacy hammer: lower shadow >= 2x body, upper shadow <= 0.5x body.
        open_ = close - 0.3
        rows.append((open_, close + 0.1, open_ - 0.8, close, climax_volume))
    elif trigger_shape == "plain":
        # Full-body color bar with small wicks — no legacy reversal pattern.
        open_ = close - 1.2
        rows.append((open_, close + 0.2, open_ - 0.2, close, climax_volume))
    elif trigger_shape == "doji":
        # Tiny body — direction-ambiguous, excluded as evidence.
        open_ = close - 0.02
        rows.append((open_, close + 0.2, open_ - 0.2, close, climax_volume))
    else:
        raise ValueError(f"unknown trigger shape: {trigger_shape}")
    return rows


def _vwap_short_rows(*, band_offset: float = 0.0) -> list:
    rows = _vwap_osc_rows()
    _, _, upper_band = vwap_sigma_band(_series_from_rows(rows), 2.0)
    close = upper_band + band_offset
    # Legacy shooting star: upper shadow >= 2x body, lower shadow <= 0.5x body.
    open_ = close + 0.3
    rows.append((open_, open_ + 0.8, close - 0.1, close, 400.0))
    return rows


def _vwap_series(**kwargs) -> tuple[CandleBar, ...]:
    return _series_from_rows(_vwap_rows(**kwargs))


def _context(series, *, regime: MarketRegime = MarketRegime.RANGE, overlay=None, extra=None) -> DetectionContext:
    warmed = prepend_flat_history(series, SPEC.candle_requirements[0].minimum_bars)
    snapshot = _snapshot(regime=regime, m15=warmed)
    candles = {Timeframe.M15: warmed}
    if extra is not None:
        candles.update(extra)
    conditions = replace(
        snapshot.market_conditions,
        overlays=frozenset(() if overlay is None else {overlay}),
    )
    snapshot = replace(snapshot, candles=candles, market_conditions=conditions)
    return DetectionContext(snapshot, _book(), SPEC, NOW)


def _detect_and_materialize(detector, series, side: Side):
    context = _context(series)
    detection = detector.evaluate(context)
    assert detection is not None
    opinion = combine_detections(
        SPEC,
        (detection,),
        side=side,
        symbol=context.snapshot.symbol,
        frame_id=context.snapshot.frame_id,
        evaluated_at=NOW,
        situation_hint="range_band_fade",
    )
    return detection, materialize_scenario(
        opinion, context.level_book, context.snapshot, all_blueprints(),
        stop_policy=_NO_STOP_GATE)


# ── Keltner/RSI subtype ──────────────────────────────────────────────────────


def test_keltner_long_reentry_with_rsi_50_cross_emits_three_anchors() -> None:
    detection = KeltnerRsiBandReentryDetector().evaluate(_context(_keltner_series()))

    assert detection is not None
    assert detection.side is Side.LONG
    assert tuple(anchor.kind for anchor in detection.micro_anchors) == (
        AnchorKind.BOLLINGER_ENVELOPE,
        AnchorKind.REJECTION_BODY,
        AnchorKind.PRIOR_STOP,
    )
    assert detection.facts["band_window_excludes_trigger"] is True
    assert detection.facts["subtype"] == "keltner_rsi"
    assert detection.facts["rsi_prev"] <= 50.0 < detection.facts["rsi_curr"]


def test_keltner_short_is_the_price_reflected_mirror() -> None:
    detection = KeltnerRsiBandReentryDetector().evaluate(
        _context(_reflect(_keltner_series()))
    )

    assert detection is not None
    assert detection.side is Side.SHORT
    assert detection.facts["rsi_prev"] >= 50.0 > detection.facts["rsi_curr"]


def test_keltner_does_not_fire_without_an_rsi_50_cross() -> None:
    # A shallower reclaim leaves RSI below 50 on the trigger bar.
    assert KeltnerRsiBandReentryDetector().evaluate(
        _context(_keltner_series(trig=98.9))
    ) is None


def test_keltner_ignores_injected_5m_and_uses_the_declared_15m() -> None:
    # M5 has no producer or CandleRequirement declaration; consuming an injected
    # M5 series would bypass the declared gap/staleness contract.
    detection = KeltnerRsiBandReentryDetector().evaluate(
        _context(_keltner_series(), extra={Timeframe.M5: _keltner_series(minutes=5)})
    )

    assert detection is not None
    assert detection.facts["timeframe"] == Timeframe.M15.value


# ── VWAP sigma subtype ───────────────────────────────────────────────────────


def test_vwap_long_two_sigma_climax_reversal_emits_three_anchors() -> None:
    # Default trigger is a legacy hammer (long lower shadow) — the legacy
    # reversal-pattern set must recognize it and fire.
    detection = VwapSigmaBandReversionDetector().evaluate(_context(_vwap_series()))

    assert detection is not None
    assert detection.side is Side.LONG
    assert tuple(anchor.kind for anchor in detection.micro_anchors) == (
        AnchorKind.BOLLINGER_ENVELOPE,
        AnchorKind.REJECTION_BODY,
        AnchorKind.PRIOR_STOP,
    )
    assert detection.facts["subtype"] == "vwap_sigma"
    assert detection.facts["trigger_volume"] >= 2.0 * detection.facts["avg_volume"]


def test_vwap_short_is_the_price_reflected_mirror() -> None:
    detection = VwapSigmaBandReversionDetector().evaluate(
        _context(_reflect(_vwap_series()))
    )

    assert detection is not None
    assert detection.side is Side.SHORT


def test_vwap_requires_climax_volume() -> None:
    assert VwapSigmaBandReversionDetector().evaluate(
        _context(_vwap_series(climax_volume=100.0))
    ) is None


def test_vwap_rejects_a_non_directional_doji_trigger() -> None:
    assert VwapSigmaBandReversionDetector().evaluate(
        _context(_vwap_series(trigger_shape="doji"))
    ) is None


def test_vwap_rejects_a_plain_color_bar_without_a_legacy_pattern() -> None:
    # Body/color alone is not evidence: the legacy gate requires a completed
    # hammer/pin/engulfing/star pattern on the trigger bar.
    assert VwapSigmaBandReversionDetector().evaluate(
        _context(_vwap_series(trigger_shape="plain"))
    ) is None


def test_vwap_long_requires_a_strict_break_below_the_band() -> None:
    # Legacy position judgment: below_2σ only when price < lower_2 (strict).
    assert VwapSigmaBandReversionDetector().evaluate(
        _context(_vwap_series(band_offset=0.0))
    ) is None


def test_vwap_short_fires_on_an_exact_upper_band_touch() -> None:
    # Legacy position judgment: above_2σ includes the boundary (price >= upper_2,
    # vwap.py position rule) — exact touch is a valid short with zero excursion.
    detection = VwapSigmaBandReversionDetector().evaluate(
        _context(_series_from_rows(_vwap_short_rows()))
    )

    assert detection is not None
    assert detection.side is Side.SHORT
    assert detection.facts["excursion_atr"] == pytest.approx(0.0)


# ── Shared safety gates ──────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "detector",
    (KeltnerRsiBandReentryDetector(), VwapSigmaBandReversionDetector()),
)
def test_blocked_overlay_and_non_range_regime_fail_closed(detector) -> None:
    series = _keltner_series() if isinstance(detector, KeltnerRsiBandReentryDetector) else _vwap_series()
    for overlay in GATING_OVERLAYS:
        assert detector.evaluate(_context(series, overlay=overlay)) is None
    assert detector.evaluate(_context(series, regime=MarketRegime.TREND)) is None


# ── Blueprint geometry (04 owns SL/TP) ───────────────────────────────────────


def test_vwap_long_blueprint_targets_the_range_mean() -> None:
    detection, result = _detect_and_materialize(
        VwapSigmaBandReversionDetector(), _vwap_series(), Side.LONG
    )

    assert result.action is MaterializationAction.MATERIALIZED
    candidate = result.candidate
    assert len(candidate.legs) == 1
    assert candidate.invalidation.boundary < candidate.legs[0].band.low
    assert candidate.legs[0].band.high < candidate.payoff.targets[0].band.low
    assert candidate.payoff.targets[0].band.reference == pytest.approx(
        detection.micro_anchors[0].band.mid  # envelope mid == VWAP
    )
    assert candidate.legs[0].trigger.timeframe == Timeframe.M15.value
    # S6 end-to-end: the materializer stamped a signal-driven ExitPolicy on this REAL weapon.
    from auto_trade.setup.models import ThesisKind

    exit_policy = candidate.payoff.exit_policy
    assert exit_policy is not None
    assert exit_policy.thesis_kind is ThesisKind.MEAN_REVERSION  # RF1 fades to the mean
    assert exit_policy.runner_fraction == pytest.approx(0.35)  # MR runner raised 0.15→0.35 (2026-07-23)
    # the fair-value coordinate (structural_ceiling) = the weapon's range-mean target, kept in place
    assert exit_policy.structural_ceiling == candidate.payoff.targets[0].band


def test_vwap_short_blueprint_is_the_geometric_mirror() -> None:
    _, result = _detect_and_materialize(
        VwapSigmaBandReversionDetector(), _reflect(_vwap_series()), Side.SHORT
    )

    assert result.action is MaterializationAction.MATERIALIZED
    candidate = result.candidate
    assert candidate.invalidation.boundary > candidate.legs[0].band.high
    assert candidate.legs[0].band.low > candidate.payoff.targets[0].band.high


def test_keltner_reclaim_past_mean_falls_back_to_structural_target() -> None:
    # The RSI-50 reclaim overshoots the channel mean, so the mean target is behind
    # the entry and the blueprint uses the nearest structural level above instead.
    detection, result = _detect_and_materialize(
        KeltnerRsiBandReentryDetector(), _keltner_series(), Side.LONG
    )

    assert result.action is MaterializationAction.MATERIALIZED
    candidate = result.candidate
    assert candidate.invalidation.boundary < candidate.legs[0].band.low
    assert candidate.legs[0].band.high < candidate.payoff.targets[0].band.low
    assert candidate.payoff.targets[0].band.reference != pytest.approx(
        detection.micro_anchors[0].band.mid
    )


def test_blueprint_defers_outside_the_range_regime() -> None:
    detection = KeltnerRsiBandReentryDetector().evaluate(_context(_keltner_series()))
    opinion = combine_detections(
        SPEC, (detection,), side=Side.LONG, symbol="BTCUSDT",
        frame_id="frame-1", evaluated_at=NOW, situation_hint="range_band_fade",
    )
    trending = _snapshot(
        regime=MarketRegime.TREND,
        m15=prepend_flat_history(
            _keltner_series(), SPEC.candle_requirements[0].minimum_bars
        ),
    )
    with pytest.raises(Exception) as exc_info:
        BandFadeReversionBlueprint().materialize(opinion, _book(), trending)
    assert "regime" in str(exc_info.value)


# ── Shared organ math ────────────────────────────────────────────────────────


def test_wilder_rsi_reference_values_lock_the_organ_math() -> None:
    """L4 로컬 사본 소멸(2026-08-04 T3 투어 — organ 으로 이관 완료) 후에도 수식이 움직이면
    잡히도록, 구 byte-parity 대상이던 정확한 산출값을 레퍼런스로 고정한다."""
    values = [100.0 + 3.0 * math.sin(index * 0.7) - 0.2 * index for index in range(40)]

    def _reference(vals, period):
        changes = tuple(b - a for a, b in zip(vals, vals[1:]))
        gains = tuple(max(c, 0.0) for c in changes)
        losses = tuple(max(-c, 0.0) for c in changes)
        avg_gain = sum(gains[:period]) / period
        avg_loss = sum(losses[:period]) / period
        for gain, loss in zip(gains[period:], losses[period:]):
            avg_gain = ((period - 1) * avg_gain + gain) / period
            avg_loss = ((period - 1) * avg_loss + loss) / period
        if avg_loss == 0:
            return 100.0
        return 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)

    for period in (14, 9, 21):
        assert wilder_rsi(values, period) == _reference(values, period)


def test_vwap_sigma_band_matches_the_weighted_definition() -> None:
    series = _vwap_series()[:-1]
    lower, vwap, upper = vwap_sigma_band(series, 2.0)
    typical = [(bar.high + bar.low + bar.close) / 3.0 for bar in series]
    weights = [bar.volume for bar in series]
    expected_vwap = sum(t * w for t, w in zip(typical, weights)) / sum(weights)
    expected_sigma = math.sqrt(
        sum(w * (t - expected_vwap) ** 2 for t, w in zip(typical, weights)) / sum(weights)
    )
    assert vwap == pytest.approx(expected_vwap)
    assert upper - vwap == pytest.approx(2.0 * expected_sigma)
    assert vwap - lower == pytest.approx(2.0 * expected_sigma)


def _pattern_series(*rows) -> tuple[CandleBar, ...]:
    return tuple(
        _candle(*row, volume=100.0, index=i, count=len(rows), minutes=15)
        for i, row in enumerate(rows)
    )


def test_directional_reversal_pattern_matches_the_legacy_set() -> None:
    neutral_bull = (100.0, 100.6, 99.4, 100.5)
    bear = (100.5, 101.1, 99.9, 100.0)
    hammer = (99.8, 100.05, 99.2, 100.0)

    # Hammer fires long, not short.
    assert directional_reversal_pattern(_pattern_series(neutral_bull, bear, hammer), Side.LONG)
    assert not directional_reversal_pattern(_pattern_series(neutral_bull, bear, hammer), Side.SHORT)

    # Legacy hammer has no color condition — a bear-colored hammer still fires
    # (the pre-port gate missed exactly this long-tail wick case).
    bear_hammer = (100.0, 100.05, 99.2, 99.8)
    assert directional_reversal_pattern(_pattern_series(neutral_bull, bear, bear_hammer), Side.LONG)

    # Inside-bar is name-excluded, not a veto: a hammer inside the prior bar's
    # range still fires (the pre-port gate vetoed inside bars).
    wide = (99.0, 102.0, 98.5, 101.0)
    assert directional_reversal_pattern(_pattern_series(neutral_bull, wide, hammer), Side.LONG)

    # A plain full-body color bar completes no legacy pattern.
    plain = (99.7, 100.35, 99.65, 100.3)
    assert not directional_reversal_pattern(_pattern_series(neutral_bull, bear, plain), Side.LONG)

    # Doji is direction-ambiguous.
    doji = (100.0, 100.15, 99.9, 100.02)
    assert not directional_reversal_pattern(_pattern_series(neutral_bull, bear, doji), Side.LONG)

    # Bullish engulfing: bull body wraps the prior bear body.
    engulf = (99.95, 100.7, 99.9, 100.6)
    assert directional_reversal_pattern(_pattern_series(neutral_bull, bear, engulf), Side.LONG)

    # Morning star: bear + small middle + bull close above the first body midpoint.
    star_first = (101.5, 101.6, 99.9, 100.0)
    star_middle = (100.0, 100.5, 99.6, 100.05)
    star_third = (100.1, 101.1, 100.0, 101.0)
    assert directional_reversal_pattern(
        _pattern_series(star_first, star_middle, star_third), Side.LONG
    )

    # Shooting star fires short, not long.
    shooting_star = (100.2, 100.8, 99.95, 100.0)
    assert directional_reversal_pattern(
        _pattern_series(neutral_bull, bear, shooting_star), Side.SHORT
    )
    assert not directional_reversal_pattern(
        _pattern_series(neutral_bull, bear, shooting_star), Side.LONG
    )

    # Fewer than three closed bars → no judgment (legacy minimum).
    assert not directional_reversal_pattern(_pattern_series(bear, hammer), Side.LONG)


# ── Arsenal wiring ───────────────────────────────────────────────────────────


def test_rf1_is_a_discovered_active_weapon_with_a_registered_blueprint() -> None:
    registry = assembly().strategy_registry
    # 2026-09-05 로스터: 관측 전용(PASSIVE_OBSERVE) — 탐지·원장은 남고 진입 후보만 안 만든다.
    assert "RF1_band_fade_scalp" in {spec.strategy_id for spec in registry.active_specs}
    assert "RF1_band_fade_scalp" in {spec.strategy_id for spec in registry.passive_specs}
    spec = registry.require("RF1_band_fade_scalp")
    assert spec.detector_ids == (
        "rf1_keltner_rsi_band_reentry",
        "rf1_vwap_sigma_band_reversion",
    )
    blueprint = assembly().blueprint_registry.require_exact(
        "RF1_band_fade_scalp", spec.blueprint_id
    )
    assert blueprint.supported_sides == frozenset({Side.LONG, Side.SHORT})
    assert WEAPON.strategy_id == "RF1_band_fade_scalp"
    assert all_blueprints().require("RF1_BAND_FADE_SCALP_V1") is not None


def test_rf1_detectors_declare_factual_anchor_kinds() -> None:
    for detector in (KeltnerRsiBandReentryDetector, VwapSigmaBandReversionDetector):
        assert detector.produced_anchor_kinds == frozenset(
            {"bollinger_envelope", "rejection_body", "prior_stop"}
        )


# -- near-miss census (2026-09-06): the stand-down names its guard --------------------------------


def _guard_trace(detector, context):
    from auto_trade.strategies.detector import DetectionTrace

    trace = DetectionTrace()
    trace.begin(detector.detector_id)
    assert detector.evaluate(replace(context, trace=trace)) is None
    return trace


def _guard(detector, context) -> str | None:
    return _guard_trace(detector, context).reason_for(detector.detector_id)


def test_rf1_names_the_guard_that_stopped_it() -> None:
    """The census could only say ``no_usable_detection``; now every stand-down names the premise
    that failed, so the band/volume dials can be read off the count instead of guessed."""
    keltner, vwap = KeltnerRsiBandReentryDetector(), VwapSigmaBandReversionDetector()
    # pattern absence - the prior bar never re-entered the channel across the RSI midline
    assert _guard(keltner, _context(_keltner_series(trig=98.9))) == "no_band_reentry"
    # pattern absence - the trigger never closed beyond the 2-sigma band
    assert _guard(vwap, _context(_vwap_series(band_offset=0.0))) == "no_band_rejection"
    # first threshold - the trigger bar carried no climax volume
    assert (
        _guard(vwap, _context(_vwap_series(climax_volume=100.0)))
        == "climax_volume_below_min"
    )
    assert (
        _guard(keltner, _context(_keltner_series(), regime=MarketRegime.TREND))
        == "regime_not_usable:trend"
    )
    # FIRST reason wins: the overlay veto runs before the climax-volume screen
    assert (
        _guard(
            vwap,
            _context(_vwap_series(climax_volume=100.0), overlay=MarketOverlay.CONTAGION),
        )
        == "blocked_overlay"
    )


# -- near-miss margin (PLAN #24): a threshold guard also records its distance to the dial --------


def test_rf1_reports_how_far_the_climax_volume_was_from_the_dial() -> None:
    """RF1's live census was ~94% ``adx_above_max`` / ``climax_volume_below_min`` with no way to
    ask "how many of those frames would a 20% softer dial admit". The ratio is now on the trace.

    Hand-computed from the fixture: every oscillation bar (and the flat warm-up prefix copied from
    the first of them) carries volume 100.0, so the 20-bar baseline is exactly 100.0 and the dial
    floor is ``2.0 x 100 = 200``. A 100.0 trigger bar therefore sits at 0.50 of the dial and a
    190.0 one at 0.95 — the bin that says "a 5% softer dial would have admitted this frame".
    """
    vwap = VwapSigmaBandReversionDetector()
    half = _guard_trace(vwap, _context(_vwap_series(climax_volume=100.0)))
    edge = _guard_trace(vwap, _context(_vwap_series(climax_volume=190.0)))

    assert half.reason_for(vwap.detector_id) == "climax_volume_below_min"
    assert edge.reason_for(vwap.detector_id) == "climax_volume_below_min"
    assert half.margin_for(vwap.detector_id) == pytest.approx(0.50)
    assert edge.margin_for(vwap.detector_id) == pytest.approx(0.95)

    # a pattern-absence guard is not a threshold miss — it carries no distance
    keltner = KeltnerRsiBandReentryDetector()
    reentry = _guard_trace(keltner, _context(_keltner_series(trig=98.9)))
    assert reentry.reason_for(keltner.detector_id) == "no_band_reentry"
    assert reentry.margin_for(keltner.detector_id) is None
