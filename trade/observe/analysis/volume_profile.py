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

import math
import os
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple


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


# ── VPVR v2 — 시나리오 좌표 전용 생산자 (TRADING_STRATEGY_SYSTEM_DESIGN §6, 2026-07-15) ──────────
# v1(mid-price·30bin)은 observe 점수용. v2 는 **range-overlap 분배 + 고bin + HVN/LVN first-class** 로
# 시나리오 SL/TP 좌표(§5: SL 참조=HVN 너머/LVN 뒤, TP 참조=POC/HVN)를 산출한다. 파라미터 전부 env 노출
# (0-A: 직관 하드코딩 금지). 순수 함수(네트워크·상태 없음).
_V2_DEFAULT_BUCKETS = 240   # §6 200~400 중앙값. 미세 노드 해상도(range-overlap 이라 mid-lump 왜곡 없음)


def _v2_buckets() -> int:
    try:
        v = int(float(os.getenv("CRYPTO_VPVR_V2_BUCKETS", str(_V2_DEFAULT_BUCKETS)) or _V2_DEFAULT_BUCKETS))
        return v if 20 <= v <= 2000 else _V2_DEFAULT_BUCKETS
    except (TypeError, ValueError):
        return _V2_DEFAULT_BUCKETS


def _v2_hvn_factor() -> float:
    """HVN 하한 = **비영(非零) bin 평균 볼륨의 배수**(POC 대비 아닌 평균 대비 — 2차 노드 포착).
    prior 1.0(평균 이상 peak). ≤0 폴백. POC-frac 방식은 2차 지지/저항을 놓쳐 §5 SL 참조 부실."""
    try:
        v = float(os.getenv("CRYPTO_VPVR_V2_HVN_FACTOR", "1.0") or 1.0)
        return v if v > 0 else 1.0
    except (TypeError, ValueError):
        return 1.0


def _v2_min_sep_frac() -> float:
    """peak 병합·smoothing 창 = bin수 대비 비율(인접 plateau·intra-cluster bump 를 단일 노드로).
    prior 0.05(240bin→~12bin — 노드 클러스터 폭 흡수). (0,0.5] 밖 폴백."""
    try:
        v = float(os.getenv("CRYPTO_VPVR_V2_MIN_SEP_FRAC", "0.05") or 0.05)
        return v if 0.0 < v <= 0.5 else 0.05
    except (TypeError, ValueError):
        return 0.05


def _smooth(hist: Sequence[float], w: int) -> List[float]:
    """±w bin 이동평균 — intra-cluster bump 제거(peak 파편화 방지). w≤0 이면 원본."""
    n = len(hist)
    if w <= 0:
        return list(hist)
    out = [0.0] * n
    for b in range(n):
        lo = max(0, b - w)
        hi = min(n, b + w + 1)
        out[b] = sum(hist[lo:hi]) / (hi - lo)
    return out


@dataclass(frozen=True)
class VolumeNode:
    price: float     # 노드 중심가(bin center)
    volume: float    # 노드 볼륨(range-overlap 분배 누적)
    kind: str        # "hvn" | "lvn"
    strength: float  # POC 대비 정규화 [0,1] (hvn=vol/poc, lvn=1−vol/poc)


@dataclass(frozen=True)
class VolumeProfileV2:
    poc: float
    vah: float
    val: float
    hvn: Tuple[VolumeNode, ...]   # 가격 오름차순
    lvn: Tuple[VolumeNode, ...]   # 가격 오름차순 (HVN 사이 골)
    price_min: float
    price_max: float
    bin_size: float
    histogram: Tuple[float, ...]


def _range_overlap_histogram(candles: Sequence[object], buckets: int):
    """각 캔들 볼륨을 [low,high] 범위가 겹치는 bin 들에 **비율 분배**(mid-lump 왜곡 제거). doji(high==low)는
    mid 단일 bin. 반환 (hist tuple, price_min, bin_size) 또는 None(무효)."""
    def _f(v):
        try:
            x = float(v)
        except (TypeError, ValueError):
            return None
        return x if math.isfinite(x) else None

    highs = [_f(getattr(c, "high", 0.0)) for c in candles]
    lows = [_f(getattr(c, "low", 0.0)) for c in candles]
    vols = [_f(getattr(c, "volume", 0.0)) for c in candles]
    fin_h = [h for h in highs if h is not None]
    fin_l = [l for l in lows if l is not None]
    if not fin_h or not fin_l:
        return None
    price_min = min(fin_l)
    price_max = max(fin_h)
    if price_max <= price_min:
        return None
    bin_size = (price_max - price_min) / buckets
    if bin_size <= 0:
        return None
    hist = [0.0] * buckets
    for i in range(len(candles)):
        v, hi, lo = vols[i], highs[i], lows[i]
        if v is None or v <= 0 or hi is None or lo is None or hi < lo:
            continue
        if hi == lo:   # doji → mid 단일 bin
            idx = max(0, min(buckets - 1, int((hi - price_min) / bin_size)))
            hist[idx] += v
            continue
        span = hi - lo
        lo_idx = max(0, min(buckets - 1, int((lo - price_min) / bin_size)))
        hi_idx = max(0, min(buckets - 1, int((hi - price_min) / bin_size)))
        for b in range(lo_idx, hi_idx + 1):
            bin_lo = price_min + b * bin_size
            bin_hi = bin_lo + bin_size
            overlap = min(hi, bin_hi) - max(lo, bin_lo)
            if overlap > 0:
                hist[b] += v * (overlap / span)
    if sum(hist) <= 0:
        return None
    return tuple(hist), float(price_min), float(bin_size)


