"""tests/test_entry_quality_score.py — EQS 단일 자리품질 계측 (Phase A1, 2026-06-13).

검증: RR 공식(long/short·부호)·grade 경계(SEQ 결정경계 재사용)·room/position 주입·None 가드.
"""
import pytest

from engine.observe.analysis.entry_quality_score import (
    EntryQualityScore,
    compute_entry_quality_score,
    compute_rr,
    grade_from_rr,
)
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
