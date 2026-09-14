from datetime import datetime, timezone

import pytest

from auto_trade.position import llm, models, priority
from auto_trade.position.models import (
    DownstreamRoute,
    ACTION_RISK_ORDER,
    ManageAction,
    Priority,
    Situation,
    SituationFact,
)
from auto_trade.position.priority import _POLICY, resolve_manage_action
from auto_trade.position.stops import enforce_no_retreat
from auto_trade.strategies.models import Side


NOW = datetime(2026, 7, 16, 12, 4, tzinfo=timezone.utc)


def _fact(situation):
    return SituationFact(
        situation=situation,
        observed_at=NOW,
        evidence_refs=(f"evidence:{situation.value}",),
    )


def test_situation_contract_contains_exactly_27_unique_states():
    # 21 Goal-lattice situations + SCALE_IN_INVALIDATED (#22, 42j-b MF6 extension)
    # + MACRO_FAVORABLE_HOLD (#23, B4 soft macro-consumption hold)
    # + SIGNAL_DECAY (#24, S4 signal-driven scale-out replacing TP1 for ExitPolicy scenarios)
    # + PROFIT_BARRIER_REJECTION (#25, S3b structure take-profit at the opposing VPVR barrier).
    # + TARGET_ZONE_REACHED / INVALIDATION_ZONE_APPROACHED (#26-27): P4 judgment begins here;
    # neither coordinate is an immediate order command.
    assert len(Situation) == 27
    assert len({item.value for item in Situation}) == 27


def test_hard_invalidation_beats_positive_runner_and_add_candidates():
    decision = resolve_manage_action(
        position_id="position-1",
        frame_id="frame-1",
        position_version=7,
        facts=(
            _fact(Situation.TREND_ALIVE),
            _fact(Situation.PYRAMID_PROOF_READY),
            _fact(Situation.STRUCTURAL_INVALIDATION),
        ),
    )
    assert decision.situation is Situation.STRUCTURAL_INVALIDATION
    assert decision.action is ManageAction.FULL_EXIT
    assert decision.priority is Priority.P1_HARD_INVALIDATION
    assert set(decision.suppressed_situations) == {
        Situation.TREND_ALIVE,
        Situation.PYRAMID_PROOF_READY,
    }


def test_priority_resolution_is_deterministic_and_order_independent():
    facts = (
        _fact(Situation.TP1_REACHED),
        _fact(Situation.TIME_BUDGET_EXHAUSTED),
        _fact(Situation.NO_MATERIAL_CHANGE),
    )
    first = resolve_manage_action("position-1", "frame-1", 7, facts)
    second = resolve_manage_action("position-1", "frame-1", 7, tuple(reversed(facts)))
    assert first == second
    # TIME_BUDGET_EXHAUSTED (EXIT_OR_REDUCE) now defaults to the conservative
    # FULL_EXIT (rank 0), which wins the P3 tie over TP1's PARTIAL_EXIT.
    assert first.situation is Situation.TIME_BUDGET_EXHAUSTED
    assert first.action is ManageAction.FULL_EXIT


def test_same_priority_prefers_stronger_risk_reduction():
    decision = resolve_manage_action(
        "position-1",
        "frame-1",
        7,
        (
            _fact(Situation.ADVERSE_LIQUIDITY_SHIFT),
            _fact(Situation.REVERSAL_EVIDENCE),
        ),
    )
    assert decision.action is ManageAction.EXIT_ONLY
    assert decision.situation is Situation.REVERSAL_EVIDENCE


@pytest.mark.parametrize(
    ("side", "current", "proposed", "expected"),
    (
        (Side.LONG, 95.0, 96.0, 96.0),
        (Side.LONG, 95.0, 94.0, 95.0),
        (Side.SHORT, 105.0, 104.0, 104.0),
        (Side.SHORT, 105.0, 106.0, 105.0),
    ),
)
def test_stop_no_retreat_is_symmetric(side, current, proposed, expected):
    assert enforce_no_retreat(side, current, proposed) == expected


def test_scenario_expired_defaults_to_full_exit_without_conviction():
    decision = resolve_manage_action(
        "position-1",
        "frame-1",
        7,
        (_fact(Situation.SCENARIO_EXPIRED),),
    )
    assert decision.action is ManageAction.FULL_EXIT
    assert decision.priority is Priority.P2_FORCED_REDUCE


