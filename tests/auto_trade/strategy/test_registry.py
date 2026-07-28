import pytest

from auto_trade.strategy.models import EvidenceGroup
from auto_trade.strategy.registry import StrategyRegistry
from auto_trade.strategy.spec import StrategySpec, StrategyState
from tests.auto_trade.weapon_fixtures import all_blueprints, assembly


def _spec(**overrides):
    values = {
        "strategy_id": "A_pullback_swing",
        "label": "Trend pullback swing",
        "family": "A_trend",
        "style": "swing",
        "detector_ids": ("pullback_structure",),
        "blueprint_id": "A_PULLBACK_SWING_V1",
        "required_evidence": frozenset({EvidenceGroup.STRUCTURE}),
        "state": StrategyState.ACTIVE,
        "parameters": {"pullback_depth_atr": 1.0},
    }
    values.update(overrides)
    return StrategySpec(**values)


def test_registry_enforces_strategy_to_blueprint_bijection():
    second = _spec(
        strategy_id="B_breakout_day",
        detector_ids=("breakout_pressure",),
        blueprint_id="B_BREAKOUT_DAY_V1",
    )
    registry = StrategyRegistry(
        specs=(_spec(), second),
        blueprint_ids=frozenset({"A_PULLBACK_SWING_V1", "B_BREAKOUT_DAY_V1"}),
        revision=1,
    )
    assert registry.require("A_pullback_swing").blueprint_id == "A_PULLBACK_SWING_V1"
    assert registry.owner_for_blueprint("B_BREAKOUT_DAY_V1") == "B_breakout_day"


def test_registry_rejects_duplicate_or_unowned_blueprints():
    with pytest.raises(ValueError, match="blueprint"):
        StrategyRegistry(
            specs=(
                _spec(),
                _spec(
                    strategy_id="B_breakout_day",
                    detector_ids=("breakout_pressure",),
                    blueprint_id="A_PULLBACK_SWING_V1",
                ),
            ),
            blueprint_ids=frozenset({"A_PULLBACK_SWING_V1"}),
            revision=1,
        )
    with pytest.raises(ValueError, match="owner"):
        StrategyRegistry(
            specs=(_spec(),),
            blueprint_ids=frozenset({"A_PULLBACK_SWING_V1", "ORPHAN_V1"}),
            revision=1,
        )


def test_registry_unknown_is_fail_closed_and_disabled_is_excluded():
    disabled = _spec(
        state=StrategyState.DISABLED_MAINTENANCE,
        disabled_reason="fixture maintenance",
    )
    registry = StrategyRegistry(
        specs=(disabled,),
        blueprint_ids=frozenset({"A_PULLBACK_SWING_V1"}),
        revision=1,
    )
    assert registry.active_specs == ()
    with pytest.raises(KeyError):
        registry.require("UNKNOWN")
    with pytest.raises(KeyError):
        registry.owner_for_blueprint("UNKNOWN_V1")


def test_spec_rejects_empty_or_duplicate_detector_ids_and_invalid_parameters():
    with pytest.raises(ValueError, match="detector"):
        _spec(detector_ids=())
    with pytest.raises(ValueError, match="duplicate"):
        _spec(detector_ids=("same", "same"))
    with pytest.raises(ValueError, match="parameter"):
        _spec(parameters={"bad": float("nan")})


def test_discovered_rosters_have_exact_strategy_blueprint_pairs() -> None:
    strategies = assembly().strategy_registry
    blueprints = all_blueprints()
    expected = {
        "A_pullback_swing": "A_PULLBACK_SWING_V1",
        "A5_htf_day_pullback": "A5_HTF_DAY_PULLBACK_V1",
        "A6_breakdown_short_swing": "A6_BREAKDOWN_SHORT_SWING_V1",
        "B_breakout_day": "B_BREAKOUT_DAY_V1",
        "BM2_vol_contraction_scalp": "BM2_VOL_CONTRACTION_SCALP_V1",
        "S_sweep_reversal_swing": "S_SWEEP_REVERSAL_SWING_V1",
        "L1_fvg_reclaim_day": "L1_FVG_RECLAIM_DAY_V1",
        "L3_trendline_bounce_day": "L3_TRENDLINE_BOUNCE_DAY_V1",
        "L2_naked_poc_magnet_scalp": "L2_NAKED_POC_MAGNET_SCALP_V1",
        "L4_scalp3m_mr_scalp": "L4_SCALP3M_MR_SCALP_V1",
        "BM1_momentum_burst_scalp": "BM1_MOMENTUM_BURST_SCALP_V1",
        "BM3_day5m_transition_day": "BM3_DAY5M_TRANSITION_DAY_V1",
        "C1_topping_reversal_swing": "C1_TOPPING_REVERSAL_SWING_V1",
        "C2_bear_continuation_swing": "C2_BEAR_CONTINUATION_SWING_V1",
        "RF1_band_fade_scalp": "RF1_BAND_FADE_SCALP_V1",
        "RF3_crowd_fade_scalp": "RF3_CROWD_FADE_SCALP_V1",
        "RF4_funding_fade_scalp": "RF4_FUNDING_FADE_SCALP_V1",
        "RF6_lsr_flat_funding_scalp": "RF6_LSR_FLAT_FUNDING_SCALP_V1",
        "R_gex_reversal_scalp": "R_GEX_REVERSAL_SCALP_V1",
    }
    assert {spec.strategy_id: spec.blueprint_id for spec in strategies.specs} == expected
    for strategy_id, blueprint_id in expected.items():
        assert blueprints.require_exact(strategy_id, blueprint_id).blueprint_id == blueprint_id
