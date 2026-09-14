"""O5 market-condition producer: regime 2-axis matrix, overlay specs, hysteresis,
Hurst parity, dial coherence and the no-policy boundary."""

from __future__ import annotations

import math
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from auto_trade.storage.config import NUMERIC_TUNING_BOUNDS, NUMERIC_TUNING_KEYS
from auto_trade.market_data import conditions
from auto_trade.market_data.conditions import (
    CONDITION_DIAL_DEFAULTS,
    HURST_MIN_CLOSED_BARS,
    _HURST_BAND_Z,
    _HURST_NULL_SIGMA,
    _HURST_RANGE,
    _HURST_RETURN_WINDOW,
    _HURST_TREND,
    _hysteresis_step,
    classify_market_conditions,
)
from auto_trade.market_data.indicators import (
    anis_lloyd_expected_rs,
    hurst_exponent,
    hurst_from_closes,
    wilder_adx,
)
from auto_trade.market_data.models import CandleBar, MarketOverlay, MarketRegime
from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed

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


# Regime cell fixtures. 520 bars because the Hurst axis reads a PINNED 480-return suffix
# (conditions._HURST_RETURN_WINDOW) and abstains below it — the band is derived from the null sigma
# measured at exactly that length, so judging a shorter window against it would be silently wrong.
# Re-validated 2026-08-10 under the Anis-Lloyd-corrected estimator and the derived band, then again
# 2026-09-04 under the "a neutral axis defers" consensus (conditions._classify_regime):
#   uptrend      adx=100.00 hurst=0.913 -> both decisive trend      -> TREND
#   sine         adx=15.75  hurst=0.097 -> both decisive range      -> RANGE
#   drift+sine   adx=23.92  hurst=0.380 -> ADX neutral, Hurst range -> RANGE (was TRANSITION)
#   noisy drift  adx=62.96  hurst=0.505 -> ADX trend, Hurst neutral -> TREND  (was TRANSITION)
#   chop drift   adx=20.88  hurst=0.482 -> both neutral             -> TRANSITION
#   n=10         both axes uncomputable                             -> UNKNOWN
#: U9-c: Hurst 핀이 정책 하한 512 로 올라가 판정에는 513 종결봉이 필요하다. 이 픽스처는
#: 그 핀을 **넘는** 테이프여야 축이 기권 대신 판정한다(구 520 은 새 핀에 8봉 모자랐다).
#: 길이는 핀에서 파생한다 — 핀이 또 움직이면 픽스처가 따라간다.
_TREND = [100.0 + i * 0.7 for i in range(_HURST_RETURN_WINDOW + 41)]
_RANGE = [100.0 + 4.0 * math.sin(i / 2.0) for i in range(520)]
_TRANSITION = [100.0 + 0.05 * i + 2.0 * math.sin(i / 3.0) for i in range(520)]
_TINY = [100.0 + i for i in range(10)]


def _drifting_walk(seed, drift=0.0025, sigma=0.010, bars=520):
    """Geometric random walk with drift — the shape live H1 crypto actually has.

    Its Hurst sits inside the null band (it IS a random walk) while its ADX can be very high,
    so it is the fixture that reproduces the 2026-09-03 live pathology directly.
    """
    rng = random.Random(seed)
    closes = [100.0]
    for _ in range(bars):
        closes.append(max(1.0, closes[-1] * math.exp(drift + rng.gauss(0, sigma))))
    return closes[1:]


#: adx=62.96 (decisive trend) with hurst=0.505 (dead centre of the null band).
_TREND_NEUTRAL_HURST = _drifting_walk(4)
#: adx=20.88 (inside the ADX middle band) with hurst=0.482 (inside the Hurst null band).
_BOTH_NEUTRAL = _drifting_walk(7)


