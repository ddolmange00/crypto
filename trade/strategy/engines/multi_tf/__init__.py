"""Multi-timeframe scalp / day signal engines (1m / 3m / 5m / 15m).

This package houses four lower-TF signal engines designed to be combined
through :mod:`engine.decide.signal.multi_tf_confluence` for a multi-timeframe
boost system.

Important — bar-series consumption policy
-----------------------------------------
As of IMP-060 (2026-05-23) the live market-data layer
(``LiveMarketDataClient``) populates native ``candles_1m / 3m / 5m`` in
addition to ``candles_15m / 1h / 4h / 1d``, gated by
``CRYPTO_LOW_TF_CANDLES_ENABLED`` (default on).

Each engine's ``_select_candles()`` prefers the native low-TF series
and falls back to ``candles_15m`` when the low-TF slot is empty — this
keeps ``StaticMarketDataClient`` and the backtest ``simulator`` (which
only fill the primary 15m slot) functional without changes.
"""

from trade.strategy.engines.multi_tf.scalp_1m_signal import Scalp1mSignalEngine
from trade.strategy.engines.multi_tf.scalp_3m_signal import Scalp3mSignalEngine
from trade.strategy.engines.multi_tf.day_5m_signal import Day5mSignalEngine
from trade.strategy.engines.multi_tf.day_15m_signal import Day15mSignalEngine

__all__ = [
    "Scalp1mSignalEngine",
    "Scalp3mSignalEngine",
    "Day5mSignalEngine",
    "Day15mSignalEngine",
]