def test_scenario_expired_trail_holds_a_winner_but_flattens_a_loser():
    # TRAIL-AND-HOLD (대표님 2026-07-20): SCENARIO_EXPIRED is LATCHING, so the pre-fix conviction
    # softening to PARTIAL_EXIT nibbled a winner every tick. It now softens to the TIGHTEN_STOP runner
    # trail — but ONLY when the profit gate (``time_axis_hold_permitted``) is set (a still-winning
    # runner). Conviction alone (a losing/unevaluable expired scenario) keeps the conservative FULL_EXIT.
    conviction_only = resolve_manage_action(
        "position-1",
        "frame-1",
        7,
        (_fact(Situation.SCENARIO_EXPIRED),),
        degree_permits_alternate=True,
    )
    assert conviction_only.action is ManageAction.FULL_EXIT
    assert conviction_only.priority is Priority.P2_FORCED_REDUCE

    trail_hold = resolve_manage_action(
        "position-1",
        "frame-1",
        7,
        (_fact(Situation.SCENARIO_EXPIRED),),
        degree_permits_alternate=True,
        time_axis_hold_permitted=True,
    )
    assert trail_hold.action is ManageAction.TIGHTEN_STOP
    assert trail_hold.priority is Priority.P2_FORCED_REDUCE


def test_conviction_reduce_seam_never_softens_hard_invalidation():
    decision = resolve_manage_action(
        "position-1",
        "frame-1",
        7,
        (_fact(Situation.STRUCTURAL_INVALIDATION),),
        degree_permits_alternate=True,
    )
    assert decision.action is ManageAction.FULL_EXIT
    assert decision.priority is Priority.P1_HARD_INVALIDATION


def test_conviction_softening_never_falls_below_same_priority_floor():
    # SCENARIO_EXPIRED (P2, base FULL_EXIT, conviction TIGHTEN_STOP trail) co-fires with
    # REVERSAL_EVIDENCE (P2, base EXIT_ONLY). Even with the profit gate ON, softening the winner to the
    # TIGHTEN_STOP trail (rank 6) would fall below the co-firing EXIT_ONLY floor (rank 1) — the
    # rank-then-soften lattice inversion. The resolver must abandon the softening and keep FULL_EXIT:
    # a genuine adverse P2 (a reversal) overrides trail-and-hold, so the expired winner flattens.
    decision = resolve_manage_action(
        "position-1",
        "frame-1",
        7,
        (_fact(Situation.SCENARIO_EXPIRED), _fact(Situation.REVERSAL_EVIDENCE)),
        degree_permits_alternate=True,
        time_axis_hold_permitted=True,
    )
    assert decision.situation is Situation.SCENARIO_EXPIRED
    assert decision.action is ManageAction.FULL_EXIT
    assert decision.action is not ManageAction.TIGHTEN_STOP


@pytest.mark.parametrize(
    ("situation", "base_action", "alternate_action", "needs_hold_gate"),
    (
        # TRAIL-AND-HOLD (대표님 2026-07-20): the two LATCHING time-axis flattens soften to the
        # TIGHTEN_STOP trail, but ONLY behind the profit gate (``time_axis_hold_permitted``).
        (Situation.SCENARIO_EXPIRED, ManageAction.FULL_EXIT, ManageAction.TIGHTEN_STOP, True),
        (
            Situation.TIME_BUDGET_EXHAUSTED,
            ManageAction.FULL_EXIT,
            ManageAction.TIGHTEN_STOP,
            True,
        ),
        (
            Situation.EVENT_WINDOW_APPROACHING,
            ManageAction.TIGHTEN_STOP,
            ManageAction.TIGHTEN_STOP,
            False,
        ),
        # REGIME_TRANSITION now trails (was HOLD) when conviction is alive — a still-supported runner
        # through a regime shift locks profit via the trail instead of freezing its SL. Ungated (base
        # is already a reduce; the trail self-abstains on a non-winner).
        (Situation.REGIME_TRANSITION, ManageAction.TIGHTEN_STOP, ManageAction.TIGHTEN_STOP, False),
        (Situation.SECONDARY_SIGNAL_SUPPORTS, ManageAction.HOLD, ManageAction.ADD_PARTIAL, False),
    ),
)
def test_x_or_y_seam_uses_base_by_default_and_alternate_with_conviction(
    situation, base_action, alternate_action, needs_hold_gate
):
    facts = (_fact(situation),)
    conservative = resolve_manage_action("position-1", "frame-1", 7, facts)
    assert conservative.action is base_action
    # The two time-axis flatten situations only soften once the trail-and-hold profit gate is set;
    # conviction alone keeps the conservative flatten (a losing/unevaluable expired scenario flattens).
    if needs_hold_gate:
        conviction_only = resolve_manage_action(
            "position-1", "frame-1", 7, facts, degree_permits_alternate=True
        )
        assert conviction_only.action is base_action
    permitted = resolve_manage_action(
        "position-1",
        "frame-1",
        7,
        facts,
        degree_permits_alternate=True,
        # S10: a RISK-INCREASING alternate (SECONDARY HOLD->ADD) additionally needs live
        # conviction — the co-judge is a no-op for every reduce-side row in this table.
        risk_increase_conviction_permits=True,
        time_axis_hold_permitted=True,
    )
    assert permitted.action is alternate_action

    if alternate_action is ManageAction.ADD_PARTIAL:
        # S10 lock: the picture alone must NOT put new risk on.
        picture_only = resolve_manage_action(
            "position-1", "frame-1", 7, facts,
            degree_permits_alternate=True, time_axis_hold_permitted=True,
        )
        assert picture_only.action is base_action


