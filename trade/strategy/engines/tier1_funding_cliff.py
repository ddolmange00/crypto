"""Tier 1 — Funding cliff contrarian (event-driven).

Binance ``markPrice`` 1-second stream pushes ``markPrice`` + ``estimatedSettlePrice``
+ ``lastFundingRate`` + ``nextFundingTime``. When the funding rate magnitude
approaches a "cliff" (|rate| >= ``CRYPTO_FUNDING_CLIFF_THRESHOLD``, default
0.05% = 0.0005) within a short window before the next settlement, crowded
positioning is about to pay → take the contrarian side, expect reversion
after settlement.

Trigger
-------
- |funding_rate| >= threshold
- ``nextFundingTime`` - now <= ``CRYPTO_FUNDING_CLIFF_PRE_SETTLEMENT_SEC``
  (default 600s = 10 minutes before settlement)
- positive cliff (longs pay) → enter **short**
- negative cliff (shorts pay) → enter **long**

Hold 15 minutes ~ 1 hour (post-settlement reversion). Defaults: TP 0.6% /
SL 0.4% → R:R 1.5.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Optional

from trade.strategy.engines.trend_pullback import TradeSignal


logger = logging.getLogger(__name__)


# ─── env readers ─────────────────────────────────────────────────────────

def funding_cliff_threshold() -> float:
    try:
        return float(os.getenv("CRYPTO_FUNDING_CLIFF_THRESHOLD", "0.0005"))
    except (TypeError, ValueError):
        return 0.0005


def funding_cliff_pre_settlement_sec() -> float:
    try:
        return float(os.getenv("CRYPTO_FUNDING_CLIFF_PRE_SETTLEMENT_SEC", "600"))
    except (TypeError, ValueError):
        return 600.0


def funding_cliff_tp_pct() -> float:
    try:
        return float(os.getenv("CRYPTO_FUNDING_CLIFF_TP_PCT", "0.006"))
    except (TypeError, ValueError):
        return 0.006


def funding_cliff_sl_pct() -> float:
    try:
        return float(os.getenv("CRYPTO_FUNDING_CLIFF_SL_PCT", "0.004"))
    except (TypeError, ValueError):
        return 0.004


# ─── event dataclass ─────────────────────────────────────────────────────

@dataclass(frozen=True)
class MarkPriceEvent:
    """markPrice 1s stream payload (normalized)."""

    symbol: str
    mark_price: float
    funding_rate: float           # last (current) funding rate
    next_funding_ts_ms: int       # epoch ms of next settlement
    ts_ms: int                    # event timestamp


class Tier1FundingCliffSignal:
    """Funding cliff contrarian evaluator.

    Stateless — every event is evaluated independently. The dispatcher's
    per-symbol cooldown prevents duplicate fires within the settlement window.
    """

    def __init__(
        self,
        *,
        threshold: Optional[float] = None,
        pre_settlement_sec: Optional[float] = None,
        tp_pct: Optional[float] = None,
        sl_pct: Optional[float] = None,
    ) -> None:
        self._threshold = (
            funding_cliff_threshold() if threshold is None else float(threshold)
        )
        self._pre_settlement_ms = int(
            (funding_cliff_pre_settlement_sec() if pre_settlement_sec is None
             else float(pre_settlement_sec))
            * 1000
        )
        self._tp_pct = funding_cliff_tp_pct() if tp_pct is None else float(tp_pct)
        self._sl_pct = funding_cliff_sl_pct() if sl_pct is None else float(sl_pct)
        if self._tp_pct <= 0 or self._sl_pct <= 0:
            raise ValueError("tp_pct/sl_pct must be positive")
        if self._threshold <= 0:
            raise ValueError("threshold must be positive")

    def evaluate(self, event: MarkPriceEvent) -> Optional[TradeSignal]:
        if not isinstance(event, MarkPriceEvent):
            return None
        if event.mark_price is None or event.mark_price <= 0:
            return None

        rate = event.funding_rate
        if rate is None:
            return None
        if abs(rate) < self._threshold:
            return None

        time_to_settle_ms = event.next_funding_ts_ms - event.ts_ms
        if time_to_settle_ms < 0:
            # Settlement already passed for this event — skip.
            return None
        if time_to_settle_ms > self._pre_settlement_ms:
            return None

        # Contrarian: positive funding (longs pay) → short; negative → long.
        if rate > 0:
            side = "short"
        else:
            side = "long"

        entry_price = float(event.mark_price)
        if side == "long":
            stop_loss = entry_price * (1.0 - self._sl_pct)
            tp1 = entry_price * (1.0 + self._tp_pct)
            tp2 = entry_price * (1.0 + 2.0 * self._tp_pct)
        else:
            stop_loss = entry_price * (1.0 + self._sl_pct)
            tp1 = entry_price * (1.0 - self._tp_pct)
            tp2 = entry_price * (1.0 - 2.0 * self._tp_pct)

        reason = (
            f"funding cliff {rate:+.5f} {side} (settle in {time_to_settle_ms / 1000:.0f}s)"
        )
        return TradeSignal(
            symbol=event.symbol,
            side=side,
            entry_price=entry_price,
            stop_loss=stop_loss,
            take_profit_1=tp1,
            take_profit_2=tp2,
            reason=reason,
            analysis_score=65,
            analysis_verdict="tier1_event",
            analysis_reasons=(
                f"funding {rate:+.5f} (|rate|>={self._threshold:.5f})",
                f"settle in {time_to_settle_ms / 1000:.0f}s",
            ),
            trade_style="scalp",
            engine_name="Tier1FundingCliff",
            entry_factors=(
                f"funding {rate * 100:.3f}%",
                f"pre-settlement {time_to_settle_ms / 1000:.0f}s",
            ),
        )


__all__ = (
    "MarkPriceEvent",
    "Tier1FundingCliffSignal",
    "funding_cliff_threshold",
    "funding_cliff_pre_settlement_sec",
    "funding_cliff_tp_pct",
    "funding_cliff_sl_pct",
)
