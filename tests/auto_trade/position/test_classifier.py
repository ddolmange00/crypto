from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.position.classifier import classify_hard_situations, evaluate_hard_situations
from auto_trade.position.evaluations import PredicateState
from auto_trade.position.models import ManageAction, Priority, Situation
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.position.priority import resolve_manage_action
from auto_trade.strategies.models import Side


NOW = datetime(2026, 7, 16, 12, 4, tzinfo=timezone.utc)


def _position(**overrides):
    base = dict(
        position_id="pos-1",
        position_version=3,
        symbol="BTCUSDT",
        side=Side.LONG,
        entry_price=100.0,
        open_quantity=1.0,
        scenario_id="scn-1",
        leg_id="leg-1",
    )
    base.update(overrides)
    return PositionSnapshot(**base)


def _frame(*, mark_price=100.0, kill=False, protected=1.0, position=None, observed_at=NOW):
    return ManageFrame(
        frame_id="frame-1",
        observed_at=observed_at,
        mark_price=mark_price,
        kill_exit_required=kill,
        protected_quantity=protected,
        position=position if position is not None else _position(),
    )


def _situations(frame):
    return {fact.situation for fact in classify_hard_situations(frame)}


# ------------------------------------------------------- healthy / abstain


def test_healthy_position_emits_no_material_change():
    # Fully protected + guarded, mark above entry, all other boundaries None: the classifier
    # emits the single NO_MATERIAL_CHANGE fallback (resolving to HOLD), never an empty tuple.
    pos = _position(liquidation_guard_price=90.0)
    facts = classify_hard_situations(_frame(mark_price=105.0, protected=1.0, position=pos))
    assert {f.situation for f in facts} == {Situation.NO_MATERIAL_CHANGE}


def test_missing_upside_boundaries_abstain_conservatively():
    # Guard present + unbreached; every *other* boundary missing → the non-safety facts abstain
    # rather than fabricate a hard exit, so only the NO_MATERIAL_CHANGE fallback remains.
    pos = _position(
        liquidation_guard_price=50.0,
        invalidation_price=None,
        take_profit_1=None,
        scenario_expiry=None,
        time_budget_deadline=None,
    )
    facts = classify_hard_situations(_frame(mark_price=60.0, position=pos))
    assert {f.situation for f in facts} == {Situation.NO_MATERIAL_CHANGE}


def test_hard_evaluation_distinguishes_missing_boundary_from_false_predicate():
    pos = _position(
        liquidation_guard_price=50.0,
        invalidation_price=None,
        take_profit_1=120.0,
    )
    batch = evaluate_hard_situations(_frame(mark_price=100.0, position=pos))
    states = {item.situation: item.state for item in batch.evaluations}
    assert states[Situation.STRUCTURAL_INVALIDATION] is PredicateState.UNEVALUABLE
    assert states[Situation.TP1_REACHED] is PredicateState.NOT_FIRED
    assert states[Situation.NO_MATERIAL_CHANGE] is PredicateState.FIRED


def test_missing_guard_on_open_position_emits_degraded():
    # A None liquidation guard on an OPEN position is a safety blind spot, not an abstain.
    pos = _position(liquidation_guard_price=None)
    assert Situation.EXCHANGE_DEGRADED_WITH_POSITION in _situations(
        _frame(mark_price=100.0, position=pos)
    )


def test_missing_guard_on_closed_position_abstains():
    # No open exposure → no unguarded-exposure blind spot → no degraded fact.
    pos = _position(liquidation_guard_price=None, open_quantity=0.0)
    frame = _frame(mark_price=100.0, position=pos, protected=0.0)
    assert Situation.EXCHANGE_DEGRADED_WITH_POSITION not in _situations(frame)


# ------------------------------------------------------------ hard facts


def test_kill_exit_required_fires():
    assert Situation.KILL_EXIT_REQUIRED in _situations(_frame(kill=True))


def test_protection_debt_fires_when_open_exceeds_protected():
    assert Situation.PROTECTION_DEBT in _situations(_frame(protected=0.4))


def test_protection_debt_abstains_when_fully_protected():
    assert Situation.PROTECTION_DEBT not in _situations(_frame(protected=1.0))


def test_protection_debt_ignores_float_noise():
    frame = _frame(protected=1.0 - 1e-15)
    assert Situation.PROTECTION_DEBT not in _situations(frame)


