"""S4 (2026-06-29) — PaperBroker resting LIMIT 시뮬 (섀도우 ladder leg2/maker 검증).

설계 SSOT = flow/execute/execution/PAPER_RESTING_LIMIT_DESIGN.md.
핵심: post-only LIMIT no-cross → resting(NEW), monitor tick mark cross → 체결. 메인넷-가격 기반(testnet X).
"""
from __future__ import annotations

import pytest

from config.settings import Settings
from engine.execute.execution.base import (
    OrderRequest, OrderSide, OrderStatus, OrderType, PositionSide,
)
from engine.execute.execution.paper_broker import PaperBroker


@pytest.fixture(autouse=True)
def _enable_limit(monkeypatch):
    # LIMIT preflight 통과(paper_broker.py:276) — resting 도 LIMIT 경로.
    monkeypatch.setenv("CRYPTO_LIMIT_ORDER_ENABLED", "1")


def _broker(tmp_path):
    return PaperBroker(Settings(paper_order_log=tmp_path / "orders.jsonl").validate())


def _limit(side, price, qty=0.01, post_only=True):
    return OrderRequest(symbol="BTCUSDT", side=side, quantity=qty,
                        order_type=OrderType.LIMIT, price=price, post_only=post_only)


# ── 행동보존: resting-sim OFF(default) ──────────────────────────
def test_resting_sim_off_post_only_no_cross_rejected_ioc(tmp_path, monkeypatch):
    monkeypatch.delenv("CRYPTO_PAPER_RESTING_SIM_ENABLED", raising=False)
    b = _broker(tmp_path)
    # BUY limit 98 < mark 100 = no-cross. OFF → 기존 IOC REJECTED(post_only 무시).
    r = b.submit_order(_limit(OrderSide.BUY, 98.0), 100.0)
    assert r.status == OrderStatus.REJECTED
    assert not b.resting_orders()


def test_non_post_only_limit_unchanged_ioc(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_PAPER_RESTING_SIM_ENABLED", "1")
    b = _broker(tmp_path)
    # non-post_only LIMIT no-cross → 기존 IOC REJECTED(resting 안 함).
    r = b.submit_order(_limit(OrderSide.BUY, 98.0, post_only=False), 100.0)
    assert r.status == OrderStatus.REJECTED
    assert not b.resting_orders()


# ── resting-sim ON ──────────────────────────────────────────────
def test_post_only_no_cross_rests_NEW(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_PAPER_RESTING_SIM_ENABLED", "1")
    b = _broker(tmp_path)
    r = b.submit_order(_limit(OrderSide.BUY, 98.0), 100.0)
    assert r.status == OrderStatus.NEW
    assert len(b.resting_orders()) == 1
    assert "BTCUSDT" not in b.positions  # 미체결 = 포지션 없음


def test_post_only_immediate_cross_rejected_taker(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_PAPER_RESTING_SIM_ENABLED", "1")
    b = _broker(tmp_path)
    # BUY limit 101 >= mark 100 = 즉시 cross = taker → GTX 거부.
    r = b.submit_order(_limit(OrderSide.BUY, 101.0), 100.0)
    assert r.status == OrderStatus.REJECTED
    assert "taker" in (r.reason or "")
    assert not b.resting_orders()


def test_simulate_resting_fill_on_mark_cross(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_PAPER_RESTING_SIM_ENABLED", "1")
    b = _broker(tmp_path)
    b.submit_order(_limit(OrderSide.BUY, 98.0), 100.0)
    # mark 99 > 98 → 미체결
    assert b.simulate_resting_fills({"BTCUSDT": 99.0}) == []
    assert len(b.resting_orders()) == 1
    # mark 97 ≤ 98 → 체결(지정가)
    filled = b.simulate_resting_fills({"BTCUSDT": 97.0})
    assert len(filled) == 1 and filled[0].status == OrderStatus.FILLED
    assert filled[0].fill.price == pytest.approx(98.0)  # 지정가 체결(슬리피지 0)
    pos = b.positions["BTCUSDT"]
    assert pos.side == PositionSide.LONG and pos.quantity == pytest.approx(0.01)
    assert not b.resting_orders()  # 체결 후 제거


def test_resting_fill_blends_avg_entry(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_PAPER_RESTING_SIM_ENABLED", "1")
    b = _broker(tmp_path)
    # 두 resting BUY leg(둘 다 지정가 슬리피지 0) → 평단 정확 검증. leg1 100, leg2 98.
    b.submit_order(_limit(OrderSide.BUY, 100.0), 101.0)  # no-cross(100<101) → resting
    b.submit_order(_limit(OrderSide.BUY, 98.0), 101.0)   # resting
    b.simulate_resting_fills({"BTCUSDT": 100.0})  # leg1 cross(100≤100), leg2 미체결(100>98)
    b.simulate_resting_fills({"BTCUSDT": 98.0})   # leg2 cross(98≤98)
    pos = b.positions["BTCUSDT"]
    assert pos.quantity == pytest.approx(0.02)
    assert pos.entry_price == pytest.approx(99.0)  # (100·0.01+98·0.01)/0.02


def test_short_resting_cross(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_PAPER_RESTING_SIM_ENABLED", "1")
    b = _broker(tmp_path)
    # SELL limit 102 > mark 100 = no-cross → resting. mark 103 ≥ 102 → 체결.
    r = b.submit_order(_limit(OrderSide.SELL, 102.0), 100.0)
    assert r.status == OrderStatus.NEW
    filled = b.simulate_resting_fills({"BTCUSDT": 103.0})
    assert len(filled) == 1
    assert b.positions["BTCUSDT"].side == PositionSide.SHORT


# ── 취소 ────────────────────────────────────────────────────────
def test_cancel_resting(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_PAPER_RESTING_SIM_ENABLED", "1")
    b = _broker(tmp_path)
    r = b.submit_order(_limit(OrderSide.BUY, 98.0), 100.0)
    assert b.cancel_resting(r.order_id) is True
    assert not b.resting_orders()
    assert b.cancel_resting("nonexistent") is False


def test_cancel_symbol_resting(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_PAPER_RESTING_SIM_ENABLED", "1")
    b = _broker(tmp_path)
    b.submit_order(_limit(OrderSide.BUY, 98.0), 100.0)
    b.submit_order(_limit(OrderSide.BUY, 97.0), 100.0)
    assert b.cancel_symbol_resting("BTCUSDT") == 2
    assert not b.resting_orders()
