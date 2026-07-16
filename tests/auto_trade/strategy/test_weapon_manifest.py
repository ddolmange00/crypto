from __future__ import annotations

from dataclasses import FrozenInstanceError, dataclass
from types import SimpleNamespace

import pytest

import auto_trade.strategy.manifest as manifest_module
from auto_trade.entry.trigger import build_default_trigger_evaluator_registry
from auto_trade.entry.watcher import _INVALIDATION_EVALUATORS
from auto_trade.levels.models import LevelKind
from auto_trade.observe.models import MarketRegime
from auto_trade.scenario.blueprint import AnchorContract, ScenarioBlueprint
from auto_trade.scenario.blueprints import PullbackSwingBlueprint
from auto_trade.scenario.defaults import build_default_blueprint_registry
from auto_trade.scenario.materializer import (
    MaterializationAction,
    materialize_scenario,
)
from auto_trade.scenario.registry import BlueprintRegistry
from auto_trade.strategy.defaults import build_default_strategy_registry
from auto_trade.strategy.families import build_default_detectors
from auto_trade.strategy.families.breakout_retest import (
    BreakoutAcceptanceDetector,
    BreakoutFlowQualityDetector,
)
from auto_trade.strategy.families.fvg_reclaim import FVGReclaimDetector
from auto_trade.strategy.families.momentum_burst import (
    MomentumBurstFlowDetector,
    MomentumBurstTrendDetector,
)
from auto_trade.strategy.families.naked_poc import NakedPocMagnetDetector
from auto_trade.strategy.families.scalp3m_mean_reversion import (
    Scalp3mMeanReversionDetector,
)
from auto_trade.strategy.families.sweep_reversal import (
    RangeEdgeSweepDetector,
    SweepReclaimQualityDetector,
)
from auto_trade.strategy.families.trend_pullback import (
    PullbackStructureDetector,
    TrendContinuationQualityDetector,
)
from auto_trade.strategy.families.trendline_bounce import TrendlineBounceDetector
from auto_trade.strategy.manifest import (
    WeaponInvariantError,
    WeaponManifest,
    validate_arsenal,
    validate_weapon,
)
from auto_trade.strategy.models import EvidenceGroup, Side
from auto_trade.strategy.spec import StrategySpec, StrategyState
from tests.auto_trade.scenario.test_materializer import (
    _book as _scenario_book,
    _opinion as _scenario_opinion,
    _registry as _scenario_registry,
    _snapshot as _scenario_snapshot,
)


TRIGGER_KEY = ("event", "confirmation")
INVALIDATION_RULE = "rule"


def _evaluator(*args):
    del args
    return None


class _Blueprint(ScenarioBlueprint):
    def materialize(self, opinion, level_book, snapshot):
        del opinion, level_book, snapshot
        raise NotImplementedError


class _UndeclaredEmissionPullbackBlueprint(PullbackSwingBlueprint):
    declared_trigger_keys = frozenset({("undeclared_event", "undeclared_confirmation")})


def _blueprint(
    *,
    blueprint_id: str = "BLUEPRINT_V1",
    owner_strategy_id: str = "strategy",
    supported_sides: frozenset[Side] = frozenset({Side.LONG, Side.SHORT}),
    anchor_contract: AnchorContract | None = None,
    declared_trigger_keys: frozenset[tuple[str, str]] = frozenset({TRIGGER_KEY}),
    declared_invalidation_rules: frozenset[str] = frozenset({INVALIDATION_RULE}),
) -> ScenarioBlueprint:
    blueprint_type = type(
        "_DeclaredBlueprint",
        (_Blueprint,),
        {
            "declared_trigger_keys": declared_trigger_keys,
            "declared_invalidation_rules": declared_invalidation_rules,
        },
    )
    return blueprint_type(
        blueprint_id=blueprint_id,
        version=1,
        owner_strategy_id=owner_strategy_id,
        supported_sides=supported_sides,
        anchor_contract=anchor_contract
        or AnchorContract(all_of=frozenset({"fvg"})),
    )