def test_validate_policy_rejects_conviction_action_in_hard_band():
    from auto_trade.position import priority as priority_mod

    bad = {
        Situation.KILL_EXIT_REQUIRED: priority_mod._PolicyEntry(
            Priority.P1_HARD_INVALIDATION,
            ManageAction.FULL_EXIT,
            conviction_action=ManageAction.PARTIAL_EXIT,
        ),
    }
    with pytest.raises(ValueError):
        priority_mod._validate_policy(bad)


def test_validate_policy_rejects_risk_increase_alternate_outside_low_bands():
    from auto_trade.position import priority as priority_mod

    bad = {
        Situation.REGIME_TRANSITION: priority_mod._PolicyEntry(
            Priority.P3_PROFIT_PROTECT,
            ManageAction.PARTIAL_EXIT,
            conviction_action=ManageAction.ADD_PARTIAL,
        ),
    }
    with pytest.raises(ValueError):
        priority_mod._validate_policy(bad)


def test_action_risk_order_has_single_source_of_truth():
    assert priority.ACTION_RISK_ORDER is models.ACTION_RISK_ORDER
    assert llm.ACTION_RISK_ORDER is models.ACTION_RISK_ORDER
    assert not hasattr(priority, "_ACTION_RISK_ORDER")
    assert not hasattr(llm, "_RISK_REDUCTION_ORDER")


def test_cancel_resting_is_produced_only_by_scale_in_invalidated():
    # 42j-b: CANCEL_RESTING is now the SCALE_IN_INVALIDATED policy action (P2), and its SOLE producer.
    assert ManageAction.CANCEL_RESTING in ACTION_RISK_ORDER
    assert _POLICY[Situation.SCALE_IN_INVALIDATED].action is ManageAction.CANCEL_RESTING
    assert _POLICY[Situation.SCALE_IN_INVALIDATED].priority is Priority.P2_FORCED_REDUCE
    producers = {
        situation
        for situation, entry in _POLICY.items()
        if entry.action is ManageAction.CANCEL_RESTING
    }
    assert producers == {Situation.SCALE_IN_INVALIDATED}
    # It is never a conviction alternate (no soft path softens INTO a cancel).
    assert ManageAction.CANCEL_RESTING not in {
        entry.conviction_action for entry in _POLICY.values()
    }


# ==================== S4 실현 액션 판단층 (2026-07-27) ====================


def test_s4_realized_soften_requires_both_gates():
    # ADVERSE/REVERSAL soften ONLY when conviction permits AND the position is a proven winner
    # (realized_reduce_soften_permitted). Either gate alone keeps the unconditional base reduce —
    # a forced reduce on an unproven/losing position can never degrade into a trail/no-op
    # (safety REFUTE S1).
    for situation, base in (
        (Situation.ADVERSE_LIQUIDITY_SHIFT, ManageAction.PARTIAL_EXIT),
        (Situation.REVERSAL_EVIDENCE, ManageAction.EXIT_ONLY),
    ):
        facts = (_fact(situation),)
        assert resolve_manage_action("p", "f", 7, facts).action is base
        assert (
            resolve_manage_action(
                "p", "f", 7, facts, degree_permits_alternate=True
            ).action
            is base
        )  # conviction alone: NOT enough
        assert (
            resolve_manage_action(
                "p", "f", 7, facts, realized_reduce_soften_permitted=True
            ).action
            is base
        )  # proven alone: NOT enough
        softened = resolve_manage_action(
            "p", "f", 7, facts,
            degree_permits_alternate=True,
            realized_reduce_soften_permitted=True,
        )
        assert softened.situation is situation
        assert softened.action is ManageAction.TIGHTEN_STOP  # the trail, never a partial (zeno)


def test_pre_target_p3_warning_does_not_demand_a_partial_floor():
    # 3채널 REFUTE (cross-band swallow): a suppressed UNCONDITIONAL P3 partial demand
    # (SIGNAL_DECAY / PROFIT_BARRIER_REJECTION — no conviction_action of their own) clamps a
    # softened P2 TIGHTEN back to its base, so a decayed signal / structure rejection still banks.
    for p3_peer in (Situation.SIGNAL_DECAY, Situation.PROFIT_BARRIER_REJECTION):
        decision = resolve_manage_action(
            "p", "f", 7,
            (_fact(Situation.ADVERSE_LIQUIDITY_SHIFT), _fact(p3_peer)),
            degree_permits_alternate=True,
            realized_reduce_soften_permitted=True,
        )
        assert decision.situation is Situation.ADVERSE_LIQUIDITY_SHIFT
        assert decision.action is ManageAction.TIGHTEN_STOP, p3_peer


