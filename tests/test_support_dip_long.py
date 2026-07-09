"""AB-0023 / IMP-375 — Support dip-buy 롱 엔진 단위 테스트 (G-DIPBUY)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from engine.observe.analysis.key_levels import KeyLevel
from engine.observe.scanner.market_data import Candle, MarketSnapshot
from engine.decide.signal.support_dip_long_signal import (
    SupportDipLongEngine,
    _nearest_strong_support,
    is_enabled,
)

_NOW = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
_PATCH = "engine.decide.signal.support_dip_long_signal.analyze_snapshot"


def _mock_analysis(block_long=False, score=50, sltp_mult=1.0, safety_block=False):
    vol = MagicMock()
    vol.sltp_multiplier = sltp_mult
    vol.block_entry = safety_block
    ev = MagicMock()
    ev.block_entry = safety_block
    mb = MagicMock()
    mb.posture = "stand_down" if safety_block else "neutral"
    a = MagicMock()
    a.verdict = "NEUTRAL"
    a.score = score
    a.reasons = ()
    a.volatility = vol
    a.event_risk = ev
    a.market_bias = mb
    a.block_long = block_long
    a.block_short = False
    return a


def _c15(*, hammer=True, oversold=True):
    """하락 후 마지막 해머. oversold=False 면 상승(RSI 높음)."""
    if oversold:
        closes = [108 - (108 - 100.5) * i / 58 for i in range(59)]
    else:
        closes = [100 + (110 - 100) * i / 58 for i in range(59)]  # 상승 → RSI 높음
    out = []
    for i, px in enumerate(closes):
        o = closes[i - 1] if i > 0 else px
        out.append(Candle(_NOW - timedelta(minutes=15 * (70 - i)),
                          o, max(o, px) + 0.05, min(o, px) - 0.05, px, 1000.0))
    last_close = 100.3 if oversold else 110.0
    if hammer:
        # 해머: 긴 아래꼬리 + 작은 몸통 + 위꼬리 미미
        out.append(Candle(_NOW, last_close + 0.2, last_close + 0.25,
                          last_close - 1.3, last_close, 1000.0))
    else:
        # 평범한 봉(반전캔들 아님) — close 는 지지 근접 유지(반전캔들 유무만 격리, 지지 뚫림 방지)
        out.append(Candle(_NOW, last_close, last_close + 0.6,
                          last_close - 0.6, last_close, 1000.0))
    return out


def _c1h(*, bearish=True):
    if bearish:
        closes = [120 - (120 - 100) * i / 59 for i in range(60)]
    else:
        closes = [100 + (120 - 100) * i / 59 for i in range(60)]
    return [
        Candle(_NOW - timedelta(hours=60 - i),
               closes[i - 1] if i > 0 else px, px + 0.5, px - 0.5, px, 1000.0)
        for i, px in enumerate(closes)
    ]


def _c1d(*, pdl=100.0):
    closes = [130, 125, 120, 115, 110, 105, 103, 101]
    out = []
    for i, px in enumerate(closes):
        lo = pdl if i == len(closes) - 2 else px - 3
        out.append(Candle(_NOW - timedelta(days=8 - i), px + 1, px + 2, lo, px, 1000.0))
    return out


def _snapshot(c15=None, c1h=None, c1d=None):
    c15 = c15 if c15 is not None else _c15()
    c1h = c1h if c1h is not None else _c1h()
    c1d = c1d if c1d is not None else _c1d()
    return MarketSnapshot(
        symbol="BTCUSDT", mark_price=c15[-1].close, funding_rate=0.0001,
        candles_15m=c15, candles_1h=c1h, candles_4h=(), candles_1d=c1d,
    )


def _run(snap, block_long=False, safety_block=False):
    with patch(_PATCH, return_value=_mock_analysis(block_long=block_long, safety_block=safety_block)):
        return SupportDipLongEngine().evaluate(snap)


def test_is_disabled_by_default():
    assert is_enabled() is False


def test_fires_on_support_dip():
    sig = _run(_snapshot())
    assert sig is not None
    assert sig.side == "long"
    assert sig.engine_name == "SupportDipLong"
    assert sig.trade_style == "scalp"
    # 논리 검증: long SL<entry, TP1>entry
    assert sig.stop_loss < sig.entry_price
    assert sig.take_profit_1 > sig.entry_price
    assert sig.take_profit_2 >= sig.take_profit_1


def test_no_fire_when_uptrend():
    assert _run(_snapshot(c1h=_c1h(bearish=False))) is None


def test_no_fire_when_not_oversold():
    assert _run(_snapshot(c15=_c15(oversold=False))) is None


def test_fires_without_reversal_candle_by_default():
    """⭐2026-07-10 대표님: 반전캔들 필수→선택. 지지선 '닿음'만으로 첫 진입(반전 불요, 기본 완화)."""
    sig = _run(_snapshot(c15=_c15(hammer=False)))
    assert sig is not None and sig.side == "long"


def test_no_fire_without_reversal_candle_when_required(monkeypatch):
    """반전캔들 필수는 opt-in — CRYPTO_SUPPORT_DIP_REQUIRE_REVERSAL=1 이면 기존 거동(롤백)."""
    monkeypatch.setenv("CRYPTO_SUPPORT_DIP_REQUIRE_REVERSAL", "1")
    assert _run(_snapshot(c15=_c15(hammer=False))) is None


def test_reversal_candle_grants_quality_bonus():
    """반전캔들 확정 시 analysis_score 가점('닿고 반등' 우대) — 단순 닿음보다 높은 점수."""
    sig_with = _run(_snapshot(c15=_c15(hammer=True)))
    sig_without = _run(_snapshot(c15=_c15(hammer=False)))
    assert sig_with is not None and sig_without is not None
    assert sig_with.analysis_score > sig_without.analysis_score


def test_no_fire_without_strong_support():
    # PDL 을 현재가에서 멀리(10%↑) → 근접 지지선 없음
    assert _run(_snapshot(c1d=_c1d(pdl=85.0))) is None


def test_block_long_bypassed_by_default(monkeypatch):
    # 버그수정(2026-06-08): bypass default ON → 하락추세 block_long 이어도 자체 4중 confluence 로 발화
    # (이 엔진의 목적=하락추세 지지반등 dip-buy. block_long self-abort 가 그 목적을 무력화하던 버그).
    monkeypatch.delenv("CRYPTO_SUPPORT_DIP_BYPASS_BEAR_BLOCK", raising=False)
    sig = _run(_snapshot(), block_long=True)
    assert sig is not None and sig.side == "long"


def test_block_long_honored_when_bypass_off(monkeypatch):
    # 롤백 경로: bypass OFF → 기존 동작(block_long 이면 self-abort).
    monkeypatch.setenv("CRYPTO_SUPPORT_DIP_BYPASS_BEAR_BLOCK", "0")
    assert _run(_snapshot(), block_long=True) is None


def test_safety_hard_block_preserved_even_with_bypass(monkeypatch):
    # Codex S1: bypass ON 이어도 비방향 안전블록(event_risk/volatility/stand_down)은 *유지* → self-abort.
    monkeypatch.delenv("CRYPTO_SUPPORT_DIP_BYPASS_BEAR_BLOCK", raising=False)
    assert _run(_snapshot(), block_long=True, safety_block=True) is None


def test_no_fire_insufficient_candles():
    snap = _snapshot(c15=_c15()[:30])  # 60 미만
    assert _run(snap) is None


# ── Codex S2 수정 회귀 가드 ────────────────────────────────────────────────────

def _report(levels):
    r = MagicMock()
    r.levels = tuple(levels)
    return r


def test_support_rejects_broken_support_above_price():
    """Codex S2-1: 지지선이 현재가 위(이탈) → 제외."""
    above = KeyLevel(101.0, "pdl", "1d", 4)
    assert _nearest_strong_support(_report([above]), 100.3, 0.005) is None


def test_support_accepts_level_at_or_below_price():
    below = KeyLevel(100.0, "pdl", "1d", 4)
    assert _nearest_strong_support(_report([below]), 100.3, 0.005) is below


def test_support_rejects_weak_strength():
    """강도 2(intraday swing)는 '주요 지지선' 아님 → 제외."""
    swing = KeyLevel(100.0, "swing_low", "intraday", 2)
    assert _nearest_strong_support(_report([swing]), 100.3, 0.005) is None


def test_doji_only_reversal_fires_by_default_blocks_when_required(monkeypatch):
    """⭐2026-07-10: 반전캔들 필수→선택. 도지(방향성 없는 반전)여도 기본은 지지 '닿음'으로 발화.

    Codex S2-2(도지-only 차단) 거동은 CRYPTO_SUPPORT_DIP_REQUIRE_REVERSAL=1 opt-in 으로 보존."""
    c15 = _c15()
    # 마지막 봉을 도지로 교체(작은 몸통, 대칭 꼬리 — 해머/핀바 아님)
    px = c15[-1].close
    c15[-1] = Candle(c15[-1].timestamp, px, px + 1.5, px - 1.5, px + 0.02, 1000.0)
    assert _run(_snapshot(c15=c15)) is not None            # 기본 완화: 닿음 발화
    monkeypatch.setenv("CRYPTO_SUPPORT_DIP_REQUIRE_REVERSAL", "1")
    assert _run(_snapshot(c15=c15)) is None                # 필수 시: 방향성 반전 아니면 차단


# ── S2-(c) 반창고 수술: capitulation guard 2-state (bottoming 끝물 롱 재활성) ──────────────
import dataclasses as _dc
from engine.observe.regime.trend_phase import (
    TrendPhaseState as _TPS,
    PHASE_BOTTOMING as _BOTTOM,
    PHASE_MARKDOWN_MID as _MDMID,
)

_CAPIT = "engine.execute.execution.support_resistance_gate.detect_capitulation_breakdown"


def _with_phase(snap, phase):
    return _dc.replace(snap, trend_phase=_TPS(phase=phase, phase_bias=0.0, confidence=0.6))


def test_capit_blocks_when_not_bottoming(monkeypatch):
    """capitulation 진행중 + bottoming 아님 → 차단(falling-knife 유지)."""
    monkeypatch.setenv("CRYPTO_SUPPORT_DIP_CAPIT_GUARD", "1")
    with patch(_CAPIT, return_value=True):
        assert _run(_with_phase(_snapshot(), _MDMID)) is None


def test_capit_reactivates_at_bottoming(monkeypatch):
    """capitulation 이어도 TrendPhase=bottoming(확정 bullish CHoCH) → 재활성(끝물 롱 발화)."""
    monkeypatch.setenv("CRYPTO_SUPPORT_DIP_CAPIT_GUARD", "1")
    monkeypatch.setenv("CRYPTO_SUPPORT_DIP_BOTTOMING_REACTIVATE", "1")
    with patch(_CAPIT, return_value=True):
        sig = _run(_with_phase(_snapshot(), _BOTTOM))
    assert sig is not None and sig.side == "long"


def test_capit_reactivation_rollback_off(monkeypatch):
    """rollback: 재활성 OFF → bottoming 이어도 기존 차단-only 거동."""
    monkeypatch.setenv("CRYPTO_SUPPORT_DIP_CAPIT_GUARD", "1")
    monkeypatch.setenv("CRYPTO_SUPPORT_DIP_BOTTOMING_REACTIVATE", "0")
    with patch(_CAPIT, return_value=True):
        assert _run(_with_phase(_snapshot(), _BOTTOM)) is None


def test_capit_no_phase_blocks(monkeypatch):
    """trend_phase 미산출(None) + capitulation → 차단(보수, 기존 거동)."""
    monkeypatch.setenv("CRYPTO_SUPPORT_DIP_CAPIT_GUARD", "1")
    with patch(_CAPIT, return_value=True):
        assert _run(_snapshot()) is None
