from __future__ import annotations

from dataclasses import FrozenInstanceError, dataclass, replace
from types import SimpleNamespace

import pytest

import auto_trade.strategies.manifest as manifest_module
from auto_trade.setup.geometry_primitives.structural_stop import StructuralStopPolicy
from auto_trade.app.composition import assemble_weapons, discover_weapon_manifests
from auto_trade.structure.models import LevelKind
from auto_trade.market_data.models import MarketRegime
from auto_trade.setup.blueprint import AnchorContract, ScenarioBlueprint
from auto_trade.strategies.trend_resume.A_pullback_swing.blueprint import PullbackSwingBlueprint
from auto_trade.setup.materializer import (
    MaterializationAction,
    materialize_scenario,
)
from auto_trade.setup.registry import BlueprintRegistry
from auto_trade.strategies.breakout.B_breakout_day.detectors import (
    BreakoutAcceptanceDetector,
    BreakoutFlowQualityDetector,
)
from auto_trade.strategies.failed_auction.L1_fvg_reclaim_day.detectors import FVGReclaimDetector
from auto_trade.strategies.breakout.BM1_momentum_burst_scalp.detectors import (
    MomentumBurstFlowDetector,
    MomentumBurstTrendDetector,
)
from auto_trade.strategies.breakout.C1_topping_reversal_swing.detectors import (
    DoubleTopStructureDetector,
    HeadShouldersStructureDetector,
    RisingWedgeStructureDetector,
)
from auto_trade.strategies.trend_resume.C2_bear_continuation_swing.detectors import (
    BearFlagStructureDetector,
    DescendingTriangleStructureDetector,
)
from auto_trade.strategies.mean_reversion.L2_naked_poc_magnet_scalp.detectors import NakedPocMagnetDetector
from auto_trade.strategies.mean_reversion.L4_scalp3m_mr_scalp.detectors import (
    Scalp3mMeanReversionDetector,
)
from auto_trade.strategies.failed_auction.S_sweep_reversal_swing.detectors import (
    RangeEdgeSweepDetector,
    SweepReclaimQualityDetector,
)
from auto_trade.strategies.trend_resume.A_pullback_swing.detectors import (
    PullbackStructureDetector,
    TrendContinuationQualityDetector,
)
from auto_trade.strategies.trend_resume.L3_trendline_bounce_day.detectors import TrendlineBounceDetector
from auto_trade.strategies.manifest import (
    WeaponInvariantError,
    WeaponManifest,
    validate_arsenal,
    validate_weapon,
)
from auto_trade.strategies.models import EvidenceGroup, Side
from auto_trade.strategies.spec import (
    EvidenceStatus,
    StrategyFamily,
    StrategySpec,
    StrategyState,
)
from tests.auto_trade.setup.test_materializer import (
    _book as _scenario_book,
    _book_at_mark as _scenario_book_at_mark,
    _opinion as _scenario_opinion,
    _registry as _scenario_registry,
    _snapshot as _scenario_snapshot,
)

