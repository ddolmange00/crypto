"""진입유형별 청산 프로파일(chandelier 배수·BE 트리거 차등) 검증.

핵심: 프로파일 default ON → 추세형 와이드/스캘프·역추세 타이트. explicit OFF → default 반환.
chandelier apply 가 프로파일 배수를 소비하는지 통합 확인.
"""
from __future__ import annotations

import pytest

from engine.execute.execution.base import Position, PositionSide, TradeStyle
from engine.execute.execution.exit_profile import (
    resolve_chandelier_mult, resolve_be_trigger_r, resolve_dynamic_trail_mult,
)
from engine.execute.execution import chandelier_stop as cs


def _candles_from_closes(closes):
    _C = type("C", (), {})
    out = []
    for v in closes:
        c = _C(); c.close = float(v); c.high = float(v) + 0.5; c.low = float(v) - 0.5
        out.append(c)
    return tuple(out)


def test_profile_default_on_without_env(monkeypatch):
    monkeypatch.delenv("CRYPTO_EXIT_PROFILE_ENABLED", raising=False)
    assert resolve_chandelier_mult("Scalp1m", "scalp", 3.0) == 1.75
    assert resolve_be_trigger_r("Scalp1m", "scalp", 1.0) == 0.8  # W3: 0.4→0.8R


def test_profile_off_returns_default(monkeypatch):
    monkeypatch.setenv("CRYPTO_EXIT_PROFILE_ENABLED", "0")
    assert resolve_chandelier_mult("Breakdown", "swing", 3.0) == 3.0
    assert resolve_be_trigger_r("Scalp1m", "scalp", 1.0) == 1.0


def test_trend_engine_wide_trail(monkeypatch):
    monkeypatch.setenv("CRYPTO_EXIT_PROFILE_ENABLED", "1")
    # 추세형 = 와이드(2.75) + 늦은 BE(1.0).
    assert resolve_chandelier_mult("TrendPullback", "swing", 3.0) == 2.75
    assert resolve_be_trigger_r("TrendPullback", "swing", 0.5) == 1.0


# ── A→A' ER-적응 동적 트레일 mult (대표님 2026-07-08) ──────────────────────────

def test_dynamic_trail_strong_trend_wide(monkeypatch):
    """강추세(ER=1, 단조 상승) → 와이드 mult=hi(default 3.5) + used_dynamic=True. Kaminski-Lo(러너 주행)."""
    monkeypatch.setenv("CRYPTO_EXIT_PROFILE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_DYNAMIC_TRAIL_MULT_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_DYNAMIC_TRAIL_MULT_LO", raising=False)
    monkeypatch.delenv("CRYPTO_DYNAMIC_TRAIL_MULT_HI", raising=False)
    candles = _candles_from_closes([100 + i for i in range(25)])  # 단조 → ER=1
    m, used = resolve_dynamic_trail_mult(candles, "Scalp1m", "scalp", 3.0)
    assert m == pytest.approx(3.5)
    assert used is True  # ER 경로 → 호출자가 vol skip


def test_dynamic_trail_chop_tight(monkeypatch):
    """chop(ER≈0, 진동) → 타이트 mult=lo(default 1.5). 이익 반납방지."""
    monkeypatch.setenv("CRYPTO_EXIT_PROFILE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_DYNAMIC_TRAIL_MULT_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_DYNAMIC_TRAIL_MULT_LO", raising=False)
    monkeypatch.delenv("CRYPTO_DYNAMIC_TRAIL_MULT_HI", raising=False)
    candles = _candles_from_closes([100 + (i % 2) for i in range(25)])  # 100,101,100,... → net 0
    m, used = resolve_dynamic_trail_mult(candles, "TrendPullback", "swing", 3.0)
    assert m == pytest.approx(1.5)
    assert used is True


def test_dynamic_trail_lo_hi_misconfig_no_direction_reversal(monkeypatch):
    """quant REFUTE §3-J: lo>hi 오설정(lo=4,hi=2)이어도 min/max 정렬 → 강추세(ER=1)=여전히 wide(hi=4)."""
    monkeypatch.setenv("CRYPTO_EXIT_PROFILE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_DYNAMIC_TRAIL_MULT_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_DYNAMIC_TRAIL_MULT_LO", "4.0")  # 오설정: lo>hi
    monkeypatch.setenv("CRYPTO_DYNAMIC_TRAIL_MULT_HI", "2.0")
    candles = _candles_from_closes([100 + i for i in range(25)])  # ER=1
    m, used = resolve_dynamic_trail_mult(candles, "Scalp1m", "scalp", 3.0)
    assert m == pytest.approx(4.0)  # 정렬 후 hi=4 → 강추세=wide(방향 역전 안 됨)
    assert used is True


