"""Phase 4 — epoch 성과 귀속(epoch_metrics) 순수함수 단위 테스트.

판정은 **이전 epoch 대비 delta**(절대 vs 0 아님, Codex S0 수정 반영).
"""
from __future__ import annotations

from types import SimpleNamespace

from engine.review.epoch_metrics import (
    _ci_z,
    _norm_ppf,
    assign_epochs,
    build_epochs,
    classify_flag,
    epoch_stats,
)


def _pos(build_id, r_net):
    return SimpleNamespace(build_id=build_id, r_multiple_net=r_net)


def _ver(build_id, flags, ts="2026-06-03T10:00:00+09:00"):
    return {"build_id": build_id, "ts": ts, "date": ts[:10], "note": "x", "flags_changed": flags}


# ─── flag 분류 ───────────────────────────────────────────────────────────────

def test_classify_flag():
    assert classify_flag("CRYPTO_SCALP_1M_ENABLED") == "separable"   # 내장 엔진 ON
    assert classify_flag("CRYPTO_MULTI_TF_ENABLED") == "separable"
    assert classify_flag("CRYPTO_UNIVERSE_TIER") == "separable"       # 심볼/유니버스
    assert classify_flag("CRYPTO_SEQ_ENABLED") == "in_place"          # 게이트 토글
    assert classify_flag("CRYPTO_KELLY_FRACTION") == "in_place"
    assert classify_flag("CRYPTO_SCALP_1M_VOL_MULT") == "in_place"    # 기존엔진 튜닝
    assert classify_flag("CRYPTO_TELEGRAM_ENABLED") == "cosmetic"
    # 인식된 전략플래그 = in_place
    assert classify_flag("CRYPTO_PROMOTION_REQUIRE_TREND_FLIP") == "in_place"
    assert classify_flag("CRYPTO_TRADING_MODE") == "in_place"
    # 미인식 = unknown (절단하되 별도 노출)
    assert classify_flag("CRYPTO_TOTALLY_NOVEL_THING") == "unknown"
    assert classify_flag("") == "cosmetic"                            # 빈 값 무시


def test_classify_flag_optional_engine_needs_injected_list():
    """Codex S0: optional 엔진 ENABLE(KELTNER_RSI 등)은 caller 주입 시 분리형.

    주입 안 하면 'RSI' 토큰 때문에 in_place 로 오분류 → caller 가 SSOT 목록을 줘야 한다.
    """
    flag = "CRYPTO_KELTNER_RSI_ENABLED"
    assert classify_flag(flag) == "in_place"                          # 주입 X → RSI 토큰에 걸림
    assert classify_flag(flag, [flag]) == "separable"                 # 주입 O → 새 엔진(분리형)
    # 주입돼도 게이트/심볼은 영향 없음
    assert classify_flag("CRYPTO_SEQ_ENABLED", [flag]) == "in_place"


def test_all_known_optional_engine_flags_separable():
    """Codex S0: dashboard 6 + bot.py 4 = 10개 전체가 주입 시 분리형(절단 안 함)."""
    full = (
        "CRYPTO_KELTNER_RSI_ENABLED", "CRYPTO_ALMA_STOCH_ENABLED",
        "CRYPTO_LIQUIDITY_GAP_ENABLED", "CRYPTO_CROWDED_SQUEEZE_ENABLED",
        "CRYPTO_DONCHIAN_VOLUME_ENABLED", "CRYPTO_SESSION_RANGE_BREAKOUT_ENABLED",
        "CRYPTO_HTF_SWING_FAILURE_ENABLED", "CRYPTO_LONG_SHORT_RATIO_ENABLED",
        "CRYPTO_FEAR_GREED_ENABLED", "CRYPTO_MTF_SWING_ENABLED",
    )
    for f in full:
        assert classify_flag(f, full) == "separable", f
    # 게이트/사이징은 주입돼도 in_place 유지
    assert classify_flag("CRYPTO_SEQ_ENABLED", full) == "in_place"
    assert classify_flag("CRYPTO_KELLY_ENABLED", full) == "in_place"
    assert classify_flag("CRYPTO_DUPLICATE_GUARD_ENABLED", full) == "in_place"