#: 이 파일의 픽스처는 무기 **기하 산술**을 보는 것이라 구조 질의가 뜻을 갖지 않는다(밴드가
#: 가격의 2% 폭이거나 캔들 창이 ATR warm-up 에 못 미친다). U13 구조-스탑 관문을 **명시적으로**
#: 끈 채 읽는다 — 기본값이 조용히 꺼지는 것이 아니라 호출부가 사유와 함께 선택한다
#: (U12 ``_NO_STRUCTURE_GATE`` 와 같은 규율). 관문 계약 =
#: ``tests/auto_trade/setup/test_structural_stop_gate.py``.
_NO_STOP_GATE = StructuralStopPolicy(enforced=False)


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
    family: StrategyFamily | str = StrategyFamily.TREND_CONTINUATION_EXPANSION,
    variant: str = "fixture_variant",
    evidence_status: EvidenceStatus = EvidenceStatus.OPERATIONAL,
    evidence_ref: str = "",
) -> StrategySpec:
    return StrategySpec(
        strategy_id=strategy_id,
        label="Strategy",
        family=family,
        style="day",
        detector_ids=detector_ids,
        blueprint_id=blueprint_id,
        required_evidence=frozenset({EvidenceGroup.STRUCTURE}),
        state=StrategyState.ACTIVE,
        supported_sides=supported_sides,
        variant=variant,
        mechanism="테스트 픽스처 — 실 무기가 아니다.",
        evidence_status=evidence_status,
        evidence_ref=evidence_ref,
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


def test_invariant_9_rejects_a_family_outside_the_declared_domain() -> None:
    """패밀리는 자유 문자열이 아니다 — 도메인 밖 값은 부팅에서 죽는다.

    구 10 종 문자열(``"level"``·``"momentum_burst"`` 등)이 살아남으면 패밀리 단위 감사·실험이
    "그 패밀리엔 무기가 0 개"라는 조용한 거짓을 낸다. 생성자가 아니라 부팅에서 잡는 이유는
    ``StrategySpec`` 이 무기 아닌 픽스처에도 쓰이기 때문이다(무기고만 이 계약을 진다).
    """
    error = _assert_violation(_manifest(spec=_spec(family="momentum_burst")), 9)
    assert any(
        "family is outside the declared domain" in item.item
        for item in error.violations
    )
    _assert_violation(_manifest(spec=_spec(family="fixture")), 9)


def test_invariant_9_requires_an_evidence_ref_above_operational() -> None:
    """"연구 채택"·"성과 승격"은 근거 파일 없이는 선언할 수 없다 — 상향이 곧 주장이다."""
    error = _assert_violation(
        _manifest(spec=_spec(evidence_status=EvidenceStatus.RESEARCH_ADOPTED)),
        9,
    )
    assert any("requires an evidence_ref" in item.item for item in error.violations)
    _assert_violation(
        _manifest(spec=_spec(evidence_status=EvidenceStatus.PERFORMANCE_PROMOTED)),
        9,
    )
    # 근거를 달면 통과한다(선언 자체를 막는 게 아니라 근거 없는 선언을 막는다).
    validate_weapon(
        _manifest(
            spec=_spec(
                evidence_status=EvidenceStatus.RESEARCH_ADOPTED,
                evidence_ref="pipeline/results/session_20260908_s08_weapon_families.md",
            )
        )
    )
    # ``OPERATIONAL`` 은 근거 칸이 비어도 정상이다 — 가장 약한 주장이다.
    validate_weapon(_manifest())


def test_invariant_9_rejects_a_duplicate_variant_inside_one_family() -> None:
    """같은 패밀리 안에서 변주명이 겹치면 "무엇을 비교 중인지"가 사라진다 — 무기고 단위 검사."""
    first = _manifest(
        strategy_id="first",
        spec=_spec(strategy_id="first", detector_ids=("first_detector",)),
        detectors=(_Detector(detector_id="first_detector", strategy_id="first"),),
        blueprint=_blueprint(blueprint_id="BLUEPRINT_V1", owner_strategy_id="first"),
    )
    second = _manifest(
        strategy_id="second",
        spec=_spec(
            strategy_id="second",
            detector_ids=("second_detector",),
            blueprint_id="BLUEPRINT_V2",
        ),
        detectors=(_Detector(detector_id="second_detector", strategy_id="second"),),
        blueprint=_blueprint(blueprint_id="BLUEPRINT_V2", owner_strategy_id="second"),
    )
    with pytest.raises(WeaponInvariantError) as exc_info:
        validate_arsenal((first, second))
    violations = [item for item in exc_info.value.violations if item.invariant == 9]
    assert {item.strategy_id for item in violations} == {"first", "second"}
    assert all("duplicate family variant" in item.item for item in violations)

    # 같은 변주명이라도 패밀리가 다르면 통과한다 — 유일성은 패밀리 **안에서**만 요구된다.
    validate_arsenal(
        (
            first,
            _manifest(
                strategy_id="second",
                spec=_spec(
                    strategy_id="second",
                    detector_ids=("second_detector",),
                    blueprint_id="BLUEPRINT_V2",
                    family=StrategyFamily.POSITIONING_FUNDING_IMBALANCE,
                ),
                detectors=(
                    _Detector(detector_id="second_detector", strategy_id="second"),
                ),
                blueprint=_blueprint(
                    blueprint_id="BLUEPRINT_V2", owner_strategy_id="second"
                ),
            ),
        )
    )


#: 19 무기 배정 전량(S08). 값은 **분류 라벨**이지 식별자가 아니다 — ``strategy_id``·``style`` 은
#: 동결이므로 이 표를 고쳐도 calibration 셀 키·exit_reviews 계보는 끊기지 않는다. 반대로 배정이
#: 조용히 바뀌면 패밀리 단위 실험(S09~S11)이 다른 모집단을 재는 것이 되므로 여기서 잠근다.
WEAPON_FAMILY_ASSIGNMENT: dict[str, tuple[str, str]] = {
    "B_breakout_day": ("trend_continuation_expansion", "breakout_acceptance"),
    "A5_htf_day_pullback": ("trend_continuation_expansion", "htf_day_pullback"),
    "A6_breakdown_short_swing": (
        "trend_continuation_expansion",
        "breakdown_short_structure",
    ),
    "A_pullback_swing": ("trend_continuation_expansion", "pullback_structure"),
    "L3_trendline_bounce_day": ("trend_continuation_expansion", "trendline_bounce"),
    "BM1_momentum_burst_scalp": (
        "trend_continuation_expansion",
        "momentum_burst_flow",
    ),
    "BM2_vol_contraction_scalp": (
        "trend_continuation_expansion",
        "vol_contraction_flow",
    ),
    "BM3_day5m_transition_day": (
        "trend_continuation_expansion",
        "supertrend_flip_flow",
    ),
    "C2_bear_continuation_swing": (
        "trend_continuation_expansion",
        "continuation_pattern_retest",
    ),
    "L1_fvg_reclaim_day": ("structure_reclaim_failed_break", "fvg_reclaim"),
    "S_sweep_reversal_swing": (
        "structure_reclaim_failed_break",
        "liquidity_sweep_reclaim",
    ),
    "L2_naked_poc_magnet_scalp": (
        "structure_reclaim_failed_break",
        "naked_poc_magnet",
    ),
    "L4_scalp3m_mr_scalp": (
        "structure_reclaim_failed_break",
        "scalp3m_band_rejection",
    ),
    "RF1_band_fade_scalp": (
        "structure_reclaim_failed_break",
        "keltner_vwap_band_fade",
    ),
    "C1_topping_reversal_swing": (
        "structure_reclaim_failed_break",
        "reversal_pattern_retest",
    ),
    "RF3_crowd_fade_scalp": (
        "positioning_funding_imbalance",
        "crowd_top_divergence_fade",
    ),
    "RF4_funding_fade_scalp": ("positioning_funding_imbalance", "funding_contrarian"),
    "RF6_lsr_flat_funding_scalp": (
        "positioning_funding_imbalance",
        "lsr_flat_funding",
    ),
    "R_gex_reversal_scalp": ("positioning_funding_imbalance", "gex_expiry_pin_fade"),
}


def test_the_arsenal_family_assignment_is_exactly_the_declared_table() -> None:
    discovered = {
        manifest.strategy_id: manifest.spec for manifest in discover_weapon_manifests()
    }

    assert {
        strategy_id: (spec.family, spec.variant)
        for strategy_id, spec in discovered.items()
    } == WEAPON_FAMILY_ASSIGNMENT
    # 배정된 패밀리는 도메인 안이고, (family, variant) 쌍은 무기고 전체에서 유일하다.
    values = frozenset(item.value for item in StrategyFamily)
    assert {family for family, _ in WEAPON_FAMILY_ASSIGNMENT.values()} <= values
    assert len(set(WEAPON_FAMILY_ASSIGNMENT.values())) == len(WEAPON_FAMILY_ASSIGNMENT)
    # ③ 상대 움직임과 연구 가설은 현재 무기 0 이다(§6) — "무기가 있는 척"을 잠근다.
    assigned = {family for family, _ in WEAPON_FAMILY_ASSIGNMENT.values()}
    assert StrategyFamily.CROSS_SYMBOL_RELATIVE.value not in assigned
    assert StrategyFamily.EXECUTION_RESEARCH.value not in assigned


def test_every_weapon_declares_a_mechanism_and_claims_only_operational_evidence() -> None:
    """§1.1 원장은 무기당 n<=6(체결 0 이 8 무기)이라 연구채택 이상을 뒷받침할 근거가 없다.

    상향은 근거 파일과 함께 와야 하고(invariant 9), 그 전까지 19 무기는 전부 "동작 검증"이다 —
    소표본은 INCONCLUSIVE 이지 승격 사유도 삭제 사유도 아니다(DESIGN §6·§12-3).
    """
    for manifest in discover_weapon_manifests():
        spec = manifest.spec
        assert spec.mechanism, spec.strategy_id
        assert spec.evidence_status is EvidenceStatus.OPERATIONAL, spec.strategy_id
        assert spec.evidence_ref == "", spec.strategy_id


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
        stop_policy=_NO_STOP_GATE)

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


