"""zone_score S1 (raw feature 정규화) 테스트.

[S/R Zone 점수엔진 재설계 2026-06-15] 박사패널 연구 기반. 본 S1 = GradedZone 6 raw feature →
정규화 [0,1] (가중합/등급 없음 — S3 이후). 검증: 정규화 단조성·역U·지수감쇠·micro floor·결측 None·clamp.
"""
from __future__ import annotations

import math

from engine.observe.analysis.sr_levels import GradedZone
from engine.observe.analysis import zone_score as zs


def _zone(*, tf="1h", center=100.0, prominence_atr=1.0, touch_count=2, volume_at_level=1000.0,
          family_density=2, age_bars=5, width_atr=0.3) -> GradedZone:
    return GradedZone(
        tf=tf, center=center, lo=center - 1.0, hi=center + 1.0, role="support",
        prominence_atr=prominence_atr, touch_count=touch_count,
        volume_at_level=volume_at_level, family_density=family_density,
        age_bars=age_bars, width_atr=width_atr, families=("swing",), n_levels=1,
    )


# ── prominence (임계앵커 + micro floor) ───────────────────────────────────────
def test_prominence_anchor_monotonic():
    """1×ATR≈0.5, 2×ATR=1.0, 단조증가."""
    f1 = zs.compute_zone_features(_zone(prominence_atr=1.0)).pivot_prominence
    f2 = zs.compute_zone_features(_zone(prominence_atr=2.0)).pivot_prominence
    assert abs(f1 - 0.5) < 1e-9          # 1×ATR = 0.5 앵커
    assert f2 == 1.0                      # 2×ATR = 1.0
    assert f1 < f2


def test_prominence_micro_floor_damped():
    """0.5×ATR 미만 micro-pivot 은 감쇠(×0.3)."""
    micro = zs.compute_zone_features(_zone(prominence_atr=0.3)).pivot_prominence
    normal = zs.compute_zone_features(_zone(prominence_atr=1.0)).pivot_prominence
    # 0.3/2.0=0.15 → ×0.3 = 0.045
    assert micro < 0.1
    assert micro < normal


def test_prominence_clamps_at_1():
    assert zs.compute_zone_features(_zone(prominence_atr=10.0)).pivot_prominence == 1.0


# ── retest 역U 곡선 ───────────────────────────────────────────────────────────
def test_retest_inverted_u_peak_at_3():
    """역U: 3회 peak, 5회 < 3회 (흡수역설)."""
    vals = {n: zs.compute_zone_features(_zone(touch_count=n)).retest for n in range(7)}
    assert vals[3] == 1.0                 # peak
    assert vals[1] < vals[2] < vals[3]    # 상승부 단조
    assert vals[5] < vals[3]              # 과테스트 감쇠
    assert vals[3] > vals[4] > vals[5]    # 하강부 단조


def test_retest_overtest_6plus():
    assert zs.compute_zone_features(_zone(touch_count=8)).retest == zs._TOUCH_OVERTEST


# ── family diversity ──────────────────────────────────────────────────────────
def test_family_diversity_normalized():
    assert zs.compute_zone_features(_zone(family_density=5)).family_diversity == 1.0
    assert zs.compute_zone_features(_zone(family_density=1)).family_diversity == 0.2
    # 5 초과는 clamp
    assert zs.compute_zone_features(_zone(family_density=9)).family_diversity == 1.0


# ── recency 지수감쇠 ──────────────────────────────────────────────────────────
def test_recency_decay_monotonic_and_floor():
    """age↑ → recency↓, floor 0.2."""
    fresh = zs.compute_zone_features(_zone(age_bars=0, tf="1h")).recency
    old = zs.compute_zone_features(_zone(age_bars=200, tf="1h")).recency
    assert fresh == 1.0                    # age 0 = exp(0) = 1
    assert old == zs._RECENCY_FLOOR        # 충분히 오래 = floor
    mid = zs.compute_zone_features(_zone(age_bars=72, tf="1h")).recency
    assert old <= mid < fresh              # 단조


def test_recency_tau_differs_by_tf():
    """같은 age 라도 LTF(빠른 감쇠) < HTF(느린 감쇠)."""
    age = 48
    ltf = zs.compute_zone_features(_zone(age_bars=age, tf="15m")).recency  # τ=48
    htf = zs.compute_zone_features(_zone(age_bars=age, tf="1h")).recency   # τ=72
    assert ltf < htf                       # 15m 가 더 많이 감쇠