def test_s4_conditional_p3_peer_does_not_clamp_the_soften():
    # A suppressed CONDITIONAL peer (REGIME_TRANSITION has its own conviction_action) would have
    # softened under the same permit — its base rank is not an unconditional demand, so counting it
    # would resurrect the 07-22 churn class. The soften stands.
    decision = resolve_manage_action(
        "p", "f", 7,
        (_fact(Situation.ADVERSE_LIQUIDITY_SHIFT), _fact(Situation.REGIME_TRANSITION)),
        degree_permits_alternate=True,
        realized_reduce_soften_permitted=True,
    )
    assert decision.situation is Situation.ADVERSE_LIQUIDITY_SHIFT
    assert decision.action is ManageAction.TIGHTEN_STOP


def test_s4_reversal_soften_is_clamped_by_a_same_band_adverse_peer():
    # The floor is LIVE for REVERSAL (fixing the pre-review dead-clamp comment): a co-firing
    # ADVERSE peer (same band, base PARTIAL rank 3) reverts REVERSAL's TIGHTEN (rank 6) to the
    # conservative EXIT_ONLY base — a flow-deteriorating reversal always flattens.
    decision = resolve_manage_action(
        "p", "f", 7,
        (_fact(Situation.REVERSAL_EVIDENCE), _fact(Situation.ADVERSE_LIQUIDITY_SHIFT)),
        degree_permits_alternate=True,
        realized_reduce_soften_permitted=True,
    )
    assert decision.situation is Situation.REVERSAL_EVIDENCE
    assert decision.action is ManageAction.EXIT_ONLY


def test_s4_clock_peer_wins_the_election_and_its_soften_is_clamped():
    # Election ordering (not the floor) protects the REVERSAL-vs-clock case: SCENARIO_EXPIRED
    # (rank 0) is elected outright, and ITS soften is clamped by REVERSAL's same-band rank-1 floor.
    decision = resolve_manage_action(
        "p", "f", 7,
        (_fact(Situation.REVERSAL_EVIDENCE), _fact(Situation.SCENARIO_EXPIRED)),
        degree_permits_alternate=True,
        realized_reduce_soften_permitted=True,
        time_axis_hold_permitted=True,
    )
    assert decision.situation is Situation.SCENARIO_EXPIRED
    assert decision.action is ManageAction.FULL_EXIT


def test_s4_expired_trail_and_hold_is_untouched_by_the_cross_band_extension():
    # Regression guard: the cross-band floor counts only UNCONDITIONAL P3 demands, so the
    # trail-and-hold of a lone winning expired runner (no unconditional partial peer) still softens
    # exactly as before S4 — with only conditional/CANCEL peers beside it too.
    lone = resolve_manage_action(
        "p", "f", 7,
        (_fact(Situation.SCENARIO_EXPIRED), _fact(Situation.SCALE_IN_INVALIDATED)),
        time_axis_hold_permitted=True,
    )
    assert lone.action is ManageAction.TIGHTEN_STOP  # CANCEL excluded from the floor, as before
    with_regime = resolve_manage_action(
        "p", "f", 7,
        (_fact(Situation.SCENARIO_EXPIRED), _fact(Situation.REGIME_TRANSITION)),
        time_axis_hold_permitted=True,
    )
    assert with_regime.action is ManageAction.TIGHTEN_STOP  # conditional P3 peer never clamps
    with_decay = resolve_manage_action(
        "p", "f", 7,
        (_fact(Situation.SCENARIO_EXPIRED), _fact(Situation.SIGNAL_DECAY)),
        time_axis_hold_permitted=True,
    )
    # NEW (S4 cross-band): a dead signal is an unconditional partial demand — the expired winner
    # no longer trails past BOTH its clock AND its dead signal; the conservative flatten stands.
    assert with_decay.action is ManageAction.TIGHTEN_STOP


def test_s4_validate_policy_still_passes_at_import():
    # The two new conviction_action rows are in P2 (allowed — only P0/P1 are forbidden) and both
    # alternates are risk-reducing (rank <= HOLD). Re-run the guard explicitly.
    priority._validate_policy(_POLICY)


# ── 소진된 PARTIAL 의 election 해제 (2026-08-11, c527 클래스의 두 번째 인스턴스) ──


def _resolve(*situations, exhausted: bool = False, conviction: bool = False):
    return resolve_manage_action(
        "pos-1",
        "frame-1",
        1,
        tuple(_fact(situation) for situation in situations),
        degree_permits_alternate=conviction,
        partial_budget_exhausted=exhausted,
    )


