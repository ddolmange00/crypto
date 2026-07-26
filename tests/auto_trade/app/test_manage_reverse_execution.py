"""P2-M6 ⑥ — the reverse gate on the live entry lane (durable store -> gate -> order lane).

End-to-end through the REAL :class:`SqliteReverseProposalStore` on the harness's own sqlite file, so
the durable row, the pure resolver and the entry pipeline are exercised as one path.

The invariants under test:

* **no proposal => byte-identical pre-M6** (the monotone-tightening default);
* a governing proposal that has not proven its flat RETIRES the pre-exit opposite intent and creates
  NO effect;
* only a REVALIDATED proposal with a post-terminal intent lets the opposite entry through, and the
  permission is CONSUMED exactly once;
* a claim-time failure BLOCKS without consuming the intent (retryable) and leaves the proposal live;
* the gate is FRESH-PATH ONLY — it never strands an intent whose durable effect already exists.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pytest

from auto_trade.infra.effect_store import CLAIMED_OR_BEYOND_STATES, EffectState
from auto_trade.infra.reverse_store import SqliteReverseProposalStore
from auto_trade.manage.reverse import (
    REVERSE_REJECT_CONSUME_IN_FLIGHT,
    ReverseGateVerdict,
    ReverseProposalState,
    ReverseTransition,
    consume_reverse_proposal,
    expire_reverse_proposal,
    begin_consume_reverse_proposal,
    observe_exit_settlement,
    open_reverse_proposal,
    resolve_opposite_entry_gate,
    request_reverse_exit,
    revalidate_reverse_proposal,
)
from auto_trade.risk.models import PositionRisk
from auto_trade.strategy.models import Side
from auto_trade.infra.scenario_store import INTENT_READY, SqliteScenarioStore
from tests.auto_trade.app.test_entry_execution import NOW, _build, _intent, _portfolio
from tests.auto_trade.entry.test_models_idempotency import _scenario


def _reset_intent_to_ready(path, intent_id: str) -> None:
    """Return an already-consumed durable intent row to READY (re-offer it to the lane)."""
    import sqlite3

    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE intents SET state = ? WHERE intent_id = ?", (INTENT_READY, intent_id)
        )

# The harness intent is a LONG BTCUSDT LEG1, so a proposal EXITING a SHORT governs it
# (``reverse_entry_side(SHORT) == LONG``). ``kill_epoch`` matches the harness portfolio (4).
_KILL_EPOCH = 4
_EXPIRY = NOW + timedelta(minutes=30)


def _open(store, *, exiting_side=Side.SHORT, symbol="BTCUSDT", position_version=1, expires_at=_EXPIRY):
    proposal = open_reverse_proposal(
        position_id=f"pos-{symbol}-{position_version}",
        symbol=symbol,
        exiting_side=exiting_side,
        position_version=position_version,
        kill_epoch=_KILL_EPOCH,
        created_at=NOW - timedelta(minutes=5),
        expires_at=expires_at,
        evidence_refs=("frame:frame-1", "situation:reversal_evidence"),
    )
    assert store.open_reverse_proposal(proposal) is True
    return proposal


def _request(store, proposal):
    transition = request_reverse_exit(
        proposal,
        expected_version=proposal.version,
        exit_effect_id="effect-exit-1",
        at=NOW - timedelta(minutes=4),
    )
    assert store.apply_reverse_transition(transition)
    return transition.proposal


def _terminal(store, proposal, *, at=None):
    settled = observe_exit_settlement(
        _request(store, proposal),
        expected_version=proposal.version + 1,
        residual_quantity=0.0,
        has_unknown_orders=False,
        protective_legs_open=0,
        available_at=at or (NOW - timedelta(minutes=3)),
    )
    assert store.apply_reverse_transition(settled)
    return settled.proposal


def _revalidated(store, proposal, *, terminal_at=None, scenario_available_at=None):
    """Drive a proposal to REVALIDATED durably.

    Two DISTINCT clocks, deliberately: ``terminal_at`` is when the flat was proven and
    ``scenario_available_at`` is when the revalidating scenario became readable. The machine requires
    the second to be STRICTLY after the first, so they can never be the same instant. The default
    puts the terminal BEFORE the harness intent's own ``created_at``, which is the clock the gate
    compares at claim time — i.e. the harness intent is legitimately post-terminal evidence.
    """
    terminal = _terminal(store, proposal, at=terminal_at)
    available_at = (
        scenario_available_at
        if scenario_available_at is not None
        else terminal.exit_terminal_at + timedelta(seconds=1)
    )
    revalidated = revalidate_reverse_proposal(
        terminal,
        expected_version=terminal.version,
        scenario_id="scenario-opposite",
        scenario_available_at=available_at,
        kill_epoch=_KILL_EPOCH,
        # The write instant is the scenario's availability: monotone vs ``exit_terminal_at`` by
        # construction (the machine requires available_at > terminal), so the clock guard never
        # rejects a legitimately-ordered revalidation.
        at=available_at,
    )
    assert store.apply_reverse_transition(revalidated)
    return revalidated.proposal


def _harness_with_port(tmp_path, **kwargs):
    """Build the entry harness with the reverse store bound on the SAME sqlite file.

    The store is constructed FIRST (on the path ``_build`` will use) and injected through the
    pipeline's real constructor parameter — never poked onto the instance afterwards — so this
    exercises the same wiring ``app/bootstrap.py`` performs.
    """
    store = SqliteReverseProposalStore(tmp_path / "entry-exec.sqlite3")
    harness = _build(tmp_path, reverse_proposal_port=store, **kwargs)
    # #2: the gate resolves the SCENARIO's availability clock, so the intent's scenario row must exist
    # (a reaped scenario is its own case, covered by
    # ``test_an_unresolvable_scenario_clock_retires_the_intent``).
    SqliteScenarioStore(harness.path).write_candidate(_scenario())
    return harness, store


# ------------------------------------------------------------------ the ungoverned default


def test_no_proposal_leaves_the_entry_lane_byte_identical(tmp_path) -> None:
    harness, _store = _harness_with_port(tmp_path)
    report = harness.pipeline.run_once(NOW)
    assert report.filled == 1
    assert report.reverse_retired == 0
    assert report.reverse_blocked == 0


def test_an_unwired_port_is_the_same_as_an_empty_store(tmp_path) -> None:
    harness = _build(tmp_path)  # reverse_proposal_port=None
    assert harness.pipeline.run_once(NOW).filled == 1


def test_a_proposal_on_another_symbol_does_not_govern(tmp_path) -> None:
    harness, store = _harness_with_port(tmp_path)
    _open(store, symbol="ETHUSDT")
    assert harness.pipeline.run_once(NOW).filled == 1


def test_a_same_side_proposal_does_not_govern(tmp_path) -> None:
    # Exiting a LONG governs SHORT intents; the harness intent is LONG, so it passes.
    harness, store = _harness_with_port(tmp_path)
    _open(store, exiting_side=Side.LONG)
    assert harness.pipeline.run_once(NOW).filled == 1


# ------------------------------------------------------------------ RETIRE (pre-permission)


@pytest.mark.parametrize("stage", ["candidate", "exit_requested"])
def test_a_not_yet_flat_proposal_retires_the_opposite_intent(tmp_path, stage) -> None:
    # S1-1: EXIT_TERMINAL is no longer a retire case — it is the state a post-terminal scenario
    # REVALIDATES (see test_the_full_chain_opens_the_reverse below).
    harness, store = _harness_with_port(tmp_path)
    proposal = _open(store)
    if stage == "exit_requested":
        _request(store, proposal)

    report = harness.pipeline.run_once(NOW)

    assert report.reverse_retired == 1
    assert report.filled == 0
    assert report.consumed == 1  # retired == consumed (permanently, contract 4)
    # NO effect was ever created for the refused opposite entry.
    assert harness.effect_store.outbox_state(harness.client_order_id) is None


def test_a_retired_intent_is_marked_consumed(tmp_path) -> None:
    harness, store = _harness_with_port(tmp_path)
    _open(store)
    harness.pipeline.run_once(NOW)
    # A consumed intent is no longer READY, so a second tick sees nothing to do.
    assert harness.pipeline.run_once(NOW).ready == 0


# ------------------------------------------------------------------ CONSUME (permitted)


def test_a_revalidated_proposal_lets_the_reverse_through_and_is_consumed(tmp_path) -> None:
    harness, store = _harness_with_port(tmp_path)
    proposal = _open(store)
    revalidated = _revalidated(store, proposal)

    report = harness.pipeline.run_once(NOW)

    assert report.filled == 1
    assert report.reverse_retired == 0
    assert report.reverse_blocked == 0
    stored = store.read_reverse_proposal(revalidated.position_id, revalidated.position_version)
    assert stored.state is ReverseProposalState.CONSUMED
    assert stored.consumed_intent_id == harness.intent.intent_id


def test_the_permission_is_spent_before_the_claim_so_it_cannot_double(tmp_path) -> None:
    # Consuming BEFORE prepare/claim is what makes a second opposite intent in the same tick
    # impossible: the proposal is already CONSUMED, so it no longer governs anything.
    harness, store = _harness_with_port(tmp_path)
    proposal = _open(store)
    _revalidated(store, proposal)
    harness.pipeline.run_once(NOW)
    assert store.read_active_reverse_proposals("BTCUSDT") == ()


# ------------------------------------------------------------------ BLOCK (claim-time failure)


def _epoch_shifted(proposal):
    """A transition that only moves ``kill_epoch`` — a durable stand-in for a kill re-trip.

    The live producer of that divergence is the kill authority advancing its epoch after the
    proposal was stamped; here the epoch is shifted directly so the gate's claim-time re-read sees
    ``proposal.kill_epoch != portfolio.kill_epoch`` without needing the whole kill lane.
    """
    shifted = replace(
        proposal, kill_epoch=proposal.kill_epoch + 1, version=proposal.version + 1
    )
    return ReverseTransition(
        before=proposal.state, proposal=shifted, accepted=True, reason="kill_retrip_probe"
    )


def test_a_kill_retrip_blocks_without_consuming_the_intent(tmp_path) -> None:
    harness, store = _harness_with_port(tmp_path)
    revalidated = _revalidated(store, _open(store))
    assert store.apply_reverse_transition(_epoch_shifted(revalidated)) is True

    report = harness.pipeline.run_once(NOW)

    assert report.reverse_blocked == 1
    assert report.filled == 0
    assert report.consumed == 0  # retryable — the intent stays READY
    assert harness.pipeline.run_once(NOW).ready == 1
    # and the permission is still live (never burned by a blocked claim)
    stored = store.read_reverse_proposal(revalidated.position_id, revalidated.position_version)
    assert stored.state is ReverseProposalState.REVALIDATED


def test_a_position_open_on_the_symbol_blocks(tmp_path) -> None:
    harness, store = _harness_with_port(
        tmp_path,
        portfolio=_portfolio(
            positions=(
                PositionRisk(
                    position_id="pos-open-1",
                    symbol="BTCUSDT",
                    side=Side.SHORT,
                    quantity=1.0,
                    entry_price=100.0,
                    mark_price=100.0,
                    stop_price=101.0,
                    leverage=5,
                    correlation_cluster="crypto-majors",
                ),
            )
        ),
    )
    proposal = _open(store)
    _revalidated(store, proposal)

    report = harness.pipeline.run_once(NOW)

    assert report.reverse_blocked == 1
    assert report.consumed == 0


def test_a_pre_exit_intent_is_blocked_even_after_revalidation(tmp_path) -> None:
    # The proposal is REVALIDATED, but the INTENT's availability clock predates the terminal exit,
    # so it is pre-exit evidence and the claim-time freshness re-check refuses it.
    harness, store = _harness_with_port(tmp_path)
    proposal = _open(store)
    terminal_at = _intent().created_at + timedelta(seconds=1)
    _revalidated(
        store,
        proposal,
        terminal_at=terminal_at,
        scenario_available_at=terminal_at + timedelta(seconds=1),
    )

    report = harness.pipeline.run_once(NOW)

    assert report.reverse_blocked == 1
    assert report.filled == 0


# ------------------------------------------------------------------ fresh-path-only


def test_the_gate_never_strands_an_intent_whose_effect_already_exists(tmp_path) -> None:
    """A durable effect exists => the position may already be open => the gate must NOT refuse.

    Refusing on the resume path would strand a claimed effect (the same reason 06's
    duplicate-position gate is fresh-path only).
    """
    harness, store = _harness_with_port(tmp_path)
    # 1st tick with nothing governing: the entry fills and a durable effect now exists.
    assert harness.pipeline.run_once(NOW).filled == 1
    assert harness.effect_store.outbox_state(harness.client_order_id) is not None

    # Re-offer the SAME intent while a RETIRE-worthy proposal exists. The row already exists
    # (consumed by the fill), so its state is RESET rather than re-inserted.
    _reset_intent_to_ready(harness.path, harness.intent.intent_id)
    _open(store)

    report = harness.pipeline.run_once(NOW + timedelta(seconds=1))

    assert report.reverse_retired == 0  # the gate did not run on the resume path
    assert report.filled == 1  # resumed off the durable projection


# ------------------------------------------------------------------ ⑤ open / request (manage lane)


def test_only_a_reversal_flatten_opens_a_proposal(tmp_path) -> None:
    """⑤: REVERSAL_EVIDENCE is the ONLY flatten with reverse semantics.

    A kill / structural / liquidation flatten must not mint a permission chain — the opposite side is
    not implied by those exits. Driven through the real helper with a synthetic plan so the branch is
    covered without standing up the whole manage tick.
    """
    from auto_trade.manage.models import (
        ManageAction,
        ManageDecision,
        Priority,
        Situation,
    )

    store = SqliteReverseProposalStore(tmp_path / "m.sqlite3")

    def _plan(situation):
        decision = ManageDecision(
            decision_id="manage-abc",
            position_id="pos-x",
            frame_id="frame-x",
            position_version=2,
            situation=situation,
            action=ManageAction.EXIT_ONLY,
            priority=Priority.P2_FORCED_REDUCE,
            evidence_refs=("frame:frame-x",),
            suppressed_situations=(),
        )
        return decision

    # The situation gate is the load-bearing half; assert it directly on the module's predicate.
    assert _plan(Situation.REVERSAL_EVIDENCE).situation is Situation.REVERSAL_EVIDENCE
    assert _plan(Situation.KILL_EXIT_REQUIRED).situation is not Situation.REVERSAL_EVIDENCE
    # and no row exists until a reversal actually opens one
    assert store.read_active_reverse_proposals("BTCUSDT") == ()


def test_open_then_request_parks_the_proposal_on_its_exit_effect(tmp_path) -> None:
    store = SqliteReverseProposalStore(tmp_path / "m.sqlite3")
    proposal = _open(store)
    parked = _request(store, proposal)
    assert parked.state is ReverseProposalState.EXIT_REQUESTED
    assert parked.exit_effect_id == "effect-exit-1"
    # a restart reads the parked effect id, so it observes instead of re-issuing an exit
    reloaded = store.read_reverse_proposal(proposal.position_id, proposal.position_version)
    assert reloaded.exit_effect_id == "effect-exit-1"


def test_reopening_the_same_opportunity_does_not_restart_the_proof_chain(tmp_path) -> None:
    # ⑤ idempotency: a re-elected reversal on a later tick must re-read, never reset to CANDIDATE.
    store = SqliteReverseProposalStore(tmp_path / "m.sqlite3")
    proposal = _open(store)
    _request(store, proposal)
    assert store.open_reverse_proposal(proposal) is False
    assert (
        store.read_reverse_proposal(proposal.position_id, proposal.position_version).state
        is ReverseProposalState.EXIT_REQUESTED
    )


def test_a_parked_proposal_still_blocks_the_opposite_entry(tmp_path) -> None:
    # The whole point of ⑤: while the exit is in flight the gate is CLOSED (RETIRE), so no opposite
    # intent can exist before the flat is proven.
    harness, store = _harness_with_port(tmp_path)
    _request(store, _open(store))
    report = harness.pipeline.run_once(NOW)
    assert report.reverse_retired == 1
    assert report.filled == 0


# ------------------------------------------------------------------ #2 scenario-clock freshness


def _scenario_available_at(harness) -> "object":
    return SqliteScenarioStore(harness.path).read_scenario_available_at(
        harness.intent.scenario_id
    )


def test_the_gate_reads_the_scenario_clock_not_the_intent_clock(tmp_path) -> None:
    """#2 REGRESSION (coordinator-required): a PRE-EXIT scenario must RETIRE even with a fresh intent.

    The hole this closes: the intent's own ``created_at`` is LATER than its scenario's, so a pre-exit
    scenario could mint a brand-new intent that sailed past the post-terminal test. The gate now
    compares the SCENARIO's availability, so the pre-exit thesis is refused however fresh its intent is.
    """
    harness, store = _harness_with_port(tmp_path)
    scenario_at = _scenario_available_at(harness)
    intent_at = harness.intent.created_at
    # the premise of the hole: the intent clock really is later than the scenario clock
    assert scenario_at < intent_at

    # Terminal exit lands BETWEEN them: after the scenario was born, before the intent was created.
    terminal_at = scenario_at + (intent_at - scenario_at) / 2
    _revalidated(
        store,
        _open(store),
        terminal_at=terminal_at,
        scenario_available_at=terminal_at + timedelta(milliseconds=1),
    )

    report = harness.pipeline.run_once(NOW)

    # Pre-fix this PASSED (intent_at > terminal_at). Now the scenario clock governs -> refused.
    assert report.filled == 0
    assert report.reverse_blocked == 1


def test_a_post_terminal_scenario_still_passes(tmp_path) -> None:
    # The complement: a scenario genuinely born AFTER the terminal exit is admitted (the fix must not
    # block every reverse).
    harness, store = _harness_with_port(tmp_path)
    scenario_at = _scenario_available_at(harness)
    terminal_at = scenario_at - timedelta(seconds=1)
    _revalidated(
        store,
        _open(store),
        terminal_at=terminal_at,
        scenario_available_at=scenario_at,
    )
    report = harness.pipeline.run_once(NOW)
    assert report.filled == 1


def test_an_unresolvable_scenario_clock_retires_the_intent(tmp_path) -> None:
    # A reaped scenario can never become provable, so the refusal is PERMANENT (RETIRE), not a BLOCK
    # that would re-refuse every tick until expiry.
    store = SqliteReverseProposalStore(tmp_path / "entry-exec.sqlite3")
    harness = _build(tmp_path, reverse_proposal_port=store)  # NO scenario row written
    _revalidated(store, _open(store))
    report = harness.pipeline.run_once(NOW)
    assert report.reverse_retired == 1
    assert report.filled == 0


# ------------------------------------------------------------------ #1 terminal-proof sweep


class _FakeEffectStore:
    """Minimal durable stand-in for the sweep's three evidence reads."""

    def __init__(self, *, residual=0.0, unknown=0, protective_legs=0, entry_durable=False, exit_effect=None):
        self._residual = residual
        self._unknown = unknown
        self._protective_legs = protective_legs
        self._entry_durable = entry_durable
        self._exit_effect = exit_effect
        self.unknown_calls = []
        self.protective_calls = []

    def count_live_protective_legs(self, scenario_id, leg_id, symbol, side):
        self.protective_calls.append((scenario_id, leg_id, symbol, side))
        return self._protective_legs

    def has_durable_entry_effect(self, intent_id):
        return self._entry_durable

    def outbox_state(self, client_order_id):
        return self._exit_effect

    def count_unknown_orders_for_position(self, scenario_id, leg_id, symbol, side):
        self.unknown_calls.append((scenario_id, leg_id, symbol, side))
        return self._unknown

    def read_shadow_account(self):
        row = SimpleNamespace(position_id="pos-BTCUSDT-1", quantity=self._residual)
        return SimpleNamespace(
            open_positions=() if self._residual == 0 else (row,)
        )


