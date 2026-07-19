"""trade/infra/ops/crypto_dashboard_fetch.py — 대시보드 공개 마켓데이터 fetcher.

[2026-06-19 P8] crypto_dashboard_state.py 에서 추출. read-only 가격 fetch
(Binance testnet/mainnet 공개 ticker lastPrice)를 한 모듈로 격리.
주문/발주 경로 아님 — 인증·서명 없는 공개 GET(가격)뿐(CLAUDE.md §2 경계).

[2026-07-17 은퇴] testnet HMAC 잔고 조회(`_fetch_testnet_usdt_balance_live`)는 제거.
testnet API 키 삭제(CLAUDE.md §4)로 무조건 no-op 였고, V3 venue=paper 섀도우 @ mainnet 단일로
전환됨. 소비자 계약(`_fetch_testnet_usdt_balance` → None → 'estimated' 폴백)만 seam 으로 보존.
"""

from __future__ import annotations

import json
import math
import os
import re
import time
from typing import Optional
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

from trade.observe.scanner.binance_live_client import ticker_price_v2_enabled


def _fetch_testnet_usdt_balance(env_path) -> Optional[float]:
    """RETIRED (2026-07-17): testnet API 키 삭제로 잔고 조회 불가 → 항상 None.

    소비자(build_pnl_summary 비-paper 분기)는 None → 'estimated'(시드+누적PnL) 폴백.
    실 HMAC 호출부(구 `_fetch_testnet_usdt_balance_live`)는 dead-path 로 제거됨.
    반환 계약(Optional[float], None) 보존용 seam — 재노출 호환(P8 계약) 유지.
    """
    return None


_MARK_PRICE_CACHE: dict = {}  # symbol -> (ts, price|None)


# IMP-353: venue 별 ticker base. paper(메인넷-가격) 는 mainnet, virtual 은 testnet.
_TESTNET_TICKER_BASE = "https://testnet.binancefuture.com"
_MAINNET_TICKER_BASE = "https://fapi.binance.com"


def _fetch_ticker_last_price(
    symbol: str, *, base_url: str, venue: str,
) -> Optional[float]:
    """Binance 공개 ticker lastPrice (미실현 PnL 계산용) — venue(base_url)별.

    markPrice 는 testnet 유동성이 얇아 신뢰도가 낮아 lastPrice 를 쓴다(공개 endpoint,
    인증 불필요). 10초 export 가 폭주하지 않도록 심볼별 짧은 TTL 캐시
    (env CRYPTO_DASHBOARD_MARK_TTL_SEC, default 8). 캐시 키에 venue+ver 포함 →
    testnet/mainnet·v1/v2 가격 혼선 차단. 실패 시 None.
    """
    try:
        ttl = float(os.getenv("CRYPTO_DASHBOARD_MARK_TTL_SEC", "8") or 8)
    except (TypeError, ValueError):
        ttl = 8.0
    now = time.time()
    # ticker/price V2 통일(binance_live_client SSOT helper 재사용 — 두 경로 silent divergence 방지).
    # V1 은 Binance deprecated. 캐시 키에 venue+ver 포함 → flip/venue 전환 시 직전 캐시 혼선 방지.
    ver = "v2" if ticker_price_v2_enabled() else "v1"
    cache_key = f"{venue}:{ver}:{symbol}"
    cached = _MARK_PRICE_CACHE.get(cache_key)
    if cached and (now - cached[0]) < ttl:
        return cached[1]
    sym = re.sub(r"[^A-Z0-9]", "", str(symbol or "").upper())[:20]
    if not sym:
        return None
    url = f"{base_url}/fapi/{ver}/ticker/price?symbol={sym}"
    price: Optional[float] = None
    try:
        # timeout 3s — export daemon 의 심볼별 순차 blocking 호출 최악지연 방지 (Codex S3).
        with urlopen(url, timeout=3) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        price = float(data.get("price"))
        if not math.isfinite(price):  # NaN/Inf 방어(binance_live_client 정합, 0-C)
            price = None
    except (URLError, HTTPError, TimeoutError, OSError, json.JSONDecodeError, TypeError, ValueError):
        price = None
    _MARK_PRICE_CACHE[cache_key] = (now, price)
    return price


def _fetch_testnet_last_price(symbol: str) -> Optional[float]:
    """Binance testnet 공개 ticker lastPrice (virtual venue 미실현 PnL용)."""
    return _fetch_ticker_last_price(symbol, base_url=_TESTNET_TICKER_BASE, venue="test")


def _fetch_mainnet_last_price(symbol: str) -> Optional[float]:
    """IMP-353: Binance mainnet 공개 ticker lastPrice (paper venue — PnL 메인넷 좌표)."""
    return _fetch_ticker_last_price(symbol, base_url=_MAINNET_TICKER_BASE, venue="main")
