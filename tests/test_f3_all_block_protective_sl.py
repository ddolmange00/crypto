"""F3 (G18 생존갭) — ALL_BLOCK 보호 SL carve-out.

ALL_BLOCK 킬스위치가 SL/TP 자동청산까지 막아 포지션을 SL 없이 가두던 생존갭 교정. *보호 SL*
(reduce_only=risk 축소)만 발화시키고 신규진입·관리·TP익절은 계속 차단. default ON, OFF=기존 동작.
"""
from __future__ import annotations

from pathlib import Path

from config.settings import Settings
from engine.execute.execution.base import OrderRequest, OrderSide, Position, PositionSide
from engine.execute.execution.paper_broker import PaperBroker
from engine.execute.execution.position_monitor import PositionMonitor
import engine.risk.risk.kill_switch as ks
from engine.risk.risk.kill_switch import (
    protective_exit_carveout_enabled,
    set_kill,
    should_block_exit,
)
from engine.risk.risk.risk_engine import RiskContext, RiskEngine


def _patch_kill(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(ks, "_KILL_PATH", str(tmp_path / "kill_switch.json"))


def _long_pos():
    return {"BTCUSDT": Position("BTCUSDT", 0.01, 65_000, 3, PositionSide.LONG)}


# ── 헬퍼 플래그 ────────────────────────────────────────────────────────────────
def test_carveout_default_on(monkeypatch):
    monkeypatch.delenv("CRYPTO_ALL_BLOCK_PROTECTIVE_SL_CARVEOUT", raising=False)
    assert protective_exit_carveout_enabled() is True


def test_carveout_off(monkeypatch):
    monkeypatch.setenv("CRYPTO_ALL_BLOCK_PROTECTIVE_SL_CARVEOUT", "0")
    assert protective_exit_carveout_enabled() is False


# ── risk_engine 게이트 ─────────────────────────────────────────────────────────
def test_all_block_allows_protective_reduce_only(monkeypatch, tmp_path):
    # protective_sl_exit 표식이 있는 reduce_only(=정적 보호 SL)만 통과.
    _patch_kill(monkeypatch, tmp_path)
    monkeypatch.delenv("CRYPTO_ALL_BLOCK_PROTECTIVE_SL_CARVEOUT", raising=False)  # default ON
    set_kill(True, reason="test", mode="all_block")
    try:
        assert should_block_exit() is True
        risk = RiskEngine(Settings().validate())
        req = OrderRequest(symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.01,
                           reduce_only=True, protective_sl_exit=True)
        ctx = RiskContext(equity=5_000.0, open_positions=_long_pos(), mark_prices={"BTCUSDT": 64_000})
        decision = risk.evaluate_order(req, ctx)
        assert decision.allowed, decision.reasons
        assert not any("ALL_BLOCK" in r for r in decision.reasons)
    finally:
        set_kill(False)


def test_all_block_non_protective_reduce_only_still_blocked(monkeypatch, tmp_path):
    # Codex S1: protective_sl_exit 없는 reduce_only(event_reducer/reverse-exit 류)는 ALL_BLOCK 차단 유지.
    _patch_kill(monkeypatch, tmp_path)
    monkeypatch.delenv("CRYPTO_ALL_BLOCK_PROTECTIVE_SL_CARVEOUT", raising=False)  # ON
    set_kill(True, reason="test", mode="all_block")
    try:
        risk = RiskEngine(Settings().validate())
        req = OrderRequest(symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.01,
                           reduce_only=True)  # protective_sl_exit=False (기본)
        ctx = RiskContext(equity=5_000.0, open_positions=_long_pos(), mark_prices={"BTCUSDT": 64_000})
        decision = risk.evaluate_order(req, ctx)
        assert not decision.allowed
        assert any("ALL_BLOCK" in r for r in decision.reasons)
    finally:
        set_kill(False)


def test_all_block_carveout_off_blocks_reduce_only(monkeypatch, tmp_path):
    _patch_kill(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_ALL_BLOCK_PROTECTIVE_SL_CARVEOUT", "0")
    set_kill(True, reason="test", mode="all_block")
    try:
        risk = RiskEngine(Settings().validate())
        req = OrderRequest(symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.01, reduce_only=True)
        ctx = RiskContext(equity=5_000.0, open_positions=_long_pos(), mark_prices={"BTCUSDT": 64_000})
        decision = risk.evaluate_order(req, ctx)
        assert not decision.allowed
        assert any("ALL_BLOCK" in r for r in decision.reasons)
    finally:
        set_kill(False)


def test_all_block_still_blocks_new_entry(monkeypatch, tmp_path):
    # carve-out 은 reduce_only 만 — 신규 진입(non-reduce)은 ALL_BLOCK 에서 여전히 차단.
    _patch_kill(monkeypatch, tmp_path)
    monkeypatch.delenv("CRYPTO_ALL_BLOCK_PROTECTIVE_SL_CARVEOUT", raising=False)
    set_kill(True, reason="test", mode="all_block")
    try:
        risk = RiskEngine(Settings().validate())
        req = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01, stop_loss=64_000)
        ctx = RiskContext(equity=5_000.0, open_positions={}, mark_prices={"BTCUSDT": 65_000})
        decision = risk.evaluate_order(req, ctx)
        assert not decision.allowed   # 신규 진입 차단 유지
    finally:
        set_kill(False)


# ── position_monitor 보호 SL 발화 ─────────────────────────────────────────────
def _settings(tmp_path):
    return Settings(paper_order_log=tmp_path / "orders.jsonl").validate()


def test_all_block_protective_sl_fires(monkeypatch, tmp_path):
    # ALL_BLOCK + SL hit + carve-out ON → 보호 SL 발화(포지션 청산, 생존).
    _patch_kill(monkeypatch, tmp_path)
    monkeypatch.delenv("CRYPTO_ALL_BLOCK_PROTECTIVE_SL_CARVEOUT", raising=False)
    settings = _settings(tmp_path)
    broker = PaperBroker(settings)
    broker.submit_order(OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01,
                                     stop_loss=64_000.0, take_profit=66_000.0), market_price=65_000.0)
    assert "BTCUSDT" in broker.positions
    monitor = PositionMonitor(broker, settings, RiskEngine(settings))
    set_kill(True, reason="test", mode="all_block")
    try:
        actions = monitor.check_and_act({"BTCUSDT": 63_900.0})   # mark < SL
        assert "BTCUSDT" not in broker.positions                 # 보호 SL 발화 = 청산됨
        assert any("보호SL" in a or "생존" in a for a in actions)
    finally:
        set_kill(False)