# ── width precision ───────────────────────────────────────────────────────────
def test_width_precision_inverse():
    """좁을수록 1, _WIDTH_REF_ATR 이상이면 0."""
    narrow = zs.compute_zone_features(_zone(width_atr=0.1)).width_precision
    wide = zs.compute_zone_features(_zone(width_atr=1.0)).width_precision
    assert narrow > wide
    assert wide == 0.0                     # 1.0 = ref → 0
    assert zs.compute_zone_features(_zone(width_atr=2.0)).width_precision == 0.0  # clamp


# ── volume (vol_ref 필요, 없으면 None) ────────────────────────────────────────
def test_volume_none_without_ref():
    f = zs.compute_zone_features(_zone(volume_at_level=5000.0))
    assert f.volume_at_level is None       # vol_ref 미제공 → None
    assert "zf_volume_at_level" not in f.as_observe_dict()  # 결측 키 미기록


def test_volume_normalized_with_ref():
    f = zs.compute_zone_features(_zone(volume_at_level=5000.0), vol_ref=2500.0)
    assert f.volume_at_level is not None
    assert 0.0 <= f.volume_at_level <= 1.0
    assert "zf_volume_at_level" in f.as_observe_dict()


def test_volume_2x_ref_anchors_at_1():
    """Codex S2 회귀: v=2×vol_ref → 1.0 (SSOT 2×극단 앵커)."""
    f = zs.compute_zone_features(_zone(volume_at_level=2000.0), vol_ref=1000.0)
    assert abs(f.volume_at_level - 1.0) < 1e-9
    # v=0 → 0
    f0 = zs.compute_zone_features(_zone(volume_at_level=0.0), vol_ref=1000.0)
    assert f0.volume_at_level == 0.0


def test_volume_nan_returns_none():
    f = zs.compute_zone_features(_zone(volume_at_level=float("nan")), vol_ref=1000.0)
    assert f.volume_at_level is None


# ── 전 feature [0,1] clamp + observe dict ─────────────────────────────────────
def test_all_features_in_range():
    f = zs.compute_zone_features(_zone(), vol_ref=1000.0)
    for k, v in f.as_observe_dict().items():
        assert 0.0 <= v <= 1.0, f"{k}={v} out of [0,1]"


def test_observe_dict_keys():
    f = zs.compute_zone_features(_zone(), vol_ref=1000.0)
    d = f.as_observe_dict()
    for k in ("zf_pivot_prominence", "zf_retest", "zf_family_diversity",
              "zf_recency", "zf_width_precision", "zf_volume_at_level"):
        assert k in d


# ── NaN / 결측 안전 ───────────────────────────────────────────────────────────
def test_nan_safe():
    f = zs.compute_zone_features(_zone(prominence_atr=float("nan"), width_atr=float("nan")))
    assert f.pivot_prominence == 0.0
    assert f.width_precision == 0.0   # Codex S2: NaN width → 중립 0(max precision 1.0 으로 새던 것 차단)


def test_graded_zone_not_mutated():
    """GradedZone(frozen) 미변경 — 순수 함수."""
    z = _zone(prominence_atr=1.5, touch_count=3)
    zs.compute_zone_features(z, vol_ref=1000.0)
    assert z.prominence_atr == 1.5 and z.touch_count == 3   # 불변


# ── S1-rest: VP/VWAP/EMA proximity (ctx) ──────────────────────────────────────
def test_proximity_none_without_ctx():
    """ctx 없으면 proximity feature 전부 None (S1 backward-compat)."""
    f = zs.compute_zone_features(_zone(), vol_ref=1000.0)
    assert f.vp_proximity is None and f.vwap_proximity is None and f.ema_proximity is None
    d = f.as_observe_dict()
    assert "zf_vp_proximity" not in d and "zf_vwap_proximity" not in d


def test_vp_proximity_poc_strongest():
    """zone.center==POC → vp_proximity=1.0 (거리 0). 멀면 감쇠."""
    ctx_at = zs.ZoneScoreContext(atr=1.0, poc=100.0, vah=110.0, val=90.0)
    near = zs.compute_zone_features(_zone(center=100.0), ctx=ctx_at).vp_proximity
    far = zs.compute_zone_features(_zone(center=105.0), ctx=ctx_at).vp_proximity
    assert abs(near - 1.0) < 1e-9          # center==POC, dist 0
    assert far < near


