"""CoinGecko 공통 API 클라이언트.

Demo API key 사용 (header x-cg-demo-api-key). 환경변수 `COINGECKO_API` 또는
`COINGECKO_API_KEY`에서 자동 로딩.

엔드포인트 사용처:
- /simple/price → stablecoin_monitor.py
- /global       → btc_dominance.py (Step 5)
- /coins/markets → 알트 시총 순위 (향후)

Refs: #13 CoinMarketCap (대체 사용), 자체 모듈
"""

from __future__ import annotations

import json
import logging
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)


_BASE_URL = "https://api.coingecko.com/api/v3"
_USER_AGENT = "crypto-project-coingecko/1.0"
_TIMEOUT = 10


def _resolve_api_key() -> Optional[str]:
    return os.getenv("COINGECKO_API_KEY") or os.getenv("COINGECKO_API") or None


def _fetch(path: str, params: Optional[dict] = None) -> Optional[dict]:
    """GET {base}{path}?{params}. 실패 시 None."""
    url = f"{_BASE_URL}{path}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    headers = {"User-Agent": _USER_AGENT}
    api_key = _resolve_api_key()
    if api_key:
        headers["x-cg-demo-api-key"] = api_key
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            return json.loads(resp.read().decode())
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as exc:
        logger.warning("CoinGecko fetch failed %s: %s", path, exc)
        return None


@dataclass(frozen=True)
class GlobalMarketData:
    btc_dominance_pct: float        # BTC 시총 비중 (%)
    eth_dominance_pct: float        # ETH 시총 비중 (%)
    total_market_cap_usd: float     # 전체 크립토 시총
    stablecoin_market_cap_usd: float  # 스테이블 시총 (defi 제외 추산은 0 가능)
    timestamp_unix: int


def fetch_global() -> Optional[GlobalMarketData]:
    """CoinGecko /global → 전 시장 도미넌스 데이터."""
    raw = _fetch("/global")
    if not raw or "data" not in raw:
        return None
    data = raw["data"]
    mcp = data.get("market_cap_percentage", {})
    btc = float(mcp.get("btc", 0.0))
    eth = float(mcp.get("eth", 0.0))
    total_usd = float(data.get("total_market_cap", {}).get("usd", 0.0))
    # CoinGecko v3 /global 에는 stablecoin 시총이 별도 필드로 없음 — 0 fallback
    stable_usd = 0.0
    ts = int(data.get("updated_at", 0))
    return GlobalMarketData(
        btc_dominance_pct=btc,
        eth_dominance_pct=eth,
        total_market_cap_usd=total_usd,
        stablecoin_market_cap_usd=stable_usd,
        timestamp_unix=ts,
    )
