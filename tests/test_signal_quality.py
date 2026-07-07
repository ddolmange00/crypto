"""C-2 signal_quality 테스트 — 6차원 결합 + thesis_type-aware veto(방향=setup 불변).

설계 SSOT = SIGNAL_SCENARIO_REDESIGN.md §3.2. observe-only(라이브 불변) + load-bearing 불변식:
reversal thesis(지지반등롱)는 HTF 역행이라도 veto 면제(DIRECTION_LOGIC_REDESIGN 잠금).
"""
from __future__ import annotations

import math

import pytest

from engine.decide.signal.signal_quality import (
    SignalQuality,
    compute_signal_quality,
    _DIM_WEIGHTS,
)


def _full_ctx_long_strong() -> dict:
    """전 차원 활성 + 강한 롱 품질."""
    return {
        "htf_trend_align_score": 4,      # 전 HTF 상승 정렬
        "eqs_grade": "good",
        "rvol_15m": 2.0,
        "over_ext_flow_confirm": 0.8,    # CVD 확인
        "appr_rsi_14": 58.0,             # 건강한 모멘텀
        "over_ext_score": 0.1,           # 비-과확장
        "regime_verdict": "allow",       # 우호 레짐(방향-무관 favorability)
        "news": [],
    }


def test_weights_sum_to_one():
    assert abs(sum(_DIM_WEIGHTS.values()) - 1.0) < 1e-9


def test_strong_long_high_quality_no_veto():
    sq = compute_signal_quality("long", "TrendPullback", _full_ctx_long_strong())
    assert sq.n_active == 6
    assert sq.quality_level > 0.8
    # 헤드라인 = Q·√N_eff → √N_eff > 1 이므로 quality_score > quality_level.
    assert sq.quality_score > sq.quality_level
    assert sq.vetoes == ()
    assert sq.would_reject is False


def test_decorrelation_not_raw_sum():
    """6차원 상관 할인 → √N_eff < √6 (raw 가중합/독립가정이면 √6)."""
    sq = compute_signal_quality("long", "TrendPullback", _full_ctx_long_strong())
    assert sq.n_eff < 6.0           # 상관 차원 → 유효 독립 < 6
    assert sq.n_eff > 1.0
    assert sq.quality_breadth == pytest.approx(math.sqrt(sq.n_eff), abs=1e-3)


def test_reversal_thesis_htf_opposition_NOT_vetoed():
    """⭐ load-bearing: 지지반등롱(SUPPORT_BOUNCE)은 HTF 하락역행이라도 veto 면제(방향=setup)."""
    ctx = {
        "htf_trend_align_score": -4,   # 강한 하락 HTF (롱 역행)
        "eqs_grade": "good",
        "rvol_15m": 1.5,
        "appr_rsi_14": 45.0,
    }
    sq = compute_signal_quality("long", "SupportDipLong", ctx)
    assert sq.thesis_type == "support_bounce"
    assert "htf_opposition_continuation" not in sq.vetoes


def test_continuation_thesis_htf_opposition_IS_vetoed():
    """continuation(TREND_PULLBACK)은 HTF 강역행 → veto 기록(observe)."""
    ctx = {
        "htf_trend_align_score": -4,   # 롱인데 강한 하락 HTF
        "eqs_grade": "fair",
        "rvol_15m": 1.5,
    }
    sq = compute_signal_quality("long", "TrendPullback", ctx)
    assert sq.thesis_type == "trend_pullback"
    assert "htf_opposition_continuation" in sq.vetoes
    assert sq.would_reject is True


def test_c5_med_conflict_resolution_htf_veto():
    """C-5 해소: Day5m(trend-flip)·MaxPainPin(RANGE_REVERSAL=reversal 자동면제)은 HTF veto 면제,
    CVDDivergence(TREND_PULLBACK=continuation 확정)는 이제 veto 적용(교정)."""
    ctx = {"htf_trend_align_score": -4, "rvol_15m": 1.5}
    # Day5m: 명시 면제(Supertrend flip = 새 HTF 정의)
    assert "htf_opposition_continuation" not in compute_signal_quality("long", "Day5m", ctx).vetoes
    # MaxPainPin: RANGE_REVERSAL → continuation 아님 → 자동 면제
    sq_mpp = compute_signal_quality("long", "MaxPainPin", ctx)
    assert sq_mpp.thesis_type == "range_reversal"
    assert "htf_opposition_continuation" not in sq_mpp.vetoes
    # CVDDivergence: TREND_PULLBACK continuation → veto 적용(교정)
    sq_cvd = compute_signal_quality("long", "CVDDivergence", ctx)
    assert sq_cvd.thesis_type == "trend_pullback"
    assert "htf_opposition_continuation" in sq_cvd.vetoes