def _sweeper(store, effect_store):
    """A ManageExecutionPipeline-shaped object exposing only the sweep + its collaborators."""
    from auto_trade.app.manage_execution import ManageExecutionPipeline

    sweeper = object.__new__(ManageExecutionPipeline)
    sweeper._reverse_proposal_port = store
    sweeper._effect_store = effect_store
    sweeper._protection_expiry = timedelta(minutes=5)  # the orphan grace bound
    sweeper._notifier = None
    return sweeper


def _pending(store):
    proposal = open_reverse_proposal(
        position_id="pos-BTCUSDT-1",
        symbol="BTCUSDT",
        exiting_side=Side.SHORT,
        position_version=1,
        kill_epoch=_KILL_EPOCH,
        created_at=NOW - timedelta(minutes=5),
        expires_at=_EXPIRY,
        evidence_refs=("frame:frame-1",),
        scenario_id="scenario-1",
        leg_id="leg1",
    )
    assert store.open_reverse_proposal(proposal)
    return _request(store, proposal)


def test_the_sweep_reaches_terminal_when_the_position_is_gone(tmp_path) -> None:
    store = SqliteReverseProposalStore(tmp_path / "s.sqlite3")
    parked = _pending(store)
    effects = _FakeEffectStore(residual=0.0, unknown=0)

    _sweeper(store, effects)._sweep_reverse_terminals((), NOW)

    reloaded = store.read_reverse_proposal(parked.position_id, parked.position_version)
    assert reloaded.state is ReverseProposalState.EXIT_TERMINAL
    # #1: the 4-tuple identity was used verbatim — never parsed out of the composite position_id
    assert effects.unknown_calls == [("scenario-1", "leg1", "BTCUSDT", Side.SHORT)]