def _detect_nodes(hist: Sequence[float], price_min: float, bin_size: float,
                  poc_vol: float) -> Tuple[List[VolumeNode], List[VolumeNode]]:
    """HVN=병합된 prominent peak(비영 평균×factor 이상 local max, 인접 plateau 는 최고점으로 단일화),
    LVN=연속 HVN peak 사이 최저 골(gap 당 1개). 노드가격=bin center. HVN 2차 지지/저항도 포착(평균 대비).

    §5 소비: HVN=지지/저항 후보(SL 은 그 너머), LVN=저물량 골(빠른 통과·leg2 앵커). 순수 함수."""
    n = len(hist)
    nonzero = [v for v in hist if v > 0]
    if not nonzero or poc_vol <= 0:
        return [], []
    min_sep = max(1, int(_v2_min_sep_frac() * n))
    sm = _smooth(hist, min_sep)   # 파편화 방지: peak 판정은 평활본, 노드 값은 원본 raw
    nz_sm = [v for v in sm if v > 0]
    hvn_th = _v2_hvn_factor() * (sum(nz_sm) / len(nz_sm))

    # 1) 후보 peak = 평활본 window(±min_sep) 내 local max ∧ ≥ hvn_th
    peaks: List[int] = []
    for b in range(n):
        if sm[b] <= 0 or sm[b] < hvn_th:
            continue
        lo = max(0, b - min_sep)
        hi = min(n, b + min_sep + 1)
        if sm[b] >= max(sm[lo:hi]):
            peaks.append(b)
    # 2) min_sep 이내 인접 peak 병합(평활 최고점 유지)
    merged: List[int] = []
    for b in peaks:
        if merged and (b - merged[-1]) <= min_sep:
            if sm[b] > sm[merged[-1]]:
                merged[-1] = b
        else:
            merged.append(b)
    # 3) 각 병합 peak 을 ±min_sep 내 **원본 raw 최고 bin** 으로 snap(실제 노드 가격/볼륨 보고)
    snapped: List[int] = []
    for b in merged:
        lo = max(0, b - min_sep)
        hi = min(n, b + min_sep + 1)
        snapped.append(max(range(lo, hi), key=lambda x: hist[x]))
    merged = sorted(set(snapped))
    hvn = [
        VolumeNode(price=price_min + (b + 0.5) * bin_size, volume=hist[b], kind="hvn",
                   strength=min(1.0, hist[b] / poc_vol))
        for b in merged
    ]
    # 3) LVN = 연속 HVN peak 사이 최저 bin(gap 당 1개)
    lvn: List[VolumeNode] = []
    for i in range(len(merged) - 1):
        a, c = merged[i], merged[i + 1]
        if c - a < 2:
            continue
        valley = min(range(a + 1, c), key=lambda x: hist[x])
        lvn.append(VolumeNode(
            price=price_min + (valley + 0.5) * bin_size, volume=hist[valley], kind="lvn",
            strength=max(0.0, 1.0 - hist[valley] / poc_vol)))
    return hvn, lvn


def compute_volume_profile_v2(candles: Sequence[object],
                              buckets: Optional[int] = None) -> Optional[VolumeProfileV2]:
    """§6 v2: range-overlap 분배 + HVN/LVN first-class. 시나리오 SL/TP 좌표 전용(v1 은 observe 점수).
    무효(캔들<10·range 0·볼륨 0) → None. 순수 함수."""
    if not candles or len(candles) < 10:
        return None
    buckets = _v2_buckets() if buckets is None else buckets
    if buckets <= 0:
        return None
    ro = _range_overlap_histogram(candles, buckets)
    if ro is None:
        return None
    hist, price_min, bin_size = ro
    total = sum(hist)
    if total <= 0:
        return None
    poc_idx = max(range(buckets), key=lambda i: hist[i])
    poc_vol = hist[poc_idx]
    poc = price_min + (poc_idx + 0.5) * bin_size
    # value area 70% (v1 규약 동일 — POC 양쪽 확장)
    target = total * _VALUE_AREA_PCT
    acc = poc_vol
    lo_i = hi_i = poc_idx
    while acc < target and (lo_i > 0 or hi_i < buckets - 1):
        vb = hist[lo_i - 1] if lo_i > 0 else -1
        va = hist[hi_i + 1] if hi_i < buckets - 1 else -1
        if vb >= va and lo_i > 0:
            lo_i -= 1
            acc += hist[lo_i]
        elif hi_i < buckets - 1:
            hi_i += 1
            acc += hist[hi_i]
        else:
            break
    val = price_min + lo_i * bin_size
    vah = price_min + (hi_i + 1) * bin_size
    hvn, lvn = _detect_nodes(hist, price_min, bin_size, poc_vol)
    return VolumeProfileV2(
        poc=poc, vah=vah, val=val,
        hvn=tuple(hvn), lvn=tuple(lvn),
        price_min=float(price_min), price_max=float(price_min + buckets * bin_size),
        bin_size=float(bin_size), histogram=tuple(hist),
    )
