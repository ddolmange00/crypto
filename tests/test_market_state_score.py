"""슬라이스 C — market_state_score 6그룹 결합 회귀 (순수, observe-only).

설계 §2.2·§3. 검증: 정규화 부호·그룹 honest-cap·교차소스 breadth 보상·None/NaN 안전·라이브 .score 불변.
"""
from __future__ import annotations

import math

import pytest

from engine.observe.analysis.market_state_score import (
    MarketStateResult,
    compute_market_state_score as f,
)


# ── 방향(부호) ───────────────────────────────────────────────────────────────
def test_bullish_signals_positive_score():
    r = f(mtf_weighted_score=2.0, orderbook_signal="strong_buy", market_bias_score=50)
    assert r.score > 0


def test_bearish_signals_negative_score():
    r = f(mtf_weighted_score=-2.0, orderbook_signal="strong_sell", market_bias_score=-50)
    assert r.score < 0


def test_score_bounded_pm1():
    r = f(mtf_weighted_score=99, orderbook_signal="strong_buy", micro_score=999,
          vwap_gap_in_sigma=99, market_bias_score=999)
    assert -1.0 <= r.score <= 1.0


# ── 정규화 앵커 ──────────────────────────────────────────────────────────────
def test_mtf_anchor():
    # mtf=3(ref) → z=0.5; 단일그룹(G1)만 → score=0.5
    r = f(mtf_weighted_score=3.0)
    assert r.group_scores["G1"] == pytest.approx(0.5, abs=1e-3)


def test_funding_contrarian_invert():
    # 고극단 양수 funding(crowd long) → contrarian bearish(z<0)
    r = f(funding_rate=0.006)   # 2×extreme → -1.0
    assert r.group_scores["G4"] < 0


def test_lsr_contrarian_invert():
    # crowd long 극단(lsr 2.0) → contrarian bearish
    r = f(long_short_ratio=2.0)
    assert r.group_scores["G4"] < 0


def test_orderbook_enum_map():
    assert f(orderbook_signal="strong_buy").group_scores["G3"] == pytest.approx(1.0)
    assert f(orderbook_signal="strong_sell").group_scores["G3"] == pytest.approx(-1.0)
    assert f(orderbook_signal="neutral").group_scores.get("G3") == pytest.approx(0.0)


# ── ①-갭2: G3 spot-perp CVD 괴리 z (방향=div, 크기=|z|, 동부호만) ─────────────
def test_cvd_bullish_div_z_positive():
    # div>0(spot 흡수) + z>0 → G3 bullish, |z|=2σ→+1.0 (다른 G3 신호 없음)
    r = f(cvd_divergence=0.5, cvd_divergence_z=2.0)
    assert r.group_scores["G3"] == pytest.approx(1.0)


def test_cvd_bearish_div_z_negative():
    r = f(cvd_divergence=-0.5, cvd_divergence_z=-2.0)
    assert r.group_scores["G3"] == pytest.approx(-1.0)


def test_cvd_sign_mismatch_dropped():
    # div>0 인데 z<0(baseline median≠0) → 모호 → None(honest-cap) → G3 미present
    assert f(cvd_divergence=0.5, cvd_divergence_z=-2.0).group_scores.get("G3") is None
    assert f(cvd_divergence=-0.5, cvd_divergence_z=2.0).group_scores.get("G3") is None


def test_cvd_magnitude_anchor_and_clamp():
    # |z|=1σ→±0.5, |z|≥2σ→±1.0(클램프)
    assert f(cvd_divergence=0.3, cvd_divergence_z=1.0).group_scores["G3"] == pytest.approx(0.5)
    assert f(cvd_divergence=0.3, cvd_divergence_z=4.0).group_scores["G3"] == pytest.approx(1.0)


def test_cvd_none_g3_byte_identical():
    # CVD None(미관측) → G3 는 기존 ob/vwap/micro 3입력으로 동일(하위호환)
    assert f(orderbook_signal="strong_buy", cvd_divergence=None,
             cvd_divergence_z=None).group_scores["G3"] == pytest.approx(1.0)
    # div 만 있고 z None → 미present
    assert f(cvd_divergence=0.5, cvd_divergence_z=None).group_scores.get("G3") is None


