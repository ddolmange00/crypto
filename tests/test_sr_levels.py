"""tests/test_sr_levels.py — B1 TF-aware strength-graded S/R 생산자 (ENTRY_CORE_REBUILD §2)."""
from __future__ import annotations

import random
from types import SimpleNamespace

import pytest

from engine.observe.analysis.sr_levels import (
    GradedZone, SRLevelMap, build_sr_map, build_tf_levels, select_style_sr,
)


def _candles(n, base, vol, seed=0):
    random.seed(seed)
    cs = []
    p = base
    for i in range(n):
        ch = random.uniform(-vol, vol)
        o = p
        c = max(0.01, p + ch)
        h = max(o, c) + random.uniform(0, vol * 0.5)
        l = max(0.01, min(o, c) - random.uniform(0, vol * 0.5))
        cs.append(SimpleNamespace(open=o, high=h, low=l, close=c,
                                  volume=random.uniform(50, 150), timestamp=i))
        p = c
    return cs


def _snap(mark=100.0):
    return SimpleNamespace(
        symbol="TESTUSDT", mark_price=mark,
        candles_1m=_candles(120, mark, 0.15, 1), candles_3m=_candles(120, mark, 0.3, 2),
        candles_5m=_candles(120, mark, 0.4, 3), candles_15m=_candles(100, mark, 0.6, 4),
        candles_30m=_candles(100, mark, 0.9, 5), candles_1h=_candles(100, mark, 1.2, 6),
        candles_4h=_candles(100, mark, 2.5, 7), candles_1d=_candles(60, mark, 4.0, 8),
        candles_1w=_candles(60, mark, 7.0, 9), candles_1mo=_candles(36, mark, 12.0, 10),
    )


def test_build_tf_levels_basic():
    tl = build_tf_levels(_candles(100, 100.0, 0.6, 4), "15m", 100.0)
    assert tl is not None
    assert tl.tf == "15m" and tl.atr > 0
    assert tl.supports or tl.resistances
    for z in tl.supports + tl.resistances:
        assert isinstance(z, GradedZone)
        assert z.lo <= z.center <= z.hi
        assert z.prominence_atr >= 0 and z.touch_count >= 0
        assert z.family_density == len(z.families) >= 1
        assert z.role in ("support", "resistance", "straddle")


def test_insufficient_candles_returns_none():
    assert build_tf_levels([], "15m", 100.0) is None
    assert build_tf_levels(_candles(10, 100, 0.5), "15m", 100.0) is None  # <15
    assert build_tf_levels(_candles(100, 100, 0.5), "15m", 0.0) is None   # mark<=0


def test_per_tf_tol_scales_with_atr():
    """TF별 tol = k×ATR_of_TF — 큰 TF 일수록 band 가 넓다(단일 15m-ATR 폐기 검증)."""
    snap = _snap()
    m = build_sr_map(snap)
    assert m is not None
    a15 = m.by_tf["15m"].atr
    a4h = m.by_tf["4h"].atr
    assert a4h > a15  # 상위 TF ATR 가 더 큼 → tol 더 큼(과병합/과분할 아닌 TF-적정)


def test_straddle_band_routed_one_side():
    """P0b(2026-06-15): 한 zone 은 supports·resistances 중 *한쪽만*(center 단일 라우팅).
    구 straddle 이중계상(양쪽 노출)이 select_style_sr 를 SUP==RES 로 퇴화시키던 것 폐기.
    라우팅 규칙: center<mark=지지 / center>=mark=저항 (select_directional_sr 와 동일)."""
    snap = _snap(mark=100.0)
    m = build_sr_map(snap)
    assert m is not None and m.by_tf
    for tf, tl in m.by_tf.items():
        sup_ids = {id(z) for z in tl.supports}
        res_ids = {id(z) for z in tl.resistances}
        assert sup_ids.isdisjoint(res_ids), f"{tf}: 한 zone 이 양쪽 리스트에(이중계상 잔존)"
        for z in tl.supports:
            assert z.center < snap.mark_price, f"{tf}: support 인데 center>=mark"
        for z in tl.resistances:
            assert z.center >= snap.mark_price, f"{tf}: resistance 인데 center<mark"


