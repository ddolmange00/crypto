"""Gap1 (2026-05-30) — scalp→swing 승격에 추세전환 확인 게이트 검증.

주인님 시그니처 전략: 역추세 스캘프 진입(하락에 롱/상승에 숏)이 타점 좋아서
지켜보니 추세가 내 편으로 *전환*되면 스윙 승격. 기존 코드는 수익률만 봤음 →
추세 일치 조건 추가. default OFF(기존 수익률-only 동작 보존).
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.observe.analysis.technical import ema, trend_direction_from_candles
from engine.execute.execution.base import PositionSide, TradeStyle
from engine.execute.execution.style_manager import (
    StyleManager,
    require_trend_flip_for_promotion,
)


@pytest.fixture(autouse=True)
def _isolate_trend_gate(monkeypatch):
    """본 파일은 추세전환 게이트(Gap1) 전용 검증. IMP-374 최소-R floor 게이트
    (default ON)는 별도(test_style_manager) 책임이라 끄고 격리한다(추세 게이트만 평가).
    """
    monkeypatch.setenv("CRYPTO_PROMOTION_SECURE_FLOOR_ENABLED", "0")


# ── 추세 방향 헬퍼 ────────────────────────────────────────────────────────

def _candles(closes):
    return [SimpleNamespace(open=c, high=c, low=c, close=c, volume=1.0) for c in closes]


def test_trend_bullish_when_fast_above_slow():
    # 꾸준 상승 → EMA20 > EMA50
    closes = [100 + i for i in range(60)]
    assert trend_direction_from_candles(_candles(closes)) == "bullish"


def test_trend_bearish_when_fast_below_slow():
    closes = [200 - i for i in range(60)]
    assert trend_direction_from_candles(_candles(closes)) == "bearish"


def test_trend_none_when_insufficient_data():
    closes = [100 + i for i in range(30)]  # < slow(50)
    assert trend_direction_from_candles(_candles(closes)) is None


# ── 승격 게이트 ───────────────────────────────────────────────────────────

def _pos(side="long", entry=100.0, sl=99.0, profit_mark=None):
    return SimpleNamespace(
        trade_style=TradeStyle.SCALP,
        tp1_hit=False,
        side=PositionSide.LONG if side == "long" else PositionSide.SHORT,
        entry_price=entry,
        stop_loss=sl,
        symbol="BTCUSDT",
    )


def _settings(min_pct=1.5):
    return SimpleNamespace(scalp_to_swing_min_profit_pct=min_pct)


def test_flag_on_by_default(monkeypatch):
    monkeypatch.delenv("CRYPTO_PROMOTION_REQUIRE_TREND_FLIP", raising=False)
    assert require_trend_flip_for_promotion() is True


def test_flag_off_promotes_on_profit_only(monkeypatch):
    """Explicit OFF rollback → 추세 무관, 수익률만으로 승격."""
    monkeypatch.setenv("CRYPTO_PROMOTION_REQUIRE_TREND_FLIP", "0")
    sm = StyleManager(_settings())
    pos = _pos("long", entry=100.0)
    # +2% 수익 (mark 102), trend 미주입(None) 이어도 승격
    assert sm.check_promotion(pos, 102.0, trend=None) is True


def test_flag_on_blocks_when_trend_not_favored(monkeypatch):
    """ON + 롱인데 추세 bearish → 승격 보류 (역추세 미전환)."""
    monkeypatch.setenv("CRYPTO_PROMOTION_REQUIRE_TREND_FLIP", "1")
    sm = StyleManager(_settings())
    pos = _pos("long", entry=100.0)
    assert sm.check_promotion(pos, 102.0, trend="bearish") is False


def test_flag_on_promotes_when_trend_flips_favorable(monkeypatch):
    """ON + 롱 + 추세 bullish 전환 → 승격 (시그니처 동작)."""
    monkeypatch.setenv("CRYPTO_PROMOTION_REQUIRE_TREND_FLIP", "1")
    sm = StyleManager(_settings())
    pos = _pos("long", entry=100.0)
    assert sm.check_promotion(pos, 102.0, trend="bullish") is True


def test_flag_on_blocks_when_trend_unknown(monkeypatch):
    """ON + trend None(미확인) → 승격 보류 (확인될 때까지)."""
    monkeypatch.setenv("CRYPTO_PROMOTION_REQUIRE_TREND_FLIP", "1")
    sm = StyleManager(_settings())
    pos = _pos("long", entry=100.0)
    assert sm.check_promotion(pos, 102.0, trend=None) is False


def test_flag_on_short_promotes_on_bearish(monkeypatch):
    """ON + 숏 + 추세 bearish → 승격."""
    monkeypatch.setenv("CRYPTO_PROMOTION_REQUIRE_TREND_FLIP", "1")
    sm = StyleManager(_settings())
    pos = _pos("short", entry=100.0)
    # 숏 +2% = mark 98
    assert sm.check_promotion(pos, 98.0, trend="bearish") is True
    assert sm.check_promotion(pos, 98.0, trend="bullish") is False


def test_profit_threshold_still_required_when_flag_on(monkeypatch):
    """ON 이어도 수익률 미달이면 추세 일치해도 승격 X."""
    monkeypatch.setenv("CRYPTO_PROMOTION_REQUIRE_TREND_FLIP", "1")
    sm = StyleManager(_settings(min_pct=1.5))
    pos = _pos("long", entry=100.0)
    # +0.5% 만 (mark 100.5) → 임계 1.5% 미달
    assert sm.check_promotion(pos, 100.5, trend="bullish") is False