# ── 불변식 적용 **범위** (S09 인계 #4) ──────────────────────────────────────────
def test_weapon_invariants_1_to_9_apply_to_the_whole_discovered_arsenal() -> None:
    """비활성(``DISABLED_MAINTENANCE``) 무기의 선언 결함도 **부팅에서** 잡힌다.

    종전에는 조립이 ``runs_detectors`` 무기만 넘겼으므로, 꺼져 있는 무기의 도메인 밖 family·
    근거 없는 evidence 상향·깨진 trigger 선언은 아무도 보지 않았다 — 그 무기를 다시 켜는 날에야
    터진다. 무기 단위 불변식은 **선언**에 대한 검사이므로 상태와 무관하다.
    """
    entering = _manifest(strategy_id="entering")
    disabled = _manifest(
        strategy_id="dormant",
        spec=replace(
            _spec(strategy_id="dormant", family="momentum_burst", variant="dormant_variant"),
            state=StrategyState.DISABLED_MAINTENANCE,
            disabled_reason="정비 중",
        ),
    )

    with pytest.raises(WeaponInvariantError) as exc_info:
        validate_arsenal((entering, disabled))
    violations = exc_info.value.violations
    assert any(
        item.strategy_id == "dormant"
        and item.invariant == 9
        and "family is outside the declared domain" in item.item
        for item in violations
    )


