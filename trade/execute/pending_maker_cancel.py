"""engine/execute/execution/pending_maker_cancel.py — IMP-284 ③-C Slice4: pending maker 취소 트리거 판정(순수).

working maker 주문(ladder leg2 / IMP-223B maker 진입)을 언제 취소할지 결정하는 **순수 함수**.
GPT-Pro 권고 하이브리드 정책:
- 즉시 취소: parent flat(=SL hit / full close) · parent side flip · TP1 도달 · kill switch.
- 시간 취소: TTL 만료(ttl_deadline_ms; reserve 시점에 산정).
- ⚠️ SL 이 leg2 보다 먼저 터지면 parent 가 flat → "parent_flat" 취소. leg1 thesis 무효화 후
  leg2 가 체결되면 "계획된 분할진입"이 아니라 **고아 신규 진입(S0/S1)** 이 되므로 반드시 취소.

본 모듈은 판정만 — 실제 cancel REST / registry write 는 lifecycle(호출자) 책임.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from trade.execute.maker_order_registry import INTENT_LADDER_LEG2, MakerOrderRecord
from trade.execute.pending_maker_finalizer import _same_side


@dataclass(frozen=True)
class CancelDecision:
    should_cancel: bool
    reason: str = ""


def evaluate_cancel(
    record: MakerOrderRecord,
    *,
    now_ms: int,
    position_exists: bool,
    position_side: Optional[Any],
    tp1_hit: bool,
    kill_block: bool,
    phase_counter_flip: bool = False,
    setup_validity_reject: Optional[str] = None,
) -> CancelDecision:
    """working maker 주문 취소 여부 판정(순수).

    Args:
        record: registry working record(intent/ttl_deadline_ms 보유).
        now_ms: 현재 epoch ms (TTL 비교).
        position_exists: 같은 symbol 의 local Position 존재 여부(ladder parent 생존).
        position_side: 그 Position 의 side(없으면 None) — parent side flip 감지.
        tp1_hit: 그 Position 이 TP1 도달했는가.
        kill_block: kill switch 가 신규 진입 차단 상태인가.
        phase_counter_flip: S3(반창고 수술) — leg2 방향에 *역행하는 확정 추세전환*(지지 붕괴/저항 돌파)
            인가. True 면 "큰 지지 2차 추가" 대신 취소(anti-martingale 강화 — 깨지는 지지에 물타기 금지).
            호출자(loops)가 snapshot.trend_phase 로 산출(trend_phase.is_confirmed_counter_flip), env 게이트 포함.
        setup_validity_reject: §8 Path B leg2 resting SetupValidityGate — leg2 add 前 셋업 유효성 재판정
            결과(무효 사유 str / None=유효·미판정). 호출자(loops)가 _last_snapshots 로 산출
            (invalidated_by_scenario = **4H MSS flip + 구조 close-breach**, 추가로 vol). Path A
            (queue._leg2_setup_still_valid)와 **동일 무효화 SSOT**(parity). phase_counter_flip(위)는 trend_phase
            검출기로 이 게이트의 4H MSS 와 **다른 소스** → 상보적(defense-in-depth), 단락 OR 로 이 게이트가
            phase 다음(둘 다 anti-martingale 취소, 중복 무해). cancel 은 파괴적(비가역)이라 **fail-OPEN**(판정
            불가→None→취소 안 함, phase_counter_flip/blended-liq 관례 정합; Path A hold 는 non-destructive 라
            fail-CLOSED — 폴러티 비대칭은 행위 가역성 차이 때문). env 게이트 포함(Path A 와 **독립 플래그**).
    """
    # 1) kill switch — 신규 노출 전면 차단 → 모든 pending 진입주문 취소.
    if kill_block:
        return CancelDecision(True, "kill_switch")

    # 2) TTL 만료.
    ttl = record.ttl_deadline_ms
    if ttl is not None and now_ms > int(ttl):
        return CancelDecision(True, "ttl_expired")

    intent = record.intent or "maker_entry"
    # 3) ladder leg2 전용 parent 연동 취소(maker_entry 신규진입은 parent 없음 → TTL/kill 만).
    if intent == INTENT_LADDER_LEG2:
        if not position_exists:
            # parent flat = SL hit / full close / 외부청산 → leg2 고아화 방지 즉시 취소.
            return CancelDecision(True, "parent_flat")
        if position_side is not None and not _same_side(position_side, record.side):
            return CancelDecision(True, "parent_side_flip")
        if tp1_hit:
            # TP1 도달 = de-risk 국면 → 추가 진입 불필요.
            return CancelDecision(True, "tp1_reached")
        if phase_counter_flip:
            # S3(반창고 수술): 확정 추세전환이 leg2 방향에 역행(지지 붕괴/저항 돌파) → 물타기 금지
            # ("큰 지지 2차" 하되 그 지지가 깨지는 중이면 추가 안 함, 대표님 anti-martingale). MSS-half.
            return CancelDecision(True, "phase_counter_flip")
        if setup_validity_reject:
            # §8 SetupValidityGate(Path B): 4H MSS flip + 구조 close-breach + vol 미달 → 셋업 무효 → leg2
            # add 취소([[feedback_scale_in_conditional_not_martingale]] "2차 도달 시점 셋업 살아있나 재판정").
            # phase_counter_flip(위)과 상보적(다른 검출기). 사유 str 그대로 귀속(support_lost/vol_insufficient/…).
            return CancelDecision(True, setup_validity_reject)

    return CancelDecision(False, "")


__all__ = ["CancelDecision", "evaluate_cancel"]
