"""S1 (2026-07-02): config/strategies.py 전략 레지스트리 무결성 — STRATEGY_LAYER_DESIGN §1·§1.5·§3."""
from config.strategies import (
    STRATEGIES, STRATEGY_ACTIVE, STRATEGY_DISABLED_MAINTENANCE,
    active_strategies, assigned_engines, catchall_strategy,
    strategies_for_engine, validate_registry,
)


def test_registry_validates_clean():
    assert validate_registry() == []


def test_roster_consistency():
    """전략 엔진 논리명은 전부 라이브 로스터에 실존해야(선언 오타/은퇴 엔진 참조 차단)."""
    from engine.decide.signal.engine_roster import live_engine_logical_names
    roster = set(live_engine_logical_names())
    for sid, s in STRATEGIES.items():
        assert s.engines <= roster, f"{sid}: 미상 엔진 {sorted(s.engines - roster)}"


def test_breakout_copy_matches_source():
    """전략B 엔진셋 사본 ≡ zone_scenario 원본 (drift 차단)."""
    from engine.observe.analysis.zone_scenario import _BREAKOUT_RETEST_ENGINES
    from config.strategies import _BREAKOUT_RETEST_ENGINE_NAMES
    assert _BREAKOUT_RETEST_ENGINE_NAMES == _BREAKOUT_RETEST_ENGINES


def test_default_state_is_active():
    """도리: 전략 default ON — OFF 는 정비용 일시 상태만."""
    from dataclasses import fields
    from config.strategies import StrategySpec
    state_field = next(f for f in fields(StrategySpec) if f.name == "state")
    assert state_field.default == STRATEGY_ACTIVE


def test_maintenance_strategy_excluded_from_active():
    assert STRATEGIES["Z_counter_extreme_fade"].state == STRATEGY_DISABLED_MAINTENANCE
    active_ids = {s.strategy_id for s in active_strategies()}
    assert "Z_counter_extreme_fade" not in active_ids
    assert strategies_for_engine("FearGreedExtreme") == []  # 정비중 전략 소속 엔진 = 무소속


def test_ownership_priority_order():
    acts = active_strategies()
    assert [s.priority for s in acts] == sorted((s.priority for s in acts), reverse=True)
    assert [s.strategy_id for s in strategies_for_engine("TrendPullback")] == ["A_pullback_swing"]


def test_catchall_unique_and_scout():
    r = catchall_strategy()
    assert r is not None and r.strategy_id == "R_research"
    assert r.engines == frozenset() and r.is_catchall
    assert r.sizing_policy.grade_curve == "scout_only"
    assert "FearGreedExtreme" not in assigned_engines()  # 정비중 → R-fire 여집합으로 흡수될 이름


def test_resolve_signal_owner_modes():
    """§1.5: 소속 엔진=E-fire(최상위 priority 소유), 무소속=R-fire(catchall), 정비중 전략 엔진=R."""
    from config.strategies import resolve_signal_owner
    assert resolve_signal_owner("TrendPullback") == ("A_pullback_swing", "E")
    assert resolve_signal_owner("DonchianVolumeBreakout") == ("B_breakout_day", "E")
    assert resolve_signal_owner("FearGreedExtreme") == ("R_research", "R")   # Z 정비중 → 무소속 흡수
    assert resolve_signal_owner("MomentumBurst") == ("R_research", "R")      # 애초 무소속
    assert resolve_signal_owner("") == ("R_research", "R")


def test_zone_scenario_carries_strategy_tags():
    """S2 배선: carry의 strategy_id/fire_mode가 ZoneScenario 계약에 보존(구 레코드 하위호환 default)."""
    from engine.decide.scenario.types import ZoneScenario
    sc = ZoneScenario(symbol="BTCUSDT", side="long", engine="TrendPullback", enqueue_ts="",
                      target_lo=1.0, target_hi=2.0, atr=0.1, enter1=2.0,
                      structural_sl=1.5, tp=3.0,
                      strategy_id="A_pullback_swing", fire_mode="E")
    d = sc.as_dict()
    assert d["strategy_id"] == "A_pullback_swing" and d["fire_mode"] == "E"
    legacy = ZoneScenario(symbol="X", side="long", engine="e", enqueue_ts="",
                          target_lo=1.0, target_hi=2.0, atr=0.1, enter1=2.0,
                          structural_sl=1.5, tp=3.0)
    assert legacy.strategy_id is None and legacy.fire_mode == ""
