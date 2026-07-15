"""SCENARIO_ARCHETYPE_REDESIGN §9 — TREND-CONTINUATION 아키타입 (side-symmetric).

강추세 no_target_zone 우회: 정적 S/R zone 대신 동적 EMA 앵커로 진입 좌표 산출.
핀: trend_phase 게이트(markup/markdown·미소진·adx>임계) · EMA20 앵커 enter1<mark(long)/>mark(short) ·
    2-leg(EMA50 평단) · 되돌림 깊이 캡(>0.618 무효) · confirm=retest_reclaim · default OFF · 좌표 불변식.
"""
import types

import trade.strategy.scenario.zone_scenario as zs
from trade.observe.regime.trend_phase import (
    PHASE_MARKUP,
    PHASE_MARKDOWN_MID,
    PHASE_ACCUMULATION,
    TrendPhaseState,
)


def _candle(c, h=None, l=None):
    h = c + 0.3 if h is None else h
    l = c - 0.3 if l is None else l
    return types.SimpleNamespace(open=float(c), high=float(h), low=float(l),
                                 close=float(c), volume=100.0, timestamp=0)


def _tp(phase, direction, adx=30.0, exhaustion=False):
    bias = 0.5 if direction == "up" else (-0.5 if direction == "down" else 0.0)
    return TrendPhaseState(phase=phase, phase_bias=bias, confidence=0.6,
                           direction=direction, adx=adx, hurst=0.6,
                           is_exhaustion=exhaustion)


def _snap(mark, candles_15m, tp_state):
    return types.SimpleNamespace(symbol="BTCUSDT", mark_price=float(mark),
                                 candles_15m=candles_15m, trend_phase=tp_state)


def _patch_atr(monkeypatch, atr=1.0):
    """build_sr_map 을 15m ATR 만 담은 최소 srmap 으로 대체(continuation 은 ATR 만 소비)."""
    srmap = types.SimpleNamespace(by_tf={"15m": types.SimpleNamespace(atr=float(atr))})
    monkeypatch.setattr(zs, "build_sr_map", lambda s, tfs=None: srmap)
    monkeypatch.setenv("CRYPTO_ARCHETYPE_CONTINUATION_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_SCENARIO_SL_BUFFER_ATR", raising=False)
    monkeypatch.delenv("CRYPTO_STOP_FLOOR_PCT", raising=False)


def _uptrend_15m(n=120, slope=0.4, base=100.0):
    return [_candle(base + i * slope) for i in range(n)]


def _downtrend_15m(n=120, slope=0.4, base=150.0):
    return [_candle(base - i * slope) for i in range(n)]


# ── long: markup 상승추세 continuation ────────────────────────────────────────
def test_continuation_long_uptrend(monkeypatch):
    _patch_atr(monkeypatch)
    candles = _uptrend_15m()
    mark = candles[-1].close + 0.5              # 최신 종가 위 = mark > EMA20 보장(눌림 대기 geometry)
    scn = zs.build_zone_scenario(
        _snap(mark, candles, _tp(PHASE_MARKUP, "up")),
        "long", "TrendPullback", decision_id="c1", trade_style="day",
    )
    assert scn is not None
    assert scn.scenario_type == zs.ST_TREND_CONTINUATION_LONG
    assert scn.structural_sl < scn.enter2 < scn.enter1 < scn.tp   # 2-leg 불변식
    assert scn.enter1 < mark                                      # 동적 지지로 되돌림 대기
    assert scn.confirm_mode == "retest_reclaim"
    assert scn.confirm_level == scn.enter1
    assert scn.observe_family == "trend_continuation"
    assert scn.entry_mode == "limit"
    assert scn.leg_policy == "scale_in"


# ── short: markdown 하락추세 continuation (미러) ───────────────────────────────
def test_continuation_short_downtrend(monkeypatch):
    _patch_atr(monkeypatch)
    candles = _downtrend_15m()
    mark = candles[-1].close - 0.5              # 최신 종가 아래 = mark < EMA20 (반등 대기 geometry)
    scn = zs.build_zone_scenario(
        _snap(mark, candles, _tp(PHASE_MARKDOWN_MID, "down")),
        "short", "BreakdownSignal", decision_id="c2", trade_style="day",
    )
    assert scn is not None
    assert scn.scenario_type == zs.ST_TREND_CONTINUATION_SHORT
    assert scn.tp < scn.enter1 < scn.enter2 < scn.structural_sl   # 미러 불변식
    assert scn.enter1 > mark                                      # 저항으로 반등 대기
    assert scn.confirm_mode == "retest_reclaim"
    assert scn.observe_family == "trend_continuation"


