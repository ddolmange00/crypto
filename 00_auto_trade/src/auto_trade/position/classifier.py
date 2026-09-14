"""Pure hard-fact classifier: ``ManageFrame`` -> concurrent ``SituationFact`` tuple.

Goal.md §3 lists 21 concurrent situations; this slice extracts the **hard-fact subset (7)** —
the safety/invalidation/forced-reduce/profit facts whose triggers are unambiguous geometry,
time, kill state, or protection-debt comparisons:

* ``LIQUIDATION_IMMINENT``     — mark breached the buffer-adjusted liquidation guard (owned by 06)
* ``KILL_EXIT_REQUIRED``       — the kill authority demands exit
* ``STRUCTURAL_INVALIDATION``  — a CLOSED bar of the invalidation TF breached the 04 scenario
  boundary (2026-07-23 premature-stop fix: intra-bar mark WICK no longer triggers it; the frame
  carries ``invalidation_closed_confirmed``, and a None there falls back to the mark for fail-safe)
* ``PROTECTION_DEBT``          — open quantity exceeds the protected quantity
* ``SCENARIO_EXPIRED``         — the tick observed at/after the scenario expiry
* ``TP1_REACHED``              — mark reached the first take-profit (S3: a P4 HOLD judgment-zone
  observation — the touch opens judgment, it no longer forces a partial)
* ``TIME_BUDGET_EXHAUSTED``    — the tick observed at/after the time-budget deadline

Price comparisons are side-correct (long invalidation/liquidation sit below entry, TP1 above;
short is mirrored). A boundary left ``None`` on the snapshot means the input was unavailable, so
the dependent *profit/invalidation* fact **abstains** (conservative — a missing upside boundary
never fabricates a hard exit). The **liquidation guard is the exception**: a ``None`` guard on an
*open* position is a safety blind spot, not a benign abstain, so it emits
``EXCHANGE_DEGRADED_WITH_POSITION`` (P0 protect-or-exit) rather than staying silent. The soft/
conviction facts remain out of this subset and are added by a later slice.

The output is order-deterministic; :func:`resolve_manage_action` then selects the single
highest-priority action. A position with no hard fact emits the single ``NO_MATERIAL_CHANGE``
fallback (resolving to HOLD) so the tick always composes with the resolver, which rejects an
empty fact tuple; later soft slices insert their facts ahead of that fallback.
"""

from __future__ import annotations

import math
from typing import List

from auto_trade.position.models import Situation, SituationFact
from auto_trade.position.evaluations import (
    PredicateState,
    ProducerEvaluationBatchV1,
    build_producer_batch,
)
from auto_trade.position.ports import ManageFrame
from auto_trade.strategies.models import Side


def _breached_downside(mark: float, level: float, side: Side) -> bool:
    """True when a downside barrier is hit for this side (long: mark<=level, short: mark>=level)."""
    return mark <= level if side is Side.LONG else mark >= level


