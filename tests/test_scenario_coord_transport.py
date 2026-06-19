"""Overhaul P3 — zone 구조좌표 운반 배관 (OrderRequest→Position→persist→reload, observe-only).

핀: ① default object fields are inert(None/0/"") ② broker open-copy(첫 진입) ③ add-on 이 leg1 좌표 보존
   ④ persist→reload round-trip + 구버전 JSON 하위호환 ⑤ observe transport default ON, explicit env 0 disables.
"""
from pathlib import Path

import pytest

from config.settings import Settings
from engine.execute.execution.base import (
    OrderRequest, OrderSide, Position, PositionSide, scenario_coord_observe_enabled,
)
from engine.execute.execution.paper_broker import PaperBroker


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        paper_order_log=tmp_path / "orders.jsonl",
        paper_positions_path=tmp_path / "positions.json",
    ).validate()


def _entry(symbol, side, qty, **coords):
    return OrderRequest(symbol=symbol, side=side, quantity=qty, leverage=5,
                        stop_loss=None, take_profit=None, **coords)


# ── ① default byte-identical ──────────────────────────────────────────────────
def test_default_fields_are_inert():
    req = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=1.0, leverage=5)
    assert req.structural_exit_target is None and req.structural_invalidation is None
    assert req.exit_target_density == 0 and req.scenario_basis == ""
    pos = Position(symbol="BTCUSDT", quantity=1.0, entry_price=100.0, leverage=5,
                   side=PositionSide.LONG)
    assert pos.structural_exit_target is None and pos.exit_target_density == 0
    assert pos.scenario_basis == ""


# ── ⑤ observe transport default ON ────────────────────────────────────────────
def test_flag_default_on_with_explicit_opt_out(monkeypatch):
    monkeypatch.delenv("CRYPTO_SCENARIO_COORD_OBSERVE", raising=False)
    assert scenario_coord_observe_enabled() is True
    monkeypatch.setenv("CRYPTO_SCENARIO_COORD_OBSERVE", "1")
    assert scenario_coord_observe_enabled() is True
    monkeypatch.setenv("CRYPTO_SCENARIO_COORD_OBSERVE", "0")
    assert scenario_coord_observe_enabled() is False


# ── ② broker open-copy (long + short) ─────────────────────────────────────────
def test_paper_open_copies_coords(tmp_path):
    broker = PaperBroker(_settings(tmp_path))
    broker.submit_order(
        _entry("BTCUSDT", OrderSide.BUY, 0.01,
               structural_exit_target=109.0, structural_invalidation=92.5,
               exit_target_density=3, scenario_basis="zone_scenario:TrendPullback"),
        market_price=100.0,
    )
    pos = broker.positions["BTCUSDT"]
    assert pos.structural_exit_target == 109.0 and pos.structural_invalidation == 92.5
    assert pos.exit_target_density == 3 and pos.scenario_basis == "zone_scenario:TrendPullback"


def test_paper_open_short_copies_coords(tmp_path):
    broker = PaperBroker(_settings(tmp_path))
    broker.submit_order(
        _entry("ETHUSDT", OrderSide.SELL, 0.1,
               structural_exit_target=90.0, structural_invalidation=107.5,
               exit_target_density=2, scenario_basis="zone_scenario:Breakdown"),
        market_price=100.0,
    )
    pos = broker.positions["ETHUSDT"]
    assert pos.side == PositionSide.SHORT
    assert pos.structural_exit_target == 90.0 and pos.exit_target_density == 2


# ── ③ add-on 이 leg1 좌표 보존 (clobber 없음) ─────────────────────────────────
def test_paper_addon_preserves_leg1_coords(tmp_path):
    broker = PaperBroker(_settings(tmp_path))
    broker.submit_order(
        _entry("BTCUSDT", OrderSide.BUY, 0.01,
               structural_exit_target=109.0, structural_invalidation=92.5,
               exit_target_density=3, scenario_basis="zone_scenario:X"),
        market_price=100.0,
    )
    # add-on(2차) — 좌표 없는 entry. current 만 변경되므로 leg1 좌표 보존되어야 함.
    broker.submit_order(_entry("BTCUSDT", OrderSide.BUY, 0.01), market_price=98.0)
    pos = broker.positions["BTCUSDT"]
    assert pos.quantity == pytest.approx(0.02)              # add-on 누적
    assert pos.structural_exit_target == 109.0             # leg1 좌표 보존(clobber 0)
    assert pos.scenario_basis == "zone_scenario:X"


# ── ④ persist→reload round-trip + 하위호환 ────────────────────────────────────
def test_paper_persist_reload_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_PAPER_PERSIST_ENABLED", "1")
    settings = _settings(tmp_path)
    b1 = PaperBroker(settings)
    b1.submit_order(
        _entry("BTCUSDT", OrderSide.BUY, 0.01,
               structural_exit_target=109.0, structural_invalidation=92.5,
               exit_target_density=3, scenario_basis="zone_scenario:Z"),
        market_price=100.0,
    )
    # 새 broker 가 디스크에서 복원 → 좌표 보존
    b2 = PaperBroker(settings)
    pos = b2.positions["BTCUSDT"]
    assert pos.structural_exit_target == 109.0 and pos.structural_invalidation == 92.5
    assert pos.exit_target_density == 3 and pos.scenario_basis == "zone_scenario:Z"


def test_paper_reload_backward_compat():
    # 구버전 JSON(키 없음) → default 로 복원(하위호환, KeyError 없음)
    d = PaperBroker._deserialize_position(
        {"symbol": "ETHUSDT", "quantity": 1.0, "entry_price": 100.0, "leverage": 5, "side": "short"})
    assert d.structural_exit_target is None and d.exit_target_density == 0
    assert d.scenario_basis == ""