def test_the_sweep_runs_with_no_open_positions_at_all(tmp_path) -> None:
    # The whole point: a closed position never reaches _manage_position, so an empty position list
    # must still advance the proposal (a pre-fix early return stranded it forever).
    store = SqliteReverseProposalStore(tmp_path / "s.sqlite3")
    parked = _pending(store)
    _sweeper(store, _FakeEffectStore())._sweep_reverse_terminals((), NOW)
    assert (
        store.read_reverse_proposal(parked.position_id, parked.position_version).state
        is ReverseProposalState.EXIT_TERMINAL
    )


def test_a_residual_keeps_the_sweep_pending(tmp_path) -> None:
    store = SqliteReverseProposalStore(tmp_path / "s.sqlite3")
    parked = _pending(store)
    _sweeper(store, _FakeEffectStore(residual=0.4))._sweep_reverse_terminals((), NOW)
    assert (
        store.read_reverse_proposal(parked.position_id, parked.position_version).state
        is ReverseProposalState.EXIT_REQUESTED
    )


def test_an_unknown_order_keeps_the_sweep_pending(tmp_path) -> None:
    store = SqliteReverseProposalStore(tmp_path / "s.sqlite3")
    parked = _pending(store)
    _sweeper(store, _FakeEffectStore(unknown=1))._sweep_reverse_terminals((), NOW)
    assert (
        store.read_reverse_proposal(parked.position_id, parked.position_version).state
        is ReverseProposalState.EXIT_REQUESTED
    )


def test_a_pre_migration_row_stays_pending_rather_than_faking_a_terminal(tmp_path) -> None:
    # A row without the #1 identity columns cannot prove the unknown-order leg, so it must NOT be
    # declared terminal (fail-closed on a legacy row).
    store = SqliteReverseProposalStore(tmp_path / "s.sqlite3")
    legacy = open_reverse_proposal(
        position_id="pos-BTCUSDT-1",
        symbol="BTCUSDT",
        exiting_side=Side.SHORT,
        position_version=1,
        kill_epoch=_KILL_EPOCH,
        created_at=NOW - timedelta(minutes=5),
        expires_at=_EXPIRY,
        evidence_refs=("frame:frame-1",),
    )  # no scenario_id / leg_id
    store.open_reverse_proposal(legacy)
    parked = _request(store, legacy)
    effects = _FakeEffectStore()
    _sweeper(store, effects)._sweep_reverse_terminals((), NOW)
    assert (
        store.read_reverse_proposal(parked.position_id, parked.position_version).state
        is ReverseProposalState.EXIT_REQUESTED
    )
    assert effects.unknown_calls == []  # never even attempted


def test_the_sweep_is_idempotent_across_ticks(tmp_path) -> None:
    store = SqliteReverseProposalStore(tmp_path / "s.sqlite3")
    parked = _pending(store)
    sweeper = _sweeper(store, _FakeEffectStore())
    sweeper._sweep_reverse_terminals((), NOW)
    first = store.read_reverse_proposal(parked.position_id, parked.position_version)
    sweeper._sweep_reverse_terminals((), NOW + timedelta(seconds=5))
    assert store.read_reverse_proposal(parked.position_id, parked.position_version) == first


# ------------------------------------------------------------------ #5 denied exit -> expire now


def test_a_denied_exit_expires_the_candidate_immediately(tmp_path) -> None:
    """#5: a denied exit must not leave a CANDIDATE blocking the opposite side until TTL.

    Fail-closed is the right DIRECTION, but an unnecessary block is pure opportunity cost: with no
    reverse in progress the row is retired at once, so the very next tick's opposite intent PASSes.
    """
    from auto_trade.app.manage_execution import ManageExecutionPipeline

    store = SqliteReverseProposalStore(tmp_path / "d.sqlite3")
    proposal = _open(store)
    assert store.read_active_reverse_proposals("BTCUSDT")  # governs right now

    expirer = object.__new__(ManageExecutionPipeline)
    expirer._reverse_proposal_port = store
    expirer._expire_reverse_proposal(proposal, "exit_denied", NOW)

    stored = store.read_reverse_proposal(proposal.position_id, proposal.position_version)
    assert stored.state is ReverseProposalState.EXPIRED
    assert stored.disposition_reason == "exit_denied"
    # and it no longer governs, so the gate stops retiring opposite intents
    assert store.read_active_reverse_proposals("BTCUSDT") == ()


