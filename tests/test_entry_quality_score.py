"""tests/test_entry_quality_score.py — EQS 단일 자리품질 계측 (Phase A1, 2026-06-13).

검증: RR 공식(long/short·부호)·grade 경계(SEQ 결정경계 재사용)·room/position 주입·None 가드.
"""
import pytest

from engine.observe.analysis.entry_quality_score import (
    EntryQualityScore,
    compute_entry_quality_score,
    compute_rr,
    grade_from_rr,
    entry_ev,
    is_negative_ev,
    default_win_prior,
)
from engine.decide.grade.seq_thresholds import SEQ_RR_ABS_MIN
from engine.decide.signal.seq_quality import (
    SEQ_RR_ABS_MIN,
    SEQ_LIVE_RR_MIN,
    SEQ_RR_ENTER_NOW,
)


# ── compute_rr ──────────────────────────────────────────────────────────────
def test_rr_long_basic():
    # entry 100.8 / sl 99 (risk 1.8) / tp 102 (reward 1.2) → 외부AI 예시 RR 0.67
    rr = compute_rr(100.8, 99.0, 102.0, "long")
    assert rr == pytest.approx(0.667, abs=0.002)


def test_rr_short_basic():
    # short: entry 100 / sl 102 (risk 2) / tp 96 (reward 4) → RR 2.0
    rr = compute_rr(100.0, 102.0, 96.0, "short")
    assert rr == pytest.approx(2.0, abs=0.001)


def test_rr_long_good():
    # entry 100 / sl 98 (risk 2) / tp 106 (reward 6) → RR 3.0
    assert compute_rr(100.0, 98.0, 106.0, "long") == pytest.approx(3.0)


def test_rr_invalid_returns_none():
    assert compute_rr(0, 99, 102, "long") is None          # entry<=0
    assert compute_rr(100, 100, 102, "long") is None        # risk<=0 (sl==entry)
    assert compute_rr(100, 99, 100, "long") is None         # reward<=0 (tp==entry)
    assert compute_rr(100, 99, 102, "sideways") is None     # bad side
    assert compute_rr(None, 99, 102, "long") is None        # None
    assert compute_rr("x", 99, 102, "long") is None         # non-numeric


def test_rr_short_inverted_coords_none():
    # short 인데 tp>entry (reward<0) → None
    assert compute_rr(100.0, 102.0, 105.0, "short") is None


def test_rr_non_finite_rejected():
    # inf/nan 거부(Codex S2) — rr=inf/grade 오염 차단
    assert compute_rr(100.0, 99.0, float("inf"), "long") is None
    assert compute_rr(float("nan"), 99.0, 102.0, "long") is None
    assert compute_rr(100.0, float("inf"), 102.0, "long") is None


# ── grade_from_rr (SEQ 경계 재사용) ──────────────────────────────────────────
def test_grade_boundaries_use_seq_thresholds():
    # 검증된 SEQ 결정경계와 1:1
    assert grade_from_rr(None) is None
    assert grade_from_rr(SEQ_RR_ABS_MIN - 0.01) == "poor"     # <1.0
    assert grade_from_rr(SEQ_RR_ABS_MIN) == "weak"            # 1.0 ≤ rr < 1.3
    assert grade_from_rr(SEQ_LIVE_RR_MIN - 0.01) == "weak"
    assert grade_from_rr(SEQ_LIVE_RR_MIN) == "fair"           # 1.3 ≤ rr < 2.0
    assert grade_from_rr(SEQ_RR_ENTER_NOW - 0.01) == "fair"
    assert grade_from_rr(SEQ_RR_ENTER_NOW) == "good"          # ≥2.0
    assert grade_from_rr(5.0) == "good"


def test_grade_monotonic():
    grades = [grade_from_rr(r) for r in (0.5, 1.1, 1.5, 2.5)]
    assert grades == ["poor", "weak", "fair", "good"]


# ── compute_entry_quality_score ─────────────────────────────────────────────
def test_eqs_full():
    eqs = compute_entry_quality_score(
        100.0, 98.0, 106.0, "long",
        room_fav_r=2.5, room_sufficient=True, position_in_range=0.2,
    )
    assert isinstance(eqs, EntryQualityScore)
    assert eqs.rr == pytest.approx(3.0)
    assert eqs.grade == "good"
    assert eqs.room_fav_r == 2.5
    assert eqs.room_sufficient is True
    assert eqs.position_in_range == 0.2
    assert eqs.components_complete is True


def test_eqs_poor_chase_position():
    # 끝물 chase: RR 0.67(poor) + 저항 코앞(position 0.95)
    eqs = compute_entry_quality_score(
        100.8, 99.0, 102.0, "long",
        room_fav_r=0.4, room_sufficient=False, position_in_range=0.95,
    )
    assert eqs.grade == "poor"
    assert eqs.position_in_range == 0.95
    assert eqs.components_complete is True


def test_eqs_rr_only_no_room():
    eqs = compute_entry_quality_score(100.0, 98.0, 106.0, "long")
    assert eqs is not None
    assert eqs.rr == pytest.approx(3.0)
    assert eqs.room_fav_r is None
    assert eqs.components_complete is False  # room 없음


