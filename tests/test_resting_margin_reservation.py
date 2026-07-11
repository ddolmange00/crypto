"""R-2 근본 수술 — resting(미체결 leg2/maker) 증거금 예약 + kill-cancel 회귀 pin.

deep-review 확정 근본원인:
  ① resting leg2 증거금 미예약 → 타 심볼 진입이 헤드룸 소진 → Σ증거금 > equity×예산.
     수술: pending_resting_margin() SSOT 를 executor 사이징 / RiskEngine 안전망이 used 와 가산.
  ② kill_switch 발동 후 잔존 resting leg 체결 race → 주기 cancel pass 가 kill 시 WORKING 취소.
  ⑤ 체결→흡수 창: registry.executed_qty 폴링 지연 시 residual 과대 = 과대예약(진입 억제=안전).

(③ scout 봉쇄 폴백은 executor grade 층 테스트 = test_executor_entry_pipeline.py 의
 test_r_fire_orphan_forces_scout_fallback / test_unknown_strategy_id_r_fire_forces_scout_fallback
 / test_r_fire_orphan_no_force_when_catchall_stripped 에서 pin — 하니스 중복 방지.)
"""
from __future__ import annotations

import math
from decimal import Decimal

import pytest

from config.settings import Settings
from trade.strategy.engines.trend_pullback import TradeSignal
from engine.execute.execution.executor import Executor
from engine.execute.execution.maker_order_registry import (
    INTENT_LADDER_LEG2,
    MakerOrderRecord,
    MakerWorkingOrderRegistry,
    STATUS_CANCELED,
    STATUS_CANCEL_REQUESTED,
    STATUS_FILLED,
    STATUS_WORKING,
    get_maker_working_order_registry,
    reset_maker_working_order_registry_singleton,
)
from engine.execute.execution.paper_broker import PaperBroker
from engine.execute.execution.pending_maker_lifecycle import run_pending_maker_cancel_pass
from engine.risk.risk.risk_engine import RiskContext, RiskEngine, pending_resting_margin


# ── helpers ──────────────────────────────────────────────────────────────────
def _set_registry(monkeypatch, tmp_path):
    """싱글톤 registry 를 per-test tmp 로 고정 + 리셋(pending_resting_margin 이 읽는 원천)."""
    monkeypatch.setenv("CRYPTO_MAKER_ORDER_REGISTRY_PATH", str(tmp_path / "mk.json"))
    reset_maker_working_order_registry_singleton()


def _working(coid, symbol, side, price, orig_qty, *, executed_qty="0", leverage=10,
             status=STATUS_WORKING):
    return MakerOrderRecord(
        client_order_id=coid, symbol=symbol, side=side, status=status,
        price=Decimal(price), orig_qty=Decimal(orig_qty), executed_qty=Decimal(executed_qty),
        leverage=leverage, intent=INTENT_LADDER_LEG2, order_id=1, ttl_deadline_ms=None,
    )


def _sizing_settings(tmp_path, total_pct):
    # 다른 캡(abs/order_notional/single_symbol) 무력화 → total_margin 예산 격리(예산이 binding).
    return Settings(
        paper_order_log=tmp_path / "o.jsonl",
        max_total_margin_pct=total_pct,
        max_abs_notional_pct=0.0,
        max_order_notional_pct=0.99,
        max_single_symbol_pct=0.99,
    ).validate()


def _btc_signal():
    return TradeSignal(
        symbol="BTCUSDT", side="long", entry_price=65_000, stop_loss=64_000,
        take_profit_1=67_000, take_profit_2=69_000, reason="t", analysis_score=85,
    )


# ── 1. pending_resting_margin SSOT 값 ────────────────────────────────────────
def test_pending_resting_margin_sums_blocking_residual_by_leverage(tmp_path, monkeypatch):
    _set_registry(monkeypatch, tmp_path)
    reg = get_maker_working_order_registry()
    reg.add(_working("leg2-eth", "ETHUSDT", "BUY", "3000", "1.0", leverage=10))   # 1*3000/10=300
    reg.add(_working("leg2-xrp", "XRPUSDT", "SELL", "0.5", "1000", leverage=5))   # 1000*0.5/5=100
    assert pending_resting_margin() == pytest.approx(300.0 + 100.0)


def test_pending_resting_margin_empty_is_zero(tmp_path, monkeypatch):
    _set_registry(monkeypatch, tmp_path)
    assert pending_resting_margin() == 0.0


