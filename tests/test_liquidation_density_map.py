"""슬라이스 E-4 — liquidation forward density map (OI×leverage proxy, observe)."""
from __future__ import annotations

from types import SimpleNamespace as C

from engine.observe.analysis.liquidation_map import (
    build_liquidation_density_map as build,
    strongest_liq_magnet as magnet,
    estimate_liquidation_zones,
)


def _candles(center=100.0, n=120, spread=2.5, vol=1000.0):
    cs = []
    for i in range(n):
        p = center + (i % 10 - 5) * (spread / 5.0)
        cs.append(C(high=p + 0.5, low=p - 0.5, close=p, volume=vol + (i % 10) * 100))
    return cs


def test_density_map_weights_normalized_0_1():
    lm = build(_candles())
    assert lm is not None
    for z in lm.long_zones + lm.short_zones:
        assert 0.0 <= z.notional_weight <= 1.0
    # 최강 zone weight=1.0 (정규화)
    assert lm.long_zones[0].notional_weight == 1.0
    assert lm.short_zones[0].notional_weight == 1.0


def test_density_zones_sorted_by_strength():
    lm = build(_candles())
    lw = [z.notional_weight for z in lm.long_zones]
    assert lw == sorted(lw, reverse=True)   # density 내림차순


def test_density_long_cluster_below_short_cluster():
    lm = build(_candles(center=100.0))
    # long-liq 클러스터(entry 아래)의 최강 density 가 short-liq 클러스터(entry 위)보다 낮음
    assert lm.long_zones[0].price < lm.short_zones[0].price


def test_density_insufficient_data_none():
    assert build(_candles(n=10)) is None
    assert build([]) is None


def test_strongest_magnet_returns_weight_and_dist():
    lm = build(_candles(center=100.0))
    up = magnet(lm, "long", 100.0)   # favorable 위
    assert up is not None and 0.0 <= up["weight"] <= 1.0 and up["distance_pct"] >= 0
    assert magnet(lm, "short", 100.0) is not None
    assert magnet(None, "long", 100.0) is None
    assert magnet(lm, "long", 0.0) is None


def test_estimate_zones_backward_compat_unchanged():
    """기존 estimate_liquidation_zones 는 notional_weight 0(기본) — 소비자 계약 불변."""
    lm = estimate_liquidation_zones(_candles())
    assert lm is not None
    assert all(z.notional_weight == 0.0 for z in lm.long_zones + lm.short_zones)
    assert all(z.leverage > 0 for z in lm.long_zones)   # 기존 빌더는 leverage tier 유지


def test_density_nan_candle_invariant_held():
    """Codex S2: NaN high/volume 캔들 섞여도 notional_weight finite·[0,1] 유지."""
    import math
    cs = []
    for i in range(120):
        p = 100 + (i % 10 - 5) * 0.5
        h = float("nan") if i == 5 else p + 0.5
        v = float("nan") if i == 7 else 1000.0
        cs.append(C(high=h, low=p - 0.5, close=p, volume=v))
    lm = build(cs)
    assert lm is not None
    for z in lm.long_zones + lm.short_zones:
        assert math.isfinite(z.notional_weight) and 0.0 <= z.notional_weight <= 1.0


def test_density_arg_guards():
    cs = _candles()
    assert build(cs, buckets=0) is None
    assert build(cs, lookback=0) is None
