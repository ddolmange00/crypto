"""관측 전용(``StrategyState.PASSIVE_OBSERVE``) 상태와 2026-09-05 로스터 계약.

2렌즈 무기 감사 결론: 활성 유지 가치가 있는 무기는 소수다. 그런데 나머지를
``DISABLED_MAINTENANCE`` 로 내리면 그 무기의 셀이 스캔 분모에서 사라져 표본이 끊기고
캘리브레이션 졸업이 **영구 불가**가 된다(C8). 그래서 상태를 하나 더 둔다: 탐지·의견·원장은
ACTIVE 와 동일하게 하되 04 materialize 만 막는 ``PASSIVE_OBSERVE``.

이 파일이 잠그는 것은 셋이다.

  ① 로스터 — ACTIVE 8 / PASSIVE_OBSERVE 11 / DISABLED 0, 합이 무기 폴더 전수(19).
     (2026-09-14 대표님 판정: ``A_pullback_swing`` 은 U12b 근거리 경로로 ACTIVE 승격.)
  ② 권한 분리 — PASSIVE 는 detector 를 돌리고 side 별 의견을 **낸다**(셀이 남는다). 반대로
     DISABLED 는 아무 의견도 내지 않는다.
  ③ 부팅 완전성 — 무기 불변식(``validate_arsenal``)이 PASSIVE 도 ACTIVE 와 같이 검사한다.
     강등이 "검사 면제"가 되면 관측 중인 무기가 조용히 망가진 채 돌게 된다.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from auto_trade.strategies.detector import DetectionContext
from auto_trade.strategies.evaluator import StrategyEvaluator
from auto_trade.strategies.manifest import validate_arsenal, validate_weapon
from auto_trade.strategies.models import Side
from auto_trade.strategies.spec import EvidenceRole, ExecutionProfile, FamilyId, StrategyState
from tests.auto_trade.setup.test_materializer import (
    NOW,
    _book as _scenario_book,
    _snapshot as _scenario_snapshot,
)
from tests.auto_trade.weapon_fixtures import all_detectors, assembly, manifests


PROJECT_ROOT = Path(__file__).resolve().parents[3]
# R1(2026-09-14): 무기는 ``strategies/<family>/<weapon>`` 두 겹이다.
STRATEGIES_ROOT = PROJECT_ROOT / "00_auto_trade" / "src" / "auto_trade" / "strategies"
WEAPON_FAMILY_ROOTS = tuple(sorted(
    path for path in STRATEGIES_ROOT.iterdir()
    if path.is_dir() and not path.name.startswith("__")
))

#: 진입 후보를 만드는 무기 (2026-09-05 2렌즈 감사 통과분).
ACTIVE_IDS = frozenset(
    {
        "B_breakout_day",
        "A5_htf_day_pullback",
        "A6_breakdown_short_swing",
        "BM2_vol_contraction_scalp",
        "S_sweep_reversal_swing",
        "L1_fvg_reclaim_day",
        "RF3_crowd_fade_scalp",
        # 2026-09-14 대표님 판정(09-13 23:3x 셋업: 리테스트된 지지 + 반등 -> 롱) — U12b 근거리
        # 경로가 강등 근거 1/3 을 수리해 ACTIVE 로 복귀. 근거는 manifest 의 ``state`` 옆 주석.
        "A_pullback_swing",
    }
)
#: 관측만 하는 무기 — 강등 근거 1줄은 각 manifest 의 ``state`` 선언 옆 주석에 있다.
PASSIVE_IDS = frozenset(
    {
        "BM1_momentum_burst_scalp",
        "BM3_day5m_transition_day",
        "C1_topping_reversal_swing",
        "C2_bear_continuation_swing",
        "L2_naked_poc_magnet_scalp",
        "L3_trendline_bounce_day",
        "L4_scalp3m_mr_scalp",
        "RF1_band_fade_scalp",
        "RF4_funding_fade_scalp",
        "RF6_lsr_flat_funding_scalp",
        "R_gex_reversal_scalp",
    }
)


#: 이 파일이 "관측 전용 무기"를 예로 들 때 쓰는 한 개체. 로스터가 바뀌면(승격·강등) 여기
#: 한 줄만 옮기면 된다 — 2026-09-14 에 ``A_pullback_swing`` 이 승격하면서 세 테스트가
#: 동시에 깨진 것이 이 간접층이 없었기 때문이다.
_PASSIVE_EXAMPLE = "BM1_momentum_burst_scalp"


def _weapon_folders() -> frozenset[str]:
    return frozenset(
        path.name
        for family_root in WEAPON_FAMILY_ROOTS
        for path in family_root.iterdir()
        if path.is_dir() and not path.name.startswith("_") and (path / "manifest.py").exists()
    )


def test_roster_split_is_exact_and_covers_every_weapon_folder() -> None:
    registry = assembly().strategy_registry

    assert len(ACTIVE_IDS) == 8
    assert len(PASSIVE_IDS) == 11
    assert ACTIVE_IDS.isdisjoint(PASSIVE_IDS)
    # 폴더 전수 = 로스터 전수. 새 무기가 들어오면 여기서 분류를 강제로 결정하게 된다.
    assert _weapon_folders() == ACTIVE_IDS | PASSIVE_IDS

    assert {spec.strategy_id for spec in registry.entering_specs} == ACTIVE_IDS
    assert {spec.strategy_id for spec in registry.passive_specs} == PASSIVE_IDS
    assert registry.disabled_specs == ()


def test_family_metadata_is_complete_and_only_executable_specs_are_active() -> None:
    registry = assembly().strategy_registry
    specs = registry.active_specs

    assert len(specs) == 19
    assert {spec.strategy_id for spec in specs} == ACTIVE_IDS | PASSIVE_IDS
    for spec in specs:
        assert isinstance(spec.family_id, FamilyId)
        assert spec.family_id is not FamilyId.UNCLASSIFIED
        assert isinstance(spec.evidence_role, EvidenceRole)
        assert spec.evidence_role is not EvidenceRole.UNCLASSIFIED
        assert isinstance(spec.execution_profile, ExecutionProfile)
        for field_name in (
            "variant_id",
            "location_type",
            "trigger_type",
            "legacy_strategy_id",
        ):
            value = getattr(spec, field_name)
            assert isinstance(value, str) and value.strip()
            assert value != "UNCLASSIFIED"
        assert spec.legacy_strategy_id == spec.strategy_id

    assert all(
        spec.evidence_role is EvidenceRole.EXECUTABLE
        for spec in registry.entering_specs
    )


def test_active_specs_is_the_observed_roster_not_the_entering_roster() -> None:
    """``active_specs`` = 스캔에서 **관측되는** 무기 전부 = ACTIVE + PASSIVE.

    스캔 분모(``app/scan.py`` 의 셀 수·캔들/EMA 수요)가 이 집합을 묻는다. 여기서 PASSIVE 를
    빼면 강등이 곧 표본 소실이 되므로(C8) 두 이름의 뜻이 다르다는 사실 자체를 잠근다.
    """
    registry = assembly().strategy_registry

    assert {spec.strategy_id for spec in registry.active_specs} == ACTIVE_IDS | PASSIVE_IDS
    assert len(registry.active_specs) == 19
    assert len(registry.entering_specs) < len(registry.active_specs)


def test_state_permissions_are_exact() -> None:
    assert StrategyState.ACTIVE.runs_detectors and StrategyState.ACTIVE.may_materialize
    assert StrategyState.PASSIVE_OBSERVE.runs_detectors
    assert not StrategyState.PASSIVE_OBSERVE.may_materialize
    assert not StrategyState.DISABLED_MAINTENANCE.runs_detectors
    assert not StrategyState.DISABLED_MAINTENANCE.may_materialize


def test_only_a_disabled_weapon_may_carry_a_disabled_reason() -> None:
    """``disabled_reason`` 은 비활성 전용 칸이다 — 관측 중인 무기는 비활성이 아니다."""
    spec = assembly().strategy_registry.require(_PASSIVE_EXAMPLE)
    assert spec.state is StrategyState.PASSIVE_OBSERVE
    assert spec.disabled_reason == ""
    with pytest.raises(ValueError, match="disabled_reason"):
        replace(spec, disabled_reason="관측 중이지 비활성이 아니다")


def test_boot_completeness_invariant_covers_passive_weapons() -> None:
    """부팅 불변식은 PASSIVE 도 ACTIVE 와 같이 검사한다(강등 ≠ 검사 면제)."""
    discovered = {manifest.strategy_id: manifest for manifest in manifests()}
    observed = tuple(
        manifest
        for manifest in discovered.values()
        if manifest.spec.state.runs_detectors
    )

    assert {manifest.strategy_id for manifest in observed} == ACTIVE_IDS | PASSIVE_IDS
    validate_arsenal(observed)  # 하나라도 결손이면 WeaponInvariantError
    for strategy_id in sorted(PASSIVE_IDS):
        validate_weapon(discovered[strategy_id])


def _context(spec):
    snapshot = _scenario_snapshot()
    return DetectionContext(snapshot, _scenario_book(), spec, NOW)


def test_a_passive_weapon_still_produces_both_side_opinions() -> None:
    """관측 전용 무기의 셀은 계속 채워진다 — 이것이 이 상태의 존재 이유 전부다."""
    spec = assembly().strategy_registry.require(_PASSIVE_EXAMPLE)
    assert spec.state is StrategyState.PASSIVE_OBSERVE

    opinions = StrategyEvaluator(all_detectors()).evaluate(
        _context(spec), situation_hint=spec.family
    )

    assert len(opinions) == 2
    assert {opinion.side for opinion in opinions} == {Side.LONG, Side.SHORT}
    assert all(opinion.strategy_id == _PASSIVE_EXAMPLE for opinion in opinions)


def test_a_disabled_weapon_produces_no_opinion_at_all() -> None:
    """대비군 — DISABLED 는 셀을 남기지 않는다(그래서 강등의 기본값이 될 수 없다)."""
    spec = replace(
        assembly().strategy_registry.require(_PASSIVE_EXAMPLE),
        state=StrategyState.DISABLED_MAINTENANCE,
        disabled_reason="fixture maintenance",
    )

    assert (
        StrategyEvaluator(all_detectors()).evaluate(
            _context(spec), situation_hint=spec.family
        )
        == ()
    )


def test_all_blueprints_declare_second_entry_and_none_cannot_emit_adds():
    import ast
    from importlib import import_module
    from auto_trade.setup.blueprint import BlueprintDeclarationError
    from auto_trade.setup.geometry_primitives.ladder import LADDER_ADD_TRIGGER_KEY
    from auto_trade.setup.models import (
        AllocationPlan, ExitStyle, LegRole, ManagementCharterSpec, PriceBand, TriggerSpec,
    )
    from auto_trade.storage.scenario_store import deserialize_candidate, serialize_candidate
    from tests.auto_trade.setup.test_structural_stop_gate import _candidate

    both = {"A_pullback_swing", "A5_htf_day_pullback", "A6_breakdown_short_swing",
            "L3_trendline_bounce_day", "C1_topping_reversal_swing", "C2_bear_continuation_swing"}
    expected = {name: ("BOTH" if name in both else "PYRAMID_ADD" if name == "B_breakout_day"
                       else "NONE") for name in ACTIVE_IDS | PASSIVE_IDS}
    paths = sorted(STRATEGIES_ROOT.glob("*/*/blueprint.py"))
    assert {path.parent.name for path in paths} == set(expected)
    for path in paths:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        cls = next(node for node in tree.body if isinstance(node, ast.ClassDef))
        blueprint = getattr(import_module(f"auto_trade.strategies.{path.parent.parent.name}.{path.parent.name}.blueprint"), cls.name)()
        policy = expected[path.parent.name]
        assert vars(type(blueprint))["second_entry"] == policy
        # Every candidate return must carry the declaration, including helper-built candidates.
        materialize = next(node for node in cls.body if isinstance(node, ast.FunctionDef)
                           and node.name == "materialize")
        returns = [node.value for node in ast.walk(materialize) if isinstance(node, ast.Return)
                   and isinstance(node.value, ast.Call)
                   and ast.unparse(node.value.func) in {"ScenarioCandidate", "replace"}]
        assert returns
        for call in returns:
            assert any(kw.arg == "second_entry" and ast.unparse(kw.value) == "self.second_entry"
                       for kw in call.keywords)
        seed = _candidate(side=Side.LONG, entry=(100, 100), boundary=90, target=(111, 112))
        key = next(key for key in blueprint.declared_trigger_keys if key != LADDER_ADD_TRIGGER_KEY)
        leg = replace(seed.legs[0], trigger=TriggerSpec(*key, 900, "15m"))
        rung = replace(leg, leg_id="add1", role=LegRole.ADD, band=PriceBand(94, 96, 95),
                       allocation_frac=0.25, trigger=TriggerSpec(*LADDER_ADD_TRIGGER_KEY, 900, "15m"))
        legs = ((replace(leg, allocation_frac=0.75), rung) if policy == "BOTH" else (leg,))
        spec = ManagementCharterSpec(
            thesis_kind=blueprint.thesis_kind, exit_style=ExitStyle.SWING, kind_giveback_mult=1.0,
            add_units=1, add_size_ratios=(1.0,), thesis_timeframe="15m", thesis_atr=1.0,
            atr_period=14, birth_regime="trend", max_holding_seconds=7200,
        )
        candidate = replace(seed, second_entry=blueprint.second_entry, charter_spec=spec, legs=legs,
                            invalidation=replace(seed.invalidation, observation_rule=next(iter(
                                blueprint.declared_invalidation_rules))),
                            allocation=AllocationPlan({item.role: item.allocation_frac for item in legs},
                                                      0.0, "declared plan"))
        blueprint.assert_declared_emissions(candidate)
        restored = deserialize_candidate(serialize_candidate(candidate))
        assert restored.charter_spec.second_entry == policy
        assert restored.second_entry == policy
        if policy == "NONE":
            assert all(item.role is not LegRole.ADD for item in restored.legs)
            bad_add = replace(rung, trigger=leg.trigger)
            bad = replace(candidate, legs=(replace(leg, allocation_frac=0.75), bad_add),
                          allocation=AllocationPlan({LegRole.LEG1: 0.75, LegRole.ADD: 0.25}, 0.0, "bad"))
            with pytest.raises(BlueprintDeclarationError, match="NONE cannot emit ADD"):
                blueprint.assert_declared_emissions(bad)
        if policy == "BOTH":
            missing = replace(candidate, legs=(leg,), allocation=seed.allocation)
            with pytest.raises(BlueprintDeclarationError, match="requires a ladder rung"):
                blueprint.assert_declared_emissions(missing)
            blueprint.assert_declared_emissions(replace(missing, allocation=replace(
                missing.allocation, reason="ladder_geometry_unavailable:single leg")))
