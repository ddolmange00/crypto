"""IMP-069 — Reverse-signal early exit.

Sits *between* signal evaluation and Executor.execute_signal. When a
new signal targets a symbol where we already hold the **opposite**
direction and the signal score crosses ``CRYPTO_REVERSE_EXIT_MIN_SCORE``,
returns a decision to close all/part of the existing position before
attempting the new entry.

Why an extra layer over SL/TP?
- SL/TP cap *magnitude* of loss/gain at fixed thresholds.
- Reverse-signal exit reacts to *information* — a high-conviction
  signal in the opposite direction predicts the current position's
  PnL is about to deteriorate. Locking it in (full close) or de-risking
  (partial close) is a strict improvement on holding.

Default ON as part of the manage layer. Explicit env OFF is rollback only.

Behaviour
---------
- ``score >= MIN_SCORE`` → close ``CRYPTO_REVERSE_EXIT_PCT`` of the
  existing opposite position (default 1.0 = full close).
- Decision is *advisory* — the caller (bot.py) executes the close via
  ``submit_order_with_risk_gate(..., reduce_only=True)``. Idempotency tracked by the
  caller (a freshly-closed position is gone from ``broker.positions``).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Optional

from engine.execute.execution.base import PositionSide


DEFAULT_MIN_SCORE = 70
DEFAULT_PCT = 1.0


def is_enabled() -> bool:
    return os.getenv("CRYPTO_REVERSE_EXIT_ENABLED", "1").strip().lower() in (
        "1", "true", "yes", "on",
    )


def min_score() -> int:
    raw = os.getenv("CRYPTO_REVERSE_EXIT_MIN_SCORE")
    if raw is None or raw == "":
        return DEFAULT_MIN_SCORE
    try:
        v = int(float(raw))
    except (TypeError, ValueError):
        return DEFAULT_MIN_SCORE
    if v < 0 or v > 100:
        return DEFAULT_MIN_SCORE
    return v


def exit_pct() -> float:
    raw = os.getenv("CRYPTO_REVERSE_EXIT_PCT")
    if raw is None or raw == "":
        return DEFAULT_PCT
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return DEFAULT_PCT
    if v <= 0 or v > 1.0:
        return DEFAULT_PCT
    return v


@dataclass
class ReverseExitDecision:
    triggered: bool
    symbol: str
    existing_side: str       # "long" / "short"
    new_side: str            # "long" / "short"
    close_qty: float
    reason: str

    @property
    def is_full_close(self) -> bool:
        return self.close_qty > 0 and abs(self.close_qty - getattr(self, "_total_qty", self.close_qty)) < 1e-12


def evaluate(
    signal: Any,
    position: Optional[Any],
) -> Optional[ReverseExitDecision]:
    """Return a decision when the new signal is opposite the open position
    and its score crosses the configured threshold. ``None`` otherwise.

    ``signal`` must expose ``.symbol``, ``.side`` (``"long"``/``"short"``),
    ``.analysis_score`` (int/float, 0..100).
    ``position`` is the broker's current Position or ``None``.
    """
    if not is_enabled():
        return None
    if position is None:
        return None
    if signal is None:
        return None

    new_side = str(getattr(signal, "side", "")).lower()
    if new_side not in ("long", "short"):
        return None

    pos_side_str = str(getattr(position, "side", "")).lower()
    if "long" in pos_side_str:
        existing = "long"
    elif "short" in pos_side_str:
        existing = "short"
    else:
        return None
    if existing == new_side:
        return None  # same direction → not a reverse signal

    score = getattr(signal, "analysis_score", None)
    try:
        score_val = float(score) if score is not None else 0.0
    except (TypeError, ValueError):
        return None
    if score_val < min_score():
        return None

    qty = float(getattr(position, "quantity", 0.0) or 0.0)
    if qty <= 0:
        return None
    pct = exit_pct()
    close_qty = qty * pct

    return ReverseExitDecision(
        triggered=True,
        symbol=str(getattr(signal, "symbol", "")),
        existing_side=existing,
        new_side=new_side,
        close_qty=close_qty,
        reason=(
            f"reverse_signal_exit: open={existing} → new={new_side} "
            f"score={score_val:.0f} ≥ {min_score()} → close {pct * 100:.0f}%"
        ),
    )


__all__ = (
    "DEFAULT_MIN_SCORE",
    "DEFAULT_PCT",
    "ReverseExitDecision",
    "is_enabled",
    "min_score",
    "exit_pct",
    "evaluate",
)