def test_tier_filter_not_misclassified_as_separable():
    """Codex S0: TIER_FILTER(기존 진입 score/block 변경) 는 in_place — 'TIER' substring 오매칭 금지."""
    assert classify_flag("CRYPTO_RSI_TIER_FILTER_ENABLED") == "in_place"
    assert classify_flag("CRYPTO_ADX_TIER_FILTER_ENABLED") == "in_place"
    # 단 universe tier 확장은 여전히 분리형(UNIVERSE 가 커버)
    assert classify_flag("CRYPTO_UNIVERSE_TIER") == "separable"


def test_log_overmatch_and_learning_flags_in_place():
    """Codex S0: bare 'LOG' 과매칭 금지 + 학습루프 플래그는 in_place(전 엔진 오염 위험)."""
    # 학습 입력 경로 — cosmetic 으로 빠지면 안 됨(LOG 과매칭 방지)
    assert classify_flag("CRYPTO_AINC_TRADE_LOG") == "in_place"
    assert classify_flag("CRYPTO_SELF_EVOLUTION_ENABLED") == "in_place"
    assert classify_flag("CRYPTO_AI_NATIVE_ENABLED") == "in_place"
    # 진짜 로깅/표시 설정은 cosmetic 유지
    assert classify_flag("CRYPTO_LOG_FILE") == "cosmetic"
    assert classify_flag("CRYPTO_DASHBOARD_EXPORT_ENABLED") == "cosmetic"


# ─── epoch 할당 ──────────────────────────────────────────────────────────────

def test_assign_epochs_only_separable_cosmetic_skip():
    vlog = [
        _ver("v-a", [], ts="2026-06-01T00:00:00"),                       # 변경X → 0
        _ver("v-b", ["CRYPTO_SCALP_1M_ENABLED"], ts="2026-06-02T00:00:00"),  # 분리형 → 0
        _ver("v-c", ["CRYPTO_SEQ_RR_ENTER_NOW"], ts="2026-06-03T00:00:00"),  # in_place → 1
        _ver("v-d", ["CRYPTO_TELEGRAM_ENABLED"], ts="2026-06-04T00:00:00"),  # cosmetic → 1
        _ver("v-e", ["CRYPTO_WEIRD_UNKNOWN"], ts="2026-06-05T00:00:00"),     # 미인식 → 2(절단)
    ]
    assert assign_epochs(vlog) == {"v-a": 0, "v-b": 0, "v-c": 1, "v-d": 1, "v-e": 2}


def test_optional_engine_flag_does_not_cut_when_injected():
    """Codex S0: optional 엔진 ON(주입목록)은 분리형 → epoch 안 끊음(잘못된 절단 방지)."""
    eng = ["CRYPTO_KELTNER_RSI_ENABLED"]
    vlog = [
        _ver("v-a", [], ts="2026-06-01T00:00:00"),
        _ver("v-b", ["CRYPTO_KELTNER_RSI_ENABLED"], ts="2026-06-02T00:00:00"),  # 새 엔진 → 절단X
        _ver("v-c", ["CRYPTO_KELLY_FRACTION"], ts="2026-06-03T00:00:00"),       # in_place → 절단
    ]
    m = assign_epochs(vlog, engine_enable_flags=eng)
    assert m == {"v-a": 0, "v-b": 0, "v-c": 1}


def test_assign_epochs_sorts_by_ts_out_of_order():
    # 파일 순서가 뒤섞여도 ts 정렬로 올바른 epoch (Codex S0)
    vlog = [
        _ver("v-late", ["CRYPTO_KELLY_FRACTION"], ts="2026-06-05T00:00:00"),
        _ver("v-early", [], ts="2026-06-01T00:00:00"),
    ]
    m = assign_epochs(vlog)
    assert m["v-early"] == 0 and m["v-late"] == 1


def test_duplicate_build_id_keeps_first_epoch():
    # 동일 build_id 재등장 → 첫 epoch 유지(나중 epoch 오귀속 차단, Codex S0)
    vlog = [
        _ver("v-dup", [], ts="2026-06-01T00:00:00"),
        _ver("v-cut", ["CRYPTO_SEQ_RR_ENTER_NOW"], ts="2026-06-02T00:00:00"),
        _ver("v-dup", ["CRYPTO_KELLY_FRACTION"], ts="2026-06-03T00:00:00"),  # 재사용
    ]
    assert assign_epochs(vlog)["v-dup"] == 0   # 첫 등장(epoch 0) 유지


