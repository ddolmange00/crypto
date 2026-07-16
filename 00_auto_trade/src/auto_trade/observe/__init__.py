"""Timestamped market facts and data-health contracts."""

from auto_trade.observe.builder import build_symbol_snapshot
from auto_trade.observe.health import DataHealth, DataHealthState, FieldRequirement, assess_fields
from auto_trade.observe.models import (
    BookLevel,
    CandleBar,
    MarketConditionSet,
    MarketOverlay,
    MarketRegime,
    OrderBookSnapshot,
    SymbolSnapshot,
    Timeframe,
)
from auto_trade.observe.quality import FieldMeta, FieldQuality, FreshnessPolicy, Observed, assess_quality
from auto_trade.observe.orderbook import (
    BookSyncState,
    DepthEvent,
    DepthLevelUpdate,
    DepthSnapshot,
    LocalOrderBook,
    SequenceGapError,
)

__all__ = [
    "BookLevel",
    "BookSyncState",
    "CandleBar",
    "DataHealth",
    "DataHealthState",
    "DepthEvent",
    "DepthLevelUpdate",
    "DepthSnapshot",
    "FieldMeta",
    "FieldQuality",
    "FieldRequirement",
    "FreshnessPolicy",
    "MarketConditionSet",
    "MarketOverlay",
    "MarketRegime",
    "LocalOrderBook",
    "Observed",
    "OrderBookSnapshot",
    "SymbolSnapshot",
    "SequenceGapError",
    "Timeframe",
    "assess_fields",
    "assess_quality",
    "build_symbol_snapshot",
]