def test_protection_debt_fires_on_dust_above_tolerance():
    # 1e-8 uncovered quantity is above the 1e-12 tolerance band (aligned with effect_store), so a
    # rearm request fires (safety direction); the downstream min-quantity guard absorbs the dust.
    frame = _frame(protected=1.0 - 1e-8)
    assert Situation.PROTECTION_DEBT in _situations(frame)


def test_protection_debt_abstains_on_closed_position():
    frame = _frame(protected=0.0, position=_position(open_quantity=0.0))
    assert Situation.PROTECTION_DEBT not in _situations(frame)


def test_scenario_expired_fires_at_or_after_deadline():
    pos = _position(scenario_expiry=NOW - timedelta(minutes=1))
    assert Situation.SCENARIO_EXPIRED in _situations(_frame(position=pos))
    pos_future = _position(scenario_expiry=NOW + timedelta(minutes=1))
    assert Situation.SCENARIO_EXPIRED not in _situations(_frame(position=pos_future))


def test_time_budget_exhausted_fires_at_or_after_deadline():
    pos = _position(time_budget_deadline=NOW)
    assert Situation.TIME_BUDGET_EXHAUSTED in _situations(_frame(position=pos))
    pos_future = _position(time_budget_deadline=NOW + timedelta(seconds=1))
    assert Situation.TIME_BUDGET_EXHAUSTED not in _situations(_frame(position=pos_future))


# ----------------------------------------------- long/short symmetry


@pytest.mark.parametrize(
    ("side", "mark", "guard", "should_fire"),
    (
        (Side.LONG, 90.0, 91.0, True),   # long: mark below guard
        (Side.LONG, 92.0, 91.0, False),
        (Side.SHORT, 110.0, 109.0, True),  # short: mark above guard
        (Side.SHORT, 108.0, 109.0, False),
    ),
)
def test_liquidation_imminent_is_side_symmetric(side, mark, guard, should_fire):
    pos = _position(side=side, liquidation_guard_price=guard)
    fired = Situation.LIQUIDATION_IMMINENT in _situations(_frame(mark_price=mark, position=pos))
    assert fired is should_fire


@pytest.mark.parametrize(
    ("side", "mark", "boundary", "should_fire"),
    (
        (Side.LONG, 94.0, 95.0, True),   # long invalidation sits below entry
        (Side.LONG, 96.0, 95.0, False),
        (Side.SHORT, 106.0, 105.0, True),  # short invalidation sits above entry
        (Side.SHORT, 104.0, 105.0, False),
    ),
)
def test_structural_invalidation_is_side_symmetric(side, mark, boundary, should_fire):
    pos = _position(side=side, invalidation_price=boundary)
    fired = Situation.STRUCTURAL_INVALIDATION in _situations(_frame(mark_price=mark, position=pos))
    assert fired is should_fire


def test_structural_invalidation_uses_closed_bar_confirmation_over_wick():
    # premature-stop 근본수정 (2026-07-23): intra-bar mark 가 무효화선을 관통(wick)해도, 무효화 TF 닫힌봉이
    # 경계 안쪽으로 마감(closed_confirmed=False)했으면 청산 안 함(wick 회복 케이스). 확정(True)이면 청산.
    # None(닫힌봉 미가용)이면 mark 폴백(fail-safe).
    LONG, boundary = Side.LONG, 95.0

    # (1) mark 가 wick 로 경계 관통(94 < 95)했지만 봉은 위로 마감 → closed_confirmed=False → 청산 안 함
    pos_wick = _position(side=LONG, invalidation_price=boundary, invalidation_closed_confirmed=False)
    assert Situation.STRUCTURAL_INVALIDATION not in _situations(
        _frame(mark_price=94.0, position=pos_wick)
    )
    # (2) 닫힌봉이 경계를 넘어 마감 → closed_confirmed=True → mark 가 위여도 청산(확정 이탈)
    pos_confirmed = _position(side=LONG, invalidation_price=boundary, invalidation_closed_confirmed=True)
    assert Situation.STRUCTURAL_INVALIDATION in _situations(
        _frame(mark_price=96.0, position=pos_confirmed)
    )
    # (3) 닫힌봉 미가용(None) → mark 폴백: 관통하면 청산(기존 거동)
    pos_fallback = _position(side=LONG, invalidation_price=boundary, invalidation_closed_confirmed=None)
    assert Situation.STRUCTURAL_INVALIDATION in _situations(
        _frame(mark_price=94.0, position=pos_fallback)
    )


