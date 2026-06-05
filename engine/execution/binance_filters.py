"""Binance USD-M Futures exchange filter layer.

Caches exchangeInfo per symbol and normalizes quantity/price
to satisfy stepSize, tickSize, minQty, minNotional constraints
before order submission.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import Dict, Optional, Tuple
from urllib.error import URLError
from urllib.request import Request, urlopen

from config.settings import BINANCE_VIRTUAL_BASE_URL

logger = logging.getLogger(__name__)

_CACHE_TTL = 3600          # exchangeInfo는 자주 안 바뀜, 1시간 TTL
_USER_AGENT = "crypto-project-binance-filters/0.1"
_FAPI_BASE = BINANCE_VIRTUAL_BASE_URL


class FilterError(ValueError):
    """주문이 exchange filter 기준을 통과하지 못할 때."""


class ExchangeFilters:
    """Binance exchangeInfo symbol 필터 캐시 + 정규화 유틸."""

    def __init__(self, base_url: str = _FAPI_BASE) -> None:
        self._base_url = base_url.rstrip("/")
        self._cache: Dict[str, dict] = {}          # symbol → filter dict
        self._cache_ts: float = 0.0
        self._lock = threading.Lock()

    # ── public API ─────────────────────────────────────────────────────────

    def normalize_quantity(self, symbol: str, quantity: float) -> float:
        """수량을 stepSize 기준 floor 처리 후 minQty/minNotional 검증."""
        f = self._get_filters(symbol)
        qty = _floor_to_step(quantity, f["step_size"])
        if qty < f["min_qty"]:
            raise FilterError(
                f"{symbol} quantity {qty:.8f} < minQty {f['min_qty']:.8f}"
            )
        return qty

    def normalize_price(self, symbol: str, price: float) -> float:
        """가격을 tickSize 기준으로 round."""
        f = self._get_filters(symbol)
        return _floor_to_step(price, f["tick_size"])

    def check_notional(self, symbol: str, quantity: float, price: float) -> None:
        """quantity * price가 minNotional 이상인지 확인."""
        f = self._get_filters(symbol)
        notional = quantity * price
        if notional < f["min_notional"]:
            raise FilterError(
                f"{symbol} notional {notional:.4f} < minNotional {f['min_notional']:.4f}"
            )

    def validate_and_normalize(
        self, symbol: str, quantity: float, price: float
    ) -> Tuple[float, float]:
        """수량·가격 정규화 + minNotional 검증을 한 번에 수행.

        Returns:
            (normalized_quantity, normalized_price)
        Raises:
            FilterError: filter 기준 미충족
        """
        norm_qty = self.normalize_quantity(symbol, quantity)
        norm_price = self.normalize_price(symbol, price)
        self.check_notional(symbol, norm_qty, norm_price)
        return norm_qty, norm_price

    # ── internal ────────────────────────────────────────────────────────────

    def _get_filters(self, symbol: str) -> dict:
        with self._lock:
            if time.time() - self._cache_ts > _CACHE_TTL or not self._cache:
                self._refresh()
        result = self._cache.get(symbol.upper())
        if result is None:
            raise FilterError(f"{symbol} not found in exchangeInfo cache")
        return result

    def _refresh(self) -> None:
        url = f"{self._base_url}/fapi/v1/exchangeInfo"
        req = Request(url, headers={"User-Agent": _USER_AGENT})
        try:
            with urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read())
        except (URLError, OSError) as exc:
            logger.warning("ExchangeFilters refresh failed: %s", exc)
            return

        new_cache: Dict[str, dict] = {}
        for sym_info in data.get("symbols", []):
            symbol = sym_info.get("symbol", "")
            filters = {f["filterType"]: f for f in sym_info.get("filters", [])}

            lot = filters.get("LOT_SIZE") or filters.get("MARKET_LOT_SIZE") or {}
            price_f = filters.get("PRICE_FILTER") or {}
            notional_f = filters.get("MIN_NOTIONAL") or {}

            new_cache[symbol] = {
                "step_size": float(lot.get("stepSize", "0.001")),
                "min_qty": float(lot.get("minQty", "0.001")),
                "tick_size": float(price_f.get("tickSize", "0.1")),
                "min_notional": float(notional_f.get("notional", "5.0")),
            }

        self._cache = new_cache
        self._cache_ts = time.time()
        logger.info("ExchangeFilters refreshed: %d symbols", len(new_cache))


# ── 모듈 레벨 싱글톤 (testnet/mainnet 둘 다 지원) ─────────────────────────────

_default_filters: Optional[ExchangeFilters] = None
_filters_lock = threading.Lock()


def get_exchange_filters(base_url: str = _FAPI_BASE) -> ExchangeFilters:
    """프로세스 내 싱글톤 ExchangeFilters 반환."""
    global _default_filters
    with _filters_lock:
        if _default_filters is None:
            _default_filters = ExchangeFilters(base_url=base_url)
    return _default_filters


# ── 유틸 함수 ──────────────────────────────────────────────────────────────────

def _floor_to_step(value: float, step: float) -> float:
    """step 단위로 내림."""
    if step <= 0:
        return value
    precision = max(0, -_exponent(step))
    floored = int(value / step) * step
    return round(floored, precision)


def _exponent(step: float) -> int:
    """0.001 → -3, 1.0 → 0, 10.0 → 1."""
    s = f"{step:.10f}".rstrip("0")
    if "." in s:
        return -(len(s) - s.index(".") - 1)
    return 0