def test_eqs_none_when_no_rr_no_room():
    # rr 산출불가 + room 미주입 → None
    assert compute_entry_quality_score(100.0, 100.0, 102.0, "long") is None


def test_eqs_room_only_when_rr_unavailable():
    # rr 산출불가지만 room 주입 → 레코드 보존(grade None)
    eqs = compute_entry_quality_score(
        100.0, 100.0, 102.0, "long", room_fav_r=1.5,
    )
    assert eqs is not None
    assert eqs.rr is None
    assert eqs.grade is None
    assert eqs.room_fav_r == 1.5
    assert eqs.components_complete is False


# ── EV Stage-1 (2026-07-05, 07_entry EV 개편) ──────────────────────────────────────────────
def test_entry_ev_formula():
    # EV = p_win×RR − (1−p_win)×1R
    assert entry_ev(1.0, 0.5) == 0.0
    assert entry_ev(2.0, 0.5) == 0.5
    assert entry_ev(3.0, 0.5) == 1.0
    assert entry_ev(1.0, 0.25) == pytest.approx(0.25 * 1.0 - 0.75)  # −0.5
    assert entry_ev(None) is None                                    # rr 산출불가


def test_entry_ev_p_win_clamped():
    # p_win 은 (0,1) 로 클램프 — 경계 폭주 방지
    assert entry_ev(2.0, 0.0) == pytest.approx(1e-6 * 2.0 - (1 - 1e-6))
    assert entry_ev(2.0, 1.5) == pytest.approx((1 - 1e-6) * 2.0 - 1e-6)


def test_default_win_prior_from_seq_abs_min():
    # 미설정 시 breakeven(1/(1+SEQ_RR_ABS_MIN)) 유도 — SEQ_RR_ABS_MIN=1.0 → 0.5
    assert default_win_prior() == pytest.approx(1.0 / (1.0 + SEQ_RR_ABS_MIN))


def test_default_win_prior_env_override(monkeypatch):
    monkeypatch.setenv("CRYPTO_EV_WIN_PRIOR", "0.6")
    assert default_win_prior() == pytest.approx(0.6)
    monkeypatch.setenv("CRYPTO_EV_WIN_PRIOR", "1.5")   # 범위 밖 → breakeven fallback
    assert default_win_prior() == pytest.approx(1.0 / (1.0 + SEQ_RR_ABS_MIN))
    monkeypatch.setenv("CRYPTO_EV_WIN_PRIOR", "junk")  # 파싱 실패 → fallback
    assert default_win_prior() == pytest.approx(1.0 / (1.0 + SEQ_RR_ABS_MIN))


def test_is_negative_ev_preserves_rr_poor():
    """⭐거동 보존 lock: default p_win 에서 is_negative_ev(rr) == (grade_from_rr(rr)=='poor').
    zone_scenario rr_poor 컷을 EV 축으로 재표현해도 진입 거동 byte-identical(env ABS_MIN 무관)."""
    for rr in (0.1, 0.5, 0.8, 0.99, 1.0, 1.01, 1.3, 2.0, 3.0, 10.0):
        assert is_negative_ev(rr) == (grade_from_rr(rr) == "poor"), f"rr={rr} 거동 발산"
    assert is_negative_ev(None) is True   # rr 산출불가 → 거부(현행 `_entry_rr is None` 보존)


def test_is_negative_ev_default_byte_identical_on_grid():
    """⭐라이브(default SEQ_RR_ABS_MIN=1.0) round-3 격자 전 rr 에서 is_negative_ev ⟺ grade_from_rr=='poor'
    발산 0 (2-lens REFUTE 실측 lock, 2026-07-05). p=0.5 정확 이진이라 byte-identical."""
    assert SEQ_RR_ABS_MIN == 1.0, "이 lock 은 default ABS_MIN=1.0 전제(env override 시 test_..._env_override 참조)"
    for k in list(range(970, 1031)) + [1, 100, 500, 999, 1001, 1300, 2000, 3000, 10000]:
        rr = round(k / 1000.0, 3)
        assert is_negative_ev(rr) == (grade_from_rr(rr) == "poor"), f"rr={rr} 발산(라이브)"


def test_is_negative_ev_env_override_boundary_known():
    """env override(ABS_MIN≠1.0)로 p 가 비이진이면 rr==ABS_MIN 경계 1틱 발산 가능(신 컷 미세 보수적=더 거부).
    실측 확인값(2-lens S1): A=2.0 → p=1/3(비이진), rr==2.0 에서 EV 미세 음수→거부. 라이브 default(1.0)는
    무발산이라 안전 — 이 발산은 env override 전용·자금영향 0(진입 1건)임을 문서로 lock(0-A 정직)."""
    p = 1.0 / (1.0 + 2.0)                      # A=2.0 → p=1/3(비이진)
    assert is_negative_ev(2.0, p) is True      # 신 컷: rr==A 거부(보수적 발산)
    assert (2.0 < 2.0) is False                # 구 컷: rr==A 통과
    assert is_negative_ev(1.9, p) == (1.9 < 2.0)   # 경계 밖 일치(True)
    assert is_negative_ev(2.1, p) == (2.1 < 2.0)   # 경계 밖 일치(False)