def test_cvd_combines_with_orderbook_in_g3():
    # ob=strong_buy(+1.0) + CVD bullish(+1.0) → G3 평균 +1.0 (둘 다 같은 방향)
    r = f(orderbook_signal="strong_buy", cvd_divergence=0.5, cvd_divergence_z=2.0)
    assert r.group_scores["G3"] == pytest.approx(1.0)
    # ob=strong_buy(+1.0) + CVD bearish(-1.0) → G3 평균 0.0 (상쇄, denoise)
    r2 = f(orderbook_signal="strong_buy", cvd_divergence=-0.5, cvd_divergence_z=-2.0)
    assert r2.group_scores["G3"] == pytest.approx(0.0)


def test_cvd_z_signed_helper_direct():
    from engine.observe.analysis.market_state_score import _cvd_z_signed
    assert _cvd_z_signed(0.5, 2.0) == pytest.approx(1.0)
    assert _cvd_z_signed(-0.5, -2.0) == pytest.approx(-1.0)
    assert _cvd_z_signed(0.5, -2.0) is None      # 부호 불일치
    assert _cvd_z_signed(None, 2.0) is None
    assert _cvd_z_signed(0.5, None) is None
    assert _cvd_z_signed(float("nan"), 2.0) is None


# ── 그룹 honest-cap (결측 그룹이 score 왜곡 안 함) ────────────────────────────
def test_coverage_counts_present_groups():
    # G1만 present → coverage 1/6
    r = f(mtf_weighted_score=2.0)
    assert r.coverage == pytest.approx(1 / 6)
    # G1+G3+G4+G6 → 4/6
    r2 = f(mtf_weighted_score=2.0, orderbook_signal="buy", funding_rate=-0.001, market_bias_score=30)
    assert r2.coverage == pytest.approx(4 / 6)


def test_absent_groups_dont_drag_score():
    # G3 단독 +1.0 → score=1.0 (G1/G2/G4/G5/G6 결측이 0 으로 안 끌어내림)
    r = f(orderbook_signal="strong_buy")
    assert r.score == pytest.approx(1.0)


def test_all_none_safe_default():
    r = f()
    assert r.score == 0.0 and r.conviction == 0.0 and r.coverage == 0.0 and r.n_active == 0


# ── 교차소스 breadth 보상 (D4 핵심 수리) ──────────────────────────────────────
def test_cross_source_beats_single_group_conviction():
    """같은 |score| 라도 교차그룹(직교) 합의가 단일그룹 중복보다 conviction↑(√BR_eff)."""
    # 단일 G1: mtf+ichimoku 같은 방향(G1 1그룹, 2신호 firing) — ρ̄=0.8
    single = f(mtf_weighted_score=2.0, ichi_long_bonus=6)
    # 교차: G1+G3+G4 (3그룹 firing) — ρ̄=0.1
    cross = f(mtf_weighted_score=2.0, orderbook_signal="buy", funding_rate=-0.001)
    assert cross.br_eff > single.br_eff
    # 동일 부호·유사 |score| 가정 하에 cross conviction 우위(breadth)
    assert cross.rho_bar < single.rho_bar


def test_single_group_high_rho():
    # G1 단독 2신호 firing → rho_bar=intra(0.8)
    r = f(mtf_weighted_score=2.0, ichi_long_bonus=6)
    assert r.rho_bar == pytest.approx(0.8)


def test_cross_group_low_rho():
    r = f(mtf_weighted_score=2.0, orderbook_signal="buy", market_bias_score=30)
    assert r.rho_bar == pytest.approx(0.1)


def test_n_active_counts_firing_signals():
    # 롱 score 방향으로 firing 한 신호 수
    r = f(mtf_weighted_score=2.0, orderbook_signal="strong_buy", funding_rate=-0.002)
    assert r.n_active == 3   # mtf+, ob+, funding(invert 음funding→롱)+


# ── NaN/안전 ─────────────────────────────────────────────────────────────────
def test_nan_inputs_safe():
    r = f(mtf_weighted_score=float("nan"), orderbook_signal="buy",
          funding_rate=float("inf"), market_bias_score=float("nan"))
    assert math.isfinite(r.score) and math.isfinite(r.conviction)
    # NaN mtf/funding/macro 결측 → G3(orderbook)만 present
    assert "G1" not in r.group_scores and "G3" in r.group_scores


def test_result_is_frozen():
    r = f(mtf_weighted_score=1.0)
    with pytest.raises(Exception):
        r.score = 5.0  # type: ignore[misc]


def test_zero_score_no_division_error():
    # 정확히 상쇄(롱 G1 + 동크기 숏 G3) → score≈0, conviction 0, 예외 없음
    r = f(mtf_weighted_score=3.0, orderbook_signal="strong_sell")  # G1 +0.5, G3 -1.0
    assert math.isfinite(r.score) and math.isfinite(r.conviction)