def test_vp_va_weaker_than_poc():
    """VAH 근접(×0.7) < POC 근접(×1.0) 같은 거리."""
    # center=110 == VAH (dist 0 to VAH=0.7), POC=100 (dist 10 → 작음)
    ctx = zs.ZoneScoreContext(atr=1.0, poc=100.0, vah=110.0, val=90.0)
    f = zs.compute_zone_features(_zone(center=110.0), ctx=ctx).vp_proximity
    assert abs(f - 0.7) < 1e-9             # VAH 정확 위, ×0.7


def test_vwap_proximity():
    ctx = zs.ZoneScoreContext(atr=1.0, vwap=100.0)
    f = zs.compute_zone_features(_zone(center=100.0), ctx=ctx)
    assert abs(f.vwap_proximity - 1.0) < 1e-9
    # vwap 결측 → None
    f2 = zs.compute_zone_features(_zone(center=100.0), ctx=zs.ZoneScoreContext(atr=1.0))
    assert f2.vwap_proximity is None


def test_ema_period_hierarchy():
    """EMA200(×1.0) > EMA20(×0.70) 같은 거리(둘 다 center)."""
    ctx200 = zs.ZoneScoreContext(atr=1.0, emas=((200, 100.0),))
    ctx20 = zs.ZoneScoreContext(atr=1.0, emas=((20, 100.0),))
    f200 = zs.compute_zone_features(_zone(center=100.0), ctx=ctx200).ema_proximity
    f20 = zs.compute_zone_features(_zone(center=100.0), ctx=ctx20).ema_proximity
    assert abs(f200 - 1.0) < 1e-9          # 200, dist 0, ×1.0
    assert abs(f20 - 0.70) < 1e-9          # 20, dist 0, ×0.70
    assert f200 > f20


def test_ema_proximity_none_empty():
    f = zs.compute_zone_features(_zone(center=100.0), ctx=zs.ZoneScoreContext(atr=1.0, emas=()))
    assert f.ema_proximity is None


def test_proximity_atr_zero_none():
    """atr≤0 → proximity 전부 None(척도 무효)."""
    ctx = zs.ZoneScoreContext(atr=0.0, poc=100.0, vwap=100.0, emas=((200, 100.0),))
    f = zs.compute_zone_features(_zone(center=100.0), ctx=ctx)
    assert f.vp_proximity is None and f.vwap_proximity is None and f.ema_proximity is None


def test_proximity_in_observe_dict():
    ctx = zs.ZoneScoreContext(atr=1.0, poc=100.0, vwap=100.0, emas=((200, 100.0),))
    d = zs.compute_zone_features(_zone(center=100.0), vol_ref=1000.0, ctx=ctx).as_observe_dict()
    for k in ("zf_vp_proximity", "zf_vwap_proximity", "zf_ema_proximity"):
        assert k in d and 0.0 <= d[k] <= 1.0


# ══════════════════════════════════════════════════════════════════════════════
# S3 (slice B) — ZoneStrength 결합 (§4.1, 박사패널 교정 반영)
# ══════════════════════════════════════════════════════════════════════════════
from engine.observe.analysis.zone_score import (  # noqa: E402
    ZoneFeatures, ZoneStrength, compute_zone_strength, grade_zones, _noisy_or,
)


def _feat(**kw) -> ZoneFeatures:
    base = dict(tf="1h", pivot_prominence=0.5, retest=0.75, volume_at_level=0.6,
                family_diversity=0.4, recency=0.8, width_precision=0.5,
                vp_proximity=None, vwap_proximity=None, ema_proximity=None)
    base.update(kw)
    return ZoneFeatures(**base)


# ── noisy-OR (볼륨족 결합) ──────────────────────────────────────────────────
def test_noisy_or_combines_present():
    # 1-(1-.6)(1-.5)=1-.2=.8
    assert _noisy_or(0.6, 0.5) == 0.8
    assert _noisy_or(0.6, None) == 0.6     # 1개만 present
    assert _noisy_or(None, None) is None    # 전부 결측
    assert _noisy_or(0.0, 0.0) == 0.0


