"""Phase C A-C2 — breakout retest 경로 심화 + raw default OFF pin.

검증:
  1) CRYPTO_ARCHETYPE_BREAKOUT_ENABLED 기본 OFF (raw −EV)
  2) breakout_retest_long → confirm_mode=retest_reclaim · confirm_level=enter1
  3) candles 없으면 전진 없음 (확증 전 체결 금지)
  4) retest_reclaim candle → ENTER_1
  5) path OFF 롤백 → zone_touch
  6) dashboard plan 에 queue_state_ko / confirm_mode
"""
from __future__ import annotations

from types import SimpleNamespace

import trade.strategy.scenario.queue as q
from trade.strategy.scenario.confirm import (
    CONFIRM_RETEST_RECLAIM,
    CONFIRM_ZONE_TOUCH,
    breakout_retest_path_enabled,
    needs_candle_confirm,
    resolve_confirm_mode,
)
from trade.strategy.scenario.types import (
    ENTER_1,
    ST_BREAKOUT_RETEST_LONG,
    ST_MEAN_REVERSION,
    ST_SUPPORT_BREAKDOWN_SHORT,
    WATCH,
)
from trade.strategy.scenario.zone_scenario import (
    _apply_breakout_retest_confirm,
    is_raw_breakout_default_off,
)
from trade.strategy.scenario.types import ZoneScenario


def _c(low, high, close):
    return SimpleNamespace(low=float(low), high=float(high), close=float(close))


def test_breakout_archetype_default_on_paper_learning(monkeypatch):
    # 2026-07-15: default ON — 페이퍼(실거래 차단)에서 2-leg 돌파(leg1+leg2 지지선 retest)를 실제로
    # 돌려 실 사이징·관리 붙은 거동 학습(대표님 판정: 불완전 오프라인으로 죽이지 말 것). 미설정 → 활성.
    monkeypatch.delenv("CRYPTO_ARCHETYPE_BREAKOUT_ENABLED", raising=False)
    assert is_raw_breakout_default_off() is False
    # 명시 0 → OFF(롤백)
    monkeypatch.setenv("CRYPTO_ARCHETYPE_BREAKOUT_ENABLED", "0")
    assert is_raw_breakout_default_off() is True


def test_breakout_retest_path_default_on(monkeypatch):
    monkeypatch.delenv("CRYPTO_BREAKOUT_RETEST_PATH_ENABLED", raising=False)
    assert breakout_retest_path_enabled() is True


def test_apply_retest_confirm_on_level_types(monkeypatch):
    monkeypatch.setenv("CRYPTO_BREAKOUT_RETEST_PATH_ENABLED", "1")
    scn = ZoneScenario(
        symbol="BTCUSDT", side="long", engine="DonchianVolumeBreakout",
        enqueue_ts="", target_lo=99.0, target_hi=100.0, atr=1.0,
        enter1=100.0, structural_sl=98.0, tp=105.0,
        scenario_type=ST_BREAKOUT_RETEST_LONG, trade_style="day",
        confirm_mode=CONFIRM_ZONE_TOUCH,  # 빌더 중간값 — apply 가 덮음
    )
    out = _apply_breakout_retest_confirm(scn, ST_BREAKOUT_RETEST_LONG)
    assert out is not None
    assert out.confirm_mode == CONFIRM_RETEST_RECLAIM
    assert out.confirm_level == 100.0
    assert out.leg_policy == "scale_in"
    assert out.enter2 is not None
    assert out.structural_sl < out.enter2 < out.enter1
    assert resolve_confirm_mode(out.as_dict()) == CONFIRM_RETEST_RECLAIM
    assert needs_candle_confirm(out.as_dict()) is True


def test_apply_skips_mr(monkeypatch):
    monkeypatch.setenv("CRYPTO_BREAKOUT_RETEST_PATH_ENABLED", "1")
    scn = ZoneScenario(
        symbol="BTCUSDT", side="long", engine="TrendPullback",
        enqueue_ts="", target_lo=99.0, target_hi=100.0, atr=1.0,
        enter1=100.0, structural_sl=98.0, tp=105.0,
        scenario_type=ST_MEAN_REVERSION, trade_style="day",
    )
    out = _apply_breakout_retest_confirm(scn, ST_MEAN_REVERSION)
    assert out.confirm_mode != CONFIRM_RETEST_RECLAIM or out.confirm_mode == ""
    assert resolve_confirm_mode(out.as_dict()) == CONFIRM_ZONE_TOUCH