def test_a_spent_capped_partial_no_longer_starves_the_protective_trail():
    """예산이 소진된 P3 PARTIAL 이 election 을 점유하면 러너 SL 이 영구 동결된다.

    ZENO 가드(2026-07-20)가 첫 partial 에 durable 러너 floor 를 박은 뒤로, 지속 발화하는 사실
    (REGIME_TRANSITION 은 current≠birth 인 동안 **매 틱** 발화)은 두 번째 틱부터 아무것도 줄이지
    못하면서(exhausted → HOLD) **여전히 밴드를 이긴다.** 기하는 당선 액션에만 계산되므로 P4 트레일이
    스톱 후보를 영영 못 내고, SL 이 포지션 잔여 수명 내내 얼어붙는다. ``barrier_facts.py:242`` 가
    같은 클래스를 PROFIT_BARRIER_REJECTION 한 곳에서만 고쳤다.
    """
    frozen = _resolve(Situation.ADVERSE_LIQUIDITY_SHIFT, Situation.TREND_ALIVE)
    assert frozen.situation is Situation.ADVERSE_LIQUIDITY_SHIFT
    assert frozen.action is ManageAction.PARTIAL_EXIT  # 전제: 소진 전에는 P3 가 이긴다

    released = _resolve(
        Situation.ADVERSE_LIQUIDITY_SHIFT, Situation.TREND_ALIVE, exhausted=True
    )
    assert released.situation is Situation.TREND_ALIVE
    assert released.action is ManageAction.TIGHTEN_STOP


def test_the_released_partial_is_still_reported_as_a_firing_fact():
    """해제는 **election** 에서만 일어난다 — 사실 자체는 남아야 한다.

    두 사실 모두 ADD 차단 집합의 구성원이다(REGIME_TRANSITION 은 `_PYRAMID_BLOCK_SITUATIONS`,
    ADVERSE_LIQUIDITY_SHIFT 는 P2 라 `blocking_fact_present` 까지). 생산자에 self-latch 를 다는
    '간단한' 수정은 사실을 집합에서 지워 **레짐 전환·적대 유동성 국면에서 피라미드 ADD 를 풀어버린다**
    (대표님 실패① 끝물 불타기) — 이익 보호 수정이 리스크 증가 부작용을 내는 형태다. 그래서 여기서
    푸는 것은 election 뿐이고 telemetry 는 온전해야 한다.
    """
    released = _resolve(
        Situation.ADVERSE_LIQUIDITY_SHIFT, Situation.TREND_ALIVE, exhausted=True
    )
    assert Situation.ADVERSE_LIQUIDITY_SHIFT in released.suppressed_situations


def test_a_spent_partial_that_conviction_would_soften_keeps_its_election():
    """확신이 살아 있으면 그 대체안(TIGHTEN_STOP)은 실제로 행동 가능하므로 강등하지 않는다 —
    강등하면 같은 액션이 다른 situation 라벨로 기록돼 귀인만 흐려진다."""
    softened = _resolve(
        Situation.REGIME_TRANSITION,
        Situation.TREND_ALIVE,
        exhausted=True,
        conviction=True,
    )
    assert softened.situation is Situation.REGIME_TRANSITION
    assert softened.action is ManageAction.TIGHTEN_STOP


def test_signal_decay_is_never_released_because_it_bypasses_the_cap():
    """SIGNAL_DECAY 는 durable floor 를 우회하고 자기 runner_fraction 으로 self-limit 한다 —
    소진 상태에서도 no-op 이 아니므로 강등 대상이 아니다."""
    decided = _resolve(
        Situation.SIGNAL_DECAY, Situation.TREND_ALIVE, exhausted=True
    )
    assert decided.situation is Situation.SIGNAL_DECAY
    assert decided.action is ManageAction.TIGHTEN_STOP


def test_every_fact_being_a_spent_partial_still_elects_the_base_lattice():
    """아무것도 선택 못 하는 상태를 만들지 않는다(빈 election 금지)."""
    only_spent = _resolve(Situation.REGIME_TRANSITION, exhausted=True)
    assert only_spent.situation is Situation.REGIME_TRANSITION


def test_the_release_never_buys_an_add_with_the_freed_election():
    """적대검수 F2: 트레일을 풀어주려다 **ADD 를 사면 안 된다**.

    소진된 REGIME_TRANSITION 을 놓으면 그 밑에서 P5 PLANNED_LADDER_READY(ADD_PARTIAL,
    RISK_INCREASE)가 올라온다. LADDER 갈래에는 adverse-context 항이 없고 blocking_fact_present 는
    ≤P2 라, 레짐 전환 틱에서 그 rung 을 막고 있던 것은 **lattice 뿐이었다.** 즉 순진한 해제는 확신이
    죽은 틱에 불타기를 켠다(실패① 끝물 불타기) — 이익 보호 수정이 리스크 증가 부작용을 내는 형태다.
    재시도가 RISK_INCREASE 로 라우팅되면 해제를 포기하고 보수적 원 election 을 유지한다.
    """
    decided = _resolve(
        Situation.REGIME_TRANSITION,
        Situation.PLANNED_LADDER_READY,
        exhausted=True,
    )
    assert decided.required_downstream_route is not DownstreamRoute.RISK_INCREASE
    assert decided.situation is Situation.REGIME_TRANSITION


