import pytest

from auto_trade.scenario.blueprint import AnchorContract, ScenarioBlueprint
from auto_trade.scenario.registry import BlueprintRegistry
from auto_trade.strategy.models import Side


class _Blueprint(ScenarioBlueprint):
    def materialize(self, opinion, level_book, snapshot, *, target_policy=None):
        raise NotImplementedError


def _blueprint(**overrides):
    values = {
        "blueprint_id": "A_PULLBACK_SWING_V1",
        "version": 1,
        "owner_strategy_id": "A_pullback_swing",
        "supported_sides": frozenset({Side.LONG, Side.SHORT}),
        "anchor_contract": AnchorContract(all_of=frozenset({"vpvr_hvn"})),
    }
    values.update(overrides)
    return _Blueprint(**values)


def test_registry_exact_lookup_and_owner_parity():
    registry = BlueprintRegistry((_blueprint(),))
    assert registry.require_for_strategy("A_pullback_swing").blueprint_id == "A_PULLBACK_SWING_V1"
    assert registry.require("A_PULLBACK_SWING_V1").owner_strategy_id == "A_pullback_swing"


def test_registry_unknown_or_wrong_expected_id_is_fail_closed():
    registry = BlueprintRegistry((_blueprint(),))
    with pytest.raises(KeyError):
        registry.require("UNKNOWN")
    with pytest.raises(KeyError):
        registry.require_for_strategy("UNKNOWN")
    with pytest.raises(ValueError, match="mismatch"):
        registry.require_exact("A_pullback_swing", "OTHER_BLUEPRINT")


def test_registry_rejects_duplicate_strategy_or_blueprint_owner():
    with pytest.raises(ValueError, match="strategy"):
        BlueprintRegistry(
            (
                _blueprint(),
                _blueprint(blueprint_id="A_PULLBACK_SWING_V2", version=2),
            )
        )
    with pytest.raises(ValueError, match="blueprint"):
        BlueprintRegistry(
            (
                _blueprint(),
                _blueprint(owner_strategy_id="B_breakout_day"),
            )
        )
