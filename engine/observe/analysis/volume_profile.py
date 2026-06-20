"""Volume Profile (POC / VAH / VAL) 계산 모듈 (Ref: #82).

캔들 가격대별 거래량 누적으로:
- POC (Point of Control): 거래량 최다 가격대
- VAH (Value Area High): 누적 70% 상단
- VAL (Value Area Low):  누적 70% 하단

봇 적용 가산점:
- 가격 > VAH: 상승 모멘텀 (value area 위 이탈) → long +3
- 가격 < VAL: 하락 모멘텀 → short +3
- VAL ≤ 가격 ≤ VAH: 균형 영역, 양쪽 약간 가산 (+1)

Ref: #82 Volume Profile
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence


_DEFAULT_BUCKETS = 30
_VALUE_AREA_PCT = 0.70


@dataclass(frozen=True)
class VolumeProfile:
    poc: float                 # 거래량 최다 가격대 중심
    vah: float                 # value area 상단
    val: float                 # value area 하단
    current_price: float
    current_position: str      # "above_vah" | "in_value" | "below_val"
    long_bonus: int
    short_bonus: int


def build_volume_histogram(candles: Sequence[object], buckets: int = _DEFAULT_BUCKETS):
    """R-4b — 캔들 → (volume_per_bucket tuple, price_min, bucket_size). HVN/LVN node 분류용.
    compute_volume_profile 의 bucketing 규약과 동일(중심가 (high+low)/2 에 volume 누적). 무효 → None.
    순수 함수 — VolumeProfile 계약 미변경(frozen 보존)."""
    if not candles or len(candles) < 10 or buckets <= 0:   # Codex S3: buckets≤0 가드
        return None
    import math as _m

    def _f(v):
        try:
            x = float(v)
        except (TypeError, ValueError):
            return None
        return x if _m.isfinite(x) else None
    highs = [_f(getattr(c, "high", 0.0)) for c in candles]
    lows = [_f(getattr(c, "low", 0.0)) for c in candles]
    vols = [_f(getattr(c, "volume", 0.0)) for c in candles]   # Codex S3: non-finite → None(아래 skip)
    _fin_h = [h for h in highs if h is not None]
    _fin_l = [l for l in lows if l is not None]
    if not _fin_h or not _fin_l:
        return None
    price_min = min(_fin_l)
    price_max = max(_fin_h)
    if price_max <= price_min:
        return None
    bucket_size = (price_max - price_min) / buckets
    if bucket_size <= 0:
        return None
    hist = [0.0] * buckets
    for i in range(len(candles)):
        if vols[i] is None or vols[i] <= 0 or highs[i] is None or lows[i] is None:
            continue
        mid = (highs[i] + lows[i]) / 2
        idx = int((mid - price_min) / bucket_size)
        idx = max(0, min(buckets - 1, idx))
        hist[idx] += vols[i]
    if sum(hist) <= 0:
        return None
    return tuple(hist), float(price_min), float(bucket_size)


def compute_volume_profile(
    candles: Sequence[object],
    buckets: int = _DEFAULT_BUCKETS,
    value_area_pct: float = _VALUE_AREA_PCT,
) -> Optional[VolumeProfile]:
    """캔들 시퀀스 → Volume Profile (POC/VAH/VAL).

    각 캔들의 (high+low)/2 가격대에 volume 할당하는 단순화 버전.
    더 정밀하려면 캔들을 high~low 범위로 split해야 하지만 buckets=30이면 충분.
    """
    if not candles:
        return None
    if len(candles) < 10:
        return None

    highs = [getattr(c, "high", 0.0) for c in candles]
    lows = [getattr(c, "low", 0.0) for c in candles]
    vols = [getattr(c, "volume", 0.0) for c in candles]
    closes = [getattr(c, "close", 0.0) for c in candles]

    price_min = min(lows)
    price_max = max(highs)
    if price_max <= price_min:
        return None

    bucket_size = (price_max - price_min) / buckets
    if bucket_size <= 0:
        return None

    # 각 캔들의 중심가에 거래량 누적
    volume_per_bucket = [0.0] * buckets
    for i in range(len(candles)):
        if vols[i] <= 0:
            continue
        mid = (highs[i] + lows[i]) / 2
        idx = int((mid - price_min) / bucket_size)
        if idx >= buckets:
            idx = buckets - 1
        elif idx < 0:
            idx = 0
        volume_per_bucket[idx] += vols[i]

    total_vol = sum(volume_per_bucket)
    if total_vol <= 0:
        return None

    # POC = 거래량 최대 버킷의 중심
    poc_idx = max(range(buckets), key=lambda i: volume_per_bucket[i])
    poc_price = price_min + (poc_idx + 0.5) * bucket_size

    # Value Area: POC부터 양쪽 확장하며 누적 70% 도달까지
    target = total_vol * value_area_pct
    accumulated = volume_per_bucket[poc_idx]
    low_idx = poc_idx
    high_idx = poc_idx
    while accumulated < target and (low_idx > 0 or high_idx < buckets - 1):
        vol_below = volume_per_bucket[low_idx - 1] if low_idx > 0 else -1
        vol_above = volume_per_bucket[high_idx + 1] if high_idx < buckets - 1 else -1
        if vol_below >= vol_above and low_idx > 0:
            low_idx -= 1
            accumulated += volume_per_bucket[low_idx]
        elif high_idx < buckets - 1:
            high_idx += 1
            accumulated += volume_per_bucket[high_idx]
        else:
            break

    val = price_min + low_idx * bucket_size           # value area 하단 (버킷 시작)
    vah = price_min + (high_idx + 1) * bucket_size    # value area 상단 (버킷 끝)

    current_price = closes[-1]

    # 보조 가산 — 다른 가산과 균형
    if current_price > vah:
        position = "above_vah"
        long_bonus = 2
        short_bonus = 0
    elif current_price < val:
        position = "below_val"
        long_bonus = 0
        short_bonus = 2
    else:
        position = "in_value"
        long_bonus = 0
        short_bonus = 0

    return VolumeProfile(
        poc=poc_price,
        vah=vah,
        val=val,
        current_price=current_price,
        current_position=position,
        long_bonus=long_bonus,
        short_bonus=short_bonus,
    )