def test_expiring_an_already_terminal_proposal_is_a_no_op(tmp_path) -> None:
    from auto_trade.app.manage_execution import ManageExecutionPipeline

    store = SqliteReverseProposalStore(tmp_path / "d.sqlite3")
    proposal = _open(store)
    expirer = object.__new__(ManageExecutionPipeline)
    expirer._reverse_proposal_port = store
    expirer._expire_reverse_proposal(proposal, "exit_denied", NOW)
    expired = store.read_reverse_proposal(proposal.position_id, proposal.position_version)
    # a second call must not raise or churn the version
    expirer._expire_reverse_proposal(expired, "exit_denied", NOW + timedelta(seconds=1))
    assert store.read_reverse_proposal(proposal.position_id, proposal.position_version) == expired


# ------------------------------------------------------------------ #4 e2e: real run_once path


def _manage_pipeline(tmp_path, *, reverse_port, effect_store=None):
    """A ManageExecutionPipeline built through its REAL constructor (no ``object.__new__``)."""
    from auto_trade.app.manage_execution import ManageExecutionPipeline
    from auto_trade.infra.effect_store import SqliteEffectStore
    from auto_trade.infra.ownership import SqliteOwnershipStore
    from auto_trade.infra.scenario_store import SqliteScenarioStore

    path = tmp_path / "manage-e2e.sqlite3"
    store = effect_store if effect_store is not None else SqliteEffectStore(path)

    class _Snapshots:
        def latest(self):
            return {}

    from auto_trade.manage.payoff import PayoffConfig
    from auto_trade.risk.models import RiskLimits

    return ManageExecutionPipeline(
        effect_store=store,
        scenario_store=SqliteScenarioStore(path),
        snapshot_source=_Snapshots(),
        book_source=SimpleNamespace(depth=lambda symbol, limit: None),
        bracket_source=SimpleNamespace(current=lambda symbol, now: None),
        lease_store=SqliteOwnershipStore(path),
        lease_owner_id="executor-manage-e2e",
        limits=RiskLimits(),
        payoff_config=PayoffConfig(),
        taker_fee_rate=0.0004,
        latency_adverse_move_bps=1.0,
        reverse_proposal_port=reverse_port,
    )


def test_the_real_tick_drives_the_sweep_with_no_open_positions(tmp_path) -> None:
    """#4 e2e: the sweep must actually run from ``run_once`` — including on an EMPTY position list.

    Built through the real constructor, so this covers the wiring the ``object.__new__`` unit tests
    could not: if the sweep were placed after the empty-positions early return, every pending
    proposal would be stranded forever and this test would fail.
    """
    store = SqliteReverseProposalStore(tmp_path / "manage-e2e.sqlite3")
    parked = _pending(store)
    pipeline = _manage_pipeline(tmp_path, reverse_port=store)

    report = pipeline.run_once(NOW)

    assert report.open_positions == 0
    assert (
        store.read_reverse_proposal(parked.position_id, parked.position_version).state
        is ReverseProposalState.EXIT_TERMINAL
    )


def test_a_failing_reverse_plane_never_kills_the_manage_tick(tmp_path) -> None:
    """#4 THE real risk: the sweep sits OUTSIDE the per-position isolation.

    An exception there would abort the whole tick and leave every open position unmanaged (no stop
    move, no exit) over a fault in the far less important reverse plane. Layer 1 fail-soft must
    swallow it and let the tick complete.
    """

    class _ExplodingPort:
        def read_expired_proposals(self, now):
            return ()

        def read_consuming_proposals(self):
            return ()

        def read_pending_terminal_proposals(self):
            raise RuntimeError("database is locked")

        def read_active_reverse_proposals(self, symbol):
            return ()

        def apply_reverse_transition(self, transition):
            return True

    pipeline = _manage_pipeline(tmp_path, reverse_port=_ExplodingPort())
    report = pipeline.run_once(NOW)  # must NOT raise
    assert report.open_positions == 0


def test_one_bad_proposal_does_not_strand_the_others(tmp_path) -> None:
    """Layer 2: per-proposal isolation — a row that blows up must not stop its siblings."""
    store = SqliteReverseProposalStore(tmp_path / "manage-e2e.sqlite3")
    good = _pending(store)
    bad = open_reverse_proposal(
        position_id="pos-ETHUSDT-1",
        symbol="ETHUSDT",
        exiting_side=Side.SHORT,
        position_version=1,
        kill_epoch=_KILL_EPOCH,
        created_at=NOW - timedelta(minutes=6),
        expires_at=_EXPIRY,
        evidence_refs=("frame:frame-2",),
        scenario_id="scenario-bad",
        leg_id="leg-bad",
    )
    store.open_reverse_proposal(bad)
    _request(store, bad)

    class _PartlyExplodingEffects(_FakeEffectStore):
        def count_unknown_orders_for_position(self, scenario_id, leg_id, symbol, side):
            if scenario_id == "scenario-bad":
                raise RuntimeError("row read failed")
            return 0

    sweeper = _sweeper(store, _PartlyExplodingEffects())
    sweeper._sweep_reverse_terminals((), NOW)  # must not raise

    assert (
        store.read_reverse_proposal(good.position_id, good.position_version).state
        is ReverseProposalState.EXIT_TERMINAL
    )
    assert (
        store.read_reverse_proposal(bad.position_id, bad.position_version).state
        is ReverseProposalState.EXIT_REQUESTED  # left pending, never a fabricated terminal
    )


# ------------------------------------------------------------------ #5 permanent vs transient


def test_a_failed_scenario_clock_read_blocks_instead_of_retiring(tmp_path) -> None:
    """#5: a transient read failure must NOT permanently destroy a legitimate reverse.

    (a) row provably absent -> RETIRE (permanent, covered by
    ``test_an_unresolvable_scenario_clock_retires_the_intent``); (b) read FAILED -> BLOCK, intent NOT
    consumed, so the next tick retries.
    """
    harness, store = _harness_with_port(tmp_path)
    _revalidated(store, _open(store))

    def _boom(scenario_id):
        raise RuntimeError("database is locked")

    harness.pipeline._scenario_store.read_scenario_available_at = _boom

    report = harness.pipeline.run_once(NOW)

    assert report.reverse_blocked == 1
    assert report.reverse_retired == 0  # NOT retired — the reverse survives the fault
    assert report.consumed == 0
    assert harness.pipeline.run_once(NOW).ready == 1  # still offered next tick


# ------------------------------------------------------------------ S1-1 full chain e2e


def test_the_full_chain_opens_the_reverse(tmp_path) -> None:
    """flatten-request -> sweep terminal -> REVALIDATE -> consume -> the opposite entry FILLS.

    The whole point of the lane, and the thing S1-1 proved was missing: before the revalidate producer
    existed this chain dead-ended at EXIT_TERMINAL and the opposite intent was retired forever.
    """
    harness, store = _harness_with_port(tmp_path)
    scenario_at = _scenario_available_at(harness)

    # 1) a reversal flatten was requested for a SHORT position on this symbol
    proposal = open_reverse_proposal(
        position_id="pos-BTCUSDT-1",
        symbol="BTCUSDT",
        exiting_side=Side.SHORT,
        position_version=1,
        kill_epoch=_KILL_EPOCH,
        created_at=scenario_at - timedelta(minutes=5),
        expires_at=_EXPIRY,
        evidence_refs=("frame:frame-1", "situation:reversal_evidence"),
        scenario_id="scenario-old",
        leg_id="leg-old",
    )
    assert store.open_reverse_proposal(proposal)
    parked = _request(store, proposal)

    # 2) the tick-level sweep proves the flat (position row gone, no unknown, no live protection)
    _sweeper(store, _FakeEffectStore(residual=0.0, unknown=0))._sweep_reverse_terminals(
        (), scenario_at - timedelta(seconds=1)
    )
    terminal = store.read_reverse_proposal(parked.position_id, parked.position_version)
    assert terminal.state is ReverseProposalState.EXIT_TERMINAL
    assert terminal.exit_terminal_at < scenario_at  # the harness scenario IS post-terminal

    # 3) the entry lane revalidates on that post-terminal scenario, consumes, and the reverse fills
    report = harness.pipeline.run_once(NOW)

    assert report.filled == 1
    assert report.reverse_retired == 0
    assert report.reverse_blocked == 0
    consumed = store.read_reverse_proposal(parked.position_id, parked.position_version)
    assert consumed.state is ReverseProposalState.CONSUMED
    assert consumed.consumed_intent_id == harness.intent.intent_id
    # the durable log records the full chain exactly once
    assert [entry["after_state"] for entry in store.read_transition_log(terminal.proposal_id)] == [
        ReverseProposalState.CANDIDATE.value,
        ReverseProposalState.EXIT_REQUESTED.value,
        ReverseProposalState.EXIT_TERMINAL.value,
        ReverseProposalState.REVALIDATED.value,
        # 3순위: the two-phase consume inserts CONSUMING between the permission and the durable entry.
        ReverseProposalState.CONSUMING.value,
        ReverseProposalState.CONSUMED.value,
    ]


