"""IMP-284 ③-C Slice4 — pending maker 취소(TTL/parent_flat/SL/TP1/kill) 판정·배선 검증.

핵심 불변식:
- parent flat(SL hit/full close) → leg2 즉시 취소(고아 진입 차단).
- 취소는 CANCEL_REQUESTED 만(직접 CANCELED 금지) — finalize 가 부분체결 귀속 후 종결확정.
- cancel_order 실패 → CANCEL_UNKNOWN(차단 유지). terminal-empty(무체결 취소) → cleanup.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from engine.execute.execution.maker_order_registry import (
    INTENT_LADDER_LEG2,
    INTENT_MAKER_ENTRY,
    MakerOrderRecord,
    MakerWorkingOrderRegistry,
    STATUS_CANCEL_REQUESTED,
    STATUS_CANCEL_UNKNOWN,
    STATUS_WORKING,
    TERMINAL_STATUSES,
)
from engine.execute.execution.order_query import OrderQueryResult
from engine.execute.execution.pending_maker_cancel import evaluate_cancel
from engine.execute.execution.pending_maker_lifecycle import (
    cancel_symbol_working_orders,
    run_pending_maker_cancel_pass,
    run_pending_maker_fill_pass,
)


def _reg(tmp_path):
    return MakerWorkingOrderRegistry(tmp_path / "maker_orders.json")


def _leg2(coid="leg2-1", intent=INTENT_LADDER_LEG2, ttl=None, **kw):
    base = dict(
        client_order_id=coid, symbol="BTCUSDT", side="BUY", status=STATUS_WORKING,
        price=Decimal("59000"), orig_qty=Decimal("0.01"), executed_qty=Decimal("0"),
        intent=intent, applied_executed_qty=Decimal("0"), order_id=111, ttl_deadline_ms=ttl,
        parent_position_qty_before=Decimal("0.01"), parent_entry_before=Decimal("60000"),
    )
    base.update(kw)
    return MakerOrderRecord(**base)


# ── 순수 evaluate_cancel ───────────────────────────────────────────────────

def test_cancel_kill_switch():
    d = evaluate_cancel(_leg2(), now_ms=0, position_exists=True, position_side="LONG",
                        tp1_hit=False, kill_block=True)
    assert d.should_cancel and d.reason == "kill_switch"


def test_cancel_ttl_expired():
    d = evaluate_cancel(_leg2(ttl=1000), now_ms=2000, position_exists=True,
                        position_side="LONG", tp1_hit=False, kill_block=False)
    assert d.should_cancel and d.reason == "ttl_expired"


def test_cancel_ttl_not_yet():
    d = evaluate_cancel(_leg2(ttl=5000), now_ms=2000, position_exists=True,
                        position_side="LONG", tp1_hit=False, kill_block=False)
    assert not d.should_cancel


def test_cancel_parent_flat_sl_hit():
    # parent 사라짐(SL hit/full close) → leg2 취소(고아 진입 차단 핵심).
    d = evaluate_cancel(_leg2(), now_ms=0, position_exists=False, position_side=None,
                        tp1_hit=False, kill_block=False)
    assert d.should_cancel and d.reason == "parent_flat"


def test_cancel_parent_side_flip():
    d = evaluate_cancel(_leg2(side="BUY"), now_ms=0, position_exists=True,
                        position_side="SHORT", tp1_hit=False, kill_block=False)
    assert d.should_cancel and d.reason == "parent_side_flip"


def test_cancel_tp1_reached():
    d = evaluate_cancel(_leg2(), now_ms=0, position_exists=True, position_side="LONG",
                        tp1_hit=True, kill_block=False)
    assert d.should_cancel and d.reason == "tp1_reached"


def test_no_cancel_healthy_ladder():
    d = evaluate_cancel(_leg2(), now_ms=0, position_exists=True, position_side="LONG",
                        tp1_hit=False, kill_block=False)
    assert not d.should_cancel


def test_maker_entry_no_parent_triggers():
    # maker_entry(신규진입)는 parent 없음 → parent_flat/side/tp1 트리거 무관(TTL/kill 만).
    d = evaluate_cancel(_leg2(intent=INTENT_MAKER_ENTRY), now_ms=0, position_exists=False,
                        position_side=None, tp1_hit=True, kill_block=False)
    assert not d.should_cancel


# ── cancel pass 배선 ────────────────────────────────────────────────────────

def test_cancel_pass_requests_cancel_on_parent_flat(tmp_path):
    reg = _reg(tmp_path)
    reg.add(_leg2())
    cancelled = []
    csum = run_pending_maker_cancel_pass(
        reg, cancel_order=lambda r: cancelled.append(r.client_order_id) or True,
        get_position_state=lambda s: (False, None, False),  # parent flat
        kill_block=False, now_ms=0, now_iso="2026-06-05T00:00:00+09:00")
    assert csum.cancel_requested == 1 and cancelled == ["leg2-1"]
    # 직접 CANCELED 아님 — CANCEL_REQUESTED(finalize 가 종결확정).
    rec = reg.get("leg2-1")
    assert rec.status == STATUS_CANCEL_REQUESTED and rec.cancel_reason == "parent_flat"


def test_cancel_pass_unknown_on_cancel_failure(tmp_path):
    reg = _reg(tmp_path)
    reg.add(_leg2())
    csum = run_pending_maker_cancel_pass(
        reg, cancel_order=lambda r: False,  # 취소 실패
        get_position_state=lambda s: (False, None, False),
        kill_block=False, now_ms=0, now_iso="2026-06-05T00:00:00+09:00")
    assert csum.cancel_unknown == 1
    assert reg.get("leg2-1").status == STATUS_CANCEL_UNKNOWN  # 차단 유지


def test_cancel_pass_skip_when_parent_alive(tmp_path):
    reg = _reg(tmp_path)
    reg.add(_leg2())
    csum = run_pending_maker_cancel_pass(
        reg, cancel_order=lambda r: True,
        get_position_state=lambda s: (True, "LONG", False),  # parent 생존
        kill_block=False, now_ms=0, now_iso="2026-06-05T00:00:00+09:00")
    assert csum.skipped == 1 and csum.cancel_requested == 0
    assert reg.get("leg2-1").status == STATUS_WORKING


# ── SL-hit 즉시 취소 헬퍼 ───────────────────────────────────────────────────

def test_cancel_symbol_working_orders_sl_hook(tmp_path):
    reg = _reg(tmp_path)
    reg.add(_leg2(coid="leg2-a"))
    reg.add(_leg2(coid="leg2-b", symbol="ETHUSDT"))  # 다른 symbol — 안 건드림
    n = cancel_symbol_working_orders(
        reg, "BTCUSDT", cancel_order=lambda r: True, reason="sl_hit",
        now_iso="2026-06-05T00:00:00+09:00")
    assert n == 1
    assert reg.get("leg2-a").status == STATUS_CANCEL_REQUESTED
    assert reg.get("leg2-a").cancel_reason == "sl_hit"
    assert reg.get("leg2-b").status == STATUS_WORKING  # 타 symbol 불변


# ── terminal-empty cleanup (finalize pass) ─────────────────────────────────

def _query(status="CANCELED", executed="0", final=True):
    return OrderQueryResult(
        ok=True, final=final, status=status, error_type=None,
        symbol="BTCUSDT", client_order_id="leg2-1", order_id=111,
        orig_qty=Decimal("0.01"), executed_qty=Decimal(executed),
        price=Decimal("59000"), avg_price=Decimal("0"),
        side="BUY", type="LIMIT", time_in_force="GTX", raw={},
    )


def test_finalize_cleans_empty_canceled(tmp_path):
    # 취소된 무체결(CANCELED, executed 0) → cleanup(귀속 없음 + finalized_at + prune).
    reg = _reg(tmp_path)
    reg.add(_leg2(status=STATUS_CANCEL_REQUESTED))
    summ = run_pending_maker_fill_pass(
        reg, query_order=lambda r: _query(status="CANCELED", executed="0"),
        get_local_position=lambda s: None, ledger=None,
        now_iso="2026-06-05T00:00:00+09:00")
    assert summ.cleaned == 1 and summ.finalized == 0
    assert reg.get("leg2-1") is None  # finalized_at 설정 → prune 됨


def test_stale_leg2_fill_after_parent_flat_fail_closed(tmp_path):
    # parent flat(SL) 후 cancel 실패 중 leg2 가 체결(FILLED) → normal absorption(parent_qty+E)을
    # 영원히 기다리지 않고 stale 종결(IMP-101 orphan 관리). ledger 미귀속.
    reg = _reg(tmp_path)
    reg.add(_leg2(status=STATUS_CANCEL_UNKNOWN, cancel_reason="sl_hit"))

    class _Ledger:
        def __init__(self): self.calls = []
        def merge_ladder_leg_entry(self, **kw):
            self.calls.append(kw); return "op1"
    led = _Ledger()
    summ = run_pending_maker_fill_pass(
        reg, query_order=lambda r: _query(status="FILLED", executed="0.01", final=True),
        get_local_position=lambda s: None,  # parent 사라짐(고아 fill)
        ledger=led, now_iso="2026-06-05T00:00:00+09:00")
    assert summ.stale_after_flat == 1 and summ.finalized == 0
    assert led.calls == []  # ladder ledger 귀속 안 함(parent 없음)
    assert reg.get("leg2-1") is None  # finalized_at 설정 → prune


def test_finalize_partial_canceled_attributes_then_terminal(tmp_path):
    # 부분체결 후 CANCELED → 체결분 귀속(terminal-empty 아님 — executed>0).
    reg = _reg(tmp_path)
    reg.add(_leg2(status=STATUS_CANCEL_REQUESTED))

    class _Ledger:
        def __init__(self): self.calls = []
        def merge_ladder_leg_entry(self, **kw):
            self.calls.append(kw["client_order_id"]); return "op1"

    @dataclass
    class _P:
        side: str; quantity: float; entry_price: float
    # parent 0.01@60000 + 0.006@59000 → 0.016 @ wavg.
    exp = (Decimal("60000") * Decimal("0.01") + Decimal("59000") * Decimal("0.006")) / Decimal("0.016")
    led = _Ledger()
    summ = run_pending_maker_fill_pass(
        reg, query_order=lambda r: _query(status="CANCELED", executed="0.006"),
        get_local_position=lambda s: _P("LONG", 0.016, float(exp)), ledger=led,
        now_iso="2026-06-05T00:00:00+09:00")
    assert summ.finalized == 1 and summ.cleaned == 0 and led.calls == ["leg2-1"]


# ── S3 반창고 수술: phase_counter_flip gate (확정 역행 전환 → leg2 물타기 취소) ──────────
def test_cancel_phase_counter_flip_leg2():
    """leg2 + 확정 역행 추세전환(지지붕괴/저항돌파) → 취소(anti-martingale)."""
    d = evaluate_cancel(_leg2(), now_ms=0, position_exists=True, position_side="LONG",
                        tp1_hit=False, kill_block=False, phase_counter_flip=True)
    assert d.should_cancel and d.reason == "phase_counter_flip"


def test_no_cancel_phase_aligned_leg2():
    """phase 정렬/미확정(phase_counter_flip=False) → leg2 유지(기존 가드만)."""
    d = evaluate_cancel(_leg2(), now_ms=0, position_exists=True, position_side="LONG",
                        tp1_hit=False, kill_block=False, phase_counter_flip=False)
    assert not d.should_cancel


def test_phase_flip_only_affects_leg2_not_maker_entry():
    """maker_entry(신규진입, parent 없음)는 phase_counter_flip 무관(leg2 전용 가드)."""
    d = evaluate_cancel(_leg2(intent=INTENT_MAKER_ENTRY), now_ms=0, position_exists=True,
                        position_side="LONG", tp1_hit=False, kill_block=False,
                        phase_counter_flip=True)
    assert not d.should_cancel


def test_parent_flat_precedes_phase_flip():
    """parent_flat(고아화 방지)이 phase_flip 보다 우선(둘 다 True 여도 parent_flat)."""
    d = evaluate_cancel(_leg2(), now_ms=0, position_exists=False, position_side=None,
                        tp1_hit=False, kill_block=False, phase_counter_flip=True)
    assert d.should_cancel and d.reason == "parent_flat"


def test_phase_flip_default_false_backward_compat():
    """phase_counter_flip 기본값 False — 기존 호출(미공급) byte-identical."""
    d = evaluate_cancel(_leg2(), now_ms=0, position_exists=True, position_side="LONG",
                        tp1_hit=False, kill_block=False)
    assert not d.should_cancel


def test_cancel_pass_phase_counter_flip_via_callable(tmp_path):
    """S3 통합: get_phase_counter_flip callable=True → parent 생존이어도 leg2 취소(phase_counter_flip)."""
    reg = _reg(tmp_path)
    reg.add(_leg2())
    cancelled = []
    csum = run_pending_maker_cancel_pass(
        reg, cancel_order=lambda r: cancelled.append(r.client_order_id) or True,
        get_position_state=lambda s: (True, "LONG", False),  # parent 생존(정상이면 skip)
        kill_block=False, now_ms=0, now_iso="2026-06-05T00:00:00+09:00",
        get_phase_counter_flip=lambda sym, side: True)  # 확정 역행 전환
    assert csum.cancel_requested == 1 and cancelled == ["leg2-1"]
    assert reg.get("leg2-1").cancel_reason == "phase_counter_flip"


def test_cancel_pass_phase_callable_exception_conservative(tmp_path):
    """callable 예외 → 보수(phase_flip=False, 취소 안 함). parent 생존이면 skip."""
    reg = _reg(tmp_path)
    reg.add(_leg2())

    def _raise(sym, side):
        raise RuntimeError("boom")

    csum = run_pending_maker_cancel_pass(
        reg, cancel_order=lambda r: True,
        get_position_state=lambda s: (True, "LONG", False),
        kill_block=False, now_ms=0, now_iso="2026-06-05T00:00:00+09:00",
        get_phase_counter_flip=_raise)
    assert csum.skipped == 1 and csum.cancel_requested == 0
    assert reg.get("leg2-1").status == STATUS_WORKING


# ── F9-b: blended 청산버퍼 재검증 취소 트리거 (get_blended_liq_reject) ──────────

def test_cancel_pass_blended_liq_reject_triggers_cancel(tmp_path):
    # parent 생존(evaluate_cancel=skip) 이어도 blended 청산버퍼 위반이면 추가 취소.
    reg = _reg(tmp_path)
    reg.add(_leg2())
    cancelled = []
    csum = run_pending_maker_cancel_pass(
        reg, cancel_order=lambda r: cancelled.append(r.client_order_id) or True,
        get_position_state=lambda s: (True, "LONG", False),
        kill_block=False, now_ms=0, now_iso="2026-06-05T00:00:00+09:00",
        get_blended_liq_reject=lambda r: "blended_addon_stop_loss_beyond_liquidation_buffer: x")
    assert csum.cancel_requested == 1 and cancelled == ["leg2-1"]
    rec = reg.get("leg2-1")
    assert rec.status == STATUS_CANCEL_REQUESTED
    assert rec.cancel_reason.startswith("blended_addon_")


def test_cancel_pass_blended_liq_none_no_cancel(tmp_path):
    # 위반 없음(None=fail-open/통과) → 취소 안 함(기존 거동 유지).
    reg = _reg(tmp_path)
    reg.add(_leg2())
    csum = run_pending_maker_cancel_pass(
        reg, cancel_order=lambda r: True,
        get_position_state=lambda s: (True, "LONG", False),
        kill_block=False, now_ms=0, now_iso="2026-06-05T00:00:00+09:00",
        get_blended_liq_reject=lambda r: None)
    assert csum.skipped == 1 and csum.cancel_requested == 0
    assert reg.get("leg2-1").status == STATUS_WORKING