# ── 게이트: default OFF 면 continuation enabled=False ──────────────────────────
def test_continuation_default_off(monkeypatch):
    monkeypatch.delenv("CRYPTO_ARCHETYPE_CONTINUATION_ENABLED", raising=False)
    assert zs._archetype_continuation_enabled() is False


def _gate_snap(tp_state):
    return types.SimpleNamespace(trend_phase=tp_state)


# ── 게이트: 소진(is_exhaustion) 추세는 배제 ───────────────────────────────────
def test_continuation_exhaustion_excluded():
    snap = _gate_snap(_tp(PHASE_MARKUP, "up", exhaustion=True))
    assert zs.continuation_trend_gate(snap, "long") is False


# ── 게이트: 낮은 ADX(약추세)는 배제 ───────────────────────────────────────────
def test_continuation_low_adx_excluded():
    snap = _gate_snap(_tp(PHASE_MARKUP, "up", adx=15.0))
    assert zs.continuation_trend_gate(snap, "long") is False


# ── 게이트: 방향 미정렬(markup 인데 short 요청) 배제 ─────────────────────────────
def test_continuation_direction_mismatch_excluded():
    snap = _gate_snap(_tp(PHASE_MARKUP, "up"))
    assert zs.continuation_trend_gate(snap, "short") is False
    # markdown 인데 long 요청도 배제
    snap2 = _gate_snap(_tp(PHASE_MARKDOWN_MID, "down"))
    assert zs.continuation_trend_gate(snap2, "long") is False


# ── 게이트: accumulation(range) 은 continuation 아님 ─────────────────────────────
def test_continuation_accumulation_excluded():
    snap = _gate_snap(_tp(PHASE_ACCUMULATION, "flat"))
    assert zs.continuation_trend_gate(snap, "long") is False
    assert zs.continuation_trend_gate(snap, "short") is False


# ── 게이트: 정상 강추세는 통과(양방향) ────────────────────────────────────────
def test_continuation_gate_passes_strong_trend():
    assert zs.continuation_trend_gate(_gate_snap(_tp(PHASE_MARKUP, "up")), "long") is True
    assert zs.continuation_trend_gate(_gate_snap(_tp(PHASE_MARKDOWN_MID, "down")), "short") is True


# ── 깊이 캡: 되돌림 >61.8% 면 pullback_too_deep ───────────────────────────────
def test_continuation_pullback_too_deep_rejected(monkeypatch):
    _patch_atr(monkeypatch)
    # 오래 횡보(EMA20 낮음) 후 최근 급등(swing_high 높음) → 진입가(EMA20)가 golden zone(>61.8%)보다 깊음.
    # mark 는 EMA20 위(not_pullback 통과)로 두어 깊이 캡이 실제 발동함을 격리 검증.
    flat = [_candle(100.0) for _ in range(110)]
    spike = [_candle(100.0 + i * 7.0) for i in range(1, 6)]   # 107 114 121 128 135
    candles = flat + spike
    mark = 110.0
    reasons = []
    scn = zs._build_continuation(
        _snap(mark, candles, _tp(PHASE_MARKUP, "up")),
        "long", "TrendPullback", trade_style="day",
        out_scenario_type=zs.ST_TREND_CONTINUATION_LONG, block_reason=reasons,
    )
    assert scn is None
    assert "pullback_too_deep" in reasons


# ── 얕은 눌림(min_retrace 미만) → pullback_too_shallow (measured-move RR<1 차단, quant S2) ──
def test_continuation_pullback_too_shallow_rejected(monkeypatch):
    _patch_atr(monkeypatch)
    monkeypatch.setenv("CRYPTO_CONTINUATION_MIN_RETRACE", "0.5")   # 높게 → 선형상승 r≈0.33 이 shallow
    candles = _uptrend_15m()
    mark = candles[-1].close + 0.5
    reasons = []
    scn = zs._build_continuation(
        _snap(mark, candles, _tp(PHASE_MARKUP, "up")),
        "long", "TrendPullback", trade_style="day",
        out_scenario_type=zs.ST_TREND_CONTINUATION_LONG, block_reason=reasons,
    )
    assert scn is None
    assert "pullback_too_shallow" in reasons


# ── trend_phase 결손(관측 불가) → 게이트 False ────────────────────────────────
def test_continuation_no_trend_phase_gate_false(monkeypatch):
    _patch_atr(monkeypatch)
    candles = _uptrend_15m()
    mark = candles[-1].close + 0.5
    snap = types.SimpleNamespace(symbol="BTCUSDT", mark_price=float(mark),
                                 candles_15m=candles, trend_phase=None)
    assert zs.continuation_trend_gate(snap, "long") is False