# ── honest-cap (결측 볼륨이 약 feature 승격 안 함) ────────────────────────────
def test_missing_volume_honest_cap_not_renorm():
    """볼륨 결측(vol_at_level·vp 둘 다 None) → q_base 는 full Σw 로 나눠 ≤0.65 (재정규화 승격 차단)."""
    full = compute_zone_strength(_feat(volume_at_level=0.9, retest=1.0, pivot_prominence=1.0, recency=1.0))
    novol = compute_zone_strength(_feat(volume_at_level=None, vp_proximity=None,
                                        retest=1.0, pivot_prominence=1.0, recency=1.0))
    # 볼륨 빠지면 0.35 가중 손실 → q_base 최대 0.65 (재정규화면 1.0 이 됐을 것)
    assert novol.q_base <= 0.65 + 1e-9
    assert novol.coverage == 0.65         # (0.25+0.20+0.20)/1.0
    assert full.coverage == 1.0
    assert novol.q_base < full.q_base      # 결측이 점수를 정직하게 깎음(승격 아님)


def test_full_coverage_when_all_present():
    z = compute_zone_strength(_feat())
    assert z.coverage == 1.0


# ── confluence multiplier ────────────────────────────────────────────────────
def test_confluence_multiplier_raises_strength():
    no_conf = compute_zone_strength(_feat(family_diversity=0.0, vwap_proximity=None, ema_proximity=None))
    hi_conf = compute_zone_strength(_feat(family_diversity=1.0, vwap_proximity=0.9, ema_proximity=0.8))
    assert hi_conf.s_conf > no_conf.s_conf
    assert hi_conf.strength > no_conf.strength    # 곱셈 magnet


def test_family_confluence_sqrt_neff_rewards_distinct_families():
    one = compute_zone_strength(_feat(family_diversity=0.8, vwap_proximity=None, ema_proximity=None))
    three = compute_zone_strength(_feat(family_diversity=0.8, vwap_proximity=0.8, ema_proximity=0.8))
    # 3 직교 family → √N_eff 더 큼 → family_confluence 더 큼
    assert three.family_confluence > one.family_confluence


def test_orthogonal_deriv_vnode_families_grow_confluence():
    """R-4/R-4b (③ 직교 family, SR_OBSERVE_REDESIGN G3): deriv(liq_proximity)·vnode(hvn_score) 가
    family confluence 에 기여 + n_fam 늘려 √N_eff 증가. OHLC 파생과 직교라 √br_eff 가 실제로 자란다
    (R-3 AUC≈0.49 변별無 치료의 핵심). 누가 fam_q 에서 deriv/vnode 를 빼면 G3 회귀 → 이 테스트가 가드."""
    struct_only = compute_zone_strength(_feat(
        family_diversity=0.8, vwap_proximity=None, ema_proximity=None,
        liq_proximity=None, hvn_score=None))
    plus_deriv = compute_zone_strength(_feat(
        family_diversity=0.8, vwap_proximity=None, ema_proximity=None,
        liq_proximity=0.8, hvn_score=None))
    all_five = compute_zone_strength(_feat(
        family_diversity=0.8, vwap_proximity=0.8, ema_proximity=0.8,
        liq_proximity=0.8, hvn_score=0.8))
    # 직교 deriv family 추가 → n_fam 1→2 → √br_eff↑ → family_confluence↑
    assert plus_deriv.family_confluence > struct_only.family_confluence
    # struct/value/dyn/deriv/vnode 5 family 전부 → 최대 √N_eff
    assert all_five.family_confluence > plus_deriv.family_confluence


def test_orthogonal_family_features_emit_to_observe_dict():
    """deriv/vnode feature 가 observe dict 에 emit(소비=observe record; 회귀 시 측정 누락 가드)."""
    d = _feat(liq_proximity=0.7, hvn_score=0.6).as_observe_dict()
    assert d.get("zf_liq_proximity") == 0.7


# ── approach_mod / mtf 주입 (클램프·가드) ────────────────────────────────────
def test_approach_mod_clamped():
    base = compute_zone_strength(_feat()).strength
    panic = compute_zone_strength(_feat(), approach_mod=-0.20).strength
    orderly = compute_zone_strength(_feat(), approach_mod=0.15).strength
    assert panic < base < orderly
    # 클램프: ±0.5 초과 입력도 [0.5,1.5] mult 안에서만
    extreme = compute_zone_strength(_feat(), approach_mod=10.0).strength
    assert extreme == compute_zone_strength(_feat(), approach_mod=0.5).strength


