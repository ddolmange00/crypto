"""engine_presets.py 단위 테스트."""

from __future__ import annotations

import pytest

from engine.infra.backtest.engine_presets import (
    ENGINE_BREAKDOWN,
    ENGINE_CROWDED_SQUEEZE,
    ENGINE_CVD,
    ENGINE_DONCHIAN_VOLUME,
    ENGINE_ELLIOTT,
    ENGINE_SESSION_RANGE,
    ENGINE_TREND_PULLBACK,
    PRESETS,
    list_presets,
    resolve_preset,
)


def test_all_returns_none():
    assert resolve_preset("ALL") is None


def test_all_lowercase_works():
    """이름 대소문자 무관."""
    assert resolve_preset("all") is None


def test_core_preset_contents():
    s = resolve_preset("CORE")
    assert s == {ENGINE_TREND_PULLBACK, ENGINE_BREAKDOWN}


def test_top5_preset_size():
    s = resolve_preset("TOP5_1H")
    assert len(s) == 5
    assert ENGINE_TREND_PULLBACK in s
    assert ENGINE_ELLIOTT in s
    assert ENGINE_CVD in s


def test_unknown_preset_raises():
    with pytest.raises(ValueError, match="Unknown preset"):
        resolve_preset("NONEXISTENT")


def test_list_presets_includes_all():
    names = list_presets()
    assert "ALL" in names
    assert "CORE" in names
    assert "TREND_HUNTER" in names
    assert "DIVERGENCE_PACK" in names
    assert "SQUEEZE_LAB" in names
    assert "BREAKOUT_LAB" in names
    assert "SESSION_RANGE_LAB" in names


def test_squeeze_lab_preset_contents():
    s = resolve_preset("SQUEEZE_LAB")
    assert ENGINE_CROWDED_SQUEEZE in s


def test_breakout_lab_preset_contents():
    s = resolve_preset("BREAKOUT_LAB")
    assert ENGINE_DONCHIAN_VOLUME in s
    assert ENGINE_SESSION_RANGE in s


def test_session_range_lab_preset_contents():
    s = resolve_preset("SESSION_RANGE_LAB")
    assert ENGINE_SESSION_RANGE in s


def test_all_presets_have_at_least_one_engine():
    """ALL 외 모든 세트는 최소 1개 엔진 (TRAP_HUNTER는 §R3로 Spring 단독)."""
    for name, engines in PRESETS.items():
        if engines is None:
            continue
        assert len(engines) >= 1, f"{name} 세트가 비어있음"


def test_preset_engine_ids_match_class_names():
    """preset에 사용된 엔진 ID가 실제 시그널 엔진 클래스명과 일치."""
    from engine.infra.backtest import simulator as sim
    actual_class_names = {type(e).__name__ for e in sim.BacktestSimulator()._engines}
    for name, engines in PRESETS.items():
        if engines is None:
            continue
        for eid in engines:
            assert eid in actual_class_names, f"{name}에 {eid} 있으나 simulator 엔진 리스트 없음"