def test_path_off_rollback(monkeypatch):
    monkeypatch.setenv("CRYPTO_BREAKOUT_RETEST_PATH_ENABLED", "0")
    scn = ZoneScenario(
        symbol="BTCUSDT", side="long", engine="DonchianVolumeBreakout",
        enqueue_ts="", target_lo=99.0, target_hi=100.0, atr=1.0,
        enter1=100.0, structural_sl=98.0, tp=105.0,
        scenario_type=ST_BREAKOUT_RETEST_LONG, trade_style="day",
    )
    out = _apply_breakout_retest_confirm(scn, ST_BREAKOUT_RETEST_LONG)
    # apply no-op; type-only resolve falls to zone_touch when path off
    assert resolve_confirm_mode({
        "scenario_type": ST_BREAKOUT_RETEST_LONG,
        "confirm_mode": "",
    }) == CONFIRM_ZONE_TOUCH


def test_level_retest_no_fire_without_candles():
    rec = {
        "scenario_type": ST_BREAKOUT_RETEST_LONG,
        "confirm_mode": CONFIRM_RETEST_RECLAIM,
        "side": "long", "state": WATCH,
        "structural_sl": 98.0, "enter1": 100.0, "confirm_level": 100.0,
        "ttl_min": 60.0, "trade_style": "day",
        "target_lo": 99.0, "target_hi": 100.0, "atr": 1.0,
    }
    # candles 없음 → ENTER_1 금지. 근접이면 APPROACH_CONFIRM 만 (확증 대기, 무장 아님)
    ns, ab = q._next_state(rec, mark=100.0, elapsed_min=5.0, state_elapsed_min=5.0, candles=None)
    assert ns != ENTER_1 and ab is None
    assert ns in (WATCH, "APPROACH_CONFIRM")


def test_level_retest_fires_on_candle_reclaim():
    rec = {
        "scenario_type": ST_BREAKOUT_RETEST_LONG,
        "confirm_mode": CONFIRM_RETEST_RECLAIM,
        "side": "long", "state": WATCH,
        "structural_sl": 98.0, "enter1": 100.0, "confirm_level": 100.0,
        "ttl_min": 60.0, "trade_style": "day", "atr": 0.0,
    }
    candles = [_c(101, 103, 102), _c(99.5, 101, 100.5)]  # retest+reclaim
    ns, ab = q._next_state(rec, mark=101.0, elapsed_min=5.0, state_elapsed_min=5.0, candles=candles)
    assert ns == ENTER_1 and ab is None


def test_breakdown_short_resolve(monkeypatch):
    monkeypatch.setenv("CRYPTO_BREAKOUT_RETEST_PATH_ENABLED", "1")
    assert resolve_confirm_mode({
        "scenario_type": ST_SUPPORT_BREAKDOWN_SHORT,
    }) == CONFIRM_RETEST_RECLAIM


def test_plan_brief_shows_queue_state_and_confirm():
    from trade.infra.ops.crypto_dashboard_state import _build_scenario_plan, _format_plan_brief

    row = {
        "symbol": "BTCUSDT", "side": "long", "engine": "DonchianVolumeBreakout",
        "enter1": 100.0, "sl": 98.0, "tp1": 105.0, "leg_policy": "single",
        "scenario_type": ST_BREAKOUT_RETEST_LONG, "route_type": ST_BREAKOUT_RETEST_LONG,
        "queue_state": "APPROACH_CONFIRM",
        "confirm_mode": CONFIRM_RETEST_RECLAIM,
        "confirm_level": 100.0,
        "trade_style": "day",
    }
    plan = _build_scenario_plan(row)
    assert plan["has_plan"] is True
    assert plan["queue_state"] == "APPROACH_CONFIRM"
    assert plan["queue_state_ko"] == "확증 대기(근접)"
    assert plan["confirm_wait"] is True
    assert plan["confirm_mode"] == CONFIRM_RETEST_RECLAIM
    brief = _format_plan_brief({**row, "plan": plan})
    assert "확증 대기" in brief or "APPROACH_CONFIRM" in brief
    assert "retest_reclaim" in brief