def test_arsenal_uniqueness_covers_dormant_weapons_because_the_registry_holds_them() -> None:
    """중복 검사의 범위도 **발견 전량**이다 — 레지스트리가 비활성 무기까지 담기 때문.

    조립은 ``StrategyRegistry(specs=발견 전량)`` 을 세우고(``app/composition``), 그 생성자는
    ``strategy_id``/``blueprint_id``/``detector_id`` 유일성을 전량에 요구한다. 중복 검사를
    진입분으로 좁히면 "무기고 불변식은 통과했는데 4줄 뒤 레지스트리가 타입 없는 ``ValueError``
    로 죽는" 이원화가 생긴다 — 계약은 하나다: **중복 id 는 꺼져 있어도 금지**.
    """
    entering = _manifest(strategy_id="entering")
    dormant = _manifest(
        strategy_id="dormant",  # 같은 blueprint_id/detector_id/(family, variant)
        spec=replace(
            _spec(strategy_id="dormant"),
            state=StrategyState.DISABLED_MAINTENANCE,
            disabled_reason="정비 중",
        ),
    )

    with pytest.raises(WeaponInvariantError) as exc_info:
        validate_arsenal((entering, dormant))
    items = {item.item for item in exc_info.value.violations}
    assert any("duplicate arsenal blueprint id" in item for item in items)
    assert any("duplicate arsenal detector id" in item for item in items)


