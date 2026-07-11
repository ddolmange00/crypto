"""Tier 1 — Liquidation cascade re-entry signal (event-driven).

WebSocket ``forceOrder`` stream pushes individual liquidation fills in real
time. A single large liquidation (>= ``CRYPTO_LIQUIDATION_MIN_USD``, default
$1M) signals forced unwind. Empirically (보고서 §5.2.2 — hgnx/binance-
liquidation-track), large cascades produce a short-lived overshoot followed
by 1~3 minute mean reversion in the opposite direction.

Trigger logic
-------------
- A *long liquidation* (forced sell, ``side == "SELL"``) → price overshoots
  to the downside → we **buy** (long) after ``CRYPTO_LIQUIDATION_REENTRY_DELAY_SEC``
  (default 60s) on the reversion.
- A *short liquidation* (forced buy, ``side == "BUY"``) → price overshoots
  upside → we **short** after the same delay.

Risk
----
Tight scalp: TP +2% (``CRYPTO_LIQUIDATION_TP_PCT``) / SL -1%
(``CRYPTO_LIQUIDATION_SL_PCT``) → R:R 2.0. Hold 5~15 minutes (caller managed
via partial_exit / triple_barrier downstream).

This module exposes:

* :class:`LiquidationEvent` — frozen dataclass payload (price/qty/side/ts).
* :func:`is_tier1_enabled` / :func:`liquidation_min_usd` / etc — env readers.
* :class:`Tier1LiquidationReentrySignal` — stateful evaluator. Holds a small
  per-symbol queue of pending re-entries until their delay window matures.

WS wire-in is the responsibility of the dispatcher in
:mod:`engine.execute.execution.tier1_dispatcher` once
:mod:`engine.infra.ws.event_dispatcher` (sub-agent X) lands.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from trade.strategy.engines.trend_pullback import TradeSignal


logger = logging.getLogger(__name__)


# ─── env readers ─────────────────────────────────────────────────────────

def is_tier1_enabled() -> bool:
    val = os.getenv("CRYPTO_TIER1_ENABLED", "1")
    return val not in ("0", "false", "False", "")


def liquidation_min_usd() -> float:
    try:
        return float(os.getenv("CRYPTO_LIQUIDATION_MIN_USD", "1000000"))
    except (TypeError, ValueError):
        return 1_000_000.0


def liquidation_reentry_delay_sec() -> float:
    try:
        return float(os.getenv("CRYPTO_LIQUIDATION_REENTRY_DELAY_SEC", "60"))
    except (TypeError, ValueError):
        return 60.0


def liquidation_tp_pct() -> float:
    try:
        return float(os.getenv("CRYPTO_LIQUIDATION_TP_PCT", "0.02"))
    except (TypeError, ValueError):
        return 0.02


def liquidation_sl_pct() -> float:
    try:
        return float(os.getenv("CRYPTO_LIQUIDATION_SL_PCT", "0.01"))
    except (TypeError, ValueError):
        return 0.01


def liquidation_pending_ttl_sec() -> float:
    """IMP-272: max age (sec) of a pending re-entry, measured from its
    ``ready_ts_ms``. Past ``ready_ts_ms + ttl`` the reversion window is over,
    so the pending is dropped instead of fired (stale-fire guard) and stale
    buckets are pruned (memory-leak guard). ``<= 0`` disables the whole
    IMP-272 leak/stale guard (rollback to legacy behavior).
    """
    try:
        return float(os.getenv("CRYPTO_LIQUIDATION_PENDING_TTL_SEC", "300"))
    except (TypeError, ValueError):
        return 300.0


def liquidation_max_pending_per_symbol() -> int:
    """IMP-272: hard cap on pending re-entries kept per symbol. Bounds growth
    of a symbol that receives many liquidations faster than it is polled.
    Only enforced when the TTL guard is active. ``<= 0`` disables the cap.
    """
    try:
        return int(float(os.getenv("CRYPTO_LIQUIDATION_MAX_PENDING_PER_SYMBOL", "100")))
    except (TypeError, ValueError):
        return 100


# ─── event dataclass ─────────────────────────────────────────────────────

@dataclass(frozen=True)
class LiquidationEvent:
    """Single forceOrder WebSocket payload (normalized).

    ``side`` is the *liquidated position's* side as reported by Binance:
    ``"SELL"`` means a long position was force-sold (long liquidation);
    ``"BUY"`` means a short position was force-bought (short liquidation).
    """

    symbol: str
    side: str            # "BUY" (short liquidated) or "SELL" (long liquidated)
    price: float
    qty: float
    ts_ms: int           # epoch milliseconds

    @property
    def notional_usd(self) -> float:
        return self.price * self.qty


# ─── pending re-entry queue ──────────────────────────────────────────────

@dataclass
class _PendingReentry:
    symbol: str
    side: str            # "long" or "short" — direction of OUR planned entry
    trigger_price: float
    ready_ts_ms: int     # earliest fire time (event_ts + delay)
    source_notional: float


class Tier1LiquidationReentrySignal:
    """Stateful liquidation cascade re-entry evaluator.

    Usage::

        sig = Tier1LiquidationReentrySignal()
        # Step 1 — feed events as they arrive:
        sig.on_event(event)                         # queues a pending re-entry
        # Step 2 — periodically poll mature pendings with current price:
        ts = sig.poll(symbol="BTCUSDT", now_ms=..., mark_price=...)
        if ts is not None:
            executor.execute_signal(ts, context)
    """

    def __init__(
        self,
        *,
        min_usd: Optional[float] = None,
        delay_sec: Optional[float] = None,
        tp_pct: Optional[float] = None,
        sl_pct: Optional[float] = None,
        pending_ttl_sec: Optional[float] = None,
        max_pending_per_symbol: Optional[int] = None,
    ) -> None:
        self._min_usd = liquidation_min_usd() if min_usd is None else float(min_usd)
        self._delay_ms = int(
            (liquidation_reentry_delay_sec() if delay_sec is None else float(delay_sec))
            * 1000
        )
        self._tp_pct = liquidation_tp_pct() if tp_pct is None else float(tp_pct)
        self._sl_pct = liquidation_sl_pct() if sl_pct is None else float(sl_pct)
        if self._tp_pct <= 0 or self._sl_pct <= 0:
            raise ValueError("tp_pct/sl_pct must be positive")
        # IMP-272: leak/stale guard. ttl_ms <= 0 disables the whole guard.
        self._ttl_ms = int(
            (liquidation_pending_ttl_sec() if pending_ttl_sec is None
             else float(pending_ttl_sec))
            * 1000
        )
        self._max_pending = (
            liquidation_max_pending_per_symbol() if max_pending_per_symbol is None
            else int(max_pending_per_symbol)
        )
        # symbol -> list of pendings (FIFO, latest at end).
        self._pending: Dict[str, List[_PendingReentry]] = {}

    # ------------------------------------------------------------------

    def _prune_expired(self, symbol: str, now_ms: int) -> None:
        """IMP-272: drop pendings whose reversion window is over
        (``now_ms > ready_ts_ms + ttl``). No-op when the guard is disabled.
        """
        if self._ttl_ms <= 0:
            return
        bucket = self._pending.get(symbol)
        if not bucket:
            return
        kept = [p for p in bucket if now_ms <= p.ready_ts_ms + self._ttl_ms]
        dropped = len(bucket) - len(kept)
        if dropped:
            logger.info(
                "tier1_liq pruned %d expired pending(s) for %s", dropped, symbol,
            )
        if kept:
            self._pending[symbol] = kept
        else:
            self._pending.pop(symbol, None)

    def _enforce_cap(self, symbol: str) -> None:
        """IMP-272: cap per-symbol bucket size, dropping the oldest overflow.
        Only active alongside the TTL guard.
        """
        if self._ttl_ms <= 0 or self._max_pending <= 0:
            return
        bucket = self._pending.get(symbol)
        if not bucket or len(bucket) <= self._max_pending:
            return
        overflow = len(bucket) - self._max_pending
        del bucket[:overflow]
        logger.warning(
            "tier1_liq bucket cap hit for %s: dropped %d oldest pending(s)",
            symbol, overflow,
        )

    def on_event(self, event: LiquidationEvent) -> bool:
        """Queue a pending re-entry if the liquidation is large enough.

        Returns ``True`` when a new pending was queued, ``False`` otherwise.
        """
        if not isinstance(event, LiquidationEvent):
            return False
        if event.qty <= 0 or event.price <= 0:
            return False
        notional = event.notional_usd
        if notional < self._min_usd:
            return False
        side_upper = (event.side or "").upper()
        if side_upper == "SELL":
            # Long was force-sold → reversion long.
            our_side = "long"
        elif side_upper == "BUY":
            # Short was force-bought → reversion short.
            our_side = "short"
        else:
            return False

        pending = _PendingReentry(
            symbol=event.symbol,
            side=our_side,
            trigger_price=float(event.price),
            ready_ts_ms=int(event.ts_ms) + self._delay_ms,
            source_notional=notional,
        )
        bucket = self._pending.setdefault(event.symbol, [])
        bucket.append(pending)
        # IMP-272: prune expired (using this event's clock) + cap bucket so a
        # never-polled / cascade symbol cannot leak pendings unboundedly.
        self._prune_expired(event.symbol, int(event.ts_ms))
        self._enforce_cap(event.symbol)
        logger.info(
            "tier1_liq queued: %s side=%s notional=%.0f ready_in=%.1fs",
            event.symbol, our_side, notional, self._delay_ms / 1000.0,
        )
        return True

    def poll(
        self,
        symbol: str,
        now_ms: int,
        mark_price: float,
    ) -> Optional[TradeSignal]:
        """Return a TradeSignal if a queued pending has matured.

        Consumes the oldest mature pending for ``symbol``. Returns ``None``
        when nothing is ready or ``mark_price`` is invalid.
        """
        # IMP-272: drop pendings whose reversion window is over before polling,
        # so a long-stale pending can never fire.
        self._prune_expired(symbol, now_ms)
        bucket = self._pending.get(symbol)
        if not bucket:
            return None
        if mark_price is None or mark_price <= 0:
            return None

        # Find oldest mature pending (expired ones already pruned above).
        idx = next(
            (i for i, p in enumerate(bucket) if p.ready_ts_ms <= now_ms),
            None,
        )
        if idx is None:
            return None
        pending = bucket.pop(idx)
        if not bucket:
            self._pending.pop(symbol, None)

        return self._build_signal(pending, float(mark_price))

    def pending_count(self, symbol: Optional[str] = None) -> int:
        if symbol is None:
            return sum(len(v) for v in self._pending.values())
        return len(self._pending.get(symbol, []))

    # ------------------------------------------------------------------

    def _build_signal(
        self,
        pending: _PendingReentry,
        entry_price: float,
    ) -> TradeSignal:
        if pending.side == "long":
            stop_loss = entry_price * (1.0 - self._sl_pct)
            tp1 = entry_price * (1.0 + self._tp_pct)
            tp2 = entry_price * (1.0 + 2.0 * self._tp_pct)
        else:
            stop_loss = entry_price * (1.0 + self._sl_pct)
            tp1 = entry_price * (1.0 - self._tp_pct)
            tp2 = entry_price * (1.0 - 2.0 * self._tp_pct)

        reason = (
            f"liquidation re-entry {pending.side}; "
            f"source_notional={pending.source_notional:,.0f}USD; "
            f"trigger={pending.trigger_price:.4f}; entry={entry_price:.4f}"
        )
        return TradeSignal(
            symbol=pending.symbol,
            side=pending.side,
            entry_price=entry_price,
            stop_loss=stop_loss,
            take_profit_1=tp1,
            take_profit_2=tp2,
            reason=reason,
            analysis_score=70,   # event-driven boost — caller grade gates final
            analysis_verdict="tier1_event",
            analysis_reasons=(
                f"liquidation {pending.source_notional:,.0f}USD cascade",
            ),
            trade_style="scalp",
            engine_name="Tier1LiquidationReentry",
            entry_factors=(
                f"청산 {pending.source_notional:,.0f}USD reversion",
                f"트리거가 {pending.trigger_price:.4f}",
            ),
        )


__all__ = (
    "LiquidationEvent",
    "Tier1LiquidationReentrySignal",
    "is_tier1_enabled",
    "liquidation_min_usd",
    "liquidation_reentry_delay_sec",
    "liquidation_tp_pct",
    "liquidation_sl_pct",
    "liquidation_pending_ttl_sec",
    "liquidation_max_pending_per_symbol",
)
