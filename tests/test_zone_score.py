"""zone_score S1 (raw feature 정규화) 테스트.

[S/R Zone 점수엔진 재설계 2026-06-15] 박사패널 연구 기반. 본 S1 = GradedZone 6 raw feature →
정규화 [0,1] (가중합/등급 없음 — S3 이후). 검증: 정규화 단조성·역U·지수감쇠·micro floor·결측 None·clamp.
"""
from __future__ import annotations

import math

from engine.analysis.sr_levels import GradedZone
from engine.analysis import zone_score as zs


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
