"""Replay architecture that reuses live MarketSnapshot schema."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable, List, Optional

from config.settings import Settings
from engine.learn.review.trade_journal import TradeJournal
from engine.observe.scanner.market_data import MarketSnapshot
from trade.strategy.engines.trend_pullback import TradeSignal, TrendPullbackSignalEngine


@dataclass(frozen=True)
class ReplayFrame:
    snapshot: MarketSnapshot
    label: str = ""


@dataclass(frozen=True)
class ReplayResult:
    frames: int
    signals: int
    signal_symbols: tuple[str, ...]


class SnapshotReplayRunner:
    """Run historical MarketSnapshot frames through the live signal path."""

    def __init__(
        self,
        settings: Settings,
        signal_engine: Optional[TrendPullbackSignalEngine] = None,
        journal: Optional[TradeJournal] = None,
    ) -> None:
        self._settings = settings
        self._signal_engine = signal_engine or TrendPullbackSignalEngine()
        self._journal = journal

    def run(
        self,
        frames: Iterable[ReplayFrame],
        on_signal: Optional[Callable[[TradeSignal, ReplayFrame], None]] = None,
    ) -> ReplayResult:
        signal_symbols: List[str] = []
        frame_count = 0
        for frame in frames:
            frame_count += 1
            signal = self._signal_engine.evaluate(frame.snapshot)
            if signal is None:
                continue
            signal_symbols.append(signal.symbol)
            if on_signal is not None:
                on_signal(signal, frame)
        result = ReplayResult(
            frames=frame_count,
            signals=len(signal_symbols),
            signal_symbols=tuple(signal_symbols),
        )
        if self._journal is not None:
            self._journal.append_event("replay_complete", result.__dict__)
        return result