def test_unknown_engine_fail_safe_no_htf_veto():
    """미등록 엔진(UNKNOWN) → HTF veto 면제(fail-safe, 조용한 방향게이트 차단)."""
    ctx = {"htf_trend_align_score": -4, "rvol_15m": 1.5}
    sq = compute_signal_quality("long", "SomeNewEngine", ctx)
    assert sq.thesis_type == "unknown"
    assert "htf_opposition_continuation" not in sq.vetoes


def test_rvol_below_1_veto():
    sq = compute_signal_quality("long", "TrendPullback", {"rvol_15m": 0.7, "eqs_grade": "fair"})
    assert "rvol_below_1" in sq.vetoes


def test_cvd_against_veto():
    sq = compute_signal_quality("long", "BullFlag",
                                {"over_ext_flow_confirm": -0.6, "rvol_15m": 1.5})
    assert "cvd_divergence_against" in sq.vetoes


def test_mid_range_poor_location_veto():
    sq = compute_signal_quality("long", "BullFlag", {"eqs_grade": "poor", "rvol_15m": 1.5})
    assert "mid_range_poor_location" in sq.vetoes


def test_news_blackout_veto():
    ctx = {"rvol_15m": 1.5, "news": [{"severity": 85}]}
    sq = compute_signal_quality("long", "BullFlag", ctx)
    assert "news_blackout" in sq.vetoes


def test_short_side_relative_normalization():
    """short: HTF 하락정렬이 고품질(side-relative 부호 반전)."""
    ctx = {"htf_trend_align_score": -4, "eqs_grade": "good", "rvol_15m": 1.8,
           "appr_rsi_14": 42.0, "over_ext_score": 0.1}
    sq = compute_signal_quality("short", "Breakdown", ctx)
    assert sq.group_scores["htf"] > 0.9   # 하락 HTF = 숏 고품질
    assert "htf_opposition_continuation" not in sq.vetoes


def test_empty_ctx_no_active_dims():
    sq = compute_signal_quality("long", "TrendPullback", {})
    assert sq.n_active == 0
    assert sq.quality_score == 0.0
    assert sq.quality_breadth == 0.0


def test_honest_cap_partial_dims():
    """일부 차원만 활성 → 활성 차원만 결합(미활성 honest-cap, 강제 0.5 금지)."""
    sq = compute_signal_quality("long", "TrendPullback",
                                {"htf_trend_align_score": 4, "rvol_15m": 2.0})
    assert sq.n_active == 2
    assert set(sq.group_scores.keys()) == {"htf", "volume_cvd"}


def test_nan_inf_finite_guard():
    ctx = {"htf_trend_align_score": float("nan"), "rvol_15m": float("inf"),
           "eqs_grade": "good", "appr_rsi_14": 55.0}
    sq = compute_signal_quality("long", "TrendPullback", ctx)
    assert math.isfinite(sq.quality_score)
    assert math.isfinite(sq.quality_breadth)
    assert "htf" not in sq.group_scores   # NaN → 미활성


def test_observe_dict_serializable():
    sq = compute_signal_quality("long", "TrendPullback", _full_ctx_long_strong())
    d = sq.as_observe_dict()
    assert set(d.keys()) >= {"sq_score", "sq_level", "sq_breadth", "sq_n_active",
                             "sq_n_eff", "sq_groups", "sq_vetoes", "sq_would_reject", "sq_thesis"}
    assert isinstance(d["sq_vetoes"], list)
    assert isinstance(d["sq_groups"], dict)


def test_frozen_dataclass():
    sq = compute_signal_quality("long", "TrendPullback", _full_ctx_long_strong())
    assert isinstance(sq, SignalQuality)
    with pytest.raises(Exception):
        sq.quality_score = 1.0  # type: ignore[misc]

def test_trend_initiation_htf_veto_exempt():
    """P3-2(lead 판정 2026-07-07): TrendInitiation = BREAKOUT 등재 후에도 HTF veto 면제 —
    KIND_CONFIRMED flip = 새 HTF 추세 탄생(Day5m 동일 원리, lagging HTF 오차단 방지)."""
    ctx = {"htf_trend_align_score": -4, "rvol_15m": 1.5}
    sq = compute_signal_quality("long", "TrendInitiation", ctx)
    assert sq.thesis_type == "breakout"
    assert "htf_opposition_continuation" not in sq.vetoes