def test_structural_invalidation_decisiveness_gate_suppresses_marginal_chop_break():
    # S1 (2026-07-24) chop-shakeout 게이트: 닫힌봉이 경계를 넘었어도(closed_confirmed=True) 그 이탈이
    # marginal(invalidation_decisive=False, ATR 노이즈 밴드 안)이면 STRUCTURAL_INVALIDATION 을 억제해
    # 홀드한다(premature-stop 방지). decisive=True(결정적) 또는 None(판정 불가·fail-safe)이면 발화.
    LONG, boundary = Side.LONG, 95.0

    # (1) 닫힌봉이 경계를 넘음 + marginal(decisive=False) → 억제(홀드)
    pos_marginal = _position(
        side=LONG,
        invalidation_price=boundary,
        invalidation_closed_confirmed=True,
        invalidation_decisive=False,
    )
    assert Situation.STRUCTURAL_INVALIDATION not in _situations(
        _frame(mark_price=94.0, position=pos_marginal)
    )
    # (2) 닫힌봉 이탈 + 결정적(decisive=True) → 발화(진짜 무효화는 놓치지 않음)
    pos_decisive = _position(
        side=LONG,
        invalidation_price=boundary,
        invalidation_closed_confirmed=True,
        invalidation_decisive=True,
    )
    assert Situation.STRUCTURAL_INVALIDATION in _situations(
        _frame(mark_price=94.0, position=pos_decisive)
    )
    # (3) 닫힌봉 이탈 + 결정성 미판정(decisive=None, 게이트 휴면/ATR 미가용) → 발화(fail-safe = 기존 거동)
    pos_unjudged = _position(
        side=LONG,
        invalidation_price=boundary,
        invalidation_closed_confirmed=True,
        invalidation_decisive=None,
    )
    assert Situation.STRUCTURAL_INVALIDATION in _situations(
        _frame(mark_price=94.0, position=pos_unjudged)
    )


def test_structural_invalidation_reclaim_hold_gate_suppresses_a_fresh_single_bar_break():
    # 2026-07-25 premature-stop 근본수정: a DECISIVE closed break that has NOT yet HELD (invalidation_held
    # =False = a fresh single-bar break, prior bar inside) is suppressed one tick so a next-bar reclaim
    # survives. held True (2 consecutive) / None (< 2 bars, fail-safe) / default None still fire.
    LONG, boundary = Side.LONG, 95.0
    base = dict(side=LONG, invalidation_price=boundary, invalidation_closed_confirmed=True, invalidation_decisive=True)
    # (1) provisional single-bar break (held False) → 억제(홀드)
    assert Situation.STRUCTURAL_INVALIDATION not in _situations(
        _frame(mark_price=94.0, position=_position(**base, invalidation_held=False))
    )
    # (2) the break HELD (held True, 2 consecutive closed breaks) → 발화
    assert Situation.STRUCTURAL_INVALIDATION in _situations(
        _frame(mark_price=94.0, position=_position(**base, invalidation_held=True))
    )
    # (3) held None (< 2 closed bars / fail-safe) → 발화(기존 단일봉 거동)
    assert Situation.STRUCTURAL_INVALIDATION in _situations(
        _frame(mark_price=94.0, position=_position(**base, invalidation_held=None))
    )
    # (4) a caller that does not thread held (default None) still fires — byte-identical.
    assert Situation.STRUCTURAL_INVALIDATION in _situations(
        _frame(mark_price=94.0, position=_position(**base))
    )
    # (4) marginal(decisive=False)이어도 애초에 닫힌봉이 경계 안쪽 마감(confirmed=False)이면 원래 미발화
    pos_not_breached = _position(
        side=LONG,
        invalidation_price=boundary,
        invalidation_closed_confirmed=False,
        invalidation_decisive=False,
    )
    assert Situation.STRUCTURAL_INVALIDATION not in _situations(
        _frame(mark_price=94.0, position=pos_not_breached)
    )


@pytest.mark.parametrize(
    ("side", "mark", "tp1", "should_fire"),
    (
        (Side.LONG, 110.0, 108.0, True),   # long TP1 above entry
        (Side.LONG, 107.0, 108.0, False),
        (Side.SHORT, 90.0, 92.0, True),    # short TP1 below entry
        (Side.SHORT, 93.0, 92.0, False),
    ),
)
def test_tp1_reached_is_side_symmetric(side, mark, tp1, should_fire):
    pos = _position(side=side, take_profit_1=tp1)
    fired = Situation.TP1_REACHED in _situations(_frame(mark_price=mark, position=pos))
    assert fired is should_fire


