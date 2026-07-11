"""Tier 1 — Order Book Imbalance extreme + TFI confluence (event-driven).

Binance ``depth100ms`` partial book stream pushes top-N levels every 100 ms.
When |OBI| >= ``CRYPTO_OBI_EXTREME_THRESHOLD`` (default 0.5) AND a recent
TFI (Trade Flow Imbalance) sample agrees on the same side, we enter
immediately — sub-second decision latency.

Academic backing (보고서 §5.3): OBI is a *fragile* single-source signal
(spoofing risk). Pairing with TFI confluence over a short rolling window
materially reduces false-positives.

Trigger
-------
- ``|OBI| >= threshold`` (e.g. 0.5)
- ``TFI`` sample exists within the last few hundred ms with the *same* side
- 100ms event fired → entry decision within 1s

Risk
----
Hold 2~10 minutes / TP +0.5~1% (scalping margin). Defaults: TP 0.7% / SL 0.4%
→ R:R 1.75.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Dict, Optional

from trade.strategy.engines.trend_pullback import TradeSignal


logger = logging.getLogger(__name__)


# ─── env readers ─────────────────────────────────────────────────────────

def obi_extreme_threshold() -> float:
    try:
        return float(os.getenv("CRYPTO_OBI_EXTREME_THRESHOLD", "0.5"))
    except (TypeError, ValueError):
        return 0.5


def obi_tfi_max_age_ms() -> int:
    """Max age (ms) for a TFI sample to be considered confluence-valid."""
    try:
        return int(float(os.getenv("CRYPTO_OBI_TFI_MAX_AGE_MS", "500")))
    except (TypeError, ValueError):
        return 500


def obi_tp_pct() -> float:
    try:
        return float(os.getenv("CRYPTO_OBI_TP_PCT", "0.007"))
    except (TypeError, ValueError):
        return 0.007


def obi_sl_pct() -> float:
    try:
        return float(os.getenv("CRYPTO_OBI_SL_PCT", "0.004"))
    except (TypeError, ValueError):
        return 0.004


# ─── event dataclasses ──────────────────────────────────────────────────

@dataclass(frozen=True)
class DepthEvent:
    """100ms depth snapshot event — pre-computed OBI on top-N levels.

    The dispatcher (engine.infra.ws.event_dispatcher) is responsible for computing
    ``obi`` from raw bid/ask volumes; this signal consumes the scalar.
    """

    symbol: str
    obi: float           # in [-1.0, +1.0]
    mid_price: float
    ts_ms: int


@dataclass(frozen=True)
class TradeFlowSample:
    """Recent TFI snapshot — same sign convention as ``DepthEvent.obi``."""

    symbol: str
    tfi: float           # in [-1.0, +1.0]
    ts_ms: int


# ─── evaluator ──────────────────────────────────────────────────────────

class Tier1OBIExtremeSignal:
    """OBI extreme + TFI confluence evaluator.

    State: per-symbol last TFI sample (replaced on new arrival).
    """

    def __init__(
        self,
        *,
        threshold: Optional[float] = None,
        tfi_max_age_ms: Optional[int] = None,
        tp_pct: Optional[float] = None,
        sl_pct: Optional[float] = None,
    ) -> None:
        self._threshold = obi_extreme_threshold() if threshold is None else float(threshold)
        self._tfi_max_age_ms = (
            obi_tfi_max_age_ms() if tfi_max_age_ms is None else int(tfi_max_age_ms)
        )
        self._tp_pct = obi_tp_pct() if tp_pct is None else float(tp_pct)
        self._sl_pct = obi_sl_pct() if sl_pct is None else float(sl_pct)
        if self._tp_pct <= 0 or self._sl_pct <= 0:
            raise ValueError("tp_pct/sl_pct must be positive")
        self._last_tfi: Dict[str, TradeFlowSample] = {}

    def on_trade_flow(self, sample: TradeFlowSample) -> None:
        if not isinstance(sample, TradeFlowSample):
            return
        self._last_tfi[sample.symbol] = sample

    def evaluate(self, event: DepthEvent) -> Optional[TradeSignal]:
        if not isinstance(event, DepthEvent):
            return None
        if event.mid_price is None or event.mid_price <= 0:
            return None
        if abs(event.obi) < self._threshold:
            return None

        sample = self._last_tfi.get(event.symbol)
        if sample is None:
            return None
        if event.ts_ms - sample.ts_ms > self._tfi_max_age_ms:
            return None
        if event.ts_ms < sample.ts_ms:
            # clock skew / out-of-order — be safe.
            return None

        # Confluence: same direction (both positive = long, both negative = short).
        if event.obi > 0 and sample.tfi > 0:
            side = "long"
        elif event.obi < 0 and sample.tfi < 0:
            side = "short"
        else:
            return None

        entry_price = float(event.mid_price)
        if side == "long":
            stop_loss = entry_price * (1.0 - self._sl_pct)
            tp1 = entry_price * (1.0 + self._tp_pct)
            tp2 = entry_price * (1.0 + 2.0 * self._tp_pct)
        else:
            stop_loss = entry_price * (1.0 + self._sl_pct)
            tp1 = entry_price * (1.0 - self._tp_pct)
            tp2 = entry_price * (1.0 - 2.0 * self._tp_pct)

        reason = (
            f"OBI extreme {event.obi:+.3f} + TFI confluence {sample.tfi:+.3f} {side}"
        )
        return TradeSignal(
            symbol=event.symbol,
            side=side,
            entry_price=entry_price,
            stop_loss=stop_loss,
            take_profit_1=tp1,
            take_profit_2=tp2,
            reason=reason,
            analysis_score=68,
            analysis_verdict="tier1_event",
            analysis_reasons=(
                f"OBI {event.obi:+.3f} (>={self._threshold})",
                f"TFI confluence {sample.tfi:+.3f}",
            ),
            trade_style="scalp",
            engine_name="Tier1OBIExtreme",
            entry_factors=(
                f"OBI {event.obi:+.3f}",
                f"TFI {sample.tfi:+.3f}",
            ),
        )


__all__ = (
    "DepthEvent",
    "TradeFlowSample",
    "Tier1OBIExtremeSignal",
    "obi_extreme_threshold",
    "obi_tfi_max_age_ms",
    "obi_tp_pct",
    "obi_sl_pct",
)