@dataclass(frozen=True)
class _Detector:
    detector_id: str = "detector"
    strategy_id: str = "strategy"
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE
    produced_anchor_kinds: frozenset[str] = frozenset({"fvg"})

    def evaluate(self, context):
        del context
        return None


def _spec(
    *,
    strategy_id: str = "strategy",
    detector_ids: tuple[str, ...] = ("detector",),
    blueprint_id: str = "BLUEPRINT_V1",
    supported_sides: frozenset[Side] = frozenset({Side.LONG, Side.SHORT}),
) -> StrategySpec:
    return StrategySpec(
        strategy_id=strategy_id,
        label="Strategy",
        family="fixture",
        style="day",
        detector_ids=detector_ids,
        blueprint_id=blueprint_id,
        required_evidence=frozenset({EvidenceGroup.STRUCTURE}),
        state=StrategyState.ACTIVE,
        supported_sides=supported_sides,
    )


def _manifest(
    *,
    strategy_id: str = "strategy",
    spec: StrategySpec | None = None,
    detectors: tuple[_Detector, ...] | None = None,
    blueprint: ScenarioBlueprint | None = None,
    trigger_evaluators=None,
    invalidation_evaluators=None,
) -> WeaponManifest:
    return WeaponManifest(
        strategy_id=strategy_id,
        spec=spec or _spec(strategy_id=strategy_id),
        detectors=detectors
        or (_Detector(strategy_id=strategy_id),),
        blueprint=blueprint or _blueprint(owner_strategy_id=strategy_id),
        trigger_evaluators=(
            {TRIGGER_KEY: _evaluator}
            if trigger_evaluators is None
            else trigger_evaluators
        ),
        invalidation_evaluators=(
            {INVALIDATION_RULE: _evaluator}
            if invalidation_evaluators is None
            else invalidation_evaluators
        ),
    )


def _assert_violation(manifest: WeaponManifest, invariant: int) -> WeaponInvariantError:
    with pytest.raises(WeaponInvariantError) as exc_info:
        validate_weapon(manifest)
    assert any(item.invariant == invariant for item in exc_info.value.violations)
    assert all(item.strategy_id == manifest.strategy_id for item in exc_info.value.violations)
    assert manifest.strategy_id in str(exc_info.value)
    return exc_info.value


def test_weapon_manifest_is_frozen_and_defensively_copies_registries() -> None:
    triggers = {TRIGGER_KEY: _evaluator}
    invalidations = {INVALIDATION_RULE: _evaluator}
    manifest = _manifest(
        trigger_evaluators=triggers,
        invalidation_evaluators=invalidations,
    )

    triggers.clear()
    invalidations.clear()

    assert set(manifest.trigger_evaluators) == {TRIGGER_KEY}
    assert set(manifest.invalidation_evaluators) == {INVALIDATION_RULE}
    with pytest.raises(TypeError):
        manifest.trigger_evaluators[TRIGGER_KEY] = _evaluator
    with pytest.raises(FrozenInstanceError):
        manifest.strategy_id = "changed"


def test_invariant_1_rejects_manifest_spec_or_blueprint_owner_mismatch() -> None:
    _assert_violation(
        _manifest(
            strategy_id="other",
            spec=_spec(),
            detectors=(_Detector(),),
            blueprint=_blueprint(),
        ),
        1,
    )
    _assert_violation(
        _manifest(blueprint=_blueprint(owner_strategy_id="other")),
        1,
    )