def test_the_release_uses_the_final_action_not_the_pre_floor_one():
    """적대검수 F3: 완화 하한(suppressed-peer mitigation floor)까지 적용된 **최종** 액션으로 판정해야 한다.

    ADVERSE_LIQUIDITY_SHIFT(P2)는 확신이 살아 있으면 TIGHTEN_STOP 으로 부드러워지지만, 동시 발화한
    peer 가 요구하는 완화 하한이 base PARTIAL_EXIT 를 되살린다(TIGHTEN rank 6 > PARTIAL 3). 해제
    판정을 conviction 단계에서만 하면 이 자리에서 fix 가 **아무 일도 하지 않고**, cap 이 HOLD 를
    돌려 러너 SL 이 수정 전과 똑같이 얼어붙는다.
    """
    frozen = _resolve(
        Situation.ADVERSE_LIQUIDITY_SHIFT,
        Situation.SIGNAL_DECAY,
        conviction=True,
    )
    assert frozen.action is ManageAction.PARTIAL_EXIT  # 전제: 하한이 base 를 되살린다

    released = _resolve(
        Situation.ADVERSE_LIQUIDITY_SHIFT,
        Situation.SIGNAL_DECAY,
        conviction=True,
        exhausted=True,
    )
    assert released.situation is Situation.SIGNAL_DECAY
    assert Situation.ADVERSE_LIQUIDITY_SHIFT in released.suppressed_situations


def test_every_capped_partial_situation_is_actually_a_capped_partial():
    """적대검수 F5: 집합에서 원소를 지워도 초록이면 그 집합은 계약이 아니다.

    형제 집합 ``_PYRAMID_BLOCK_SITUATIONS`` 는 기계 유도 assertion 을 갖는다. 여기도 같은 것을 둔다 —
    구성원은 (a) base 가 PARTIAL_EXIT 이고 (b) 생산자에 self-latch 가 없어 지속 발화할 수 있는 것뿐이다.
    SIGNAL_DECAY 는 cap 을 우회하므로, PROFIT_BARRIER_REJECTION 은 생산자가 이미 self-latch 하므로 제외.
    """
    from auto_trade.position.priority import _PARTIAL_BUDGET_CAPPED_SITUATIONS

    for situation in _PARTIAL_BUDGET_CAPPED_SITUATIONS:
        # S1x (2026-09-14, A9 #3): EXHAUSTION_GIVEBACK's base is TIGHTEN_STOP, but its
        # peak-lock-crossed branch resolves to a PARTIAL_EXIT that keeps firing every tick on a
        # proven runner — so it must be capped like the other persistent partials.
        if situation is Situation.EXHAUSTION_GIVEBACK:
            assert _POLICY[situation].action is ManageAction.TIGHTEN_STOP
            continue
        assert _POLICY[situation].action is ManageAction.PARTIAL_EXIT, situation
    assert Situation.SIGNAL_DECAY not in _PARTIAL_BUDGET_CAPPED_SITUATIONS
    assert Situation.PROFIT_BARRIER_REJECTION not in _PARTIAL_BUDGET_CAPPED_SITUATIONS
    # 라이브에서 실제로 지속 발화하는 두 축이 반드시 들어 있어야 한다(102회 발화 실측 ADVERSE 포함).
    assert {
        Situation.REGIME_TRANSITION,
        Situation.ADVERSE_LIQUIDITY_SHIFT,
    } <= _PARTIAL_BUDGET_CAPPED_SITUATIONS


# ── 적대검수 F4: seam 이 반증 가능해야 한다 (배선·유도 둘 다) ──


def test_the_spent_budget_derivation_distinguishes_open_from_spent():
    """에피소드 '개시'와 예산 '소진'은 다르다 — 이걸 혼동하면 정당한 재발화를 취소한다."""
    from types import SimpleNamespace

    from auto_trade.app.manage_execution import _partial_budget_exhausted

    # floor 미설정 = 아직 partial 을 태운 적 없음.
    assert not _partial_budget_exhausted(
        SimpleNamespace(tp1_residual_floor=None, open_quantity=1.0)
    )
    # floor 는 박혔지만 잔여 예산이 실재 = 첫 partial 이 승인량보다 적게 체결된 경우.
    assert not _partial_budget_exhausted(
        SimpleNamespace(tp1_residual_floor=0.6, open_quantity=1.0)
    )
    # 잔량이 floor 에 닿음 = 소진.
    assert _partial_budget_exhausted(
        SimpleNamespace(tp1_residual_floor=0.6, open_quantity=0.6)
    )