def _classify_hard_facts(frame: ManageFrame) -> tuple[SituationFact, ...]:
    position = frame.position
    side = position.side
    mark = frame.mark_price
    observed_at = frame.observed_at
    frame_ref = f"frame:{frame.frame_id}"
    facts: List[SituationFact] = []

    def _emit(situation: Situation, *evidence: str) -> None:
        facts.append(
            SituationFact(
                situation=situation,
                observed_at=observed_at,
                evidence_refs=tuple(evidence),
            )
        )

    guard = position.liquidation_guard_price
    if guard is not None:
        if _breached_downside(mark, guard, side):
            _emit(
                Situation.LIQUIDATION_IMMINENT,
                frame_ref,
                f"mark:{mark}",
                f"liquidation_guard:{guard}",
            )
    elif position.open_quantity > 0:
        # No liquidation guard on an open position: the 06 buffer read was unavailable. This is
        # a safety blind spot (unguarded exposure), not a benign abstain, so emit the P0 degraded
        # fact and let the resolver protect-or-exit rather than silently hold.
        _emit(
            Situation.EXCHANGE_DEGRADED_WITH_POSITION,
            frame_ref,
            "liquidation_guard:missing",
            f"open_qty:{position.open_quantity}",
        )

    if frame.kill_exit_required:
        _emit(Situation.KILL_EXIT_REQUIRED, frame_ref, "kill:exit_required")

    invalidation = position.invalidation_price
    if invalidation is not None:
        # premature-stop 근본수정 (2026-07-23, 실측: intra-bar wick가 무효화선 스치고 봉은 위로 마감→회복
        # 하는데도 −0.445R 손절당한 케이스 4건, 각 +0.63R 회복). 무효화 이탈은 무효화 TF의 마지막 닫힌봉
        # 종가로 확인한다(frame 조립에서 계산). closed_confirmed=True(확정 이탈→청산)/False(봉 안쪽 마감=
        # wick 회복→청산 안 함)/None(닫힌봉 미가용 → mark 폴백, fail-safe·기존 거동). resting SL·
        # LIQUIDATION_IMMINENT(P0)는 여전히 intra-bar mark 로 발화 = wick 동안의 하드 백스톱(무보호 아님).
        confirmed = position.invalidation_closed_confirmed
        breached = (
            confirmed
            if confirmed is not None
            else _breached_downside(mark, invalidation, side)
        )
        # S1 (2026-07-24) chop-shakeout 결정성 게이트: 닫힌봉이 경계를 넘었어도(``breached``) 그 이탈이
        # marginal(``invalidation_decisive is False`` = ATR 노이즈 밴드 안)이면 STRUCTURAL_INVALIDATION 을
        # 발화하지 않는다 — chop/원웨이 끝물의 false-break 로 전량청산 후 되돌아오는 premature-stop 을 막고,
        # 홀드하며 기존 resting SL(intra-bar mark 백스톱, 불변)에 맡긴다. decisive 가 True(결정적) 또는
        # None(판정 불가/미가용 → fail-safe)이면 기존 거동대로 발화한다. mark-폴백 경로(confirmed=None)는
        # decisive 도 None 이라 항상 발화 = 기존 fail-safe 유지.
        decisive = position.invalidation_decisive
        # Reclaim-tolerance hold (2026-07-25 premature-stop 근본수정): a DECISIVE closed break that
        # RECLAIMS on the next bar (4 BNBUSDT full-exits that reverted +0.52..0.68R — not marginal, so S1
        # cannot catch them) must not full-exit on the first break bar. ``held`` is True only when the
        # break persisted (prior closed bar also beyond the boundary = 2 consecutive breaks); False = a
        # fresh single-bar break (provisional, HOLD one bar); None = < 2 closed bars → fail-safe fire.
        # ``held is not False`` so None/True fire and only a provisional single-bar break is suppressed;
        # the resting SL / LIQUIDATION_IMMINENT (intra-bar mark) back-stop the one-bar hold.
        held = position.invalidation_held
        if breached and decisive is not False and held is not False:
            _emit(
                Situation.STRUCTURAL_INVALIDATION,
                frame_ref,
                f"mark:{mark}",
                f"invalidation:{invalidation}",
                f"closed_confirmed:{confirmed}",
                f"decisive:{decisive}",
                f"held:{held}",
            )

    open_quantity = position.open_quantity
    protected = frame.protected_quantity
    # Tolerance aligned with the effect_store protection-coverage check
    # (``infra/effect_store.py`` uncovered-quantity ``isclose(..., rel_tol=1e-12, abs_tol=1e-12)``)
    # so classifier and store agree on what "fully protected" means. Dust above that band still
    # fires a rearm request here (safety direction); the downstream min-quantity guard absorbs it.
    if (
        open_quantity > 0
        and open_quantity > protected
        and not math.isclose(open_quantity, protected, rel_tol=1e-12, abs_tol=1e-12)
    ):
        _emit(
            Situation.PROTECTION_DEBT,
            frame_ref,
            f"open_qty:{open_quantity}",
            f"protected_qty:{protected}",
        )

    expiry = position.scenario_expiry
    if expiry is not None and observed_at >= expiry:
        _emit(
            Situation.SCENARIO_EXPIRED,
            frame_ref,
            f"observed_at:{observed_at.isoformat()}",
            f"scenario_expiry:{expiry.isoformat()}",
        )

    tp1 = position.take_profit_1
    if tp1 is not None:
        reached = mark >= tp1 if side is Side.LONG else mark <= tp1
        if reached:
            _emit(Situation.TP1_REACHED, frame_ref, f"mark:{mark}", f"tp1:{tp1}")

    deadline = position.time_budget_deadline
    if deadline is not None and observed_at >= deadline:
        _emit(
            Situation.TIME_BUDGET_EXHAUSTED,
            frame_ref,
            f"observed_at:{observed_at.isoformat()}",
            f"time_budget_deadline:{deadline.isoformat()}",
        )

    if not facts:
        # No hard fact fired: emit the explicit NO_MATERIAL_CHANGE fallback so the tick still
        # composes with resolve_manage_action (which rejects an empty fact tuple). Later soft
        # slices add their facts ahead of this fallback rather than beside an empty tuple.
        _emit(Situation.NO_MATERIAL_CHANGE, frame_ref, "no_material_change")

    return tuple(facts)


_HARD_SITUATIONS = (
    Situation.LIQUIDATION_IMMINENT,
    Situation.EXCHANGE_DEGRADED_WITH_POSITION,
    Situation.KILL_EXIT_REQUIRED,
    Situation.STRUCTURAL_INVALIDATION,
    Situation.PROTECTION_DEBT,
    Situation.SCENARIO_EXPIRED,
    Situation.TP1_REACHED,
    Situation.TIME_BUDGET_EXHAUSTED,
    Situation.NO_MATERIAL_CHANGE,
)


def evaluate_hard_situations(frame: ManageFrame) -> ProducerEvaluationBatchV1:
    """Evaluate every hard predicate once, preserving missing-input abstentions."""
    facts = _classify_hard_facts(frame)
    by_situation = {fact.situation: fact for fact in facts}
    position = frame.position
    unavailable = {
        Situation.LIQUIDATION_IMMINENT: position.liquidation_guard_price is None,
        Situation.STRUCTURAL_INVALIDATION: position.invalidation_price is None,
        Situation.SCENARIO_EXPIRED: position.scenario_expiry is None,
        Situation.TP1_REACHED: position.take_profit_1 is None,
        Situation.TIME_BUDGET_EXHAUSTED: position.time_budget_deadline is None,
    }
    rows = []
    for situation in _HARD_SITUATIONS:
        fact = by_situation.get(situation)
        if fact is not None:
            state = PredicateState.FIRED
            reason = "predicate_true"
            refs = fact.evidence_refs
        elif unavailable.get(situation, False):
            state = PredicateState.UNEVALUABLE
            reason = "required_boundary_missing"
            refs = ()
        else:
            state = PredicateState.NOT_FIRED
            reason = "predicate_false"
            refs = ()
        rows.append((situation.value, situation, state, reason, refs))
    return build_producer_batch(
        producer_id="manage.hard",
        producer_version="hard.v1",
        observed_at=frame.observed_at,
        input_payload=frame,
        rows=rows,
    )


def classify_hard_situations(frame: ManageFrame) -> tuple[SituationFact, ...]:
    """Compatibility projection of the canonical three-state hard evaluation."""
    return evaluate_hard_situations(frame).facts


__all__ = ["classify_hard_situations", "evaluate_hard_situations"]