def test_mtf_mult_guard():
    base = compute_zone_strength(_feat()).strength
    assert compute_zone_strength(_feat(), mtf_zone_mult=0.0).strength == base   # ≤0 → 1.0
    assert compute_zone_strength(_feat(), mtf_zone_mult=float("nan")).strength == base
    assert compute_zone_strength(_feat(), mtf_zone_mult=1.5).strength > base


def test_strength_nan_safe():
    z = compute_zone_strength(_feat(), approach_mod=float("nan"), mtf_zone_mult=float("inf"))
    assert math.isfinite(z.strength)


# ── 절대 floor ───────────────────────────────────────────────────────────────
def test_floor_fails_on_zero_touch():
    from engine.observe.analysis.zone_score import _TOUCH_CURVE
    z = compute_zone_strength(_feat(retest=_TOUCH_CURVE[0]))   # touch=0
    assert z.floor_ok is False


def test_floor_fails_on_micro_prominence():
    assert compute_zone_strength(_feat(pivot_prominence=0.05)).floor_ok is False   # micro-pivot 노이즈


def test_floor_passes_when_volume_missing_but_coverage_ok():
    # 볼륨만 결측(coverage 0.65 ≥ 0.5) + touch/prom 충분 → floor 통과(볼륨 결측만으론 floor 실패 아님)
    ok = compute_zone_strength(_feat(volume_at_level=None, vp_proximity=None))
    assert ok.coverage == 0.65 and ok.floor_ok is True


def test_floor_fails_when_coverage_below_threshold():
    # coverage<0.5 강제(볼륨 가중 0.6 → 결측 시 coverage 0.4) → floor 실패
    w = {"s_vol": 0.6, "retest": 0.2, "pivot_prominence": 0.1, "recency": 0.1}
    z = compute_zone_strength(_feat(volume_at_level=None, vp_proximity=None), weights=w)
    assert z.coverage < 0.5 and z.floor_ok is False


# ── grade 하이브리드 ─────────────────────────────────────────────────────────
def test_grade_tiny_population_neutral_B():
    zs_list = [compute_zone_strength(_feat()) for _ in range(3)]
    assert grade_zones(zs_list) == ["B", "B", "B"]
    assert grade_zones([]) == []


def test_grade_floor_fail_is_C():
    # floor 실패(touch=0) zone 은 population 커도 'C'
    from engine.observe.analysis.zone_score import _TOUCH_CURVE
    strong = [compute_zone_strength(_feat(family_diversity=1.0, vwap_proximity=0.9)) for _ in range(5)]
    weak = compute_zone_strength(_feat(retest=_TOUCH_CURVE[0]))   # floor fail
    grades = grade_zones(strong + [weak])
    assert grades[-1] == "C"


def test_grade_no_fake_S_on_weak_scan():
    """약한 scan(전부 strength<0.5) → 분위 top10% 라도 'S' 안 나옴(절대 하한)."""
    weak_zones = [compute_zone_strength(_feat(pivot_prominence=0.2, retest=0.45, recency=0.3,
                                              volume_at_level=0.1, family_diversity=0.0))
                  for _ in range(10)]
    grades = grade_zones(weak_zones)
    assert "S" not in grades          # 절대 strength<0.5 → 가짜 S 차단


def test_grade_strong_population_has_S():
    import random  # noqa: F401 — 결정적: strength 다양화로 분위 형성
    zones = []
    for i in range(10):
        fd = i / 10.0
        zones.append(compute_zone_strength(_feat(family_diversity=fd, vwap_proximity=0.9,
                                                 ema_proximity=0.9, volume_at_level=0.9,
                                                 retest=1.0, pivot_prominence=1.0, recency=1.0)))
    grades = grade_zones(zones)
    assert "S" in grades and "A" in grades    # 강한 population 은 S/A 분화


# ── 2-pass 보완(Codex S2/S3) ─────────────────────────────────────────────────
def test_grade_tiny_population_floor_fail_stays_C():
    """Codex S2: n<4 라도 floor-fail 은 'B' 승격 금지 → 'C' (floor-fail→C 불변식)."""
    from engine.observe.analysis.zone_score import _TOUCH_CURVE
    zs_list = [compute_zone_strength(_feat(retest=_TOUCH_CURVE[0])) for _ in range(3)]  # touch=0 floor-fail
    assert grade_zones(zs_list) == ["C", "C", "C"]
    # 혼합: 통과 1 + 실패 2
    mixed = [compute_zone_strength(_feat()),
             compute_zone_strength(_feat(retest=_TOUCH_CURVE[0])),
             compute_zone_strength(_feat(pivot_prominence=0.05))]
    assert grade_zones(mixed) == ["B", "C", "C"]