def test_invariant_2_rejects_local_and_arsenal_blueprint_bijection_breaks() -> None:
    _assert_violation(_manifest(spec=_spec(blueprint_id="OTHER_V1")), 2)

    first = _manifest()
    second = _manifest(
        strategy_id="strategy_two",
        spec=_spec(
            strategy_id="strategy_two",
            detector_ids=("detector_two",),
        ),
        detectors=(
            _Detector(detector_id="detector_two", strategy_id="strategy_two"),
        ),
        blueprint=_blueprint(owner_strategy_id="strategy_two"),
    )
    with pytest.raises(WeaponInvariantError) as exc_info:
        validate_arsenal((first, second))
    assert any(item.invariant == 2 for item in exc_info.value.violations)

    normalized_duplicate = _manifest(
        strategy_id=" strategy ",
        spec=_spec(
            strategy_id="strategy",
            detector_ids=("detector_two",),
            blueprint_id="BLUEPRINT_TWO_V1",
        ),
        detectors=(
            _Detector(detector_id="detector_two", strategy_id="strategy"),
        ),
        blueprint=_blueprint(
            blueprint_id="BLUEPRINT_TWO_V1",
            owner_strategy_id="strategy",
        ),
    )
    with pytest.raises(WeaponInvariantError) as exc_info:
        validate_arsenal((first, normalized_duplicate))
    assert any(
        item.invariant == 2 and "strategy id" in item.item
        for item in exc_info.value.violations
    )


def test_invariant_3_requires_exact_detector_bijection_and_unique_arsenal_ids() -> None:
    _assert_violation(
        _manifest(
            detectors=(
                _Detector(detector_id="other", strategy_id="strategy"),
            )
        ),
        3,
    )
    _assert_violation(
        _manifest(
            detectors=(
                _Detector(detector_id=" detector ", strategy_id="strategy"),
            )
        ),
        3,
    )
    _assert_violation(
        _manifest(
            detectors=(
                SimpleNamespace(
                    detector_id="detector",
                    strategy_id="strategy",
                    evidence_group=EvidenceGroup.STRUCTURE,
                    produced_anchor_kinds=frozenset({"fvg"}),
                ),
            )
        ),
        3,
    )
    _assert_violation(
        _manifest(
            detectors=(
                SimpleNamespace(
                    detector_id="detector",
                    strategy_id="strategy",
                    evidence_group="structure",
                    produced_anchor_kinds=frozenset({"fvg"}),
                    evaluate=lambda context: context,
                ),
            )
        ),
        3,
    )

    first = _manifest()
    second = _manifest(
        strategy_id="strategy_two",
        spec=_spec(strategy_id="strategy_two"),
        detectors=(_Detector(strategy_id="strategy_two"),),
        blueprint=_blueprint(
            blueprint_id="BLUEPRINT_TWO_V1",
            owner_strategy_id="strategy_two",
        ),
    )
    with pytest.raises(WeaponInvariantError) as exc_info:
        validate_arsenal((first, second))
    assert any(item.invariant == 3 for item in exc_info.value.violations)


def test_invariant_4_requires_blueprint_to_cover_every_declared_side() -> None:
    _assert_violation(
        _manifest(
            blueprint=_blueprint(supported_sides=frozenset({Side.LONG})),
        ),
        4,
    )


def test_invariant_5_requires_typed_callable_trigger_evaluators() -> None:
    _assert_violation(_manifest(trigger_evaluators={}), 5)
    _assert_violation(
        _manifest(
            blueprint=_blueprint(declared_trigger_keys=frozenset()),
            trigger_evaluators={},
        ),
        5,
    )
    _assert_violation(_manifest(trigger_evaluators={"ab": _evaluator}), 5)
    _assert_violation(
        _manifest(
            trigger_evaluators={(" event ", " confirmation "): _evaluator}
        ),
        5,
    )
    _assert_violation(_manifest(trigger_evaluators={TRIGGER_KEY: object()}), 5)


def test_invariant_6_requires_detector_anchor_output_to_satisfy_blueprint() -> None:
    _assert_violation(
        _manifest(
            detectors=(
                _Detector(strategy_id="strategy", produced_anchor_kinds=frozenset()),
            )
        ),
        6,
    )


