"""tests/test_seq_ev_parity.py — SEQ 진입모드 결정매트릭스 계약 (2026-07-05 · graded 갱신 2026-07-15).

decide_entry_mode 의 분기 배선(순서·mode/size 매핑)이 독립 참조 재구현과 rr 격자 × age ×
momentum × rvol 전수 대조로 **완전 일치**함을 증명한다.

⚠️ 2026-07-15 graded −EV 전환("신호는 열고 사이즈로 차별", Kelly-governed): 구 `EV<0 이진 SKIP` →
**deep(EV<−floor)만 hard SKIP**. 얕은 −EV 는 차단하지 않고 age 매트릭스로 흘려 QUEUE/ENTER 라벨을
받되 **최종 사이즈는 Kelly(_compute_size_mult)가 지배**(Kelly f=EV/rr → −EV 를 0 으로 사이징 = 자연
미개방, 중복 하드게이트 제거). 참조 구현도 deep-floor 계약으로 갱신 — 임계(ev_deep_floor_r)는 모듈
재사용, 여기선 분기 순서·mode/size 매핑만 검증한다. EV≥0/얕은−EV 매트릭스는 원형 유지(RR 문턱 등가).
"""
from __future__ import annotations

from trade.entry.entry_quality_score import is_deep_negative_ev
from trade.entry.seq_quality import (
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


def _graded_reference(health: SignalHealth, p_win=None, cost_r: float = 0.0):
    """graded −EV 계약 참조 구현 (decide_entry_mode 분기 배선 독립 재구현).

    반환 = (mode, size_mult) 만. deep → SKIP / rr None → ENTER_LIMIT / 그 외(얕은 −EV 포함) →
    age 매트릭스(원형 RR 문턱, p_win=None 등가). 얕은 −EV 의 실제 미개방은 Kelly 사이징 소관(여기 미검증)."""
    if health.momentum == "Broken":
        return (SKIP, 0.0)
    if health.drift_quality == "얇은 추격":
        return (QUEUE_PULLBACK, 0.0)

    rr = health.live_rr
    # graded −EV deep floor (Kelly-governed): deep 만 SKIP, 얕은 −EV 는 매트릭스로(Kelly 가 사이징).
    if rr is not None and is_deep_negative_ev(rr, p_win, cost_r=cost_r):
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
    """rr 0.00~3.00(0.01 간격, round-3)×age×momentum×rvol 전수 — decide_entry_mode ↔ graded 참조 일치."""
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
                    ref = _graded_reference(h)
                    if (new.mode, new.size_mult) != ref:
                        mismatches.append((rr, label, mom, rvol, ref, (new.mode, new.size_mult)))
    assert not mismatches, f"graded 발산 {len(mismatches)}건 (선두 5): {mismatches[:5]}"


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
    """동일 rr=0.9 서 p_win 차등: 회귀형(0.55)=열림·추세형(0.40)=deep SKIP.

    EV(0.9, 0.55)=0.55×0.9−0.45=+0.045 ≥0 → 매트릭스 통과(SKIP 아님).
    EV(0.9, 0.40)=0.40×0.9−0.60=−0.24 < −0.20(deep floor) → SKIP(구조적 garbage)."""
    h_rev = _health(0.9, "Fresh", "Intact", 1.5)
    d_rev = decide_entry_mode(h_rev, p_win=0.55)
    assert d_rev.mode != SKIP

    h_trend = _health(0.9, "Fresh", "Intact", 1.5)
    d_trend = decide_entry_mode(h_trend, p_win=0.40)
    assert (d_trend.mode, d_trend.size_mult) == (SKIP, 0.0)


def test_shallow_negative_ev_routes_to_matrix_not_hard_skip():
    """graded(Kelly-governed): 얕은 −EV(−floor ≤ EV < 0)는 deep SKIP 아님 → 매트릭스 라벨(QUEUE 등).
    실제 미개방은 Kelly 사이징(−EV→0) 소관 — seq 는 하드차단하지 않는다.
    p_win=0.40, rr=1.1 → EV=0.40×1.1−0.60=−0.16 (−0.20 < −0.16 < 0 = 얕은 −EV) → Fresh rr<1.3 → QUEUE."""
    h = _health(1.1, "Fresh", "Intact", 1.5)
    d = decide_entry_mode(h, p_win=0.40)
    assert d.mode != SKIP                 # deep 아니므로 하드 SKIP 아님
    assert d.mode == QUEUE_PULLBACK       # 매트릭스 Fresh rr<1.3 라우팅


def test_deep_negative_ev_hard_skips():
    """graded: deep −EV(EV < −floor) → 항상 hard SKIP(구조적 garbage floor 불가침).

    p_win=0.40, rr=0.5 → EV=0.40×0.5−0.60=−0.40 ≪ −0.20."""
    for label in ("Fresh", "Warm", "Stale", "Expired"):
        h = _health(0.5, label, "Intact", 2.5)
        d = decide_entry_mode(h, p_win=0.40)
        assert (d.mode, d.size_mult) == (SKIP, 0.0), f"{label} deep −EV 는 SKIP 이어야"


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