def test_liquidation_and_tp1_fire_on_exact_boundary_touch():
    # Comparisons are inclusive (``<=``/``>=``): mark == guard and mark == tp1 both fire.
    guarded = _position(side=Side.LONG, liquidation_guard_price=95.0)
    assert Situation.LIQUIDATION_IMMINENT in _situations(_frame(mark_price=95.0, position=guarded))
    tp1_pos = _position(side=Side.LONG, take_profit_1=105.0)
    assert Situation.TP1_REACHED in _situations(_frame(mark_price=105.0, position=tp1_pos))


# ---------------------------------------- evidence + resolver integration


def test_each_fact_carries_frame_scoped_evidence():
    # tp1=101 (valid long geometry, above entry) won't fire at mark 100; force facts via kill.
    pos = _position(take_profit_1=101.0)
    facts = classify_hard_situations(_frame(kill=True, position=pos, mark_price=100.0))
    for fact in facts:
        assert fact.observed_at == NOW
        assert all(ref.strip() for ref in fact.evidence_refs)
        assert any(ref.startswith("frame:frame-1") for ref in fact.evidence_refs)


def test_end_to_end_liquidation_beats_lower_priority_via_resolver():
    # Liquidation (P0/FULL_EXIT) and a concurrent time-budget fact (P3/FULL_EXIT default) fire on the
    # same tick; the resolver selects the safety action and suppresses the lower-priority one.
    # (Liquidation and TP1 cannot co-fire under valid geometry — they sit on opposite sides of
    # entry — so a lower-priority *time* fact carries the concurrency case here.)
    pos = _position(
        side=Side.LONG,
        liquidation_guard_price=95.0,
        time_budget_deadline=NOW - timedelta(minutes=1),
    )
    frame = _frame(mark_price=90.0, position=pos, protected=1.0)
    facts = classify_hard_situations(frame)
    assert Situation.LIQUIDATION_IMMINENT in {f.situation for f in facts}
    assert Situation.TIME_BUDGET_EXHAUSTED in {f.situation for f in facts}

    decision = resolve_manage_action(
        frame.position.position_id,
        frame.frame_id,
        frame.position.position_version,
        facts,
    )
    assert decision.situation is Situation.LIQUIDATION_IMMINENT
    assert decision.action is ManageAction.FULL_EXIT
    assert decision.priority is Priority.P0_SAFETY
    assert Situation.TIME_BUDGET_EXHAUSTED in decision.suppressed_situations


def test_end_to_end_lone_tp1_yields_hold():
    # S3 (2026-07-27, 설계 SSOT §8): the legacy price-touch TP1 is DEMOTED to a P4 HOLD
    # zone-fact. The classifier still emits the touch (it opens judgment), but a LONE touch
    # no longer reduces the position by itself — a real P3 signal/structure fact must decide.
    # Guard present + unbreached so only TP1 fires (no degraded fact to override it).
    pos = _position(side=Side.LONG, take_profit_1=105.0, liquidation_guard_price=95.0)
    frame = _frame(mark_price=106.0, position=pos)
    facts = classify_hard_situations(frame)
    decision = resolve_manage_action(
        frame.position.position_id,
        frame.frame_id,
        frame.position.position_version,
        facts,
    )
    assert decision.situation is Situation.TP1_REACHED
    assert decision.action is ManageAction.HOLD
    assert decision.priority is Priority.P4_HOLD


def test_end_to_end_healthy_frame_holds_via_resolver():
    # A frame with no hard fact yields the NO_MATERIAL_CHANGE fallback, which the resolver
    # accepts (never an empty tuple) and resolves to HOLD.
    pos = _position(side=Side.LONG, liquidation_guard_price=95.0)
    frame = _frame(mark_price=105.0, position=pos, protected=1.0)
    facts = classify_hard_situations(frame)
    assert {f.situation for f in facts} == {Situation.NO_MATERIAL_CHANGE}
    decision = resolve_manage_action(
        frame.position.position_id,
        frame.frame_id,
        frame.position.position_version,
        facts,
    )
    assert decision.situation is Situation.NO_MATERIAL_CHANGE
    assert decision.action is ManageAction.HOLD
    assert decision.priority is Priority.P4_HOLD
