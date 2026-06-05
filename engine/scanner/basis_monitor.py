"""Perp / Spot Basis 모니터 (Ref: #98 Basis trade).

Binance perpetual mark price vs spot index → basis (%).

해석:
- basis > +1%: perp 과열 (롱 군중 몰림) — 진입 보수
- basis > +0.3%: 약한 과열
- basis ≈ 0: 정상 (cash-and-carry 무위험)
- basis < -0.3%: 약한 패닉
- basis < -0.5%: 패닉 매도 — 단기 반등 후보

운영 적용: daily_bias 가산 (basis 과열이면 long_favored 감점).
백테스트 영향 X (실시간 데이터 시계열 없음).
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


_PERP_BASE = "https://fapi.binance.com/fapi/v1"
_SPOT_BASE = "https://api.binance.com/api/v3"
_USER_AGENT = "crypto-project-basis-monitor/1.0"
_TIMEOUT = 5


@dataclass(frozen=True)
class BasisReport:
    symbol: str
    perp_mark_price: float
    spot_price: float
    basis_abs: float          # perp - spot
    basis_pct: float          # (perp - spot) / spot * 100
    state: str                # "overheated" / "warm" / "normal" / "cool" / "panic"
    long_bonus: int           # +날 가산점 (양수=long favored)
    short_bonus: int


def _fetch_perp_mark(symbol: str) -> Optional[float]:
    url = f"{_PERP_BASE}/premiumIndex?symbol={symbol}"
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            data = json.loads(resp.read().decode())
        return float(data.get("markPrice", 0)) or None
    except (urllib.error.URLError, OSError, json.JSONDecodeError, KeyError) as exc:
        logger.warning("perp mark fetch failed %s: %s", symbol, exc)
        return None


def _fetch_spot_price(symbol: str) -> Optional[float]:
    url = f"{_SPOT_BASE}/ticker/price?symbol={symbol}"
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            data = json.loads(resp.read().decode())
        return float(data.get("price", 0)) or None
    except (urllib.error.URLError, OSError, json.JSONDecodeError, KeyError) as exc:
        logger.warning("spot price fetch failed %s: %s", symbol, exc)
        return None


def classify_basis(basis_pct: float) -> tuple:
    """basis % → (state, long_bonus, short_bonus)."""
    if basis_pct >= 1.0:
        return "overheated", -10, +5      # perp 과열, long 강한 감점
    if basis_pct >= 0.3:
        return "warm", -3, +1
    if basis_pct <= -0.5:
        return "panic", +5, -10           # 패닉 매도 → 단기 long 후보
    if basis_pct <= -0.3:
        return "cool", +1, -3
    return "normal", 0, 0


def compute_basis(
    symbol: str = "BTCUSDT",
    perp_fetcher: Callable[[str], Optional[float]] = _fetch_perp_mark,
    spot_fetcher: Callable[[str], Optional[float]] = _fetch_spot_price,
) -> Optional[BasisReport]:
    """perp markPrice + spot price → basis 보고서. 실패 시 None."""
    perp = perp_fetcher(symbol)
    spot = spot_fetcher(symbol)
    if perp is None or spot is None or spot <= 0:
        return None
    basis_abs = perp - spot
    basis_pct = basis_abs / spot * 100.0
    state, long_b, short_b = classify_basis(basis_pct)
    return BasisReport(
        symbol=symbol,
        perp_mark_price=perp,
        spot_price=spot,
        basis_abs=basis_abs,
        basis_pct=basis_pct,
        state=state,
        long_bonus=long_b,
        short_bonus=short_b,
    )