@pytest.mark.parametrize(
    ("closes", "expected"),
    [
        (_TREND, MarketRegime.TREND),
        (_RANGE, MarketRegime.RANGE),
        (_TRANSITION, MarketRegime.RANGE),
        (_TREND_NEUTRAL_HURST, MarketRegime.TREND),
        (_BOTH_NEUTRAL, MarketRegime.TRANSITION),
        (_TINY, MarketRegime.UNKNOWN),
    ],
)
def test_regime_two_axis_consensus_matrix(closes, expected):
    result = classify_market_conditions(
        candles_1h=_candles_from_closes(closes), funding=None, captured_at=CAPTURED_AT
    )
    assert result.primary_regime is expected


def test_neutral_axis_defers_to_the_decisive_one_instead_of_forcing_transition():
    """실사고 재발 방지(2026-09-03, 24h·8,939 스냅샷): regime=transition 100%.

    Hurst 는 라이브 1h 크립토에서 귀무 밴드를 **한 번도** 벗어나지 못했고(밴드 밖 0/8,939), 구
    합의규칙은 그 '중립'을 '불일치'로 세어 ADX 가 판정한 64.8% 를 전량 폐기했다. 중립은 반대의견이
    아니라 **의견 없음**이므로 결정적인 축이 판정을 가져간다.
    """
    result = classify_market_conditions(
        candles_1h=_candles_from_closes(_TREND_NEUTRAL_HURST),
        funding=None,
        captured_at=CAPTURED_AT,
    )
    line = next(e for e in result.evidence if e.startswith("regime="))
    assert "adx_axis=trend" in line and "hurst_axis=neutral" in line, line
    assert result.primary_regime is MarketRegime.TREND

    # 거울상: ADX 가 중립이고 Hurst 만 결정적이면 Hurst 가 판정한다.
    mirrored = classify_market_conditions(
        candles_1h=_candles_from_closes(_TRANSITION),
        funding=None,
        captured_at=CAPTURED_AT,
    )
    mirror_line = next(e for e in mirrored.evidence if e.startswith("regime="))
    assert "adx_axis=neutral" in mirror_line and "hurst_axis=range" in mirror_line, mirror_line
    assert mirrored.primary_regime is MarketRegime.RANGE


def test_transition_requires_two_decisive_axes_that_disagree():
    """TRANSITION 은 '진짜 충돌' 자리다 — 두 축이 **둘 다 결정적이고** 서로 반대일 때만."""
    result = classify_market_conditions(
        candles_1h=_candles_from_closes(_TREND),
        funding=None,
        captured_at=CAPTURED_AT,
        # ADX=100(trend) 는 그대로 두고 Hurst=0.913 을 range 쪽으로 강제해 결정적 충돌을 만든다.
        dials={
            "conditions.regime_hurst_range": 0.95,
            "conditions.regime_hurst_trend": 0.96,
        },
    )
    line = next(e for e in result.evidence if e.startswith("regime="))
    assert "adx_axis=trend" in line and "hurst_axis=range" in line, line
    assert result.primary_regime is MarketRegime.TRANSITION


def test_both_axes_neutral_is_transition_not_a_manufactured_label():
    """두 축 모두 밴드 안 = 아무도 판정하지 않았다 → TRANSITION(라벨을 지어내지 않는다)."""
    result = classify_market_conditions(
        candles_1h=_candles_from_closes(_BOTH_NEUTRAL),
        funding=None,
        captured_at=CAPTURED_AT,
    )
    line = next(e for e in result.evidence if e.startswith("regime="))
    assert "adx_axis=neutral" in line and "hurst_axis=neutral" in line, line
    assert result.primary_regime is MarketRegime.TRANSITION


