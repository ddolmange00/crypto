"""IMP-203 Sprint 4-C — ActionExecutor 단위테스트.

Mock broker — 실제 거래소 / paper_broker 호출 X.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import pytest

from engine.learn.ai_native.action_executor import (
    ActionCounter,
    ActionExecutor,
    is_dry_run,
    journal_path,
)
from engine.learn.ai_native.schemas import LLMReviewResponse
from engine.execute.execution.base import (
    OrderFill,
    OrderRequest,
    OrderResult,
    OrderSide,
    OrderStatus,
    PositionSide,
)
from engine.risk.risk.risk_engine import RiskDecision


# ── Mock Broker / Position ─────────────────────────────────────────────────


@dataclass
class _MockPosition:
    """PositionMonitor와 호환되는 가장 작은 Position mock."""
    symbol: str
    side: PositionSide
    quantity: float
    entry_price: float
    stop_loss: float
    take_profit_1: float = 0.0
    take_profit_2: float = 0.0
    mark_price: float = 0.0
    trade_style: str = "scalp"
    initial_quantity: float = 0.0

    def __post_init__(self):
        if self.initial_quantity == 0.0:
            self.initial_quantity = self.quantity
        if self.mark_price == 0.0:
            self.mark_price = self.entry_price


class _MockBroker:
    """submit_order(req, market_price) 만 제공."""

    def __init__(self, force_status: OrderStatus = OrderStatus.FILLED):
        self._status = force_status
        self.submitted: list[OrderRequest] = []
        self.cash_balance = 10_000.0
        self.positions = {}

    def submit_order(self, req: OrderRequest, market_price: float) -> OrderResult:
        self.submitted.append(req)
        fill = None
        if self._status in (OrderStatus.FILLED, OrderStatus.PARTIALLY_FILLED):
            fill_qty = req.quantity
            if self._status == OrderStatus.PARTIALLY_FILLED:
                fill_qty = req.quantity / 2
            fill = OrderFill(
                symbol=req.symbol,
                side=req.side,
                quantity=fill_qty,
                price=market_price,
                fee=0.0,
                slippage_bps=0.0,
                timestamp=datetime.now(timezone.utc),
                realized_pnl=0.0,
            )
        return OrderResult(
            order_id="mock-1",
            status=self._status,
            request=req,
            fill=fill,
            reason=None if fill is not None else "rejected",
        )


class _RiskEngineStub:
    def __init__(self, allowed: bool = True, reason: str = "risk_block"):
        self.allowed = allowed
        self.reason = reason
        self.calls: list[tuple[OrderRequest, Any]] = []

    def get_risk_context_update(self) -> dict:
        return {"daily_pnl": 0.0, "consecutive_losses": 0}

    def evaluate_order(self, req: OrderRequest, ctx: Any) -> RiskDecision:
        self.calls.append((req, ctx))
        if self.allowed:
            return RiskDecision(True, ())
        return RiskDecision(False, (self.reason,))


def _resp(action: str, params: dict | None = None, conf: float = 0.8) -> LLMReviewResponse:
    return LLMReviewResponse(
        action=action,
        confidence=conf,
        reasoning="test",
        params=params or {},
        next_review_in_min=10,
        risk_flags=[],
        llm_model="qwen2.5:7b+llama3.1:8b",
        llm_latency_ms=6500.0,
        fallback=False,
    )


def _pos(side=PositionSide.LONG, qty=0.05, entry=67500.0, sl=66800.0, mark=68000.0, symbol="BTCUSDT") -> _MockPosition:
    return _MockPosition(
        symbol=symbol,
        side=side,
        quantity=qty,
        entry_price=entry,
        stop_loss=sl,
        take_profit_1=68500.0,
        take_profit_2=69500.0,
        mark_price=mark,
        initial_quantity=qty,
    )


# ── env ───────────────────────────────────────────────────────────────────


def test_is_dry_run_default(monkeypatch):
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    assert is_dry_run() is False


def test_is_dry_run_truthy(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_DRY_RUN", "1")
    assert is_dry_run() is True


def test_journal_path_env(monkeypatch, tmp_path):
    target = tmp_path / "ai_actions.jsonl"
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(target))
    assert journal_path() == target


# ── ActionCounter ──────────────────────────────────────────────────────────


def test_counter_inc_executed():
    c = ActionCounter()
    c.inc("ADD_PARTIAL", executed=True)
    c.inc("ADD_PARTIAL", executed=True)
    c.inc("HOLD", executed=True)
    snap = c.snapshot()
    assert snap["ADD_PARTIAL"] == 2
    assert snap["HOLD"] == 1


def test_counter_inc_skipped():
    c = ActionCounter()
    c.inc("FULL_EXIT", executed=False)
    snap = c.snapshot()
    assert snap["FULL_EXIT_skipped"] == 1
    assert "FULL_EXIT" not in snap


def test_counter_reset():
    c = ActionCounter()
    c.inc("HOLD", executed=True)
    c.reset()
    assert c.snapshot() == {}


# ── HOLD ──────────────────────────────────────────────────────────────────


def test_hold_noop(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    broker = _MockBroker()
    ex = ActionExecutor(broker, kill_switch_check=lambda action: False)
    result = ex.execute(_resp("HOLD"), _pos())
    assert result.executed is True
    assert result.success is True
    assert result.reason == "ok"
    assert broker.submitted == []  # 발주 X
    assert ex.counter.snapshot()["HOLD"] == 1


def test_kill_blocks_fail_direction_on_check_error():
    """Codex sweep 2026-06-07: kill_switch 체크 자체가 터지면 entry-like 는 fail-CLOSED(차단),
    exit-like 는 fail-OPEN(허용). 과거 무조건 False(fail-OPEN)로 kill 활성에도 신규진입이 새던 구멍."""
    def _throwing(action):
        raise RuntimeError("kill check boom")
    ex = ActionExecutor(_MockBroker(), kill_switch_check=_throwing)
    # entry-like → fail-CLOSED (차단 — 신규리스크 금지)
    assert ex._kill_blocks("ADD_PARTIAL") is True
    assert ex._kill_blocks("HEDGE_SMALL") is True
    # exit-like → fail-OPEN (허용 — 리스크감축 청산은 막지 않음)
    assert ex._kill_blocks("PARTIAL_EXIT") is False
    assert ex._kill_blocks("FULL_EXIT") is False
    # kill-switch 무관 액션 → False(기존과 동일)
    assert ex._kill_blocks("HOLD") is False


# ── TIGHTEN_SL ────────────────────────────────────────────────────────────


def test_tighten_sl_updates_position(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    pos = _pos(sl=66800.0)
    ex = ActionExecutor(_MockBroker(), kill_switch_check=lambda action: False)
    result = ex.execute(_resp("TIGHTEN_SL", {"new_sl": 67200.0}), pos, current_price=68000.0)
    assert result.success is True
    assert pos.stop_loss == 67200.0
    assert result.broker_meta["old_sl"] == 66800.0


def test_tighten_sl_missing_new_sl(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    ex = ActionExecutor(_MockBroker(), kill_switch_check=lambda action: False)
    result = ex.execute(_resp("TIGHTEN_SL", {}), _pos())
    assert result.success is False
    assert result.reason == "missing_new_sl"


def test_tighten_sl_retreat_blocked_long(monkeypatch, tmp_path):
    """IMP-330 S1-1: long TIGHTEN 인데 new_sl < 현재 SL(후퇴)이면 거부 + SL 불변.
    stale 제안이 trailing 으로 조여진 보호선을 되돌리는 사고(stale retreat) 방지."""
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    pos = _pos(sl=66800.0)  # long
    ex = ActionExecutor(_MockBroker(), kill_switch_check=lambda action: False)
    result = ex.execute(_resp("TIGHTEN_SL", {"new_sl": 66000.0}), pos, current_price=68000.0)  # 후퇴(SL 낮춤)
    assert result.success is False
    assert result.reason == "tighten_retreat_blocked"
    assert pos.stop_loss == 66800.0  # 보호선 불변


def test_tighten_sl_advance_still_allowed(monkeypatch, tmp_path):
    """정상 조임(long new_sl > 현재 SL)은 그대로 허용 — no-retreat 가드가 조임을 막지 않음."""
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    pos = _pos(sl=66800.0)
    ex = ActionExecutor(_MockBroker(), kill_switch_check=lambda action: False)
    result = ex.execute(_resp("TIGHTEN_SL", {"new_sl": 67200.0}), pos, current_price=68000.0)  # 조임(SL 올림)
    assert result.success is True
    assert pos.stop_loss == 67200.0


# ── TIGHTEN_SL wrong-side-of-live-price 가드 (Codex 2026-06-08 S1) ─────────


def test_tighten_sl_wrong_side_long_rejected(monkeypatch, tmp_path):
    """LONG: new_sl 가 현재가 *위*(즉시 청산되는 쪽)면 거부 + SL 불변. malformed LLM 값이
    IMP-330(old_sl 기준 retreat) 가드를 통과해 즉시 강제청산 유발하는 것 차단."""
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    pos = _pos(side=PositionSide.LONG, sl=66800.0)  # 현재가 68000
    ex = ActionExecutor(_MockBroker(), kill_switch_check=lambda action: False)
    # new_sl=68500 > 현재가 68000 (롱 SL 이 현재가 위 = 다음 틱 즉시 청산). old_sl 66800 대비론 '조임'.
    result = ex.execute(_resp("TIGHTEN_SL", {"new_sl": 68500.0}), pos, current_price=68000.0)
    assert result.success is False
    assert result.broker_meta.get("reason") == "sl_wrong_side_of_price"
    assert pos.stop_loss == 66800.0  # 불변


def test_tighten_sl_wrong_side_short_rejected(monkeypatch, tmp_path):
    """SHORT: new_sl 가 현재가 *아래*면 거부."""
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    pos = _pos(side=PositionSide.SHORT, sl=68200.0, mark=67000.0)  # 현재가 67000
    ex = ActionExecutor(_MockBroker(), kill_switch_check=lambda action: False)
    # new_sl=66500 < 현재가 67000 (숏 SL 이 현재가 아래 = 즉시 청산). old_sl 68200 대비론 '조임'(하향).
    result = ex.execute(_resp("TIGHTEN_SL", {"new_sl": 66500.0}), pos, current_price=67000.0)
    assert result.success is False
    assert result.broker_meta.get("reason") == "sl_wrong_side_of_price"
    assert pos.stop_loss == 68200.0


def test_tighten_sl_no_live_price_rejected(monkeypatch, tmp_path):
    """current_price 미제공(검증된 live mark 없음) → side 검증 불가 → fail-closed 거부."""
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    pos = _pos(side=PositionSide.LONG, sl=66800.0)
    ex = ActionExecutor(_MockBroker(), kill_switch_check=lambda action: False)
    result = ex.execute(_resp("TIGHTEN_SL", {"new_sl": 67200.0}), pos)  # current_price 없음
    assert result.success is False
    assert result.broker_meta.get("reason") == "sl_no_live_price"
    assert pos.stop_loss == 66800.0


def test_tighten_sl_valid_side_applies(monkeypatch, tmp_path):
    """정상: 롱 new_sl 가 현재가 아래(entry 위여도 OK=break-even+ 트레일)면 적용."""
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    pos = _pos(side=PositionSide.LONG, entry=67500.0, sl=66800.0, mark=68000.0)
    ex = ActionExecutor(_MockBroker(), kill_switch_check=lambda action: False)
    # new_sl=67700: entry(67500) 위지만 현재가(68000) 아래 = 유효한 break-even+ 트레일.
    result = ex.execute(_resp("TIGHTEN_SL", {"new_sl": 67700.0}), pos, current_price=68000.0)
    assert result.success is True
    assert pos.stop_loss == 67700.0


def test_add_partial_wrong_side_sl_skipped_addon_proceeds(monkeypatch, tmp_path):
    """ADD_PARTIAL: wrong-side new_sl 는 SL 만 미적용(기존 SL 유지), add-on 주문은 진행."""
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    broker = _MockBroker()
    pos = _pos(side=PositionSide.LONG, entry=67500.0, sl=66800.0, mark=68000.0)
    ex = ActionExecutor(broker, kill_switch_check=lambda a: False, risk_engine=_RiskEngineStub())
    # new_sl=68500 > 현재가 68000 = wrong-side. old_sl 66800 대비론 조임이라 retreat 가드 통과.
    result = ex.execute(
        _resp("ADD_PARTIAL", {"addon_qty_ratio": 0.5, "new_sl": 68500.0}),
        pos, current_price=68000.0,
    )
    assert result.success is True            # add-on 자체는 진행
    assert len(broker.submitted) == 1
    assert pos.stop_loss == 66800.0          # SL 은 기존값 유지(wrong-side 미적용)
    assert result.broker_meta.get("new_sl_apply_reason") == "wrong_side_of_price_skipped"


# ── EXTEND_HORIZON / DOWNGRADE_HORIZON ────────────────────────────────────


def test_extend_horizon_swing(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    pos = _pos()
    ex = ActionExecutor(_MockBroker(), kill_switch_check=lambda action: False)
    result = ex.execute(_resp("EXTEND_HORIZON", {"new_tp2": 70000.0}), pos)
    assert result.success is True
    assert pos.take_profit_2 == 70000.0
    assert pos.trade_style == "day"   # S4: scalp→day(한 칸 사다리, 구식 2칸 →swing 폐기)


def test_downgrade_horizon_scalp(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    pos = _pos()
    pos.trade_style = "swing"
    ex = ActionExecutor(_MockBroker(), kill_switch_check=lambda action: False)
    result = ex.execute(_resp("DOWNGRADE_HORIZON", {"new_tp1": 68200.0}), pos)
    assert result.success is True
    assert pos.take_profit_1 == 68200.0
    assert pos.trade_style == "day"   # S4: swing→day(한 칸 사다리, 구식 2칸 →scalp 폐기)


# ── TRAIL ─────────────────────────────────────────────────────────────────


def test_trail_loose_sets_attr(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    pos = _pos()
    ex = ActionExecutor(_MockBroker(), kill_switch_check=lambda action: False)
    result = ex.execute(_resp("TRAIL_LOOSE", {"trail_atr_mult": 4.0}), pos)
    assert result.success is True
    assert getattr(pos, "trail_atr_mult") == 4.0
    assert result.broker_meta["mode"] == "TRAIL_LOOSE"


# ── ADD_PARTIAL ────────────────────────────────────────────────────────────


def test_add_partial_submits_market_buy(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    broker = _MockBroker(OrderStatus.FILLED)
    pos = _pos(qty=0.05)  # initial_quantity=0.05
    risk = _RiskEngineStub()
    ex = ActionExecutor(broker, kill_switch_check=lambda action: False, risk_engine=risk)
    result = ex.execute(_resp("ADD_PARTIAL", {"addon_qty_ratio": 0.5}), pos)
    assert result.success is True
    assert len(broker.submitted) == 1
    assert len(risk.calls) == 1
    req = broker.submitted[0]
    assert req.side == OrderSide.BUY
    assert req.quantity == 0.025  # 0.5 * 0.05
    assert req.reduce_only is False


def test_add_partial_disabled_by_env(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "0")  # default ON(2026-07-09) → 명시 OFF 로 disabled 검증
    broker = _MockBroker(OrderStatus.FILLED)
    risk = _RiskEngineStub()
    ex = ActionExecutor(broker, kill_switch_check=lambda action: False, risk_engine=risk)
    result = ex.execute(_resp("ADD_PARTIAL", {"addon_qty_ratio": 0.5}), _pos())
    assert result.success is False
    assert result.reason == "addon_disabled"
    assert risk.calls == []
    assert broker.submitted == []


def test_add_partial_blocked_when_thesis_invalidated(monkeypatch, tmp_path):
    """⭐P3 anti-martingale(gap-audit 2026-06-30): 가격이 구조 무효화선 너머(테제 死)면 LLM ADD_PARTIAL 거부 —
    죽은 테제 물타기 차단(P3 불변식#3). P3 사전계획 ladder 외 LLM ADD 경로의 마틴게일 누수 봉합."""
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    broker = _MockBroker(OrderStatus.FILLED)
    pos = _pos(side=PositionSide.LONG, entry=67500.0, mark=66000.0)
    pos.scenario_type = "mean_reversion"
    pos.structural_invalidation = 66500.0   # long 무효화선; current_price 66000 < 66500 = breach=테제 死
    ex = ActionExecutor(broker, kill_switch_check=lambda action: False, risk_engine=_RiskEngineStub())
    result = ex.execute(_resp("ADD_PARTIAL", {"addon_qty_ratio": 0.5}), pos, current_price=66000.0)
    assert result.success is False
    assert "thesis_invalidated_no_addon" in result.reason
    assert broker.submitted == []   # 발주 자체 차단


def test_add_partial_allowed_when_thesis_alive(monkeypatch, tmp_path):
    """대조: 가격이 무효화선 위(테제 생존)면 ADD_PARTIAL 정상 진행(과차단 회귀가드)."""
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    broker = _MockBroker(OrderStatus.FILLED)
    pos = _pos(side=PositionSide.LONG, entry=67500.0, mark=68000.0)
    pos.scenario_type = "mean_reversion"
    pos.structural_invalidation = 66500.0   # current_price 68000 > 66500 = 테제 생존
    ex = ActionExecutor(broker, kill_switch_check=lambda action: False, risk_engine=_RiskEngineStub())
    result = ex.execute(_resp("ADD_PARTIAL", {"addon_qty_ratio": 0.5}), pos, current_price=68000.0)
    assert result.success is True
    assert len(broker.submitted) == 1


def test_add_partial_partial_fill_counts_success(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    broker = _MockBroker(OrderStatus.PARTIALLY_FILLED)
    pos = _pos(qty=0.05)
    risk = _RiskEngineStub()
    ex = ActionExecutor(broker, kill_switch_check=lambda action: False, risk_engine=risk)
    result = ex.execute(_resp("ADD_PARTIAL", {"addon_qty_ratio": 0.5}), pos)
    assert result.success is True
    assert result.broker_meta["partial_fill"] is True
    assert result.broker_meta["executed_qty"] == pytest.approx(0.0125)
    assert result.broker_meta["remaining_qty"] == pytest.approx(0.0125)
    assert pos.pyramid_legs == 1


def test_add_partial_new_without_fill_is_not_success(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    broker = _MockBroker(OrderStatus.NEW)
    risk = _RiskEngineStub()
    ex = ActionExecutor(broker, kill_switch_check=lambda action: False, risk_engine=risk)
    result = ex.execute(_resp("ADD_PARTIAL", {"addon_qty_ratio": 0.5}), _pos())
    assert result.success is False
    assert result.reason == "order_pending_no_fill"
    assert result.broker_meta["order_status"] == "new"


def test_add_partial_new_sl_retreat_blocked(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    broker = _MockBroker()
    risk = _RiskEngineStub()
    ex = ActionExecutor(broker, kill_switch_check=lambda action: False, risk_engine=risk)
    result = ex.execute(
        _resp("ADD_PARTIAL", {"addon_qty_ratio": 0.5, "new_sl": 66000.0}),
        _pos(sl=66800.0),
    )
    assert result.success is False
    assert result.reason == "sl_retreat_blocked"
    assert broker.submitted == []


# ── ADD_PARTIAL post-call SL write-back no-retreat (codex-safety 2026-06-04 S1 / IMP-ADDON-SLWB) ──


class _TighteningBroker(_MockBroker):
    """submit_order(=_call_broker REST 창) 동안 공유 Position.stop_loss 를 보호방향으로 ratchet.

    position_monitor(breakeven_r/chandelier/pre_tp_profit_trail)가 add-on 의 broker REST
    in-flight 중 같은 객체 SL 을 더 타이트하게 당기는 TOCTOU 를 결정적으로 재현한다.
    """

    def __init__(self, position, tighten_to, force_status: OrderStatus = OrderStatus.FILLED):
        super().__init__(force_status)
        self._position = position
        self._tighten_to = tighten_to

    def submit_order(self, req: OrderRequest, market_price: float) -> OrderResult:
        self._position.stop_loss = self._tighten_to  # REST 창 중 monitor tighten
        return super().submit_order(req, market_price)


class _SpyTradeLogger:
    """merge_addon_entry 호출 kwargs 캡처 — effective SL 기록 검증용."""

    def __init__(self):
        self.merged: list[dict] = []

    def merge_addon_entry(self, **kwargs):
        self.merged.append(kwargs)
        return "spy-id"


def _addon_env(monkeypatch, tmp_path, *, guard: str = "1"):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_ADDON_SL_WRITEBACK_GUARD_ENABLED", guard)
    # 조기-SL 가드는 별건 → 이 테스트는 post-call 가드만 격리(legacy=항상 허용)로 고정.
    monkeypatch.setenv("CRYPTO_EARLY_SL_GUARD_ENABLED", "0")
    # IMP-SLLOCK(base.Position.set_stop_loss, 별 IMP·독립 플래그)은 하위 레이어 → 이 회귀는
    # IMP-ADDON-SLWB 레이어만 격리 검증하므로 OFF 로 핀(else 분기=직접 write). lock 의 no-retreat
    # SSOT 검증은 IMP-SLLOCK 자체 테스트 담당(계층 분리). default ON 이므로 명시적으로 OFF.
    monkeypatch.setenv("CRYPTO_SL_MUTATION_LOCK_ENABLED", "0")


def test_add_partial_post_call_sl_retreat_blocked_long(monkeypatch, tmp_path):
    """LONG: REST 창 중 monitor 가 SL 을 new_sl 보다 더 타이트하게 올리면, post-call write 가
    new_sl(느슨)을 되써서 후퇴시키지 않고 현재(더 타이트한) SL 을 유지한다."""
    _addon_env(monkeypatch, tmp_path)
    pos = _pos(side=PositionSide.LONG, qty=0.05, entry=67500.0, sl=66800.0, mark=68000.0)
    # new_sl=67000 (현재 66800 대비 조임=pre-call 통과). REST 창 중 monitor 가 67300 으로 더 조임.
    broker = _TighteningBroker(pos, tighten_to=67300.0)
    ex = ActionExecutor(broker, kill_switch_check=lambda a: False, risk_engine=_RiskEngineStub())
    result = ex.execute(_resp("ADD_PARTIAL", {"addon_qty_ratio": 0.5, "new_sl": 67000.0}), pos, current_price=68000.0)
    assert result.success is True
    assert len(broker.submitted) == 1                      # add-on 주문 자체는 정상 체결
    assert pos.stop_loss == 67300.0                         # 후퇴 안 함 — 더 타이트한 현재값 유지
    assert result.broker_meta["new_sl_apply_reason"] == "post_call_retreat_skipped"
    assert result.broker_meta["new_sl_applied"] is None


def test_add_partial_post_call_sl_retreat_blocked_short(monkeypatch, tmp_path):
    """SHORT: REST 창 중 monitor 가 SL 을 new_sl 보다 더 타이트하게 내리면 후퇴 차단."""
    _addon_env(monkeypatch, tmp_path)
    pos = _pos(side=PositionSide.SHORT, qty=0.05, entry=67500.0, sl=68200.0, mark=67000.0)
    # new_sl=68000 (현재 68200 대비 조임=하향=pre-call 통과). REST 창 중 monitor 가 67700 으로 더 조임.
    broker = _TighteningBroker(pos, tighten_to=67700.0)
    ex = ActionExecutor(broker, kill_switch_check=lambda a: False, risk_engine=_RiskEngineStub())
    result = ex.execute(_resp("ADD_PARTIAL", {"addon_qty_ratio": 0.5, "new_sl": 68000.0}), pos, current_price=67000.0)
    assert result.success is True
    assert pos.stop_loss == 67700.0                         # 후퇴 안 함
    assert result.broker_meta["new_sl_apply_reason"] == "post_call_retreat_skipped"
    assert result.broker_meta["new_sl_applied"] is None


def test_add_partial_post_call_sl_normal_update_applied_long(monkeypatch, tmp_path):
    """LONG: REST 창 중 동시 변경이 없으면 정상 추매 SL 조임은 그대로 적용된다(회귀 방지)."""
    _addon_env(monkeypatch, tmp_path)
    pos = _pos(side=PositionSide.LONG, qty=0.05, entry=67500.0, sl=66800.0, mark=68000.0)
    broker = _MockBroker(OrderStatus.FILLED)                # SL 변이 없음
    ex = ActionExecutor(broker, kill_switch_check=lambda a: False, risk_engine=_RiskEngineStub())
    result = ex.execute(_resp("ADD_PARTIAL", {"addon_qty_ratio": 0.5, "new_sl": 67000.0}), pos, current_price=68000.0)
    assert result.success is True
    assert pos.stop_loss == 67000.0                         # 정상 조임 적용
    assert result.broker_meta["new_sl_applied"] == 67000.0


def test_add_partial_post_call_sl_normal_update_applied_short(monkeypatch, tmp_path):
    """SHORT: 동시 변경 없을 때 정상 추매 SL 조임 적용."""
    _addon_env(monkeypatch, tmp_path)
    pos = _pos(side=PositionSide.SHORT, qty=0.05, entry=67500.0, sl=68200.0, mark=67000.0)
    broker = _MockBroker(OrderStatus.FILLED)
    ex = ActionExecutor(broker, kill_switch_check=lambda a: False, risk_engine=_RiskEngineStub())
    result = ex.execute(_resp("ADD_PARTIAL", {"addon_qty_ratio": 0.5, "new_sl": 68000.0}), pos, current_price=67000.0)
    assert result.success is True
    assert pos.stop_loss == 68000.0
    assert result.broker_meta["new_sl_applied"] == 68000.0


def test_add_partial_post_call_guard_off_legacy_overwrite(monkeypatch, tmp_path):
    """guard OFF: 롤백 경로 — REST 창 중 tighten 됐어도 기존 무조건 덮어쓰기(후퇴 허용=legacy)."""
    _addon_env(monkeypatch, tmp_path, guard="0")
    pos = _pos(side=PositionSide.LONG, qty=0.05, entry=67500.0, sl=66800.0, mark=68000.0)
    broker = _TighteningBroker(pos, tighten_to=67300.0)
    ex = ActionExecutor(broker, kill_switch_check=lambda a: False, risk_engine=_RiskEngineStub())
    result = ex.execute(_resp("ADD_PARTIAL", {"addon_qty_ratio": 0.5, "new_sl": 67000.0}), pos, current_price=68000.0)
    assert result.success is True
    assert pos.stop_loss == 67000.0                         # legacy: new_sl 로 덮어씀(후퇴)
    assert result.broker_meta["new_sl_applied"] == 67000.0


def test_add_partial_post_call_skip_logs_effective_sl_to_trade_logger(monkeypatch, tmp_path):
    """skip 시 trade_logger 에 pre-call new_sl(느슨) 이 아니라 effective(현재 더 타이트한) SL 기록."""
    _addon_env(monkeypatch, tmp_path)
    pos = _pos(side=PositionSide.LONG, qty=0.05, entry=67500.0, sl=66800.0, mark=68000.0)
    broker = _TighteningBroker(pos, tighten_to=67300.0)
    spy = _SpyTradeLogger()
    ex = ActionExecutor(
        broker, kill_switch_check=lambda a: False, risk_engine=_RiskEngineStub(),
        trade_logger=spy,
    )
    result = ex.execute(_resp("ADD_PARTIAL", {"addon_qty_ratio": 0.5, "new_sl": 67000.0}), pos, current_price=68000.0)
    assert result.success is True
    assert len(spy.merged) == 1
    assert spy.merged[0]["stop_loss"] == 67300.0            # effective(현재값), not 67000(제안값)


def test_add_partial_no_new_sl_logs_current_sl_to_trade_logger(monkeypatch, tmp_path):
    """new_sl 없는 추매: REST 창 중 monitor 가 SL 을 조이면 trade_logger 는 pre-call(느슨)이 아니라
    현재(조여진) SL 을 기록해야 한다(codex S2 #4 — stale 전파 차단)."""
    _addon_env(monkeypatch, tmp_path)
    pos = _pos(side=PositionSide.LONG, qty=0.05, entry=67500.0, sl=66800.0, mark=68000.0)
    broker = _TighteningBroker(pos, tighten_to=67300.0)     # REST 창 중 monitor tighten 모사
    spy = _SpyTradeLogger()
    ex = ActionExecutor(
        broker, kill_switch_check=lambda a: False, risk_engine=_RiskEngineStub(),
        trade_logger=spy,
    )
    result = ex.execute(_resp("ADD_PARTIAL", {"addon_qty_ratio": 0.5}), pos)  # new_sl 없음
    assert result.success is True
    assert pos.stop_loss == 67300.0                         # action_executor 는 SL 미변경(monitor 값 유지)
    assert len(spy.merged) == 1
    assert spy.merged[0]["stop_loss"] == 67300.0            # 현재값 기록(pre-call 66800 아님)


def test_add_partial_short_position_sells(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    broker = _MockBroker()
    pos = _pos(side=PositionSide.SHORT, qty=0.1)
    ex = ActionExecutor(
        broker,
        kill_switch_check=lambda action: False,
        risk_engine=_RiskEngineStub(),
    )
    ex.execute(_resp("ADD_PARTIAL", {"addon_qty_ratio": 0.3}), pos)
    assert broker.submitted[0].side == OrderSide.SELL


def test_major_add_partial_low_confidence_blocked_before_risk(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    broker = _MockBroker()
    risk = _RiskEngineStub()
    ex = ActionExecutor(
        broker,
        kill_switch_check=lambda action: False,
        risk_engine=risk,
    )
    result = ex.execute(
        _resp("ADD_PARTIAL", {"addon_qty_ratio": 0.3}, conf=0.70),
        _pos(symbol="ETHUSDT"),
    )
    assert result.success is False
    assert result.reason == "tier_policy:major_alt:confidence_below_floor:ADD_PARTIAL:0.70<0.75"
    assert result.broker_meta["min_confidence"] == 0.75
    assert risk.calls == []
    assert broker.submitted == []


def test_major_add_partial_at_confidence_floor_reaches_risk(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    broker = _MockBroker()
    risk = _RiskEngineStub()
    ex = ActionExecutor(
        broker,
        kill_switch_check=lambda action: False,
        risk_engine=risk,
    )
    result = ex.execute(
        _resp("ADD_PARTIAL", {"addon_qty_ratio": 0.3}, conf=0.75),
        _pos(symbol="ETHUSDT"),
    )
    assert result.success is True
    assert len(risk.calls) == 1
    assert len(broker.submitted) == 1


def test_add_partial_zero_qty_fails(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    broker = _MockBroker()
    ex = ActionExecutor(broker, kill_switch_check=lambda action: False)
    result = ex.execute(_resp("ADD_PARTIAL", {"addon_qty_ratio": 0.0}), _pos())
    assert result.success is False
    assert result.reason == "addon_qty_zero"


def test_add_partial_risk_rejection_does_not_submit(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    broker = _MockBroker()
    ex = ActionExecutor(
        broker,
        kill_switch_check=lambda action: False,
        risk_engine=_RiskEngineStub(allowed=False, reason="too_much_risk"),
    )
    result = ex.execute(_resp("ADD_PARTIAL", {"addon_qty_ratio": 0.5}), _pos())
    assert result.success is False
    assert "too_much_risk" in result.reason
    assert broker.submitted == []


def test_small_alt_add_partial_blocked_by_tier_policy(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    broker = _MockBroker()
    ex = ActionExecutor(
        broker,
        kill_switch_check=lambda action: False,
        risk_engine=_RiskEngineStub(),
    )
    result = ex.execute(
        _resp("ADD_PARTIAL", {"addon_qty_ratio": 0.5}),
        _pos(symbol="DOGEUSDT"),
    )
    assert result.success is False
    assert "tier_policy:small_alt:add_partial_disabled" in result.reason
    assert broker.submitted == []


def test_btc_add_partial_ratio_is_capped_by_policy(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    broker = _MockBroker()
    ex = ActionExecutor(
        broker,
        kill_switch_check=lambda action: False,
        risk_engine=_RiskEngineStub(),
    )
    result = ex.execute(_resp("ADD_PARTIAL", {"addon_qty_ratio": 0.9}), _pos(qty=0.10))
    assert result.success is True
    assert broker.submitted[0].quantity == 0.05
    assert "policy_adjustment" in result.broker_meta


def test_order_action_without_risk_engine_rejected(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    broker = _MockBroker()
    ex = ActionExecutor(broker, kill_switch_check=lambda action: False)
    result = ex.execute(_resp("ADD_PARTIAL", {"addon_qty_ratio": 0.5}), _pos())
    assert result.success is False
    assert result.reason == "risk_engine_missing"
    assert broker.submitted == []


# ── PARTIAL_EXIT / FULL_EXIT ──────────────────────────────────────────────


def test_partial_exit_reduce_only(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    broker = _MockBroker()
    pos = _pos(side=PositionSide.LONG, qty=0.10)
    ex = ActionExecutor(
        broker,
        kill_switch_check=lambda action: False,
        risk_engine=_RiskEngineStub(),
    )
    ex.execute(_resp("PARTIAL_EXIT", {"exit_ratio": 0.4}), pos)
    req = broker.submitted[0]
    assert req.side == OrderSide.SELL
    assert req.quantity == 0.04
    assert req.reduce_only is True


def test_full_exit_uses_position_qty(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    broker = _MockBroker()
    pos = _pos(side=PositionSide.SHORT, qty=0.123)
    ex = ActionExecutor(
        broker,
        kill_switch_check=lambda action: False,
        risk_engine=_RiskEngineStub(),
    )
    ex.execute(_resp("FULL_EXIT"), pos)
    req = broker.submitted[0]
    assert req.side == OrderSide.BUY  # SHORT 청산
    assert req.quantity == 0.123
    assert req.reduce_only is True


# ── HEDGE_SMALL ────────────────────────────────────────────────────────────


def test_hedge_small_opposite_side(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    broker = _MockBroker()
    pos = _pos(side=PositionSide.LONG, qty=0.10)
    ex = ActionExecutor(
        broker,
        kill_switch_check=lambda action: False,
        risk_engine=_RiskEngineStub(),
    )
    ex.execute(_resp("HEDGE_SMALL", {"hedge_qty_ratio": 0.3}), pos)
    req = broker.submitted[0]
    assert req.side == OrderSide.SELL
    assert req.quantity == 0.03  # 0.3 * 0.10
    assert req.reduce_only is False  # 헷지는 별도 포지션


# ── dry-run ────────────────────────────────────────────────────────────────


def test_dry_run_does_not_submit(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.setenv("CRYPTO_AINC_DRY_RUN", "1")
    broker = _MockBroker()
    ex = ActionExecutor(broker, kill_switch_check=lambda action: False)
    result = ex.execute(_resp("ADD_PARTIAL", {"addon_qty_ratio": 0.5}), _pos())
    assert result.dry_run is True
    assert result.executed is False
    assert result.reason == "dry_run"
    assert broker.submitted == []   # 발주 X
    assert ex.counter.snapshot()["ADD_PARTIAL_skipped"] == 1


# ── kill-switch ───────────────────────────────────────────────────────────


def test_kill_switch_blocks_entry_actions(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    broker = _MockBroker()
    # ADD_PARTIAL 만 차단하는 mock
    blocking_check = lambda action: action in ("ADD_PARTIAL", "HEDGE_SMALL")
    ex = ActionExecutor(broker, kill_switch_check=blocking_check)
    result = ex.execute(_resp("ADD_PARTIAL", {"addon_qty_ratio": 0.5}), _pos())
    assert result.executed is False
    assert result.reason == "kill_switch_blocked"
    assert broker.submitted == []


def test_kill_switch_allows_hold(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    # HOLD 는 kill_switch 무관
    blocking_check = lambda action: True
    ex = ActionExecutor(_MockBroker(), kill_switch_check=blocking_check)
    # check 함수가 True 반환 — HOLD 도 차단
    result = ex.execute(_resp("HOLD"), _pos())
    assert result.reason == "kill_switch_blocked"


# ── broker reject ─────────────────────────────────────────────────────────


def test_broker_reject_returns_failure(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    broker = _MockBroker(force_status=OrderStatus.REJECTED)
    ex = ActionExecutor(
        broker,
        kill_switch_check=lambda action: False,
        risk_engine=_RiskEngineStub(),
    )
    result = ex.execute(_resp("FULL_EXIT"), _pos())
    assert result.success is False
    assert result.broker_meta["order_status"] == "rejected"


def test_broker_raises_caught(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)

    class _RaisingBroker:
        def submit_order(self, req, mp):
            raise RuntimeError("boom")

    rb = _RaisingBroker()
    rb.cash_balance = 10_000.0
    rb.positions = {}
    ex = ActionExecutor(
        rb,
        kill_switch_check=lambda action: False,
        risk_engine=_RiskEngineStub(),
    )
    result = ex.execute(_resp("FULL_EXIT"), _pos())
    assert result.success is False
    assert "broker_exception" in result.reason or "error" in result.broker_meta


# ── Journal ────────────────────────────────────────────────────────────────


def test_journal_records_decision(monkeypatch, tmp_path):
    journal = tmp_path / "ai_actions.jsonl"
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(journal))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    broker = _MockBroker()
    ex = ActionExecutor(broker, kill_switch_check=lambda action: False)
    resp = _resp("TIGHTEN_SL", {"new_sl": 67200.0}, conf=0.78)
    resp.context_meta["regime_metadata"] = {
        "current": "trend_up",
        "changed": True,
        "change_type": "range_to_trend",
    }
    ex.execute(resp, _pos(sl=66800.0), current_price=68000.0)
    assert journal.exists()
    lines = journal.read_text().strip().split("\n")
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record["action"] == "TIGHTEN_SL"
    assert record["symbol"] == "BTCUSDT"
    assert record["confidence"] == 0.78
    assert record["success"] is True
    assert record["context_meta"]["regime_metadata"]["current"] == "trend_up"


def test_journal_fail_soft(monkeypatch, tmp_path):
    """journal 경로 쓰기 실패 — 예외 전파 X."""
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", "/nonexistent_dir_xyz/abc/123.jsonl")
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    broker = _MockBroker()
    ex = ActionExecutor(broker, kill_switch_check=lambda action: False)
    # 예외 발생 X — 정상 처리
    result = ex.execute(_resp("HOLD"), _pos())
    assert result.executed is True


# ── 통합 시나리오 ──────────────────────────────────────────────────────────


def test_fallback_response_still_journaled(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    resp = LLMReviewResponse(
        action="HOLD", confidence=0.0, reasoning="fallback",
        params={}, next_review_in_min=5, risk_flags=["llm_dual_fail"],
        llm_model="", llm_latency_ms=0.0, fallback=True,
    )
    ex = ActionExecutor(_MockBroker(), kill_switch_check=lambda action: False)
    result = ex.execute(resp, _pos())
    assert result.fallback is True
    j = (tmp_path / "j.jsonl").read_text()
    record = json.loads(j.strip().split("\n")[0])
    assert record["fallback"] is True
    assert "llm_dual_fail" in record["risk_flags"]


# ── IMP-316: opener join 키(pair_id/decision_id) linkage ────────────────────


class _StubTradeLogger:
    """active_opener_keys 만 제공하는 최소 trade_logger 스텁."""

    def __init__(self, keys=None, raises=False):
        self._keys = keys or {}
        self._raises = raises
        self.calls = []

    def active_opener_keys(self, symbol, direction):
        self.calls.append((symbol, direction))
        if self._raises:
            raise RuntimeError("boom")
        return dict(self._keys)


def _read_first_record(tmp_path):
    j = (tmp_path / "j.jsonl").read_text()
    return json.loads(j.strip().split("\n")[0])


def test_imp316_link_keys_written_default_on(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_ACTION_LINK_ENABLED", raising=False)  # default ON
    tl = _StubTradeLogger(keys={"pair_id": "abc123", "decision_id": "dec999"})
    ex = ActionExecutor(_MockBroker(), kill_switch_check=lambda action: False, trade_logger=tl)
    ex.execute(_resp("HOLD"), _pos(symbol="BTCUSDT", side=PositionSide.LONG))
    rec = _read_first_record(tmp_path)
    assert rec["pair_id"] == "abc123"
    assert rec["decision_id"] == "dec999"
    # active_opener_keys 는 (symbol, direction="LONG") 로 호출
    assert tl.calls == [("BTCUSDT", "LONG")]


def test_imp316_short_direction_passed(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    tl = _StubTradeLogger(keys={"pair_id": "p1", "decision_id": "d1"})
    ex = ActionExecutor(_MockBroker(), kill_switch_check=lambda action: False, trade_logger=tl)
    ex.execute(_resp("HOLD"), _pos(symbol="ETHUSDT", side=PositionSide.SHORT))
    assert tl.calls == [("ETHUSDT", "SHORT")]


def test_imp316_flag_off_no_keys(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.setenv("CRYPTO_AINC_ACTION_LINK_ENABLED", "0")
    tl = _StubTradeLogger(keys={"pair_id": "abc123", "decision_id": "dec999"})
    ex = ActionExecutor(_MockBroker(), kill_switch_check=lambda action: False, trade_logger=tl)
    ex.execute(_resp("HOLD"), _pos())
    rec = _read_first_record(tmp_path)
    assert "pair_id" not in rec
    assert "decision_id" not in rec
    assert tl.calls == []  # 플래그 OFF → 조회조차 안 함


def test_imp316_no_trade_logger_failsoft(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    # trade_logger 미주입 → 키 없이 정상 기록(크래시 X)
    ex = ActionExecutor(_MockBroker(), kill_switch_check=lambda action: False)
    result = ex.execute(_resp("HOLD"), _pos())
    assert result.executed is True
    rec = _read_first_record(tmp_path)
    assert "pair_id" not in rec


def test_imp316_active_opener_keys_raises_failsoft(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    tl = _StubTradeLogger(raises=True)
    ex = ActionExecutor(_MockBroker(), kill_switch_check=lambda action: False, trade_logger=tl)
    result = ex.execute(_resp("HOLD"), _pos())
    # active_opener_keys 예외 → fail-soft, 액션은 정상 기록
    assert result.executed is True
    rec = _read_first_record(tmp_path)
    assert "pair_id" not in rec


def test_imp316_partial_keys_only_present_written(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    # decision_id 없는 opener (구 레코드) → pair_id 만 기록, decision_id 키 없음
    tl = _StubTradeLogger(keys={"pair_id": "p1", "decision_id": None})
    ex = ActionExecutor(_MockBroker(), kill_switch_check=lambda action: False, trade_logger=tl)
    ex.execute(_resp("HOLD"), _pos())
    rec = _read_first_record(tmp_path)
    assert rec["pair_id"] == "p1"
    assert "decision_id" not in rec


# ── S2-3: 실행된 LLM 액션 → response_log(source='llm') ──────────────────────


def test_executed_llm_action_records_to_response_log(monkeypatch, tmp_path):
    """실행된 비-HOLD LLM 액션이 response_log 에 source='llm'+reasoning+side 로 기록 →
    다음 틱 history 에 LLM 자신의 직전 결정 노출."""
    import engine.learn.review.response_log as rl
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.setenv("CRYPTO_RESPONSE_LOG_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_AINC_LLM_RESPONSE_LOG_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    ex = ActionExecutor(_MockBroker(), kill_switch_check=lambda action: False)
    result = ex.execute(_resp("TIGHTEN_SL", {"new_sl": 67200.0}, conf=0.71),
                        _pos(side=PositionSide.LONG, sl=66800.0), current_price=68000.0)
    assert result.executed
    recs = rl.load_recent_responses("BTCUSDT", side="LONG", limit=5)
    assert len(recs) == 1
    r = recs[0]
    assert r["source"] == "llm" and r["action"] == "TIGHTEN_SL"
    assert r["side"] == "LONG" and r["confidence"] == 0.71 and r["reasoning"] == "test"


def test_hold_llm_action_not_recorded_to_response_log(monkeypatch, tmp_path):
    """HOLD 는 response_log 미기록(history 스팸 회피)."""
    import engine.learn.review.response_log as rl
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.setenv("CRYPTO_RESPONSE_LOG_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    ex = ActionExecutor(_MockBroker(), kill_switch_check=lambda action: False)
    ex.execute(_resp("HOLD"), _pos())
    assert rl.load_recent_responses("BTCUSDT", limit=5) == []


def test_blocked_llm_action_not_recorded_to_response_log(monkeypatch, tmp_path):
    """kill_switch 차단(executed=False)·dry_run 은 response_log 미기록."""
    import engine.learn.review.response_log as rl
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.setenv("CRYPTO_RESPONSE_LOG_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    ex = ActionExecutor(_MockBroker(), kill_switch_check=lambda action: True)  # 전부 차단
    result = ex.execute(_resp("TIGHTEN_SL", {"new_sl": 67200.0}), _pos())
    assert not result.executed
    assert rl.load_recent_responses("BTCUSDT", limit=5) == []


def test_llm_response_log_flag_off_rolls_back(monkeypatch, tmp_path):
    """CRYPTO_AINC_LLM_RESPONSE_LOG_ENABLED=0 → 실행돼도 LLM 액션 미기록(롤백)."""
    import engine.learn.review.response_log as rl
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.setenv("CRYPTO_RESPONSE_LOG_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_AINC_LLM_RESPONSE_LOG_ENABLED", "0")
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    ex = ActionExecutor(_MockBroker(), kill_switch_check=lambda action: False)
    result = ex.execute(_resp("TIGHTEN_SL", {"new_sl": 67200.0}), _pos(), current_price=68000.0)
    assert result.executed
    assert rl.load_recent_responses("BTCUSDT", limit=5) == []


def test_llm_response_log_failure_does_not_break_execute(monkeypatch, tmp_path):
    """기록(record_response)이 raise 해도 execute() 는 정상 result 반환(주문/실행 흐름 무영향)."""
    import engine.learn.ai_native.action_executor as ae
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.setenv("CRYPTO_RESPONSE_LOG_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_AINC_LLM_RESPONSE_LOG_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)

    def _boom(**kw):
        raise RuntimeError("disk full")

    monkeypatch.setattr(ae, "record_response", _boom)
    ex = ActionExecutor(_MockBroker(), kill_switch_check=lambda action: False)
    pos = _pos(side=PositionSide.LONG, sl=66800.0)
    result = ex.execute(_resp("TIGHTEN_SL", {"new_sl": 67200.0}), pos, current_price=68000.0)
    assert result.executed                 # 기록 실패에도 액션은 실행·반환
    assert pos.stop_loss == 67200.0        # 실제 SL 변경 적용됨


def test_llm_response_log_collapses_reasoning_newlines(monkeypatch, tmp_path):
    """LLM free-form reasoning 의 newline/과공백을 단일행으로 정규화(naive YAML 블록 깨짐 방지)."""
    import engine.learn.review.response_log as rl
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.setenv("CRYPTO_RESPONSE_LOG_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_AINC_LLM_RESPONSE_LOG_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    resp = LLMReviewResponse(action="TIGHTEN_SL", confidence=0.7,
                             reasoning="line1\nline2:  extra   spaces",
                             params={"new_sl": 67200.0}, next_review_in_min=10)
    ex = ActionExecutor(_MockBroker(), kill_switch_check=lambda action: False)
    ex.execute(resp, _pos(side=PositionSide.LONG, sl=66800.0), current_price=68000.0)
    recs = rl.load_recent_responses("BTCUSDT", side="LONG", limit=5)
    assert recs[0]["reasoning"] == "line1 line2: extra spaces"
    assert "\n" not in recs[0]["reasoning"]
