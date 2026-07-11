"""tests/test_engine_profile.py — 매매 두뇌 키스톤 (L1 프로필 + L3 EntryDecision).

조건 추출기(0..1) · 프로필 lookup · 조건강도 가중 · conviction(여러 근거) · EntryDecision 로깅.
"""
from __future__ import annotations

from dataclasses import dataclass

import pytest

from engine.decide.signal.engine_profile import (
    EngineProfile,
    build_entry_decision,
    compute_conviction,
    cond_trend_align,
    cond_volume_surge,
    entry_decision_log_enabled,
    extract_condition_evidence,
    get_profile,
    log_entry_decision,
    register_profile,
    weighted_condition_strength,
)


@dataclass
class _C:
    high: float
    low: float
    close: float
    volume: float = 1.0
    open: float = 0.0


@dataclass
class _Sig:
    symbol: str
    side: str
    engine_name: str
    analysis_score: int = 60
    entry_price: float = 100.0
    stop_loss: float = 99.0
    take_profit_1: float = 102.0
    grade: str = "B"
    trade_style: str = "day"


class _Snap:
    def __init__(self, c1h=None, c15m=None):
        self.candles_1h = c1h or []
        self.candles_15m = c15m or []


def _uptrend_1h(n=60, start=100.0, step=1.0):
    out, p = [], start
    for _ in range(n):
        c = p + step
        out.append(_C(c + 0.2, p - 0.2, c, 1.0))
        p = c
    return out


def _flat_15m(n=40, base=100.0, vols=None):
    out = []
    for i in range(n):
        v = vols[i] if vols else 1.0
        out.append(_C(base + 0.1, base - 0.1, base, v))
    return out


# ─────────────────────────────────────────────────────────────────────────────
# 조건 추출기
# ─────────────────────────────────────────────────────────────────────────────
def test_trend_align_bullish_long_is_1():
    snap = _Snap(c1h=_uptrend_1h())
    assert cond_trend_align(snap, _Sig("BTC", "long", "X")) == 1.0


def test_trend_align_bullish_short_is_0():
    snap = _Snap(c1h=_uptrend_1h())
    assert cond_trend_align(snap, _Sig("BTC", "short", "X")) == 0.0


def test_trend_align_insufficient_is_neutral():
    assert cond_trend_align(_Snap(c1h=_uptrend_1h(n=10)), _Sig("BTC", "long", "X")) == 0.5


def test_volume_surge_2x_is_high():
    vols = [1.0] * 39 + [2.0]   # last = 2× avg(1.0)
    snap = _Snap(c15m=_flat_15m(vols=vols))
    assert cond_volume_surge(snap, _Sig("BTC", "long", "X")) == 1.0


def test_volume_surge_flat_is_low():
    snap = _Snap(c15m=_flat_15m(vols=[1.0] * 40))
    assert cond_volume_surge(snap, _Sig("BTC", "long", "X")) == 0.0


def test_extractors_clamp_0_1():
    snap = _Snap(c1h=_uptrend_1h(), c15m=_flat_15m(vols=[1.0] * 39 + [9.0]))
    for fn in (cond_trend_align, cond_volume_surge):
        v = fn(snap, _Sig("BTC", "long", "X"))
        assert 0.0 <= v <= 1.0


# ─────────────────────────────────────────────────────────────────────────────
# 프로필
# ─────────────────────────────────────────────────────────────────────────────
def test_get_profile_known_vs_default():
    assert get_profile("Breakdown").name == "Breakdown"
    assert get_profile("NoSuchEngine").name == "DEFAULT"


def test_register_profile():
    register_profile(EngineProfile("MyNewType", "swing", "long", {"trend_align": 1.0}))
    assert get_profile("MyNewType").tf == "swing"


def test_extract_evidence_matches_profile_conditions():
    snap = _Snap(c1h=_uptrend_1h(), c15m=_flat_15m(vols=[1.0] * 40))
    ev = extract_condition_evidence("Breakdown", snap, _Sig("BTC", "short", "Breakdown"))
    assert set(ev.keys()) == set(get_profile("Breakdown").key_conditions.keys())
    assert all(0.0 <= v <= 1.0 for v in ev.values())


def test_weighted_condition_strength():
    # 균등 가중 DEFAULT: 모든 조건 0.5 → 0.5
    s = weighted_condition_strength("DEFAULT", {"trend_align": 0.5, "volume_surge": 0.5,
                                                "rsi_room": 0.5, "adx_strength": 0.5})
    assert s == 0.5