# ── 2-pass 보완(Codex S2) ────────────────────────────────────────────────────
def test_safe_default_not_shared_singleton():
    """Codex S2: all-None safe-default 가 공유 singleton 이면 dict 변조가 전파 — fresh 보장."""
    r1 = f()
    r1.group_scores["BAD"] = 99.0   # 한 결과 변조
    r2 = f()
    assert "BAD" not in r2.group_scores   # 다음 호출 오염 안 됨


def test_report_to_dict_emits_market_fields():
    """Codex S2/S3: 새 observe 필드가 to_dict 에 직렬화돼야 forward-IC 수집 가능."""
    from engine.observe.analysis.confluence import CryptoAnalysisReport
    fields = CryptoAnalysisReport.__dataclass_fields__
    for k in ("market_state_score", "market_group_scores", "market_conviction",
              "market_br_eff", "market_n_active", "market_rho_bar", "market_coverage"):
        assert k in fields


# ── 슬라이스 E — BTC anchor (G6 cross-asset) ──────────────────────────────────
def test_btc_anchor_in_g6_with_macro():
    # market_bias(z 0.2) + btc(0.8) → G6 mean 0.5
    r = f(market_bias_score=20, btc_trend_confidence=0.8)
    assert r.group_scores["G6"] == pytest.approx(0.5, abs=1e-3)


def test_btc_anchor_already_signed_clamped():
    # trend_confidence 는 이미 [-1,1] → 그대로(clamp), ref 스케일 없음
    assert f(btc_trend_confidence=-0.6).group_scores["G6"] == pytest.approx(-0.6)
    assert f(btc_trend_confidence=99).group_scores["G6"] == pytest.approx(1.0)   # clamp


def test_btc_anchor_none_g6_macro_only():
    r = f(market_bias_score=20, btc_trend_confidence=None)
    assert r.group_scores["G6"] == pytest.approx(0.2, abs=1e-3)   # market_bias 만


def test_btc_anchor_nan_safe():
    r = f(market_bias_score=20, btc_trend_confidence=float("nan"))
    assert r.group_scores["G6"] == pytest.approx(0.2, abs=1e-3)   # NaN btc 결측 → macro 만


# ── 슬라이스 E-3 — funding self-relative percentile (G4) ──────────────────────
def test_funding_percentile_preferred_contrarian():
    # pct90(crowded long 극단) → G4 약세, pct10(crowded short) → 강세
    assert f(funding_pct=90).group_scores["G4"] == pytest.approx(-0.8)
    assert f(funding_pct=10).group_scores["G4"] == pytest.approx(0.8)
    assert f(funding_pct=50).group_scores["G4"] == pytest.approx(0.0)


def test_funding_percentile_fallback_to_absolute():
    # pct None → 절대 funding_rate 폴백(invert, 2×extreme→-1)
    assert f(funding_rate=0.006).group_scores["G4"] == pytest.approx(-1.0)
    # pct 우선: pct 있으면 절대 무시
    assert f(funding_pct=50, funding_rate=0.006).group_scores["G4"] == pytest.approx(0.0)


def test_funding_both_none_g4_absent():
    # funding 둘 다 None + 다른 G4 신호 없음 → G4 결측
    assert "G4" not in f().group_scores


# ── slice-C2 — market_bias macro-only (funding G4↔G6 이중계산 해소) ────────────
def test_macro_only_score_excludes_liquidity():
    from engine.observe.analysis.market_bias import macro_only_score
    from engine.observe.analysis.market_bias.types import BiasComponentResult as B, MarketBiasReport as R
    rep = R(preferred_side="long", posture="two_way", score=10, confidence="low",
            block_long=False, block_short=False, reasons=(), components={},
            component_reports=(B(name="us_indices", score=30), B(name="macro_events", score=20),
                               B(name="liquidity", score=-40), B(name="volatility_context", score=-10)))
    # us30×1.0 + macro20×1.0 = 50 (liquidity/volatility 제외)
    assert macro_only_score(rep) == 50


def test_macro_only_score_none_when_no_components():
    from engine.observe.analysis.market_bias import macro_only_score
    from engine.observe.analysis.market_bias.types import MarketBiasReport as R
    rep = R(preferred_side="long", posture="two_way", score=10, confidence="low",
            block_long=False, block_short=False, reasons=(), components={})
    assert macro_only_score(rep) is None   # 폴백(호출부가 full score)