def test_select_style_sr_uses_only_style_tfs():
    snap = _snap()
    m = build_sr_map(snap)
    from engine.execute.execution.trade_style_policy import get_style_spec
    for style, expect in (("scalp", {"1m", "5m", "15m"}),
                          ("day", {"15m", "1h"}),
                          ("swing", {"4h", "1d", "1w"})):
        spec = get_style_spec(style)
        ssr = select_style_sr(m, spec.sr_tfs, snap.mark_price)
        assert set(ssr.tfs).issubset(expect)
        # 선택된 zone 의 TF 가 스타일 참조 TF 안
        if ssr.nearest_support:
            assert ssr.nearest_support.tf in expect
        if ssr.nearest_resistance:
            assert ssr.nearest_resistance.tf in expect


def test_swing_and_scalp_get_different_tf_coords():
    """재설계 핵심: scalp 와 swing 이 *다른 TF* 좌표를 받아야 함(merged 1h blind 해소)."""
    snap = _snap()
    m = build_sr_map(snap)
    from engine.execute.execution.trade_style_policy import get_style_spec
    scalp = select_style_sr(m, get_style_spec("scalp").sr_tfs, snap.mark_price)
    swing = select_style_sr(m, get_style_spec("swing").sr_tfs, snap.mark_price)
    # scalp 은 저 TF(1m/5m/15m), swing 은 고 TF(4h/1d/1w) 에서 선택
    if scalp.nearest_support and swing.nearest_support:
        assert scalp.nearest_support.tf in ("1m", "5m", "15m")
        assert swing.nearest_support.tf in ("4h", "1d", "1w")


def test_build_sr_map_mark_guard():
    assert build_sr_map(SimpleNamespace(mark_price=0.0)) is None
    m = build_sr_map(_snap())
    assert isinstance(m, SRLevelMap) and m.current_price == 100.0


def test_gradedzone_density_alias():
    """B3b S3: GradedZone.density == family_density (compute_expected_net_r duck-type 호환, silent 0 차단)."""
    z = GradedZone(tf="1h", center=100, lo=99, hi=101, role="resistance", prominence_atr=1.0,
                   touch_count=3, volume_at_level=50.0, family_density=4, age_bars=1,
                   width_atr=0.2, families=("swing", "vpvr", "fib", "key"), n_levels=4)
    assert z.density == 4 == z.family_density


def _mk_gz(tf, lo, hi, mark, dens=2):
    role = "support" if hi < mark else ("resistance" if lo > mark else "straddle")
    return GradedZone(tf=tf, center=(lo + hi) / 2.0, lo=lo, hi=hi, role=role, prominence_atr=1.0,
                      touch_count=2, volume_at_level=10.0, family_density=dens, age_bars=1,
                      width_atr=0.2, families=("swing",) * dens, n_levels=dens)


def _mk_srmap(mark, zones, tf="1h", atr=2.0):
    from engine.observe.analysis.sr_levels import TFLevels
    sup = [z for z in zones if z.lo < mark]
    res = [z for z in zones if z.hi > mark]
    return SRLevelMap(current_price=mark, by_tf={tf: TFLevels(tf=tf, atr=atr,
                      supports=tuple(sup), resistances=tuple(res))})