def test_unknown_build_is_zero():
    stats = epoch_stats([_pos("v-unset", 0.1), _pos("v-ghost", -0.2)], {"v-x": 1})
    assert [e["epoch"] for e in stats["epochs"]] == [0]
    assert stats["epochs"][0]["verdict"] == "baseline"   # epoch0 = baseline(비교대상 없음)


# ─── 통계: inverse-normal + Bonferroni ────────────────────────────────────────

def test_norm_ppf_known_values():
    assert abs(_norm_ppf(0.975) - 1.959964) < 1e-4
    assert abs(_norm_ppf(0.95) - 1.644854) < 1e-4


def test_ci_z_two_sided_bonferroni():
    assert abs(_ci_z(1) - 1.959964) < 1e-3   # 양측 95%
    assert _ci_z(5) > _ci_z(1)               # K 클수록 z 증가
    assert _ci_z(50) > _ci_z(20)             # cap 없음 (Codex S1)


# ─── delta 판정 ───────────────────────────────────────────────────────────────

def test_baseline_epoch_has_no_verdict():
    pos = [_pos("v-a", -0.5) for _ in range(40)]
    e = epoch_stats(pos, {"v-a": 0})["epochs"][0]
    assert e["verdict"] == "baseline" and e["delta_vs_prev"] is None


def test_improving_when_delta_lcb_positive():
    # epoch0 평균 -0.5, epoch1 평균 +0.5 → 큰 개선, 작은 분산 → improving
    pos = [_pos("v-a", -0.5 + (0.01 if i % 2 else -0.01)) for i in range(40)]
    pos += [_pos("v-b", 0.5 + (0.01 if i % 2 else -0.01)) for i in range(40)]
    stats = epoch_stats(pos, {"v-a": 0, "v-b": 1})
    e1 = next(e for e in stats["epochs"] if e["epoch"] == 1)
    assert e1["delta_vs_prev"] > 0 and e1["delta_lcb"] > 0 and e1["verdict"] == "improving"


def test_degrading_when_delta_ucb_negative():
    # epoch1 이 epoch0 보다 확연히 나쁨 → degrading
    pos = [_pos("v-a", 0.5 + (0.01 if i % 2 else -0.01)) for i in range(40)]
    pos += [_pos("v-b", -0.5 + (0.01 if i % 2 else -0.01)) for i in range(40)]
    stats = epoch_stats(pos, {"v-a": 0, "v-b": 1})
    e1 = next(e for e in stats["epochs"] if e["epoch"] == 1)
    assert e1["delta_ucb"] < 0 and e1["verdict"] == "degrading"


def test_key_insight_negative_epoch_can_still_improve():
    """핵심(Codex S0): 절대 -0.1 이어도 baseline -0.5 대비면 improving 이어야."""
    pos = [_pos("v-a", -0.5 + (0.01 if i % 2 else -0.01)) for i in range(50)]   # 여전히 손실
    pos += [_pos("v-b", -0.1 + (0.01 if i % 2 else -0.01)) for i in range(50)]  # 손실이나 개선
    stats = epoch_stats(pos, {"v-a": 0, "v-b": 1})
    e1 = next(e for e in stats["epochs"] if e["epoch"] == 1)
    assert e1["avg_net_r"] < 0                 # 절대로는 여전히 마이너스
    assert e1["verdict"] == "improving"        # 그러나 직전 대비 개선


def test_accumulating_when_prev_or_cur_under_min():
    pos = [_pos("v-a", -0.3) for _ in range(40)] + [_pos("v-b", 0.3) for _ in range(10)]
    stats = epoch_stats(pos, {"v-a": 0, "v-b": 1})
    e1 = next(e for e in stats["epochs"] if e["epoch"] == 1)
    assert e1["verdict"] == "accumulating"     # epoch1 n=10 < 30


def test_build_epochs_exposes_boundaries():
    vlog = [
        _ver("v-a", [], ts="2026-06-01T00:00:00"),
        _ver("v-b", ["CRYPTO_SEQ_RR_ENTER_NOW"], ts="2026-06-02T00:00:00"),
    ]
    pos = [_pos("v-a", -0.2), _pos("v-b", 0.3)]
    out = build_epochs(pos, vlog)
    assert out["boundaries"] and out["boundaries"][0]["epoch"] == 1
    assert out["boundaries"][0]["cut_flags"] == ["CRYPTO_SEQ_RR_ENTER_NOW"]
    assert out["regime_confounded"] is True
