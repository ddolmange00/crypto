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

Defaults are the Binance USDⓈ-M **Regular User (VIP 0)** published schedule — taker 0.05% /
maker 0.02% (Binance Fee Schedule FAQ, support article 360033544231). These are the rates the
account actually pays, not a tuning target: the taker default was 0.04% until 2026-07-26, which
priced every shadow trade 25% cheaper than reality — a systematically optimistic bias in every
downstream fee floor. BNB-discounted rates are deliberately NOT used (that discount is
account-state dependent; the undiscounted rate is the conservative side).

The taker default is deliberately identical to ``SqliteEffectStore``'s constructor default so the
two independent fallbacks agree (locked by ``test_fees``); the maker rate is registered now for
the deferred X7 maker-fill path (no live consumer yet).

**Fee vs COST.** The taker fee is only part of what a round trip costs: a shadow taker fill also
pays ``DEFAULT_LATENCY_ADVERSE_MOVE_BPS`` of adverse mid-move on EVERY leg —
``execute.shadow.simulate_aggressive_fill`` on the aggressive lanes AND (B4 감사 S2-1, 2026-07-27)
``execute.shadow.simulate_protective_triggers`` on the protective STOP/TP lane, which previously
filled at the exact trigger price and made this paragraph's "every leg" claim false for the
dominant settlement path. quant 재계산 (2026-07-27): a BE stop-out booked ≈ +2λ of phantom net-R
before the fix and ≈ **+1λ still remains after it** — the ENTRY leg's λ is double-counted by the
net-BE line (deliberate, documented at ``payoff.resolve_net_breakeven_price``; erring away from
us). 해소가 아니라 반감이다 — do not read this note as "the phantom is gone".
:func:`resolve_round_trip_cost_fraction` is the one place the two are summed, so a consumer that
must clear the FULL execution cost (the net-breakeven line, the protective-stop noise floor) can
never be priced on fees alone.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from auto_trade.storage.config import (
    EXECUTION_LATENCY_ADVERSE_MOVE_BPS_KEY,
    EXECUTION_MAKER_FEE_KEY,
    EXECUTION_TAKER_FEE_KEY,
    RuntimeConfig,
)
from auto_trade.storage.effect_store import SqliteEffectStore

# Binance USDⓈ-M Regular User (VIP 0) published schedule: taker 0.05% / maker 0.02%
# (Binance Fee Schedule FAQ, support article 360033544231 — verified 2026-07-26).
DEFAULT_TAKER_FEE_RATE: float = 0.0005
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


#: bps -> fraction. The shadow fill carries its latency assumption in bps
#: (``simulate_aggressive_fill``), every cost consumer wants a price fraction.
_BPS_PER_UNIT: float = 10_000.0


def resolve_round_trip_cost_fraction(
    config: RuntimeConfig, *, round_trip_fee_fraction: float
) -> float:
    """Total round-trip execution cost as a fraction of price: fees PLUS latency slippage.

    ``round_trip_fee_fraction`` (fees only, = taker x 2 sides) is what the entry gate and the
    target/ladder economics price against. It is NOT what a round trip actually costs: the shadow
    fill moves the fill price by ``latency_adverse_move_bps`` AGAINST us on both the entry and the
    exit leg (``execute.shadow.simulate_aggressive_fill``), so a position closed exactly on a
    fee-only "breakeven" line still books a deterministic loss of that latency, twice over.

    This function is the single place the two are summed, keeping the latency dial's SSOT
    (``resolve_latency_adverse_move_bps``) unduplicated at the consumers.
    """
    if not math.isfinite(round_trip_fee_fraction) or not 0 <= round_trip_fee_fraction < 1:
        raise ValueError("round_trip_fee_fraction must be finite and in [0, 1)")
    latency_fraction = resolve_latency_adverse_move_bps(config) / _BPS_PER_UNIT
    return round_trip_fee_fraction + 2.0 * latency_fraction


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
    **effect_store_kwargs: Any,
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
    "resolve_round_trip_cost_fraction",
    "resolve_taker_fee",
]