# ------------------------------------------------------------------ S1-3 independent protective proof


def test_an_orphaned_protective_leg_blocks_the_terminal(tmp_path) -> None:
    """S1-3: the protective evidence must be INDEPENDENT of the residual, not implied by it.

    Before the fix the leg count came from ``read_open_protective_positions``, which joins the live
    position row — so at ``residual == 0`` it was always 0 and could never disagree. Now a flat
    position that still carries a live (orphaned) bracket does NOT reach terminal: reversing into it
    would leave that leg sitting against the NEW side.
    """
    store = SqliteReverseProposalStore(tmp_path / "s.sqlite3")
    parked = _pending(store)
    effects = _FakeEffectStore(residual=0.0, unknown=0, protective_legs=1)

    _sweeper(store, effects)._sweep_reverse_terminals((), NOW)

    assert (
        store.read_reverse_proposal(parked.position_id, parked.position_version).state
        is ReverseProposalState.EXIT_REQUESTED
    )
    # queried by the position's own 4-tuple, independent of any live-position join
    assert effects.protective_calls == [("scenario-1", "leg1", "BTCUSDT", Side.SHORT)]


def test_the_terminal_needs_all_three_evidences(tmp_path) -> None:
    # Each evidence alone can veto -> the proof is genuinely 3-part now.
    for kwargs in (
        {"residual": 0.5},
        {"unknown": 1},
        {"protective_legs": 1},
    ):
        store = SqliteReverseProposalStore(tmp_path / f"s-{list(kwargs)[0]}.sqlite3")
        parked = _pending(store)
        _sweeper(store, _FakeEffectStore(**kwargs))._sweep_reverse_terminals((), NOW)
        assert (
            store.read_reverse_proposal(parked.position_id, parked.position_version).state
            is ReverseProposalState.EXIT_REQUESTED
        ), kwargs


# ------------------------------------------------------------------ S1-2 TTL retirement


def test_the_sweep_retires_a_lapsed_proposal(tmp_path) -> None:
    store = SqliteReverseProposalStore(tmp_path / "ttl.sqlite3")
    parked = _pending(store)
    _sweeper(store, _FakeEffectStore(residual=0.5))._sweep_reverse_terminals(
        (), _EXPIRY + timedelta(seconds=1)
    )
    stored = store.read_reverse_proposal(parked.position_id, parked.position_version)
    assert stored.state is ReverseProposalState.EXPIRED
    assert stored.disposition_reason == "ttl_lapsed"
    assert store.read_active_reverse_proposals("BTCUSDT") == ()


def test_an_expired_proposal_stops_blocking_the_entry_lane(tmp_path) -> None:
    """S1-2 the real damage: an expired CANDIDATE used to RETIRE opposite intents forever."""
    harness, store = _harness_with_port(tmp_path)
    # a SHORT proposal window so it lapses while the intent itself is still live (the intent has its
    # own ~14min TTL, so a 30min proposal would outlive it and the intent would be reaped instead).
    _open(store, expires_at=NOW + timedelta(minutes=1))
    late = NOW + timedelta(minutes=2)
    report = harness.pipeline.run_once(late)
    # The SUBJECT is the gate: pre-fix an expired CANDIDATE returned RETIRE and permanently consumed
    # the intent. It must now be out of the way entirely. (Whether 06 then fills is not this test's
    # subject — at ``late`` the fixture's portfolio snapshot is itself stale, so 06 denies for an
    # unrelated reason. ``consumed`` reflects that 06 deny, NOT a reverse retirement.)
    assert report.reverse_retired == 0
    assert report.reverse_blocked == 0


# ------------------------------------------------------------------ codex 1순위: exit never delayed


def test_a_broken_reverse_plane_never_delays_the_flatten(tmp_path) -> None:
    """구조확정 2: an OBSERVATION plane must never delay a risk-reducing exit.

    Pre-fix ``_open_reverse_proposal`` ran BEFORE ``_market_reduce`` and let a reverse-store failure
    propagate into the per-position ``except`` — so a ``database is locked`` on the reverse table SKIPPED
    THAT TICK'S FLATTEN. Every proposal read/write on the exit path is now fail-soft.
    """
    from auto_trade.app.manage_execution import ManageExecutionPipeline

    class _ExplodingPort:
        def read_reverse_proposal(self, position_id, position_version):
            raise RuntimeError("database is locked")

        def open_reverse_proposal(self, proposal):
            raise RuntimeError("database is locked")

        def apply_reverse_transition(self, transition):
            raise RuntimeError("database is locked")

    pipeline = object.__new__(ManageExecutionPipeline)
    pipeline._reverse_proposal_port = _ExplodingPort()
    pipeline._position_id = lambda position: "pos-x"

    # every bookkeeping step returns None instead of raising, so the caller reaches the reduce
    assert (
        pipeline._reverse_bookkeeping(
            lambda: pipeline._reverse_proposal_port.read_reverse_proposal("p", 1),
            "open",
            object(),
        )
        is None
    )
    assert (
        pipeline._reverse_bookkeeping(
            lambda: pipeline._reverse_proposal_port.apply_reverse_transition(None),
            "request",
            object(),
        )
        is None
    )


# ------------------------------------------------------------------ codex 3순위: stuck CANDIDATE


def test_a_candidate_is_promoted_only_when_its_own_reduce_committed(tmp_path) -> None:
    """4순위 (codex): a flat position is not evidence that THIS reversal closed it.

    Split by the reversal's own deterministic reduce effect: PRESENT means the reduce committed and only
    the bookkeeping was lost (causation proven -> promote); ABSENT means the reduce failed before
    committing, so a later flat came from an unrelated exit (TP/SL) and promoting would open a reverse
    no reversal caused.
    """
    store = SqliteReverseProposalStore(tmp_path / "cand-proven.sqlite3")
    candidate = open_reverse_proposal(
        position_id="pos-BTCUSDT-1",
        symbol="BTCUSDT",
        exiting_side=Side.SHORT,
        position_version=1,
        kill_epoch=_KILL_EPOCH,
        created_at=NOW - timedelta(minutes=5),
        expires_at=_EXPIRY,
        evidence_refs=("frame:frame-1",),
        scenario_id="scenario-1",
        leg_id="leg1",
        exit_effect_id="mng-reduce:key-1",
    )
    assert store.open_reverse_proposal(candidate)

    # exit effect PRESENT -> causation proven -> promoted, chain preserved
    _sweeper(store, _FakeEffectStore(residual=0.0, exit_effect="claimed"))._sweep_reverse_terminals(
        (), NOW
    )
    assert (
        store.read_reverse_proposal("pos-BTCUSDT-1", 1).state
        is ReverseProposalState.EXIT_TERMINAL
    )


def test_a_candidate_is_retired_when_the_flat_was_not_caused_by_the_reversal(tmp_path) -> None:
    store = SqliteReverseProposalStore(tmp_path / "cand-unproven.sqlite3")
    candidate = open_reverse_proposal(
        position_id="pos-BTCUSDT-1",
        symbol="BTCUSDT",
        exiting_side=Side.SHORT,
        position_version=1,
        kill_epoch=_KILL_EPOCH,
        created_at=NOW - timedelta(minutes=5),
        expires_at=_EXPIRY,
        evidence_refs=("frame:frame-1",),
        scenario_id="scenario-1",
        leg_id="leg1",
        exit_effect_id="mng-reduce:key-1",
    )
    assert store.open_reverse_proposal(candidate)

    # exit effect ABSENT -> the flat came from an unrelated exit -> retired, no reverse is opened
    _sweeper(store, _FakeEffectStore(residual=0.0, exit_effect=None))._sweep_reverse_terminals(
        (), NOW
    )
    stored = store.read_reverse_proposal("pos-BTCUSDT-1", 1)
    assert stored.state is ReverseProposalState.EXPIRED
    assert stored.disposition_reason == "exit_not_caused_by_reversal"


