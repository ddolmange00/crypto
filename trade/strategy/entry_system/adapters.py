from __future__ import annotations

import logging
from typing import Any, Optional

from trade.strategy.entry_system.types import MarketContext, SignalFunction, SignalResult
from trade.strategy.engines.base import engine_logical_name
from trade.strategy.registry import EngineRegistry

_LOGGER = logging.getLogger(__name__)


def _score_confidence(score: Any) -> float:
    try:
        value = float(score)
    except (TypeError, ValueError):
        value = 0.0
    return max(0.0, min(1.0, value / 100.0))


def _as_float(value: Any) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def trade_signal_to_signal_result(signal: Any) -> SignalResult:
    """Adapt the current TradeSignal shape to the entry facade signal contract."""
    name = str(getattr(signal, "engine_name", "") or getattr(signal, "source_engine", "") or "")
    if not name:
        name = type(signal).__name__
    score = float(getattr(signal, "analysis_score", 0.0) or 0.0)
    reasons = getattr(signal, "analysis_reasons", ()) or ()
    if not reasons:
        reason = str(getattr(signal, "reason", "") or "")
        reasons = (reason,) if reason else ()
    else:
        reasons = tuple(str(item) for item in reasons)
    return SignalResult(
        name=name,
        symbol=str(getattr(signal, "symbol", "") or "").upper(),
        side=str(getattr(signal, "side", "") or "").lower(),
        score=score,
        confidence=_score_confidence(score),
        trigger_price=float(getattr(signal, "entry_price", 0.0) or 0.0),
        stop_loss=_as_float(getattr(signal, "stop_loss", None)),
        take_profit_1=_as_float(getattr(signal, "take_profit_1", None)),
        take_profit_2=_as_float(getattr(signal, "take_profit_2", None)),
        reasons=reasons,
        source_signal=signal,
        metadata={
            "trade_style": getattr(signal, "trade_style", ""),
            "analysis_verdict": getattr(signal, "analysis_verdict", ""),
        },
    )


def signal_engine_to_function(engine: Any) -> SignalFunction:
    """Wrap an existing evaluate(snapshot) engine as a MarketContext signal function."""
    name = engine_logical_name(engine)

    def _evaluate(context: MarketContext) -> Optional[SignalResult]:
        # F-1: per-engine 예외 격리. 한 엔진 evaluate 예외가 그 심볼 후보 전체를
        # 전멸(fail-closed)시키지 않도록 safe_evaluate 로 감싼다 — 예외 엔진만 None
        # (fail-soft) + warning 로그, 나머지 후보는 생존(북극성 정합).
        raw = EngineRegistry.safe_evaluate(engine, context.snapshot, logger=_LOGGER)
        if raw is None:
            return None
        if isinstance(raw, SignalResult):
            return raw
        result = trade_signal_to_signal_result(raw)
        if result.name:
            return result
        return SignalResult(
            name=name,
            symbol=result.symbol,
            side=result.side,
            score=result.score,
            confidence=result.confidence,
            trigger_price=result.trigger_price,
            stop_loss=result.stop_loss,
            take_profit_1=result.take_profit_1,
            take_profit_2=result.take_profit_2,
            reasons=result.reasons,
            source_signal=result.source_signal,
            metadata=result.metadata,
        )

    return _evaluate
