"""C-5 pattern_reliability + folklore weapon-disable + thesis_type med-conflict 해소.

설계 SSOT = SIGNAL_SCENARIO_REDESIGN.md §3.1. 기하≠수익(Lo 2000): folklore C등급 차단.
"""
from __future__ import annotations

import os

import pytest

from engine.decide.signal.pattern_reliability import (
    PATTERN_TIER,
    FOLKLORE_ENGINES,
    pattern_tier,
    is_folklore,
)
from engine.decide.thesis.thesis_type import resolve_thesis_type, ThesisType


# ── pattern_tier 라벨 ──
def test_tier_A_engines():
    for eng in ("CupAndHandle", "HeadAndShoulders", "InverseHeadAndShoulders",
                "DoubleBottom", "DoubleTop"):
        assert pattern_tier(eng) == "A", eng


def test_tier_B_engines():
    for eng in ("AscendingTriangle", "DescendingTriangle", "RangeBreakout"):
        assert pattern_tier(eng) == "B", eng


def test_tier_C_folklore_engines():
    for eng in ("SymmetricalTriangle", "BullFlag", "BearFlag", "RisingWedge", "FallingWedge"):
        assert pattern_tier(eng) == "C_folklore", eng
        assert is_folklore(eng) is True


def test_non_pattern_engine_none():
    assert pattern_tier("TrendPullback") is None
    assert pattern_tier("") is None
    assert pattern_tier(None) is None
    assert is_folklore("TrendPullback") is False


def test_folklore_set_matches_tier():
    assert FOLKLORE_ENGINES == frozenset(k for k, v in PATTERN_TIER.items() if v == "C_folklore")
    assert len(FOLKLORE_ENGINES) == 5


# ── folklore weapon-disable (default-OFF, 가역) ──
def _active_engine_names():
    from engine.infra.ops.crypto_entry_plugins import build_entry_signal_plugins_from_registry
    return {p.engine.__class__.__name__ for p in build_entry_signal_plugins_from_registry()}


def test_folklore_default_off():
    """folklore 5종은 default(env 미설정)로 비활성."""
    # env 오염 제거
    for f in ("SYM_TRIANGLE", "BULL_FLAG", "BEAR_FLAG", "RISING_WEDGE", "FALLING_WEDGE"):
        os.environ.pop(f"CRYPTO_CHART_{f}_ENABLED", None)
    names = _active_engine_names()
    for cls in ("SymmetricalTriangleEngine", "BullFlagEngine", "BearFlagEngine",
                "RisingWedgeEngine", "FallingWedgeEngine"):
        assert cls not in names, cls


def test_folklore_reversible_via_env():
    """env=1 명시 시 가역 재활성(weapon-toggle)."""
    os.environ["CRYPTO_CHART_SYM_TRIANGLE_ENABLED"] = "1"
    try:
        assert "SymmetricalTriangleEngine" in _active_engine_names()
    finally:
        os.environ.pop("CRYPTO_CHART_SYM_TRIANGLE_ENABLED", None)


def test_tier_A_B_still_active():
    """A/B 패턴(CupAndHandle·AscendingTriangle 등)은 default ON 유지."""
    names = _active_engine_names()
    assert "CupAndHandleEngine" in names
    assert "AscendingTriangleEngine" in names
    assert "DoubleBottomEngine" in names


# ── thesis_type med-conflict 해소 ──
def test_maxpainpin_now_range_reversal():
    """MaxPainPin: LIQUIDITY_SWEEP → RANGE_REVERSAL 교정(magnet fade)."""
    assert resolve_thesis_type("MaxPainPin") == ThesisType.RANGE_REVERSAL


def test_cvddivergence_trend_pullback():
    assert resolve_thesis_type("CVDDivergence") == ThesisType.TREND_PULLBACK


def test_day5m_breakout():
    assert resolve_thesis_type("Day5m") == ThesisType.BREAKOUT
