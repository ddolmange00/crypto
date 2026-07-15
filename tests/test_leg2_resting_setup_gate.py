"""TRADING_STRATEGY_SYSTEM_DESIGN §8 — SetupValidityGate **Path B** (ladder resting leg2 재판정).

Path A(queue._leg2_setup_still_valid, ENTER_2 MARKET add hold)의 형제 — IMP-284 ladder resting
maker leg2 를 취소 pass 에서 셋업 재판정한다. 핵심 계약:
- setup_validity_reject 는 evaluate_cancel 의 leg2 block 에서 phase_counter_flip **다음** 트리거.
- MSS-only 무효화는 phase_counter_flip 소관 → setup-validity 는 **구조 close-breach + vol** 만(이중판정 방지,
  is_mss_only_invalidation). cancel=파괴적 → **fail-OPEN**(None=취소 안 함).
- record 가 scenario_type/structural_sl 를 carry(재판정 입력).
"""
from __future__ import annotations

from decimal import Decimal

from trade.execute.maker_order_registry import (
    INTENT_LADDER_LEG2,
    INTENT_MAKER_ENTRY,
    MakerOrderRecord,
    MakerWorkingOrderRegistry,
    STATUS_WORKING,
)
from trade.execute.pending_maker_cancel import evaluate_cancel
from trade.execute.pending_maker_lifecycle import run_pending_maker_cancel_pass
from trade.observe.analysis.position_thesis import (
    invalidated_by_scenario,
    primary_invalidation_reason,
)


def _leg2(coid="leg2-1", intent=INTENT_LADDER_LEG2, **kw):
    base = dict(
        client_order_id=coid, symbol="BTCUSDT", side="BUY", status=STATUS_WORKING,
        price=Decimal("59000"), orig_qty=Decimal("0.01"), executed_qty=Decimal("0"),
        intent=intent, applied_executed_qty=Decimal("0"), order_id=111,
        parent_position_qty_before=Decimal("0.01"), parent_entry_before=Decimal("60000"),
    )
    base.update(kw)
    return MakerOrderRecord(**base)


# ── evaluate_cancel: setup_validity_reject 트리거(ladder leg2) ────────────────────
def test_setup_validity_cancels_leg2():
    d = evaluate_cancel(_leg2(), now_ms=0, position_exists=True, position_side="LONG",
                        tp1_hit=False, kill_block=False, setup_validity_reject="support_lost")
    assert d.should_cancel and d.reason == "support_lost"


def test_setup_validity_none_no_cancel():
    d = evaluate_cancel(_leg2(), now_ms=0, position_exists=True, position_side="LONG",
                        tp1_hit=False, kill_block=False, setup_validity_reject=None)
    assert not d.should_cancel


def test_setup_validity_ignored_for_maker_entry():
    # maker_entry(신규진입, parent 없음)은 leg2 block 미진입 → setup_validity_reject 무시(TTL/kill 만).
    d = evaluate_cancel(_leg2(intent=INTENT_MAKER_ENTRY), now_ms=0, position_exists=True,
                        position_side="LONG", tp1_hit=False, kill_block=False,
                        setup_validity_reject="support_lost")
    assert not d.should_cancel


def test_parent_flat_priority_over_setup_validity():
    # parent flat(position 없음) 은 setup_validity 보다 먼저 — 고아화 즉시 취소.
    d = evaluate_cancel(_leg2(), now_ms=0, position_exists=False, position_side=None,
                        tp1_hit=False, kill_block=False, setup_validity_reject="support_lost")
    assert d.should_cancel and d.reason == "parent_flat"


# ── Path A/B parity: setup-validity 가 4H MSS flip 에도 취소(suppression 제거, quant S2-a) ──────
def test_mss_flip_now_cancels_no_suppression():
    # long + 4H bearish flip(구조선 미이탈) → 무효 → Path B 가 취소(phase_counter_flip 과 상보적, 이중판정
    # 회피 위해 MSS 를 억제하면 trend_phase 미확정 시 hole → 억제 제거).
    invalid, reasons = invalidated_by_scenario(
        side="long", scenario_type="", mark=100.0, structural_invalidation=None,
        mss_4h="bearish_flip", closed_close=100.0, require_closed_close=True)
    assert invalid and primary_invalidation_reason(reasons) == "4h_mss_bearish_flip"


def test_structural_breach_cancels():
    # long + 종가 구조선 이탈 → 구조 breach → setup-validity 취소.
    invalid, reasons = invalidated_by_scenario(
        side="long", scenario_type="", mark=99.0, structural_invalidation=100.0,
        mss_4h=None, closed_close=99.0, require_closed_close=True)
    assert invalid and primary_invalidation_reason(reasons) == "support_lost"


def test_primary_reason_prefers_structural_over_mss():
    # MSS flip + 구조 breach 동시 → 귀속은 구조 breach 우선(reasons[0]=MSS smear 교정, S3).
    invalid, reasons = invalidated_by_scenario(
        side="long", scenario_type="breakout_retest_long", mark=99.0, structural_invalidation=100.0,
        mss_4h="bearish_flip", closed_close=99.0, require_closed_close=True)
    assert invalid and reasons[0] == "4h_mss_bearish_flip"           # extend 순서상 MSS 가 먼저
    assert primary_invalidation_reason(reasons) == "retest_failed"   # 그러나 귀속은 구조 breach


# ── record 가 §8 재판정 입력(scenario_type/structural_sl) carry + persist 왕복 ─────────
def test_record_carries_setup_fields(tmp_path):
    reg = MakerWorkingOrderRegistry(tmp_path / "maker.json")
    rec = _leg2(scenario_type="breakout_retest_long", structural_sl=Decimal("58000"))
    assert rec.scenario_type == "breakout_retest_long"
    assert rec.structural_sl == Decimal("58000")   # _DECIMAL_FIELDS 정규화
    reg.add(rec)
    loaded = reg.load()[rec.client_order_id]
    assert loaded.scenario_type == "breakout_retest_long"
    assert loaded.structural_sl == Decimal("58000")   # JSON 왕복 보존


# ── 드라이버 배선: get_setup_validity_reject 주입 → 취소 요청 ──────────────────────
def test_driver_wires_setup_validity_reject(tmp_path):
    reg = MakerWorkingOrderRegistry(tmp_path / "maker.json")
    rec = _leg2()
    reg.add(rec)
    cancelled = []

    summ = run_pending_maker_cancel_pass(
        reg, cancel_order=lambda r: cancelled.append(r.client_order_id) or True,
        get_position_state=lambda s: (True, "LONG", False),
        kill_block=False, now_ms=0, now_iso="2026-07-15T00:00:00+09:00",
        get_setup_validity_reject=lambda r: "support_lost")
    assert summ.cancel_requested == 1 and cancelled == [rec.client_order_id]


def test_driver_setup_validity_fail_open(tmp_path):
    # get_setup_validity_reject → None(fail-open) 이면 취소 안 함.
    reg = MakerWorkingOrderRegistry(tmp_path / "maker.json")
    rec = _leg2()
    reg.add(rec)

    summ = run_pending_maker_cancel_pass(
        reg, cancel_order=lambda r: True,
        get_position_state=lambda s: (True, "LONG", False),
        kill_block=False, now_ms=0, now_iso="2026-07-15T00:00:00+09:00",
        get_setup_validity_reject=lambda r: None)
    assert summ.cancel_requested == 0
