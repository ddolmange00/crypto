"""Liquidation Zone 추정 모듈 (Refs: #54, #55, #97 Liquidation heatmap).

크립토 시장에서 청산 가격대는 stop hunt zone으로 작동.

추정 방식:
- 최근 N봉 평균가 = 평단가 가정
- leverage 별 청산가 계산: liquidation_price ≈ entry × (1 - 1/leverage) for long
- 시장에 흔한 레버리지 (5x, 10x, 20x, 25x, 50x, 100x) 기준 zone 그룹화
- 청산 zone 인근 가격 = stop hunt 위험 / 반전 후보

봇 적용:
- 현재가가 long 청산 zone 위쪽 →下 sweep 후 반등 가능성 (long 진입 가산)
- 현재가가 short 청산 zone 아래쪽 → 上 sweep 후 하락 가능성 (short 진입 가산)

본 모듈은 보조 도구 (실시간 Open Interest 데이터 없으면 가정 기반).
실제 청산 데이터는 Binance liquidationOrders WS endpoint (Step 18 통합 시 정확화).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Optional, Sequence


# 시장 흔한 레버리지 (BTC/ETH 기준)
_COMMON_LEVERAGES = (5, 10, 20, 25, 50, 100)


@dataclass(frozen=True)
class LiquidationZone:
    side: str            # "long" or "short" (해당 방향 포지션의 청산가)
    leverage: int
    price: float
    notional_weight: float = 0.0   # 슬라이스 E-4: forward density(청산 클러스터 상대강도 [0,1]). 0=기존 빌더(estimate_*).


@dataclass(frozen=True)
class LiquidationMap:
    long_zones: List[LiquidationZone]    # long 포지션 청산가 (현재가 아래)
    short_zones: List[LiquidationZone]   # short 포지션 청산가 (현재가 위)
    avg_entry_estimate: float            # 가정한 평단가
    current_price: float


def estimate_liquidation_zones(
    candles: Sequence[object],
    avg_entry_lookback: int = 50,
) -> Optional[LiquidationMap]:
    """최근 N봉 평균가를 평단으로 가정 → 흔한 레버리지별 청산 zone 추정."""
    if not candles or len(candles) < 10:
        return None
    window = list(candles)[-avg_entry_lookback:]
    closes = [getattr(c, "close", 0.0) for c in window]
    if not closes:
        return None
    avg_entry = sum(closes) / len(closes)
    current_price = closes[-1]

    long_zones: List[LiquidationZone] = []
    short_zones: List[LiquidationZone] = []
    for lev in _COMMON_LEVERAGES:
        # long liq price ≈ entry × (1 - 1/lev) (단순 가정, 수수료/펀딩 제외)
        long_liq = avg_entry * (1 - 1.0 / lev)
        # short liq price ≈ entry × (1 + 1/lev)
        short_liq = avg_entry * (1 + 1.0 / lev)
        long_zones.append(LiquidationZone(side="long", leverage=lev, price=long_liq))
        short_zones.append(LiquidationZone(side="short", leverage=lev, price=short_liq))

    return LiquidationMap(
        long_zones=sorted(long_zones, key=lambda z: -z.price),   # 위에서 아래로
        short_zones=sorted(short_zones, key=lambda z: z.price),  # 아래에서 위로
        avg_entry_estimate=avg_entry,
        current_price=current_price,
    )


def nearest_long_liq_distance_pct(lmap: LiquidationMap) -> Optional[float]:
    """현재가에서 가장 가까운 long 청산 zone까지의 거리 (%)."""
    if not lmap.long_zones:
        return None
    candidates = [z for z in lmap.long_zones if z.price < lmap.current_price]
    if not candidates:
        return None
    nearest = max(candidates, key=lambda z: z.price)
    return (lmap.current_price - nearest.price) / lmap.current_price * 100.0


def nearest_short_liq_distance_pct(lmap: LiquidationMap) -> Optional[float]:
    if not lmap.short_zones:
        return None
    candidates = [z for z in lmap.short_zones if z.price > lmap.current_price]
    if not candidates:
        return None
    nearest = min(candidates, key=lambda z: z.price)
    return (nearest.price - lmap.current_price) / lmap.current_price * 100.0


def _grid_accumulate(entries_vol, levs, *, long_side: bool, glo: float, gsize: float, nbins: int) -> dict:
    """(entry, volume) × leverage → 청산가 그리드 bin 에 volume density 누적 (forward heatmap)."""
    grid: dict = {}
    for entry, w in entries_vol:
        if w <= 0 or entry <= 0:
            continue
        for lev in levs:
            liq = entry * (1 - 1.0 / lev) if long_side else entry * (1 + 1.0 / lev)
            b = int((liq - glo) / gsize) if gsize > 0 else 0
            if b < 0 or b >= nbins:
                continue
            grid[b] = grid.get(b, 0.0) + w
    return grid


def _grid_to_zones(grid: dict, side: str, *, glo: float, gsize: float, top: int = 6) -> List[LiquidationZone]:
    """density 그리드 → 상위 top bin 을 LiquidationZone(notional_weight 정규화 [0,1])으로."""
    if not grid:
        return []
    mx = max(grid.values())
    if mx <= 0:
        return []
    zones = [
        LiquidationZone(side=side, leverage=0, price=glo + (b + 0.5) * gsize,
                        notional_weight=round(v / mx, 4))
        for b, v in grid.items()
    ]
    zones.sort(key=lambda z: -z.notional_weight)
    return zones[:top]


def build_liquidation_density_map(
    candles: Sequence[object], *, buckets: int = 20, lookback: int = 120,
) -> Optional[LiquidationMap]:
    """Forward 청산 density heatmap (슬라이스 E-4, 설계 §3.3a/§6 D3).

    실시간 per-price OI 부재 → **volume-by-price 밴드가 entry(포지션 누적) 분포 proxy**. 각 밴드(entry)를
    흔한 leverage tier 로 청산가 투영 → 가격 그리드에 밴드 volume(=OI proxy) 누적 → 여러 (entry,leverage)가
    수렴하는 가격대 = 高density 청산 자석. estimate_liquidation_zones(단일 avg-entry, density 0)보다 *어디에
    청산이 몰리나*(자석 강도)를 표현. leverage tier share 미상 → 등가중(직관 박지 않음, 0-A) — volume 만 가중.
    observe(추정 proxy = 보조 도구). 데이터부족(<20봉)·degenerate → None. notional_weight ∈[0,1](상대).
    """
    if not candles or len(candles) < 20 or buckets <= 0 or lookback <= 0:
        return None
    window = list(candles)[-lookback:]

    def _f(c, attr):   # finite float 또는 None (NaN/inf 캔들 → invariant 깨짐 차단, Codex S2)
        try:
            v = float(getattr(c, attr, 0.0) or 0.0)
        except (TypeError, ValueError):
            return None
        return v if math.isfinite(v) else None

    # finite high/low/volume 다 갖춘 캔들만 (malformed → skip)
    rows = []
    for c in window:
        h, lo, vo, cl = _f(c, "high"), _f(c, "low"), _f(c, "volume"), _f(c, "close")
        if None in (h, lo, vo, cl):
            continue
        rows.append((h, lo, vo, cl))
    if len(rows) < 20:
        return None
    pmin = min(r[1] for r in rows)
    pmax = max(r[0] for r in rows)
    if pmax <= pmin or pmin <= 0:
        return None
    closes = [r[3] for r in rows]
    bsize = (pmax - pmin) / buckets
    if bsize <= 0:
        return None
    # volume-by-price 밴드 (entry 분포 proxy)
    band_vol = [0.0] * buckets
    for h, lo, vo, _cl in rows:
        if vo <= 0:
            continue
        idx = min(buckets - 1, max(0, int(((h + lo) / 2 - pmin) / bsize)))
        band_vol[idx] += vo
    if sum(band_vol) <= 0:
        return None
    entries_vol = [(pmin + (bi + 0.5) * bsize, band_vol[bi]) for bi in range(buckets)]
    # 청산가 그리드(long-liq=entry 아래, short-liq=entry 위 → 넓힌 범위)
    _lev_min = min(_COMMON_LEVERAGES)
    glo = pmin * (1 - 1.0 / _lev_min)
    ghi = pmax * (1 + 1.0 / _lev_min)
    nbins = buckets * 2
    gsize = (ghi - glo) / nbins
    long_grid = _grid_accumulate(entries_vol, _COMMON_LEVERAGES, long_side=True, glo=glo, gsize=gsize, nbins=nbins)
    short_grid = _grid_accumulate(entries_vol, _COMMON_LEVERAGES, long_side=False, glo=glo, gsize=gsize, nbins=nbins)
    return LiquidationMap(
        long_zones=_grid_to_zones(long_grid, "long", glo=glo, gsize=gsize),
        short_zones=_grid_to_zones(short_grid, "short", glo=glo, gsize=gsize),
        avg_entry_estimate=sum(closes) / len(closes),
        current_price=closes[-1],
    )


def strongest_liq_magnet(lmap: Optional[LiquidationMap], side: str, ref_price: float) -> Optional[dict]:
    """density map 에서 진입방향 반대편(favorable) 최강 청산자석 — {distance_pct, weight}. observe 요약용.
    long 진입: favorable=위 → short_zones(위). short 진입: favorable=아래 → long_zones(아래). 없음→None."""
    if lmap is None or not ref_price or ref_price <= 0:
        return None
    s = (side or "").lower()
    if s == "long":
        cands = [z for z in lmap.short_zones if z.price > ref_price]
    elif s == "short":
        cands = [z for z in lmap.long_zones if z.price < ref_price]
    else:
        return None
    if not cands:
        return None
    best = max(cands, key=lambda z: z.notional_weight)   # 거리 아닌 *강도* 최대(자석)
    return {"distance_pct": round(abs(best.price - ref_price) / ref_price * 100.0, 3),
            "weight": best.notional_weight}


__all__ = [
    "LiquidationZone", "LiquidationMap", "estimate_liquidation_zones",
    "nearest_long_liq_distance_pct", "nearest_short_liq_distance_pct",
    "build_liquidation_density_map", "strongest_liq_magnet",
]
