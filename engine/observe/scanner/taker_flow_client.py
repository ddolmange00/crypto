"""engine/observe/scanner/taker_flow_client.py — A2 spot+perp taker 거래량 fetch (공개 무키).

선물(fapi)·현물(api.binance.com) klines 의 takerBuyBaseVolume(index 9)에서 봉별
(총거래량, taker매수량)을 추출 → 실 taker CVD 불균형 산출용(OHLCV proxy 아님).
SpotPerpCVD 엔진 전용. 캐시(TTL) + 싱글톤(매 스캔 재호출 방지). graceful None.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import urllib.error
import urllib.request
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_FAPI_BASE = "https://fapi.binance.com/fapi/v1/klines"
_SPOT_BASE = "https://api.binance.com/api/v3/klines"
_LOCK = threading.RLock()

Bar = Tuple[float, float]  # (total_vol, taker_buy_vol)


class TakerFlowClient:
    """선물·현물 taker 거래량 봉 fetch. 결과(성공/실패 None) TTL 캐싱."""

    def __init__(self, timeout: int = 8, cache_ttl_sec: int = 60) -> None:
        self._timeout = timeout
        self._ttl = cache_ttl_sec
        self._cache: Dict[str, Tuple[float, Optional[List[Bar]]]] = {}

    def _fetch(self, base: str, symbol: str, interval: str, limit: int,
               drop_forming: bool = True) -> Optional[List[Bar]]:
        # F-1 (2026-06-11): Binance klines returns the current in-progress (forming)
        # candle as the last row. Its partial taker volume both skews the current
        # divergence and (via the rolling z-baseline) repaints it across intra-bar
        # scans. Mirror IMP-250 (market_data forming-bar drop): over-fetch by one and
        # drop the last row so consumers see only CLOSED bars, consistent with
        # snapshot.candles_15m. Returns up to ``limit`` closed bars.
        fetch_n = int(limit) + 1 if drop_forming else int(limit)
        url = f"{base}?symbol={symbol}&interval={interval}&limit={fetch_n}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "crypto-bot/1.0"})
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                rows = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, OSError, json.JSONDecodeError, ValueError) as exc:
            logger.warning("[taker_flow] fetch failed %s %s: %s", base, symbol, exc)
            return None
        if not isinstance(rows, list):
            return None
        if drop_forming and rows:
            rows = rows[:-1]  # drop the forming (current) candle
        bars: List[Bar] = []
        for r in rows:
            try:
                # kline: [...,5=volume,...,9=takerBuyBaseVolume,...]
                total = float(r[5])
                taker_buy = float(r[9])
            except (IndexError, TypeError, ValueError):
                continue
            bars.append((total, taker_buy))
        return bars or None

    def _cached(self, base: str, symbol: str, interval: str, limit: int,
                drop_forming: bool = True) -> Optional[List[Bar]]:
        key = f"{base}:{symbol}:{interval}:{limit}:{int(drop_forming)}"
        with _LOCK:
            hit = self._cache.get(key)
            if hit is not None and time.monotonic() - hit[0] < self._ttl:
                return hit[1]
        val = self._fetch(base, symbol, interval, limit, drop_forming)
        with _LOCK:
            self._cache[key] = (time.monotonic(), val)  # negative caching(실패도 TTL)
        return val

    def get_perp_taker_bars(self, symbol: str, interval: str = "15m",
                            limit: int = 60, drop_forming: bool = True) -> Optional[List[Bar]]:
        """선물 (총vol, taker매수vol) **마감봉**. symbol=USDT-perp(BTCUSDT). drop_forming=False 시 forming 포함."""
        return self._cached(_FAPI_BASE, symbol, interval, limit, drop_forming)

    def get_spot_taker_bars(self, symbol: str, interval: str = "15m",
                            limit: int = 60, drop_forming: bool = True) -> Optional[List[Bar]]:
        """현물 (총vol, taker매수vol) **마감봉**. symbol=spot pair(BTCUSDT). drop_forming=False 시 forming 포함."""
        return self._cached(_SPOT_BASE, symbol, interval, limit, drop_forming)


_default_client: Optional[TakerFlowClient] = None


def get_default_taker_client() -> TakerFlowClient:
    global _default_client
    with _LOCK:
        if _default_client is None:
            _default_client = TakerFlowClient()
        return _default_client


__all__ = ["TakerFlowClient", "get_default_taker_client"]
