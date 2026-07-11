"""Tier 1 dispatcher — unit tests.

Uses a fake Executor (records calls / returns canned ExecutionReport) plus
a fake risk_context_provider. Validates:

- per-symbol cooldown (5 min default → here shortened)
- priority order on simultaneous fire (liquidation > obi > funding)
- executor invoked exactly once with the chosen signal
- risk_context_provider failure does not raise into the WS loop
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import List, Optional

import pytest

from engine.execute.execution.executor import ExecutionReport
from engine.risk.risk.risk_engine import RiskContext
from engine.decide.signal.tier1_dispatcher import Tier1Dispatcher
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


# ─── fakes ──────────────────────────────────────────────────────────────

@dataclass
class _FakeExecutor:
    calls: List[TradeSignal] = field(default_factory=list)
    raises: bool = False

    def execute_signal(self, signal: TradeSignal, context, **kwargs) -> ExecutionReport:
        if self.raises:
            raise RuntimeError("boom")
        self.calls.append(signal)
        return ExecutionReport(
            status="filled",
            symbol=signal.symbol,
            order_id="ord-1",
            grade="A",
            leverage=5,
        )


def _ctx_provider(symbol: str) -> RiskContext:
    return RiskContext(
        equity=10_000.0,
        open_positions={},
        mark_prices={symbol: 50_000.0},
        daily_pnl=0.0,
        consecutive_losses=0,
    )


def _bad_ctx_provider(symbol: str) -> RiskContext:
    raise RuntimeError("ctx_failure")


def _make_dispatcher(
    cooldown_sec: float = 300.0,
    *,
    executor: Optional[_FakeExecutor] = None,
    ctx=_ctx_provider,
) -> tuple[Tier1Dispatcher, _FakeExecutor]:
    ex = executor or _FakeExecutor()
    disp = Tier1Dispatcher(
        executor=ex,  # type: ignore[arg-type]
        risk_context_provider=ctx,
        liquidation_signal=Tier1LiquidationReentrySignal(
            min_usd=1_000_000, delay_sec=60, tp_pct=0.02, sl_pct=0.01,
        ),
        obi_signal=Tier1OBIExtremeSignal(
            threshold=0.5, tfi_max_age_ms=500, tp_pct=0.007, sl_pct=0.004,
        ),
        funding_signal=Tier1FundingCliffSignal(
            threshold=0.0005, pre_settlement_sec=600,
            tp_pct=0.006, sl_pct=0.004,
        ),
        cooldown_sec=cooldown_sec,
    )
    return disp, ex


# ─── tests ──────────────────────────────────────────────────────────────

def test_obi_dispatch_calls_executor():
    disp, ex = _make_dispatcher()
    disp.on_trade_flow(TradeFlowSample(symbol="BTCUSDT", tfi=+0.4, ts_ms=1_000_000))
    evt = DepthEvent(symbol="BTCUSDT", obi=+0.7, mid_price=50_000.0, ts_ms=1_000_200)

    result = asyncio.run(disp.dispatch_depth(evt))
    assert result.chosen_engine == "Tier1OBIExtreme"
    assert result.report is not None
    assert result.report.status == "filled"
    assert len(ex.calls) == 1
    assert ex.calls[0].engine_name == "Tier1OBIExtreme"


def test_per_symbol_cooldown_blocks_second_fire():
    disp, ex = _make_dispatcher(cooldown_sec=300.0)
    disp.on_trade_flow(TradeFlowSample(symbol="BTCUSDT", tfi=+0.4, ts_ms=1_000_000))

    # First OBI fires
    r1 = asyncio.run(disp.dispatch_depth(
        DepthEvent(symbol="BTCUSDT", obi=+0.7, mid_price=50_000.0, ts_ms=1_000_200),
    ))
    assert r1.report is not None
    assert len(ex.calls) == 1

    # Second event 30s later — still in cooldown (300s)
    disp.on_trade_flow(TradeFlowSample(symbol="BTCUSDT", tfi=+0.5, ts_ms=1_030_000))
    r2 = asyncio.run(disp.dispatch_depth(
        DepthEvent(symbol="BTCUSDT", obi=+0.8, mid_price=50_100.0, ts_ms=1_030_200),
    ))
    assert r2.report is None
    assert r2.skipped_reason is not None and r2.skipped_reason.startswith("cooldown_")
    assert len(ex.calls) == 1  # not invoked again


def test_cooldown_expires_allows_re_fire():
    disp, ex = _make_dispatcher(cooldown_sec=300.0)
    disp.on_trade_flow(TradeFlowSample(symbol="BTCUSDT", tfi=+0.4, ts_ms=1_000_000))
    asyncio.run(disp.dispatch_depth(
        DepthEvent(symbol="BTCUSDT", obi=+0.7, mid_price=50_000.0, ts_ms=1_000_200),
    ))

    # 301s later — cooldown over.
    disp.on_trade_flow(TradeFlowSample(symbol="BTCUSDT", tfi=+0.5, ts_ms=1_301_000))
    r2 = asyncio.run(disp.dispatch_depth(
        DepthEvent(symbol="BTCUSDT", obi=+0.8, mid_price=50_100.0, ts_ms=1_301_200),
    ))
    assert r2.report is not None
    assert len(ex.calls) == 2


def test_priority_liquidation_beats_obi_and_funding():
    """When all three fire same tick → liquidation wins."""
    disp, ex = _make_dispatcher()
    # Queue a pending liquidation matured at now_ms.
    disp.on_liquidation(LiquidationEvent(
        symbol="BTCUSDT", side="SELL", price=50_000.0, qty=30.0,
        ts_ms=1_000_000,
    ))
    disp.on_trade_flow(TradeFlowSample(symbol="BTCUSDT", tfi=+0.4, ts_ms=1_059_900))

    now_ms = 1_060_500  # >= ready_ts (1_060_000)
    result = asyncio.run(disp.dispatch_concurrent(
        depth_event=DepthEvent(
            symbol="BTCUSDT", obi=+0.7, mid_price=50_000.0, ts_ms=now_ms,
        ),
        mark_price_event=MarkPriceEvent(
            symbol="BTCUSDT", mark_price=50_000.0, funding_rate=+0.0010,
            next_funding_ts_ms=now_ms + 60_000, ts_ms=now_ms,
        ),
        pending_liq_symbol="BTCUSDT",
        pending_liq_mark_price=49_500.0,
        now_ms=now_ms,
    ))
    assert result.chosen_engine == "Tier1LiquidationReentry"
    assert len(ex.calls) == 1
    assert ex.calls[0].engine_name == "Tier1LiquidationReentry"


def test_priority_obi_beats_funding_when_no_liquidation():
    disp, ex = _make_dispatcher()
    disp.on_trade_flow(TradeFlowSample(symbol="BTCUSDT", tfi=+0.4, ts_ms=1_000_000))
    now_ms = 1_000_200
    result = asyncio.run(disp.dispatch_concurrent(
        depth_event=DepthEvent(
            symbol="BTCUSDT", obi=+0.7, mid_price=50_000.0, ts_ms=now_ms,
        ),
        mark_price_event=MarkPriceEvent(
            symbol="BTCUSDT", mark_price=50_000.0, funding_rate=+0.0010,
            next_funding_ts_ms=now_ms + 60_000, ts_ms=now_ms,
        ),
        now_ms=now_ms,
    ))
    assert result.chosen_engine == "Tier1OBIExtreme"
    assert len(ex.calls) == 1


def test_risk_context_provider_failure_handled():
    """ctx provider raising → returns error result, does not propagate."""
    disp, ex = _make_dispatcher(ctx=_bad_ctx_provider)
    disp.on_trade_flow(TradeFlowSample(symbol="BTCUSDT", tfi=+0.4, ts_ms=1_000_000))
    result = asyncio.run(disp.dispatch_depth(
        DepthEvent(symbol="BTCUSDT", obi=+0.7, mid_price=50_000.0, ts_ms=1_000_200),
    ))
    assert result.report is None
    assert result.skipped_reason is not None
    assert "risk_context_error" in result.skipped_reason
    assert len(ex.calls) == 0
