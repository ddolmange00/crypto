"""A-E1 — 시나리오 도면·manage 힌트 → Position 상속·manage 소비.

검증:
  1) inherit_from_queue_rec 필드 정합
  2) fire → TradeSignal 에 상속 메타
  3) paper broker 첫 진입 복사 + persist round-trip
  4) exit_route_prior 가 exit_archetype·manage 힌트 표면화
  5) resolve_exit_archetype 스탬프 우선
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from config.settings import Settings
from trade.execute.base import OrderRequest, OrderSide, Position, PositionSide
from trade.execute.paper_broker import PaperBroker
from trade.manage.exit_route_prior import would_manage_route
from trade.manage.scenario_inherit import (
    inherit_from_queue_rec,
    resolve_exit_archetype,
)
from trade.strategy.scenario.fire import build_scenario_signal
from trade.strategy.scenario.types import ST_BREAKOUT_RETEST_LONG, ARCH_BREAKOUT_RETEST


def test_inherit_from_queue_rec_fields():
    rec = {
        "engine": "DonchianVolumeBreakout",
        "tp": 110.0,
        "structural_sl": 95.0,
        "density": 2,
        "scenario_type": ST_BREAKOUT_RETEST_LONG,
        "exit_archetype": ARCH_BREAKOUT_RETEST,
        "observe_family": "level_retest",
        "leg_policy": "single",
        "entry_mode": "limit",
        "manage_tp_profile": "tp_swing",
        "manage_trail_profile": "trail_loose",
        "confirm_mode": "retest_reclaim",
    }
    inh = inherit_from_queue_rec(rec)
    assert inh.structural_exit_target == 110.0
    assert inh.structural_invalidation == 95.0
    assert inh.scenario_type == ST_BREAKOUT_RETEST_LONG
    assert inh.exit_archetype == ARCH_BREAKOUT_RETEST
    assert inh.leg_policy == "single"
    assert inh.manage_tp_profile == "tp_swing"
    assert inh.confirm_mode == "retest_reclaim"
    assert "Donchian" in inh.scenario_basis


def test_build_scenario_signal_carries_inherit():
    rec = {
        "side": "long",
        "symbol": "BTCUSDT",
        "engine": "TrendPullback",
        "enter1": 100.0,
        "structural_sl": 97.0,
        "tp": 110.0,
        "tp2": 115.0,
        "trade_style": "swing",
        "density": 1,
        "scenario_type": "",
        "leg_policy": "scale_in",
        "entry_mode": "limit",
        "manage_tp_profile": "tp_a",
        "manage_trail_profile": "tr_b",
        "confirm_mode": "zone_touch",
        "analysis_score": 60,
        "decision_id": "d1",
        "scenario_id": "s1",
    }
    sig = build_scenario_signal(rec, "leg1", 100.0)
    assert sig is not None
    # 2026-07-16: zone funnel 폐기 — sl_basis 라벨 "zone_scenario" → own_level /
    # scenario_structural (fire.py:305). scenario_type/observe_family 가 own_level 이
    # 아닌 이 rec 은 "scenario_structural" 로 스탬프된다.
    assert sig.sl_basis == "scenario_structural"
    assert sig.structural_invalidation == 97.0
    assert sig.structural_exit_target == 110.0
    assert sig.leg_policy == "scale_in"
    assert sig.manage_tp_profile == "tp_a"
    assert sig.manage_trail_profile == "tr_b"
    assert sig.confirm_mode == "zone_touch"


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        paper_order_log=tmp_path / "orders.jsonl",
        paper_positions_path=tmp_path / "positions.json",
    ).validate()


def test_paper_open_and_reload_inherits(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_PAPER_PERSIST_ENABLED", "1")
    settings = _settings(tmp_path)
    b1 = PaperBroker(settings)
    req = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01, leverage=5,
        structural_exit_target=110.0, structural_invalidation=95.0,
        exit_target_density=2, scenario_basis="zone_scenario:X",
        scenario_type=ST_BREAKOUT_RETEST_LONG,
        exit_archetype=ARCH_BREAKOUT_RETEST,
        leg_policy="single", entry_mode="limit",
        manage_tp_profile="tp_swing", manage_trail_profile="trail_loose",
        confirm_mode="retest_reclaim", observe_family="level_retest",
    )
    b1.submit_order(req, market_price=100.0)
    pos = b1.positions["BTCUSDT"]
    assert pos.structural_invalidation == 95.0
    assert pos.leg_policy == "single"
    assert pos.manage_tp_profile == "tp_swing"
    assert pos.exit_archetype == ARCH_BREAKOUT_RETEST
    # reload
    b2 = PaperBroker(settings)
    pos2 = b2.positions["BTCUSDT"]
    assert pos2.manage_trail_profile == "trail_loose"
    assert pos2.confirm_mode == "retest_reclaim"
    assert pos2.observe_family == "level_retest"


def test_resolve_exit_archetype_stamped_wins():
    pos = Position(
        symbol="BTCUSDT", quantity=1.0, entry_price=100.0, leverage=5,
        side=PositionSide.LONG,
        scenario_type="",  # empty
        exit_archetype=ARCH_BREAKOUT_RETEST,
    )
    assert resolve_exit_archetype(pos) == ARCH_BREAKOUT_RETEST


def test_would_manage_surfaces_inherit_hints():
    pos = Position(
        symbol="BTCUSDT", quantity=1.0, entry_price=100.0, leverage=5,
        side=PositionSide.LONG, stop_loss=97.0, take_profit_1=110.0,
        scenario_type=ST_BREAKOUT_RETEST_LONG,
        exit_archetype=ARCH_BREAKOUT_RETEST,
        structural_invalidation=95.0,
        leg_policy="single",
        manage_tp_profile="tp_x",
        manage_trail_profile="tr_y",
        confirm_mode="retest_reclaim",
        signal_engine="ZoneScenario",
        recent_high=105.0,
    )
    out = would_manage_route(
        position=pos, atr=1.0, trend_aligned=True,
        fav_r=0.5, max_fav_r=0.8, hold_minutes=10, native_max_hold=60,
    )
    assert out["exit_archetype"] == ARCH_BREAKOUT_RETEST
    assert out["leg_policy"] == "single"
    assert out["manage_tp_profile"] == "tp_x"
    assert out["manage_trail_profile"] == "tr_y"
    assert out["structural_invalidation"] == 95.0
    assert out["confirm_mode"] == "retest_reclaim"
