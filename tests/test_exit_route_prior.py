"""⑤-P4 exit_route_prior — archetype 출구 라우팅 관측(record-only) 단위테스트.

검증: (A) archetype 분류 정확성 (B) would_manage_route prior 값이 기존 엔진 프로필 재사용으로 정합
(C) ⭐실액션 byte-identical 불변(observe-safe — position mutate 0).
"""
from __future__ import annotations

import pytest

from trade.strategy.scenario.types import (
    ST_BREAKOUT_RETEST_LONG, ST_MEAN_REVERSION, ST_SUPPORT_BREAKDOWN_SHORT,
    ST_SWEEP_RECLAIM_LONG, ST_SWEEP_RECLAIM_SHORT, archetype_for_scenario_type,
)
from engine.execute.execution.base import Position, PositionSide, TradeStyle
from engine.manage.manage.exit_route_prior import classify_archetype, would_manage_route


def _pos(*, side=PositionSide.LONG, scenario_type="", signal_engine="",
         recent_high=110.0, recent_low=90.0, entry=100.0, sl=95.0):
    return Position(
        symbol="BTCUSDT", quantity=1.0, entry_price=entry, leverage=5, side=side,
        stop_loss=sl, initial_stop_loss=sl, take_profit_1=105.0, take_profit_2=110.0,
        trade_style=TradeStyle.SCALP, recent_high=recent_high, recent_low=recent_low,
        scenario_type=scenario_type, signal_engine=signal_engine,
    )


# ── (A) archetype 분류 ────────────────────────────────────────────────
def test_classify_breakout_retest():
    assert classify_archetype(ST_BREAKOUT_RETEST_LONG) == "breakout_retest"


def test_classify_momentum_breakdown():
    assert classify_archetype(ST_SUPPORT_BREAKDOWN_SHORT) == "momentum_breakdown"


def test_classify_sweep_both_sides():
    assert classify_archetype(ST_SWEEP_RECLAIM_LONG) == "sweep_reclaim"
    assert classify_archetype(ST_SWEEP_RECLAIM_SHORT) == "sweep_reclaim"


def test_classify_mr_empty_none_unknown():
    assert classify_archetype(ST_MEAN_REVERSION) == "mr_bounce"   # "" sentinel
    assert classify_archetype("") == "mr_bounce"
    assert classify_archetype(None) == "mr_bounce"                # 보수 폴백
    assert classify_archetype("garbage_label") == "mr_bounce"     # 미인식 폴백


def test_taxonomy_covers_all_ST():
    # 모든 ST_* 가 4 archetype 중 하나로 매핑(누락 0) — types.py SSOT 위임 검증.
    for st in (ST_MEAN_REVERSION, ST_BREAKOUT_RETEST_LONG, ST_SUPPORT_BREAKDOWN_SHORT,
               ST_SWEEP_RECLAIM_LONG, ST_SWEEP_RECLAIM_SHORT):
        assert archetype_for_scenario_type(st) in (
            "breakout_retest", "momentum_breakdown", "sweep_reclaim", "mr_bounce")


# ── (B) prior 값 정합 (기존 엔진 프로필 재사용) ────────────────────────
def test_wmr_breakout_prior(monkeypatch):
    monkeypatch.setenv("CRYPTO_EXIT_PROFILE_ENABLED", "1")
    p = _pos(scenario_type=ST_BREAKOUT_RETEST_LONG, signal_engine="")
    w = would_manage_route(position=p, atr=2.0, trend_aligned=True, fav_r=1.0, max_fav_r=1.0,
                           hold_minutes=10, native_max_hold=60, freeze=False)
    assert w["archetype"] == "breakout_retest"
    assert w["would_trail_mult"] == pytest.approx(2.75)   # TrendPullback proxy
    assert w["would_be_proof_r"] == pytest.approx(1.0)
    # 추세지속 → RUNNER 입증 시 native(60)→cap(240) 연장 산출(record-only)
    assert w["would_time_cap_min"] == 240
    assert w["would_time_extended"] is True


def test_wmr_mr_prior_no_extend(monkeypatch):
    monkeypatch.setenv("CRYPTO_EXIT_PROFILE_ENABLED", "1")
    p = _pos(scenario_type=ST_MEAN_REVERSION, signal_engine="")
    w = would_manage_route(position=p, atr=2.0, trend_aligned=True, fav_r=1.0, max_fav_r=1.0,
                           hold_minutes=10, native_max_hold=60, freeze=False)
    assert w["archetype"] == "mr_bounce"
    assert w["would_trail_mult"] == pytest.approx(1.5)    # FundingContrarian proxy
    assert w["would_be_proof_r"] == pytest.approx(0.8)    # W3(2026-07-08): mr proxy BE 0.4→0.8R
    assert w["would_time_cap_min"] == 60                  # cap 0<=native → 연장 금지(native 유지)
    assert w["would_time_extended"] is False


def test_wmr_sweep_prior(monkeypatch):
    monkeypatch.setenv("CRYPTO_EXIT_PROFILE_ENABLED", "1")
    p = _pos(scenario_type=ST_SWEEP_RECLAIM_LONG, signal_engine="")
    w = would_manage_route(position=p, atr=2.0, trend_aligned=True, fav_r=1.0, max_fav_r=1.0,
                           hold_minutes=10, native_max_hold=60, freeze=False)
    assert w["archetype"] == "sweep_reclaim"
    assert w["would_trail_mult"] == pytest.approx(2.5)    # WyckoffSpring proxy
    assert w["would_be_proof_r"] == pytest.approx(0.9)