def test_abstaining_hurst_lets_a_decisive_adx_label_both_directions():
    """기권(계산 불능·None)도 중립과 같은 취급 — 남은 축이 판정한다. 양방향 모두 못박는다."""
    ranged = classify_market_conditions(
        candles_1h=_candles_from_closes(_RANGE[:200]),
        funding=None,
        captured_at=CAPTURED_AT,
    )
    range_line = next(e for e in ranged.evidence if e.startswith("regime="))
    assert "hurst=none" in range_line and "hurst_axis=abstain" in range_line, range_line
    assert ranged.primary_regime is MarketRegime.RANGE

    trending = classify_market_conditions(
        candles_1h=_candles_from_closes([100.0 + i * 0.5 for i in range(200)]),
        funding=None,
        captured_at=CAPTURED_AT,
    )
    assert trending.primary_regime is MarketRegime.TREND


def test_hurst_reads_increments_not_price_levels():
    """가격 레벨을 R/S 에 넣으면 무엇이든 H≈1(적분 포화) — 2026-08-02 실사고 재발 방지.

    랜덤워크 가격 캔들이 H=1.0 근방으로 오판되면 hurst_state 가 항상 "trend" 가 되어
    합의제에서 RANGE 합의가 구조적으로 불가능해진다(30d replay 분포 range 12/2880 의 정체).
    """
    import random

    rng = random.Random(7)
    closes = [100.0]
    for _ in range(520):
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
    # Decisive disagreement must be TRANSITION, never UNKNOWN — an over-eager UNKNOWN would
    # silence every downstream weapon. UNKNOWN is reserved for "neither axis is computable".
    result = classify_market_conditions(
        candles_1h=_candles_from_closes(_TREND),
        funding=None,
        captured_at=CAPTURED_AT,
        dials={
            "conditions.regime_hurst_range": 0.95,
            "conditions.regime_hurst_trend": 0.96,
        },
    )
    assert result.primary_regime is MarketRegime.TRANSITION
    assert result.primary_regime is not MarketRegime.UNKNOWN
    # 두 축이 모두 밴드 안(중립)일 때도 UNKNOWN 이 아니라 TRANSITION 이다.
    neutral = classify_market_conditions(
        candles_1h=_candles_from_closes(_BOTH_NEUTRAL), funding=None, captured_at=CAPTURED_AT
    )
    assert neutral.primary_regime is MarketRegime.TRANSITION


def test_regime_single_axis_when_hurst_needs_more_bars_than_adx():
    """축 요구량의 비대칭은 UNKNOWN 이 아니라 단일축 판정이어야 한다.

    2026-08-10 이전에는 반대였다(ADX 29봉 > Hurst). 이제 Hurst 가 480 수익률 고정창을 요구하고
    warmed ADX 는 140봉이면 되므로, 200봉 창에서는 **ADX 만** 계산된다. 이 경우 UNKNOWN 을 내면
    (= 계산 불능 선언) 하위 무기가 전부 침묵하므로, 단일축 라벨이 유지되는지 못박는다.
    """
    result = classify_market_conditions(
        candles_1h=_candles_from_closes([100.0 + i * 0.5 for i in range(200)]),
        funding=None,
        captured_at=CAPTURED_AT,
    )
    assert result.primary_regime is not MarketRegime.UNKNOWN
    line = next(e for e in result.evidence if e.startswith("regime="))
    assert "hurst=none" in line.lower(), f"Hurst 가 고정창 미만에서 기권하지 않았다: {line}"