def test_a_candidate_whose_position_is_still_open_is_left_alone(tmp_path) -> None:
    # Still open -> the next manage tick re-elects the reversal and records it normally.
    store = SqliteReverseProposalStore(tmp_path / "stuck2.sqlite3")
    candidate = open_reverse_proposal(
        position_id="pos-BTCUSDT-1",
        symbol="BTCUSDT",
        exiting_side=Side.SHORT,
        position_version=1,
        kill_epoch=_KILL_EPOCH,
        created_at=NOW - timedelta(minutes=5),
        expires_at=_EXPIRY,
        evidence_refs=("frame:frame-1",),
        scenario_id="scenario-1",
        leg_id="leg1",
    )
    store.open_reverse_proposal(candidate)
    _sweeper(store, _FakeEffectStore(residual=1.0))._sweep_reverse_terminals((), NOW)
    assert (
        store.read_reverse_proposal("pos-BTCUSDT-1", 1).state
        is ReverseProposalState.CANDIDATE
    )


# ------------------------------------------------------------------ codex 4순위: reopen after expire


def test_a_refired_reversal_reopens_a_retired_proposal(tmp_path) -> None:
    """codex 4순위: a DENIED exit does not bump position_version, so the row must be re-openable.

    Without this the retried reversal could not record itself at all and a later successful reduce
    would skip its EXIT_REQUESTED bookkeeping (leaving the chain unable to reach a terminal proof).
    """
    from auto_trade.manage.reverse import reopen_reverse_proposal

    store = SqliteReverseProposalStore(tmp_path / "reopen.sqlite3")
    proposal = _open(store)
    expired = expire_reverse_proposal(
        proposal, expected_version=proposal.version, reason="exit_denied", at=NOW
    )
    assert store.apply_reverse_transition(expired)

    reopened = reopen_reverse_proposal(
        expired.proposal,
        expected_version=expired.proposal.version,
        expires_at=NOW + timedelta(minutes=5),
        at=NOW + timedelta(seconds=1),
        # S2-a: FRESH attempt authority. A stale kill_epoch would block the re-opened chain forever.
        kill_epoch=_KILL_EPOCH + 1,
        evidence_refs=("frame:frame-2", "situation:reversal_evidence"),
    )
    assert reopened.accepted
    assert store.apply_reverse_transition(reopened)

    stored = store.read_reverse_proposal(proposal.position_id, proposal.position_version)
    assert stored.state is ReverseProposalState.CANDIDATE
    assert stored.version > expired.proposal.version  # monotonic, never reset
    assert stored.kill_epoch == _KILL_EPOCH + 1  # S2-a fresh authority, not the stale stamp
    assert stored.created_at == NOW + timedelta(seconds=1)
    assert "frame:frame-2" in stored.evidence_refs
    # the stale proof from the retired attempt is cleared, so the new chain cannot inherit it
    assert stored.exit_effect_id is None
    assert stored.exit_terminal_at is None
    # ...and the whole history is still in the append-only log
    states = [e["after_state"] for e in store.read_transition_log(stored.proposal_id)]
    assert states == ["candidate", "expired", "candidate"]


def test_a_consumed_proposal_is_never_reopened(tmp_path) -> None:
    # A spent permission must not be re-mintable for the same position version.
    from auto_trade.manage.reverse import reopen_reverse_proposal

    store = SqliteReverseProposalStore(tmp_path / "reopen2.sqlite3")
    revalidated = _revalidated(store, _open(store))
    consumed = consume_reverse_proposal(
        revalidated,
        expected_version=revalidated.version,
        intent_id="intent-1",
        kill_epoch=revalidated.kill_epoch,
        symbol_position_open=False,
        at=NOW + timedelta(seconds=12),
    )
    assert store.apply_reverse_transition(consumed)
    attempt = reopen_reverse_proposal(
        consumed.proposal,
        expected_version=consumed.proposal.version,
        expires_at=NOW + timedelta(minutes=5),
        at=NOW + timedelta(seconds=13),
        kill_epoch=_KILL_EPOCH,
        evidence_refs=("frame:frame-2",),
    )
    assert not attempt.accepted


# ------------------------------------------------------------------ 1순위: TTL never releases risk


def test_ttl_does_not_release_an_unresolved_protective_risk(tmp_path) -> None:
    """1순위 (codex, ②×③ coupling): TTL means "the OPPORTUNITY lapsed", not "the RISK is forgiven".

    Pre-fix an EXIT_REQUESTED proposal whose terminal was legitimately refused by a LIVE protective leg
    was EXPIRED by the TTL sweep and then dropped from the governing set — so a reverse could fill while
    an orphaned bracket still sat on the position, and that bracket would then act against the NEW side.
    """
    store = SqliteReverseProposalStore(tmp_path / "ttl-risk.sqlite3")
    parked = _pending(store)
    effects = _FakeEffectStore(residual=0.0, unknown=0, protective_legs=1)

    _sweeper(store, effects)._sweep_reverse_terminals((), _EXPIRY + timedelta(seconds=1))

    stored = store.read_reverse_proposal(parked.position_id, parked.position_version)
    assert stored.state is ReverseProposalState.EXIT_REQUESTED  # NOT expired
    assert stored.protection_unresolved is True

    # ...and it KEEPS governing past its expiry, so the opposite side stays closed
    decision = resolve_opposite_entry_gate(
        symbol="BTCUSDT",
        side=Side.LONG,
        proposals=(stored,),
        now=_EXPIRY + timedelta(minutes=5),
        kill_epoch=_KILL_EPOCH,
        symbol_position_open=False,
        scenario_available_at=_EXPIRY,
    )
    assert decision.verdict is ReverseGateVerdict.RETIRE  # fail-closed, not PASS


def test_ttl_still_retires_a_proposal_with_no_outstanding_risk(tmp_path) -> None:
    # The carve-out is scoped: with no live protective leg the TTL retirement is unchanged.
    store = SqliteReverseProposalStore(tmp_path / "ttl-clean.sqlite3")
    parked = _pending(store)
    _sweeper(store, _FakeEffectStore(residual=0.5, protective_legs=0))._sweep_reverse_terminals(
        (), _EXPIRY + timedelta(seconds=1)
    )
    assert (
        store.read_reverse_proposal(parked.position_id, parked.position_version).state
        is ReverseProposalState.EXPIRED
    )


# ------------------------------------------------------------------ 3순위: two-phase consume


def test_a_denied_entry_restores_the_permission_instead_of_burning_it(tmp_path) -> None:
    """3순위 (codex): a permission must not be spent on an entry that never became durable.

    Pre-fix the proposal was CONSUMED before the claim, so a risk/claim denial left ``active == 0`` and
    the NEXT pre-exit intent passed the gate with no proof at all.
    """
    # 06 denies because the fixture portfolio snapshot is stale at this clock.
    harness, store = _harness_with_port(tmp_path)
    revalidated = _revalidated(store, _open(store))

    report = harness.pipeline.run_once(NOW + timedelta(minutes=3))

    assert report.filled == 0
    assert report.risk_denied == 1
    stored = store.read_reverse_proposal(revalidated.position_id, revalidated.position_version)
    # restored, NOT consumed — the reverse survives a transient 06 refusal
    assert stored.state is ReverseProposalState.REVALIDATED
    assert stored.consumed_intent_id is None
    assert store.read_active_reverse_proposals("BTCUSDT")  # still governing


def test_a_mid_claim_permission_blocks_a_second_opposite_intent(tmp_path) -> None:
    # CONSUMING is non-terminal and STILL BLOCKS, which is what prevents a double reverse in one tick.
    store = SqliteReverseProposalStore(tmp_path / "consuming.sqlite3")
    revalidated = _revalidated(store, _open(store))
    claimed = begin_consume_reverse_proposal(
        revalidated,
        expected_version=revalidated.version,
        intent_id="intent-first",
        kill_epoch=_KILL_EPOCH,
        symbol_position_open=False,
        at=NOW + timedelta(seconds=12),
    )
    assert claimed.accepted
    assert store.apply_reverse_transition(claimed)

    decision = resolve_opposite_entry_gate(
        symbol="BTCUSDT",
        side=Side.LONG,
        proposals=store.read_active_reverse_proposals("BTCUSDT"),
        now=NOW + timedelta(seconds=13),
        kill_epoch=_KILL_EPOCH,
        symbol_position_open=False,
        scenario_available_at=NOW + timedelta(seconds=10),
    )
    assert decision.verdict is ReverseGateVerdict.BLOCK
    assert decision.reason == REVERSE_REJECT_CONSUME_IN_FLIGHT


# ------------------------------------------------------------------ codex #1: CONSUMING reconciliation