def test_negative_weights_coverage_stays_bounded():
    """Codex S3: 음수/비유한 가중 → coverage [0,1] 밖 안 나감(비음수 강제)."""
    w = {"s_vol": -1.0, "retest": 1.0, "pivot_prominence": 1.0, "recency": 1.0}
    z = compute_zone_strength(_feat(volume_at_level=None, vp_proximity=None), weights=w)
    assert 0.0 <= z.coverage <= 1.0
    assert 0.0 <= z.q_base <= 1.0
    w2 = {"s_vol": float("nan"), "retest": 1.0, "pivot_prominence": 1.0, "recency": 1.0}
    z2 = compute_zone_strength(_feat(), weights=w2)
    assert 0.0 <= z2.coverage <= 1.0 and math.isfinite(z2.strength)


# ── R-4: liq_proximity 직교 family (청산 magnet) ──
def test_r4_liq_proximity_orthogonal_family():
    from engine.observe.analysis.zone_score import (
        ZoneScoreContext, compute_zone_features, compute_zone_strength)
    from engine.observe.analysis.sr_levels import GradedZone
    zone = GradedZone(tf="15m", center=100.0, lo=100.0, hi=100.5, role="support",
        prominence_atr=1.5, touch_count=4, volume_at_level=5000.0, family_density=1,
        age_bars=3, width_atr=0.1, families=("swing",), n_levels=1)
    base = dict(atr=2.0, poc=100.2, vwap=100.3, emas=((20, 100.4), (50, 99.0)))
    # liq 없음
    f0 = compute_zone_features(zone, vol_ref=5000.0, ctx=ZoneScoreContext(**base))
    assert f0.liq_proximity is None
    s0 = compute_zone_strength(f0)
    # liq 가까움(@100.1, weight 0.9) → liq_proximity 높음 + family_confluence 상승(n_fam↑)
    f1 = compute_zone_features(zone, vol_ref=5000.0,
        ctx=ZoneScoreContext(**base, liq_levels=((100.1, 0.9), (95.0, 0.3))))
    assert f1.liq_proximity is not None and f1.liq_proximity > 0.5
    s1 = compute_zone_strength(f1)
    assert s1.family_confluence > s0.family_confluence   # 직교 family 추가 → √br_eff↑ = R-3 변별 메커니즘
    # liq 멂(@80) → proximity ~0 (직교성: 먼 magnet 무관, exp 감쇠라 정확히 0은 아님)
    f2 = compute_zone_features(zone, vol_ref=5000.0, ctx=ZoneScoreContext(**base, liq_levels=((80.0, 0.9),)))
    assert f2.liq_proximity is not None and f2.liq_proximity < 0.01
    # observe dict 키
    assert "zf_liq_proximity" in f1.as_observe_dict()


def test_r4_liq_proximity_finite_guards():
    from engine.observe.analysis.zone_score import _norm_liq_proximity
    assert _norm_liq_proximity(100.0, (), 2.0) is None          # 빈 levels
    assert _norm_liq_proximity(100.0, ((100.0, 0.5),), 0.0) is None  # atr≤0
    assert _norm_liq_proximity(100.0, ((float("nan"), 0.5),), 2.0) is None  # NaN level → cands 빔


