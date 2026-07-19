"""A-D1 — StrategySpec 의견 → 시나리오 도면 builder 소비.

검증:
  1) resolve_strategy_opinion: 등록 전략 필드 추출
  2) min_rr 미달 → strategy_min_rr 블록
  3) allowed scenario_types 불일치 → strategy_scenario_type 블록
  4) manage_policy 이름 힌트 ZoneScenario 스탬프
  5) strategy_id 없음 → 무의견 no-op (기존 경로)
  6) maybe_enqueue carry 에 strategy_id 전달
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from trade.strategy.scenario.policy import (
    resolve_strategy_opinion,
    strategy_opinion_allows_scenario_type,
    strategy_opinion_min_rr_ok,
)
from trade.strategy.scenario.types import ST_BREAKOUT_RETEST_LONG, ST_MEAN_REVERSION
from trade.strategy.scenario.zone_scenario import _assemble_scenario


def test_resolve_opinion_known_strategy():
    op = resolve_strategy_opinion("A_pullback_swing")
    assert op is not None
    assert op["strategy_id"] == "A_pullback_swing"
    assert op["trade_style"] == "swing"
    assert op["min_rr"] == pytest.approx(1.3)


def test_resolve_opinion_breakout_allowed_types():
    op = resolve_strategy_opinion("B_breakout_day")
    assert op is not None
    assert op["allowed_scenario_types"] is not None
    assert "breakout_retest_long" in op["allowed_scenario_types"]


def test_resolve_opinion_missing_none():
    assert resolve_strategy_opinion("") is None
    assert resolve_strategy_opinion("no_such_strategy_xyz") is None


def test_opinion_helpers():
    op = {"min_rr": 2.0, "allowed_scenario_types": ("breakout_retest_long",)}
    assert strategy_opinion_min_rr_ok(op, 2.5) is True
    assert strategy_opinion_min_rr_ok(op, 1.0) is False
    assert strategy_opinion_min_rr_ok(None, 0.5) is True
    assert strategy_opinion_allows_scenario_type(op, ST_BREAKOUT_RETEST_LONG) is True
    assert strategy_opinion_allows_scenario_type(op, ST_MEAN_REVERSION) is False
    assert strategy_opinion_allows_scenario_type(None, ST_MEAN_REVERSION) is True


def _minimal_ssr(enter1=100.0):
    """_assemble_scenario 가 쓰는 ssr/target mock."""
    target = SimpleNamespace(lo=99.0, hi=enter1, family_density=1, role="support")
    ssr = SimpleNamespace(nearest_support=target, nearest_resistance=SimpleNamespace(lo=110.0, hi=111.0))
    return ssr, target


def test_assemble_blocks_strategy_min_rr(monkeypatch):
    monkeypatch.setattr(
        "trade.strategy.scenario.zone_scenario.resolve_strategy_opinion",
        lambda sid: {"min_rr": 2.0, "allowed_scenario_types": None,
                     "manage_tp_profile": "", "manage_trail_profile": ""},
    )
    # RR=1.5 (sl=98 tp=103) — EV 통과 가능(p_win 높음) but < strategy min_rr 2.0
    ssr, target = _minimal_ssr(100.0)
    snap = SimpleNamespace(symbol="BTCUSDT", mark_price=101.0)
    reasons = []
    out = _assemble_scenario(
        enter1=100.0, structural_sl=98.0, tp=103.0, enter2=None,
        side_l="long", ssr=ssr, target=target, atr=1.0, density=1,
        engine="TrendPullback", trade_style="swing",
        out_scenario_type=ST_MEAN_REVERSION, snapshot=snap,
        p_win=0.70, decision_id="d1",
        carry={"strategy_id": "A_pullback_swing"},
        block_reason=reasons, apply_room_gate=False, sl_mode="deep",
    )
    assert out is None
    assert "strategy_min_rr" in reasons


def test_assemble_blocks_strategy_scenario_type(monkeypatch):
    monkeypatch.setattr(
        "trade.strategy.scenario.zone_scenario.resolve_strategy_opinion",
        lambda sid: {
            "min_rr": None,
            "allowed_scenario_types": ("breakout_retest_long",),
            "manage_tp_profile": "swing_tp",
            "manage_trail_profile": "swing_trail",
        },
    )
    ssr, target = _minimal_ssr(100.0)
    snap = SimpleNamespace(symbol="BTCUSDT", mark_price=101.0)
    reasons = []
    # MR type not in allowed breakout set
    out = _assemble_scenario(
        enter1=100.0, structural_sl=97.0, tp=110.0, enter2=None,
        side_l="long", ssr=ssr, target=target, atr=1.0, density=1,
        engine="TrendPullback", trade_style="day",
        out_scenario_type=ST_MEAN_REVERSION, snapshot=snap,
        p_win=0.55, decision_id="d1",
        carry={"strategy_id": "B_breakout_day"},
        block_reason=reasons, apply_room_gate=False, sl_mode="deep",
    )
    assert out is None
    assert "strategy_scenario_type" in reasons


def test_assemble_stamps_manage_hints(monkeypatch):
    monkeypatch.setattr(
        "trade.strategy.scenario.zone_scenario.resolve_strategy_opinion",
        lambda sid: {
            "min_rr": 1.0,
            "allowed_scenario_types": None,
            "manage_tp_profile": "tp_swing",
            "manage_trail_profile": "trail_loose",
        },
    )
    # skip EV/room with generous geometry + high p_win
    ssr, target = _minimal_ssr(100.0)
    snap = SimpleNamespace(symbol="BTCUSDT", mark_price=105.0)
    reasons = []
    out = _assemble_scenario(
        enter1=100.0, structural_sl=97.0, tp=110.0, enter2=None,
        side_l="long", ssr=ssr, target=target, atr=1.0, density=1,
        engine="TrendPullback", trade_style="swing",
        out_scenario_type=ST_MEAN_REVERSION, snapshot=snap,
        p_win=0.60, decision_id="d1",
        carry={"strategy_id": "A_pullback_swing", "fire_mode": "E"},
        block_reason=reasons, apply_room_gate=False, sl_mode="deep",
    )
    assert out is not None, reasons
    assert out.manage_tp_profile == "tp_swing"
    assert out.manage_trail_profile == "trail_loose"
    assert out.strategy_min_rr == pytest.approx(1.0)
    assert out.strategy_id == "A_pullback_swing"


def test_assemble_no_strategy_id_no_opinion_gate(monkeypatch):
    called = []

    def _track(sid):
        called.append(sid)
        return None

    monkeypatch.setattr(
        "trade.strategy.scenario.zone_scenario.resolve_strategy_opinion", _track,
    )
    ssr, target = _minimal_ssr(100.0)
    snap = SimpleNamespace(symbol="BTCUSDT", mark_price=105.0)
    out = _assemble_scenario(
        enter1=100.0, structural_sl=97.0, tp=110.0, enter2=None,
        side_l="long", ssr=ssr, target=target, atr=1.0, density=1,
        engine="TrendPullback", trade_style="day",
        out_scenario_type=ST_MEAN_REVERSION, snapshot=snap,
        p_win=0.60, decision_id="d1",
        carry={},  # no strategy_id
        block_reason=[], apply_room_gate=False, sl_mode="deep",
    )
    assert out is not None
    assert called == [None] or called == [""] or (called and called[0] in (None, ""))
    assert out.manage_tp_profile == ""
    assert out.strategy_min_rr is None


def test_maybe_enqueue_forwards_strategy_id_on_ownlevel_signal(monkeypatch):
    """2026-07-16: enqueue = own-level only — strategy_id/fire_mode stamp on signal → builder."""
    import trade.strategy.scenario.pipeline as pipe

    captured = {}

    def _fake_own(signal, snapshot, **kwargs):
        captured["strategy_id"] = getattr(signal, "strategy_id", None)
        captured["fire_mode"] = getattr(signal, "fire_mode", None)
        captured["engine"] = getattr(signal, "engine_name", None)
        return None

    monkeypatch.setattr(
        "trade.strategy.scenario.zone_scenario.build_ownlevel_scenario", _fake_own,
    )
    monkeypatch.setattr(pipe, "is_scenario_entry_enabled", lambda: True)
    snap = SimpleNamespace(symbol="BTCUSDT", mark_price=100.0)
    sig = SimpleNamespace(
        strategy_id="A_pullback_swing", fire_mode="E", trade_style="swing",
        engine_name="TrendPullback", entry_price=100.0, stop_loss=98.0,
        take_profit_1=104.0, side="long",
    )
    pipe.maybe_enqueue_scenario(
        snap, "long", "TrendPullback", trade_style="swing", signal=sig,
    )
    assert captured.get("strategy_id") == "A_pullback_swing"
    assert captured.get("fire_mode") == "E"
