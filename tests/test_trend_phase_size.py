"""S2-(a) TrendPhase 역국면 사이즈 축소 단위테스트 (MARKET_PHASE_READING_REDESIGN §3-2).

down-only·정렬중립 no-op·데드밴드·floor·rollback 계약 검증. 방향 veto 아님(size만).
"""
from __future__ import annotations

from types import SimpleNamespace as S

import pytest

from engine.execute.execution.trend_phase_size import trend_phase_size_factor


def _snap(bias):
    return S(trend_phase=S(phase="x", phase_bias=bias))


@pytest.fixture(autouse=True)
def _enable(monkeypatch):
    monkeypatch.setenv("CRYPTO_TREND_PHASE_SIZE_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_TREND_PHASE_SIZE_FLOOR", raising=False)


def test_counter_long_in_markdown_suppressed():
    """롱 + markdown(숏우호 bias<0) → down-scale, |bias| 클수록 더 축소."""
    assert trend_phase_size_factor(_snap(-0.7), "long") == pytest.approx(0.3)
    assert trend_phase_size_factor(_snap(-0.5), "long") == pytest.approx(0.5)


def test_counter_short_in_markup_suppressed():
    """숏 + markup(롱우호 bias>0) → down-scale(대칭)."""
    assert trend_phase_size_factor(_snap(0.6), "short") == pytest.approx(0.4)


def test_aligned_no_boost():
    """정렬(숏+markdown / 롱+markup) → 1.0(no-op, 부스트 없음=보수)."""
    assert trend_phase_size_factor(_snap(-0.7), "short") == 1.0
    assert trend_phase_size_factor(_snap(0.6), "long") == 1.0


def test_neutral_and_deadband_noop():
    """중립(bias≈0)·약한 역bias(데드밴드 <0.3) → 1.0."""
    assert trend_phase_size_factor(_snap(0.0), "long") == 1.0
    assert trend_phase_size_factor(_snap(-0.2), "long") == 1.0
    assert trend_phase_size_factor(_snap(0.25), "short") == 1.0


def test_down_only_floor():
    """floor 적용 — 최강 역국면(-1.0)에서도 floor 미만 안 내려감, >1.0 절대 없음."""
    f = trend_phase_size_factor(_snap(-1.0), "long")
    assert 0.1 <= f <= 1.0
    assert f == pytest.approx(0.3)  # default floor


def test_floor_env_override(monkeypatch):
    monkeypatch.setenv("CRYPTO_TREND_PHASE_SIZE_FLOOR", "0.5")
    assert trend_phase_size_factor(_snap(-0.9), "long") == pytest.approx(0.5)  # 1-0.9=0.1<floor → 0.5


def test_disabled_rollback(monkeypatch):
    monkeypatch.setenv("CRYPTO_TREND_PHASE_SIZE_ENABLED", "0")
    assert trend_phase_size_factor(_snap(-0.7), "long") == 1.0


def test_no_trend_phase_noop():
    assert trend_phase_size_factor(S(trend_phase=None), "long") == 1.0
    assert trend_phase_size_factor(S(), "long") == 1.0


def test_never_exceeds_one():
    """어떤 bias·side 조합도 >1.0 불가(위험 증가 차단)."""
    for b in (-1.0, -0.6, -0.3, 0.0, 0.3, 0.6, 1.0):
        for side in ("long", "short"):
            assert trend_phase_size_factor(_snap(b), side) <= 1.0
