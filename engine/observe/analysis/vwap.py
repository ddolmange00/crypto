"""VWAP (Volume Weighted Average Price) + 표준편차 밴드 계산.

세션 VWAP = sum(typical_price × volume) / sum(volume)
typical_price = (high + low + close) / 3

밴드:
- VWAP ± 1σ (변동성 1배)
- VWAP ± 2σ (변동성 2배)

봇 적용:
- 가격이 VWAP 아래에서 위로 reclaim → long 후보
- 가격이 VWAP 위에서 아래로 rejection → short 후보
- 2σ 밴드 닿으면 평균회귀 후보

Refs: #79 VWAP Reclaim
"""

from __future__ import annotations

import math
import threading
from collections import deque
from dataclasses import dataclass
from typing import Any, Deque, Dict, Optional, Sequence, Tuple


@dataclass(frozen=True)
class VWAPValue:
    vwap: float
    upper_1sigma: float
    lower_1sigma: float
    upper_2sigma: float
    lower_2sigma: float
    current_price: float
    position: str             # "below_2σ" | "below_1σ" | "below" | "above" | "above_1σ" | "above_2σ"


def compute_vwap(candles: Sequence[object], lookback: Optional[int] = None) -> Optional[VWAPValue]:
    """캔들 시퀀스 → VWAP + σ 밴드.

    lookback=None 이면 전체 캔들 사용 (세션 VWAP).
    """
    if not candles:
        return None
    window = candles if lookback is None else candles[-lookback:]
    if len(window) < 10:
        return None

    typical_prices = []
    weights = []
    for c in window:
        h = getattr(c, "high", 0.0)
        l = getattr(c, "low", 0.0)
        cl = getattr(c, "close", 0.0)
        v = getattr(c, "volume", 0.0)
        if v <= 0:
            continue
        tp = (h + l + cl) / 3
        typical_prices.append(tp)
        weights.append(v)

    if not typical_prices:
        return None
    total_weight = sum(weights)
    if total_weight <= 0:
        return None

    vwap = sum(tp * w for tp, w in zip(typical_prices, weights)) / total_weight
    # 가중 분산
    variance = sum(w * (tp - vwap) ** 2 for tp, w in zip(typical_prices, weights)) / total_weight
    sigma = math.sqrt(variance)

    current_price = getattr(window[-1], "close", vwap)

    upper_1 = vwap + sigma
    lower_1 = vwap - sigma
    upper_2 = vwap + 2 * sigma
    lower_2 = vwap - 2 * sigma

    if current_price >= upper_2:
        position = "above_2σ"
    elif current_price >= upper_1:
        position = "above_1σ"
    elif current_price >= vwap:
        position = "above"
    elif current_price >= lower_1:
        position = "below"
    elif current_price >= lower_2:
        position = "below_1σ"
    else:
        position = "below_2σ"

    return VWAPValue(
        vwap=vwap,
        upper_1sigma=upper_1,
        lower_1sigma=lower_1,
        upper_2sigma=upper_2,
        lower_2sigma=lower_2,
        current_price=current_price,
        position=position,
    )


# ── IMP-029: fingerprint cache wrapper + IncrementalVWAP ─────────────
# fingerprint = (first.ts, last.ts, len, lookback)
# 같은 fingerprint 호출은 O(1) 캐시 hit. 다른 시퀀스는 정상 재계산.
# LRU cap 128. Process-wide, thread-safe.

_VWAP_CACHE_LOCK = threading.RLock()
_VWAP_CACHE: Dict[Tuple[Any, Any, int, Optional[int]], VWAPValue] = {}
_VWAP_CACHE_MAX = 128


def _cache_key(window: Sequence[object], lookback: Optional[int]) -> Optional[tuple]:
    if not window:
        return None
    try:
        first_ts = getattr(window[0], "timestamp", None)
        last_ts = getattr(window[-1], "timestamp", None)
        if first_ts is None or last_ts is None:
            return None
        return (first_ts, last_ts, len(window), lookback)
    except Exception:  # noqa: BLE001
        return None


def _cache_get(key: tuple) -> Optional[VWAPValue]:
    with _VWAP_CACHE_LOCK:
        return _VWAP_CACHE.get(key)