def test_both_manage_resolves_receive_the_same_spent_budget_signal():
    """service 의 두 resolve(예비/기하 확정)는 기하만 다르고 나머지는 같아야 한다.

    최종 실행 결정은 두 번째 resolve 다. 한쪽에만 seam 이 전달되면 예비 판정과 실제 실행 판정이
    갈리는데, 그 어긋남은 어떤 테스트도 잡지 못한 채(둘 다 초록) 라이브에서만 드러난다 —
    직전 라운드에 두 번째 호출이 주석 하나로만 지켜지고 있었다.
    """
    import ast
    import inspect

    from auto_trade.position import service

    tree = ast.parse(inspect.getsource(service))
    passed = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        target = node.func
        if not (isinstance(target, ast.Name) and target.id == "resolve_manage_action"):
            continue
        seam = [kw for kw in node.keywords if kw.arg == "partial_budget_exhausted"]
        # facts=scale_in_facts 로 도는 ADD/CANCEL 전용 resolve 들은 포지션 축소 lattice 가 아니다.
        supplies_position_facts = any(
            isinstance(arg, ast.Name) and arg.id == "facts" for arg in node.args
        )
        if supplies_position_facts:
            passed.append(ast.unparse(seam[0].value) if seam else None)
    assert len(passed) == 2, f"포지션 fact 로 도는 resolve 가 2개가 아니다: {passed}"
    assert passed == ["position.partial_budget_exhausted"] * 2, passed


# ── M1-2 / M1-3 (2026-09-03): 판단-존 좌표가 실제 액션을 갖는다 ─────────────────────────────────
#
# 라이브 실측(manage 저널 3,582행 / 실액션 13건 = 0.36%): ``invalidation_zone_approached`` 332건
# 발화에 액션 0, ``TP1_REACHED``·``BREAKEVEN_EARNED`` 발화 0, exit_reviews 승 2건이 전부
# ``missed_runner``. MF7 설계는 "좌표 도달 = 판단 개시, 실제 축소·홀드는 전 신호 맥락이 고른다"였는데
# **그 맥락이 아무것도 고르지 않았다** — P4 HOLD 는 격자에서 구조적으로 아무 액션도 만들 수 없다.
#
# 수술: 두 좌표를 P3 로 올리되 "닿으면 딱"으로 되돌리지 않는다 — 판단(degree/outlook)이 **어느 쪽을
# 할지**를 고른다. 이것이 ``conviction_action`` seam 의 원래 용도이며 REGIME_TRANSITION /
# EVENT_WINDOW_APPROACHING 이 이미 쓰는 관용구다.


def _resolve_zone(situation, *, permits: bool, extra=(), **options):
    return resolve_manage_action(
        "position-zone",
        "frame-zone",
        3,
        (_fact(situation), *(_fact(item) for item in extra)),
        degree_permits_alternate=permits,
        **options,
    )


def test_target_zone_banks_the_declared_target_when_the_picture_stops_supporting_it():
    """M1-2: 선언된 목표대에 닿았는데 그림이 더는 받쳐주지 않으면 **부분 청산**(TP 사다리 1단)."""
    decision = _resolve_zone(Situation.TARGET_ZONE_REACHED, permits=False)

    assert decision.priority is Priority.P3_PROFIT_PROTECT
    assert decision.action is ManageAction.PARTIAL_EXIT
    assert decision.required_downstream_route is DownstreamRoute.RISK_REDUCE


def test_target_zone_banks_even_when_the_picture_holds():
    decision = _resolve_zone(Situation.TARGET_ZONE_REACHED, permits=True)
    assert decision.action is ManageAction.PARTIAL_EXIT
    assert decision.priority is Priority.P3_PROFIT_PROTECT


def test_target_zone_outranks_the_p4_runner_trail():
    """P3 승격의 실질: 목표대 도달이 P4 TREND_ALIVE 트레일보다 먼저 선출된다(그 전엔 동률 HOLD)."""
    decision = _resolve_zone(
        Situation.TARGET_ZONE_REACHED, permits=False, extra=(Situation.TREND_ALIVE,)
    )

    assert decision.situation is Situation.TARGET_ZONE_REACHED
    assert Situation.TREND_ALIVE in decision.suppressed_situations


