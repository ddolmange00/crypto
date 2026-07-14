"""Gap1 (2026-05-30) — scalp→swing 승격에 추세전환 확인 게이트 검증.

주인님 시그니처 전략: 역추세 스캘프 진입(하락에 롱/상승에 숏)이 타점 좋아서
지켜보니 추세가 내 편으로 *전환*되면 스윙 승격. 기존 코드는 수익률만 봤음 →
추세 일치 조건 추가. default OFF(기존 수익률-only 동작 보존).
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from trade.observe.analysis.technical import ema, trend_direction_from_candles
from trade.execute.base import PositionSide, TradeStyle
from trade.manage.style_manager import (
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


# ── §8 결정20 (2026-07-14): conviction 추가 게이트 (subtractive, winner-timing) ──

def test_conviction_none_backward_compat(monkeypatch):
    """conviction 미제공(None) → 기존 게이트만(하위호환) — trend favorable 면 승격."""
    monkeypatch.setenv("CRYPTO_PROMOTION_REQUIRE_TREND_FLIP", "1")
    sm = StyleManager(_settings())
    pos = _pos("long", entry=100.0)
    assert sm.check_promotion(pos, 102.0, trend="bullish", conviction=None) is True


def test_conviction_positive_allows_promotion(monkeypatch):
    """conviction ≥ θ(0.0=thesis alive) + trend favorable → 승격."""
    monkeypatch.delenv("CRYPTO_MANAGE_PROMOTION_THETA", raising=False)
    monkeypatch.setenv("CRYPTO_PROMOTION_REQUIRE_TREND_FLIP", "1")
    sm = StyleManager(_settings())
    pos = _pos("long", entry=100.0)
    assert sm.check_promotion(pos, 102.0, trend="bullish", conviction=0.3) is True
    assert sm.check_promotion(pos, 102.0, trend="bullish", conviction=0.0) is True  # 경계=허용


def test_conviction_negative_blocks_despite_favored_trend(monkeypatch):
    """⭐ 핵심: conviction < θ(추세 사멸) 면 lagging trend 라벨이 favored 여도 승격 차단(winner-timing)."""
    monkeypatch.delenv("CRYPTO_MANAGE_PROMOTION_THETA", raising=False)
    monkeypatch.setenv("CRYPTO_PROMOTION_REQUIRE_TREND_FLIP", "1")
    sm = StyleManager(_settings())
    pos = _pos("long", entry=100.0)
    # trend="bullish"(favored)라 기존 게이트는 통과하나 conviction 음수 → 추가 게이트가 차단
    assert sm.check_promotion(pos, 102.0, trend="bullish", conviction=-0.2) is False


def test_conviction_nonfinite_skips_gate(monkeypatch):
    """conviction NaN/inf → 게이트 무효(하위호환, 기존 게이트만)."""
    monkeypatch.setenv("CRYPTO_PROMOTION_REQUIRE_TREND_FLIP", "1")
    sm = StyleManager(_settings())
    pos = _pos("long", entry=100.0)
    for bad in (float("nan"), float("inf"), float("-inf")):
        assert sm.check_promotion(pos, 102.0, trend="bullish", conviction=bad) is True


def test_conviction_subtractive_never_loosens(monkeypatch):
    """subtractive 불변식: conviction 게이트는 승격을 *완화* 안 함 — trend 미충족이면 conviction 높아도 차단."""
    monkeypatch.setenv("CRYPTO_PROMOTION_REQUIRE_TREND_FLIP", "1")
    sm = StyleManager(_settings())
    pos = _pos("long", entry=100.0)
    # 롱인데 trend bearish(미충족) → conviction 아무리 높아도 trend-flip 게이트가 먼저 차단
    assert sm.check_promotion(pos, 102.0, trend="bearish", conviction=0.9) is False


def test_conviction_theta_env_tunable(monkeypatch):
    """θ 는 env 로 섀도우 튜닝 가능(default 0.0). θ=0.5 로 올리면 conviction 0.3 미달 → 차단(더 보수적)."""
    from trade.manage.manage_conviction import manage_promotion_conviction_theta
    monkeypatch.delenv("CRYPTO_MANAGE_PROMOTION_THETA", raising=False)
    assert manage_promotion_conviction_theta() == 0.0
    monkeypatch.setenv("CRYPTO_MANAGE_PROMOTION_THETA", "0.5")   # 섀도우 튜닝
    monkeypatch.setenv("CRYPTO_PROMOTION_REQUIRE_TREND_FLIP", "1")
    sm = StyleManager(_settings())
    pos = _pos("long", entry=100.0)
    assert sm.check_promotion(pos, 102.0, trend="bullish", conviction=0.3) is False  # θ=0.5 미달
    assert sm.check_promotion(pos, 102.0, trend="bullish", conviction=0.6) is True