def test_directional_sr_no_inversion_when_price_in_band():
    """B4: 가격이 band 안(straddle)이어도 방향성 선택은 지지<mark<저항 보장(역전/겹침 차단)."""
    from engine.observe.analysis.sr_levels import select_directional_sr
    mark = 99.0
    # straddle [98,102](center 100>99→저항쪽) + 명확 지지 [95,97] + 명확 저항 [105,107]
    sm = _mk_srmap(mark, [_mk_gz("1h", 98, 102, mark), _mk_gz("1h", 95, 97, mark),
                          _mk_gz("1h", 105, 107, mark)])
    d = select_directional_sr(sm, ("1h",), mark)
    assert d.nearest_support is not None and d.nearest_support.center < mark   # 95~97 → 96
    assert d.nearest_resistance is not None and d.nearest_resistance.center > mark  # straddle center 100
    assert d.nearest_support is not d.nearest_resistance   # 겹침 없음


def test_directional_vs_style_straddle_difference():
    """selector robustness — *수동 이중계상* map(레거시 degenerate 입력) 에서의 동작 차이.
    ⚠️ P0b(2026-06-15) 이후 build_tf_levels 는 center 단일 라우팅이라 이런 이중계상 map 을 *생산하지
    않는다*. 이 테스트는 _mk_srmap 이 인위로 양쪽에 넣은 입력에 대해 select_style_sr(경계기준)는
    같은 straddle 을 양쪽으로, select_directional_sr(center기준)는 한쪽만 주는 selector 차이만 검증."""
    from engine.observe.analysis.sr_levels import select_style_sr, select_directional_sr
    mark = 100.0
    sm = _mk_srmap(mark, [_mk_gz("1h", 98, 103, mark)])  # 수동 이중계상: 유일 band = straddle(center 100.5>100)
    style = select_style_sr(sm, ("1h",), mark)
    direc = select_directional_sr(sm, ("1h",), mark)
    # style: straddle 이 양쪽(같은 band) → 지지·저항 동일 객체(겹침)
    assert style.nearest_support is style.nearest_resistance
    # directional: center 100.5>100 → 저항만, 지지 None(겹침 없음)
    assert direc.nearest_resistance is not None and direc.nearest_support is None


def test_select_style_sr_squeeze_reject():
    """squeeze(2026-06-16 fee-relative): gap(=진입~TP gross reward)이 fee_floor(0.16%=2×왕복taker fee)
    이하면 무공간(fee 후 -EV) → 양방향 후보 박탈. gap>floor 은 정상 공급. 구 0.4%-of-mark(TF-blind) 폐기."""
    mark = 100.0  # fee_floor = 2.0×(2×0.0004)×100 = 0.16
    # squeeze: sup.hi 99.95 ↔ res.lo 100.05 → gap 0.1 < floor 0.16 (fee 후 -EV)
    sq = select_style_sr(_mk_srmap(mark, [_mk_gz("1h", 98.0, 99.95, mark),
                                          _mk_gz("1h", 100.05, 102.0, mark)]), ("1h",), mark)
    assert sq.nearest_support is None and sq.nearest_resistance is None
    # 정상: gap 0.2(>0.16) → 공급 복구(구 0.4% 면 이것도 부당거부했음 = scalp 사멸 근본)
    ok = select_style_sr(_mk_srmap(mark, [_mk_gz("1h", 98.0, 99.9, mark),
                                          _mk_gz("1h", 100.1, 102.0, mark)]), ("1h",), mark)
    assert ok.nearest_support is not None and ok.nearest_resistance is not None


def test_squeeze_tol_tracks_fee_rate_ssot(monkeypatch):
    """[Codex S1] squeeze_tol 이 FEE_RATE env(settings.fee_rate SSOT)를 추종 — room 과 동일 fee floor."""
    from engine.observe.analysis import sr_levels as _sr
    base = _sr._squeeze_tol(100.0)              # 기본 fee 0.0004 → 0.16
    assert abs(base - 0.16) < 1e-9
    monkeypatch.setenv("FEE_RATE", "0.0008")    # fee 2배 → squeeze floor 2배(0.32)
    assert abs(_sr._squeeze_tol(100.0) - 0.32) < 1e-9
    monkeypatch.setenv("FEE_RATE", "bad")       # invalid → fallback 0.0004 → 0.16
    assert abs(_sr._squeeze_tol(100.0) - 0.16) < 1e-9


