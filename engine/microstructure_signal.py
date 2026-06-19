"""Binance futures microstructure signal aggregator (Tier 1, scalping-first).

Wraps the existing :class:`engine.observe.scanner.binance_live_client.BinanceLiveClient`
public REST endpoints (key-less) to expose four normalized micro-features used
as the primary alpha input on the 5-minute cycle:

* ``fetch_funding_rate``   — funding "cliff" detector (|rate| >= threshold).
* ``fetch_open_interest``  — current OI + 5m / 1h delta %.
* ``fetch_long_short_ratio``— top-trader vs global LSR divergence.
* ``fetch_liquidations``   — heuristic liquidation-cascade detector
  (Binance public endpoints no longer expose forceOrders without an API key,
  so we estimate cascades from OI drop + wick + volume spike on 5m candles).

Each helper returns a plain ``dict`` with raw values and a normalized
``signal_side`` field (``"long"`` / ``"short"`` / ``"neutral"``) plus a
``strength`` float in ``[0.0, 1.0]``. All helpers degrade gracefully
(``signal_side="neutral"`` / ``strength=0.0``) when the upstream client
returns ``None``.

The aggregator caches per-symbol results for 5 minutes (300 s) which matches
the scanner cadence and respects Binance's 1200 req/min rate limit.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

from engine.observe.scanner.binance_live_client import BinanceLiveClient
from engine.observe.scanner.market_data import Candle


# Thresholds — tuned for crypto futures scalping defaults.
_FUNDING_CLIFF_THRESHOLD = 0.0001   # 0.01% per 8h — short-term cliff
_FUNDING_EXTREME_THRESHOLD = 0.0003  # 0.03% per 8h — extreme crowding
_OI_DELTA_SIGNIFICANT_PCT = 1.0      # ±1% over 5m
_OI_DELTA_STRONG_PCT = 3.0           # ±3% over 5m
_LSR_BULL_THRESHOLD = 1.15           # >1.15 = long-skewed
_LSR_BEAR_THRESHOLD = 0.85           # <0.85 = short-skewed
_LIQ_WICK_RATIO_MIN = 0.6            # wick / range >= 60%
_LIQ_OI_DROP_PCT = -2.0              # OI drop >= 2% in the same window
_LIQ_VOL_SPIKE_MULT = 2.0            # volume vs prior mean >= 2x

# Order Book Imbalance (OBI) — top-N level bid/ask quantity skew.
_OBI_DEPTH_DEFAULT = 10              # top-N levels per side
_OBI_THRESHOLD = 0.3                 # |OBI| >= 0.3 activates signal_side
_OBI_STRENGTH_CAP = 0.5              # |OBI| >= 0.5 saturates strength to 1.0

# Trade Flow Imbalance (TFI) — taker buy vs sell volume over recent trades.
_TFI_TRADE_LIMIT = 100               # most-recent N public trades
_TFI_THRESHOLD = 0.2                 # |TFI| >= 0.2 activates signal_side
_TFI_STRENGTH_CAP = 0.5              # |TFI| >= 0.5 saturates strength to 1.0

_DEFAULT_CACHE_TTL = 300  # 5 minutes


def _neutral(extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    payload: Dict[str, Any] = {"signal_side": "neutral", "strength": 0.0}
    if extra:
        payload.update(extra)
    return payload


@dataclass
class _CacheEntry:
    timestamp: float
    value: Dict[str, Any]


class MicrostructureSignal:
    """Aggregates Binance public microstructure data into normalized signals.

    Parameters
    ----------
    client:
        Optional pre-configured :class:`BinanceLiveClient`. If ``None`` a fresh
        client with a 60-second internal cache is created.
    cache_ttl_seconds:
        TTL for the aggregator-level cache. Defaults to 300 seconds (5 min)
        so multiple signal engines on the same cycle share one fetch.
    """

    def __init__(
        self,
        client: Optional[BinanceLiveClient] = None,
        cache_ttl_seconds: int = _DEFAULT_CACHE_TTL,
    ) -> None:
        self._client = client or BinanceLiveClient()
        self._cache_ttl = cache_ttl_seconds
        self._cache: Dict[str, _CacheEntry] = {}

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def fetch_funding_rate(self, symbol: str) -> Dict[str, Any]:
        """Detect funding "cliff" — high |rate| signals crowded positioning.

        Returns
        -------
        dict with keys:
            ``rate``        — last funding rate (float, can be negative)
            ``signal_side`` — "short" if rate is high positive (longs pay,
                              crowded longs → reversion short); "long" if
                              rate is deeply negative; "neutral" otherwise.
            ``strength``    — 0.0 .. 1.0
            ``is_cliff``    — True if abs(rate) >= cliff threshold
            ``is_extreme``  — True if abs(rate) >= extreme threshold
        """
        cached = self._get_cache(f"funding:{symbol}")
        if cached is not None:
            return cached

        rate = self._client.get_funding_rate(symbol)
        if rate is None:
            return _neutral({"rate": None, "is_cliff": False, "is_extreme": False})

        abs_rate = abs(rate)
        is_cliff = abs_rate >= _FUNDING_CLIFF_THRESHOLD
        is_extreme = abs_rate >= _FUNDING_EXTREME_THRESHOLD

        if not is_cliff:
            signal_side = "neutral"
            strength = 0.0
        else:
            # Crowded longs (positive funding) → mean-reversion short signal.
            signal_side = "short" if rate > 0 else "long"
            # Normalize: 0.0 at cliff threshold, 1.0 at >= extreme.
            denom = _FUNDING_EXTREME_THRESHOLD - _FUNDING_CLIFF_THRESHOLD
            if denom <= 0:
                strength = 1.0 if is_extreme else 0.0
            else:
                strength = min(1.0, max(0.0, (abs_rate - _FUNDING_CLIFF_THRESHOLD) / denom))

        result: Dict[str, Any] = {
            "rate": float(rate),
            "signal_side": signal_side,
            "strength": round(strength, 3),
            "is_cliff": is_cliff,
            "is_extreme": is_extreme,
        }
        self._set_cache(f"funding:{symbol}", result)
        return result

    def fetch_open_interest(
        self, symbol: str, period: str = "5m"
    ) -> Dict[str, Any]:
        """Current OI plus % change over the specified period.

        ``signal_side`` interprets OI direction with the standard convention:
        rising OI + we treat as continuation-favoring (neutral on its own —
        the *direction* must come from price action which is not consumed
        here). What this signal flags is **abnormal magnitude** so the
        caller can boost confidence when |delta| is large.
        """
        cached = self._get_cache(f"oi:{symbol}:{period}")
        if cached is not None:
            return cached

        oi = self._client.get_open_interest(symbol)
        delta_5m = self._client.get_open_interest_change_pct(symbol, period="5m")
        delta_1h = self._client.get_open_interest_change_pct(symbol, period="1h")

        primary_delta = delta_5m if period == "5m" else (delta_1h if period == "1h" else delta_5m)

        if primary_delta is None:
            result = _neutral({"open_interest": oi, "delta_5m_pct": delta_5m, "delta_1h_pct": delta_1h})
        else:
            abs_delta = abs(primary_delta)
            if abs_delta < _OI_DELTA_SIGNIFICANT_PCT:
                signal_side = "neutral"
                strength = 0.0
            else:
                denom = _OI_DELTA_STRONG_PCT - _OI_DELTA_SIGNIFICANT_PCT
                if denom <= 0:
                    strength = 1.0
                else:
                    strength = min(1.0, max(0.0, (abs_delta - _OI_DELTA_SIGNIFICANT_PCT) / denom))
                # OI surge is direction-agnostic; we expose magnitude only.
                signal_side = "neutral"

            result = {
                "open_interest": oi,
                "delta_5m_pct": delta_5m,
                "delta_1h_pct": delta_1h,
                "primary_delta_pct": primary_delta,
                "signal_side": signal_side,
                "strength": round(strength, 3),
                "is_surge": abs(primary_delta) >= _OI_DELTA_STRONG_PCT,
            }
        self._set_cache(f"oi:{symbol}:{period}", result)
        return result

    def fetch_long_short_ratio(
        self, symbol: str, period: str = "5m"
    ) -> Dict[str, Any]:
        """Top-trader/global long-short account ratio.

        Convention: extreme positioning is contrarian — a heavily long-skewed
        crowd (ratio > 1.15) flags downside risk (``signal_side="short"``)
        and vice versa. ``period`` is accepted for API symmetry; the upstream
        client uses ``5m`` window data.
        """
        _ = period  # client currently hard-codes 5m; accepted for symmetry.
        cached = self._get_cache(f"lsr:{symbol}")
        if cached is not None:
            return cached

        ratio = self._client.get_long_short_ratio(symbol)
        if ratio is None or ratio <= 0:
            return _neutral({"ratio": ratio})

        if ratio >= _LSR_BULL_THRESHOLD:
            # Crowded long → contrarian short
            signal_side = "short"
            excess = ratio - _LSR_BULL_THRESHOLD
            strength = min(1.0, excess / 0.30)  # saturates at ratio 1.45
        elif ratio <= _LSR_BEAR_THRESHOLD:
            signal_side = "long"
            excess = _LSR_BEAR_THRESHOLD - ratio
            strength = min(1.0, excess / 0.30)  # saturates at ratio 0.55
        else:
            signal_side = "neutral"
            strength = 0.0

        result: Dict[str, Any] = {
            "ratio": float(ratio),
            "signal_side": signal_side,
            "strength": round(strength, 3),
        }
        self._set_cache(f"lsr:{symbol}", result)
        return result

    def fetch_liquidations(
        self, symbol: str, period: str = "5m"
    ) -> Dict[str, Any]:
        """Heuristic liquidation-cascade detector for the latest 5m candle.

        Binance no longer exposes ``/fapi/v1/allForceOrders`` publicly without
        an API key, so we infer cascades from a confluence of three public
        signals on the most-recent candle:

        1. A directional wick larger than 60% of the candle range.
        2. An OI drop of at least 2% over the same 5m window
           (forced exit destroys notional).
        3. Volume at least 2x the trailing 10-candle mean (panic flow).

        When all three trigger, ``signal_side`` is opposite the wick direction:
        a long lower-wick (longs liquidated) → mean-reversion ``"long"`` setup;
        an upper-wick (shorts liquidated) → ``"short"`` setup.
        """
        _ = period  # 5m candle context fixed for scalping.
        cached = self._get_cache(f"liq:{symbol}")
        if cached is not None:
            return cached

        candles = self._client.get_candles(symbol, "5m", limit=12)
        if not candles or len(candles) < 11:
            return _neutral({"detected": False, "reason": "insufficient_candles"})

        last: Candle = candles[-1]
        prior = candles[-11:-1]
        if not prior:
            return _neutral({"detected": False, "reason": "no_prior_window"})

        prior_vol_mean = sum(c.volume for c in prior) / len(prior)
        candle_range = last.high - last.low
        if candle_range <= 0:
            return _neutral({"detected": False, "reason": "zero_range"})

        body_top = max(last.open, last.close)
        body_bottom = min(last.open, last.close)
        upper_wick = last.high - body_top
        lower_wick = body_bottom - last.low
        upper_ratio = upper_wick / candle_range
        lower_ratio = lower_wick / candle_range

        oi_delta_5m = self._client.get_open_interest_change_pct(symbol, period="5m")

        vol_spike = (
            prior_vol_mean > 0
            and last.volume >= prior_vol_mean * _LIQ_VOL_SPIKE_MULT
        )
        oi_dropped = oi_delta_5m is not None and oi_delta_5m <= _LIQ_OI_DROP_PCT

        side = "neutral"
        wick_side = ""
        if lower_ratio >= _LIQ_WICK_RATIO_MIN and lower_ratio > upper_ratio:
            wick_side = "lower"
            cascade_dir = "long_liquidation"  # longs got wiped
            side = "long"                     # reversion long
        elif upper_ratio >= _LIQ_WICK_RATIO_MIN and upper_ratio > lower_ratio:
            wick_side = "upper"
            cascade_dir = "short_liquidation"  # shorts got wiped
            side = "short"                     # reversion short
        else:
            cascade_dir = ""

        detected = bool(wick_side and vol_spike and oi_dropped)
        if not detected:
            side = "neutral"
            strength = 0.0
        else:
            # Strength blends wick depth + OI drop magnitude.
            wick_score = max(upper_ratio, lower_ratio)
            oi_score = min(1.0, abs(oi_delta_5m) / 5.0) if oi_delta_5m else 0.0
            strength = round(min(1.0, 0.5 * wick_score + 0.5 * oi_score), 3)

        result: Dict[str, Any] = {
            "detected": detected,
            "cascade_direction": cascade_dir,
            "wick_side": wick_side,
            "upper_wick_ratio": round(upper_ratio, 3),
            "lower_wick_ratio": round(lower_ratio, 3),
            "volume_spike": vol_spike,
            "oi_drop_pct": oi_delta_5m,
            "signal_side": side,
            "strength": strength,
        }
        self._set_cache(f"liq:{symbol}", result)
        return result

    def fetch_orderbook_imbalance(
        self, symbol: str, depth_level: int = _OBI_DEPTH_DEFAULT
    ) -> Dict[str, Any]:
        """Order Book Imbalance over the top-N levels per side.

        ``OBI = (Σ bid_qty - Σ ask_qty) / (Σ bid_qty + Σ ask_qty)`` over the
        top ``depth_level`` levels (default 10). Positive → bid-heavy book
        (``signal_side="long"``); negative → ask-heavy (``signal_side="short"``).

        Returns dict with keys ``value`` (raw OBI in [-1, 1]), ``signal_side``,
        ``strength`` (0..1, saturates at |OBI| >= ``_OBI_STRENGTH_CAP``),
        plus ``bid_qty`` / ``ask_qty`` / ``depth_level`` for audit.

        Single-source false-positive risk acknowledged: OBI is fragile to
        spoofing — pair with TFI confluence in the caller (see confluence
        ``_score_microstructure``).
        """
        if not isinstance(depth_level, int) or depth_level <= 0:
            depth_level = _OBI_DEPTH_DEFAULT
        cache_key = f"obi:{symbol}:{depth_level}"
        cached = self._get_cache(cache_key)
        if cached is not None:
            return cached

        get_book = getattr(self._client, "get_orderbook", None)
        if not callable(get_book):
            return _neutral({"value": None, "depth_level": depth_level})
        book = get_book(symbol, limit=depth_level)
        if not book:
            return _neutral({"value": None, "depth_level": depth_level})

        bid_vols = book.get("bid_volumes") or []
        ask_vols = book.get("ask_volumes") or []
        try:
            bid_qty = sum(float(v) for v in bid_vols[:depth_level])
            ask_qty = sum(float(v) for v in ask_vols[:depth_level])
        except (TypeError, ValueError):
            return _neutral({"value": None, "depth_level": depth_level})

        total = bid_qty + ask_qty
        if total <= 0:
            return _neutral({"value": 0.0, "depth_level": depth_level,
                             "bid_qty": bid_qty, "ask_qty": ask_qty})

        obi = (bid_qty - ask_qty) / total
        abs_obi = abs(obi)
        if abs_obi < _OBI_THRESHOLD:
            signal_side = "neutral"
            strength = 0.0
        else:
            signal_side = "long" if obi > 0 else "short"
            strength = round(min(1.0, abs_obi / _OBI_STRENGTH_CAP), 3)

        result: Dict[str, Any] = {
            "value": round(obi, 4),
            "signal_side": signal_side,
            "strength": strength,
            "bid_qty": round(bid_qty, 4),
            "ask_qty": round(ask_qty, 4),
            "depth_level": depth_level,
        }
        self._set_cache(cache_key, result)
        return result

    def fetch_trade_flow_imbalance(
        self, symbol: str, window_min: int = 5
    ) -> Dict[str, Any]:
        """Trade Flow Imbalance — taker buy vs sell volume over recent trades.

        Pulls the most recent ``_TFI_TRADE_LIMIT`` (100) public futures trades
        via the key-less ``/fapi/v1/trades`` endpoint and filters them to the
        trailing ``window_min`` minutes. Each trade's ``isBuyerMaker == False``
        means the taker was the buyer (aggressive buy); ``True`` means the
        taker sold into the bid.

        ``TFI = (taker_buy_vol - taker_sell_vol) / (taker_buy_vol + taker_sell_vol)``
        Positive → aggressive-buyer dominance (``signal_side="long"``).

        Returns dict with ``value``, ``signal_side``, ``strength``,
        ``taker_buy_vol`` / ``taker_sell_vol`` / ``trade_count`` / ``window_min``.
        """
        if not isinstance(window_min, int) or window_min <= 0:
            window_min = 5
        cache_key = f"tfi:{symbol}:{window_min}"
        cached = self._get_cache(cache_key)
        if cached is not None:
            return cached

        get_trades = getattr(self._client, "get_recent_trades", None)
        if not callable(get_trades):
            return _neutral({"value": None, "trade_count": 0,
                             "window_min": window_min})
        trades = get_trades(symbol, limit=_TFI_TRADE_LIMIT)
        if trades is None:
            return _neutral({"value": None, "trade_count": 0,
                             "window_min": window_min})
        if not trades:
            return _neutral({"value": 0.0, "trade_count": 0,
                             "window_min": window_min})

        # Filter to trailing window. Trade timestamps are ms since epoch.
        # Use the latest trade's timestamp as the anchor so unit tests with
        # fixed/historical timestamps still work (avoids clock skew).
        latest_ms = max(int(t.get("time", 0) or 0) for t in trades)
        window_ms = window_min * 60 * 1000
        cutoff_ms = latest_ms - window_ms if latest_ms > 0 else 0

        taker_buy = 0.0
        taker_sell = 0.0
        kept = 0
        for t in trades:
            try:
                ts = int(t.get("time", 0) or 0)
                if ts < cutoff_ms:
                    continue
                qty = float(t.get("qty", 0.0) or 0.0)
                if qty <= 0:
                    continue
                # isBuyerMaker=False → taker bought (aggressive buy)
                if not t.get("is_buyer_maker", False):
                    taker_buy += qty
                else:
                    taker_sell += qty
                kept += 1
            except (TypeError, ValueError):
                continue

        total = taker_buy + taker_sell
        if total <= 0:
            return _neutral({
                "value": 0.0,
                "taker_buy_vol": taker_buy,
                "taker_sell_vol": taker_sell,
                "trade_count": kept,
                "window_min": window_min,
            })

        tfi = (taker_buy - taker_sell) / total
        abs_tfi = abs(tfi)
        if abs_tfi < _TFI_THRESHOLD:
            signal_side = "neutral"
            strength = 0.0
        else:
            signal_side = "long" if tfi > 0 else "short"
            strength = round(min(1.0, abs_tfi / _TFI_STRENGTH_CAP), 3)

        result: Dict[str, Any] = {
            "value": round(tfi, 4),
            "signal_side": signal_side,
            "strength": strength,
            "taker_buy_vol": round(taker_buy, 4),
            "taker_sell_vol": round(taker_sell, 4),
            "trade_count": kept,
            "window_min": window_min,
        }
        self._set_cache(cache_key, result)
        return result

    def fetch_all(self, symbol: str) -> Dict[str, Any]:
        """Convenience helper returning all six signals in one dict.

        Aggregated ``net_side`` is the dominant side across the six signals
        weighted by their individual ``strength``; ties resolve to ``neutral``.

        OBI + TFI confluence (same ``signal_side``) double-counts their
        combined strength so the caller sees the academic boost; this matches
        the policy applied inside ``_score_microstructure``.
        """
        funding = self.fetch_funding_rate(symbol)
        oi = self.fetch_open_interest(symbol)
        lsr = self.fetch_long_short_ratio(symbol)
        liq = self.fetch_liquidations(symbol)
        obi = self.fetch_orderbook_imbalance(symbol)
        tfi = self.fetch_trade_flow_imbalance(symbol)

        long_score = 0.0
        short_score = 0.0
        for signal in (funding, oi, lsr, liq, obi, tfi):
            side = signal.get("signal_side", "neutral")
            strength = float(signal.get("strength", 0.0) or 0.0)
            if side == "long":
                long_score += strength
            elif side == "short":
                short_score += strength

        # Academic OBI+TFI confluence boost — doubles the *additional* OBI/TFI
        # contribution when both agree on a non-neutral side (reduces OBI
        # single-source false-positive risk).
        obi_side = obi.get("signal_side", "neutral")
        tfi_side = tfi.get("signal_side", "neutral")
        if obi_side == tfi_side and obi_side in ("long", "short"):
            extra = float(obi.get("strength", 0.0) or 0.0) + \
                    float(tfi.get("strength", 0.0) or 0.0)
            if obi_side == "long":
                long_score += extra
            else:
                short_score += extra

        if long_score > short_score and long_score > 0:
            net_side = "long"
            net_strength = round(min(1.0, long_score - short_score), 3)
        elif short_score > long_score and short_score > 0:
            net_side = "short"
            net_strength = round(min(1.0, short_score - long_score), 3)
        else:
            net_side = "neutral"
            net_strength = 0.0

        return {
            "symbol": symbol,
            "funding": funding,
            "open_interest": oi,
            "long_short_ratio": lsr,
            "liquidations": liq,
            "obi": obi,
            "tfi": tfi,
            "net_side": net_side,
            "net_strength": net_strength,
        }

    # ------------------------------------------------------------------
    # Cache plumbing
    # ------------------------------------------------------------------

    def _get_cache(self, key: str) -> Optional[Dict[str, Any]]:
        entry = self._cache.get(key)
        if entry is None:
            return None
        if time.monotonic() - entry.timestamp > self._cache_ttl:
            del self._cache[key]
            return None
        return entry.value

    def _set_cache(self, key: str, value: Dict[str, Any]) -> None:
        self._cache[key] = _CacheEntry(timestamp=time.monotonic(), value=value)


__all__ = ("MicrostructureSignal",)
