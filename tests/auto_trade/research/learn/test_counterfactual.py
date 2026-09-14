from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.research.learn.counterfactual import (
    CounterfactualConflict,
    CounterfactualOutcomeV1,
    CounterfactualStatus,
    SqliteCounterfactualOutcomeStore,
    source_id_digest,
)


BASE = datetime(2026, 8, 9, 1, tzinfo=timezone.utc)


def _outcome(**changes) -> CounterfactualOutcomeV1:
    values = dict(
        root_kind="manage_candidate",
        root_id="decision-1",
        root_digest="d" * 64,
        candidate_id="suppressed:adverse_flow",
        policy_version="manage-v3",
        horizon_seconds=3600,
        model_version="counterfactual-v1",
        config_digest="c" * 64,
        code_digest="e" * 64,
        status=CounterfactualStatus.EVALUABLE,
        reason="horizon_complete",
        actual_fill_event_ids=("fill-2", "fill-1"),
        actual_fill_digest=source_id_digest(("fill-1", "fill-2")),
        market_source_ids=("mark-2", "mark-1"),
        market_source_digest=source_id_digest(("mark-1", "mark-2")),
        evaluated_at=BASE,
        available_at=BASE + timedelta(seconds=1),
        written_at=BASE + timedelta(seconds=2),
        gross_pnl_quote=12.0,
        fee_quote=1.0,
        funding_quote=-0.5,
        slippage_quote=0.25,
        net_pnl_quote=10.25,
        net_r=0.1025,
    )
    values.update(changes)
    return CounterfactualOutcomeV1(**values)


def test_counterfactual_round_trip_idempotency_and_pit(tmp_path) -> None:
    store = SqliteCounterfactualOutcomeStore(tmp_path / "learning.sqlite3")
    outcome = _outcome()
    assert store.record(outcome) is True
    assert store.record(outcome) is False
    assert store.outcomes(as_of=BASE + timedelta(seconds=1)) == ()
    assert store.outcomes(as_of=BASE + timedelta(seconds=2)) == (outcome,)


def test_counterfactual_retry_preserves_first_durable_clocks(tmp_path) -> None:
    store = SqliteCounterfactualOutcomeStore(tmp_path / "learning.sqlite3")
    first = _outcome()
    retry = replace(
        first,
        evaluated_at=BASE + timedelta(minutes=5),
        available_at=BASE + timedelta(minutes=5, seconds=1),
        written_at=BASE + timedelta(minutes=5, seconds=2),
    )

    assert first.counterfactual_id == retry.counterfactual_id
    assert first.semantic_digest == retry.semantic_digest
    assert store.record(first) is True
    assert store.record(retry) is False
    assert store.outcomes(as_of=BASE + timedelta(seconds=2)) == (first,)


def test_counterfactual_conflict_and_source_digest_fail_closed(tmp_path) -> None:
    store = SqliteCounterfactualOutcomeStore(tmp_path / "learning.sqlite3")
    outcome = _outcome()
    store.record(outcome)
    with pytest.raises(CounterfactualConflict):
        store.record(replace(outcome, net_r=0.2))
    with pytest.raises(ValueError, match="actual_fill_digest"):
        _outcome(actual_fill_digest="wrong")


def test_unevaluable_counterfactual_cannot_carry_fabricated_zero_economics() -> None:
    with pytest.raises(ValueError, match="cannot carry fabricated economics"):
        _outcome(status=CounterfactualStatus.UNEVALUABLE, reason="market_gap")
    outcome = _outcome(
        status=CounterfactualStatus.UNEVALUABLE,
        reason="market_gap",
        gross_pnl_quote=None,
        fee_quote=None,
        funding_quote=None,
        slippage_quote=None,
        net_pnl_quote=None,
        net_r=None,
    )
    assert outcome.status is CounterfactualStatus.UNEVALUABLE