def test_squeeze_fee_k_env_override(monkeypatch):
    """CRYPTO_SR_SQUEEZE_FEE_K 로 fee_floor 배수 조정(도리#6 수치만). gap 2.0: 기본(floor 0.16)→공급, K=30(floor 2.4)→reject."""
    mark = 100.0
    sm = _mk_srmap(mark, [_mk_gz("1h", 95.0, 99.0, mark), _mk_gz("1h", 101.0, 105.0, mark)])  # gap 2.0
    assert select_style_sr(sm, ("1h",), mark).nearest_support is not None          # floor 0.16 → 공급
    monkeypatch.setenv("CRYPTO_SR_SQUEEZE_FEE_K", "30")                            # floor=30×0.0008×100=2.4
    assert select_style_sr(sm, ("1h",), mark).nearest_support is None              # gap 2.0<2.4 → reject


def test_select_significant_sr_ranks_by_prominence():
    """표시용 select_significant_sr: nearest(미세스윙)가 아니라 prominence 상위 *구조* 레벨을 뽑는다.
    대표님 지적 — 표시가 가장 약한 최근접만 그려 HTF 구조가 숨던 것 해소."""
    from engine.observe.analysis.sr_levels import select_significant_sr, select_directional_sr
    mark = 100.0
    # 지지 후보: 가까운 약한 것(99.5, prom 0.5) vs 먼 강한 것(96, prom 12). reach 안.
    weak_near = _mk_gz_prom("1h", 99.4, 99.6, mark, prom=0.5)
    strong_far = _mk_gz_prom("1h", 95.8, 96.2, mark, prom=12.0)
    res = _mk_gz_prom("1h", 102, 103, mark, prom=8.0)
    sm = _mk_srmap(mark, [weak_near, strong_far, res], atr=2.0)
    sig = select_significant_sr(sm, ("1h",), mark, top_n=1, reach_atr_mult=8.0)
    direc = select_directional_sr(sm, ("1h",), mark)
    # significant = 강한 먼 지지(96), nearest = 약한 가까운 지지(99.5)
    assert sig["supports"][0].center == strong_far.center
    assert direc.nearest_support.center == weak_near.center
    assert sig["supports"][0].center != direc.nearest_support.center  # 둘이 다름 = 뭉침 해소


def test_select_significant_sr_reach_excludes_extreme():
    """reach(×ATR_TF) 밖 극단(1d 연중고가류)은 제외 — 도달권 내 강한 것만."""
    from engine.observe.analysis.sr_levels import select_significant_sr
    mark = 100.0
    near_strong = _mk_gz_prom("1d", 95, 96, mark, prom=10.0)   # -4%, reach 안(8×ATR=16 @atr2)
    extreme = _mk_gz_prom("1d", 70, 71, mark, prom=20.0)       # -29%, reach 밖(>16)
    sm = _mk_srmap(mark, [near_strong, extreme], tf="1d", atr=2.0)
    sig = select_significant_sr(sm, ("1d",), mark, top_n=2, reach_atr_mult=8.0)
    centers = [z.center for z in sig["supports"]]
    assert near_strong.center in centers
    assert extreme.center not in centers   # prom 더 높아도 reach 밖이라 제외


def _mk_gz_prom(tf, lo, hi, mark, prom):
    role = "support" if hi < mark else ("resistance" if lo > mark else "straddle")
    return GradedZone(tf=tf, center=(lo + hi) / 2.0, lo=float(lo), hi=float(hi), role=role,
                      prominence_atr=float(prom), touch_count=2, volume_at_level=10.0,
                      family_density=1, age_bars=1, width_atr=0.3, families=("swing",), n_levels=1)