def test_the_observation_layer_really_computes_512_returns_at_the_pinned_floor(monkeypatch):
    """A6 #12: the replay driver's ``cache_info().hits > 0`` does not prove THIS branch ran.

    ``hurst_from_closes`` is an lru_cache shared with ``manage/evidence.py``, so a hit recorded by
    that consumer satisfies the assertion with the observation layer never having reached its own
    Hurst branch at all - and the replay fixture tops out at 240 H1 bars while this axis needs
    513. Reachability is asserted here directly, on the input the estimator is actually handed.
    """
    closes = [100.0 + 4.0 * math.sin(index / 2.0) for index in range(HURST_MIN_CLOSED_BARS)]
    assert HURST_MIN_CLOSED_BARS == _HURST_RETURN_WINDOW + 1  # 512 returns need 513 closes

    seen = []
    original = conditions.hurst_from_closes

    def spy(series, **kwargs):
        series = tuple(series)
        seen.append(series)
        return original(series, **kwargs)

    monkeypatch.setattr(conditions, "hurst_from_closes", spy)

    result = classify_market_conditions(
        candles_1h=_candles_from_closes(closes), funding=None, captured_at=CAPTURED_AT
    )
    assert len(seen) == 1, "the observation layer never reached its Hurst branch"
    # The reachability claim, stated as the number the estimator actually differences.
    assert len(seen[0]) == HURST_MIN_CLOSED_BARS
    assert len(seen[0]) - 1 == _HURST_RETURN_WINDOW == 512
    line = next(item for item in result.evidence if item.startswith("regime="))
    assert "hurst=none" not in line.lower()

    # One bar short and the estimator is not called at all - the axis abstains, it does not guess.
    seen.clear()
    classify_market_conditions(
        candles_1h=_candles_from_closes(closes[:-1]), funding=None, captured_at=CAPTURED_AT
    )
    assert seen == []


def test_hurst_axis_abstains_below_the_pinned_window_it_was_calibrated_on():
    """밴드는 n=480 에서 잰 귀무 sigma 로 유도됐다 — 다른 길이에 그 임계를 대면 조용히 틀린다.

    그래서 짧은 창은 '대충 계산해서 판정'이 아니라 **기권**이다(fail-closed). 경계 바로 위/아래를
    같이 못박아, 창 상수를 누가 낮추면 이 테스트가 먼저 말하게 한다.
    """
    short = _candles_from_closes(
        [100.0 + 4.0 * math.sin(i / 2.0) for i in range(_HURST_RETURN_WINDOW)]
    )
    long_enough = _candles_from_closes(
        [100.0 + 4.0 * math.sin(i / 2.0) for i in range(_HURST_RETURN_WINDOW + 2)]
    )

    def _hurst_token(candles):
        result = classify_market_conditions(
            candles_1h=candles, funding=None, captured_at=CAPTURED_AT
        )
        line = next(e for e in result.evidence if e.startswith("regime="))
        return next(part for part in line.split() if part.startswith("hurst="))

    assert _hurst_token(short).lower() == "hurst=none"
    assert _hurst_token(long_enough).lower() != "hurst=none"


# ── Anis-Lloyd correction contract (replaces the pre-2026-08-10 raw-R/S parity pins) ──
#
# The old test here pinned the LEGACY byte-port's outputs to 1e-12. Those values are obsolete BY
# DESIGN: the estimator was deliberately changed because its i.i.d. zero point was ~0.586, which made
# the RANGE half of the regime axis arithmetically unreachable. Pinning the biased numbers would lock
# the defect in. What replaces them is the property the correction is supposed to deliver.
def test_expected_rs_matches_the_published_table():
    """E[R/S] vs Couillard & Davison (2005) Physica A 348:404-418 Table 1 (log10).

    This is the guard against the mangled summand: a widely-circulated PDF extraction of Kristoufek
    (arXiv:1201.3511) renders the term as ``sqrt((n-1)/i)`` instead of ``sqrt((n-r)/r)``, and the two
    agree closely enough at small m that only a table comparison separates them.
    """
    for length, published_log10 in (
        (10, 0.4805),
        (20, 0.6638),
        (25, 0.7208),
        (40, 0.8382),
        (50, 0.8928),
    ):
        assert math.log10(anis_lloyd_expected_rs(length)) == pytest.approx(
            published_log10, abs=5e-5
        )