# ─────────────────────────────────────────────────────────────────────────────
# conviction (여러 근거 → 확신)
# ─────────────────────────────────────────────────────────────────────────────
def test_conviction_more_agreeing_bases_higher():
    # 슬라이스 D: 같은 그룹이라도 근거 多 → br_eff↑ → conviction↑ (단조)
    one = [{"side": "long", "strength": 0.6}]
    three = [{"side": "long", "strength": 0.6}, {"side": "long", "strength": 0.5},
             {"side": "long", "strength": 0.7}]
    assert compute_conviction(three, "long") > compute_conviction(one, "long")


def test_conviction_excludes_opposite_side():
    # short 근거 제외 → long-only 와 동일(값 자체는 새 공식 |Score|·√BR_eff·IC₀)
    bases = [{"side": "long", "strength": 0.6}, {"side": "short", "strength": 0.9}]
    long_only = [{"side": "long", "strength": 0.6}]
    assert compute_conviction(bases, "long") == compute_conviction(long_only, "long")


def test_conviction_cross_group_beats_same_group():
    """슬라이스 D 핵심(D4): 교차 직교그룹 합의 > 같은-소스 중복 (√BR_eff). 같은 strength."""
    # 직교 3그룹(positioning/flow/options)
    cross = [{"side": "long", "engine": "CrowdFade", "strength": 0.6},
             {"side": "long", "engine": "SpotPerpCVD", "strength": 0.6},
             {"side": "long", "engine": "MaxPainPin", "strength": 0.6}]
    # 같은 price 그룹 3개
    same = [{"side": "long", "engine": "MTFConfluenceSwing", "strength": 0.6},
            {"side": "long", "engine": "TrendPullback", "strength": 0.6},
            {"side": "long", "engine": "BreakdownSignal", "strength": 0.6}]
    assert compute_conviction(cross, "long") > compute_conviction(same, "long")


def test_conviction_empty_and_single():
    assert compute_conviction([], "long") == 0.0
    assert compute_conviction([{"side": "short", "strength": 0.9}], "long") == 0.0
    # 단일 근거 = strength·√1 (IC₀ 생략, 슬라이스 D 보완)
    single = compute_conviction([{"side": "long", "strength": 0.6}], "long")
    assert single == pytest.approx(0.6)


def test_conviction_profile_verified_hygiene():
    """generic(profile_verified=False) strength 는 집계 제외 — 단 verified 0이면 fallback."""
    # verified True 만 사용 (False 제외)
    mixed = [{"side": "long", "engine": "CrowdFade", "strength": 0.8, "profile_verified": True},
             {"side": "long", "engine": "X", "strength": 0.5, "profile_verified": False}]
    v_only = [{"side": "long", "engine": "CrowdFade", "strength": 0.8, "profile_verified": True}]
    assert compute_conviction(mixed, "long") == compute_conviction(v_only, "long")
    # verified 0 → fallback(전부, 0.0 으로 drop 방지)
    unv = [{"side": "long", "engine": "X", "strength": 0.5, "profile_verified": False}]
    assert compute_conviction(unv, "long") > 0.0


def test_conviction_nan_strength_filtered():
    bases = [{"side": "long", "strength": float("nan")},
             {"side": "long", "strength": 0.6}]
    c = compute_conviction(bases, "long")
    import math as _m
    assert _m.isfinite(c) and c == pytest.approx(0.6)   # NaN 제외, 0.6 만


# ─────────────────────────────────────────────────────────────────────────────
# EntryDecision build + log
# ─────────────────────────────────────────────────────────────────────────────
def test_build_entry_decision_counts_and_conviction():
    snap = _Snap(c1h=_uptrend_1h(), c15m=_flat_15m(vols=[1.0] * 39 + [2.0]))
    chosen = _Sig("BTCUSDT", "long", "TrendPullback")
    cands = [chosen, _Sig("BTCUSDT", "long", "MomentumBurst"), _Sig("BTCUSDT", "short", "Breakdown")]
    dec = build_entry_decision(chosen, cands, snap, regime="up_trend")
    assert dec.chosen_engine == "TrendPullback"
    assert dec.n_bases == 2          # long 근거 2개 (TrendPullback, MomentumBurst)
    assert dec.conviction > 0
    assert len(dec.bases) == 3
    assert dec.regime == "up_trend"


