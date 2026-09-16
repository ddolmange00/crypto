"""MTF lookahead fence.

A higher-timeframe candle is visible to a lower-timeframe decision ONLY after
it fully closes: candle.close_ts <= decision_ts. Anything still forming is
invisible (returns None). 1m execution + 15m signal + 4h regime all read
through this single gate.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class MTFCandle:
    open_ts: int   # UTC seconds, bucket open
    tf_minutes: int
    open: float
    high: float
    low: float
    close: float
    volume: float

    @property
    def close_ts(self) -> int:
        return self.open_ts + self.tf_minutes * 60


class LookaheadBlocked(RuntimeError):
    pass


@dataclass
class MTFView:
    """Per-TF sorted candles with close-gated reads."""
    candles: dict[int, list[MTFCandle]] = field(default_factory=dict)

    def add_candles(self, tf_minutes: int, candles: list[MTFCandle]) -> None:
        self.candles[tf_minutes] = sorted(candles, key=lambda c: c.open_ts)

    def last_closed(self, tf_minutes: int, decision_ts: int) -> MTFCandle | None:
        """Latest candle with close_ts <= decision_ts. None when absent."""
        best: MTFCandle | None = None
        for c in self.candles.get(tf_minutes, []):
            if c.close_ts <= decision_ts:
                best = c
            else:
                break
        return best

    def require_closed(self, tf_minutes: int, decision_ts: int) -> MTFCandle:
        c = self.last_closed(tf_minutes, decision_ts)
        if c is None:
            raise LookaheadBlocked(
                f"no closed {tf_minutes}m candle at decision_ts={decision_ts}")
        return c

    def evaluate_signal_triplet(self, decision_ts: int) -> dict[str, MTFCandle | None]:
        """1m execution + 15m signal + 4h regime, all close-gated."""
        return {
            "execution_1m": self.last_closed(1, decision_ts),
            "signal_15m": self.last_closed(15, decision_ts),
            "regime_240m": self.last_closed(240, decision_ts),
        }
