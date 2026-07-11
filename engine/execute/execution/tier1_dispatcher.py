"""Tier 1 event dispatcher — routes WS events to event-driven signals.

Sits *downstream* of :mod:`engine.infra.ws.event_dispatcher` (sub-agent X) and
*upstream* of :class:`engine.execute.execution.executor.Executor`. The WS layer
classifies raw stream frames into Tier 1 events; this dispatcher evaluates
the three Tier 1 signals (liquidation re-entry / OBI extreme / funding
cliff), enforces priority + per-symbol cooldown, and invokes
``Executor.execute_signal`` asynchronously.

Priority on simultaneous fire (same symbol, same evaluation pass):
``liquidation > obi_extreme > funding_cliff``

Per-symbol cooldown: ``CRYPTO_TIER1_COOLDOWN_SEC`` (default 300s = 5 min).
A successful (non-blocked) fill or a blocking-by-downstream-gate both reset
the cooldown — duplicates within the cooldown window are silently dropped.
The cooldown is shared across all three Tier 1 signals per symbol.

Executor is a synchronous class; the dispatcher offloads ``execute_signal``
calls via :func:`asyncio.to_thread` so the WS loop is never blocked.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass
from typing import Awaitable, Callable, Dict, Optional

from engine.execute.execution.executor import ExecutionReport, Executor
from engine.risk.risk.risk_engine import RiskContext
from trade.strategy.engines.tier1_funding_cliff import (
    MarkPriceEvent,
    Tier1FundingCliffSignal,
)
from trade.strategy.engines.tier1_liquidation_reentry import (
    LiquidationEvent,
    Tier1LiquidationReentrySignal,
)
from trade.strategy.engines.tier1_obi_extreme import (
    DepthEvent,
    Tier1OBIExtremeSignal,
    TradeFlowSample,
)
from trade.strategy.engines.trend_pullback import TradeSignal


logger = logging.getLogger(__name__)


# Priority order — higher index = higher priority kept on tie.
_PRIORITY = {
    "Tier1LiquidationReentry": 3,
    "Tier1OBIExtreme": 2,
    "Tier1FundingCliff": 1,
}


def tier1_cooldown_sec() -> float:
    try:
        return float(os.getenv("CRYPTO_TIER1_COOLDOWN_SEC", "300"))
    except (TypeError, ValueError):
        return 300.0


def is_tier1_dispatcher_enabled() -> bool:
    val = os.getenv("CRYPTO_TIER1_ENABLED", "1")
    return val not in ("0", "false", "False", "")


RiskContextProvider = Callable[[str], RiskContext]


@dataclass
class _DispatchResult:
    """Internal book-keeping for tests and audit."""

    chosen_engine: Optional[str]
    report: Optional[ExecutionReport]
    skipped_reason: Optional[str]


class Tier1Dispatcher:
    """Coordinates Tier 1 event-driven signal evaluation + execution.

    Parameters
    ----------
    executor:
        Configured :class:`Executor` instance (broker / risk wired).
    risk_context_provider:
        Callable returning a fresh :class:`RiskContext` for the given symbol.
        Invoked just before execution to capture latest equity / positions.
    liquidation_signal / obi_signal / funding_signal:
        Optional pre-configured evaluators. Defaults are constructed from
        environment variables.
    cooldown_sec:
        Overrides ``CRYPTO_TIER1_COOLDOWN_SEC``. ``None`` reads env.
    """

    def __init__(
        self,
        executor: Executor,
        risk_context_provider: RiskContextProvider,
        *,
        liquidation_signal: Optional[Tier1LiquidationReentrySignal] = None,
        obi_signal: Optional[Tier1OBIExtremeSignal] = None,
        funding_signal: Optional[Tier1FundingCliffSignal] = None,
        cooldown_sec: Optional[float] = None,
    ) -> None:
        self._executor = executor
        self._risk_provider = risk_context_provider
        self._liq = liquidation_signal or Tier1LiquidationReentrySignal()
        self._obi = obi_signal or Tier1OBIExtremeSignal()
        self._fund = funding_signal or Tier1FundingCliffSignal()
        self._cooldown_ms = int(
            (tier1_cooldown_sec() if cooldown_sec is None else float(cooldown_sec))
            * 1000
        )
        # symbol -> last-fire epoch ms (monotonic-ish via time.time()*1000).
        self._last_fire_ms: Dict[str, int] = {}

    # ─── event ingress ───────────────────────────────────────────────

    def on_liquidation(self, event: LiquidationEvent) -> bool:
        """Queue a pending liquidation re-entry. Does not fire immediately
        — re-entry matures after the configured delay; call
        :meth:`poll_pending_liquidations` periodically."""
        if not is_tier1_dispatcher_enabled():
            return False
        return self._liq.on_event(event)

    def on_trade_flow(self, sample: TradeFlowSample) -> None:
        """Update the latest TFI sample (used by OBI extreme confluence)."""
        if not is_tier1_dispatcher_enabled():
            return
        self._obi.on_trade_flow(sample)

    async def dispatch_depth(
        self,
        event: DepthEvent,
        *,
        now_ms: Optional[int] = None,
    ) -> _DispatchResult:
        """Evaluate an OBI extreme event and fire if confluence holds."""
        if not is_tier1_dispatcher_enabled():
            return _DispatchResult(None, None, "disabled")
        signal = self._obi.evaluate(event)
        if signal is None:
            return _DispatchResult(None, None, "no_signal")
        return await self._fire(signal, now_ms=now_ms or event.ts_ms)

    async def dispatch_mark_price(
        self,
        event: MarkPriceEvent,
        *,
        now_ms: Optional[int] = None,
    ) -> _DispatchResult:
        """Evaluate a funding cliff event and fire if conditions met."""
        if not is_tier1_dispatcher_enabled():
            return _DispatchResult(None, None, "disabled")
        signal = self._fund.evaluate(event)
        if signal is None:
            return _DispatchResult(None, None, "no_signal")
        return await self._fire(signal, now_ms=now_ms or event.ts_ms)

    async def poll_pending_liquidations(
        self,
        symbol: str,
        *,
        now_ms: int,
        mark_price: float,
    ) -> _DispatchResult:
        """Fire any matured liquidation re-entry pending for ``symbol``."""
        if not is_tier1_dispatcher_enabled():
            return _DispatchResult(None, None, "disabled")
        signal = self._liq.poll(symbol, now_ms=now_ms, mark_price=mark_price)
        if signal is None:
            return _DispatchResult(None, None, "no_pending")
        return await self._fire(signal, now_ms=now_ms)

    async def dispatch_concurrent(
        self,
        *,
        depth_event: Optional[DepthEvent] = None,
        mark_price_event: Optional[MarkPriceEvent] = None,
        pending_liq_symbol: Optional[str] = None,
        pending_liq_mark_price: Optional[float] = None,
        now_ms: int,
    ) -> _DispatchResult:
        """Evaluate up to all three signals in one pass and fire the highest-
        priority one (liquidation > obi > funding).

        Used when multiple Tier 1 events arrive in the same WS tick.
        """
        if not is_tier1_dispatcher_enabled():
            return _DispatchResult(None, None, "disabled")
        candidates: list[TradeSignal] = []

        if pending_liq_symbol is not None and pending_liq_mark_price is not None:
            sig = self._liq.poll(
                pending_liq_symbol,
                now_ms=now_ms,
                mark_price=pending_liq_mark_price,
            )
            if sig is not None:
                candidates.append(sig)

        if depth_event is not None:
            sig = self._obi.evaluate(depth_event)
            if sig is not None:
                candidates.append(sig)

        if mark_price_event is not None:
            sig = self._fund.evaluate(mark_price_event)
            if sig is not None:
                candidates.append(sig)

        if not candidates:
            return _DispatchResult(None, None, "no_signal")

        # Pick highest priority.
        candidates.sort(
            key=lambda s: _PRIORITY.get(s.engine_name, 0),
            reverse=True,
        )
        return await self._fire(candidates[0], now_ms=now_ms)

    # ─── execution ───────────────────────────────────────────────────

    async def _fire(
        self,
        signal: TradeSignal,
        *,
        now_ms: int,
    ) -> _DispatchResult:
        # Per-symbol cooldown.
        last = self._last_fire_ms.get(signal.symbol)
        if last is not None and (now_ms - last) < self._cooldown_ms:
            remaining = (self._cooldown_ms - (now_ms - last)) / 1000.0
            logger.info(
                "tier1 cooldown: %s engine=%s remaining=%.1fs",
                signal.symbol, signal.engine_name, remaining,
            )
            return _DispatchResult(
                signal.engine_name, None,
                f"cooldown_{remaining:.1f}s",
            )

        # Mark cooldown *before* execution to prevent re-entry from
        # overlapping events while the call is in flight.
        self._last_fire_ms[signal.symbol] = now_ms

        try:
            context = self._risk_provider(signal.symbol)
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "tier1 risk_context_provider failed: %s %s",
                signal.symbol, exc,
            )
            return _DispatchResult(
                signal.engine_name, None,
                f"risk_context_error: {exc}",
            )

        # Executor is sync — offload so the asyncio WS loop stays responsive.
        try:
            report = await asyncio.to_thread(
                self._executor.execute_signal, signal, context,
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception(
                "tier1 execute_signal failed: %s %s",
                signal.symbol, signal.engine_name,
            )
            return _DispatchResult(
                signal.engine_name, None,
                f"execute_error: {exc}",
            )

        logger.info(
            "tier1 fired: symbol=%s engine=%s status=%s reason=%s",
            signal.symbol, signal.engine_name, report.status, report.reason,
        )
        return _DispatchResult(signal.engine_name, report, None)

    # ─── audit / test helpers ────────────────────────────────────────

    def last_fire_ms(self, symbol: str) -> Optional[int]:
        return self._last_fire_ms.get(symbol)

    def reset_cooldown(self, symbol: Optional[str] = None) -> None:
        if symbol is None:
            self._last_fire_ms.clear()
        else:
            self._last_fire_ms.pop(symbol, None)


__all__ = (
    "Tier1Dispatcher",
    "tier1_cooldown_sec",
    "is_tier1_dispatcher_enabled",
)