# ── R-4b: HVN/LVN volume-node family ──
def test_r4b_hvn_lvn_node_score():
    from engine.observe.analysis.zone_score import (
        ZoneScoreContext, compute_zone_features, compute_zone_strength, _norm_hvn_score)
    from engine.observe.analysis.sr_levels import GradedZone
    # bucket10=POC(1000), 나머지 저볼륨(100). pmin=90,bsize=1 → price=90+idx
    hist = tuple([100.0] * 10 + [1000.0] + [100.0] * 9)
    assert _norm_hvn_score(100.5, hist, 90.0, 1.0) == 1.0      # POC bucket = HVN
    assert _norm_hvn_score(95.5, hist, 90.0, 1.0) == 0.1       # 저볼륨 = LVN
    assert _norm_hvn_score(200.0, hist, 90.0, 1.0) is None     # 범위밖 → None
    assert _norm_hvn_score(100.0, (), 90.0, 1.0) is None       # 빈 hist
    assert _norm_hvn_score(100.0, hist, 90.0, 0.0) is None     # bsize≤0
    # family 추가 → fam_q 'vnode', as_observe zf_hvn_score
    zone = GradedZone(tf="15m", center=100.5, lo=100.0, hi=101.0, role="support", prominence_atr=1.5,
        touch_count=4, volume_at_level=5000.0, family_density=1, age_bars=3, width_atr=0.1,
        families=("swing",), n_levels=1)
    f = compute_zone_features(zone, vol_ref=5000.0,
        ctx=ZoneScoreContext(atr=2.0, vwap=100.3, emas=((20, 100.4),), vp_hist=hist, vp_pmin=90.0, vp_bsize=1.0))
    assert f.hvn_score == 1.0
    assert "zf_hvn_score" in f.as_observe_dict()
    assert compute_zone_strength(f).family_confluence > 0   # vnode family 결합 정상


def test_r4b_build_volume_histogram():
    from engine.observe.analysis.volume_profile import build_volume_histogram
    import types
    cs = [types.SimpleNamespace(high=101.0 + i % 3, low=99.0 + i % 3, close=100.0 + i % 3, volume=10.0 * (i + 1))
          for i in range(30)]
    out = build_volume_histogram(cs)
    assert out is not None
    hist, pmin, bsize = out
    assert len(hist) == 30 and bsize > 0 and sum(hist) > 0
    assert build_volume_histogram([]) is None        # 빈 입력
    assert build_volume_histogram(cs[:5]) is None     # <10 캔들


# ── R-5: mtf_confluence_mult (cross-TF 동가격 합류 승수) ──
def test_r5_mtf_confluence_mult():
    from engine.observe.analysis.sr_levels import (
        mtf_confluence_mult, SRLevelMap, TFLevels, GradedZone)
    def z(c):
        return GradedZone(tf="x", center=c, lo=c - 1, hi=c + 1, role="support", prominence_atr=1,
            touch_count=2, volume_at_level=100, family_density=1, age_bars=1, width_atr=0.1,
            families=("swing",), n_levels=1)
    # 15m target @100 ATR=2 → tol=1.0. 1h(100.5)·4h(100.8) 합류 → 1+0.15*2
    srmap = SRLevelMap(current_price=100, by_tf={
        "15m": TFLevels(tf="15m", atr=2.0, supports=(z(100.0),), resistances=()),
        "1h": TFLevels(tf="1h", atr=5.0, supports=(z(100.5),), resistances=()),
        "4h": TFLevels(tf="4h", atr=10.0, supports=(z(100.8),), resistances=()),
    })
    assert abs(mtf_confluence_mult(srmap, 100.0, "support", "15m") - 1.30) < 1e-9
    # 합류 없음 → 1.0
    srmap2 = SRLevelMap(current_price=100, by_tf={
        "15m": TFLevels(tf="15m", atr=2.0, supports=(z(100.0),), resistances=()),
        "1h": TFLevels(tf="1h", atr=5.0, supports=(z(90.0),), resistances=()),
    })
    assert mtf_confluence_mult(srmap2, 100.0, "support", "15m") == 1.0
    # cap: 많은 TF 합류여도 _MTF_MULT_CAP 초과 금지
    big = {f"tf{i}": TFLevels(tf=f"tf{i}", atr=2.0, supports=(z(100.0),), resistances=()) for i in range(10)}
    big["15m"] = TFLevels(tf="15m", atr=2.0, supports=(z(100.0),), resistances=())
    assert mtf_confluence_mult(SRLevelMap(current_price=100, by_tf=big), 100.0, "support", "15m") <= 1.6
    # 무효/단일 → 1.0(no-op)
    assert mtf_confluence_mult(None, 100.0, "support", "15m") == 1.0
    assert mtf_confluence_mult(srmap, 0.0, "support", "15m") == 1.0   # center≤0
    # role 분리: resistance target 은 support 합류 무시
    sr_res = SRLevelMap(current_price=100, by_tf={
        "15m": TFLevels(tf="15m", atr=2.0, supports=(), resistances=(z(100.0),)),
        "1h": TFLevels(tf="1h", atr=5.0, supports=(z(100.0),), resistances=()),  # support라 무시
    })
    assert mtf_confluence_mult(sr_res, 100.0, "resistance", "15m") == 1.0
