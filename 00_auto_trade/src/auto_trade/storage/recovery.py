"""Deterministic recovery policy derived from coherent runtime health."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Tuple

from auto_trade.storage.health import HealthSnapshot


class RecoveryState(str, Enum):
    BOOTSTRAP = "bootstrap"
    RECOVERING = "recovering"
    RECONCILING = "reconciling"
    READY = "ready"
    HALT_NEW = "halt_new"
    PROTECTIVE_ONLY = "protective_only"
    FAILED = "failed"


class RecoveryAction(str, Enum):
    ALLOW_NEW = "allow_new"
    HALT_NEW = "halt_new"
    # ACCOUNT-DEGRADATION lane: cancel EVERY risk-increasing resting order in BULK when effect-truth is
    # unknown / a protection debt exists (a system-health judgment over the whole account). This is
    # DISJOINT from the per-position manage-grid ``ManageAction.CANCEL_RESTING`` (42j-b), which retires
    # ONE planned add rung when THAT position's thesis is invalidated (a scenario-store leg CAS). Two
    # complementary axes — account-degradation bulk vs per-position thesis judgment — NOT a dualized
    # SSOT: recovery gates the account, the manage grid retires a specific rung.
    CANCEL_RISK_INCREASING_RESTING = "cancel_risk_increasing_resting"
    MAINTAIN_PROTECTION = "maintain_protection"
    RECONCILE = "reconcile"
    REARM_PROTECTION = "rearm_protection"
    ALLOW_REDUCE_ONLY = "allow_reduce_only"
    ESCALATE = "escalate"


@dataclass(frozen=True)
class RecoveryDecision:
    state: RecoveryState
    actions: Tuple[RecoveryAction, ...]
    health_revision: int


def decide_recovery(
    health: HealthSnapshot,
    *,
    has_open_position: bool,
    kill_entries: bool,
) -> RecoveryDecision:
    if health.ready:
        if kill_entries:
            actions = [RecoveryAction.HALT_NEW]
            if has_open_position:
                actions.extend(
                    (
                        RecoveryAction.MAINTAIN_PROTECTION,
                        RecoveryAction.ALLOW_REDUCE_ONLY,
                    )
                )
            return RecoveryDecision(
                state=RecoveryState.HALT_NEW,
                actions=tuple(actions),
                health_revision=health.revision,
            )
        return RecoveryDecision(
            state=RecoveryState.READY,
            actions=(RecoveryAction.ALLOW_NEW,),
            health_revision=health.revision,
        )

    effect_truth_unknown = not all(
        (health.account_known, health.store_healthy, health.owner_fenced)
    )
    protection_debt = has_open_position and health.protection_debt_quantity > 0
    if has_open_position and (effect_truth_unknown or protection_debt):
        actions = [
            RecoveryAction.HALT_NEW,
            RecoveryAction.CANCEL_RISK_INCREASING_RESTING,
            RecoveryAction.RECONCILE,
        ]
        if protection_debt:
            actions.append(RecoveryAction.REARM_PROTECTION)
        else:
            actions.append(RecoveryAction.MAINTAIN_PROTECTION)
        actions.extend((RecoveryAction.ALLOW_REDUCE_ONLY, RecoveryAction.ESCALATE))
        return RecoveryDecision(
            state=RecoveryState.PROTECTIVE_ONLY,
            actions=tuple(actions),
            health_revision=health.revision,
        )

    stale_market_only = (
        has_open_position
        and (not health.market_fresh or not health.market_baseline_ready)
        and health.account_known
        and health.store_healthy
        and health.owner_fenced
        and health.protection_debt_quantity == 0
    )
    if stale_market_only:
        return RecoveryDecision(
            state=RecoveryState.HALT_NEW,
            actions=(
                RecoveryAction.HALT_NEW,
                RecoveryAction.CANCEL_RISK_INCREASING_RESTING,
                RecoveryAction.MAINTAIN_PROTECTION,
            ),
            health_revision=health.revision,
        )

    return RecoveryDecision(
        state=RecoveryState.HALT_NEW,
        actions=(RecoveryAction.HALT_NEW,),
        health_revision=health.revision,
    )
