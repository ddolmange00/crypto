"""tests/test_levels_new_sources.py — Wave 1 S3 신규 레벨 소스 3종 + tier 라벨.

대상: trade/levels/sources/{trendline,vwap,liquidation}.py + model.tier_for_families.
합성 캔들로 ①trendline 비관통·터치·lookahead ②avwap 산술·anchor 결정론 ③liq 부호·MMR·방향
④tier 매핑. div0·NaN·빈 캔들 엣지 포함.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from config.settings import LIQ_GATE_MMR_BY_SYMBOL_DEFAULT
from engine.risk.risk.liquidation_gate import estimate_isolated_liquidation_price
from trade.levels.model import GradedZone, tier_for_families
from trade.levels.sources.liquidation import LiqCluster, project_liq_clusters
from trade.levels.sources.trendline import Trendline, detect_trendlines
from trade.levels.sources.vwap import AVWAPLevel, compute_anchored_vwaps


def _c(o, h, l, c, v, ts):
    return SimpleNamespace(open=o, high=h, low=l, close=c, volume=v, timestamp=ts)


# ────────────────────────────────────────────────────────────────────────────
# 1. Trendline — 비관통 제약 · 터치 카운트 · lookahead 없음
# ────────────────────────────────────────────────────────────────────────────

def _rising_support_candles(n=48, base=100.0, slope=0.5, period=8, seed_ts=None):
    """상승 지지선: period 마다 저점이 선에 정확히 터치(local min), 그 외 봉은 선 위. 스윙 저점 형성."""
    cs = []
    for i in range(n):
        line = base + slope * i
        if i % period == 0:
            low = line                    # 선에 터치(스윙 저점)
            close = line + 1.0
        else:
            low = line + 2.0 + (i % 3)    # 선 위(비터치)
            close = low + 1.0
        high = max(close, low) + 3.0
        ts = i if seed_ts is None else seed_ts + timedelta(hours=i)
        cs.append(_c(low + 0.5, high, low, close, 100.0 + (i % 4), ts))
    return cs


def test_trendline_non_penetration_and_touches():
    cs = _rising_support_candles()
    tls = detect_trendlines(cs, "1h", atr=2.0)
    sups = [t for t in tls if t.kind == "support"]
    assert sups, "상승 지지 추세선이 검출되어야 한다"
    sup = sups[0]
    # 비관통: 모든 low 가 support 선 값 이상(작은 float eps 허용).
    for i in range(len(cs)):
        assert cs[i].low >= sup.value_at(i) - 1e-6, f"bar {i} low 가 선 아래(관통)"
    # 터치 ≥ min(3) — 계약.
    assert sup.touches >= 3
    assert sup.slope > 0                                   # 상승 지지선
    assert isinstance(sup, Trendline)
    assert sup.n_bars == len(cs)
    # current_value == value_at(마지막 봉) — 현재봉 기준 선값 정합.
    assert sup.current_value == pytest.approx(sup.value_at(len(cs) - 1))


def test_trendline_lookahead_last_bar_not_binding():
    """마지막 봉은 우확인(right-confirmation) 필요 → 피벗 불가. 마지막 봉이 선을 관통하지 않는 한
    마지막 봉 제거가 선(slope/intercept)을 바꾸지 않아야 한다(미래봉 비의존 = lookahead-free)."""
    cs = _rising_support_candles()
    tls_full = [t for t in detect_trendlines(cs, "1h", atr=2.0) if t.kind == "support"]
    tls_trunc = [t for t in detect_trendlines(cs[:-1], "1h", atr=2.0) if t.kind == "support"]
    assert tls_full and tls_trunc
    assert tls_full[0].slope == pytest.approx(tls_trunc[0].slope, rel=1e-9)
    assert tls_full[0].intercept == pytest.approx(tls_trunc[0].intercept, rel=1e-9)


def test_trendline_resistance_mirror():
    """하강 저항선: 고점이 선에 터치(local max), 그 외 봉은 선 아래 → 비관통(선 위)."""
    cs = []
    for i in range(48):
        line = 200.0 - 0.5 * i
        if i % 8 == 0:
            high = line
            close = line - 1.0
        else:
            high = line - 2.0 - (i % 3)
            close = high - 1.0
        low = min(close, high) - 3.0
        cs.append(_c(high - 0.5, high, low, close, 100.0, i))
    tls = detect_trendlines(cs, "1h", atr=2.0)
    res = [t for t in tls if t.kind == "resistance"]
    assert res, "하강 저항 추세선이 검출되어야 한다"
    for i in range(len(cs)):
        assert cs[i].high <= res[0].value_at(i) + 1e-6, f"bar {i} high 가 선 위(관통)"
    assert res[0].slope < 0


def test_trendline_edge_cases():
    assert detect_trendlines([], "1h", 2.0) == []
    assert detect_trendlines(_rising_support_candles(), "1h", 0.0) == []           # atr<=0
    assert detect_trendlines(_rising_support_candles(), "1h", float("nan")) == []  # atr NaN
    assert detect_trendlines(_rising_support_candles(5), "1h", 2.0) == []          # <min_bars
    # 비양수 가격(로그 불가) → fail-soft [].
    bad = _rising_support_candles()
    bad[3] = _c(0.0, 0.0, 0.0, 0.0, 100.0, 3)
    assert detect_trendlines(bad, "1h", 2.0) == []


# ────────────────────────────────────────────────────────────────────────────
# 2. Anchored VWAP — 산술(수계산 대조) · anchor 결정론
# ────────────────────────────────────────────────────────────────────────────

def test_avwap_arithmetic_from_volume_peak():
    """volume_peak anchor 로부터의 AVWAP = Σ(typical×vol)/Σvol 손계산 대조."""
    cs = []
    for i in range(12):
        cs.append(_c(100, 102, 98, 100, 10.0, i))
    # 한 봉에 명확한 최대 거래량 → volume_peak anchor 결정론.
    peak_idx = 7
    cs[peak_idx] = _c(105, 110, 100, 106, 999.0, peak_idx)
    avs = compute_anchored_vwaps(cs, atr=2.0)
    vp = [a for a in avs if a.anchor_kind == "volume_peak"]
    assert len(vp) == 1
    # 손계산: peak_idx..last.
    num = den = 0.0
    for i in range(peak_idx, len(cs)):
        tp = (cs[i].high + cs[i].low + cs[i].close) / 3.0
        num += tp * cs[i].volume
        den += cs[i].volume
    assert vp[0].price == pytest.approx(num / den)
    assert vp[0].anchor_ts == peak_idx
    assert vp[0].bars_since == len(cs) - 1 - peak_idx


def test_avwap_anchor_determinism():
    cs = _rising_support_candles()
    a1 = compute_anchored_vwaps(cs, atr=2.0)
    a2 = compute_anchored_vwaps(cs, atr=2.0)
    assert [(x.anchor_kind, x.price, x.bars_since) for x in a1] == \
           [(x.anchor_kind, x.price, x.bars_since) for x in a2]
    # 스윙 anchor(고/저점)는 oscillating 데이터에서 검출되어야.
    kinds = {a.anchor_kind for a in a1}
    assert "swing_high" in kinds or "swing_low" in kinds


def test_avwap_week_open_anchor_datetime():
    """datetime timestamp → week_open anchor = 월요일 00:00 UTC 첫 봉(deterministic)."""
    start = datetime(2026, 1, 5, tzinfo=timezone.utc)  # 월요일
    cs = [_c(100, 101, 99, 100, 50.0, start + timedelta(days=i)) for i in range(30)]
    avs = compute_anchored_vwaps(cs, atr=1.0)
    wk = [a for a in avs if a.anchor_kind == "week_open"]
    assert wk, "datetime timestamp 에서 week_open anchor 가 잡혀야 한다"
    assert isinstance(wk[0].anchor_ts, datetime)
    assert wk[0].anchor_ts.weekday() == 0             # 월요일


def test_avwap_int_timestamp_no_week_open():
    """int timestamp → 주 경계 판정 불가 → week_open anchor skip(fail-soft, crash 없음)."""
    cs = _rising_support_candles()   # ts = int
    avs = compute_anchored_vwaps(cs, atr=2.0)
    assert all(a.anchor_kind != "week_open" for a in avs)


def test_avwap_edge_cases():
    assert compute_anchored_vwaps([], 2.0) == []
    assert compute_anchored_vwaps([_c(100, 101, 99, 100, 10.0, i) for i in range(5)], 2.0) == []  # <min_bars
    # 전 봉 volume 0 → div0 가드 → 산출 불가([]; volume_peak None + avwap den<=0).
    zero_vol = [_c(100, 101, 99, 100, 0.0, i) for i in range(12)]
    assert compute_anchored_vwaps(zero_vol, 2.0) == []
    # atr<=0 → 스윙 anchor 만 skip, week_open/volume_peak 은 산출(정상 봉).
    cs = [_c(100, 101, 99, 100, 10.0 + i, i) for i in range(12)]
    avs = compute_anchored_vwaps(cs, atr=0.0)
    assert all(a.anchor_kind in ("week_open", "volume_peak") for a in avs)


# ────────────────────────────────────────────────────────────────────────────
# 3. Liquidation — 부호(방향) · MMR 반영 · funding 편향
# ────────────────────────────────────────────────────────────────────────────

def test_liq_direction_signs():
    """long 청산가 < mark(아래), short 청산가 > mark(위)."""
    lc = project_liq_clusters("BTCUSDT", 100.0, open_interest=1000.0, funding_rate=0.0)
    longs = [x for x in lc if x.side == "long"]
    shorts = [x for x in lc if x.side == "short"]
    assert longs and shorts
    assert all(x.price < 100.0 for x in longs)
    assert all(x.price > 100.0 for x in shorts)
    assert all(x.leverage in (5, 10, 25, 50, 100, 125) for x in lc)
    assert all(isinstance(x, LiqCluster) for x in lc)


def test_liq_reuses_project_formula_and_mmr():
    """청산가 = 프로젝트 SSOT estimate_isolated_liquidation_price 재사용(재구현 아님) + 심볼별 MMR."""
    mmr_btc = LIQ_GATE_MMR_BY_SYMBOL_DEFAULT["BTCUSDT"]
    lc = project_liq_clusters("BTCUSDT", 100.0, 1000.0, 0.0)
    for x in lc:
        expected = estimate_isolated_liquidation_price(100.0, x.leverage, x.side, mmr_btc)
        assert x.price == pytest.approx(expected)
    # 미지 심볼 → 보수 폴백 MMR(0.01) ≠ BTC(0.004) → long 청산가 차이(높은 mmr = long liq 더 높음).
    lc_unknown = project_liq_clusters("DOGEUSDT", 100.0, 1000.0, 0.0)
    btc_l5 = [x for x in lc if x.leverage == 5 and x.side == "long"][0].price
    dog_l5 = [x for x in lc_unknown if x.leverage == 5 and x.side == "long"][0].price
    assert dog_l5 > btc_l5


def test_liq_funding_bias_direction():
    """양수 funding(롱 과밀) → 롱청산 weight > 숏청산 weight. 음수는 반대. 0 은 균등."""
    pos = project_liq_clusters("BTCUSDT", 100.0, 1000.0, 0.001)
    neg = project_liq_clusters("BTCUSDT", 100.0, 1000.0, -0.001)
    zero = project_liq_clusters("BTCUSDT", 100.0, 1000.0, 0.0)
    lw = lambda xs: [x.weight for x in xs if x.side == "long"][0]
    sw = lambda xs: [x.weight for x in xs if x.side == "short"][0]
    assert lw(pos) > sw(pos)
    assert lw(neg) < sw(neg)
    assert lw(zero) == pytest.approx(sw(zero))
    assert lw(zero) > 0 and sw(zero) > 0


def test_liq_edge_cases():
    assert project_liq_clusters("BTCUSDT", 0.0, 1000.0, 0.001) == []           # mark<=0
    assert project_liq_clusters("BTCUSDT", float("nan"), 1000.0, 0.0) == []    # mark NaN
    assert project_liq_clusters("BTCUSDT", 100.0, 0.0, 0.001) == []            # OI<=0 (무포지션)
    assert project_liq_clusters("BTCUSDT", 100.0, -5.0, 0.001) == []           # OI<0
    # OI None → 진행(OI 미상, 게이트만) → 클러스터 산출.
    assert project_liq_clusters("BTCUSDT", 100.0, None, 0.001)
    # funding NaN → bias 0(crash 없음, 균등).
    lc = project_liq_clusters("BTCUSDT", 100.0, 1000.0, float("nan"))
    lw = [x.weight for x in lc if x.side == "long"][0]
    sw = [x.weight for x in lc if x.side == "short"][0]
    assert lw == pytest.approx(sw)


# ────────────────────────────────────────────────────────────────────────────
# 4. Tier 매핑 (D2 — swing+fib 혼합 zone → tier 1)
# ────────────────────────────────────────────────────────────────────────────

def test_tier_mapping():
    assert tier_for_families(("swing", "fib")) == 1     # min(T1, T3) = 강한 증거 기준
    assert tier_for_families(("fib",)) == 3
    assert tier_for_families(("vpvr",)) == 2
    assert tier_for_families(("key",)) == 1
    assert tier_for_families(("round",)) == 1
    assert tier_for_families(("vpvr", "fib")) == 2      # min(T2, T3)
    assert tier_for_families(("swing", "vpvr", "fib")) == 1
    assert tier_for_families(("unknown_xyz",)) == 3     # 미지 → 최약(보수)
    assert tier_for_families(()) == 0                   # family 없음 → 미산출


def test_gradedzone_tier_default_and_backward_compat():
    """tier 는 default=0 → 기존 생성부(tier 미지정) 호환. 좌표/기존 필드 불변."""
    z = GradedZone(
        tf="15m", center=100.0, lo=99.5, hi=100.5, role="support",
        prominence_atr=1.0, touch_count=3, volume_at_level=500.0,
        family_density=2, age_bars=5, width_atr=0.5, families=("swing", "fib"), n_levels=3,
    )
    assert z.tier == 0                                   # 미지정 → default
    assert z.density == z.family_density                 # 기존 duck-type 별칭 불변
    z2 = GradedZone(
        tf="15m", center=100.0, lo=99.5, hi=100.5, role="support",
        prominence_atr=1.0, touch_count=3, volume_at_level=500.0,
        family_density=2, age_bars=5, width_atr=0.5, families=("swing", "fib"), n_levels=3,
        tier=tier_for_families(("swing", "fib")),
    )
    assert z2.tier == 1


def test_build_tf_levels_injects_tier():
    """api.build_tf_levels 가 families 기반 tier 를 주입 — z.tier == tier_for_families(z.families)."""
    import random
    from trade.levels.api import build_tf_levels

    random.seed(7)
    cs = []
    p = 100.0
    for i in range(100):
        ch = random.uniform(-0.6, 0.6)
        o = p
        c = max(0.01, p + ch)
        h = max(o, c) + random.uniform(0, 0.3)
        l = max(0.01, min(o, c) - random.uniform(0, 0.3))
        cs.append(_c(o, h, l, c, random.uniform(50, 150), i))
        p = c
    tl = build_tf_levels(cs, "15m", 100.0)
    assert tl is not None
    zones = list(tl.supports) + list(tl.resistances)
    assert zones
    for z in zones:
        assert z.tier == tier_for_families(z.families)
        assert z.tier in (1, 2, 3)                       # 정상 zone 은 항상 등급 라벨 보유