def test_log_entry_decision_roundtrip(tmp_path):
    import json
    snap = _Snap(c1h=_uptrend_1h(), c15m=_flat_15m(vols=[1.0] * 40))
    dec = build_entry_decision(_Sig("BTCUSDT", "long", "TrendPullback"),
                               [_Sig("BTCUSDT", "long", "TrendPullback")], snap, regime="up_trend")
    p = tmp_path / "ed.jsonl"
    log_entry_decision(dec, path=p)
    rows = [json.loads(l) for l in p.read_text().splitlines() if l.strip()]
    assert len(rows) == 1
    assert rows[0]["chosen_engine"] == "TrendPullback"
    assert rows[0]["n_bases"] == 1


def test_log_enabled_default_on(monkeypatch):
    monkeypatch.delenv("CRYPTO_ENTRY_DECISION_LOG_ENABLED", raising=False)
    assert entry_decision_log_enabled() is True


# ── IMP-280 (3a): decision_id 체인 + context 블록 ─────────────────────────────

def test_build_entry_decision_generates_decision_id_and_context():
    snap = _Snap(c1h=_uptrend_1h(), c15m=_flat_15m(vols=[1.0] * 40))
    sig = _Sig("BTCUSDT", "long", "Day15m")
    ed = build_entry_decision(sig, [sig], snap, regime="up_trend")
    assert ed.decision_id and len(ed.decision_id) == 12       # uuid12 신규 생성
    assert ed.context is not None
    assert ed.context["regime"] == "up_trend"
    assert ed.context["tier"] == "btc"                         # classify_symbol_tier
    # snapshot 에 없는 RS/섹터는 키 자체가 없음 (날조 금지 — None 도 아님)
    assert "rs_percentile" not in ed.context
    assert "sector" not in ed.context


def test_build_entry_decision_persists_market_state(monkeypatch):
    # ①-갭1: 6그룹 market_state_score 결과가 entry_decisions ctx 에 영속(forward-IC backfill 토대).
    # analyze_snapshot 동일 snapshot 재계산(lookahead 0) — 순수 observe, 라이브 결정 무관.
    import json
    snap = _Snap(c1h=_uptrend_1h(), c15m=_flat_15m(vols=[1.0] * 40))
    sig = _Sig("BTCUSDT", "long", "Day15m")
    ed = build_entry_decision(sig, [sig], snap, regime="up_trend")
    for k in ("market_state_score", "market_conviction", "market_group_scores",
              "market_br_eff", "market_n_active", "market_rho_bar", "market_coverage"):
        assert k in ed.context, f"{k} 미영속"
    assert isinstance(ed.context["market_state_score"], float)
    assert isinstance(ed.context["market_group_scores"], dict)   # JSON 직렬화 가능
    # journal 영속 라운드트립(to_dict→json) — market_* 가 직렬화되는지.
    blob = json.dumps(ed.to_dict(), ensure_ascii=False, default=str)
    assert "market_state_score" in blob and "market_group_scores" in blob


def test_build_entry_decision_reuses_existing_decision_id():
    snap = _Snap()
    sig = type("S", (), {
        "symbol": "ETHUSDT", "side": "short", "engine_name": "Breakdown",
        "analysis_score": 60, "entry_price": 2000.0, "stop_loss": 2020.0,
        "take_profit_1": 1960.0, "grade": "B", "trade_style": "scalp",
        "decision_id": "feedfacecafe",
    })()
    ed = build_entry_decision(sig, [sig], snap, regime=None)
    assert ed.decision_id == "feedfacecafe"                    # signal 에 실린 값 재사용