def test_pending_resting_margin_leverage_fallback_when_missing(tmp_path, monkeypatch):
    """leverage 미기록(legacy) → default_leverage 로 해소(compute_used_margin min-1 규칙과 동일)."""
    _set_registry(monkeypatch, tmp_path)
    reg = get_maker_working_order_registry()
    reg.add(_working("leg2-eth", "ETHUSDT", "BUY", "3000", "1.0", leverage=None))
    assert pending_resting_margin(default_leverage=3) == pytest.approx(3000.0 / 3)  # 1000
    assert pending_resting_margin(default_leverage=1) == pytest.approx(3000.0)      # notional/1


# ── ① 교차 심볼: resting leg 예약이 신규 심볼 사이징을 축소 ──────────────────
def test_resting_leg_reserves_margin_and_downsizes_cross_symbol(tmp_path, monkeypatch):
    _set_registry(monkeypatch, tmp_path)
    reg = get_maker_working_order_registry()
    reg.add(_working("leg2-eth", "ETHUSDT", "BUY", "3000", "1.0", leverage=10))  # pending=300
    assert pending_resting_margin(default_leverage=3) == pytest.approx(300.0)

    settings = _sizing_settings(tmp_path, total_pct=0.10)  # equity 10000 → budget 1000
    ex = Executor(settings, PaperBroker(settings), RiskEngine(settings))
    ctx = RiskContext(equity=10_000, open_positions={}, mark_prices={"BTCUSDT": 65_000})
    qty = ex._position_size(_btc_signal(), ctx, applied_leverage=10, size_multiplier=1.0)
    # remaining = 1000 − 0(used) − 300(pending) = 700 → qty_by_budget = 700×10/65000 = 0.1077
    expected = math.floor((700 * 10 / 65_000) * 1e8) / 1e8
    assert qty == expected
    # 예약 없을 때(risk-binding 0.15)보다 작아졌음 = 예약이 실제로 헤드룸을 차감.
    assert qty < 0.15


def test_resting_leg_can_exhaust_budget_to_zero(tmp_path, monkeypatch):
    """resting 예약이 예산을 다 소진하면 신규 진입 0 qty(진입 억제 = 안전)."""
    _set_registry(monkeypatch, tmp_path)
    reg = get_maker_working_order_registry()
    reg.add(_working("leg2-eth", "ETHUSDT", "BUY", "3000", "1.0", leverage=10))  # pending=300
    settings = _sizing_settings(tmp_path, total_pct=0.02)  # budget 200 < pending 300
    ex = Executor(settings, PaperBroker(settings), RiskEngine(settings))
    ctx = RiskContext(equity=10_000, open_positions={}, mark_prices={"BTCUSDT": 65_000})
    qty = ex._position_size(_btc_signal(), ctx, applied_leverage=10, size_multiplier=1.0)
    assert qty == 0.0


def test_risk_engine_safety_net_counts_pending(tmp_path, monkeypatch):
    """축소를 안 거친 경로(add-on/leg2/LLM)의 최종 안전망도 pending 을 가산해 차단."""
    _set_registry(monkeypatch, tmp_path)
    reg = get_maker_working_order_registry()
    reg.add(_working("leg2-eth", "ETHUSDT", "BUY", "3000", "3.0", leverage=10))  # pending=900
    from engine.execute.execution.base import OrderRequest, OrderSide
    risk = RiskEngine(Settings(max_total_margin_pct=0.10).validate())  # budget 1000
    ctx = RiskContext(equity=10_000, open_positions={}, mark_prices={"BTCUSDT": 65_000})
    # used=0, pending=900, new BTC 0.02×65000/10=130 → 900+130=1030 > 1000 → 차단.
    req = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.02,
                       leverage=10, stop_loss=64_000)
    decision = risk.evaluate_order(req, ctx)
    assert not decision.allowed
    assert any("total_margin_budget_cap" in r and "pending=900.00" in r
               for r in decision.reasons), decision.reasons