def test_invariant_6_accepts_level_sourced_all_of_and_mixed_one_of_contracts() -> None:
    validate_weapon(
        _manifest(
            detectors=(
                _Detector(strategy_id="strategy", produced_anchor_kinds=frozenset()),
            ),
            blueprint=_blueprint(
                anchor_contract=AnchorContract(all_of=frozenset({"swing"})),
            ),
        )
    )
    validate_weapon(
        _manifest(
            detectors=(
                _Detector(strategy_id="strategy", produced_anchor_kinds=frozenset()),
            ),
            blueprint=_blueprint(
                anchor_contract=AnchorContract(
                    one_of=frozenset({"swing", "fvg"}),
                ),
            ),
        )
    )


def test_invariant_6_evaluates_malformed_declaration_and_contract_independently() -> None:
    with pytest.raises(WeaponInvariantError) as exc_info:
        validate_weapon(
            _manifest(
                detectors=(
                    _Detector(
                        strategy_id="strategy",
                        produced_anchor_kinds=frozenset({" fvg "}),
                    ),
                )
            )
        )

    anchor_violations = [
        item.item for item in exc_info.value.violations if item.invariant == 6
    ]
    assert any(
        "lacks a factual frozen anchor declaration" in item
        for item in anchor_violations
    )
    assert any("do not satisfy blueprint contract" in item for item in anchor_violations)


def test_invariant_7_is_explicitly_deferred_to_r1b_import_lint() -> None:
    assert "Invariant 7" in manifest_module.__doc__
    assert "R1b import-lint" in manifest_module.__doc__


def test_invariant_8_requires_typed_callable_invalidation_evaluators() -> None:
    _assert_violation(_manifest(invalidation_evaluators={}), 8)
    _assert_violation(
        _manifest(
            blueprint=_blueprint(declared_invalidation_rules=frozenset()),
            invalidation_evaluators={},
        ),
        8,
    )
    _assert_violation(_manifest(invalidation_evaluators={"": _evaluator}), 8)
    _assert_violation(
        _manifest(invalidation_evaluators={" rule ": _evaluator}),
        8,
    )
    _assert_violation(
        _manifest(invalidation_evaluators={INVALIDATION_RULE: object()}),
        8,
    )


def _factual_materialization_case(strategy_id: str):
    if strategy_id == "A_pullback_swing":
        return _scenario_opinion(), _scenario_book(), _scenario_snapshot()
    if strategy_id == "B_breakout_day":
        return (
            _scenario_opinion(
                strategy_id=strategy_id,
                blueprint_id="B_BREAKOUT_DAY_V1",
                side=Side.SHORT,
                situation_hint="breakout_retest",
            ),
            _scenario_book(),
            _scenario_snapshot(regime=MarketRegime.TRANSITION, mark_value=98.0),
        )
    if strategy_id == "S_sweep_reversal_swing":
        return (
            _scenario_opinion(
                strategy_id=strategy_id,
                blueprint_id="S_SWEEP_REVERSAL_SWING_V1",
                situation_hint="liquidity_sweep_reclaim",
            ),
            _scenario_book(),
            _scenario_snapshot(regime=MarketRegime.RANGE),
        )
    raise AssertionError(f"unsupported factual materialization strategy: {strategy_id}")


@pytest.mark.parametrize(
    "strategy_id",
    ("A_pullback_swing", "B_breakout_day", "S_sweep_reversal_swing"),
)
def test_blueprint_declarations_match_factual_materialized_keys(strategy_id: str) -> None:
    opinion, level_book, snapshot = _factual_materialization_case(strategy_id)
    blueprint = _scenario_registry().require_exact(
        opinion.strategy_id,
        opinion.blueprint_id,
    )

    candidate = blueprint.materialize(opinion, level_book, snapshot)

    blueprint.assert_declared_emissions(candidate)