def test_corrected_estimator_zero_point_is_one_half_on_pure_noise():
    """재발 감사: 추정기가 다시 편향되면 여기서 잡힌다.

    i.i.d. 가우시안은 정의상 H=0.5 다. 보정 전 이 창에서 중앙값은 0.584 였고, 그것이 RANGE 0건의
    산술적 원인이었다. 200 draw 는 sigma 0.046 에서 중앙값 표준오차 ~0.004 이므로 0.02 허용폭은
    노이즈가 아니라 편향을 잡는 폭이다(고정 seed = 결정론).
    """
    rng = random.Random(20260810)
    draws = [
        hurst_exponent(
            [rng.gauss(0.0, 1.0) for _ in range(_HURST_RETURN_WINDOW)], max_lag=50
        )
        for _ in range(200)
    ]
    values = sorted(value for value in draws if value is not None)
    assert len(values) == 200
    assert values[len(values) // 2] == pytest.approx(0.5, abs=0.02)


def test_regime_band_is_derived_from_the_measured_null_not_quoted():
    """임계가 상수로 하드코딩되면 적응형 lag/창 변경에서 조용히 틀린다 — 유도식을 못박는다."""
    assert _HURST_TREND == pytest.approx(0.5 + _HURST_BAND_Z * _HURST_NULL_SIGMA)
    assert _HURST_RANGE == pytest.approx(0.5 - _HURST_BAND_Z * _HURST_NULL_SIGMA)
    # 문헌 밴드보다 넓어야 한다 — 좁았다는 것이 2026-08-10 의 결함이다.
    assert _HURST_TREND > 0.55 and _HURST_RANGE < 0.45


def test_hurst_classification_boundaries():
    trend = [100.0 + i * 0.7 + 3.0 * math.sin(i / 5.0) for i in range(520)]
    revert = [100.0 + 5.0 * math.sin(i / 2.0) for i in range(520)]
    assert hurst_from_closes(trend) > _HURST_TREND
    assert hurst_from_closes(revert) < _HURST_RANGE


# ── ADX re-export: strategy path must resolve to the byte-same observe organ ──
def test_wilder_adx_reexport_is_the_observe_organ():
    from auto_trade.strategies import pattern_primitives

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
            "liquidity_drought producer=no_producer coverage=unimplemented:no_formula_source" in line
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


def test_hurst_cache_preserves_whole_classification_and_future_guard(monkeypatch):
    from auto_trade.market_data import indicators

    cache = indicators._cached_hurst_exponent
    cache.cache_clear()
    candles = _candles_from_closes(_TREND[:_HURST_RETURN_WINDOW + 21])
    try:
        first = classify_market_conditions(candles_1h=candles, funding=None, captured_at=CAPTURED_AT)
        again = classify_market_conditions(
            candles_1h=_candles_from_closes(_TREND[:_HURST_RETURN_WINDOW + 21]), funding=None, captured_at=CAPTURED_AT
        )
        assert first == again and cache.cache_info().hits == 1
        with pytest.raises(ValueError, match="lookahead guard"):
            classify_market_conditions(
                candles_1h=candles, funding=None,
                captured_at=candles[-1].close_time - timedelta(seconds=1)
            )
        monkeypatch.setattr(indicators, "_cached_hurst_exponent", cache.__wrapped__)
        assert first == classify_market_conditions(
            candles_1h=candles, funding=None, captured_at=CAPTURED_AT
        )
    finally:
        cache.cache_clear()


def test_revision_counts_only_flips_inside_the_48_bar_window():
    # A single VOL_SHOCK ON->OFF flip lands at ATR candle_index 192->193. It is counted in
    # ``revision`` only while the ON bar 192 sits inside the trailing _REPLAY_WINDOW (48)
    # ATR bars; appending one more calm bar slides bar 192 out of the window, dropping the
    # flip from revision, while entered_at (the window-local final-run start) stays pinned
    # to bar 193 in both cases.
    #
    # The calm prefix is 160 bars, not 100, since 2026-08-10: the transition timeline re-derives
    # the REGIME per bar (``_transition_timeline`` -> ``_classify_regime``), and the ADX axis is now
    # warmed (``wilder_adx_lookback(14)`` = 140 bars) instead of computing from bar 29. With the old
    # prefix the 48-bar window straddled that warm-up boundary, so an UNKNOWN->labelled regime step
    # was counted as a second transition and this test measured the warm-up rather than the vol flip.
    # Production is unaffected — the H1 window is ~499 bars, so the trailing 48 sit far past 140.
    candles = _vol_candles([0.2] * 160 + [5.0] * 22 + [0.2] * 90)
    inside = classify_market_conditions(
        candles_1h=candles[:240], funding=None, captured_at=CAPTURED_AT
    )
    outside = classify_market_conditions(
        candles_1h=candles[:241], funding=None, captured_at=CAPTURED_AT
    )
    assert inside.revision == 1
    assert outside.revision == 0
    assert inside.entered_at == outside.entered_at == candles[193].close_time


def test_replay_signature_ignores_the_hurst_axis_crossing_the_pinned_window(monkeypatch):
    """P3 (2026-09-05): 48봉 리플레이 창은 **ADX 축**이다 — Hurst 핀을 넘나드는 창 길이
    자체가 라벨을 뒤집어 가짜 ``revision`` 을 만들면 안 된다.

    창을 ``핀+21`` 로 두면 리플레이 프리픽스는 그 아래 48봉이라 ``핀+1`` 경계를 **가로지른다**.
    구 코드는 경계 아래 바에서는 Hurst 기권(→ADX 라벨), 위에서는 Hurst 결정 라벨을 써서 ADX 가
    미동도 없는 테이프에 전환 1회를 기록했다. 여기서는 Hurst 를 ADX 와 정반대(range)로 고정해 그
    함정을 최대로 벌린다. (U9-c: 핀이 480→512 로 올라가 길이를 핀에서 파생한다 — 리터럴 500 을
    두면 그 핀 이동에서 테스트가 조용히 '기권' 경로로 떨어진다.)
    """
    monkeypatch.setattr(
        conditions, "hurst_from_closes", lambda closes, **kwargs: 0.10
    )
    candles = _candles_from_closes(_TREND[:_HURST_RETURN_WINDOW + 21])

    result = classify_market_conditions(
        candles_1h=candles, funding=None, captured_at=CAPTURED_AT
    )

    line = next(e for e in result.evidence if e.startswith("regime="))
    # 라이브 라벨은 두 축을 그대로 쓴다(ADX trend vs Hurst range = 진짜 충돌 → TRANSITION).
    assert "adx_axis=trend" in line and "hurst_axis=range" in line, line
    assert result.primary_regime is MarketRegime.TRANSITION
    # 리플레이 타임라인은 ADX 만 본다 → 창 길이 교차로 인한 가짜 전환 0.
    assert result.revision == 0


def test_hurst_is_computed_once_per_classification_not_once_per_replay_bar(monkeypatch):
    """P3 비용축: Hurst R/S 는 프레임당 **1회**(라이브 라벨)여야 한다.

    구 코드는 리플레이 48봉마다 전체 분류기를 다시 돌려, 핀을 넘은 프리픽스마다 ``핀+1`` 개
    종가에 대한 순수 파이썬 R/S(lag 10..50)를 추가로 계산했다 — ``핀+21`` 창에서 심볼당 21회.
    """
    calls = []
    original = conditions.hurst_from_closes

    def _counting(closes, **kwargs):
        calls.append(len(closes))
        return original(closes, **kwargs)

    monkeypatch.setattr(conditions, "hurst_from_closes", _counting)
    classify_market_conditions(
        candles_1h=_candles_from_closes(_TREND[:_HURST_RETURN_WINDOW + 21]),
        funding=None,
        captured_at=CAPTURED_AT,
    )

    assert len(calls) == 1
    assert calls[0] == _HURST_RETURN_WINDOW + 1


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
