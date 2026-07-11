"""Al Brooks Second Entry meta wrapper signal engine.

Concept: After a 1차 signal stops out (SL hit), the market often offers a
"second entry" in the same direction within a few bars — a classic Al Brooks
price-action pattern. This engine fires when:

  1. A stop-out for the same (symbol, side) occurred within the last N=10 bars
     (timestamp-based — N × inferred_bar_seconds).
  2. A fresh inner signal of the same side is generated on the current bar
     by any of the underlying signal engines (excluding this meta engine).

Risk:
- entry / SL / TP are taken from the 2차 inner signal directly (so the inner
  engine's swing-based SL is preserved). TP1/TP2 are normalised to 1.5R/3.0R
  derived from (entry - SL) for longs (SL - entry for shorts) so RR is uniform.

State feeding:
- Backtest:  simulator calls engine.register_stop_out(symbol, side, exit_time)
             on every ClosedTrade where exit_reason == "sl".
- Live:      bot.py calls engine.register_stop_out(...) when broker closes a
             position at SL.

trade_style inherits from the inner 2차 signal.
"""

from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Deque, Dict, Iterable, List, Optional, Tuple

from engine.observe.scanner.market_data import MarketSnapshot
from trade.strategy.engines.trend_pullback import TradeSignal


logger = logging.getLogger(__name__)


_ALLOWED_SYMBOLS = {"BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT"}

# Window: 2차 진입은 1차 SL 직후 20봉 안에서만 유효
# (10봉 → 20봉으로 확장: SL 직후 방향 재확인 신호가 나오는 데 더 넓은 여유 필요)
SECOND_ENTRY_WINDOW_BARS = 20

# Primary TF heuristic — bar duration used to convert "10 bars" into seconds.
# 15m 봉이 기본. 다른 TF라도 candles_15m 슬롯의 첫 2봉 timestamp 차이로 자동 보정.
_DEFAULT_BAR_SECONDS = 15 * 60


@dataclass(frozen=True)
class _StopOut:
    symbol: str
    side: str               # "long" | "short"
    timestamp: datetime