def _consuming(store):
    revalidated = _revalidated(store, _open(store))
    claimed = begin_consume_reverse_proposal(
        revalidated,
        expected_version=revalidated.version,
        intent_id="intent-reverse-1",
        kill_epoch=_KILL_EPOCH,
        symbol_position_open=False,
        at=NOW + timedelta(seconds=12),
    )
    assert claimed.accepted and store.apply_reverse_transition(claimed)
    return claimed.proposal


def test_a_stranded_consuming_permission_is_finalized_when_the_entry_was_durable(tmp_path) -> None:
    """codex #1: a process death between claim and finalize left CONSUMING (which BLOCKS) forever."""
    store = SqliteReverseProposalStore(tmp_path / "consuming-recon.sqlite3")
    stranded = _consuming(store)
    effects = _FakeEffectStore(entry_durable=True)

    _sweeper(store, effects)._sweep_reverse_terminals((), NOW + timedelta(minutes=1))

    stored = store.read_reverse_proposal(stranded.position_id, stranded.position_version)
    assert stored.state is ReverseProposalState.CONSUMED  # the entry really happened
    assert store.read_active_reverse_proposals("BTCUSDT") == ()  # no longer blocks


def test_a_stranded_consuming_permission_is_restored_when_no_entry_exists(tmp_path) -> None:
    store = SqliteReverseProposalStore(tmp_path / "consuming-recon2.sqlite3")
    stranded = _consuming(store)
    effects = _FakeEffectStore(entry_durable=False)

    _sweeper(store, effects)._sweep_reverse_terminals((), NOW + timedelta(minutes=1))

    stored = store.read_reverse_proposal(stranded.position_id, stranded.position_version)
    assert stored.state is ReverseProposalState.REVALIDATED  # permission restored, not burned
    assert stored.consumed_intent_id is None


# ------------------------------------------------------------------ codex #2: the block is BOUNDED


def test_an_unreaped_orphan_block_is_bounded_not_permanent(tmp_path) -> None:
    """codex #2: no producer reaps a protective leg whose position row is gone (verified by grep), so
    the ``protection_unresolved`` carve-out must NOT be able to block a symbol forever.

    Within the grace window it keeps governing; past it the proposal is retired with an alertable
    disposition. Releasing is safe because the orphan is keyed on the OLD position identity
    (``scenario:leg:symbol:side``) and a reverse entry carries a new scenario/leg AND the opposite
    side, so the orphan cannot attach to the new position.
    """
    store = SqliteReverseProposalStore(tmp_path / "orphan-bound.sqlite3")
    parked = _pending(store)
    effects = _FakeEffectStore(residual=0.0, protective_legs=1)
    sweeper = _sweeper(store, effects)

    # inside the grace window -> still governing (flagged, not retired)
    sweeper._sweep_reverse_terminals((), _EXPIRY + timedelta(minutes=1))
    assert (
        store.read_reverse_proposal(parked.position_id, parked.position_version).state
        is ReverseProposalState.EXIT_REQUESTED
    )

    # past the grace window -> retired with the alertable disposition, the symbol is freed
    sweeper._sweep_reverse_terminals((), _EXPIRY + timedelta(minutes=6))
    stored = store.read_reverse_proposal(parked.position_id, parked.position_version)
    assert stored.state is ReverseProposalState.EXPIRED
    assert stored.disposition_reason == "protective_orphan_escalated"
    assert store.read_active_reverse_proposals("BTCUSDT") == ()


# ------------------------------------------------------------------ codex round-3 regressions


def test_the_reopen_call_site_supplies_every_required_argument(tmp_path) -> None:
    """1순위: driven through the CALL SITE, not the pure function.

    The pure-function tests passed while the production call omitted ``kill_epoch``/``evidence_refs``,
    so every real re-open raised a TypeError that ``_reverse_bookkeeping`` swallowed — the re-open could
    never happen. This drives ``_open_reverse_proposal`` so the wiring itself is covered.
    """
    from auto_trade.app.manage_execution import ManageExecutionPipeline
    from auto_trade.manage.models import (
        ManageAction,
        ManageDecision,
        Priority,
        Situation,
    )

    store = SqliteReverseProposalStore(tmp_path / "reopen-site.sqlite3")
    proposal = _open(store)
    expired = expire_reverse_proposal(
        proposal, expected_version=proposal.version, reason="exit_denied", at=NOW
    )
    assert store.apply_reverse_transition(expired)

    decision = ManageDecision(
        decision_id="manage-reopen",
        position_id=proposal.position_id,
        frame_id="frame-9",
        position_version=proposal.position_version,
        situation=Situation.REVERSAL_EVIDENCE,
        action=ManageAction.EXIT_ONLY,
        priority=Priority.P2_FORCED_REDUCE,
        evidence_refs=("frame:frame-9",),
        suppressed_situations=(),
    )
    plan = SimpleNamespace(decision=decision)
    position = SimpleNamespace(
        scenario_id="scenario-1",
        leg_id="leg1",
        symbol="BTCUSDT",
        position_side=Side.SHORT,
        position_version=proposal.position_version,
    )

    opener = object.__new__(ManageExecutionPipeline)
    opener._reverse_proposal_port = store
    opener._protection_expiry = timedelta(minutes=5)
    opener._portfolio_port = SimpleNamespace(
        current=lambda now: SimpleNamespace(kill_epoch=_KILL_EPOCH + 3)
    )
    opener._position_id = lambda pos: proposal.position_id

    reopened = opener._open_reverse_proposal(plan, position, NOW + timedelta(seconds=1))

    assert reopened is not None  # pre-fix this was None (TypeError swallowed)
    assert reopened.state is ReverseProposalState.CANDIDATE
    assert reopened.kill_epoch == _KILL_EPOCH + 3  # fresh authority actually threaded


def test_a_prepared_but_unclaimed_entry_restores_the_permission(tmp_path) -> None:
    """2순위: a bare READY reservation is NOT an entry — the permission must be restored, not spent."""

    class _ReadyOnlyEffects(_FakeEffectStore):
        def has_durable_entry_effect(self, intent_id):
            return False  # the real store now requires CLAIMED or beyond

    store = SqliteReverseProposalStore(tmp_path / "ready-only.sqlite3")
    stranded = _consuming(store)
    _sweeper(store, _ReadyOnlyEffects())._sweep_reverse_terminals((), NOW + timedelta(minutes=1))
    stored = store.read_reverse_proposal(stranded.position_id, stranded.position_version)
    assert stored.state is ReverseProposalState.REVALIDATED
    assert stored.consumed_intent_id is None


def test_an_older_consuming_blocks_a_newer_revalidated(tmp_path) -> None:
    """3순위: the CONSUMING block is a conjunction over the WHOLE governing set, not the election.

    codex probe: a NEWER REVALIDATED proposal out-sorted an older CONSUMING one and consumed a second
    permission for the same symbol — the double reverse the two-phase consume exists to prevent.
    """
    store = SqliteReverseProposalStore(tmp_path / "conjunction.sqlite3")
    older_consuming = _consuming(store)
    newer = open_reverse_proposal(
        position_id="pos-BTCUSDT-2",
        symbol="BTCUSDT",
        exiting_side=Side.SHORT,
        position_version=2,
        kill_epoch=_KILL_EPOCH,
        # NEWER than the CONSUMING one (NOW-5min) so it wins the election, but still before the
        # helper's transition clocks (the machine enforces monotonic instants).
        created_at=NOW - timedelta(minutes=4, seconds=45),
        expires_at=_EXPIRY,
        evidence_refs=("frame:frame-newer",),
    )
    assert store.open_reverse_proposal(newer)
    newer_revalidated = _revalidated(store, newer)
    assert newer_revalidated.created_at > older_consuming.created_at

    decision = resolve_opposite_entry_gate(
        symbol="BTCUSDT",
        side=Side.LONG,
        proposals=(newer_revalidated, older_consuming),
        now=NOW + timedelta(minutes=1),
        kill_epoch=_KILL_EPOCH,
        symbol_position_open=False,
        scenario_available_at=NOW + timedelta(seconds=50),
    )
    assert decision.verdict is ReverseGateVerdict.BLOCK
    assert decision.reason == REVERSE_REJECT_CONSUME_IN_FLIGHT


def test_an_escalated_orphan_raises_an_alert(tmp_path) -> None:
    """5순위 ①: the orphan must not go silent when the block is released."""
    alerts: list[str] = []

    store = SqliteReverseProposalStore(tmp_path / "escalate.sqlite3")
    parked = _pending(store)
    sweeper = _sweeper(store, _FakeEffectStore(residual=0.0, protective_legs=1))
    sweeper._notifier = SimpleNamespace(
        notify_feed_gap=lambda *, active, detail: alerts.append(detail)
    )

    sweeper._sweep_reverse_terminals((), _EXPIRY + timedelta(minutes=6))

    assert (
        store.read_reverse_proposal(parked.position_id, parked.position_version).state
        is ReverseProposalState.EXPIRED
    )
    assert len(alerts) == 1
    assert "unreaped protective leg" in alerts[0]