# ── F1: 자기-이중계상 제거(평가 대상 주문 자신의 예약 제외) ────────────────────
def test_pending_resting_margin_exclude_coid_drops_only_self(tmp_path, monkeypatch):
    """F1 단위: exclude_coid 는 그 레코드만 합산에서 제외(나머지·미존재 coid 무영향)."""
    _set_registry(monkeypatch, tmp_path)
    reg = get_maker_working_order_registry()
    reg.add(_working("leg2-a", "ETHUSDT", "BUY", "3000", "1.0", leverage=10))   # 300
    reg.add(_working("leg2-b", "XRPUSDT", "SELL", "0.5", "1000", leverage=5))   # 100
    assert pending_resting_margin() == pytest.approx(400.0)
    assert pending_resting_margin(exclude_coid="leg2-a") == pytest.approx(100.0)
    assert pending_resting_margin(exclude_coid="leg2-b") == pytest.approx(300.0)
    assert pending_resting_margin(exclude_coid="nonexistent") == pytest.approx(400.0)  # no-op


def _budget_gate_settings(total_pct):
    # abs/heat 캡 무력화 → total_margin 예산만 binding(F1 격리). single/order_notional 은 margin
    # 기준이라 본 시나리오(margin 600 < equity×0.30)에서 미발동.
    return Settings(
        max_total_margin_pct=total_pct, max_abs_notional_pct=0.0, max_portfolio_heat_pct=0.0,
    ).validate()


def _eth_used_9000_ctx():
    """used_margin=9000(ETH 3.0×3000/1) 오픈 포지션 컨텍스트."""
    from engine.execute.execution.base import Position, PositionSide
    eth = Position(symbol="ETHUSDT", quantity=3.0, entry_price=3000, leverage=1,
                   side=PositionSide.LONG, stop_loss=None)
    return RiskContext(equity=10_000, open_positions={"ETHUSDT": eth},
                       mark_prices={"ETHUSDT": 3000})


def _leg2_btc_req(coid):
    """BTC leg2 진입(new_margin=0.6×10000/10=600, SL 타이트 → per-trade risk cap 무발동)."""
    from engine.execute.execution.base import OrderRequest, OrderSide
    return OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.6, leverage=10,
                        price=10_000, stop_loss=9_990, client_order_id=coid)


def test_risk_engine_safety_net_excludes_self_reservation(tmp_path, monkeypatch):
    """F1 (R-2 마감): 평가 중인 leg2 주문이 이미 registry 에 예약(check_and_reserve=SUBMITTING
    blocking)된 상태에서, 안전망이 그 주문 자신의 pending 예약 + _new_margin 을 이중계상하던 것을
    coid 제외로 제거. quant 재계산 pin: equity 10000·pct 1.0·used 9000·leg2 margin 600
      → 수정 전 9000+600(self pending)+600(new)=10200 > 10000 오거부
      → 수정 후 9000+0(self 제외)+600(new)=9600 ≤ 10000 통과(제외 후에도 _new_margin 1회 계상)."""
    monkeypatch.setenv("CRYPTO_CORRELATION_GUARD_ENABLED", "0")   # ETH+BTC 동방향 상관 차단 격리
    _set_registry(monkeypatch, tmp_path)
    reg = get_maker_working_order_registry()
    reg.add(_working("leg2-btc", "BTCUSDT", "BUY", "10000", "0.6", leverage=10))  # margin=600
    risk = RiskEngine(_budget_gate_settings(1.0))                                  # budget 10000
    decision = risk.evaluate_order(_leg2_btc_req("leg2-btc"), _eth_used_9000_ctx())
    assert decision.allowed, decision.reasons                                     # 9600 ≤ 10000
    assert not any("total_margin_budget_cap" in r for r in decision.reasons)


def test_risk_engine_safety_net_still_counts_other_resting(tmp_path, monkeypatch):
    """F1 대조군(보수성 보존·관대화 아님): 자기-제외는 오직 평가 대상 coid 만 제거 — 다른 resting
    주문 예약은 여전히 가산되고, 평가 주문은 _new_margin 으로 정확히 1회 계상된다."""
    monkeypatch.setenv("CRYPTO_CORRELATION_GUARD_ENABLED", "0")   # ETH+BTC 동방향 상관 차단 격리
    _set_registry(monkeypatch, tmp_path)
    reg = get_maker_working_order_registry()
    reg.add(_working("leg2-other", "ETHUSDT", "BUY", "3000", "2.0", leverage=10))  # pending=600(타 주문)
    risk = RiskEngine(_budget_gate_settings(1.0))                                   # budget 10000
    # leg2-btc 는 registry 에 없음 → 제외 대상 아님 → pending=600 여전히 가산.
    # 9000(used) + 600(pending) + 600(new) = 10200 > 10000 → 차단.
    decision = risk.evaluate_order(_leg2_btc_req("leg2-btc"), _eth_used_9000_ctx())
    assert not decision.allowed
    assert any("total_margin_budget_cap" in r and "pending=600.00" in r
               for r in decision.reasons), decision.reasons


