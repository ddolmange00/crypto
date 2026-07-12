"""Cross-Exchange Premium 모니터 (Ref: #99).

Binance vs Coinbase vs Upbit (KRW) 가격 비교.
- Binance USDT spot
- Coinbase USD spot
- Upbit KRW spot → USD 환산 (USD/KRW 환율)

해석:
- Coinbase premium > Binance: 미국 매수 우세 (글로벌 강세)
- Coinbase premium < Binance: 미국 매도 우세 (조정)
- Upbit (김프) > +5%: 한국 과열 (반전 후보)
- Upbit (김프) < 0%: 역프 → 한국 패닉 → 글로벌 반등 후보

운영 적용: daily_bias에 가산 (백테스트 영향 X).
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable, Optional

logger = logging.getLogger(__name__)


_COINBASE_URL = "https://api.exchange.coinbase.com/products/{pid}/ticker"
_BINANCE_SPOT_URL = "https://api.binance.com/api/v3/ticker/price?symbol={sym}"
_UPBIT_URL = "https://api.upbit.com/v1/ticker?markets={mkt}"
_USDKRW_URL = "https://api.exchangerate-api.com/v4/latest/USD"   # 환율
_USER_AGENT = "crypto-project-cross-exchange/1.0"
_TIMEOUT = 5


@dataclass(frozen=True)
class CrossExchangeReport:
    binance_usd: float
    coinbase_usd: Optional[float]
    upbit_krw: Optional[float]
    usdkrw_rate: Optional[float]
    upbit_usd: Optional[float]              # KRW → USD 환산
    coinbase_premium_pct: Optional[float]   # coinbase vs binance
    kimchi_premium_pct: Optional[float]     # upbit vs binance
    state: str                              # "normal" / "kimchi_overheated" / "reverse_kimchi" 등
    long_bonus: int
    short_bonus: int


def _fetch_coinbase(symbol: str = "BTC-USD") -> Optional[float]:
    url = _COINBASE_URL.format(pid=symbol)
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            data = json.loads(resp.read().decode())
        return float(data.get("price", 0)) or None
    except (urllib.error.URLError, OSError, json.JSONDecodeError, KeyError) as exc:
        logger.warning("coinbase fetch failed: %s", exc)
        return None


def _fetch_binance_spot(symbol: str = "BTCUSDT") -> Optional[float]:
    url = _BINANCE_SPOT_URL.format(sym=symbol)
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            data = json.loads(resp.read().decode())
        return float(data.get("price", 0)) or None
    except (urllib.error.URLError, OSError, json.JSONDecodeError, KeyError) as exc:
        logger.warning("binance spot fetch failed: %s", exc)
        return None


def _fetch_upbit(market: str = "KRW-BTC") -> Optional[float]:
    url = _UPBIT_URL.format(mkt=market)
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            data = json.loads(resp.read().decode())
        if isinstance(data, list) and data:
            return float(data[0].get("trade_price", 0)) or None
    except (urllib.error.URLError, OSError, json.JSONDecodeError, KeyError) as exc:
        logger.warning("upbit fetch failed: %s", exc)
    return None


def _fetch_usdkrw() -> Optional[float]:
    req = urllib.request.Request(_USDKRW_URL, headers={"User-Agent": _USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            data = json.loads(resp.read().decode())
        rate = float(data.get("rates", {}).get("KRW", 0))
        return rate or None
    except (urllib.error.URLError, OSError, json.JSONDecodeError, KeyError) as exc:
        logger.warning("usdkrw fetch failed: %s", exc)
        return None


def classify_cross_premium(
    coinbase_premium_pct: Optional[float],
    kimchi_premium_pct: Optional[float],
) -> tuple:
    """premium → (state, long_bonus, short_bonus)."""
    long_b = 0
    short_b = 0
    parts = []
    # 김프 (가장 중요)
    if kimchi_premium_pct is not None:
        if kimchi_premium_pct >= 5.0:
            parts.append("kimchi_overheated")
            short_b += 5
            long_b -= 5
        elif kimchi_premium_pct >= 3.0:
            parts.append("kimchi_warm")
            short_b += 2
        elif kimchi_premium_pct <= -1.0:
            parts.append("reverse_kimchi")
            long_b += 5
            short_b -= 5
    # Coinbase premium
    if coinbase_premium_pct is not None:
        if coinbase_premium_pct >= 0.5:
            parts.append("coinbase_premium")
            long_b += 2
        elif coinbase_premium_pct <= -0.5:
            parts.append("coinbase_discount")
            short_b += 2
    state = "+".join(parts) if parts else "normal"
    return state, long_b, short_b


def compute_cross_exchange(
    coinbase_fetcher: Callable[[], Optional[float]] = _fetch_coinbase,
    binance_fetcher: Callable[[], Optional[float]] = _fetch_binance_spot,
    upbit_fetcher: Callable[[], Optional[float]] = _fetch_upbit,
    usdkrw_fetcher: Callable[[], Optional[float]] = _fetch_usdkrw,
) -> Optional[CrossExchangeReport]:
    """BTC 기준 다거래소 가격 비교."""
    binance = binance_fetcher()
    if binance is None:
        return None
    coinbase = coinbase_fetcher()
    upbit_krw = upbit_fetcher()
    usdkrw = usdkrw_fetcher()

    upbit_usd: Optional[float] = None
    if upbit_krw is not None and usdkrw is not None and usdkrw > 0:
        upbit_usd = upbit_krw / usdkrw

    coinbase_premium_pct: Optional[float] = None
    if coinbase is not None:
        coinbase_premium_pct = (coinbase - binance) / binance * 100.0

    kimchi_premium_pct: Optional[float] = None
    if upbit_usd is not None:
        kimchi_premium_pct = (upbit_usd - binance) / binance * 100.0

    state, long_b, short_b = classify_cross_premium(
        coinbase_premium_pct, kimchi_premium_pct
    )
    return CrossExchangeReport(
        binance_usd=binance,
        coinbase_usd=coinbase,
        upbit_krw=upbit_krw,
        usdkrw_rate=usdkrw,
        upbit_usd=upbit_usd,
        coinbase_premium_pct=coinbase_premium_pct,
        kimchi_premium_pct=kimchi_premium_pct,
        state=state,
        long_bonus=long_b,
        short_bonus=short_b,
    )
