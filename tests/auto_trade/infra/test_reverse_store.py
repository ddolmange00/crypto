"""P2-M6 ④ — durable ``ReverseProposal`` plane: CAS, append-only log, restart, coexistence.

Locks the two contracts the pure state machine declares and this store must ENFORCE:
row key = ``(position_id, position_version)`` (never ``proposal_id``, which folds the kill epoch) and
an append-only transition log that a rejection never enters. Plus the properties a restart depends
on: byte-identical rehydration, crash-after-exit resume, and a lost CAS race leaving the row intact.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.infra.kill import AuthorityVersionStore
from auto_trade.infra.reverse_store import SqliteReverseProposalStore
from auto_trade.manage.reverse import (
    REVERSE_ADVANCE_EXIT_REQUESTED,
    REVERSE_ADVANCE_EXPIRED,
    REVERSE_ADVANCE_REVALIDATED,
    REVERSE_ADVANCE_TERMINAL,
    ReverseProposalState,
    consume_reverse_proposal,
    expire_reverse_proposal,
    observe_exit_settlement,
    open_reverse_proposal,
    request_reverse_exit,
    resolve_opposite_entry_gate,
    revalidate_reverse_proposal,
)
from auto_trade.manage.reverse import ReverseGateVerdict
from auto_trade.strategy.models import Side

NOW = datetime(2026, 7, 26, 12, 0, tzinfo=timezone.utc)
EXPIRY = NOW + timedelta(minutes=30)


@pytest.fixture()
def store(tmp_path):
    return SqliteReverseProposalStore(tmp_path / "effects.sqlite3")


def _candidate(
    *,
    position_id: str = "pos-1",
    position_version: int = 4,
    symbol: str = "BTCUSDT",
    side: Side = Side.LONG,
    kill_epoch: int = 7,
):
    return open_reverse_proposal(
        position_id=position_id,
        symbol=symbol,
        exiting_side=side,
        position_version=position_version,
        kill_epoch=kill_epoch,
        created_at=NOW,
        expires_at=EXPIRY,
        evidence_refs=("frame:frame-1", "situation:reversal_evidence"),
    )


def _to_terminal(store, proposal):
    requested = request_reverse_exit(
        proposal,
        expected_version=proposal.version,
        exit_effect_id="effect-exit-1",
        at=NOW + timedelta(seconds=1),
    )
    assert store.apply_reverse_transition(requested)
    settled = observe_exit_settlement(
        requested.proposal,
        expected_version=requested.proposal.version,
        residual_quantity=0.0,
        has_unknown_orders=False,
        protective_legs_open=0,
        available_at=NOW + timedelta(seconds=5),
    )
    assert store.apply_reverse_transition(settled)
    return settled.proposal


def _to_revalidated(store, proposal):
    terminal = _to_terminal(store, proposal)
    revalidated = revalidate_reverse_proposal(
        terminal,
        expected_version=terminal.version,
        scenario_id="scenario-opposite",
        scenario_available_at=NOW + timedelta(seconds=10),
        kill_epoch=terminal.kill_epoch,
        at=NOW + timedelta(seconds=11),
    )
    assert store.apply_reverse_transition(revalidated)
    return revalidated.proposal


# ------------------------------------------------------------------ open / row key


def test_open_round_trips_every_field(store) -> None:
    proposal = _candidate()
    assert store.open_reverse_proposal(proposal) is True
    loaded = store.read_reverse_proposal("pos-1", 4)
    assert loaded == proposal  # byte-identical rehydration through the dataclass validator


def test_open_is_idempotent_on_the_row_key(store) -> None:
    proposal = _candidate()
    assert store.open_reverse_proposal(proposal) is True
    assert store.open_reverse_proposal(proposal) is False
    assert store.read_reverse_proposal("pos-1", 4) == proposal


def test_a_kill_retrip_never_mints_a_parallel_row(store) -> None:
    # Contract 1: proposal_id folds the kill epoch, so a trip+clear re-derives a DIFFERENT id for the
    # SAME (position_id, position_version). The row key must win — the existing proof chain stays and
    # the caller has to advance it through the state machine.
    first = _candidate(kill_epoch=7)
    assert store.open_reverse_proposal(first) is True
    retripped = _candidate(kill_epoch=8)
    assert retripped.proposal_id != first.proposal_id
    assert store.open_reverse_proposal(retripped) is False
    stored = store.read_reverse_proposal("pos-1", 4)
    assert stored is not None
    assert stored.proposal_id == first.proposal_id
    assert stored.kill_epoch == 7


def test_a_new_position_version_is_a_separate_opportunity(store) -> None:
    assert store.open_reverse_proposal(_candidate(position_version=4)) is True
    assert store.open_reverse_proposal(_candidate(position_version=5)) is True
    assert store.read_reverse_proposal("pos-1", 4) != store.read_reverse_proposal("pos-1", 5)


def test_open_rejects_a_non_candidate(store) -> None:
    proposal = _candidate()
    assert store.open_reverse_proposal(proposal) is True
    advanced = request_reverse_exit(
        proposal,
        expected_version=proposal.version,
        exit_effect_id="effect-exit-1",
        at=NOW + timedelta(seconds=1),
    ).proposal
    with pytest.raises(ValueError, match="CANDIDATE"):
        store.open_reverse_proposal(advanced)


# ------------------------------------------------------------------ CAS


def test_a_transition_advances_the_row_and_the_version(store) -> None:
    proposal = _candidate()
    store.open_reverse_proposal(proposal)
    transition = request_reverse_exit(
        proposal,
        expected_version=proposal.version,
        exit_effect_id="effect-exit-1",
        at=NOW + timedelta(seconds=1),
    )
    assert store.apply_reverse_transition(transition) is True
    loaded = store.read_reverse_proposal("pos-1", 4)
    assert loaded == transition.proposal
    assert loaded.version == 2
    assert loaded.state is ReverseProposalState.EXIT_REQUESTED


def test_a_lost_cas_race_returns_false_and_leaves_the_row_intact(store) -> None:
    proposal = _candidate()
    store.open_reverse_proposal(proposal)
    winner = request_reverse_exit(
        proposal,
        expected_version=proposal.version,
        exit_effect_id="effect-winner",
        at=NOW + timedelta(seconds=1),
    )
    loser = request_reverse_exit(
        proposal,
        expected_version=proposal.version,
        exit_effect_id="effect-loser",
        at=NOW + timedelta(seconds=1),
    )
    assert store.apply_reverse_transition(winner) is True
    assert store.apply_reverse_transition(loser) is False  # same from_version, already consumed
    loaded = store.read_reverse_proposal("pos-1", 4)
    assert loaded.exit_effect_id == "effect-winner"
    assert loaded.version == 2


def test_a_rejected_transition_is_never_persisted(store) -> None:
    proposal = _candidate()
    store.open_reverse_proposal(proposal)
    rejected = revalidate_reverse_proposal(
        proposal,
        expected_version=proposal.version,
        scenario_id="scenario-opposite",
        scenario_available_at=NOW + timedelta(seconds=10),
        kill_epoch=proposal.kill_epoch,
        at=NOW + timedelta(seconds=11),
    )
    assert not rejected.accepted
    with pytest.raises(ValueError, match="rejected transition"):
        store.apply_reverse_transition(rejected)
    assert store.read_reverse_proposal("pos-1", 4).state is ReverseProposalState.CANDIDATE


def test_an_idempotent_fixpoint_neither_churns_the_version_nor_the_log(store) -> None:
    # The manage lane re-observes settlement every tick; a fixpoint must not bump the version or
    # append a log row, else 5s ticks would inflate both without bound.
    proposal = _candidate()
    store.open_reverse_proposal(proposal)
    terminal = _to_terminal(store, proposal)
    before_log = store.read_transition_log(terminal.proposal_id)
    fixpoint = observe_exit_settlement(
        terminal,
        expected_version=terminal.version,
        residual_quantity=0.0,
        has_unknown_orders=False,
        protective_legs_open=0,
        available_at=NOW + timedelta(seconds=9),
    )
    assert store.apply_reverse_transition(fixpoint) is True
    assert store.read_reverse_proposal("pos-1", 4) == terminal
    assert store.read_transition_log(terminal.proposal_id) == before_log


# ------------------------------------------------------------------ append-only log


def test_the_transition_log_accumulates_every_accepted_advance(store) -> None:
    proposal = _candidate()
    store.open_reverse_proposal(proposal)
    revalidated = _to_revalidated(store, proposal)
    log = store.read_transition_log(revalidated.proposal_id)
    assert [entry["after_state"] for entry in log] == [
        ReverseProposalState.CANDIDATE.value,
        ReverseProposalState.EXIT_REQUESTED.value,
        ReverseProposalState.EXIT_TERMINAL.value,
        ReverseProposalState.REVALIDATED.value,
    ]
    assert [entry["to_version"] for entry in log] == [1, 2, 3, 4]
    assert [entry["from_version"] for entry in log] == [0, 1, 2, 3]


def test_a_terminal_disposition_is_logged_with_its_reason(store) -> None:
    proposal = _candidate()
    store.open_reverse_proposal(proposal)
    expired = expire_reverse_proposal(
        proposal,
        expected_version=proposal.version,
        reason="scenario_retired",
        at=NOW + timedelta(minutes=1),
    )
    assert store.apply_reverse_transition(expired) is True
    log = store.read_transition_log(proposal.proposal_id)
    assert log[-1]["after_state"] == ReverseProposalState.EXPIRED.value
    # The log's free-text field carries the per-transition NARRATIVE, never a restatement of
    # ``after_state`` (which is its own column). The operator's disposition text lives on the row.
    assert log[-1]["reason"] == REVERSE_ADVANCE_EXPIRED
    assert log[-1]["reason"] != ReverseProposalState.EXPIRED.value
    assert store.read_reverse_proposal("pos-1", 4).disposition_reason == "scenario_retired"


def test_every_accepted_advance_logs_a_narrative_not_the_state_name(store) -> None:
    proposal = _candidate()
    store.open_reverse_proposal(proposal)
    revalidated = _to_revalidated(store, proposal)
    log = store.read_transition_log(revalidated.proposal_id)
    assert [entry["reason"] for entry in log[1:]] == [
        REVERSE_ADVANCE_EXIT_REQUESTED,
        REVERSE_ADVANCE_TERMINAL,
        REVERSE_ADVANCE_REVALIDATED,
    ]
    for entry in log[1:]:
        assert entry["reason"] != entry["after_state"]


# ------------------------------------------------------------------ active read / gate join


def test_active_read_excludes_terminal_states(store) -> None:
    proposal = _candidate()
    store.open_reverse_proposal(proposal)
    assert len(store.read_active_reverse_proposals("BTCUSDT")) == 1
    revalidated = _to_revalidated(store, proposal)
    consumed = consume_reverse_proposal(
        revalidated,
        expected_version=revalidated.version,
        intent_id="intent-opposite-1",
        kill_epoch=revalidated.kill_epoch,
        symbol_position_open=False,
        at=NOW + timedelta(seconds=12),
    )
    assert store.apply_reverse_transition(consumed) is True
    assert store.read_active_reverse_proposals("BTCUSDT") == ()


def test_active_read_is_scoped_to_the_symbol(store) -> None:
    store.open_reverse_proposal(_candidate(position_id="pos-btc", symbol="BTCUSDT"))
    store.open_reverse_proposal(_candidate(position_id="pos-eth", symbol="ETHUSDT"))
    btc = store.read_active_reverse_proposals("btcusdt")  # case-normalized
    assert [item.position_id for item in btc] == ["pos-btc"]


def test_the_stored_rows_drive_the_claim_gate_end_to_end(store) -> None:
    # The store read feeds the pure resolver unchanged: pre-terminal -> RETIRE, revalidated -> CONSUME.
    proposal = _candidate()
    store.open_reverse_proposal(proposal)
    pre = resolve_opposite_entry_gate(
        symbol="BTCUSDT",
        side=Side.SHORT,
        proposals=store.read_active_reverse_proposals("BTCUSDT"),
        now=NOW + timedelta(seconds=2),
        kill_epoch=7,
        symbol_position_open=False,
        scenario_available_at=NOW + timedelta(seconds=2),
    )
    assert pre.verdict is ReverseGateVerdict.RETIRE
    _to_revalidated(store, proposal)
    post = resolve_opposite_entry_gate(
        symbol="BTCUSDT",
        side=Side.SHORT,
        proposals=store.read_active_reverse_proposals("BTCUSDT"),
        now=NOW + timedelta(seconds=12),
        kill_epoch=7,
        symbol_position_open=False,
        scenario_available_at=NOW + timedelta(seconds=10),
    )
    assert post.verdict is ReverseGateVerdict.CONSUME


def test_an_empty_store_passes_the_gate(store) -> None:
    # The pre-M6 byte-identical default survives the durable layer: no rows -> PASS.
    decision = resolve_opposite_entry_gate(
        symbol="BTCUSDT",
        side=Side.SHORT,
        proposals=store.read_active_reverse_proposals("BTCUSDT"),
        now=NOW,
        kill_epoch=7,
        symbol_position_open=False,
        scenario_available_at=NOW,
    )
    assert decision.verdict is ReverseGateVerdict.PASS


# ------------------------------------------------------------------ restart / coexistence


def test_a_restart_resumes_the_identical_state(tmp_path) -> None:
    path = tmp_path / "effects.sqlite3"
    first = SqliteReverseProposalStore(path)
    proposal = _candidate()
    first.open_reverse_proposal(proposal)
    terminal = _to_terminal(first, proposal)
    reopened = SqliteReverseProposalStore(path)  # a fresh process
    assert reopened.read_reverse_proposal("pos-1", 4) == terminal
    assert len(reopened.read_transition_log(terminal.proposal_id)) == 3


def test_crash_after_exit_resumes_from_exit_requested(tmp_path) -> None:
    path = tmp_path / "effects.sqlite3"
    first = SqliteReverseProposalStore(path)
    proposal = _candidate()
    first.open_reverse_proposal(proposal)
    requested = request_reverse_exit(
        proposal,
        expected_version=proposal.version,
        exit_effect_id="effect-exit-1",
        at=NOW + timedelta(seconds=1),
    )
    assert first.apply_reverse_transition(requested)
    # crash here — a new process reloads the row and re-observes settlement.
    reopened = SqliteReverseProposalStore(path)
    resumed = reopened.read_reverse_proposal("pos-1", 4)
    assert resumed.state is ReverseProposalState.EXIT_REQUESTED
    assert resumed.exit_effect_id == "effect-exit-1"
    settled = observe_exit_settlement(
        resumed,
        expected_version=resumed.version,
        residual_quantity=0.0,
        has_unknown_orders=False,
        protective_legs_open=0,
        available_at=NOW + timedelta(seconds=30),
    )
    assert reopened.apply_reverse_transition(settled) is True
    assert (
        reopened.read_reverse_proposal("pos-1", 4).state
        is ReverseProposalState.EXIT_TERMINAL
    )


def test_a_partial_settlement_leaves_the_durable_row_pre_terminal(tmp_path) -> None:
    path = tmp_path / "effects.sqlite3"
    store = SqliteReverseProposalStore(path)
    proposal = _candidate()
    store.open_reverse_proposal(proposal)
    requested = request_reverse_exit(
        proposal,
        expected_version=proposal.version,
        exit_effect_id="effect-exit-1",
        at=NOW + timedelta(seconds=1),
    )
    store.apply_reverse_transition(requested)
    partial = observe_exit_settlement(
        requested.proposal,
        expected_version=requested.proposal.version,
        residual_quantity=0.3,
        has_unknown_orders=False,
        protective_legs_open=0,
        available_at=NOW + timedelta(seconds=5),
    )
    assert not partial.accepted
    with pytest.raises(ValueError, match="rejected transition"):
        store.apply_reverse_transition(partial)
    assert (
        store.read_reverse_proposal("pos-1", 4).state
        is ReverseProposalState.EXIT_REQUESTED
    )


def test_it_shares_one_sqlite_file_with_another_store_schema(tmp_path) -> None:
    # Terminal-proof atomicity requires the same FILE (a separate module is a code-organization
    # choice, not a storage split) — the AuthorityVersionStore precedent for that is exercised here.
    path = tmp_path / "effects.sqlite3"
    authority = AuthorityVersionStore(path)
    store = SqliteReverseProposalStore(path)
    proposal = _candidate()
    assert store.open_reverse_proposal(proposal) is True
    assert authority.read().kill_epoch >= 0
    assert store.read_reverse_proposal("pos-1", 4) == proposal


def test_the_declared_indices_exist(tmp_path) -> None:
    import sqlite3

    path = tmp_path / "effects.sqlite3"
    SqliteReverseProposalStore(path)
    with sqlite3.connect(path) as connection:
        names = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
            )
        }
    assert "idx_reverse_proposals_symbol_state" in names
    assert "idx_reverse_transitions_proposal" in names


def test_schema_initialization_is_idempotent(tmp_path) -> None:
    path = tmp_path / "effects.sqlite3"
    store = SqliteReverseProposalStore(path)
    store.open_reverse_proposal(_candidate())
    SqliteReverseProposalStore(path)  # re-init must not wipe or fail
    assert SqliteReverseProposalStore(path).read_reverse_proposal("pos-1", 4) is not None


# ------------------------------------------------------------------ S2-b / S2-c / 2순위


def test_expiry_agrees_across_mixed_offsets(store) -> None:
    """S2-b: pure (absolute) and durable (ISO TEXT, lexicographic) expiry must agree.

    A row written with a non-UTC offset compared lexicographically against a UTC bound gave the WRONG
    verdict. Both sides are normalized to UTC now, so the two definitions are identical.
    """
    from datetime import timedelta as _td
    from datetime import timezone as _tz

    kst = _tz(_td(hours=9))
    proposal = open_reverse_proposal(
        position_id="pos-kst",
        symbol="BTCUSDT",
        exiting_side=Side.LONG,
        position_version=1,
        kill_epoch=7,
        created_at=NOW.astimezone(kst),
        # 12:30 UTC expressed as 21:30+09:00 — lexicographically LATER than a 13:00Z bound even though
        # it is absolutely EARLIER, which is exactly how the two verdicts used to diverge.
        expires_at=(NOW + _td(minutes=30)).astimezone(kst),
        evidence_refs=("frame:frame-kst",),
    )
    assert store.open_reverse_proposal(proposal)
    stored = store.read_reverse_proposal("pos-kst", 1)
    assert stored.expires_at.utcoffset() == _td(0)  # normalized on the way in

    bound = NOW + _td(hours=1)  # absolutely after the expiry
    assert [p.position_id for p in store.read_expired_proposals(bound)] == ["pos-kst"]
    # ...and the pure gate agrees at the same instant
    assert bound > stored.expires_at


def test_a_corrupt_row_does_not_starve_the_sweep(store, tmp_path) -> None:
    """S2-c: one bad row used to raise inside a comprehension and starve the ENTIRE sweep."""
    import sqlite3

    healthy = _candidate(position_id="pos-ok")
    assert store.open_reverse_proposal(healthy)
    corrupt = _candidate(position_id="pos-corrupt")
    assert store.open_reverse_proposal(corrupt)
    with sqlite3.connect(tmp_path / "effects.sqlite3") as connection:
        connection.execute(
            "UPDATE reverse_proposals SET evidence_refs = ? WHERE position_id = ?",
            ("[]", "pos-corrupt"),  # empty refs violate the dataclass invariant
        )

    surviving = store.read_active_reverse_proposals("BTCUSDT")

    assert [p.position_id for p in surviving] == ["pos-ok"]  # the healthy row still observed


def test_the_store_gives_up_fast_rather_than_delaying_an_exit() -> None:
    """2순위: the busy timeout is sub-second so a locked table cannot make an exit WAIT."""
    assert SqliteReverseProposalStore._BUSY_TIMEOUT_SECONDS <= 0.2


def test_a_protection_unresolved_flag_survives_a_restart(tmp_path) -> None:
    # 1순위: the flag is what keeps an expired-but-risky proposal governing, so it must be durable.
    path = tmp_path / "flag.sqlite3"
    first = SqliteReverseProposalStore(path)
    proposal = _candidate()
    first.open_reverse_proposal(proposal)
    from dataclasses import replace as _replace

    from auto_trade.manage.reverse import ReverseTransition as _RT

    flagged = _RT(
        before=proposal.state,
        proposal=_replace(
            proposal, version=proposal.version + 1, protection_unresolved=True
        ),
        accepted=True,
        reason="protective_leg_unresolved_at_expiry",
    )
    assert first.apply_reverse_transition(flagged)
    assert (
        SqliteReverseProposalStore(path)
        .read_reverse_proposal("pos-1", 4)
        .protection_unresolved
        is True
    )