def test_build_entry_decision_carries_decision_scalars(monkeypatch):
    """Phase 1.5 S2 (ADA 처방 키스톤·learning_loop): build_entry_decision 이 decision-time 스칼라
    (conviction/n_bases/analysis_score/regime_verdict/elig/btc)를 carry 로 maybe_enqueue_scenario 에 전파."""
    import trade.strategy.scenario.pipeline as scenario_pipeline
    captured = {}

    def _capture(snapshot, side, engine, *, decision_id="", trade_style="scalp", carry=None):
        captured["carry"] = carry
        return None

    monkeypatch.setattr(scenario_pipeline, "maybe_enqueue_scenario", _capture)
    snap = _Snap(c1h=_uptrend_1h(), c15m=_flat_15m())
    chosen = _Sig("BTCUSDT", "long", "TrendPullback", analysis_score=72)
    build_entry_decision(chosen, [chosen], snap, regime="up_trend")
    c = captured.get("carry")
    assert c is not None
    for k in ("conviction", "n_bases", "analysis_score", "analysis_score_raw", "regime_verdict",
              "regime_block_reasons", "btc_thesis_aligned", "elig_verdict",
              "elig_engine_net_r", "elig_strength",
              "consensus_boost_v2", "consensus_strength", "consensus_grade_v2"):  # P2: ② √N_eff 합의 carry
        assert k in c, f"carry missing {k}"
    # ④-D′: analysis_score 는 이제 A' 가산 tilt 적용값(절대 ±5점 bounded), raw 는 analysis_score_raw 로 분리 보존.
    assert c["analysis_score_raw"] == 72             # 엔진 raw 보존(학습 귀속용)
    assert abs(c["analysis_score"] - 72) <= 5        # tilt bound |Δ|≤5(등급 다단점프 차단)
    assert isinstance(c["n_bases"], int) and c["n_bases"] >= 1
    # P2: consensus_boost_v2 = record-only(observe) √N_eff 합의 — int ≥0, analysis_score tilt 와 독립(carry만)
    assert isinstance(c["consensus_boost_v2"], int) and c["consensus_boost_v2"] >= 0


def test_imp318_build_entry_decision_records_profile_verified():
    """IMP-318(#6): 각 base 에 profile_verified(= real 측정 프로필 보유) 사실 기록.
    측정/게이팅 디커플 후 = has_measurement_profile (_PROFILES ∪ _MEASUREMENT_PROFILES)."""
    from engine.decide.signal.engine_profile import build_entry_decision, has_measurement_profile

    class _Sig:
        def __init__(self, eng, side="long"):
            self.engine_name = eng; self.side = side; self.symbol = "BTCUSDT"
            self.analysis_score = 70; self.entry_price = 100.0; self.stop_loss = 98.0
            self.take_profit_1 = 103.0; self.trade_style = "scalp"

    class _Snap:
        symbol = "BTCUSDT"; mark_price = 100.0
        candles_15m = (); candles_1h = (); candles_4h = (); candles_1d = ()

    chosen = _Sig("TrendPullback")            # _PROFILES (게이팅+측정)
    cand2 = _Sig("SupportDipLong")            # 면제·미매핑 → 측정 프로필 無
    cand3 = _Sig("CrowdFade")                 # 면제(게이팅 無) + 측정 프로필 有 (디커플)
    dec = build_entry_decision(chosen, [chosen, cand2, cand3], _Snap(), regime="up_trend")
    pv = {b["engine"]: b["profile_verified"] for b in dec.bases}
    assert pv["TrendPullback"] is True
    assert pv["SupportDipLong"] is False
    # 디커플 핵심: 측정 프로필만 보유(게이팅 _PROFILES 아님)해도 profile_verified=True
    assert pv["CrowdFade"] is True
    # 사실 라벨이 실제 측정-프로필 보유(has_measurement_profile)와 일치
    assert pv["TrendPullback"] == has_measurement_profile("TrendPullback")
    assert pv["SupportDipLong"] == has_measurement_profile("SupportDipLong")
    assert pv["CrowdFade"] == has_measurement_profile("CrowdFade")


# ── IMP-377 측정프로필 디커플 + setup_conditions emit (4 fade/swing 엔진) ──────


def test_measurement_profiles_decoupled_from_gating():
    """4 엔진: 측정 프로필 보유(has_measurement_profile)하되 entry 게이팅(has_verified_profile)은 불변."""
    import engine.decide.signal.engine_profile as ep
    from engine.execute.execution.setup_quality_gate import has_verified_profile
    for e in ("CrowdFade", "SpotPerpCVD", "MaxPainPin", "MTFConfluenceSwing"):
        assert ep.has_measurement_profile(e) is True          # 측정 = real conditions
        assert has_verified_profile(e) is False               # 게이팅 = 불변(EXEMPT 유지)
        assert e in ep._PROFILE_EXEMPT                         # drift guard 유지
        assert e not in ep._PROFILES                           # _PROFILES(게이팅) 미편입


