"""P2-M6 — durable ``ReverseProposal`` lifecycle with TERMINAL PROOF.

``CANDIDATE -> EXIT_REQUESTED -> EXIT_TERMINAL -> REVALIDATED -> CONSUMED | EXPIRED``.

The invariant under test is the one that makes a reverse safe in a one-way (no-hedge) venue:
**no opposite entry exists until the current position is PROVABLY flat**, and after that only a
scenario that became available AFTER the terminal exit may re-enter. Partial fills, UNKNOWN orders,
a cancel-with-fill race, an un-reaped protective leg, a crash between exit and re-entry, a stale
version, an expired proposal, and a kill re-trip all keep the permission CLOSED.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.manage.reverse import (
    REVERSE_GATE_NO_PROPOSAL,
    REVERSE_REJECT_EXPIRED,
    REVERSE_REJECT_ILLEGAL,
    REVERSE_REJECT_KILL_RETRIP,
    REVERSE_REJECT_NOT_TERMINAL,
    REVERSE_REJECT_POSITION_OPEN,
    REVERSE_REJECT_SCENARIO_NOT_FRESH,
    REVERSE_REJECT_STALE_VERSION,
    REVERSE_UNCHANGED,
    ReverseGateVerdict,
    ReverseProposal,
    ReverseProposalState,
    consume_reverse_proposal,
    expire_reverse_proposal,
    observe_exit_settlement,
    open_reverse_proposal,
    opposite_entry_permitted,
    request_reverse_exit,
    resolve_opposite_entry_gate,
    revalidate_reverse_proposal,
    reverse_entry_side,
)
from auto_trade.strategy.models import Side

NOW = datetime(2026, 7, 26, 12, 0, tzinfo=timezone.utc)
EXPIRY = NOW + timedelta(minutes=30)


def _open(*, side: Side = Side.LONG, kill_epoch: int = 7) -> ReverseProposal:
    return open_reverse_proposal(
        position_id="pos-1",
        symbol="BTCUSDT",
        exiting_side=side,
        position_version=4,
        kill_epoch=kill_epoch,
        created_at=NOW,
        expires_at=EXPIRY,
        evidence_refs=("frame:frame-1", "situation:reversal_evidence"),
    )


def _requested(**kwargs) -> ReverseProposal:
    proposal = _open(**kwargs)
    transition = request_reverse_exit(
        proposal,
        expected_version=proposal.version,
        exit_effect_id="effect-exit-1",
        at=NOW + timedelta(seconds=1),
    )
    assert transition.accepted
    return transition.proposal


def _terminal(**kwargs) -> ReverseProposal:
    proposal = _requested(**kwargs)
    transition = observe_exit_settlement(
        proposal,
        expected_version=proposal.version,
        residual_quantity=0.0,
        has_unknown_orders=False,
        protective_legs_open=0,
        available_at=NOW + timedelta(seconds=5),
    )
    assert transition.accepted
    assert transition.proposal.state is ReverseProposalState.EXIT_TERMINAL
    return transition.proposal


def _revalidated(**kwargs) -> ReverseProposal:
    proposal = _terminal(**kwargs)
    transition = revalidate_reverse_proposal(
        proposal,
        expected_version=proposal.version,
        scenario_id="scenario-opposite",
        scenario_available_at=NOW + timedelta(seconds=10),
        kill_epoch=proposal.kill_epoch,
        at=NOW + timedelta(seconds=11),
    )
    assert transition.accepted
    return transition.proposal


# --------------------------------------------------------------------------- construction


def test_a_new_proposal_starts_as_candidate() -> None:
    proposal = _open()
    assert proposal.state is ReverseProposalState.CANDIDATE
    assert proposal.version == 1
    assert proposal.exit_effect_id is None
    assert proposal.exit_terminal_at is None
    assert proposal.proposal_id.startswith("reverse-")


def test_proposal_id_is_deterministic_for_the_same_identity() -> None:
    assert _open().proposal_id == _open().proposal_id


def test_proposal_id_separates_position_versions() -> None:
    other = open_reverse_proposal(
        position_id="pos-1",
        symbol="BTCUSDT",
        exiting_side=Side.LONG,
        position_version=5,
        kill_epoch=7,
        created_at=NOW,
        expires_at=EXPIRY,
        evidence_refs=("frame:frame-1",),
    )
    assert other.proposal_id != _open().proposal_id


def test_reverse_entry_side_is_the_mirror_of_the_exiting_side() -> None:
    assert reverse_entry_side(_open(side=Side.LONG)) is Side.SHORT
    assert reverse_entry_side(_open(side=Side.SHORT)) is Side.LONG


def test_expiry_must_follow_creation() -> None:
    with pytest.raises(ValueError, match="expires_at"):
        open_reverse_proposal(
            position_id="pos-1",
            symbol="BTCUSDT",
            exiting_side=Side.LONG,
            position_version=4,
            kill_epoch=7,
            created_at=NOW,
            expires_at=NOW,
            evidence_refs=("frame:frame-1",),
        )


def test_state_field_coherence_is_enforced() -> None:
    # A record claiming EXIT_TERMINAL without the terminal instant is corrupt provenance — a
    # restart must not be able to load a proposal that claims a proof it cannot show.
    proposal = _requested()
    with pytest.raises(ValueError, match="exit_terminal_at"):
        ReverseProposal(
            proposal_id=proposal.proposal_id,
            position_id=proposal.position_id,
            symbol=proposal.symbol,
            exiting_side=proposal.exiting_side,
            state=ReverseProposalState.EXIT_TERMINAL,
            version=proposal.version + 1,
            position_version=proposal.position_version,
            kill_epoch=proposal.kill_epoch,
            created_at=proposal.created_at,
            updated_at=proposal.updated_at,
            expires_at=proposal.expires_at,
            evidence_refs=proposal.evidence_refs,
            exit_effect_id=proposal.exit_effect_id,
            exit_requested_at=proposal.exit_requested_at,
        )


# --------------------------------------------------------------------------- forward path


def test_request_exit_records_the_effect_and_bumps_the_version() -> None:
    proposal = _open()
    transition = request_reverse_exit(
        proposal,
        expected_version=proposal.version,
        exit_effect_id="effect-exit-1",
        at=NOW + timedelta(seconds=1),
    )
    assert transition.accepted
    assert transition.before is ReverseProposalState.CANDIDATE
    assert transition.proposal.state is ReverseProposalState.EXIT_REQUESTED
    assert transition.proposal.version == proposal.version + 1
    assert transition.proposal.exit_effect_id == "effect-exit-1"


def test_full_close_with_no_residual_reaches_exit_terminal() -> None:
    proposal = _terminal()
    assert proposal.exit_terminal_at == NOW + timedelta(seconds=5)


def test_revalidation_requires_a_scenario_available_after_the_terminal_exit() -> None:
    proposal = _revalidated()
    assert proposal.state is ReverseProposalState.REVALIDATED
    assert proposal.revalidated_scenario_id == "scenario-opposite"


def test_consume_closes_the_lifecycle_exactly_once() -> None:
    proposal = _revalidated()
    first = consume_reverse_proposal(
        proposal,
        expected_version=proposal.version,
        intent_id="intent-opposite-1",
        kill_epoch=proposal.kill_epoch,
        symbol_position_open=False,
        at=NOW + timedelta(seconds=12),
    )
    assert first.accepted
    assert first.proposal.state is ReverseProposalState.CONSUMED
    second = consume_reverse_proposal(
        first.proposal,
        expected_version=first.proposal.version,
        intent_id="intent-opposite-2",
        kill_epoch=proposal.kill_epoch,
        symbol_position_open=False,
        at=NOW + timedelta(seconds=13),
    )
    assert not second.accepted
    assert second.reason == REVERSE_REJECT_ILLEGAL
    assert second.proposal is first.proposal


# --------------------------------------------------------------------------- terminal proof


def test_a_partial_fill_never_reaches_terminal() -> None:
    proposal = _requested()
    transition = observe_exit_settlement(
        proposal,
        expected_version=proposal.version,
        residual_quantity=0.4,
        has_unknown_orders=False,
        protective_legs_open=0,
        available_at=NOW + timedelta(seconds=5),
    )
    assert not transition.accepted
    assert transition.reason.startswith(REVERSE_REJECT_NOT_TERMINAL)
    assert transition.proposal.state is ReverseProposalState.EXIT_REQUESTED


def test_unknown_orders_block_terminal_even_at_zero_residual() -> None:
    proposal = _requested()
    transition = observe_exit_settlement(
        proposal,
        expected_version=proposal.version,
        residual_quantity=0.0,
        has_unknown_orders=True,
        protective_legs_open=0,
        available_at=NOW + timedelta(seconds=5),
    )
    assert not transition.accepted
    assert transition.reason.startswith(REVERSE_REJECT_NOT_TERMINAL)
    assert transition.proposal.state is ReverseProposalState.EXIT_REQUESTED


def test_an_open_protective_leg_blocks_terminal() -> None:
    # A cancel/fill race can leave the reduce cancelled with a bracket still live. Until the
    # protection is reaped the position is not provably flat, so no opposite entry may exist.
    proposal = _requested()
    transition = observe_exit_settlement(
        proposal,
        expected_version=proposal.version,
        residual_quantity=0.0,
        has_unknown_orders=False,
        protective_legs_open=1,
        available_at=NOW + timedelta(seconds=5),
    )
    assert not transition.accepted
    assert transition.reason.startswith(REVERSE_REJECT_NOT_TERMINAL)


def test_re_observing_a_settled_terminal_is_an_idempotent_fixpoint() -> None:
    proposal = _terminal()
    transition = observe_exit_settlement(
        proposal,
        expected_version=proposal.version,
        residual_quantity=0.0,
        has_unknown_orders=False,
        protective_legs_open=0,
        available_at=NOW + timedelta(seconds=9),
    )
    assert transition.accepted
    assert transition.reason == REVERSE_UNCHANGED
    assert transition.proposal == proposal  # no version churn, no second terminal event


def test_a_crash_between_exit_and_reentry_resumes_from_the_durable_state() -> None:
    # The durable record is the ONLY thing that survives a restart. Reloading the row and
    # re-observing settlement must produce the same terminal proof and permit nothing more.
    requested = _requested()
    reloaded = ReverseProposal(
        proposal_id=requested.proposal_id,
        position_id=requested.position_id,
        symbol=requested.symbol,
        exiting_side=requested.exiting_side,
        state=requested.state,
        version=requested.version,
        position_version=requested.position_version,
        kill_epoch=requested.kill_epoch,
        created_at=requested.created_at,
        updated_at=requested.updated_at,
        expires_at=requested.expires_at,
        evidence_refs=requested.evidence_refs,
        exit_effect_id=requested.exit_effect_id,
        exit_requested_at=requested.exit_requested_at,
    )
    assert reloaded == requested
    permitted, reason = opposite_entry_permitted(
        reloaded,
        now=NOW + timedelta(seconds=6),
        kill_epoch=reloaded.kill_epoch,
        symbol_position_open=False,
        scenario_available_at=NOW + timedelta(seconds=6),
    )
    assert not permitted
    assert reason == REVERSE_REJECT_ILLEGAL


# --------------------------------------------------------------------------- opposite-entry gate


@pytest.mark.parametrize(
    "state_factory",
    [_open, _requested, _terminal],
)
def test_opposite_entry_is_forbidden_before_revalidation(state_factory) -> None:
    proposal = state_factory()
    permitted, reason = opposite_entry_permitted(
        proposal,
        now=NOW + timedelta(seconds=20),
        kill_epoch=proposal.kill_epoch,
        symbol_position_open=False,
        scenario_available_at=NOW + timedelta(seconds=19),
    )
    assert not permitted
    assert reason


def test_opposite_entry_is_permitted_only_in_revalidated() -> None:
    proposal = _revalidated()
    permitted, reason = opposite_entry_permitted(
        proposal,
        now=NOW + timedelta(seconds=12),
        kill_epoch=proposal.kill_epoch,
        symbol_position_open=False,
        scenario_available_at=NOW + timedelta(seconds=10),
    )
    assert permitted
    assert reason == REVERSE_UNCHANGED


def test_a_kill_retrip_closes_the_gate_at_claim_time() -> None:
    proposal = _revalidated()
    permitted, reason = opposite_entry_permitted(
        proposal,
        now=NOW + timedelta(seconds=12),
        kill_epoch=proposal.kill_epoch + 1,
        symbol_position_open=False,
        scenario_available_at=NOW + timedelta(seconds=10),
    )
    assert not permitted
    assert reason == REVERSE_REJECT_KILL_RETRIP


def test_a_reappeared_position_closes_the_gate_at_claim_time() -> None:
    proposal = _revalidated()
    permitted, reason = opposite_entry_permitted(
        proposal,
        now=NOW + timedelta(seconds=12),
        kill_epoch=proposal.kill_epoch,
        symbol_position_open=True,
        scenario_available_at=NOW + timedelta(seconds=10),
    )
    assert not permitted
    assert reason == REVERSE_REJECT_POSITION_OPEN


def test_a_pre_exit_scenario_is_retired_at_claim_time() -> None:
    # The revalidated scenario must STILL be the post-terminal one at claim: a scenario whose
    # availability predates the terminal exit is a pre-exit thesis and is refused.
    proposal = _revalidated()
    permitted, reason = opposite_entry_permitted(
        proposal,
        now=NOW + timedelta(seconds=12),
        kill_epoch=proposal.kill_epoch,
        symbol_position_open=False,
        scenario_available_at=NOW + timedelta(seconds=4),
    )
    assert not permitted
    assert reason == REVERSE_REJECT_SCENARIO_NOT_FRESH


def test_an_expired_proposal_closes_the_gate() -> None:
    proposal = _revalidated()
    permitted, reason = opposite_entry_permitted(
        proposal,
        now=EXPIRY + timedelta(seconds=1),
        kill_epoch=proposal.kill_epoch,
        symbol_position_open=False,
        scenario_available_at=NOW + timedelta(seconds=10),
    )
    assert not permitted
    assert reason == REVERSE_REJECT_EXPIRED


def test_a_consumed_proposal_closes_the_gate() -> None:
    proposal = _revalidated()
    consumed = consume_reverse_proposal(
        proposal,
        expected_version=proposal.version,
        intent_id="intent-opposite-1",
        kill_epoch=proposal.kill_epoch,
        symbol_position_open=False,
        at=NOW + timedelta(seconds=12),
    ).proposal
    permitted, reason = opposite_entry_permitted(
        consumed,
        now=NOW + timedelta(seconds=13),
        kill_epoch=proposal.kill_epoch,
        symbol_position_open=False,
        scenario_available_at=NOW + timedelta(seconds=10),
    )
    assert not permitted
    assert reason == REVERSE_REJECT_ILLEGAL


# --------------------------------------------------------------------------- rejections


def test_a_stale_version_is_rejected_on_every_transition() -> None:
    proposal = _requested()
    stale = proposal.version - 1
    calls = (
        lambda: request_reverse_exit(
            proposal, expected_version=stale, exit_effect_id="e", at=NOW
        ),
        lambda: observe_exit_settlement(
            proposal,
            expected_version=stale,
            residual_quantity=0.0,
            has_unknown_orders=False,
            protective_legs_open=0,
            available_at=NOW,
        ),
        lambda: revalidate_reverse_proposal(
            proposal,
            expected_version=stale,
            scenario_id="s",
            scenario_available_at=NOW,
            kill_epoch=proposal.kill_epoch,
            at=NOW,
        ),
        lambda: consume_reverse_proposal(
            proposal,
            expected_version=stale,
            intent_id="i",
            kill_epoch=proposal.kill_epoch,
            symbol_position_open=False,
            at=NOW,
        ),
        lambda: expire_reverse_proposal(
            proposal, expected_version=stale, reason="ttl", at=NOW
        ),
    )
    for call in calls:
        transition = call()
        assert not transition.accepted
        assert transition.reason == REVERSE_REJECT_STALE_VERSION
        assert transition.proposal is proposal


def test_revalidation_from_a_non_terminal_state_is_illegal() -> None:
    proposal = _requested()
    transition = revalidate_reverse_proposal(
        proposal,
        expected_version=proposal.version,
        scenario_id="scenario-opposite",
        scenario_available_at=NOW + timedelta(seconds=10),
        kill_epoch=proposal.kill_epoch,
        at=NOW + timedelta(seconds=11),
    )
    assert not transition.accepted
    assert transition.reason == REVERSE_REJECT_ILLEGAL


def test_revalidation_rejects_a_scenario_that_predates_the_terminal_exit() -> None:
    proposal = _terminal()
    transition = revalidate_reverse_proposal(
        proposal,
        expected_version=proposal.version,
        scenario_id="scenario-stale",
        scenario_available_at=proposal.exit_terminal_at,
        kill_epoch=proposal.kill_epoch,
        at=NOW + timedelta(seconds=11),
    )
    assert not transition.accepted
    assert transition.reason == REVERSE_REJECT_SCENARIO_NOT_FRESH


def test_revalidation_rejects_a_kill_retrip() -> None:
    proposal = _terminal()
    transition = revalidate_reverse_proposal(
        proposal,
        expected_version=proposal.version,
        scenario_id="scenario-opposite",
        scenario_available_at=NOW + timedelta(seconds=10),
        kill_epoch=proposal.kill_epoch + 1,
        at=NOW + timedelta(seconds=11),
    )
    assert not transition.accepted
    assert transition.reason == REVERSE_REJECT_KILL_RETRIP


def test_revalidation_rejects_an_expired_proposal() -> None:
    proposal = _terminal()
    transition = revalidate_reverse_proposal(
        proposal,
        expected_version=proposal.version,
        scenario_id="scenario-opposite",
        scenario_available_at=EXPIRY + timedelta(seconds=1),
        kill_epoch=proposal.kill_epoch,
        at=EXPIRY + timedelta(seconds=2),
    )
    assert not transition.accepted
    assert transition.reason == REVERSE_REJECT_EXPIRED


def test_consume_rejects_a_reappeared_position() -> None:
    proposal = _revalidated()
    transition = consume_reverse_proposal(
        proposal,
        expected_version=proposal.version,
        intent_id="intent-opposite-1",
        kill_epoch=proposal.kill_epoch,
        symbol_position_open=True,
        at=NOW + timedelta(seconds=12),
    )
    assert not transition.accepted
    assert transition.reason == REVERSE_REJECT_POSITION_OPEN


def test_expire_is_legal_from_every_non_terminal_state() -> None:
    for factory in (_open, _requested, _terminal, _revalidated):
        proposal = factory()
        transition = expire_reverse_proposal(
            proposal,
            expected_version=proposal.version,
            reason="scenario_retired",
            at=NOW + timedelta(minutes=1),
        )
        assert transition.accepted
        assert transition.proposal.state is ReverseProposalState.EXPIRED
        assert transition.proposal.disposition_reason == "scenario_retired"


def test_expire_is_illegal_from_consumed() -> None:
    proposal = _revalidated()
    consumed = consume_reverse_proposal(
        proposal,
        expected_version=proposal.version,
        intent_id="intent-opposite-1",
        kill_epoch=proposal.kill_epoch,
        symbol_position_open=False,
        at=NOW + timedelta(seconds=12),
    ).proposal
    transition = expire_reverse_proposal(
        consumed,
        expected_version=consumed.version,
        reason="ttl",
        at=NOW + timedelta(minutes=1),
    )
    assert not transition.accepted
    assert transition.reason == REVERSE_REJECT_ILLEGAL


def test_clocks_are_monotonic_across_transitions() -> None:
    proposal = _requested()
    transition = observe_exit_settlement(
        proposal,
        expected_version=proposal.version,
        residual_quantity=0.0,
        has_unknown_orders=False,
        protective_legs_open=0,
        available_at=proposal.updated_at - timedelta(seconds=1),
    )
    assert not transition.accepted
    assert transition.reason == REVERSE_REJECT_ILLEGAL


def test_short_and_long_reverses_are_symmetric() -> None:
    for side in (Side.LONG, Side.SHORT):
        proposal = _revalidated(side=side)
        assert reverse_entry_side(proposal) is (
            Side.SHORT if side is Side.LONG else Side.LONG
        )
        permitted, _ = opposite_entry_permitted(
            proposal,
            now=NOW + timedelta(seconds=12),
            kill_epoch=proposal.kill_epoch,
            symbol_position_open=False,
            scenario_available_at=NOW + timedelta(seconds=10),
        )
        assert permitted


def test_naive_instants_are_rejected() -> None:
    proposal = _open()
    with pytest.raises(ValueError, match="timezone-aware"):
        request_reverse_exit(
            proposal,
            expected_version=proposal.version,
            exit_effect_id="effect-exit-1",
            at=datetime(2026, 7, 26, 12, 0, 1),
        )


def test_negative_residual_is_rejected_as_corrupt_input() -> None:
    proposal = _requested()
    with pytest.raises(ValueError, match="residual_quantity"):
        observe_exit_settlement(
            proposal,
            expected_version=proposal.version,
            residual_quantity=-1.0,
            has_unknown_orders=False,
            protective_legs_open=0,
            available_at=NOW + timedelta(seconds=5),
        )


# --------------------------------------------------------------------------- claim-time gate (⑥)


def _gate(
    *,
    side: Side = Side.SHORT,
    proposals=(),
    now: datetime = NOW + timedelta(seconds=12),
    kill_epoch: int = 7,
    symbol_position_open: bool = False,
    scenario_available_at: datetime = NOW + timedelta(seconds=10),
    symbol: str = "BTCUSDT",
):
    return resolve_opposite_entry_gate(
        symbol=symbol,
        side=side,
        proposals=proposals,
        now=now,
        kill_epoch=kill_epoch,
        symbol_position_open=symbol_position_open,
        scenario_available_at=scenario_available_at,
    )


def test_no_proposal_at_all_passes_unchanged() -> None:
    # THE load-bearing default: with no proposal the entry lane is byte-identical to pre-M6. Until
    # seam 5 creates proposals this resolver is a provable no-op on live traffic.
    decision = _gate(proposals=())
    assert decision.verdict is ReverseGateVerdict.PASS
    assert decision.reason == REVERSE_GATE_NO_PROPOSAL
    assert decision.proposal is None


def test_a_same_side_intent_is_never_governed() -> None:
    # The proposal exits a LONG, so it governs SHORT intents only. A LONG intent on the same symbol
    # is an ordinary re-entry (06 owns it), not a reverse.
    decision = _gate(side=Side.LONG, proposals=(_revalidated(side=Side.LONG),))
    assert decision.verdict is ReverseGateVerdict.PASS


def test_another_symbols_proposal_is_never_governed() -> None:
    decision = _gate(symbol="ETHUSDT", proposals=(_revalidated(),))
    assert decision.verdict is ReverseGateVerdict.PASS


@pytest.mark.parametrize("factory", [_open, _requested])
def test_a_not_yet_flat_proposal_retires_the_opposite_intent(factory) -> None:
    # S1-1: only CANDIDATE / EXIT_REQUESTED are "not yet flat" and retire unconditionally.
    proposal = factory()
    decision = _gate(proposals=(proposal,))
    assert decision.verdict is ReverseGateVerdict.RETIRE
    assert decision.reason == f"reverse_pre_permission:{proposal.state.value}"
    assert decision.proposal is proposal


def test_a_proven_flat_proposal_revalidates_on_a_post_terminal_scenario() -> None:
    # S1-1 THE OPENING GATE: EXIT_TERMINAL + a scenario born after the terminal = REVALIDATE. Before
    # the fix this returned RETIRE, so the chain dead-ended and no reverse could ever open.
    proposal = _terminal()
    decision = _gate(
        proposals=(proposal,), scenario_available_at=proposal.exit_terminal_at + timedelta(seconds=1)
    )
    assert decision.verdict is ReverseGateVerdict.REVALIDATE
    assert decision.proposal is proposal


def test_a_proven_flat_proposal_retires_a_pre_terminal_scenario() -> None:
    proposal = _terminal()
    decision = _gate(
        proposals=(proposal,), scenario_available_at=proposal.exit_terminal_at
    )
    assert decision.verdict is ReverseGateVerdict.RETIRE
    assert decision.reason == REVERSE_REJECT_SCENARIO_NOT_FRESH


def test_a_proven_flat_proposal_blocks_on_a_kill_retrip() -> None:
    proposal = _terminal()
    decision = _gate(
        proposals=(proposal,),
        kill_epoch=proposal.kill_epoch + 1,
        scenario_available_at=proposal.exit_terminal_at + timedelta(seconds=1),
    )
    assert decision.verdict is ReverseGateVerdict.BLOCK
    assert decision.reason == REVERSE_REJECT_KILL_RETRIP


def test_a_revalidated_proposal_consumes_on_a_permitted_claim() -> None:
    proposal = _revalidated()
    decision = _gate(proposals=(proposal,))
    assert decision.verdict is ReverseGateVerdict.CONSUME
    assert decision.proposal is proposal


def test_a_kill_retrip_blocks_rather_than_retires() -> None:
    # BLOCK is retryable (the kill may clear); RETIRE is permanent. Confusing the two would either
    # destroy a legitimate reverse or resurrect a pre-exit one.
    decision = _gate(proposals=(_revalidated(),), kill_epoch=8)
    assert decision.verdict is ReverseGateVerdict.BLOCK
    assert decision.reason == REVERSE_REJECT_KILL_RETRIP


def test_a_reappeared_position_blocks() -> None:
    decision = _gate(proposals=(_revalidated(),), symbol_position_open=True)
    assert decision.verdict is ReverseGateVerdict.BLOCK
    assert decision.reason == REVERSE_REJECT_POSITION_OPEN


def test_a_pre_exit_scenario_blocks() -> None:
    decision = _gate(
        proposals=(_revalidated(),), scenario_available_at=NOW + timedelta(seconds=4)
    )
    assert decision.verdict is ReverseGateVerdict.BLOCK
    assert decision.reason == REVERSE_REJECT_SCENARIO_NOT_FRESH


def test_an_expired_proposal_stops_governing_entirely() -> None:
    """S1-2: an expired proposal must not govern — neither permitting NOR retiring.

    Before the fix the expiry check lived only inside ``opposite_entry_permitted``, which the
    pre-permission branch never reached, so an expired CANDIDATE kept RETIRING every opposite intent
    for the symbol forever. Expiry now drops the proposal from the governing set, so the intent falls
    through to the ordinary 06 path (which still owns the duplicate-position gate).
    """
    for factory in (_open, _requested, _terminal, _revalidated):
        decision = _gate(
            proposals=(factory(),), now=EXPIRY + timedelta(seconds=1)
        )
        assert decision.verdict is ReverseGateVerdict.PASS
        assert decision.reason == REVERSE_GATE_NO_PROPOSAL


def test_terminal_states_stop_governing() -> None:
    proposal = _revalidated()
    consumed = consume_reverse_proposal(
        proposal,
        expected_version=proposal.version,
        intent_id="intent-1",
        kill_epoch=proposal.kill_epoch,
        symbol_position_open=False,
        at=NOW + timedelta(seconds=12),
    ).proposal
    expired = expire_reverse_proposal(
        _open(), expected_version=1, reason="ttl", at=NOW + timedelta(minutes=1)
    ).proposal
    assert _gate(proposals=(consumed, expired)).verdict is ReverseGateVerdict.PASS


def test_one_unproven_flat_forbids_the_reverse_even_beside_a_permitting_peer() -> None:
    # Fail-closed conjunction: in a one-way venue a single un-proven residual is enough to forbid
    # an opposite order, so a stale pre-terminal proposal must not be out-voted by a revalidated one.
    permitting = _revalidated()
    pre_terminal = _requested()
    for ordering in ((permitting, pre_terminal), (pre_terminal, permitting)):
        decision = _gate(proposals=ordering)
        assert decision.verdict is ReverseGateVerdict.RETIRE


def test_gate_election_is_deterministic_across_ordering() -> None:
    older = _revalidated()
    newer = open_reverse_proposal(
        position_id="pos-2",
        symbol="BTCUSDT",
        exiting_side=Side.LONG,
        position_version=9,
        kill_epoch=7,
        created_at=NOW + timedelta(seconds=1),
        expires_at=EXPIRY,
        evidence_refs=("frame:frame-2",),
    )
    revalidated_newer = revalidate_reverse_proposal(
        observe_exit_settlement(
            request_reverse_exit(
                newer,
                expected_version=newer.version,
                exit_effect_id="effect-exit-2",
                at=NOW + timedelta(seconds=2),
            ).proposal,
            expected_version=2,
            residual_quantity=0.0,
            has_unknown_orders=False,
            protective_legs_open=0,
            available_at=NOW + timedelta(seconds=3),
        ).proposal,
        expected_version=3,
        scenario_id="scenario-opposite-2",
        scenario_available_at=NOW + timedelta(seconds=4),
        kill_epoch=7,
        at=NOW + timedelta(seconds=5),
    ).proposal
    for ordering in ((older, revalidated_newer), (revalidated_newer, older)):
        decision = _gate(proposals=ordering)
        assert decision.proposal is revalidated_newer


def test_gate_is_long_short_symmetric() -> None:
    for exiting in (Side.LONG, Side.SHORT):
        proposal = _revalidated(side=exiting)
        entry_side = Side.SHORT if exiting is Side.LONG else Side.LONG
        assert _gate(side=entry_side, proposals=(proposal,)).verdict is (
            ReverseGateVerdict.CONSUME
        )
        assert _gate(side=exiting, proposals=(proposal,)).verdict is (
            ReverseGateVerdict.PASS
        )


def test_gate_rejects_naive_instants() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        _gate(proposals=(_revalidated(),), now=datetime(2026, 7, 26, 12, 0, 12))
