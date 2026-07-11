"""C-3 scenario_classifier 테스트 — Spring(sweep-reclaim) vs Breakdown vs MR 판별 (observe).

설계 SSOT = SIGNAL_SCENARIO_REDESIGN.md §4. observe-only(라우팅/상태머신 불변). 가격행동↔라우팅 일치 기록.
"""
from __future__ import annotations

from dataclasses import dataclass

import pytest

from engine.decide.signal.scenario_classifier import (
    ScenarioClass,
    classify_scenario,
)
from trade.strategy.scenario.types import (
    ST_MEAN_REVERSION,
    ST_SWEEP_RECLAIM_LONG,
    ST_SUPPORT_BREAKDOWN_SHORT,
)


@dataclass
class _C:
    high: float
    low: float
    close: float
    volume: float


def _flat(n: int, price: float, vol: float = 100.0):
    """zone 을 넘지 않는 좁은-range 평탄 배경 봉(평균거래량 기준)."""
    return [_C(price + 0.2, price - 0.2, price, vol) for _ in range(n)]


def test_long_spring_sweep_reclaim():
    """지지 lo=100 아래로 wick 침투(~0.7%) + 비정상 거래량 + 종가 reclaim → sweep_reclaim."""
    zone_lo, zone_hi, mark = 100.0, 101.0, 100.5
    bg = _flat(22, 100.6, vol=100.0)
    # 침투봉: low 99.3 (지지 0.7% 아래), 종가 100.4(reclaim), 거래량 250(2.5×)
    spring = _C(100.5, 99.3, 100.4, 250.0)
    after = _C(100.8, 100.2, 100.6, 120.0)
    candles = bg + [spring, after]
    sc = classify_scenario("long", candles, zone_lo, zone_hi, mark,
                           route_scenario_type=ST_SWEEP_RECLAIM_LONG)
    assert sc is not None
    assert sc.pa_class == "sweep_reclaim"
    assert sc.reclaimed is True
    assert sc.abnormal_vol >= 1.5
    assert sc.route_agrees is True
    assert 0.0 < sc.confidence <= 1.0


def test_long_breakdown_followthrough():
    """종가가 지지 아래 연속 마감(reclaim 없음) → breakdown."""
    zone_lo, zone_hi, mark = 100.0, 101.0, 98.5
    bg = _flat(22, 100.6, vol=100.0)
    brk = _C(100.2, 98.8, 99.0, 200.0)   # 지지 아래 종가
    cont = _C(99.1, 98.0, 98.3, 180.0)   # follow-through 지속
    candles = bg + [brk, cont]
    sc = classify_scenario("long", candles, zone_lo, zone_hi, mark)
    assert sc is not None
    assert sc.pa_class == "breakdown"
    assert sc.followthrough is True
    assert sc.reclaimed is False


def test_long_mr_bounce_minimal_penetration():
    """지지 접촉·미미한 침투(<0.1%)·reclaim → mr_bounce, MR 라우팅과 일치."""
    zone_lo, zone_hi, mark = 100.0, 101.0, 100.5
    bg = _flat(22, 100.6, vol=100.0)
    touch = _C(100.8, 99.99, 100.5, 110.0)   # 거의 침투 안 함
    after = _C(101.0, 100.4, 100.8, 105.0)
    candles = bg + [touch, after]
    sc = classify_scenario("long", candles, zone_lo, zone_hi, mark,
                           route_scenario_type=ST_MEAN_REVERSION)
    assert sc is not None
    assert sc.pa_class == "mr_bounce"
    assert sc.route_agrees is True


def test_short_utad_sweep_reclaim():
    """저항 hi=101 위로 침투 + 비정상 거래량 + 종가 reclaim(아래 복귀) → sweep_reclaim (UTAD)."""
    zone_lo, zone_hi, mark = 100.0, 101.0, 100.6
    bg = _flat(22, 100.4, vol=100.0)
    utad = _C(101.7, 100.5, 100.7, 240.0)   # 저항 0.7% 위 wick, 종가 reclaim 아래
    after = _C(100.9, 100.2, 100.5, 120.0)
    candles = bg + [utad, after]
    sc = classify_scenario("short", candles, zone_lo, zone_hi, mark)
    assert sc is not None
    assert sc.pa_class == "sweep_reclaim"
    assert sc.reclaimed is True


def test_short_breakdown_is_breakout_up():
    """short 저항 위 종가 연속 마감 = (상방) follow-through → breakdown(무효화)."""
    zone_lo, zone_hi, mark = 100.0, 101.0, 102.0
    bg = _flat(22, 100.4, vol=100.0)
    brk = _C(102.0, 100.8, 101.6, 200.0)
    cont = _C(102.5, 101.4, 102.2, 190.0)
    candles = bg + [brk, cont]
    sc = classify_scenario("short", candles, zone_lo, zone_hi, mark)
    assert sc is not None
    assert sc.pa_class == "breakdown"
    assert sc.followthrough is True


def test_route_disagreement_recorded():
    """sweep 라우팅인데 가격행동은 breakdown → route_agrees=False(observe cohort 신호)."""
    zone_lo, zone_hi, mark = 100.0, 101.0, 98.5
    bg = _flat(22, 100.6, vol=100.0)
    brk = _C(100.2, 98.8, 99.0, 200.0)
    cont = _C(99.1, 98.0, 98.3, 180.0)
    candles = bg + [brk, cont]
    sc = classify_scenario("long", candles, zone_lo, zone_hi, mark,
                           route_scenario_type=ST_SWEEP_RECLAIM_LONG)
    assert sc.pa_class == "breakdown"
    assert sc.route_agrees is False


def test_insufficient_candles_returns_none():
    assert classify_scenario("long", _flat(3, 100.0), 100.0, 101.0, 100.5) is None


def test_invalid_side_returns_none():
    assert classify_scenario("flat", _flat(30, 100.0), 100.0, 101.0, 100.5) is None


def test_invalid_zone_returns_none():
    assert classify_scenario("long", _flat(30, 100.0), 0.0, 101.0, 100.5) is None
    assert classify_scenario("long", _flat(30, 100.0), 101.0, 100.0, 100.5) is None  # hi<lo


def test_observe_dict_keys():
    zone_lo, zone_hi, mark = 100.0, 101.0, 100.5
    bg = _flat(22, 100.6, vol=100.0)
    sc = classify_scenario("long", bg + [_C(100.5, 99.3, 100.4, 250.0), _C(100.8, 100.2, 100.6, 120.0)],
                           zone_lo, zone_hi, mark)
    d = sc.as_observe_dict()
    assert set(d.keys()) == {"scn_pa_class", "scn_pa_confidence", "scn_pa_penetration_pct",
                             "scn_pa_reclaimed", "scn_pa_followthrough", "scn_pa_abnormal_vol",
                             "scn_pa_route_type", "scn_pa_route_agrees"}


def test_frozen_dataclass():
    sc = classify_scenario("long", _flat(22, 100.6) + [_C(100.5, 99.3, 100.4, 250.0), _C(100.8, 100.2, 100.6, 120.0)],
                           100.0, 101.0, 100.5)
    assert isinstance(sc, ScenarioClass)
    with pytest.raises(Exception):
        sc.pa_class = "x"  # type: ignore[misc]


def test_nan_finite_guard():
    candles = _flat(22, 100.6) + [_C(float("nan"), 99.3, 100.4, 250.0), _C(100.8, 100.2, 100.6, 120.0)]
    sc = classify_scenario("long", candles, 100.0, 101.0, 100.5)
    assert sc is not None  # NaN high 흡수, crash 없음
