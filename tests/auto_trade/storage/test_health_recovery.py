from __future__ import annotations

from datetime import datetime, timezone

import pytest

from auto_trade.storage.health import HealthSnapshot
from auto_trade.storage.recovery import RecoveryAction, RecoveryState, decide_recovery


NOW = datetime(2026, 7, 16, 12, 0, tzinfo=timezone.utc)


def healthy(**changes: object) -> HealthSnapshot:
    values: dict[str, object] = {
        "revision": 7,
        "as_of": NOW,
        "coherent_watermark": NOW,
        "market_fresh": True,
        "market_baseline_ready": True,
        "account_known": True,
        "store_healthy": True,
        "reconcile_complete": True,
        "protection_debt_quantity": 0.0,
        "owner_fenced": True,
        "rate_budget_available": True,
        "consecutive_healthy_samples": 3,
    }
    values.update(changes)
    return HealthSnapshot(**values)  # type: ignore[arg-type]


def test_ready_requires_every_consistency_precondition() -> None:
    decision = decide_recovery(
        healthy(), has_open_position=False, kill_entries=False
    )

    assert decision.state is RecoveryState.READY
    assert decision.actions == (RecoveryAction.ALLOW_NEW,)


@pytest.mark.parametrize(
    "change",
    [
        {"market_fresh": False},
        {"market_baseline_ready": False},
        {"store_healthy": False},
        {"reconcile_complete": False},
        {"owner_fenced": False},
        {"rate_budget_available": False},
        {"consecutive_healthy_samples": 2},
    ],
)
def test_any_missing_ready_precondition_halts_new_risk(change: dict[str, object]) -> None:
    decision = decide_recovery(
        healthy(**change), has_open_position=False, kill_entries=False
    )

    assert decision.state is RecoveryState.HALT_NEW
    assert RecoveryAction.ALLOW_NEW not in decision.actions


def test_protection_debt_with_position_is_protective_only() -> None:
    decision = decide_recovery(
        healthy(protection_debt_quantity=0.25),
        has_open_position=True,
        kill_entries=False,
    )

    assert decision.state is RecoveryState.PROTECTIVE_ONLY
    assert decision.actions == (
        RecoveryAction.HALT_NEW,
        RecoveryAction.CANCEL_RISK_INCREASING_RESTING,
        RecoveryAction.RECONCILE,
        RecoveryAction.REARM_PROTECTION,
        RecoveryAction.ALLOW_REDUCE_ONLY,
        RecoveryAction.ESCALATE,
    )


@pytest.mark.parametrize("field", ["account_known", "store_healthy", "owner_fenced"])
def test_unknown_effect_truth_with_position_preserves_only_protection_and_reduction(
    field: str,
) -> None:
    decision = decide_recovery(
        healthy(**{field: False}), has_open_position=True, kill_entries=False
    )

    assert decision.state is RecoveryState.PROTECTIVE_ONLY
    assert RecoveryAction.ALLOW_REDUCE_ONLY in decision.actions
    assert RecoveryAction.RECONCILE in decision.actions
    assert RecoveryAction.ALLOW_NEW not in decision.actions


def test_stale_market_with_position_halts_entries_without_inventing_a_reduce() -> None:
    decision = decide_recovery(
        healthy(market_fresh=False), has_open_position=True, kill_entries=False
    )

    assert decision.state is RecoveryState.HALT_NEW
    assert decision.actions == (
        RecoveryAction.HALT_NEW,
        RecoveryAction.CANCEL_RISK_INCREASING_RESTING,
        RecoveryAction.MAINTAIN_PROTECTION,
    )


def test_halt_new_blocks_entry() -> None:
    decision = decide_recovery(
        healthy(), has_open_position=False, kill_entries=True
    )

    assert decision.state is RecoveryState.HALT_NEW
    assert decision.actions == (RecoveryAction.HALT_NEW,)
    assert RecoveryAction.ALLOW_NEW not in decision.actions


def test_kill_halts_entry_without_blocking_position_escape_paths() -> None:
    decision = decide_recovery(
        healthy(), has_open_position=True, kill_entries=True
    )

    assert decision.state is RecoveryState.HALT_NEW
    assert decision.actions == (
        RecoveryAction.HALT_NEW,
        RecoveryAction.MAINTAIN_PROTECTION,
        RecoveryAction.ALLOW_REDUCE_ONLY,
    )


def test_snapshot_rejects_future_watermark_and_nonfinite_protection_debt() -> None:
    with pytest.raises(ValueError, match="watermark"):
        healthy(coherent_watermark=datetime(2026, 7, 16, 12, 1, tzinfo=timezone.utc))
    with pytest.raises(ValueError, match="protection debt"):
        healthy(protection_debt_quantity=float("nan"))
