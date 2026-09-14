"""build_health_snapshot (I-4a) — measured-input assembly for the recovery/kill tick."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from auto_trade.storage.health import HealthSnapshot, build_health_snapshot
from auto_trade.storage.recovery import RecoveryAction, decide_recovery
from auto_trade.market_data.health import DataHealthState

NOW = datetime(2026, 7, 18, 0, 0, 0, tzinfo=timezone.utc)


def _healthy(**overrides):
    values = dict(
        revision=1,
        as_of=NOW,
        coherent_watermark=NOW,
        market_data_health=DataHealthState.HEALTHY,
        market_baseline_ready=True,
        account_known=True,
        store_healthy=True,
        reconcile_complete=True,
        protection_debt_quantity=0.0,
        owner_fenced=True,
        rate_budget_available=True,
        consecutive_healthy_samples=3,
    )
    values.update(overrides)
    return build_health_snapshot(**values)


def test_all_measured_healthy_is_ready() -> None:
    snapshot = _healthy()
    assert isinstance(snapshot, HealthSnapshot)
    assert snapshot.market_fresh is True
    # rate_budget_available is a required injection (no optimistic default): the assembly
    # supplies an explicit optimistic pass-through until the I-4b cooldown signal is wired.
    assert snapshot.rate_budget_available is True
    assert snapshot.ready is True


def test_non_healthy_market_data_is_not_fresh() -> None:
    for state in (
        DataHealthState.PARTIAL,
        DataHealthState.DEGRADED,
        DataHealthState.UNUSABLE,
    ):
        snapshot = _healthy(market_data_health=state)
        assert snapshot.market_fresh is False
        assert snapshot.ready is False


def test_protection_debt_blocks_readiness() -> None:
    snapshot = _healthy(protection_debt_quantity=2.5)
    assert snapshot.protection_debt_quantity == pytest.approx(2.5)
    assert snapshot.ready is False


def test_insufficient_healthy_samples_blocks_readiness() -> None:
    assert _healthy(consecutive_healthy_samples=2).ready is False


def test_rate_budget_override_is_honored() -> None:
    assert _healthy(rate_budget_available=False).ready is False


def test_feeds_decide_recovery_ready_path() -> None:
    decision = decide_recovery(
        _healthy(), has_open_position=False, kill_entries=False
    )
    assert decision.actions == (RecoveryAction.ALLOW_NEW,)


def test_invalid_inputs_are_rejected_by_health_snapshot() -> None:
    # The producer does not re-validate; HealthSnapshot.__post_init__ enforces invariants.
    with pytest.raises(ValueError):
        _healthy(revision=-1)
    with pytest.raises(ValueError):
        _healthy(coherent_watermark=NOW.replace(year=2027))  # watermark after as_of
