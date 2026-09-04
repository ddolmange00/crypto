from __future__ import annotations

from dataclasses import FrozenInstanceError, dataclass, replace
from types import SimpleNamespace

import pytest

import auto_trade.strategy.manifest as manifest_module
from auto_trade.app.composition import assemble_weapons, discover_weapon_manifests
from auto_trade.levels.models import LevelKind
from auto_trade.observe.models import MarketRegime
from auto_trade.scenario.blueprint import AnchorContract, ScenarioBlueprint
from auto_trade.weapons.A_pullback_swing.blueprint import PullbackSwingBlueprint
from auto_trade.scenario.materializer import (
    MaterializationAction,
    materialize_scenario,
)
from auto_trade.scenario.registry import BlueprintRegistry
from auto_trade.weapons.B_breakout_day.detectors import (
    BreakoutAcceptanceDetector,
    BreakoutFlowQualityDetector,
)
from auto_trade.weapons.L1_fvg_reclaim_day.detectors import FVGReclaimDetector
from auto_trade.weapons.BM1_momentum_burst_scalp.detectors import (
    MomentumBurstFlowDetector,
    MomentumBurstTrendDetector,
)
from auto_trade.weapons.C1_topping_reversal_swing.detectors import (
    DoubleTopStructureDetector,
    HeadShouldersStructureDetector,
    RisingWedgeStructureDetector,
)
from auto_trade.weapons.C2_bear_continuation_swing.detectors import (
    BearFlagStructureDetector,
    DescendingTriangleStructureDetector,
)
from auto_trade.weapons.L2_naked_poc_magnet_scalp.detectors import NakedPocMagnetDetector
from auto_trade.weapons.L4_scalp3m_mr_scalp.detectors import (
    Scalp3mMeanReversionDetector,
)
from auto_trade.weapons.S_sweep_reversal_swing.detectors import (
    RangeEdgeSweepDetector,
    SweepReclaimQualityDetector,
)
from auto_trade.weapons.A_pullback_swing.detectors import (
    PullbackStructureDetector,
    TrendContinuationQualityDetector,
)
from auto_trade.weapons.L3_trendline_bounce_day.detectors import TrendlineBounceDetector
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
    _book_at_mark as _scenario_book_at_mark,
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
    def materialize(self, opinion, level_book, snapshot, *, target_policy=None):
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


def test_invariant_2_requires_construction_bound_names_to_be_declared_dials() -> None:
    """생성자-바인딩 선언은 SPEC 파라미터의 부분집합이어야 한다 (A3-b).

    이름이 어긋나면 조립의 오버라이드 거절이 **아무 키도 막지 못한 채** 통과한다 — 선언이
    실물과 붙어 있는지를 부팅 invariant 가 잡는다(오타 = 죽은 가드).
    """
    base = _manifest()
    _assert_violation(
        replace(base, construction_bound_parameters=frozenset({"not_a_declared_dial"})), 2
    )
    _assert_violation(replace(base, construction_bound_parameters=frozenset({"  "})), 2)

    dialled = replace(
        base,
        spec=replace(base.spec, parameters={"dial": 1.0}),
        construction_bound_parameters=frozenset({"dial"}),
        blueprint_factory=lambda spec: base.blueprint,
    )
    validate_weapon(dialled)  # 선언된 다이얼이면 통과
    assert dialled.construction_bound_parameters == frozenset({"dial"})
    assert base.construction_bound_parameters == frozenset()  # 기본값 = 없음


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
        # 이 케이스의 뜻은 "선언한 trigger/invalidation 키가 **실제 재료화 산출**과 일치한다" 이므로
        # 재료화가 성립해야 검사가 성립한다. 붕괴된 레벨은 마크(98) 위로 올라가 RESISTANCE 파티션에
        # 들어간다(levels/book.py: role = mid < mark ? SUPPORT : RESISTANCE) — role 을 고정한 책은
        # 여기서 앵커 조회 실패로 죽고, 그 실패가 계약 검사 자체를 무력화한다(2026-08-10).
        return (
            _scenario_opinion(
                strategy_id=strategy_id,
                blueprint_id="B_BREAKOUT_DAY_V1",
                side=Side.SHORT,
                situation_hint="breakout_retest",
            ),
            _scenario_book_at_mark(98.0),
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
        (
            DoubleTopStructureDetector,
            frozenset({"pattern_neckline", "pattern_invalidity", "measured_move"}),
        ),
        (
            HeadShouldersStructureDetector,
            frozenset({"pattern_neckline", "pattern_invalidity", "measured_move"}),
        ),
        (
            RisingWedgeStructureDetector,
            frozenset({"pattern_neckline", "pattern_invalidity"}),
        ),
        (
            BearFlagStructureDetector,
            frozenset({"pattern_neckline", "pattern_invalidity", "measured_move"}),
        ),
        (
            DescendingTriangleStructureDetector,
            frozenset({"pattern_neckline", "pattern_invalidity", "measured_move"}),
        ),
    ),
)
def test_detector_anchor_declarations_are_factual(detector_type, expected) -> None:
    assert detector_type.produced_anchor_kinds == expected


def test_discovered_arsenal_validates_every_observed_weapon_and_reports_exact_disabled_set() -> None:
    """부팅 불변식의 대상은 "관측되는" 무기 전부다 — ACTIVE + PASSIVE_OBSERVE.

    2026-09-05 전에는 ``state is ACTIVE`` 였다. 관측 전용 강등(``PASSIVE_OBSERVE``)이 생긴 뒤
    그 술어를 그대로 두면 강등이 곧 **검사 면제**가 되어, 계속 돌고 있는 무기가 결손을 안은 채
    조용히 관측을 생산하게 된다. 권한 질의는 ``StrategyState.runs_detectors`` 로 통일한다.
    """
    manifests = discover_weapon_manifests()
    assembly = assemble_weapons()
    observed = tuple(
        manifest for manifest in manifests if manifest.spec.state.runs_detectors
    )
    assert any(
        manifest.spec.state is StrategyState.PASSIVE_OBSERVE for manifest in observed
    )
    validate_arsenal(observed)

    disabled = {
        item.strategy_id for item in assembly.strategy_registry.disabled_specs
    }
    assert disabled == set()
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
