"""Crypto futures analysis helpers.

These modules adapt reusable analysis ideas from STOCKBOT_V2 while keeping this
project paper-only and exchange-independent.
"""

from engine.observe.analysis.confluence import CryptoAnalysisReport, analyze_snapshot
from engine.observe.analysis.events import EventRiskReport, score_crypto_event_risk
from engine.observe.analysis.market_bias import MarketBiasReport, evaluate_market_bias
from engine.observe.analysis.multi_timeframe import TimeframeReport, analyze_multi_timeframe
from engine.observe.analysis.orderbook import OrderbookReport, analyze_orderbook
from engine.observe.analysis.volatility import VolatilityReport, classify_volatility_regime

__all__ = [
    "CryptoAnalysisReport",
    "EventRiskReport",
    "MarketBiasReport",
    "OrderbookReport",
    "TimeframeReport",
    "VolatilityReport",
    "analyze_multi_timeframe",
    "analyze_orderbook",
    "analyze_snapshot",
    "classify_volatility_regime",
    "evaluate_market_bias",
    "score_crypto_event_risk",
]
