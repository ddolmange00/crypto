"""IMP-087 — PositionPersona 분류기 + 신규 진입 신호 SL/TP 라우터."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Tuple

import pytest

from engine.execute.execution.persona_classifier import (
    PERSONA_COUNTER_SCALP,
    PERSONA_SCALP_BURST,
    PERSONA_SCALP_REVERT,
    PERSONA_SWING_TREND,
    apply_persona_to_signal,
    classify_persona,
    derive_levels,
)
from trade.strategy.engines.trend_pullback import TradeSignal


@dataclass
class _Candle:
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float = 1000.0


@dataclass
class _Snapshot:
    symbol: str
    mark_price: float
    candles_15m: Tuple[_Candle, ...] = field(default_factory=tuple)
    candles_1h: Tuple[_Candle, ...] = field(default_factory=tuple)


def _trending(n: int, start: float, step: float, range_size: float = 1.0):
    out = []
    price = start
    for _ in range(n):
        nxt = price + step
        high = max(price, nxt) + range_size / 2
        low = min(price, nxt) - range_size / 2
        out.append(_Candle(
            timestamp=datetime(2026, 5, 24, tzinfo=timezone.utc),
            open=price, high=high, low=low, close=nxt,
        ))
        price = nxt
    return tuple(out)


def _range(n: int, base: float = 100.0, atr_size: float = 0.5):
    out = []
    for i in range(n):
        price = base + ((-1) ** i) * 0.1
        out.append(_Candle(
            timestamp=datetime(2026, 5, 24, tzinfo=timezone.utc),
            open=price, high=price + atr_size / 2, low=price - atr_size / 2,
            close=price,
        ))
    return tuple(out)


def _signal(symbol="BTCUSDT", side="long", entry=100.0, sl=95.0, tp1=105.0, tp2=110.0):
    return TradeSignal(
        symbol=symbol, side=side, entry_price=entry,
        stop_loss=sl, take_profit_1=tp1, take_profit_2=tp2,
        reason="test",
    )


# ── classifier ─────────────────────────────────────────

def test_classify_persona_swing_trend_long():
    snap = _Snapshot(
        symbol="BTCUSDT", mark_price=160.0,
        candles_15m=_trending(35, 100, 2.0, 1.0),
        candles_1h=_trending(60, 50, 2.0, 1.0),
    )
    result = classify_persona(snap, symbol="BTCUSDT", is_long=True)
    assert result is not None
    persona, sl_m, tp1_m, tp2_m, atr = result
    assert persona == PERSONA_SWING_TREND
    assert tp2_m > tp1_m > 0


def test_classify_persona_counter_scalp_when_short_against_uptrend():
    snap = _Snapshot(
        symbol="BTCUSDT", mark_price=160.0,
        candles_15m=_trending(35, 100, 2.0, 1.0),
        candles_1h=_trending(60, 50, 2.0, 1.0),
    )
    persona, *_ = classify_persona(snap, symbol="BTCUSDT", is_long=False)
    assert persona == PERSONA_COUNTER_SCALP


def test_classify_persona_scalp_revert_in_range():
    snap = _Snapshot(
        symbol="BTCUSDT", mark_price=100.0,
        candles_15m=_range(40), candles_1h=_range(60),
    )
    persona, *_ = classify_persona(snap, symbol="BTCUSDT", is_long=True)
    assert persona == PERSONA_SCALP_REVERT


def test_classify_persona_returns_none_when_candles_insufficient():
    snap = _Snapshot(symbol="BTCUSDT", mark_price=100.0,
                     candles_15m=tuple(), candles_1h=tuple())
    assert classify_persona(snap, symbol="BTCUSDT", is_long=True) is None


# ── derive_levels ─────────────────────────────────────────

def test_derive_levels_long_basic():
    sl, tp1, tp2 = derive_levels(
        entry_price=100.0, is_long=True, mark_price=100.0,
        atr_val=1.0, sl_mult=1.5, tp1_mult=1.0, tp2_mult=2.0,
        max_sl_pct=0.05,
    )
    assert sl == pytest.approx(98.5)
    assert tp1 == pytest.approx(101.0)
    assert tp2 == pytest.approx(102.0)


def test_derive_levels_short_inverted():
    sl, tp1, tp2 = derive_levels(
        entry_price=100.0, is_long=False, mark_price=100.0,
        atr_val=1.0, sl_mult=1.5, tp1_mult=1.0, tp2_mult=2.0,
        max_sl_pct=0.05,
    )
    assert sl == pytest.approx(101.5)
    assert tp1 == pytest.approx(99.0)
    assert tp2 == pytest.approx(98.0)


def test_derive_levels_max_sl_pct_cap():
    """ATR가 매우 커서 SL이 entry-5% 너머면 강제 cap."""
    sl, _, _ = derive_levels(
        entry_price=100.0, is_long=True, mark_price=100.0,
        atr_val=10.0, sl_mult=2.0, tp1_mult=1.0, tp2_mult=2.0,
        max_sl_pct=0.05,
    )
    assert sl == pytest.approx(95.0)


def test_derive_levels_can_enforce_min_tp1_r():
    _, tp1, _ = derive_levels(
        entry_price=100.0, is_long=True, mark_price=100.0,
        atr_val=1.0, sl_mult=1.5, tp1_mult=1.0, tp2_mult=2.0,
        max_sl_pct=0.05, min_tp1_r=1.0,
    )
    assert tp1 == pytest.approx(101.5)


# ── apply_persona_to_signal (router) ─────────────────────────────────────────

def test_router_disabled_returns_original_signal(monkeypatch):
    monkeypatch.setenv("CRYPTO_PERSONA_ROUTER_ENABLED", "0")
    sig = _signal()
    snap = _Snapshot(
        symbol="BTCUSDT", mark_price=100.0,
        candles_15m=_range(40), candles_1h=_range(60),
    )
    out, persona = apply_persona_to_signal(sig, snap)
    assert out is sig  # 원본 그대로 반환
    assert persona is None


def test_router_enabled_overrides_sl_tp_for_swing_trend(monkeypatch):
    monkeypatch.setenv("CRYPTO_PERSONA_ROUTER_ENABLED", "1")
    sig = _signal(entry=160.0, sl=159.0, tp1=160.5, tp2=161.0)  # 매우 타이트한 원본
    snap = _Snapshot(
        symbol="BTCUSDT", mark_price=160.0,
        candles_15m=_trending(35, 100, 2.0, 1.0),
        candles_1h=_trending(60, 50, 2.0, 1.0),
    )
    out, persona = apply_persona_to_signal(sig, snap)
    assert persona == PERSONA_SWING_TREND
    # SWING_TREND: SL/TP 모두 원본보다 와이드
    assert out.stop_loss < sig.stop_loss
    assert out.take_profit_1 - out.entry_price >= out.entry_price - out.stop_loss
    assert out.take_profit_2 > sig.take_profit_2
    assert "PERSONA_SWING_TREND" in out.preset_name


def test_router_preserves_signal_when_snapshot_missing(monkeypatch):
    monkeypatch.setenv("CRYPTO_PERSONA_ROUTER_ENABLED", "1")
    sig = _signal()
    out, persona = apply_persona_to_signal(sig, None)
    assert out is sig
    assert persona is None


def test_router_preserves_signal_when_context_insufficient(monkeypatch):
    monkeypatch.setenv("CRYPTO_PERSONA_ROUTER_ENABLED", "1")
    sig = _signal()
    snap = _Snapshot(symbol="BTCUSDT", mark_price=100.0,
                     candles_15m=tuple(), candles_1h=tuple())
    out, persona = apply_persona_to_signal(sig, snap)
    assert out is sig
    assert persona is None


def test_router_short_persona_levels_correctly_inverted(monkeypatch):
    monkeypatch.setenv("CRYPTO_PERSONA_ROUTER_ENABLED", "1")
    # 조임금지 고정거동 하에서 SHORT 재산출 검증 — 원본 SL 을 자살스톱(100.1, 0.1%)으로 두어
    # persona(1.0×ATR)가 *넓히며* 통과하게 함(inversion 정상 산출 확인).
    sig = _signal(side="short", entry=100.0, sl=100.1, tp1=99.0, tp2=98.0)
    snap = _Snapshot(
        symbol="BTCUSDT", mark_price=100.0,
        candles_15m=_range(40), candles_1h=_range(60),
    )
    out, persona = apply_persona_to_signal(sig, snap)
    # SCALP_REVERT (range market)
    assert persona == PERSONA_SCALP_REVERT
    assert out.stop_loss > out.entry_price  # SHORT SL 위
    assert out.take_profit_1 < out.entry_price  # SHORT TP 아래
    assert out.take_profit_2 < out.take_profit_1


def test_router_rejects_inverted_output_keeps_original(monkeypatch):
    """안전망 — 페르소나 결과가 LONG TP < entry 같은 비정상이면 원본 보존."""
    monkeypatch.setenv("CRYPTO_PERSONA_ROUTER_ENABLED", "1")
    # entry 0 → derive_levels 가 음수 / 비정상 산출
    sig = TradeSignal(
        symbol="BTCUSDT", side="long", entry_price=0.0,
        stop_loss=0.0, take_profit_1=0.0, take_profit_2=0.0,
        reason="test",
    )
    snap = _Snapshot(
        symbol="BTCUSDT", mark_price=100.0,
        candles_15m=_range(40), candles_1h=_range(60),
    )
    out, persona = apply_persona_to_signal(sig, snap)
    # entry=0 → 비정상 → 원본 보존
    assert out is sig or persona is None


# ── IMP-273: persona 강등방지 (swing/high-conviction preserve) ────────────────

def _range_snap():
    return _Snapshot(symbol="BTCUSDT", mark_price=100.0,
                     candles_15m=_range(40), candles_1h=_range(60))


def _signal_full(trade_style="scalp", score=0):
    return TradeSignal(
        symbol="BTCUSDT", side="long", entry_price=100.0,
        stop_loss=95.0, take_profit_1=105.0, take_profit_2=110.0,
        reason="t", trade_style=trade_style, analysis_score=score,
    )


def test_imp273_preserve_explicit_off_persona_still_crushes(monkeypatch):
    """preserve explicit OFF: swing/high-score 라도 persona 가 SL/TP 재산출(rollback path).
    조임금지 고정거동과 preserve 게이트를 격리하기 위해 원본 SL 을 자살스톱(99.9)으로 둠 →
    persona 가 넓히며 통과(재산출 확인)."""
    monkeypatch.setenv("CRYPTO_PERSONA_ROUTER_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_PERSONA_PRESERVE_SWING_ENABLED", "0")
    sig = TradeSignal(
        symbol="BTCUSDT", side="long", entry_price=100.0,
        stop_loss=99.9, take_profit_1=105.0, take_profit_2=110.0,
        reason="t", trade_style="swing", analysis_score=90,
    )
    routed, persona = apply_persona_to_signal(sig, _range_snap())
    assert persona is not None
    assert routed.take_profit_1 != sig.take_profit_1


def test_imp273_preserve_on_keeps_swing_geometry(monkeypatch):
    """preserve ON + trade_style==swing → 엔진 원본 geometry 유지(persona 건너뜀)."""
    monkeypatch.setenv("CRYPTO_PERSONA_ROUTER_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_PERSONA_PRESERVE_SWING_ENABLED", "1")
    sig = _signal_full(trade_style="swing", score=0)
    routed, persona = apply_persona_to_signal(sig, _range_snap())
    assert persona is None
    assert routed is sig


def test_imp273_preserve_on_high_score_scalp_preserved(monkeypatch):
    """preserve ON + analysis_score>=임계 → scalp 태그라도 보존."""
    monkeypatch.setenv("CRYPTO_PERSONA_ROUTER_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_PERSONA_PRESERVE_SWING_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_PERSONA_PRESERVE_MIN_SCORE", "75")
    sig = _signal_full(trade_style="scalp", score=80)
    routed, persona = apply_persona_to_signal(sig, _range_snap())
    assert persona is None
    assert routed is sig


def test_imp273_preserve_on_low_score_scalp_still_crushed(monkeypatch):
    """preserve ON 이라도 임계 미만 scalp 은 persona 가 정상 재산출(보존 대상 아님)."""
    monkeypatch.setenv("CRYPTO_PERSONA_ROUTER_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_PERSONA_PRESERVE_SWING_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_PERSONA_PRESERVE_MIN_SCORE", "75")
    # 저score gating 검증 — 조임금지와 격리 위해 자살스톱(99.9)으로 persona 통과 유도.
    sig = TradeSignal(
        symbol="BTCUSDT", side="long", entry_price=100.0,
        stop_loss=99.9, take_profit_1=105.0, take_profit_2=110.0,
        reason="t", trade_style="scalp", analysis_score=50,
    )
    routed, persona = apply_persona_to_signal(sig, _range_snap())
    assert persona is not None


def test_widen_only_rejects_narrowing_keeps_original(monkeypatch):
    """대표님 2026-07-08: 조임금지 고정거동 — persona 가 SL 을 좁히면 원본(넓은) geometry 유지."""
    monkeypatch.setenv("CRYPTO_PERSONA_ROUTER_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_PERSONA_PRESERVE_SWING_ENABLED", "0")  # preserve 우회 → persona 진입
    # 원본 SL 95 = 5% 넓은 스톱. range 시장 SCALP_REVERT(1.0×ATR) 은 이보다 좁게 재산출 → 거부
    sig = _signal_full(trade_style="scalp", score=50)
    routed, persona = apply_persona_to_signal(sig, _range_snap())
    assert persona is None
    assert routed is sig
    assert routed.stop_loss == sig.stop_loss  # 원본 넓은 SL 보존


def test_widen_only_allows_widening(monkeypatch):
    """조임금지 고정거동이라도 persona 가 SL 을 *넓히면* 정상 적용(조임만 거부)."""
    monkeypatch.setenv("CRYPTO_PERSONA_ROUTER_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_PERSONA_PRESERVE_SWING_ENABLED", "0")
    # 원본 SL 99.9 = 0.1% 자살스톱. persona 재산출(1.0×ATR)이 이보다 넓음 → 적용
    sig = TradeSignal(
        symbol="BTCUSDT", side="long", entry_price=100.0,
        stop_loss=99.9, take_profit_1=105.0, take_profit_2=110.0,
        reason="t", trade_style="scalp", analysis_score=50,
    )
    routed, persona = apply_persona_to_signal(sig, _range_snap())
    assert persona is not None
    assert routed.stop_loss < sig.stop_loss  # persona 가 SL 을 넓힘(진입에서 멀어짐)


def test_widen_only_overwide_orig_falls_through_to_cap(monkeypatch):
    """safety/quant REFUTE 가드: 원본 SL 이 MAX_SL_PCT(5%) 초과로 넓으면 보존하지 않고
    persona 재산출(5% cap)로 fall-through — degenerate/over-wide 원본 방어."""
    monkeypatch.setenv("CRYPTO_PERSONA_ROUTER_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_PERSONA_PRESERVE_SWING_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_PERSONA_MAX_SL_PCT", "0.05")
    # 원본 SL 90 = 10% 거리(5% cap 초과) → sane 아님 → fall-through → persona 재산출
    sig = TradeSignal(
        symbol="BTCUSDT", side="long", entry_price=100.0,
        stop_loss=90.0, take_profit_1=105.0, take_profit_2=110.0,
        reason="t", trade_style="scalp", analysis_score=50,
    )
    routed, persona = apply_persona_to_signal(sig, _range_snap())
    assert persona is not None  # over-wide 원본은 보존 안 됨
    assert routed.stop_loss > sig.stop_loss  # persona 가 5% 이내로 재산출(90→>90)


def test_imp273_preserve_respects_router_disabled(monkeypatch):
    """router OFF 면 preserve 여부 무관하게 원본 반환(상위 게이트 우선)."""
    monkeypatch.setenv("CRYPTO_PERSONA_ROUTER_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_PERSONA_PRESERVE_SWING_ENABLED", "1")
    sig = _signal_full(trade_style="swing", score=90)
    routed, persona = apply_persona_to_signal(sig, _range_snap())
    assert routed is sig
    assert persona is None