class AlBrooksSecondEntryEngine:
    """Meta engine: emit a 2차 진입 signal after a recent same-direction stop-out."""

    def __init__(
        self,
        inner_engines: Optional[Iterable[object]] = None,
        window_bars: int = SECOND_ENTRY_WINDOW_BARS,
        max_history: int = 200,
    ) -> None:
        # Inner engines may be injected post-construction via attach_inner_engines()
        # (simulator builds engines lazily) — keep this list mutable.
        self._inner: List[object] = list(inner_engines or [])
        self._window_bars = window_bars
        self._max_history = max_history
        self._stop_outs: Dict[str, Deque[_StopOut]] = {}

    # ------------------------------------------------------------------ wiring
    def attach_inner_engines(self, engines: Iterable[object]) -> None:
        """Set the inner engine list. Excludes this engine instance to avoid loop."""
        self._inner = [e for e in engines if e is not self]

    def register_stop_out(self, symbol: str, side: str, timestamp: datetime) -> None:
        """Record an SL exit. Called by simulator / live broker on stop-out."""
        if symbol not in _ALLOWED_SYMBOLS:
            return
        if side not in ("long", "short"):
            return
        if not isinstance(timestamp, datetime):
            return
        bucket = self._stop_outs.setdefault(symbol, deque(maxlen=self._max_history))
        bucket.append(_StopOut(symbol=symbol, side=side, timestamp=timestamp))

    def clear_history(self) -> None:
        self._stop_outs.clear()

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _infer_bar_seconds(snapshot: MarketSnapshot) -> int:
        candles = snapshot.candles_15m
        if len(candles) >= 2:
            delta = candles[-1].timestamp - candles[-2].timestamp
            seconds = int(delta.total_seconds())
            if seconds > 0:
                return seconds
        return _DEFAULT_BAR_SECONDS

    def _has_recent_stop_out(
        self,
        symbol: str,
        side: str,
        now: datetime,
        window_seconds: int,
    ) -> bool:
        bucket = self._stop_outs.get(symbol)
        if not bucket:
            return False
        cutoff = now - timedelta(seconds=window_seconds)
        for record in reversed(bucket):
            if record.timestamp < cutoff:
                # deque is ordered oldest→newest; once we pass cutoff we can stop
                return False
            if record.side == side and record.timestamp <= now:
                return True
        return False

    # ------------------------------------------------------------------ evaluate
    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        if snapshot.symbol not in _ALLOWED_SYMBOLS:
            return None
        if not snapshot.candles_15m:
            return None
        if not self._inner:
            return None

        now = snapshot.candles_15m[-1].timestamp
        bar_seconds = self._infer_bar_seconds(snapshot)
        window_seconds = bar_seconds * self._window_bars

        # Run inner engines, keep the highest-score signal per side
        best_by_side: Dict[str, Tuple[int, TradeSignal]] = {}
        for engine in self._inner:
            if engine is self:
                continue
            try:
                sig = engine.evaluate(snapshot)
            except Exception as exc:
                logger.debug("AlBrooks inner engine %s raised: %s", type(engine).__name__, exc)
                continue
            if sig is None:
                continue
            if sig.side not in ("long", "short"):
                continue
            cur = best_by_side.get(sig.side)
            if cur is None or sig.analysis_score > cur[0]:
                best_by_side[sig.side] = (sig.analysis_score, sig)

        if not best_by_side:
            return None

        # Pick the side that has a recent stop-out matching the inner signal's side.
        chosen: Optional[TradeSignal] = None
        for side, (_, sig) in best_by_side.items():
            if self._has_recent_stop_out(snapshot.symbol, side, now, window_seconds):
                chosen = sig
                break

        if chosen is None:
            return None

        # Grade C 가드: inner signal이 이미 Grade C(score < 60)이면 2차 진입도 차단.
        # +1 보너스가 Grade C → Grade B 승격 경로로 악용되는 것을 방지.
        if chosen.analysis_score < 60:
            return None

        # Re-derive uniform 1.5R / 3.0R targets from the inner signal's entry/SL.
        entry = chosen.entry_price
        sl = chosen.stop_loss
        if chosen.side == "long":
            risk = entry - sl
            if risk <= 0:
                return None
            # H-03: inner signal 원본 RR ≥ 1.5 재검증.
            # parent SL이 느슨하거나 TP1이 지나치게 보수적인 경우 2차 진입도 동일 위험 구조
            # 상속 → 최소 1.5R을 충족하는 셋업에서만 2차 진입 허용.
            original_rr = (chosen.take_profit_1 - entry) / risk
            if original_rr < 1.5:
                logger.debug(
                    "AlBrooks 2nd entry blocked: inner RR=%.2f < 1.5 (%s long)",
                    original_rr, chosen.symbol,
                )
                return None
            tp1 = entry + 1.5 * risk
            tp2 = entry + 3.0 * risk
        else:
            risk = sl - entry
            if risk <= 0:
                return None
            # H-03: 숏 방향 동일 검증
            original_rr = (entry - chosen.take_profit_1) / risk
            if original_rr < 1.5:
                logger.debug(
                    "AlBrooks 2nd entry blocked: inner RR=%.2f < 1.5 (%s short)",
                    original_rr, chosen.symbol,
                )
                return None
            tp1 = entry - 1.5 * risk
            tp2 = entry - 3.0 * risk

        reason = (
            f"AlBrooks 2nd-entry after recent {chosen.side} stop-out; "
            f"inner={chosen.reason}"
        )

        return TradeSignal(
            symbol=chosen.symbol,
            side=chosen.side,
            entry_price=entry,
            stop_loss=sl,
            take_profit_1=tp1,
            take_profit_2=tp2,
            reason=reason,
            # 2차 진입 보너스 +1 — inner engine과 동점이면 simulator의 stable sort에서
            # inner engine이 먼저 candidates에 들어가므로 AlBrooks가 절대 선택되지 않는다.
            # +1 보너스로 2차 진입 조건이 충족된 경우 AlBrooks 신호가 항상 선택되도록 보장.
            analysis_score=chosen.analysis_score + 1,
            analysis_verdict=chosen.analysis_verdict,
            analysis_reasons=chosen.analysis_reasons,
            trade_style=chosen.trade_style,
            engine_name="AlBrooks2ndEntry",
            entry_factors=(
                f"2차 진입: 최근 {chosen.side} SL 집행 후",
                f"내부엔진: {chosen.engine_name or '알 수 없음'}",
                f"R:R 1:1.5/1:3 정규화",
            ),
        )