def test_all_block_carveout_off_traps_position(monkeypatch, tmp_path):
    # carve-out OFF → 기존 동작: ALL_BLOCK 이면 SL hit 라도 청산 안 함(포지션 갇힘=byte-identical 롤백).
    _patch_kill(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_ALL_BLOCK_PROTECTIVE_SL_CARVEOUT", "0")
    settings = _settings(tmp_path)
    broker = PaperBroker(settings)
    broker.submit_order(OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01,
                                     stop_loss=64_000.0, take_profit=66_000.0), market_price=65_000.0)
    monitor = PositionMonitor(broker, settings, RiskEngine(settings))
    set_kill(True, reason="test", mode="all_block")
    try:
        monitor.check_and_act({"BTCUSDT": 63_900.0})    # mark < SL 인데도
        assert "BTCUSDT" in broker.positions            # 갇힘(기존 동작)
    finally:
        set_kill(False)


# ── LLM 관리 액션 freeze (Codex S1) ──────────────────────────────────────────
def test_all_block_blocks_llm_management(monkeypatch, tmp_path):
    # ALL_BLOCK(freeze) 중 LLM 관리 mutation 은 차단(정적 보호 SL 만 발화).
    _patch_kill(monkeypatch, tmp_path)
    monkeypatch.delenv("CRYPTO_ALL_BLOCK_PROTECTIVE_SL_CARVEOUT", raising=False)  # ON
    from engine.learn.ai_native.action_executor import ActionExecutor
    ex = ActionExecutor(None)
    set_kill(True, reason="test", mode="all_block")
    try:
        for a in ("TIGHTEN_SL", "TRAIL_TIGHT", "TRAIL_LOOSE", "EXTEND_HORIZON", "DOWNGRADE_HORIZON"):
            assert ex._kill_blocks(a) is True, a
        assert ex._kill_blocks("HOLD") is False
    finally:
        set_kill(False)


def test_all_block_carveout_off_allows_llm_management(monkeypatch, tmp_path):
    # carve-out OFF → 기존 동작(management 는 kill 무관 통과 = 롤백).
    _patch_kill(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_ALL_BLOCK_PROTECTIVE_SL_CARVEOUT", "0")
    from engine.learn.ai_native.action_executor import ActionExecutor
    ex = ActionExecutor(None)
    set_kill(True, reason="test", mode="all_block")
    try:
        assert ex._kill_blocks("TIGHTEN_SL") is False
    finally:
        set_kill(False)


def test_entry_only_allows_llm_management(monkeypatch, tmp_path):
    # entry_only kill(비 ALL_BLOCK) → management 무관(byte-identical, should_block_exit False).
    _patch_kill(monkeypatch, tmp_path)
    monkeypatch.delenv("CRYPTO_ALL_BLOCK_PROTECTIVE_SL_CARVEOUT", raising=False)
    from engine.learn.ai_native.action_executor import ActionExecutor
    ex = ActionExecutor(None)
    set_kill(True, reason="test", mode="entry_only")
    try:
        assert ex._kill_blocks("TIGHTEN_SL") is False
    finally:
        set_kill(False)


def test_all_block_no_sl_hit_no_action(monkeypatch, tmp_path):
    # ALL_BLOCK + SL 미도달 → carve-out ON 이어도 청산 안 함(보호 SL 만 발화).
    _patch_kill(monkeypatch, tmp_path)
    monkeypatch.delenv("CRYPTO_ALL_BLOCK_PROTECTIVE_SL_CARVEOUT", raising=False)
    settings = _settings(tmp_path)
    broker = PaperBroker(settings)
    broker.submit_order(OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01,
                                     stop_loss=64_000.0, take_profit=66_000.0), market_price=65_000.0)
    monitor = PositionMonitor(broker, settings, RiskEngine(settings))
    set_kill(True, reason="test", mode="all_block")
    try:
        monitor.check_and_act({"BTCUSDT": 64_500.0})    # SL 미도달
        assert "BTCUSDT" in broker.positions            # 보유 유지(SL 안 걸림)
    finally:
        set_kill(False)
