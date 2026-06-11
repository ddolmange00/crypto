"""B2 ConfluenceZoneMap (engine/analysis/confluence_zone_map.py).

핀: ATR-tol 클러스터링 · density=family 다양성(중복 dedup, raw count 아님) · role(price-relative) ·
   nearest support/resistance · dist_atr · 레벨/ATR 부족 None.
"""
import types

import engine.analysis.confluence_zone_map as zm


def _snap(price=100.0, n15=20):
    # candles_15m: ATR 계산용(len≥15). high/low/close 단순값.
    c = [types.SimpleNamespace(high=price + 1, low=price - 1, close=price) for _ in range(n15)]
    return types.SimpleNamespace(mark_price=price, candles_15m=c, candles_1h=(), candles_1d=())


def test_cluster_merges_within_tol():
    # 100, 100.3 (tol 0.5 내 병합) → band1; 105 별도 band
    levels = [(100.0, "swing"), (100.3, "fib"), (105.0, "vpvr")]
    bands = zm._cluster(levels, tol=0.5)
    assert len(bands) == 2
    lo, hi, fams, n = bands[0]
    assert lo == 100.0 and hi == 100.3 and n == 2 and set(fams) == {"swing", "fib"}


def test_density_is_family_diversity_not_raw_count():
    # 같은 family(swing) 3개 겹쳐도 density=1 (독립증거 과대평가 차단, 0-A)
    levels = [(100.0, "swing"), (100.1, "swing"), (100.2, "swing")]
    bands = zm._cluster(levels, tol=0.5)
    assert len(bands) == 1
    _lo, _hi, fams, n = bands[0]
    assert n == 3 and len(set(fams)) == 1   # raw 3, density 1


def test_build_zone_map_nearest_and_role(monkeypatch):
    monkeypatch.setattr(zm, "wilder_atr", lambda c, p: 1.0)   # ATR=1
    # 지지 95(swing+fib 겹침=density2), 저항 108(vpvr)
    monkeypatch.setattr(zm, "_collect_levels", lambda s, p: [
        (95.0, "swing"), (95.2, "fib"), (108.0, "vpvr")])
    m = zm.build_zone_map(_snap(price=100.0))
    assert m is not None
    assert m.nearest_support is not None and m.nearest_support.role == "support"
    assert m.nearest_support.density == 2 and set(m.nearest_support.families) == {"swing", "fib"}
    assert m.nearest_resistance is not None and m.nearest_resistance.role == "resistance"
    # dist: support hi=95.2 → (100−95.2)/1 = 4.8; resistance lo=108 → (108−100)/1 = 8.0
    assert m.dist_to_support_atr() == 4.8
    assert m.dist_to_resistance_atr() == 8.0


def test_none_when_no_price_or_atr(monkeypatch):
    assert zm.build_zone_map(_snap(price=0.0)) is None         # price 0
    monkeypatch.setattr(zm, "wilder_atr", lambda c, p: 0.0)    # ATR 0
    assert zm.build_zone_map(_snap(price=100.0)) is None


def test_empty_levels_safe(monkeypatch):
    monkeypatch.setattr(zm, "wilder_atr", lambda c, p: 1.0)
    monkeypatch.setattr(zm, "_collect_levels", lambda s, p: [])
    m = zm.build_zone_map(_snap(price=100.0))
    assert m is not None and m.zones == () and m.nearest_support is None
    assert m.dist_to_support_atr() is None
