"""IMP-032 — Dynamic slippage model.

Replaces the fixed ``settings.slippage_bps`` with a tier × session-aware
estimate. Real-world slippage depends on:

  * **Liquidity tier of the symbol** — BTC tightest, small-alts widest.
  * **Trading session** — Asia ~0-8 UTC quietest, US 12-21 UTC tightest.
  * **Order notional vs visible depth** — larger orders walk the book
    further (deferred — measured per-symbol depth required).

Default ON as part of execution pricing. Explicit OFF falls back to
``settings.slippage_bps`` for rollback or controlled comparison.

Multipliers (default schedule, tunable via env):

    Tier        ×  default   env override
    btc            1.0       CRYPTO_SLIPPAGE_MULT_BTC
    major_alt      1.5       CRYPTO_SLIPPAGE_MULT_MAJOR
    small_alt      3.0       CRYPTO_SLIPPAGE_MULT_SMALL

    Session (UTC hour)  ×  default
    asia    [0, 8)         1.5
    eu      [8, 12)        1.1
    us      [12, 21)       1.0
    late    [21, 24)       1.5
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Optional

from engine.decide.signal.tier_classifier import (
    TIER_BTC, TIER_MAJOR_ALT, TIER_SMALL_ALT, classify_symbol_tier,
)


_TIER_DEFAULTS = {
    TIER_BTC:       1.0,
    TIER_MAJOR_ALT: 1.5,
    TIER_SMALL_ALT: 3.0,
}

_TIER_ENV = {
    TIER_BTC:       "CRYPTO_SLIPPAGE_MULT_BTC",
    TIER_MAJOR_ALT: "CRYPTO_SLIPPAGE_MULT_MAJOR",
    TIER_SMALL_ALT: "CRYPTO_SLIPPAGE_MULT_SMALL",
}


def is_enabled() -> bool:
    return os.getenv("CRYPTO_DYNAMIC_SLIPPAGE_ENABLED", "1").strip().lower() in (
        "1", "true", "yes", "on",
    )


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return default
    return v if v > 0 else default


def tier_multiplier(symbol: str) -> float:
    tier = classify_symbol_tier(symbol)
    env_var = _TIER_ENV.get(tier)
    default = _TIER_DEFAULTS.get(tier, 1.0)
    if env_var is None:
        return default
    return _env_float(env_var, default)


def session_multiplier(now: Optional[datetime] = None) -> float:
    """UTC session band → multiplier. ``None`` uses ``datetime.utcnow``."""
    if now is None:
        now = datetime.now(timezone.utc)
    h = now.hour
    if 0 <= h < 8:
        return _env_float("CRYPTO_SLIPPAGE_MULT_ASIA", 1.5)
    if 8 <= h < 12:
        return _env_float("CRYPTO_SLIPPAGE_MULT_EU", 1.1)
    if 12 <= h < 21:
        return _env_float("CRYPTO_SLIPPAGE_MULT_US", 1.0)
    return _env_float("CRYPTO_SLIPPAGE_MULT_LATE", 1.5)


def compute_slippage_bps(
    base_bps: float, symbol: str, now: Optional[datetime] = None,
) -> float:
    """Apply tier × session multipliers to ``base_bps``.

    When dynamic slippage is disabled, returns ``base_bps`` unchanged.
    """
    if not is_enabled():
        return float(base_bps)
    tier_mult = tier_multiplier(symbol)
    sess_mult = session_multiplier(now)
    return float(base_bps) * tier_mult * sess_mult


# ── IMP-C1 (2026-05-25): Dynamic slippage walk model ─────────────────────

def is_walk_enabled() -> bool:
    """IMP-C1: walk-aware slippage size cap. R9 dormant-D-3b(2026-06-23): default OFF→ON 녹임
    (thin-book 과대주문 방지=√-impact 0-A, qty 축소만). off(env CRYPTO_SLIPPAGE_WALK_ENABLED=0)=rollback."""
    return os.getenv("CRYPTO_SLIPPAGE_WALK_ENABLED", "1").strip().lower() in (
        "1", "true", "yes", "on",
    )


def walk_max_bps() -> float:
    """walk slippage 가 이 임계 초과면 caller 는 size 축소/SKIP 결정."""
    return _env_float("CRYPTO_SLIPPAGE_WALK_MAX_BPS", 30.0)


def walk_depth_levels() -> int:
    raw = os.getenv("CRYPTO_SLIPPAGE_WALK_LEVELS")
    if raw is None or raw == "":
        return 20
    try:
        v = int(raw)
        return v if v > 0 else 20
    except (TypeError, ValueError):
        return 20


def walk_order_book(
    qty: float,
    side: str,
    orderbook: dict,
    levels: Optional[int] = None,
) -> Optional[float]:
    """orderbook 을 walk 하며 ``qty`` 누적까지의 *체결 평균가격* 산출.

    Args:
        qty: 체결 수량 (base asset)
        side: "long"/"buy" → ask 측 walk (taker buy),
              "short"/"sell" → bid 측 walk (taker sell)
        orderbook: {"bid_prices":[...], "bid_volumes":[...], "ask_prices":[...], "ask_volumes":[...]}
        levels: walk 최대 단계 (default ``CRYPTO_SLIPPAGE_WALK_LEVELS``)

    Returns:
        가중 평균 체결가 (qty 만큼). 데이터 부족 또는 qty=0 → None.
    """
    if qty <= 0 or not isinstance(orderbook, dict):
        return None
    side_l = (side or "").lower()
    is_buy = side_l in ("long", "buy")
    if is_buy:
        prices = orderbook.get("ask_prices") or []
        volumes = orderbook.get("ask_volumes") or []
    else:
        prices = orderbook.get("bid_prices") or []
        volumes = orderbook.get("bid_volumes") or []
    n = min(len(prices), len(volumes))
    if n == 0:
        return None
    lvl_cap = levels if (levels and levels > 0) else walk_depth_levels()
    n = min(n, lvl_cap)
    filled_qty = 0.0
    notional = 0.0
    for i in range(n):
        try:
            p = float(prices[i])
            v = float(volumes[i])
        except (TypeError, ValueError):
            continue
        if p <= 0 or v <= 0:
            continue
        remaining = qty - filled_qty
        if remaining <= 0:
            break
        take = min(remaining, v)
        notional += p * take
        filled_qty += take
    if filled_qty < qty * 0.999:  # 0.1% tolerance — 거의 다 채워야 valid walk
        return None
    return notional / filled_qty


def walk_slippage_bps(
    qty: float,
    side: str,
    orderbook: dict,
    *,
    mid_price: Optional[float] = None,
    levels: Optional[int] = None,
) -> Optional[float]:
    """IMP-C1: walk 결과로 *예상 slippage bps* 계산.

    slippage_bps = (avg_fill_price - mid) / mid × 10_000  (buy)
                 = (mid - avg_fill_price) / mid × 10_000  (sell)

    Args:
        mid_price: 미지정 시 best_bid+best_ask)/2 자동 계산.

    Returns:
        예상 slippage bps (>=0). 데이터 부족 → None.
    """
    if not isinstance(orderbook, dict):
        return None
    if mid_price is None:
        bids = orderbook.get("bid_prices") or []
        asks = orderbook.get("ask_prices") or []
        if not bids or not asks:
            return None
        try:
            mid_price = (float(bids[0]) + float(asks[0])) / 2.0
        except (TypeError, ValueError):
            return None
    if mid_price is None or mid_price <= 0:
        return None
    avg_fill = walk_order_book(qty, side, orderbook, levels=levels)
    if avg_fill is None:
        return None
    side_l = (side or "").lower()
    if side_l in ("long", "buy"):
        diff = avg_fill - mid_price
    else:
        diff = mid_price - avg_fill
    if diff < 0:
        return 0.0
    return (diff / mid_price) * 10_000.0


def estimate_max_qty_within_bps(
    side: str,
    orderbook: dict,
    *,
    max_bps: Optional[float] = None,
    mid_price: Optional[float] = None,
    levels: Optional[int] = None,
) -> Optional[float]:
    """IMP-C1: 허용 slippage 임계 ``max_bps`` 안에서 *체결 가능 max qty*.

    bin search 없이 단계별 누적 — 임계 초과 직전까지 quantity 합산.

    Returns:
        체결 가능 max qty (base asset). 데이터 부족 → None.
    """
    if not isinstance(orderbook, dict):
        return None
    if max_bps is None:
        max_bps = walk_max_bps()
    if max_bps is None or max_bps <= 0:
        return None
    if mid_price is None:
        bids = orderbook.get("bid_prices") or []
        asks = orderbook.get("ask_prices") or []
        if not bids or not asks:
            return None
        try:
            mid_price = (float(bids[0]) + float(asks[0])) / 2.0
        except (TypeError, ValueError):
            return None
    if mid_price <= 0:
        return None
    side_l = (side or "").lower()
    is_buy = side_l in ("long", "buy")
    if is_buy:
        prices = orderbook.get("ask_prices") or []
        volumes = orderbook.get("ask_volumes") or []
    else:
        prices = orderbook.get("bid_prices") or []
        volumes = orderbook.get("bid_volumes") or []
    n = min(len(prices), len(volumes))
    if n == 0:
        return None
    lvl_cap = levels if (levels and levels > 0) else walk_depth_levels()
    n = min(n, lvl_cap)
    filled_qty = 0.0
    notional = 0.0
    processed_any = False  # Codex S1(R9 D-3b): 유효레벨 처리 여부 — None(데이터부족) vs 0.0(체결불가) 분리.
    for i in range(n):
        try:
            p = float(prices[i])
            v = float(volumes[i])
        except (TypeError, ValueError):
            continue
        if p <= 0 or v <= 0:
            continue
        processed_any = True
        # 이 level을 통째로 추가하면 평균가가 임계 초과하는지 검사
        new_filled = filled_qty + v
        new_notional = notional + p * v
        new_avg = new_notional / new_filled
        diff = (new_avg - mid_price) if is_buy else (mid_price - new_avg)
        new_bps = (diff / mid_price) * 10_000.0 if diff > 0 else 0.0
        if new_bps <= max_bps:
            filled_qty = new_filled
            notional = new_notional
            continue
        # 일부만 채워서 max_bps 정확히 도달하는 qty 계산
        # avg = (notional + p * q) / (filled_qty + q) = mid ± (max_bps/10000) * mid
        # 부등식 풀이:
        target_diff = (max_bps / 10_000.0) * mid_price
        if is_buy:
            target_avg = mid_price + target_diff
        else:
            target_avg = mid_price - target_diff
        # (notional + p * q) = target_avg * (filled_qty + q)
        # notional + p*q = target_avg*filled_qty + target_avg*q
        # q*(p - target_avg) = target_avg*filled_qty - notional
        denom = p - target_avg
        if abs(denom) < 1e-12:
            break
        q_partial = (target_avg * filled_qty - notional) / denom
        if q_partial > 0 and q_partial < v:
            filled_qty += q_partial
        break
    # Codex S1: 유효레벨 처리됐으나 filled_qty==0 = 첫 레벨도 max_bps 초과(wide-spread 체결불가)
    # → 0.0 반환(caller=blocked). 유효레벨 0(데이터 이상) → None(fail-soft). 둘 분리.
    return filled_qty if processed_any else None


__all__ = (
    "is_enabled",
    "is_walk_enabled",
    "tier_multiplier",
    "session_multiplier",
    "compute_slippage_bps",
    "walk_order_book",
    "walk_slippage_bps",
    "estimate_max_qty_within_bps",
    "walk_max_bps",
    "walk_depth_levels",
)