def test_the_invalidation_judgment_zone_is_deliberately_still_an_observation():
    """M1-3 판정 잠금: 무효화 판단대 접근은 **승격하지 않는다**(발화 332건·액션 0 은 설계다).

    라이브 손실 8건 중 7건이 이미 ``premature_stop`` 이고, 2026-07-23/24/25 세 슬라이스가 바로 그
    경계에서의 wick 청산을 막으려고 존재한다(실측: −0.445R 손절 후 +0.63R 회복 4건). 판단대는 하드
    무효화보다 **한 노이즈 버퍼 더 안쪽**이라, 여기서 축소하면 그 클래스가 더 이르게 재발한다.
    게다가 선언된 사다리 rung 과 같은 좌표라 같은 tick 에 팔고 사는 모순이 된다(§3-J).
    이 결정을 되돌리려면 발화 카운트가 아니라 **그 트레이드오프의 실측**이 근거여야 한다.
    """
    entry = _POLICY[Situation.INVALIDATION_ZONE_APPROACHED]
    assert entry.priority is Priority.P4_HOLD
    assert entry.action is ManageAction.HOLD
    assert entry.conviction_action is None
    decision = _resolve_zone(Situation.INVALIDATION_ZONE_APPROACHED, permits=False)
    assert decision.required_downstream_route is DownstreamRoute.NONE


def test_a_hard_invalidation_still_beats_the_judgment_zone():
    """승격이 안전 불변식을 건드리지 않는다 — P1 구조 무효화는 여전히 전량 청산."""
    decision = _resolve_zone(
        Situation.TARGET_ZONE_REACHED,
        permits=True,
        extra=(Situation.STRUCTURAL_INVALIDATION,),
    )

    assert decision.situation is Situation.STRUCTURAL_INVALIDATION
    assert decision.action is ManageAction.FULL_EXIT


@pytest.mark.parametrize("situation", [Situation.TARGET_ZONE_REACHED])
def test_a_spent_zone_partial_releases_the_election_to_the_protective_trail(situation):
    """ZENO 잠금: 목표대 도달은 **래칭**(가격이 존 안에 머무는 동안 매 tick 참)이라 선출을 놓지
    않으면 러너 SL 이 영구 동결된다(c527 클래스). 캡이 소진되면 선출을 P4 트레일에 양보해야 한다."""
    decision = _resolve_zone(
        situation,
        permits=False,
        extra=(Situation.TREND_ALIVE,),
        partial_budget_exhausted=True,
    )

    assert decision.situation is Situation.TREND_ALIVE
    assert decision.action is ManageAction.TIGHTEN_STOP
    # 해제된 사실은 사라지지 않는다 — 귀인·ADD 차단 소비자가 무엇이 발화했는지 그대로 본다.
    assert situation in decision.suppressed_situations


def test_the_legacy_price_touch_stays_a_p4_observation():
    """경계(§3-J): ``TP1_REACHED`` 는 승격 대상이 **아니다**.

    두 존 사실은 무기가 ``ExitPolicy``(thesis_kind·style·runner_fraction)를 선언한 시나리오에서만
    나오므로 판단층 입력이 존재한다. ``TP1_REACHED`` 는 ``exit_policy=None`` 레거시 경로 전용이라
    (materializer 가 exit_policy 있으면 take_profit_1 을 억제) 완화를 판정할 그림 자체가 없다 —
    S3 가 P4 로 강등한 근거(설계 §3.3 #1 "판단 0인 순수 좌표 터치")가 그 경로에선 그대로 유효하다.
    """
    assert _POLICY[Situation.TP1_REACHED].priority is Priority.P4_HOLD
    assert _POLICY[Situation.TP1_REACHED].action is ManageAction.HOLD
    assert _POLICY[Situation.TP1_REACHED].conviction_action is None


@pytest.mark.parametrize("warning", [Situation.PROFIT_BARRIER_REJECTION, Situation.SIGNAL_DECAY,
                                    Situation.REGIME_TRANSITION, Situation.EVENT_WINDOW_APPROACHING])
def test_pre_target_warning_requires_same_tick_invalidation_to_realize(warning):
    alone = _resolve(warning)
    assert alone.action is ManageAction.TIGHTEN_STOP
    for invalidation, expected in (
        (Situation.THESIS_DISQUALIFIER_FIRED, ManageAction.FULL_EXIT),
        (Situation.STRUCTURAL_INVALIDATION, ManageAction.FULL_EXIT),
        (Situation.REVERSAL_EVIDENCE, ManageAction.EXIT_ONLY),
    ):
        decision = _resolve(warning, invalidation)
        # The P3 partial becomes permissible, but its stronger P1/P2 peer owns the election.
        assert decision.action is expected
        assert warning in decision.suppressed_situations
    at_target = _resolve(warning, Situation.TARGET_ZONE_REACHED)
    assert at_target.situation is Situation.TARGET_ZONE_REACHED
    assert at_target.action is ManageAction.PARTIAL_EXIT