def test_materializer_rejects_blueprint_declaration_drift_with_reason() -> None:
    result = materialize_scenario(
        _scenario_opinion(),
        _scenario_book(),
        _scenario_snapshot(),
        BlueprintRegistry((_UndeclaredEmissionPullbackBlueprint(),)),
    )

    assert result.action is MaterializationAction.REJECT
    assert result.candidate is None
    assert result.code.startswith("blueprint_declaration_error:")
    assert "undeclared" in result.code
    assert "touch_anchor" in result.code


def test_blueprint_rejects_emissions_outside_static_declarations() -> None:
    blueprint = _blueprint()
    candidate = SimpleNamespace(
        legs=(
            SimpleNamespace(
                trigger=SimpleNamespace(event="other", confirmation="confirmation")
            ),
        ),
        invalidation=SimpleNamespace(observation_rule="other_rule"),
    )

    with pytest.raises(ValueError, match="undeclared"):
        blueprint.assert_declared_emissions(candidate)


@pytest.mark.parametrize(
    ("detector_type", "expected"),
    (
        (PullbackStructureDetector, frozenset()),
        (TrendContinuationQualityDetector, frozenset()),
        (BreakoutAcceptanceDetector, frozenset()),
        (BreakoutFlowQualityDetector, frozenset()),
        (RangeEdgeSweepDetector, frozenset()),
        (SweepReclaimQualityDetector, frozenset()),
        (FVGReclaimDetector, frozenset({"fvg"})),
        (TrendlineBounceDetector, frozenset({"trendline"})),
        (
            NakedPocMagnetDetector,
            frozenset({"naked_poc", "band", "prior_stop"}),
        ),
        (
            Scalp3mMeanReversionDetector,
            frozenset({"bollinger_envelope", "rejection_body", "prior_stop"}),
        ),
        (
            MomentumBurstTrendDetector,
            frozenset(
                {"impulse_origin", "impulse_leg", "prior_stop", "measured_move"}
            ),
        ),
        (MomentumBurstFlowDetector, frozenset()),
    ),
)
def test_detector_anchor_declarations_are_factual(detector_type, expected) -> None:
    assert detector_type.produced_anchor_kinds == expected


def test_current_arsenal_reproduces_exact_five_evaluator_dead_blueprints() -> None:
    strategy_registry = build_default_strategy_registry()
    blueprint_registry = build_default_blueprint_registry()
    detectors = build_default_detectors()
    trigger_evaluators = build_default_trigger_evaluator_registry()._evaluators
    manifests = tuple(
        WeaponManifest(
            strategy_id=spec.strategy_id,
            spec=spec,
            detectors=tuple(detectors[item] for item in spec.detector_ids),
            blueprint=blueprint_registry.require_exact(
                spec.strategy_id,
                spec.blueprint_id,
            ),
            trigger_evaluators=trigger_evaluators,
            invalidation_evaluators=_INVALIDATION_EVALUATORS,
        )
        for spec in strategy_registry.specs
    )

    with pytest.raises(WeaponInvariantError) as exc_info:
        validate_arsenal(manifests)

    evaluator_dead = {
        item.strategy_id
        for item in exc_info.value.violations
        if item.invariant in {5, 8}
    }
    assert evaluator_dead == {
        "B_breakout_day",
        "S_sweep_reversal_swing",
        "L1_fvg_reclaim_day",
        "L3_trendline_bounce_day",
        "L2_naked_poc_magnet_scalp",
    }
    anchor_contract_red = {
        item.strategy_id
        for item in exc_info.value.violations
        if item.invariant == 6
    }
    level_kind_values = frozenset(item.value for item in LevelKind)
    level_sourced = {
        manifest.strategy_id
        for manifest in manifests
        if (
            manifest.blueprint.anchor_contract.all_of
            | manifest.blueprint.anchor_contract.one_of
        ).issubset(level_kind_values)
    }
    assert level_sourced == {
        "A_pullback_swing",
        "B_breakout_day",
        "S_sweep_reversal_swing",
    }
    assert anchor_contract_red.isdisjoint(level_sourced)
    assert anchor_contract_red == set()
