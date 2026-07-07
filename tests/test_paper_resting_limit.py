"""S4 (2026-06-29) — PaperBroker resting LIMIT 시뮬 (섀도우 ladder leg2/maker 검증).

설계 SSOT = flow/07_entry/structure.md.
핵심: post-only LIMIT → resting(NEW), monitor tick mark cross → 체결(메인넷-가격, testnet X).
검수보완: 무조건 resting(③)·parent 존재검사 고아차단(②)·kill 게이트(⑦)·simulate-after-SL 순서(#4).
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
    monkeypatch.setenv("CRYPTO_LIMIT_ORDER_ENABLED", "1")


def _broker(tmp_path):
    return PaperBroker(Settings(paper_order_log=tmp_path / "orders.jsonl").validate())


def _limit(side, price, qty=0.01, post_only=True):
    return OrderRequest(symbol="BTCUSDT", side=side, quantity=qty,
                        order_type=OrderType.LIMIT, price=price, post_only=post_only)


def _open_parent(b, side=OrderSide.BUY, qty=0.01, mark=100.0):
    """leg1 MARKET 진입(parent 생성) — leg2 resting add 의 전제(add-only 불변식)."""
    return b.submit_order(OrderRequest(symbol="BTCUSDT", side=side, quantity=qty), mark)


# ── 행동보존: resting-sim 명시 OFF(rollback — default 는 ON, 2026-07-02) ──
def test_resting_sim_explicit_off_post_only_no_cross_rejected_ioc(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_PAPER_RESTING_SIM_ENABLED", "0")
    b = _broker(tmp_path)
    r = b.submit_order(_limit(OrderSide.BUY, 98.0), 100.0)
    assert r.status == OrderStatus.REJECTED   # OFF → 기존 IOC(post_only 무시)
    assert not b.resting_orders()


def test_non_post_only_limit_unchanged_ioc(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_PAPER_RESTING_SIM_ENABLED", "1")
    b = _broker(tmp_path)
    r = b.submit_order(_limit(OrderSide.BUY, 98.0, post_only=False), 100.0)
    assert r.status == OrderStatus.REJECTED   # non-post_only no-cross → IOC REJECTED
    assert not b.resting_orders()


# ── resting-sim ON: 무조건 resting(검수 ③) ──────────────────────
def test_post_only_no_cross_rests_NEW(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_PAPER_RESTING_SIM_ENABLED", "1")
    b = _broker(tmp_path)
    r = b.submit_order(_limit(OrderSide.BUY, 98.0), 100.0)
    assert r.status == OrderStatus.NEW
    assert len(b.resting_orders()) == 1


def test_post_only_immediate_cross_also_rests(tmp_path, monkeypatch):
    # 검수 ③ 보완: submit 시 cross 판정 안 함(market_price=limit 동치 오거부 제거) → 즉시-cross 가격도 resting.
    monkeypatch.setenv("CRYPTO_PAPER_RESTING_SIM_ENABLED", "1")
    b = _broker(tmp_path)
    r = b.submit_order(_limit(OrderSide.BUY, 101.0), 100.0)
    assert r.status == OrderStatus.NEW
    assert len(b.resting_orders()) == 1


# ── simulate 체결 (parent 전제) ─────────────────────────────────
def test_simulate_resting_fill_on_mark_cross(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_PAPER_RESTING_SIM_ENABLED", "1")
    b = _broker(tmp_path)
    _open_parent(b)                              # leg1 parent
    b.submit_order(_limit(OrderSide.BUY, 98.0), 100.0)  # leg2 resting
    assert b.simulate_resting_fills({"BTCUSDT": 99.0}) == []   # 99>98 미체결
    filled = b.simulate_resting_fills({"BTCUSDT": 97.0})       # 97≤98 체결
    assert len(filled) == 1 and filled[0].status == OrderStatus.FILLED
    assert filled[0].fill.price == pytest.approx(98.0)
    pos = b.positions["BTCUSDT"]
    assert pos.side == PositionSide.LONG and pos.quantity == pytest.approx(0.02)
    assert not b.resting_orders()


def test_resting_fill_blends_avg_entry(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_PAPER_RESTING_SIM_ENABLED", "1")
    b = _broker(tmp_path)
    _open_parent(b, mark=100.0)                  # leg1 MARKET 100(슬리피지)
    b.submit_order(_limit(OrderSide.BUY, 98.0), 100.0)  # leg2 resting 98
    b.simulate_resting_fills({"BTCUSDT": 97.9})   # P4 Slice-3a: 98 관통(penetration default) → 체결
    pos = b.positions["BTCUSDT"]
    assert pos.quantity == pytest.approx(0.02)
    # 체결가=limit(98) 유지 → blend 평단은 mark 무관 ≈(100+98)/2.
    assert pos.entry_price == pytest.approx(99.0, abs=0.05)  # ≈(100+98)/2, leg1 슬리피지 허용


# ── P4 Slice-3a: cross 판정 보수화(touch → penetration) ─────────────
def test_resting_touch_no_fill_under_penetration(tmp_path, monkeypatch):
    """default(conservative ON): mark==limit 등호 touch 는 미체결(관통 필요)."""
    monkeypatch.setenv("CRYPTO_PAPER_RESTING_SIM_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_PAPER_RESTING_CONSERVATIVE_FILL", raising=False)
    monkeypatch.delenv("CRYPTO_PAPER_RESTING_PENETRATION_BPS", raising=False)
    b = _broker(tmp_path)
    _open_parent(b)                                       # long parent
    b.submit_order(_limit(OrderSide.BUY, 98.0), 100.0)    # leg2 resting @98
    assert b.simulate_resting_fills({"BTCUSDT": 98.0}) == []   # 98==98 touch → 미체결
    assert len(b.resting_orders()) == 1                        # resting 유지


def test_resting_penetration_fills(tmp_path, monkeypatch):
    """default: 지정가를 delta 관통하면 체결(BUY mark<limit, SELL mark>limit)."""
    monkeypatch.setenv("CRYPTO_PAPER_RESTING_SIM_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_PAPER_RESTING_CONSERVATIVE_FILL", raising=False)
    monkeypatch.delenv("CRYPTO_PAPER_RESTING_PENETRATION_BPS", raising=False)
    # long: 98 관통(97.9<97.99)
    b = _broker(tmp_path)
    _open_parent(b, side=OrderSide.BUY, mark=100.0)
    b.submit_order(_limit(OrderSide.BUY, 98.0), 100.0)
    filled = b.simulate_resting_fills({"BTCUSDT": 97.9})
    assert len(filled) == 1 and filled[0].fill.price == pytest.approx(98.0)  # 체결가=limit
    # short: 102 관통(102.1>102.01)
    b2 = _broker(tmp_path)
    _open_parent(b2, side=OrderSide.SELL, mark=100.0)
    b2.submit_order(_limit(OrderSide.SELL, 102.0), 100.0)
    assert b2.simulate_resting_fills({"BTCUSDT": 102.0}) == []   # 102==102 touch → 미체결
    filled2 = b2.simulate_resting_fills({"BTCUSDT": 102.1})
    assert len(filled2) == 1 and filled2[0].fill.price == pytest.approx(102.0)


def test_resting_conservative_off_touch_fills(tmp_path, monkeypatch):
    """env=0 rollback: 구 touch(등호 포함) 동작 — mark==limit 체결."""
    monkeypatch.setenv("CRYPTO_PAPER_RESTING_SIM_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_PAPER_RESTING_CONSERVATIVE_FILL", "0")
    b = _broker(tmp_path)
    _open_parent(b)
    b.submit_order(_limit(OrderSide.BUY, 98.0), 100.0)
    filled = b.simulate_resting_fills({"BTCUSDT": 98.0})   # 98<=98 구 touch → 체결
    assert len(filled) == 1 and filled[0].fill.price == pytest.approx(98.0)


def test_short_resting_cross(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_PAPER_RESTING_SIM_ENABLED", "1")
    b = _broker(tmp_path)
    _open_parent(b, side=OrderSide.SELL, mark=100.0)        # short parent
    r = b.submit_order(_limit(OrderSide.SELL, 102.0), 100.0)  # leg2 short add resting
    assert r.status == OrderStatus.NEW
    filled = b.simulate_resting_fills({"BTCUSDT": 103.0})
    assert len(filled) == 1
    assert b.positions["BTCUSDT"].side == PositionSide.SHORT


# ── 고아 차단 (검수 ②) ──────────────────────────────────────────
def test_orphan_blocked_no_parent(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_PAPER_RESTING_SIM_ENABLED", "1")
    b = _broker(tmp_path)
    b.submit_order(_limit(OrderSide.BUY, 98.0), 100.0)  # parent 없음
    filled = b.simulate_resting_fills({"BTCUSDT": 97.0})
    assert filled == []                  # 고아 체결거부
    assert not b.resting_orders()        # resting 취소(영구잔존 방지)
    assert "BTCUSDT" not in b.positions


def test_orphan_blocked_opposite_side(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_PAPER_RESTING_SIM_ENABLED", "1")
    b = _broker(tmp_path)
    _open_parent(b, side=OrderSide.SELL, mark=100.0)    # SHORT parent
    b.submit_order(_limit(OrderSide.BUY, 98.0), 100.0)  # leg2 long add(반대방향)
    filled = b.simulate_resting_fills({"BTCUSDT": 97.0})
    assert filled == []                  # 반대방향 → 거부
    assert b.positions["BTCUSDT"].side == PositionSide.SHORT


# ── kill 게이트 (검수 ⑦) ────────────────────────────────────────
def test_kill_switch_blocks_simulate(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_PAPER_RESTING_SIM_ENABLED", "1")
    monkeypatch.setattr("engine.risk.risk.kill_switch.should_block_entry", lambda: True)
    b = _broker(tmp_path)
    _open_parent(b)
    b.submit_order(_limit(OrderSide.BUY, 98.0), 100.0)
    assert b.simulate_resting_fills({"BTCUSDT": 97.0}) == []   # kill → 체결 보류
    assert len(b.resting_orders()) == 1                        # resting 유지(취소 아님)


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


# ── lifecycle query 어댑터(S4c) 계약 ────────────────────────────
def test_query_resting_order_lifecycle_states(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_PAPER_RESTING_SIM_ENABLED", "1")
    from engine.execute.execution.order_query import normalize_order_response
    b = _broker(tmp_path)
    _open_parent(b)
    b.submit_order(OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01, order_type=OrderType.LIMIT,
        price=98.0, post_only=True, client_order_id="leg2-x"), 100.0)
    q = normalize_order_response(b.query_resting_order("leg2-x", fallback_symbol="BTCUSDT"))
    assert q.ok and q.status == "NEW" and not q.final
    b.simulate_resting_fills({"BTCUSDT": 97.0})
    q2 = normalize_order_response(b.query_resting_order("leg2-x", fallback_symbol="BTCUSDT"))
    assert q2.status == "FILLED" and q2.final
    assert float(q2.executed_qty) == pytest.approx(0.01)
    q3 = normalize_order_response(b.query_resting_order("absent", fallback_symbol="BTCUSDT"))
    assert q3.status == "CANCELED" and q3.final


# ── F9-b: resting leg2 체결 前 blended 청산버퍼 재검증 (위반→취소 / env=0 skip) ──
def _addon_parent_and_leg2(b, leg2_sl):
    # parent long lev10 sl96 @100(MARKET) + leg2 resting BUY @100 lev10 sl=leg2_sl.
    b.submit_order(OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=1.0, leverage=10,
        stop_loss=96.0), 100.0)
    b.submit_order(OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=1.0, order_type=OrderType.LIMIT,
        price=100.0, post_only=True, leverage=10, stop_loss=leg2_sl,
        client_order_id="leg2-liq"), 100.0)


def test_f9b_paper_leg2_blended_liq_violation_cancels(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_PAPER_RESTING_SIM_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_LEG2_REARM_REVALIDATION_ENABLED", "1")
    b = _broker(tmp_path)
    _addon_parent_and_leg2(b, leg2_sl=92.0)   # blended 평단(≈100) 기준 SL 92 → 청산버퍼 위반
    filled = b.simulate_resting_fills({"BTCUSDT": 99.9})   # P4 Slice-3a: 100 관통 → cross
    assert filled == []                        # 위반 → 체결거부
    assert not b.resting_orders()              # 취소(영구잔존 방지)
    assert b.positions["BTCUSDT"].quantity == pytest.approx(1.0)  # leg2 미병합(parent 유지)


def test_f9b_paper_leg2_env_off_skips_revalidation(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_PAPER_RESTING_SIM_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_LEG2_REARM_REVALIDATION_ENABLED", "0")  # F9-b skip
    b = _broker(tmp_path)
    _addon_parent_and_leg2(b, leg2_sl=92.0)   # 동일 위반이지만 재검증 skip
    filled = b.simulate_resting_fills({"BTCUSDT": 99.9})   # P4 Slice-3a: 100 관통 → cross
    assert len(filled) == 1                    # env=0 → 재검증 미적용 → 정상 체결
    assert b.positions["BTCUSDT"].quantity == pytest.approx(2.0)


def test_f9b_paper_leg2_safe_sl_fills_normally(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_PAPER_RESTING_SIM_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_LEG2_REARM_REVALIDATION_ENABLED", "1")
    b = _broker(tmp_path)
    _addon_parent_and_leg2(b, leg2_sl=98.0)   # SL 여유(sl_dist 2%) → 청산버퍼 통과
    filled = b.simulate_resting_fills({"BTCUSDT": 99.9})   # P4 Slice-3a: 100 관통 → cross
    assert len(filled) == 1                    # 위반 아님 → 정상 체결
    assert b.positions["BTCUSDT"].quantity == pytest.approx(2.0)
