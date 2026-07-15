"""engine/execute/execution/pending_maker_lifecycle.py — IMP-284 ③-C Slice3: pending maker 주문 lifecycle 1-pass.

working maker 주문(ladder leg2 / IMP-223B maker 초기진입)을 폴링해 거래소 체결을 감지하고,
체결이 local Position 에 흡수됐으면 ledger 귀속 + registry 종결 갱신한다. **순수 orchestration** —
거래소/ledger/position 접근은 전부 **주입된 콜러블**로 받아 단위 테스트 가능(부작용 격리).

설계(GPT-Pro 2026-06-05 + Codex 적대검증 반영):
- Position qty/entry 는 건드리지 않는다(SSOT=reconcile_runtime). 본 pass 는 attribution/registry 만.
- exactly-once(Codex S1-1): ledger merge(client_order_id 멱등) **성공 후에만** registry
  `applied_executed_qty=E` + terminal status + finalized_at 를 **한 update** 로 원자 갱신.
- 조회에러/미흡수/over-expected 는 종결 금지(차단 유지) — 다음 pass 재시도.
- TTL/취소(SL hit·flat·kill)는 Slice4 — 본 모듈은 fill-finalize + startup recovery(같은 pass)만.

⚠️ 실거래 차단 불변식: 본 모듈은 주문 제출/취소 REST 를 호출하지 않는다(조회 콜러블만 주입).
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Callable, List, Optional

from trade.execute.maker_order_registry import (
    INTENT_LADDER_LEG2,
    INTENT_MAKER_ENTRY,
    MakerOrderRecord,
    MakerWorkingOrderRegistry,
    STATUS_CANCEL_REQUESTED,
    STATUS_CANCEL_UNKNOWN,
    TERMINAL_STATUSES,
    map_order_query_to_registry_status,
)
from trade.execute.order_query import OrderQueryResult
from trade.execute.pending_maker_finalizer import (
    ACT_FAIL_CLOSED,
    ACT_FINALIZE,
    evaluate_pending_maker_absorption,
)

logger = logging.getLogger(__name__)


def is_pending_maker_lifecycle_enabled() -> bool:
    """pending maker lifecycle pass 활성화. default ON (2026-07-02 도리 집행: 검증완료 기능=ON, OFF=정비용 rollback) — Slice5/6 배선 완료(IMP-284)."""
    return os.getenv("CRYPTO_PENDING_MAKER_LIFECYCLE_ENABLED", "1").strip().lower() \
        in ("1", "true", "yes", "on")


@dataclass
class LifecyclePassSummary:
    polled: int = 0
    finalized: int = 0       # ledger 귀속 + registry 종결 완료
    deferred: int = 0        # 흡수 대기/조회에러 — 다음 pass 재시도(NOOP)
    fail_closed: int = 0     # 모호/위험 — 차단 유지(수동/다음틱)
    cleaned: int = 0         # terminal-empty(무체결 취소/만료) 정리
    stale_after_flat: int = 0  # parent flat/SL 후 leg2 체결(고아) — IMP-101 관리, ledger 미귀속
    pruned: int = 0          # 종결 record 정리 개수
    finalized_ids: List[str] = field(default_factory=list)


def run_pending_maker_fill_pass(
    registry: MakerWorkingOrderRegistry,
    *,
    query_order: Callable[[MakerOrderRecord], OrderQueryResult],
    get_local_position: Callable[[str], Optional[Any]],
    ledger: Optional[Any],
    now_iso: str,
    qty_tol: Decimal = Decimal("0.00000001"),
    entry_tol_bps: Decimal = Decimal("5"),
) -> LifecyclePassSummary:
    """working maker 주문 1회 폴링 pass. 거래소 체결 → 흡수확인 → 귀속 + registry 종결.

    Args:
        registry: MakerWorkingOrderRegistry.
        query_order: record → OrderQueryResult (거래소 GET /order 정규화). REST 주입점.
        get_local_position: symbol → Position|None (guarded snapshot 권장). 읽기 전용.
        ledger: merge_ladder_leg_entry(...) 보유 객체 (None 이면 ladder 귀속 skip).
        now_iso: finalize 타임스탬프.
    """
    summary = LifecyclePassSummary()
    if not registry.is_healthy():
        logger.warning("[pending_maker_lifecycle] registry unhealthy → pass skip(fail-closed)")
        return summary

    try:
        records = registry.load()
    except Exception as exc:  # noqa: BLE001 — load 실패는 fail-closed(차단 유지)
        logger.warning("[pending_maker_lifecycle] registry load failed: %s", exc)
        return summary

    for coid, rec in list(records.items()):
        if rec.status in TERMINAL_STATUSES:
            continue
        summary.polled += 1
        try:
            query = query_order(rec)
        except Exception as exc:  # noqa: BLE001 — 조회 예외 → 상태불명 → 차단 유지
            logger.warning("[pending_maker_lifecycle] query failed %s: %s", coid, exc)
            summary.deferred += 1
            continue

        pos = None
        try:
            pos = get_local_position(rec.symbol)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[pending_maker_lifecycle] position read failed %s: %s", rec.symbol, exc)

        decision = evaluate_pending_maker_absorption(
            rec, query, pos, qty_tol=qty_tol, entry_tol_bps=entry_tol_bps)
        mapping = map_order_query_to_registry_status(query, prior_status=rec.status)

        # Slice4 (Codex S1): parent flat/SL 후 cancel 실패·지연 중 leg2 가 체결된 stale fill.
        # normal absorption(parent_qty+E)을 영원히 기다리면 NOOP 무한루프 + 미귀속 → fail-closed 로
        # surface + 종결. 실제 leg2 포지션은 IMP-101 orphan adoption 이 관리(SL/TP 부여). parent
        # 가 없으니 ladder ledger 귀속은 하지 않는다(잘못된 opener 에 붙이면 오귀속).
        if (
            rec.cancel_reason in ("sl_hit", "parent_flat", "parent_side_flip")
            and mapping.terminal
            and Decimal(query.executed_qty or 0) > qty_tol
        ):
            registry.update(coid, status=mapping.mapped_status,
                            executed_qty=query.executed_qty, finalized_at=now_iso)
            summary.stale_after_flat += 1
            logger.warning(
                "[pending_maker_lifecycle] STALE leg2 fill after %s %s (executed=%s) — "
                "IMP-101 orphan adoption 가 관리; ladder ledger 미귀속(parent 없음)",
                rec.cancel_reason, coid, query.executed_qty)
            continue

        # terminal-empty cleanup (Slice4): 거래소 terminal(CANCELED/EXPIRED/FILLED)인데 무체결
        # (E<=0) → 귀속할 것 없음 → 정리(종결 + finalized_at). 취소/만료된 빈 leg2/maker 주문 회수.
        if mapping.terminal and Decimal(query.executed_qty or 0) <= qty_tol:
            registry.update(coid, status=mapping.mapped_status, finalized_at=now_iso)
            summary.cleaned += 1
            logger.info(
                "[pending_maker_lifecycle] CLEANED empty terminal %s %s status=%s",
                coid, rec.symbol, mapping.mapped_status)
            continue

        # ⚠️ Codex S1: evaluator 는 terminal(query.final) 일 때만 FINALIZE 한다(Slice2). 방어적으로
        # mapping.terminal 이 아니면 종결 쓰기 금지(defer) — terminal status→prune 으로 attribution
        # 前 record 삭제되는 것을 차단.
        if decision.action == ACT_FINALIZE and not (decision.set_terminal and mapping.terminal):
            summary.deferred += 1
            logger.warning(
                "[pending_maker_lifecycle] FINALIZE but non-terminal mapping %s → defer", coid)
            continue

        if decision.action == ACT_FINALIZE:
            # 1) ledger 귀속(ladder 만; client_order_id 멱등). 실패(opener 부재) → 다음 pass 재시도.
            if (rec.intent or INTENT_MAKER_ENTRY) == INTENT_LADDER_LEG2:
                if ledger is None or not hasattr(ledger, "merge_ladder_leg_entry"):
                    summary.deferred += 1
                    continue
                direction = "LONG" if str(rec.side).upper() == "BUY" else "SHORT"
                lid = ledger.merge_ladder_leg_entry(
                    symbol=rec.symbol, direction=direction, client_order_id=coid,
                    added_qty=float(decision.delta_qty), added_price=float(decision.added_price),
                )
                if lid is None:
                    # opener 아직 없음(타이밍) → applied 미전진(귀속 보류). 다음 pass 재시도.
                    logger.info(
                        "[pending_maker_lifecycle] ladder ledger opener missing %s → defer", coid)
                    summary.deferred += 1
                    continue
            # 2) ledger 성공 후에만 registry 원자 종결(applied=E + terminal status + finalized_at).
            # leg2-orphan 방어 체인 #6/6 (SSOT 주석 = engine/execute/execution/base.py snapshot_parent_position):
            # ledger 귀속 성공 후에만 registry 종결 → 부분귀속/중복종결 없는 exactly-once.
            registry.update(
                coid, status=mapping.mapped_status,
                applied_executed_qty=decision.new_applied_executed_qty,
                executed_qty=query.executed_qty, finalized_at=now_iso,
            )
            summary.finalized += 1
            summary.finalized_ids.append(coid)
            logger.info(
                "[pending_maker_lifecycle] FINALIZED %s %s delta=%s status=%s",
                coid, rec.symbol, decision.delta_qty, mapping.mapped_status)
        elif decision.action == ACT_FAIL_CLOSED:
            summary.fail_closed += 1
            logger.warning(
                "[pending_maker_lifecycle] FAIL_CLOSED %s %s: %s (차단 유지)",
                coid, rec.symbol, decision.reason)
        else:  # NOOP — 비파괴적 status refresh 만, **terminal status 는 절대 쓰지 않음**.
            # Codex S1: query 가 terminal(FILLED/CANCELED)이어도 흡수/귀속 전이면 record 를 종결하면
            # prune 으로 attribution 前 삭제됨 → leg2 귀속 영구 유실. terminal mapping 은 무시하고
            # 차단 유지(다음 pass 재시도). non-terminal(WORKING/PARTIALLY_FILLED) 갱신만 허용.
            summary.deferred += 1
            # cancel 진행중 상태(CANCEL_REQUESTED/CANCEL_UNKNOWN)는 WORKING 으로 되돌리지 않는다
            # (취소 의도 보존 — cancel pass 가 재시도/종결). non-terminal·non-cancel 갱신만 허용.
            if (
                mapping.should_update and mapping.mapped_status
                and not mapping.terminal
                and rec.status not in (STATUS_CANCEL_REQUESTED, STATUS_CANCEL_UNKNOWN)
                and mapping.mapped_status != rec.status
            ):
                registry.update(coid, status=mapping.mapped_status)

    try:
        # Codex S2: finalize 완료(finalized_at) terminal 만 정리 — 미귀속 terminal record 삭제 차단.
        summary.pruned = registry.prune_terminal(require_finalized=True)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[pending_maker_lifecycle] prune failed: %s", exc)
    return summary


@dataclass
class CancelPassSummary:
    polled: int = 0
    cancel_requested: int = 0   # cancel_order 성공 → CANCEL_REQUESTED (finalize 가 종결확정)
    cancel_unknown: int = 0     # cancel_order 실패/불명 → CANCEL_UNKNOWN (차단 유지)
    skipped: int = 0            # 취소 트리거 없음


def _request_cancel(registry, coid, rec, *, cancel_order, reason, now_iso) -> bool:
    """working maker 주문 취소 요청 — CANCEL_REQUESTED 선기록 후 cancel_order REST.

    성공 → CANCEL_REQUESTED 유지(차단; 다음 finalize pass 가 거래소 terminal+부분체결 확인해
    종결/귀속). 실패/불명 → CANCEL_UNKNOWN(차단 유지 — orphan/이중 방지). 직접 CANCELED 종결은
    안 함(부분체결 attribution 누락 차단). Returns: cancel_order 성공 여부.
    """
    registry.update(coid, status=STATUS_CANCEL_REQUESTED, cancel_reason=reason)
    try:
        ok = bool(cancel_order(rec))
    except Exception as exc:  # noqa: BLE001 — 취소 실패는 불명 처리(차단 유지)
        logger.warning("[pending_maker_lifecycle] cancel_order failed %s: %s", coid, exc)
        ok = False
    if not ok:
        registry.update(coid, status=STATUS_CANCEL_UNKNOWN)
    return ok


def run_pending_maker_cancel_pass(
    registry: MakerWorkingOrderRegistry,
    *,
    cancel_order: Callable[[MakerOrderRecord], bool],
    get_position_state: Callable[[str], Any],
    kill_block: bool,
    now_ms: int,
    now_iso: str,
    get_phase_counter_flip: Optional[Callable[[str, Any], bool]] = None,
    get_blended_liq_reject: Optional[Callable[[MakerOrderRecord], Optional[str]]] = None,
    get_setup_validity_reject: Optional[Callable[[MakerOrderRecord], Optional[str]]] = None,
) -> CancelPassSummary:
    """working maker 주문 취소 트리거 평가 + 취소 요청 1회 pass.

    get_position_state(symbol) → (exists: bool, side, tp1_hit). cancel_order(record) → bool.
    get_phase_counter_flip(symbol, leg_side) → bool (S3): leg2 방향에 역행하는 확정 추세전환 여부
    (None=미공급 → phase 게이트 미적용, backward-compat). 이미 cancel 진행중(CANCEL_REQUESTED/UNKNOWN)도
    재평가(재시도). 종결은 finalize pass 가 확정.
    get_blended_liq_reject(record) → Optional[str] (F9-b): resting leg2 체결 시 blended 평단
    청산버퍼 위반 사유(있으면 취소), None=위반없음/판정불가(fail-open). None 미공급 → 재검증
    미적용(backward-compat). evaluate_cancel 가 취소 결정하지 않은 record 에만 추가 평가한다.
    get_setup_validity_reject(record) → Optional[str] (§8 Path B): leg2 셋업 재판정(구조 close-breach+vol,
    MSS 제외) 무효 사유(있으면 취소), None=유효/판정불가(fail-open). evaluate_cancel 에 setup_validity_reject
    로 주입(leg2 block, phase_counter_flip 옆). None 미공급 → 미적용(backward-compat).
    """
    from trade.execute.pending_maker_cancel import evaluate_cancel

    summary = CancelPassSummary()
    if not registry.is_healthy():
        return summary
    try:
        records = registry.load()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[pending_maker_cancel] registry load failed: %s", exc)
        return summary

    for coid, rec in list(records.items()):
        if rec.status in TERMINAL_STATUSES:
            continue
        summary.polled += 1
        exists, side, tp1_hit = True, None, False
        try:
            st = get_position_state(rec.symbol)
            if st is not None:
                exists, side, tp1_hit = st
        except Exception as exc:  # noqa: BLE001 — 상태 읽기 실패 → 보수적으로 취소 안 함
            logger.warning("[pending_maker_cancel] position state read failed %s: %s", rec.symbol, exc)
            summary.skipped += 1
            continue

        _phase_flip = False
        if get_phase_counter_flip is not None:
            try:
                _phase_flip = bool(get_phase_counter_flip(rec.symbol, rec.side))
            except Exception as exc:  # noqa: BLE001 — phase 산출 실패 → 보수(취소 안 함, 기존 가드 유지)
                logger.warning("[pending_maker_cancel] phase flip read failed %s: %s", rec.symbol, exc)
                _phase_flip = False
        _sv_reject = None
        if get_setup_validity_reject is not None:
            try:
                _sv_reject = get_setup_validity_reject(rec)
            except Exception as exc:  # noqa: BLE001 — 셋업 재판정 실패 → 보수(취소 안 함=fail-open, 기존 가드 유지)
                logger.warning("[pending_maker_cancel] setup validity read failed %s: %s", coid, exc)
                _sv_reject = None
        decision = evaluate_cancel(
            rec, now_ms=now_ms, position_exists=exists, position_side=side,
            tp1_hit=tp1_hit, kill_block=kill_block, phase_counter_flip=_phase_flip,
            setup_validity_reject=_sv_reject)
        # F9-b: evaluate_cancel 가 취소 안 하는 record 만 blended 청산버퍼 재검증(추가 취소 트리거).
        _reval_reason = None
        if not decision.should_cancel and get_blended_liq_reject is not None:
            try:
                _reval_reason = get_blended_liq_reject(rec)
            except Exception as exc:  # noqa: BLE001 — 재검증 산출 실패 → 보수(취소 안 함, 기존 가드 유지)
                logger.warning("[pending_maker_cancel] blended liq reject read failed %s: %s", coid, exc)
                _reval_reason = None
        if not decision.should_cancel and not _reval_reason:
            summary.skipped += 1
            continue
        _cancel_reason = decision.reason if decision.should_cancel else _reval_reason
        ok = _request_cancel(registry, coid, rec, cancel_order=cancel_order,
                             reason=_cancel_reason, now_iso=now_iso)
        if ok:
            summary.cancel_requested += 1
            logger.info("[pending_maker_cancel] cancel requested %s %s: %s",
                        coid, rec.symbol, _cancel_reason)
        else:
            summary.cancel_unknown += 1
    return summary


def cancel_symbol_working_orders(
    registry: MakerWorkingOrderRegistry,
    symbol: str,
    *,
    cancel_order: Callable[[MakerOrderRecord], bool],
    reason: str,
    now_iso: str,
) -> int:
    """특정 symbol 의 모든 working maker 주문 즉시 취소(SL hit 훅 — 고아 진입 차단 핵심).

    monitor 의 _on_sl_hit_callback 에서 호출 — SL 집행으로 parent flat 되는 즉시(다음 데몬 tick
    대기 없이) leg2 를 취소해 SL 후 leg2 체결(고아 신규진입)을 막는다. Returns: 취소 요청 개수.
    """
    if not registry.is_healthy():
        return 0
    try:
        working = registry.working_orders_for(symbol)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[pending_maker_cancel] working_orders_for failed %s: %s", symbol, exc)
        return 0
    n = 0
    for rec in working:
        if _request_cancel(registry, rec.client_order_id, rec,
                           cancel_order=cancel_order, reason=reason, now_iso=now_iso):
            n += 1
    if n:
        logger.info("[pending_maker_cancel] SL-hit immediate cancel %s: %d order(s) (%s)",
                    symbol, n, reason)
    return n


__all__ = [
    "is_pending_maker_lifecycle_enabled",
    "LifecyclePassSummary",
    "CancelPassSummary",
    "run_pending_maker_fill_pass",
    "run_pending_maker_cancel_pass",
    "cancel_symbol_working_orders",
]
