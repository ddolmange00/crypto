"""tests/test_seq_ev_parity.py — EV Stage-2 S2-b 거동보존 증명 (2026-07-05).

decide_entry_mode 의 RR 문턱 → EV-margin 등가 재표현이 p_win 미주입(None)에서
구 로직과 판정(mode·size_mult) **완전 일치**함을 rr 격자 × age × momentum × rvol
전수 대조로 증명한다. 구 로직 참조 구현 = 재표현 직전 코드 그대로(테스트 로컬).
"""
from __future__ import annotations

from engine.risk.risk.seq_quality import (
    ENTER_LIMIT,
    ENTER_LIMIT_CONSERVATIVE,
    ENTER_NOW,
    QUEUE_PULLBACK,
    SEQ_LIVE_RR_MIN,
    SEQ_RR_ABS_MIN,
    SEQ_RR_ENTER_NOW,
    SEQ_RVOL_MOM_HIGH,
    SEQ_SIZE_FRESH_CONS,
    SEQ_SIZE_STALE,
    SKIP,
    SignalHealth,
    decide_entry_mode,
)


def _legacy_decide(health: SignalHealth):
    """구 decide_entry_mode 판정 로직 (EV 재표현 직전 — RR 하드컷 원형) 참조 구현.

    반환 = (mode, size_mult) 만 (reason 은 저널 텍스트 — 판정 아님)."""
    if health.momentum == "Broken":
        return (SKIP, 0.0)
    if health.drift_quality == "얇은 추격":
        return (QUEUE_PULLBACK, 0.0)

    rr = health.live_rr
    if rr is not None and rr < SEQ_RR_ABS_MIN:
        return (SKIP, 0.0)
    if rr is None:
        return (ENTER_LIMIT, 1.0)

    label = health.age_label
    rvol = health.rvol

    if label == "Fresh":
        if rr >= SEQ_RR_ENTER_NOW:
            return (ENTER_NOW, 1.0)
        if rr >= SEQ_LIVE_RR_MIN:
            return (ENTER_LIMIT_CONSERVATIVE, SEQ_SIZE_FRESH_CONS)
        return (QUEUE_PULLBACK, 1.0)

    if label == "Warm":
        if rr >= SEQ_RR_ENTER_NOW and health.momentum == "Intact":
            return (ENTER_LIMIT, 1.0)
        return (QUEUE_PULLBACK, 1.0)

    if label == "Stale":
        if rr >= SEQ_RR_ENTER_NOW and rvol is not None and rvol > SEQ_RVOL_MOM_HIGH:
            return (ENTER_LIMIT_CONSERVATIVE, SEQ_SIZE_STALE)
        return (QUEUE_PULLBACK, 1.0)

    if health.momentum == "Intact":
        return (QUEUE_PULLBACK, 1.0)
    return (SKIP, 0.0)


def _health(rr, label, momentum, rvol, drift="보통 지속"):
    return SignalHealth(
        age_min=30.0, age_score=40, age_label=label,
        drift_quality=drift, momentum=momentum,
        live_rr=rr, rvol=rvol, data_complete=True,
    )


def test_grid_parity_p_win_none():
    """rr 0.00~3.00(0.01 간격, round-3)×age×momentum×rvol 전수 — 구/신 판정 완전 일치."""
    rr_grid = [None] + [round(i * 0.01, 3) for i in range(0, 301)]
    labels = ("Fresh", "Warm", "Stale", "Expired")
    momenta = ("Intact", "Partial")
    rvols = (None, 0.5, 1.5, 2.5)

    mismatches = []
    for rr in rr_grid:
        for label in labels:
            for mom in momenta:
                for rvol in rvols:
                    h = _health(rr, label, mom, rvol)
                    new = decide_entry_mode(h)          # p_win 미주입 = 현행
                    old = _legacy_decide(h)
                    if (new.mode, new.size_mult) != old:
                        mismatches.append((rr, label, mom, rvol, old, (new.mode, new.size_mult)))
    assert not mismatches, f"parity 발산 {len(mismatches)}건 (선두 5): {mismatches[:5]}"


def test_early_returns_unchanged():
    """rr 무관 조기 반환(Broken/얇은 추격) 거동 보존."""
    broken = _health(2.5, "Fresh", "Broken", 2.0)
    d = decide_entry_mode(broken)
    assert (d.mode, d.size_mult) == (SKIP, 0.0)

    thin = _health(2.5, "Fresh", "Intact", 0.5, drift="얇은 추격")
    d2 = decide_entry_mode(thin)
    assert (d2.mode, d2.size_mult) == (QUEUE_PULLBACK, 0.0)


def test_rr_none_conservative_pass_preserved():
    """rr None → 기존 ENTER_LIMIT 보수 통과 유지 (is_negative_ev(None)=True 로 SKIP 되지 않음)."""
    h = _health(None, "Fresh", "Intact", 1.5)
    d = decide_entry_mode(h)
    assert (d.mode, d.size_mult) == (ENTER_LIMIT, 1.0)


def test_p_win_differentiates_boundaries():
    """p_win 주입 시 EV 축 차등: 회귀형(0.55) rr=0.9 통과·추세형(0.40) rr=1.2 거부.

    EV(0.9, 0.55)=0.55×0.9−0.45=+0.045 → 절대 floor 통과(구 rr<1.0 SKIP 이던 영역 개방).
    EV(1.2, 0.40)=0.40×1.2−0.60=−0.12 → SKIP(구 rr≥1.0 통과던 영역 엄격화)."""
    h_rev = _health(0.9, "Fresh", "Intact", 1.5)
    d_rev = decide_entry_mode(h_rev, p_win=0.55)
    assert d_rev.mode != SKIP

    h_trend = _health(1.2, "Fresh", "Intact", 1.5)
    d_trend = decide_entry_mode(h_trend, p_win=0.40)
    assert (d_trend.mode, d_trend.size_mult) == (SKIP, 0.0)


def test_ev_margin_env_override(monkeypatch):
    """신규 env 는 명시 override 전용 — margin_now 하향 시 Fresh ENTER_NOW 경계 이동."""
    h = _health(1.5, "Fresh", "Intact", 1.5)
    base = decide_entry_mode(h)
    assert base.mode == ENTER_LIMIT_CONSERVATIVE   # EV(1.5)=0.25R < margin_now 0.5R

    monkeypatch.setenv("CRYPTO_SEQ_EV_MARGIN_NOW", "0.2")
    d = decide_entry_mode(h)
    assert d.mode == ENTER_NOW                     # 0.25R ≥ 0.2R


def test_ev_margin_env_rejects_non_finite(monkeypatch):
    """C3: ±inf env 는 거부(유도값 보존) — `-inf` 가 Fresh rr=1.0 을 ENTER_NOW 로 뒤집던 구멍 봉합."""
    h = _health(1.0, "Fresh", "Intact", 1.5)
    base = decide_entry_mode(h)                     # 유도 margin_now 하 판정
    for bad in ("-inf", "inf", "nan"):
        monkeypatch.setenv("CRYPTO_SEQ_EV_MARGIN_NOW", bad)
        monkeypatch.setenv("CRYPTO_SEQ_EV_MARGIN_LIMIT", bad)
        d = decide_entry_mode(h)
        assert d.mode == base.mode, f"{bad} 가 EV 게이트를 뒤집으면 안 됨(유도값 보존)"
    assert base.mode != ENTER_NOW                   # rr=1.0 EV(0.25R) < margin_now(0.5R) → ENTER_NOW 아님