def test_the_live_assembly_never_lets_the_registry_raise_an_untyped_duplicate_error(
    monkeypatch,
) -> None:
    """같은 픽스처가 **조립**을 지나면 무기고 어휘로 죽는다 (레지스트리 ``ValueError`` 경로 부재).

    ``assemble_weapons`` 는 무기고 검증 4줄 뒤에 ``StrategyRegistry`` 를 세운다. 검증이 중복을
    놓치면 그 생성자가 ``WeaponAssemblyError`` 밖의 ``ValueError`` 로 새어 부팅 실패가 무기고
    사유 없이 나온다 — 그 경로가 남지 않았음을 실제 조립으로 잠근다(소스 문자열 대조 아님).
    """
    from auto_trade.app import composition

    entering = _manifest(strategy_id="entering")
    dormant = _manifest(
        strategy_id="dormant",
        spec=replace(
            _spec(strategy_id="dormant"),
            state=StrategyState.DISABLED_MAINTENANCE,
            disabled_reason="정비 중",
        ),
    )
    monkeypatch.setattr(
        composition, "discover_weapon_manifests", lambda: (entering, dormant)
    )

    with pytest.raises(composition.WeaponAssemblyError) as exc_info:
        composition.assemble_weapons()
    assert any(
        "duplicate arsenal blueprint id" in item.item
        for item in exc_info.value.violations
    )


# ── family 타입 승격 (S09 §2-5) ─────────────────────────────────────────────────
def test_every_weapon_family_is_a_typed_enum_member_not_a_bare_string() -> None:
    """도메인 안의 값은 ``StrategyFamily`` 로 승격돼 소비자가 항상 멤버를 본다.

    ``str, Enum`` 이라 값 비교·**JSON 직렬화**·dict 키·str 연산은 그대로다 — 그 무변경을
    여기서 전부 단언한다. **바뀐 것 하나**: ``str()``/f-string 보간은 값이 아니라
    ``StrategyFamily.<NAME>`` 을 준다(파이썬 3.12 실측 — ``str, Enum`` 은 ``StrEnum`` 이
    아니다). 그래서 무변경 주장을 거기까지 넓히지 않고 **차이 자체를 단언**해, 보간 소비자가
    새로 생기면 이 계약을 다시 보게 한다(현재 트리 보간 소비자 0 건 — 유일 매치는 invariant 9
    위반 메시지의 ``!r``).
    """
    import json

    for manifest in discover_weapon_manifests():
        family = manifest.spec.family
        assert isinstance(family, StrategyFamily), manifest.strategy_id
        assert family == family.value  # 값 비교 무변경
        assert {family: 1}[family.value] == 1  # dict 키 무변경
        assert json.dumps(family) == json.dumps(family.value)  # JSON 직렬화 무변경
        assert family.strip() == family.value  # str 연산 결과는 평문 값
        assert f"{family}" == f"StrategyFamily.{family.name}"  # ← 유일한 변경점
        assert f"{family}" != family.value


def test_a_domain_family_string_is_promoted_and_an_unknown_one_is_left_for_boot() -> None:
    """문자열 선언도 도메인 안이면 승격된다. 도메인 밖은 생성자가 아니라 **부팅**이 죽인다."""
    promoted = _spec(family="trend_continuation_expansion")
    assert promoted.family is StrategyFamily.TREND_CONTINUATION_EXPANSION

    outside = _spec(family="momentum_burst")
    assert outside.family == "momentum_burst"
    assert not isinstance(outside.family, StrategyFamily)
    _assert_violation(_manifest(spec=outside), 9)


def test_specs_in_family_is_typed_and_rejects_an_unknown_family() -> None:
    from auto_trade.strategies.registry import StrategyRegistry

    manifests = tuple(discover_weapon_manifests())
    specs = tuple(manifest.spec for manifest in manifests)
    registry = StrategyRegistry(
        specs=specs,
        blueprint_ids=frozenset(spec.blueprint_id for spec in specs),
        revision=1,
    )

    by_member = registry.specs_in_family(StrategyFamily.TREND_CONTINUATION_EXPANSION)
    by_value = registry.specs_in_family("trend_continuation_expansion")
    assert by_member == by_value and by_member
    assert registry.specs_in_family(StrategyFamily.CROSS_SYMBOL_RELATIVE) == ()
    with pytest.raises(KeyError):
        registry.specs_in_family("momentum_burst")


def test_the_variant_token_contract_rejects_a_shaken_spelling() -> None:
    """변주명은 소문자 snake_case 토큰이다 — 표기가 흔들리면 같은 변주가 둘로 세진다."""
    for bad in ("Trendline Bounce", "trendline-bounce", "TRENDLINE", "1st_variant", ""):
        with pytest.raises(ValueError):
            _spec(variant=bad)
