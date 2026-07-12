"""Crypto futures analysis helpers.

These modules adapt reusable analysis ideas from STOCKBOT_V2 while keeping this
project paper-only and exchange-independent.

trade/observe/analysis — 심볼 관측 primitive/파생(W5-S4) + 국면·바이어스층(W5-S5) 통합.
eager 재수출 6종은 구 engine/observe/analysis/__init__.py 이름 계약 승계
(`from ...analysis import X` 소비자 표면 보존).
"""

from trade.observe.analysis.confluence import CryptoAnalysisReport, analyze_snapshot
from trade.observe.analysis.events import EventRiskReport, score_crypto_event_risk
from trade.observe.analysis.market_bias import MarketBiasReport, evaluate_market_bias
from trade.observe.analysis.multi_timeframe import TimeframeReport, analyze_multi_timeframe
from trade.observe.analysis.orderbook import OrderbookReport, analyze_orderbook
from trade.observe.analysis.volatility import VolatilityReport, classify_volatility_regime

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