def test_dynamic_trail_insufficient_candles_falls_back_to_dict(monkeypatch):
    """표본부족(<window+1) → engine/style dict prior fallback(폐기 아님) + used_dynamic=False(vol 적용됨)."""
    monkeypatch.setenv("CRYPTO_EXIT_PROFILE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_DYNAMIC_TRAIL_MULT_ENABLED", "1")
    candles = _candles_from_closes([100 + i for i in range(5)])  # 5 < 21
    m, used = resolve_dynamic_trail_mult(candles, "Scalp1m", "scalp", 3.0)
    assert m == 1.75  # Scalp1m dict
    assert used is False  # fallback → 호출자가 vol 적용(기존 거동)


def test_dynamic_trail_off_uses_dict(monkeypatch):
    """동적 OFF → engine dict rollback, used_dynamic=False."""
    monkeypatch.setenv("CRYPTO_EXIT_PROFILE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_DYNAMIC_TRAIL_MULT_ENABLED", "0")
    candles = _candles_from_closes([100 + i for i in range(25)])
    m, used = resolve_dynamic_trail_mult(candles, "TrendPullback", "swing", 3.0)
    assert m == 2.75  # dict
    assert used is False


def test_dynamic_trail_profile_off_returns_default(monkeypatch):
    """exit profile OFF → default(무프로파일), used_dynamic=False."""
    monkeypatch.setenv("CRYPTO_EXIT_PROFILE_ENABLED", "0")
    candles = _candles_from_closes([100 + i for i in range(25)])
    m, used = resolve_dynamic_trail_mult(candles, "TrendPullback", "swing", 3.0)
    assert m == 3.0
    assert used is False


def test_dynamic_trail_params_env_tunable_and_clamped(monkeypatch):
    """magnitude=env 튜닝(load-bearing 아님). HI=5(>천장 4) 설정도 clamp[1,4] → 4.0(D6/LLM 일관)."""
    monkeypatch.setenv("CRYPTO_EXIT_PROFILE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_DYNAMIC_TRAIL_MULT_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_DYNAMIC_TRAIL_MULT_LO", "1.5")
    monkeypatch.setenv("CRYPTO_DYNAMIC_TRAIL_MULT_HI", "5.0")  # >4 → clamp
    candles = _candles_from_closes([100 + i for i in range(25)])  # ER=1 → hi=5 → clamp 4.0
    m, used = resolve_dynamic_trail_mult(candles, "Scalp1m", "scalp", 3.0)
    assert m == pytest.approx(4.0)
    assert used is True


def test_scalp_engine_tight_trail(monkeypatch):
    monkeypatch.setenv("CRYPTO_EXIT_PROFILE_ENABLED", "1")
    # 초단타 = 타이트 trail(1.75) + BE 0.8R(W3: 승자 이익잠금·러너킬 방지).
    assert resolve_chandelier_mult("Scalp1m", "scalp", 3.0) == 1.75
    assert resolve_be_trigger_r("Scalp1m", "scalp", 1.0) == 0.8
    # 역추세/평균회귀도 W3 로 0.8R.
    assert resolve_be_trigger_r("FundingContrarian", "scalp", 1.0) == 0.8
    assert resolve_be_trigger_r("KeltnerRSI", "scalp", 1.0) == 0.8


def test_scalp_style_fallback_be_trigger(monkeypatch):
    monkeypatch.setenv("CRYPTO_EXIT_PROFILE_ENABLED", "1")
    # 미등재 scalp 엔진 → style fallback BE 0.8R(W3). trail 2.0 불변.
    assert resolve_chandelier_mult("SomeScalpEngine", "scalp", 9.9) == 2.0
    assert resolve_be_trigger_r("SomeScalpEngine", "scalp", 9.9) == 0.8


def test_swing_day_be_trigger_unchanged(monkeypatch):
    monkeypatch.setenv("CRYPTO_EXIT_PROFILE_ENABLED", "1")
    # W3 불변식: swing/day 값은 변경 안 됨.
    assert resolve_be_trigger_r("MTFConfluenceSwing", "swing", 0.5) == 1.0
    assert resolve_be_trigger_r("Day5m", "day", 0.5) == 0.8
    assert resolve_be_trigger_r("UnknownSwing", "swing", 0.5) == 1.0  # swing style fallback
    assert resolve_be_trigger_r("UnknownDay", "day", 0.5) == 0.8      # day style fallback


def test_counter_trend_tightest(monkeypatch):
    monkeypatch.setenv("CRYPTO_EXIT_PROFILE_ENABLED", "1")
    assert resolve_chandelier_mult("FundingContrarian", "scalp", 3.0) == 1.5


