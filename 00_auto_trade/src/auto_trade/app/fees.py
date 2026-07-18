"""Execution fee SSOT — one taker/maker rate resolved for every fee sink (I-4a).

The shadow ledger's fallback fee (``SqliteEffectStore.shadow_fee_rate``) and the
entry-execution taker fill (``EntryExecutionPipeline.taker_fee_rate``) must charge the SAME
taker rate; otherwise a persisted entry fill (priced with the pipeline rate) and a feeless
event's fallback recompute (priced with the ledger rate) diverge — a latent fee dualization
(effect_store.py:2224-2229). This module is the one place the rate is sourced: the loop
assembly (I-4b) resolves it once and injects the SAME value into both sinks.

Following the established dial pattern (``observe.conditions`` keeps the O5 dial *defaults*
at the consumer while ``infra.config`` owns only the registered key + bounds), the default
*values* live here and the runtime override arrives via the registered NUMERIC_TUNING keys
``execution.taker_fee_rate`` / ``execution.maker_fee_rate``.

Defaults are the Binance USDⓈ-M VIP0 published schedule (taker 0.04% / maker 0.02%),
inherited from the V2 fee model — paper-tuning targets, not a performance claim. The taker
default is deliberately identical to ``SqliteEffectStore``'s constructor default so the two
independent fallbacks agree (locked by ``test_fees``); the maker rate is registered now for
the deferred X7 maker-fill path (no live consumer yet).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from auto_trade.infra.config import (
    EXECUTION_LATENCY_ADVERSE_MOVE_BPS_KEY,
    EXECUTION_MAKER_FEE_KEY,
    EXECUTION_TAKER_FEE_KEY,
    RuntimeConfig,
)
from auto_trade.infra.effect_store import SqliteEffectStore

# Binance USDⓈ-M VIP0 published schedule (taker 0.04% / maker 0.02%), inherited from V2.
DEFAULT_TAKER_FEE_RATE: float = 0.0004
DEFAULT_MAKER_FEE_RATE: float = 0.0002
# Conservative shadow taker latency-slippage assumption (bps of mid) for the decide->execute
# gap, inherited from the V2 execution model — a paper-tuning target, NOT a performance claim.
# One basis point is a deliberately small, conservative cost; the real value is a paper
# measurement of the shadow fill's realized adverse move.
DEFAULT_LATENCY_ADVERSE_MOVE_BPS: float = 1.0


def resolve_taker_fee(config: RuntimeConfig) -> float:
    """Return the taker fee rate for this config (registered dial override, else default)."""
    return float(config.numeric_tuning.get(EXECUTION_TAKER_FEE_KEY, DEFAULT_TAKER_FEE_RATE))


def resolve_maker_fee(config: RuntimeConfig) -> float:
    """Return the maker fee rate for this config (registered dial override, else default)."""
    return float(config.numeric_tuning.get(EXECUTION_MAKER_FEE_KEY, DEFAULT_MAKER_FEE_RATE))


def resolve_latency_adverse_move_bps(config: RuntimeConfig) -> float:
    """Return the latency-slippage bps for this config (registered dial override, else default)."""
    return float(
        config.numeric_tuning.get(
            EXECUTION_LATENCY_ADVERSE_MOVE_BPS_KEY, DEFAULT_LATENCY_ADVERSE_MOVE_BPS
        )
    )


@dataclass(frozen=True)
class FeeInjectedStores:
    """One resolved taker rate co-injected into every fee sink (I-4a dualization lock).

    ``effect_store`` was constructed with ``shadow_fee_rate`` bound to ``taker_fee_rate``, and
    ``taker_fee_rate`` is the SAME value the loop assembly (I-4b) must inject into
    ``EntryExecutionPipeline(taker_fee_rate=...)``. Bundling the two removes the "resolve once
    but forget one sink" path: both sinks are fed from a single ``resolve_taker_fee`` call.
    """

    effect_store: SqliteEffectStore
    taker_fee_rate: float
    maker_fee_rate: float


def build_fee_injected_stores(
    config: RuntimeConfig,
    effect_store_path: str | Path,
    **effect_store_kwargs: float,
) -> FeeInjectedStores:
    """Resolve the fee once and co-inject it into every fee sink (I-4a dualization lock).

    Resolves the taker/maker rate a single time from ``config``, then constructs the shadow
    ledger with ``shadow_fee_rate`` bound to the resolved taker rate. The returned
    ``taker_fee_rate`` is the identical value the loop assembly (I-4b) must pass to
    ``EntryExecutionPipeline(taker_fee_rate=...)`` — one resolve, both sinks, no divergence.

    ``shadow_fee_rate`` may NOT be supplied via ``effect_store_kwargs``: it is owned by this
    co-injection so a caller cannot re-open the dualization by passing a second rate. Other
    ``SqliteEffectStore`` knobs (e.g. ``shadow_seed_equity``) forward unchanged, keeping this
    the single ledger-construction site so the fee can never be wired around.
    """
    if "shadow_fee_rate" in effect_store_kwargs:
        raise ValueError(
            "shadow_fee_rate is co-injected from config; do not pass it to build_fee_injected_stores"
        )
    taker_fee_rate = resolve_taker_fee(config)
    maker_fee_rate = resolve_maker_fee(config)
    effect_store = SqliteEffectStore(
        effect_store_path, shadow_fee_rate=taker_fee_rate, **effect_store_kwargs
    )
    return FeeInjectedStores(
        effect_store=effect_store,
        taker_fee_rate=taker_fee_rate,
        maker_fee_rate=maker_fee_rate,
    )


__all__ = [
    "DEFAULT_LATENCY_ADVERSE_MOVE_BPS",
    "DEFAULT_MAKER_FEE_RATE",
    "DEFAULT_TAKER_FEE_RATE",
    "FeeInjectedStores",
    "build_fee_injected_stores",
    "resolve_latency_adverse_move_bps",
    "resolve_maker_fee",
    "resolve_taker_fee",
]