def _cache_set(key: tuple, value: VWAPValue) -> None:
    with _VWAP_CACHE_LOCK:
        if len(_VWAP_CACHE) >= _VWAP_CACHE_MAX:
            # Simple FIFO eviction — pop oldest insertion.
            _VWAP_CACHE.pop(next(iter(_VWAP_CACHE)))
        _VWAP_CACHE[key] = value


def clear_vwap_cache() -> None:
    """Test helper — drop all cached results."""
    with _VWAP_CACHE_LOCK:
        _VWAP_CACHE.clear()


class IncrementalVWAP:
    """O(1) per-bar VWAP + σ band maintenance.

    Use when the caller has a stable per-symbol stream (e.g. a live
    feed) and wants to push one bar at a time. Variance is maintained
    via the running-moments identity::

        Var(X) = E[X^2] − (E[X])^2

    where E[·] is weight-normalised. Keeps a bounded deque of
    ``lookback`` bars; ``lookback=None`` → unbounded session VWAP.
    """

    def __init__(self, lookback: Optional[int] = None) -> None:
        self._lookback = lookback
        self._deque: Deque[Tuple[object, float, float]] = deque()
        self._tp_w_sum = 0.0
        self._w_sum = 0.0
        self._w_tp2_sum = 0.0

    def _evict_oldest(self) -> None:
        _ts, tp, w = self._deque.popleft()
        self._tp_w_sum -= tp * w
        self._w_sum -= w
        self._w_tp2_sum -= w * tp * tp

    def add(self, candle: object) -> None:
        """Append a candle. Duplicate timestamps (last-added) are ignored."""
        h = float(getattr(candle, "high", 0.0))
        l = float(getattr(candle, "low", 0.0))
        c = float(getattr(candle, "close", 0.0))
        v = float(getattr(candle, "volume", 0.0))
        if v <= 0:
            return
        ts = getattr(candle, "timestamp", None)
        if self._deque and ts is not None and self._deque[-1][0] == ts:
            return
        tp = (h + l + c) / 3.0
        self._deque.append((ts, tp, v))
        self._tp_w_sum += tp * v
        self._w_sum += v
        self._w_tp2_sum += v * tp * tp
        if self._lookback is not None and len(self._deque) > self._lookback:
            self._evict_oldest()

    def reset(self) -> None:
        self._deque.clear()
        self._tp_w_sum = 0.0
        self._w_sum = 0.0
        self._w_tp2_sum = 0.0

    def __len__(self) -> int:
        return len(self._deque)

    def value(self, current_price: Optional[float] = None) -> Optional[VWAPValue]:
        if self._w_sum <= 0 or not self._deque:
            return None
        vwap = self._tp_w_sum / self._w_sum
        mean_sq = self._w_tp2_sum / self._w_sum
        variance = mean_sq - vwap * vwap
        if variance < 0:
            # Float drift around zero → clamp.
            variance = 0.0
        sigma = math.sqrt(variance)
        upper_1 = vwap + sigma
        lower_1 = vwap - sigma
        upper_2 = vwap + 2 * sigma
        lower_2 = vwap - 2 * sigma
        if current_price is None:
            # Default to most-recent typical price's close-equivalent → tp.
            current_price = self._deque[-1][1]
        if current_price >= upper_2:
            position = "above_2σ"
        elif current_price >= upper_1:
            position = "above_1σ"
        elif current_price >= vwap:
            position = "above"
        elif current_price >= lower_1:
            position = "below"
        elif current_price >= lower_2:
            position = "below_1σ"
        else:
            position = "below_2σ"
        return VWAPValue(
            vwap=vwap, upper_1sigma=upper_1, lower_1sigma=lower_1,
            upper_2sigma=upper_2, lower_2sigma=lower_2,
            current_price=current_price, position=position,
        )


# Add cache lookup to the existing compute_vwap function.
_compute_vwap_impl = compute_vwap


def compute_vwap(candles: Sequence[object], lookback: Optional[int] = None) -> Optional[VWAPValue]:  # noqa: F811
    """Same semantics as before; transparent fingerprint cache short-circuits
    repeat calls with an identical (first_ts, last_ts, len, lookback) window."""
    if not candles:
        return None
    window = candles if lookback is None else candles[-lookback:]
    key = _cache_key(window, lookback)
    if key is not None:
        cached = _cache_get(key)
        if cached is not None:
            return cached
    result = _compute_vwap_impl(candles, lookback)
    if result is not None and key is not None:
        _cache_set(key, result)
    return result