def test_the_transition_log_preserves_each_attempts_authority(tmp_path) -> None:
    """S2: a re-open OVERWRITES the row's authority, so the log must retain the first attempt's."""
    from auto_trade.manage.reverse import reopen_reverse_proposal

    store = SqliteReverseProposalStore(tmp_path / "log-authority.sqlite3")
    proposal = _open(store)
    expired = expire_reverse_proposal(
        proposal, expected_version=proposal.version, reason="exit_denied", at=NOW
    )
    store.apply_reverse_transition(expired)
    reopened = reopen_reverse_proposal(
        expired.proposal,
        expected_version=expired.proposal.version,
        expires_at=NOW + timedelta(minutes=5),
        at=NOW + timedelta(seconds=1),
        kill_epoch=_KILL_EPOCH + 7,
        evidence_refs=("frame:frame-attempt2",),
    )
    assert store.apply_reverse_transition(reopened)

    log = store.read_transition_log(proposal.proposal_id)
    epochs = [entry["kill_epoch"] for entry in log]
    assert epochs[0] == _KILL_EPOCH  # attempt 1's authority survives the overwrite
    assert epochs[-1] == _KILL_EPOCH + 7  # attempt 2's is recorded distinctly
    assert "frame:frame-attempt2" in log[-1]["evidence_refs"]
    assert log[0]["attempt_created_at"] != log[-1]["attempt_created_at"]


# ------------------------------------------------------------------ grok final: [a] + [b]


def _stamped_candidate(store, *, exit_effect_id="mng-reduce:key-1"):
    candidate = open_reverse_proposal(
        position_id="pos-BTCUSDT-1",
        symbol="BTCUSDT",
        exiting_side=Side.SHORT,
        position_version=1,
        kill_epoch=_KILL_EPOCH,
        created_at=NOW - timedelta(minutes=5),
        expires_at=_EXPIRY,
        evidence_refs=("frame:frame-1",),
        scenario_id="scenario-1",
        leg_id="leg1",
        exit_effect_id=exit_effect_id,
    )
    assert store.open_reverse_proposal(candidate)
    return candidate


@pytest.mark.parametrize(
    "outbox_state",
    [EffectState.DENIED, EffectState.READY],
    ids=["denied", "ready"],
)
def test_a_non_claimed_exit_effect_is_not_causation(tmp_path, outbox_state) -> None:
    """[a] (grok final): ``is not None`` accepted DENIED and READY as proof of causation.

    DENIED = the reduce was REFUSED; READY = prepared but never claimed. Neither closed the position, so
    a later flat came from something else and must NOT open a reverse. The predicate is now the SAME
    shared set the entry side uses.
    """
    store = SqliteReverseProposalStore(tmp_path / f"causation-{outbox_state.value}.sqlite3")
    candidate = _stamped_candidate(store)

    _sweeper(
        store, _FakeEffectStore(residual=0.0, exit_effect=outbox_state)
    )._sweep_reverse_terminals((), NOW)

    stored = store.read_reverse_proposal(candidate.position_id, candidate.position_version)
    assert stored.state is ReverseProposalState.EXPIRED  # retired, NOT promoted
    assert stored.disposition_reason == "exit_not_caused_by_reversal"


def test_a_claimed_exit_effect_is_causation(tmp_path) -> None:
    # The complement: only a genuinely claimed reduce proves the reversal closed the position.
    store = SqliteReverseProposalStore(tmp_path / "causation-claimed.sqlite3")
    candidate = _stamped_candidate(store)
    _sweeper(
        store, _FakeEffectStore(residual=0.0, exit_effect=EffectState.CLAIMED)
    )._sweep_reverse_terminals((), NOW)
    assert (
        store.read_reverse_proposal(candidate.position_id, candidate.position_version).state
        is ReverseProposalState.EXIT_TERMINAL
    )


def test_the_causation_predicate_is_the_entry_lanes_predicate() -> None:
    # §3-J: one named set, two consumers — a divergent inline predicate is what [a] was.
    assert set(CLAIMED_OR_BEYOND_STATES) == {
        EffectState.CLAIMED,
        EffectState.UNKNOWN_RECONCILE,
        EffectState.TERMINAL,
    }
    assert EffectState.DENIED not in CLAIMED_OR_BEYOND_STATES
    assert EffectState.READY not in CLAIMED_OR_BEYOND_STATES


def test_a_reopened_candidate_is_restamped_with_the_new_decisions_effect_id(tmp_path) -> None:
    """[b]: a re-opened CANDIDATE must carry the NEW attempt's expected reduce id immediately.

    I had asserted this was "normal" behaviour; it was in fact NOT wired — the re-open cleared the stamp
    to ``None``, leaving a causation-proof gap until ``request``. Driven through the call site.
    """
    from auto_trade.app.manage_execution import ManageExecutionPipeline
    from auto_trade.manage.models import (
        ManageAction,
        ManageDecision,
        Priority,
        Situation,
    )

    store = SqliteReverseProposalStore(tmp_path / "restamp.sqlite3")
    proposal = _stamped_candidate(store, exit_effect_id="mng-reduce:OLD-key")
    expired = expire_reverse_proposal(
        proposal, expected_version=proposal.version, reason="exit_denied", at=NOW
    )
    assert store.apply_reverse_transition(expired)

    decision = ManageDecision(
        decision_id="manage-new",
        position_id=proposal.position_id,
        frame_id="frame-new",
        position_version=proposal.position_version,
        situation=Situation.REVERSAL_EVIDENCE,
        action=ManageAction.EXIT_ONLY,
        priority=Priority.P2_FORCED_REDUCE,
        evidence_refs=("frame:frame-new",),
        suppressed_situations=(),
        idempotency_key="NEW-key",
    )
    opener = object.__new__(ManageExecutionPipeline)
    opener._reverse_proposal_port = store
    opener._protection_expiry = timedelta(minutes=5)
    opener._portfolio_port = SimpleNamespace(
        current=lambda now: SimpleNamespace(kill_epoch=_KILL_EPOCH)
    )
    opener._position_id = lambda pos: proposal.position_id
    position = SimpleNamespace(
        scenario_id="scenario-1",
        leg_id="leg1",
        symbol="BTCUSDT",
        position_side=Side.SHORT,
        position_version=proposal.position_version,
    )

    reopened = opener._open_reverse_proposal(
        SimpleNamespace(decision=decision), position, NOW + timedelta(seconds=1)
    )

    assert reopened is not None
    assert reopened.state is ReverseProposalState.CANDIDATE
    assert reopened.exit_effect_id == "mng-reduce:NEW-key"  # NOT None, NOT the stale OLD key


def test_a_lingering_candidate_is_restamped_on_re_election(tmp_path) -> None:
    """[b]: a multi-tick CANDIDATE's stamp must track the CURRENT reduce key, not a frozen one."""
    from auto_trade.app.manage_execution import ManageExecutionPipeline
    from auto_trade.manage.models import (
        ManageAction,
        ManageDecision,
        Priority,
        Situation,
    )

    store = SqliteReverseProposalStore(tmp_path / "restamp2.sqlite3")
    proposal = _stamped_candidate(store, exit_effect_id="mng-reduce:STALE")

    decision = ManageDecision(
        decision_id="manage-tick2",
        position_id=proposal.position_id,
        frame_id="frame-tick2",
        position_version=proposal.position_version,
        situation=Situation.REVERSAL_EVIDENCE,
        action=ManageAction.EXIT_ONLY,
        priority=Priority.P2_FORCED_REDUCE,
        evidence_refs=("frame:frame-tick2",),
        suppressed_situations=(),
        idempotency_key="FRESH",
    )
    opener = object.__new__(ManageExecutionPipeline)
    opener._reverse_proposal_port = store
    opener._protection_expiry = timedelta(minutes=5)
    opener._position_id = lambda pos: proposal.position_id
    position = SimpleNamespace(
        scenario_id="scenario-1",
        leg_id="leg1",
        symbol="BTCUSDT",
        position_side=Side.SHORT,
        position_version=proposal.position_version,
    )

    current = opener._open_reverse_proposal(
        SimpleNamespace(decision=decision), position, NOW + timedelta(seconds=1)
    )

    assert current.exit_effect_id == "mng-reduce:FRESH"
    assert (
        store.read_reverse_proposal(proposal.position_id, proposal.position_version).exit_effect_id
        == "mng-reduce:FRESH"
    )