def test_wmr_generic_uses_signal_engine(monkeypatch):
    # gen_* 는 position.signal_engine 으로 산출 → archetype proxy(would_*)와 divergence 진실성.
    monkeypatch.setenv("CRYPTO_EXIT_PROFILE_ENABLED", "1")
    p = _pos(scenario_type=ST_BREAKOUT_RETEST_LONG, signal_engine="FundingContrarian")
    w = would_manage_route(position=p, atr=2.0, trend_aligned=True, fav_r=1.0, max_fav_r=1.0,
                           hold_minutes=10, native_max_hold=60, freeze=False)
    assert w["would_trail_mult"] == pytest.approx(2.75)   # archetype=breakout
    assert w["gen_trail_mult"] == pytest.approx(1.5)      # 실라우팅=FundingContrarian
    assert w["would_trail_mult"] != w["gen_trail_mult"]   # divergence 측정 가능


def test_wmr_native_none_skips_time_mirror():
    p = _pos(scenario_type=ST_BREAKOUT_RETEST_LONG)
    w = would_manage_route(position=p, atr=2.0, trend_aligned=True, fav_r=1.0, max_fav_r=1.0,
                           hold_minutes=10, native_max_hold=None, freeze=False)
    assert w["would_time_cap_min"] is None and w["gen_time_cap_min"] is None


def test_wmr_freeze_suppresses_sl_calc():
    p = _pos(scenario_type=ST_BREAKOUT_RETEST_LONG)
    w = would_manage_route(position=p, atr=2.0, trend_aligned=True, fav_r=1.0, max_fav_r=1.0,
                           hold_minutes=10, native_max_hold=60, freeze=True)
    assert w["would_trail_sl"] is None and w["gen_trail_sl"] is None and w["would_be_sl"] is None
    assert w["freeze"] is True
    # mult/proof_r 산출은 freeze 와 무관(좌표 SL 만 freeze 정책 미러)
    assert w["would_trail_mult"] is not None


# ── (C) ⭐실액션 byte-identical 불변 (observe-safe 핵심) ───────────────
def test_no_position_mutation():
    p = _pos(scenario_type=ST_BREAKOUT_RETEST_LONG, signal_engine="TrendPullback")
    before = (p.stop_loss, p.be_moved_by_r, p.recent_high, p.recent_low,
              p.max_favorable_r, p.take_profit_1, p.take_profit_2, p.trade_style)
    would_manage_route(position=p, atr=2.0, trend_aligned=True, fav_r=1.0, max_fav_r=1.0,
                       hold_minutes=10, native_max_hold=60, freeze=False)
    after = (p.stop_loss, p.be_moved_by_r, p.recent_high, p.recent_low,
             p.max_favorable_r, p.take_profit_1, p.take_profit_2, p.trade_style)
    assert before == after   # would_manage_route 는 순수 산출 — position 1바이트도 미변경


def test_short_side_classify_and_no_mutation():
    p = _pos(side=PositionSide.SHORT, scenario_type=ST_SUPPORT_BREAKDOWN_SHORT,
             signal_engine="Breakdown", recent_high=110.0, recent_low=90.0)
    sl_before = p.stop_loss
    w = would_manage_route(position=p, atr=2.0, trend_aligned=True, fav_r=1.0, max_fav_r=1.0,
                           hold_minutes=10, native_max_hold=60, freeze=False)
    assert w["archetype"] == "momentum_breakdown"
    assert p.stop_loss == sl_before


# ── (D) ⑤-P3: CVD flow 컨텍스트 (annotation, 보유 반대 flow=역행) ──────────────
def _wmr_cvd(side, cvd_div):
    p = _pos(side=side, scenario_type=ST_BREAKOUT_RETEST_LONG, signal_engine="TrendPullback")
    return would_manage_route(position=p, atr=2.0, trend_aligned=True, fav_r=1.0, max_fav_r=1.0,
                              hold_minutes=10, native_max_hold=60, freeze=False,
                              cvd_div=cvd_div, cvd_z=2.0)


def test_cvd_opposes_long_when_div_negative():
    # long + div<0(spot 분산=bearish flow) → 보유논리 역행
    w = _wmr_cvd(PositionSide.LONG, -0.5)
    assert w["cvd_opposes_position"] is True and w["cvd_div"] == -0.5 and w["cvd_z"] == 2.0


def test_cvd_not_opposes_long_when_div_positive():
    w = _wmr_cvd(PositionSide.LONG, 0.5)
    assert w["cvd_opposes_position"] is False


def test_cvd_opposes_short_when_div_positive():
    # short + div>0(spot 흡수=bullish flow) → 보유논리 역행
    w = _wmr_cvd(PositionSide.SHORT, 0.5)
    assert w["cvd_opposes_position"] is True


def test_cvd_none_yields_none_opposes():
    p = _pos(scenario_type=ST_BREAKOUT_RETEST_LONG, signal_engine="TrendPullback")
    w = would_manage_route(position=p, atr=2.0, trend_aligned=True, fav_r=1.0, max_fav_r=1.0,
                           hold_minutes=10, native_max_hold=60, freeze=False)  # cvd 미전달
    assert w["cvd_opposes_position"] is None and w["cvd_div"] is None
    # NaN cvd_div → None(미관측 폴백)
    w2 = _wmr_cvd(PositionSide.LONG, float("nan"))
    assert w2["cvd_opposes_position"] is None