def test_unknown_engine_style_fallback(monkeypatch):
    monkeypatch.setenv("CRYPTO_EXIT_PROFILE_ENABLED", "1")
    # 미등재 엔진 → 스타일 fallback(swing 3.0).
    assert resolve_chandelier_mult("SomeNewEngine", "swing", 9.9) == 3.0
    # 미등재 엔진 + 미상 스타일 → default.
    assert resolve_chandelier_mult("SomeNewEngine", "weird", 9.9) == 9.9


def _pos(engine, style):
    p = Position(symbol="BTCUSDT", quantity=1.0, entry_price=100.0, leverage=1,
                 side=PositionSide.LONG, stop_loss=98.0, signal_engine=engine,
                 trade_style=style)
    p.recent_high = 110.0
    return p


def test_chandelier_uses_profile_mult_when_enabled(monkeypatch):
    monkeypatch.setenv("CRYPTO_EXIT_PROFILE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_CHANDELIER_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_TRAIL_DYNAMIC_MULT_ENABLED", raising=False)
    # Scalp1m 타이트(1.75): SL = recent_high(110) - atr(2)*1.75 = 106.5.
    p = _pos("Scalp1m", TradeStyle.SCALP)
    cs.apply_chandelier_trailing(p, mark_price=110.0, atr=2.0)
    assert abs(p.stop_loss - (110.0 - 2.0 * 1.75)) < 1e-9


def test_tp_extend_deny_counter_trend():
    from engine.execute.execution.exit_profile import is_tp_extend_denied
    # 역추세/평균회귀/초단타 = TP 연장 금지.
    assert is_tp_extend_denied("FundingContrarian") is True
    assert is_tp_extend_denied("Scalp1m") is True
    assert is_tp_extend_denied("KeltnerRSI") is True
    # 추세형 = 허용(deny 아님).
    assert is_tp_extend_denied("TrendPullback") is False
    assert is_tp_extend_denied("MTFConfluenceSwing") is False


def test_tp_extend_deny_env_override(monkeypatch):
    from engine.execute.execution.exit_profile import is_tp_extend_denied
    monkeypatch.setenv("CRYPTO_TP_EXTEND_DENY_ENGINES", "TrendPullback")
    assert is_tp_extend_denied("TrendPullback") is True
    assert is_tp_extend_denied("Scalp1m") is False  # override 시 기본 deny set 미적용


def test_be_trigger_profile_via_should_move(monkeypatch):
    # breakeven_r.should_move_to_breakeven 가 진입유형별 BE 트리거를 소비하는지(통합).
    monkeypatch.setenv("CRYPTO_EXIT_PROFILE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BREAKEVEN_R_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BREAKEVEN_R_MULTIPLE", "1.0")  # env default 1.0
    monkeypatch.delenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", raising=False)
    import engine.execute.execution.breakeven_r as ber
    # W3 scalp BE(0.8R): entry 100, sl 90(R=10). 0.5R(mark 105) 면 미발동(0.5<0.8), 0.8R(mark 108) 발동.
    p = Position(symbol="BTCUSDT", quantity=1.0, entry_price=100.0, leverage=1,
                 side=PositionSide.LONG, stop_loss=90.0, signal_engine="Scalp1m",
                 trade_style=TradeStyle.SCALP)
    assert ber.should_move_to_breakeven(p, 105.0) is False  # 0.5R < 0.8R(W3 scalp profile)
    p_arm = Position(symbol="BTCUSDT", quantity=1.0, entry_price=100.0, leverage=1,
                     side=PositionSide.LONG, stop_loss=90.0, signal_engine="Scalp1m",
                     trade_style=TradeStyle.SCALP)
    assert ber.should_move_to_breakeven(p_arm, 108.0) is True  # 0.8R ≥ 0.8R(W3 scalp profile)
    # 추세형 늦은 BE(1.0R): 같은 0.5R 면 미발동.
    p2 = Position(symbol="BTCUSDT", quantity=1.0, entry_price=100.0, leverage=1,
                  side=PositionSide.LONG, stop_loss=90.0, signal_engine="TrendPullback",
                  trade_style=TradeStyle.SWING)
    assert ber.should_move_to_breakeven(p2, 105.0) is False  # 0.5R < 1.0R(trend profile)


def test_chandelier_profile_off_uses_env_default(monkeypatch):
    monkeypatch.setenv("CRYPTO_EXIT_PROFILE_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_CHANDELIER_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_CHANDELIER_ATR_MULT", "3.0")
    monkeypatch.delenv("CRYPTO_TRAIL_DYNAMIC_MULT_ENABLED", raising=False)
    p = _pos("Scalp1m", TradeStyle.SCALP)
    cs.apply_chandelier_trailing(p, mark_price=110.0, atr=2.0)
    # 프로파일 OFF → env 3.0: SL = 110 - 2*3 = 104.
    assert abs(p.stop_loss - (110.0 - 2.0 * 3.0)) < 1e-9
