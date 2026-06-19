"""IMP-081 — adaptive_grade 단위테스트."""
from __future__ import annotations

import pytest

from engine.decide.signal.adaptive_grade import (
    GRADE_ORDER,
    compute_grade_cutoff,
    is_grade_allowed,
)


def test_compute_cutoff_returns_c_when_c_has_positive_expectancy():
    trades = (
        [{"grade": "C", "r_multiple": 0.3}] * 15
        + [{"grade": "B", "r_multiple": 0.5}] * 15
    )
    cutoff = compute_grade_cutoff(trades)
    assert cutoff == "C"  # C 도 양수 → 가장 적극적 허용


def test_compute_cutoff_excludes_c_when_negative():
    trades = (
        [{"grade": "C", "r_multiple": -0.5}] * 15   # C 음수
        + [{"grade": "B", "r_multiple": 0.3}] * 15  # B 양수
    )
    cutoff = compute_grade_cutoff(trades)
    assert cutoff == "B"


def test_compute_cutoff_default_when_no_sample():
    cutoff = compute_grade_cutoff([], default_cutoff="A")
    assert cutoff == "A"


def test_compute_cutoff_min_sample_enforced():
    """표본 부족한 grade는 무시."""
    trades = (
        [{"grade": "C", "r_multiple": 0.5}] * 3   # 3건 — min_sample 10 미달
        + [{"grade": "B", "r_multiple": 0.3}] * 15
    )
    cutoff = compute_grade_cutoff(trades, min_sample_per_grade=10)
    assert cutoff == "B"


def test_is_grade_allowed_logic():
    # cutoff=B → A+/A/B 허용, C 차단
    assert is_grade_allowed("A+", "B")
    assert is_grade_allowed("A", "B")
    assert is_grade_allowed("B", "B")
    assert not is_grade_allowed("C", "B")


def test_is_grade_allowed_unknown_grade():
    assert not is_grade_allowed("X", "B")
    assert not is_grade_allowed("B", "Z")


def test_grade_order_constants():
    assert GRADE_ORDER == ("A+", "A", "B", "C")