def test_cluster_chain_merge_capped():
    """⭐핵심 결함 회귀핀(2026-06-15): _cluster 가 인접 레벨을 무한 사슬병합(megaband)하지 않는다.
    구 single-linkage(`price-hi<=tol` 단독)는 각 gap 만 tol 이내면 끝없이 병합 → 고-ATR TF 에서
    가격의 60~120% 광폭밴드(BTC 1w 등). 누적폭 max_width 하드캡이 사슬을 물리적으로 끊는다."""
    from engine.observe.analysis.sr_levels import _cluster
    merge_tol, max_width = 1.0, 3.0
    # gap 0.9(<=merge_tol)로 촘촘한 21레벨 — 구 알고리즘은 한 밴드(폭 18)로 사슬병합.
    levels = [(float(i) * 0.9, "swing", 1.0) for i in range(21)]
    bands = _cluster(levels, merge_tol, max_width)
    assert all((hi - lo) <= max_width + 1e-9 for lo, hi, *_ in bands), "밴드폭이 max_width 초과(사슬병합)"
    assert len(bands) >= 6, "사슬병합 차단 실패 — 단일/소수 megaband 로 collapse"


def test_build_tf_levels_band_width_bounded():
    """validation #3: 실 캔들에서도 밴드폭(width_atr)이 max_width(_MAX_BAND_WIDTH_ATR) 이내.
    chain-merge 가 megaband 를 만들면 width_atr 가 폭증(BTC 15m 라이브 10.9ATR 이던 결함)."""
    from engine.observe.analysis.sr_levels import _MAX_BAND_WIDTH_ATR
    cs = _candles(300, 100.0, 1.5, seed=7)
    tl = build_tf_levels(cs, "1h", cs[-1].close)
    assert tl is not None
    for z in tuple(tl.supports) + tuple(tl.resistances):
        assert z.width_atr <= _MAX_BAND_WIDTH_ATR + 1e-6, f"width_atr={z.width_atr} > cap"


def test_fib_golden_pocket_is_property_not_method():
    """1-e (2026-07-05): golden_pocket_low/high 는 @property(호출 아님).
    구판 sr_levels._raw_aux_levels 가 fib.golden_pocket_low() 로 float 을 호출 → TypeError →
    except:pass 에 삼켜져 fib 계열이 SR aux 에 영영 미기여하던 결함 lock. 메서드로 되돌리면 실패."""
    from engine.observe.analysis.fibonacci import FibonacciLevels
    fl = FibonacciLevels(
        direction="uptrend", swing_low=95.0, swing_high=105.0,
        swing_low_idx=0, swing_high_idx=5,
        levels={0.5: 100.0, 0.618: 99.0}, extensions={},
        current_price=99.5, in_golden_pocket=True,
    )
    assert isinstance(fl.golden_pocket_low, float) and not callable(fl.golden_pocket_low)
    assert fl.golden_pocket_low == 99.0 and fl.golden_pocket_high == 100.0


def test_raw_aux_levels_emits_fib_family(monkeypatch):
    """1-e (2026-07-05): fib golden pocket 이 실제로 SR aux 레벨('fib' family)로 유입되는지 lock.
    property 오호출 회귀(fib 계열 silent drop) 재발 방지."""
    import engine.observe.analysis.fibonacci as fibmod
    from engine.observe.analysis.sr_levels import _raw_aux_levels

    fl = fibmod.FibonacciLevels(
        direction="uptrend", swing_low=95.0, swing_high=105.0,
        swing_low_idx=0, swing_high_idx=5,
        levels={0.5: 100.0, 0.618: 99.0}, extensions={},
        current_price=99.5, in_golden_pocket=True,
    )
    monkeypatch.setattr(fibmod, "detect_fib_levels", lambda *a, **k: fl)
    out = _raw_aux_levels(_candles(30, 100.0, 0.4, seed=3), "5m", 100.0)
    fib_prices = sorted(p for (p, fam, _) in out if fam == "fib")
    assert fib_prices == [99.0, 100.0], f"fib 계열 미유입/오유입: {out}"