# ── ② leg 종결(FILLED/CANCELED) 후 예약 해제 ─────────────────────────────────
def test_terminal_leg_releases_reservation(tmp_path, monkeypatch):
    _set_registry(monkeypatch, tmp_path)
    reg = get_maker_working_order_registry()
    reg.add(_working("leg2-eth", "ETHUSDT", "BUY", "3000", "1.0", leverage=10))
    assert pending_resting_margin() == pytest.approx(300.0)
    reg.update("leg2-eth", status=STATUS_FILLED, executed_qty="1.0")   # 종결(흡수) → 해제
    assert pending_resting_margin() == 0.0

    reg.add(_working("leg2-xrp", "XRPUSDT", "SELL", "0.5", "1000", leverage=5))
    assert pending_resting_margin() > 0
    reg.update("leg2-xrp", status=STATUS_CANCELED)                     # 취소 → 해제
    assert pending_resting_margin() == 0.0


# ── ③(테스트③): kill 활성 → cancel pass 가 WORKING resting 취소 pin ───────────
def test_kill_switch_cancels_working_resting_in_pass(tmp_path):
    reg = MakerWorkingOrderRegistry(tmp_path / "mk.json")
    reg.add(_working("leg2-eth", "ETHUSDT", "BUY", "3000", "1.0", leverage=10))
    cancelled: list[str] = []

    def _cancel(rec):
        cancelled.append(rec.client_order_id)
        return True

    csum = run_pending_maker_cancel_pass(
        reg, cancel_order=_cancel,
        get_position_state=lambda _s: (True, "LONG", False),
        kill_block=True, now_ms=0, now_iso="2026-07-11T00:00:00+09:00")
    assert csum.cancel_requested == 1
    assert cancelled == ["leg2-eth"]
    rec = reg.get("leg2-eth")
    assert rec.status == STATUS_CANCEL_REQUESTED
    assert rec.cancel_reason == "kill_switch"


def test_no_kill_does_not_cancel_working_resting(tmp_path):
    """대조군: kill 아니고 취소 트리거 없으면 WORKING 유지(오취소 없음)."""
    reg = MakerWorkingOrderRegistry(tmp_path / "mk.json")
    reg.add(_working("leg2-eth", "ETHUSDT", "BUY", "3000", "1.0", leverage=10))
    csum = run_pending_maker_cancel_pass(
        reg, cancel_order=lambda _r: True,
        get_position_state=lambda _s: (True, "BUY", False),
        kill_block=False, now_ms=0, now_iso="2026-07-11T00:00:00+09:00")
    assert csum.cancel_requested == 0
    assert reg.get("leg2-eth").status == STATUS_WORKING


# ── ⑤ 체결→흡수 창: residual 기반 예약(과대예약 = 진입 억제 방향) ────────────
def test_partial_fill_window_reserves_residual_over_conservative(tmp_path, monkeypatch):
    _set_registry(monkeypatch, tmp_path)
    reg = get_maker_working_order_registry()
    reg.add(_working("leg2-eth", "ETHUSDT", "BUY", "3000", "1.0", executed_qty="0", leverage=10))
    # registry.executed_qty=0(폴링 갱신 전) — 실제 0.4 체결되어 오픈 포지션으로 흡수 중이어도
    # residual = orig(1.0) − 0 = 1.0 → 예약 300(체결 0.4 를 이중계상 = 과대예약, 진입 억제 = 안전).
    assert pending_resting_margin() == pytest.approx(300.0)
    # registry 가 부분체결을 반영(executed_qty=0.4) → 잔여 0.6 만 예약 = 180.
    reg.update("leg2-eth", executed_qty="0.4")
    assert pending_resting_margin() == pytest.approx(180.0)
    # 전량 체결 흡수(executed=orig) → residual 0 → 예약 0(과소예약 아님, 정확히 해제).
    reg.update("leg2-eth", executed_qty="1.0")
    assert pending_resting_margin() == 0.0