def test_measurement_helper_keys_match_profiles():
    """emit helper 키 == 측정 프로필 key_conditions → strength 가 0.5 generic fallback 안 됨."""
    import engine.decide.signal.engine_profile as ep
    from trade.strategy.engines.setup_primitives import (
        crowd_fade_conditions, spot_perp_cvd_conditions,
        max_pain_pin_conditions, mtf_confluence_conditions)
    cf = crowd_fade_conditions(z=3.0, thr=2.0, div=0.4, taker=0.7, side="short")
    assert set(cf) == set(ep.get_measurement_profile("CrowdFade").key_conditions)
    cvd = spot_perp_cvd_conditions(z=3.0, thr=2.0, div=0.15, perp_imb=0.4, side="short")
    assert set(cvd) == set(ep.get_measurement_profile("SpotPerpCVD").key_conditions)
    mpp = max_pain_pin_conditions(distance_pct=3.0, expiry_days=1.0, total_oi=150.0, min_oi=100.0)
    assert set(mpp) == set(ep.get_measurement_profile("MaxPainPin").key_conditions)
    mtf = mtf_confluence_conditions(proximity=0.005, pullback_tol=0.015, rvol=2.5,
                                    min_rvol=1.5, rs_pct=85.0, rs_min_pct=60.0, side="long")
    assert set(mtf) == set(ep.get_measurement_profile("MTFConfluenceSwing").key_conditions)
    # strength 가 real(≠0.5 generic)
    assert ep.weighted_condition_strength("CrowdFade", cf) != 0.5


def test_fade_conditions_sign_correct_by_side():
    """fade 엔진 부호: side 별 taker/perp_chase 가 올바른 방향으로 강해진다(부호 뒤집힘 차단)."""
    from trade.strategy.engines.setup_primitives import crowd_fade_conditions, spot_perp_cvd_conditions
    # CrowdFade short: taker<1 일수록 강 / long: taker>1 일수록 강
    s_strong = crowd_fade_conditions(z=2.0, thr=2.0, div=0.1, taker=0.70, side="short")["taker_aggression"]
    s_weak = crowd_fade_conditions(z=2.0, thr=2.0, div=0.1, taker=0.95, side="short")["taker_aggression"]
    assert s_strong > s_weak
    l_strong = crowd_fade_conditions(z=2.0, thr=2.0, div=0.1, taker=1.30, side="long")["taker_aggression"]
    l_weak = crowd_fade_conditions(z=2.0, thr=2.0, div=0.1, taker=1.05, side="long")["taker_aggression"]
    assert l_strong > l_weak
    # SpotPerpCVD long fade: perp_imb<0(매도추격) 클수록 강 / short: perp_imb>0 클수록 강
    lp = spot_perp_cvd_conditions(z=2.0, thr=2.0, div=0.1, perp_imb=-0.4, side="long")["perp_chase_imbalance"]
    lp0 = spot_perp_cvd_conditions(z=2.0, thr=2.0, div=0.1, perp_imb=0.4, side="long")["perp_chase_imbalance"]
    assert lp > 0 and lp0 == 0.0   # 반대부호(추종)는 0
    sp = spot_perp_cvd_conditions(z=2.0, thr=2.0, div=0.1, perp_imb=0.4, side="short")["perp_chase_imbalance"]
    assert sp > 0


def test_measurement_helpers_denom_guards():
    """env-misconfig 분모(thr/min_oi/pullback_tol/min_rvol/rs denom)=0 → 0.5 fallback(크래시 X)."""
    from trade.strategy.engines.setup_primitives import (
        crowd_fade_conditions, spot_perp_cvd_conditions,
        max_pain_pin_conditions, mtf_confluence_conditions)
    assert crowd_fade_conditions(z=1.0, thr=0.0, div=0.1, taker=0.9, side="short")["div_zscore_extreme"] == 0.5
    assert spot_perp_cvd_conditions(z=1.0, thr=0.0, div=0.1, perp_imb=0.1, side="short")["cvd_div_zscore"] == 0.5
    assert max_pain_pin_conditions(distance_pct=3.0, expiry_days=1.0, total_oi=150.0, min_oi=0.0)["oi_conviction"] == 0.5
    g = mtf_confluence_conditions(proximity=0.01, pullback_tol=0.0, rvol=2.0, min_rvol=0.0,
                                  rs_pct=None, rs_min_pct=100.0, side="long")
    assert g["pullback_tightness"] == 0.5 and g["rvol_expansion"] == 0.5 and g["rs_leadership"] == 0.5
