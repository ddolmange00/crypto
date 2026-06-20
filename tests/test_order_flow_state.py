"""C-4 order_flow_state 테스트 — absorption/exhaustion/ambiguous (observe, over_ext relabel).

설계 SSOT = SIGNAL_SCENARIO_REDESIGN.md §5. observe-only(over_ext action 경로 불변).
핵심: ABSORPTION = 저-ext+강한 방향 flow+고거래량(over_ext가 `pass`로 뭉개는 비중복 축).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict

import pytest

from engine.decide.signal.order_flow_state import (
    OrderFlowState,
    classify_order_flow_state,
    ABSORPTION,
    EXHAUSTION,
    AMBIGUOUS,
)


@dataclass
class _V:
    """OverExtensionVerdict 최소 duck-type."""
    ext_score: float
    flow_confirm: float
    hardcap: bool = False
    flow_strong: bool = False
    flow_components: Dict[str, float] = field(default_factory=dict)


# 명시 임계(over_ext 기본과 동대역) — 테스트 결정성.
_THR = (0.80, 0.55, 0.5)


def test_exhaustion_extended_flow_against():
    """확장 + flow 역행 → EXHAUSTION."""
    v = _V(ext_score=0.9, flow_confirm=-0.6, flow_components={"cvd": -1.0})
    s = classify_order_flow_state(v, thresholds=_THR)
    assert s.state == EXHAUSTION
    assert s.extended is True
    assert 0.5 <= s.confidence <= 1.0


def test_exhaustion_via_hardcap():
    """hardcap(ext<block이어도 확장 강제) + flow 역행 → EXHAUSTION."""
    v = _V(ext_score=0.4, flow_confirm=-0.4, hardcap=True)
    s = classify_order_flow_state(v, thresholds=_THR)
    assert s.state == EXHAUSTION


def test_absorption_low_ext_strong_flow_high_vol():
    """저-ext + flow_confirm≥strong_thr + 고거래량(rvol+1) → ABSORPTION (비중복 축)."""
    v = _V(ext_score=0.3, flow_confirm=0.8, flow_strong=True,
           flow_components={"cvd": 1.0, "rvol": 1.0, "tfi": 1.0})
    s = classify_order_flow_state(v, thresholds=_THR)
    assert s.state == ABSORPTION
    assert s.high_volume is True
    assert s.cvd_confirms is True
    assert s.confidence > 0.5


def test_absorption_requires_high_volume():
    """저-ext + 강한 flow지만 rvol 미고(0) → ABSORPTION 아님(흡수는 고거래량 필수)."""
    v = _V(ext_score=0.3, flow_confirm=0.8, flow_components={"cvd": 1.0, "rvol": 0.0})
    s = classify_order_flow_state(v, thresholds=_THR)
    assert s.state != ABSORPTION


def test_low_ext_weak_flow_ambiguous():
    """저-ext + 약한 flow → AMBIGUOUS (over_ext도 pass — 무신호와 구분)."""
    v = _V(ext_score=0.2, flow_confirm=0.1, flow_components={"cvd": 0.0})
    s = classify_order_flow_state(v, thresholds=_THR)
    assert s.state == AMBIGUOUS


def test_extended_but_flow_confirms_not_exhaustion():
    """확장 + flow 확인(역행 아님) → EXHAUSTION 아님(추세시작 가능, over_ext queue_pullback 영역)."""
    v = _V(ext_score=0.9, flow_confirm=0.7, flow_strong=True,
           flow_components={"cvd": 1.0, "rvol": 1.0})
    s = classify_order_flow_state(v, thresholds=_THR)
    assert s.state != EXHAUSTION   # flow_confirm>0 이라 exhaustion 분기 미진입


def test_none_verdict_returns_none():
    assert classify_order_flow_state(None) is None


def test_non_mapping_flow_components_no_crash():
    """flow_components 가 list 등 non-mapping → crash 없이 fail-soft(Codex S3)."""
    v = _V(ext_score=0.9, flow_confirm=-0.5)
    object.__setattr__(v, "flow_components", [("rvol", 1.0)])  # list
    s = classify_order_flow_state(v, thresholds=_THR)
    assert s is not None
    assert s.high_volume is False   # 빈 dict 취급


def test_nan_ext_returns_none():
    v = _V(ext_score=float("nan"), flow_confirm=0.0)
    assert classify_order_flow_state(v, thresholds=_THR) is None


def test_default_thresholds_reuse_over_ext():
    """thresholds 미지정 → over_ext._thresholds() 재사용(임계 SSOT). crash 없이 분류."""
    v = _V(ext_score=0.3, flow_confirm=0.8, flow_strong=True,
           flow_components={"cvd": 1.0, "rvol": 1.0, "tfi": 1.0})
    s = classify_order_flow_state(v)   # thresholds=None → over_ext 기본
    assert s is not None
    assert s.state in (ABSORPTION, AMBIGUOUS)


def test_observe_dict_keys():
    v = _V(ext_score=0.9, flow_confirm=-0.6)
    d = classify_order_flow_state(v, thresholds=_THR).as_observe_dict()
    assert set(d.keys()) == {"of_state", "of_state_confidence", "of_extended",
                             "of_high_volume", "of_cvd_confirms"}


def test_frozen_dataclass():
    v = _V(ext_score=0.9, flow_confirm=-0.6)
    s = classify_order_flow_state(v, thresholds=_THR)
    assert isinstance(s, OrderFlowState)
    with pytest.raises(Exception):
        s.state = "x"  # type: ignore[misc]
