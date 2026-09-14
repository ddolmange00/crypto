from __future__ import annotations

import ast
import importlib
from dataclasses import fields, replace
from pathlib import Path

import pytest

from auto_trade.strategies.spec import StrategyState


PROJECT_ROOT = Path(__file__).resolve().parents[3]
SOURCE_ROOT = PROJECT_ROOT / "00_auto_trade" / "src" / "auto_trade"
# R1(2026-09-14): 무기는 ``strategies/<family>/<weapon>`` 두 겹이다.
STRATEGIES_ROOT = SOURCE_ROOT / "strategies"
WEAPON_FAMILY_ROOTS = tuple(
    sorted(
        path for path in STRATEGIES_ROOT.iterdir()
        if path.is_dir() and not path.name.startswith("__")
    )
)
WEAPON_PACKAGE_PREFIXES = tuple(
    f"auto_trade.strategies.{root.name}" for root in WEAPON_FAMILY_ROOTS
)
ACTIVE_IDS = frozenset(
    {
        "A_pullback_swing",
        "A5_htf_day_pullback",
        "A6_breakdown_short_swing",
        "B_breakout_day",
        "BM2_vol_contraction_scalp",
        "BM3_day5m_transition_day",
        "S_sweep_reversal_swing",
        "L1_fvg_reclaim_day",
        "L2_naked_poc_magnet_scalp",
        "L3_trendline_bounce_day",
        "L4_scalp3m_mr_scalp",
        "BM1_momentum_burst_scalp",
        "C1_topping_reversal_swing",
        "C2_bear_continuation_swing",
        "RF1_band_fade_scalp",
        "RF3_crowd_fade_scalp",
        "RF4_funding_fade_scalp",
        "RF6_lsr_flat_funding_scalp",
        "R_gex_reversal_scalp",
    }
)
DISABLED_IDS = frozenset()
DISABLED_REASONS: dict[str, str] = {}


def _composition_module():
    try:
        return importlib.import_module("auto_trade.app.composition")
    except ModuleNotFoundError as exc:
        pytest.fail(f"weapon composition is unavailable: {exc}")


def test_scan_passes_the_injected_ladder_policy_to_materializer(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from auto_trade.app import scan
    from auto_trade.setup.geometry_primitives.ladder import DEFAULT_LADDER_POLICY, LadderPolicy
    from tests.auto_trade.setup.test_materializer import NOW, _book, _opinion, _snapshot

    assembly = _composition_module().assemble_weapons(
        strategy_ids=("A_pullback_swing",), force_state=StrategyState.ACTIVE,
    )
    policy = LadderPolicy(0.0018)
    args = dict(source=Mock(spec=()), assembly=assembly, config=SimpleNamespace(numeric_tuning={}))
    pipeline = scan.ScanPipeline(**args, ladder_policy=policy)
    with pytest.raises(TypeError, match="ladder_policy must be a LadderPolicy"):
        scan.ScanPipeline(**args, ladder_policy=object())
    monkeypatch.setattr(scan, "build_level_book", lambda *_: _book())
    monkeypatch.setattr(pipeline._evaluator, "evaluate", lambda *_, **__: (_opinion(),))
    received = []

    def capture(*args, ladder_policy=DEFAULT_LADDER_POLICY, **kwargs):
        received.append(ladder_policy)
        return scan.MaterializationResult(scan.MaterializationAction.DEFER, "policy_captured")

    monkeypatch.setattr(scan, "materialize_scenario", capture)
    result = pipeline._judge_frame("BTCUSDT", _snapshot(), NOW)
    assert result.outcome.weapon_errors == ()
    assert result.outcome.deferred == 1
    assert received == [policy]  # Omitting the forwarding keyword delivers 0.0 and fails.


def _extend_family_path(monkeypatch, composition, extra_root: Path) -> None:
    """계열 패키지 하나의 검색 경로에 가짜 무기 루트를 끼워 넣는다.

    R1 이전에는 ``composition.weapons_package.__path__`` 한 곳이 이음매였다. 무기가
    계열 폴더로 갈라진 뒤에도 인구조사가 "패키지 스캔이 건너뛴 물리 디렉터리"를
    fail-closed 로 잡는지 같은 방식으로 확인한다.
    """
    family_package = composition.weapon_family_packages()[0]
    monkeypatch.setattr(
        family_package,
        "__path__",
        (*family_package.__path__, str(extra_root)),
    )


def _weapon_import_violations(
    weapons_root: Path,
    weapon_prefix: str = "auto_trade.weapons",
    sibling_prefixes: tuple[str, ...] = (),
) -> tuple[str, ...]:
    """``weapons_root`` 아래 무기가 **다른 무기** 패키지를 import 하는 지점 전량.

    R1 이후 무기는 계열 폴더로 갈라져 있어, 한 계열 루트를 볼 때 나머지 계열
    패키지(``sibling_prefixes``)도 "다른 무기" 판정 대상에 넣는다.
    """
    violations = []
    for source in sorted(weapons_root.rglob("*.py")):
        relative_path = source.relative_to(weapons_root)
        relative_source = relative_path.as_posix()
        if len(relative_path.parts) < 2:
            continue
        owner = relative_path.parts[0]
        package = ".".join((weapon_prefix, *relative_path.parent.parts))
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        recorded_targets = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                targets = tuple((alias.name, alias.name) for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                raw_module = node.module or ""
                if node.level:
                    resolved_module = importlib.util.resolve_name(
                        f"{'.' * node.level}{raw_module}",
                        package,
                    )
                    rendered_module = f"{'.' * node.level}{raw_module}"
                else:
                    resolved_module = raw_module
                    rendered_module = raw_module
                if resolved_module == weapon_prefix:
                    targets = tuple(
                        (
                            f"{resolved_module}.{alias.name}",
                            f"{rendered_module}{alias.name}"
                            if node.level
                            else f"{rendered_module}.{alias.name}",
                        )
                        for alias in node.names
                    )
                else:
                    targets = ((resolved_module, rendered_module),)
            elif isinstance(node, ast.Call):
                is_dynamic_import = (
                    isinstance(node.func, ast.Name)
                    and node.func.id == "__import__"
                ) or (
                    isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "importlib"
                    and node.func.attr == "import_module"
                )
                if (
                    not is_dynamic_import
                    or not node.args
                    or not isinstance(node.args[0], ast.Constant)
                    or not isinstance(node.args[0].value, str)
                ):
                    continue
                rendered_target = node.args[0].value
                targets = ((rendered_target, rendered_target),)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                targets = ((node.value, node.value),)
            else:
                continue
            for resolved_target, rendered_target in targets:
                imported_owner = None
                for candidate in (weapon_prefix, *sibling_prefixes):
                    prefix = f"{candidate}."
                    if resolved_target.startswith(prefix):
                        imported_owner = resolved_target[len(prefix) :].split(".", 1)[0]
                        break
                if imported_owner is None:
                    continue
                if imported_owner != owner and rendered_target not in recorded_targets:
                    violations.append(f"{relative_source}:{rendered_target}")
                    recorded_targets.add(rendered_target)
    return tuple(violations)


def test_discovery_assembles_grounded_active_weapons_and_reports_blocked_disabled() -> None:
    composition = _composition_module()
    manifests = composition.discover_weapon_manifests()
    assembly = composition.assemble_weapons()

    by_id = {manifest.strategy_id: manifest for manifest in manifests}
    assert frozenset(by_id) == ACTIVE_IDS | DISABLED_IDS
    assert {
        item.strategy_id for item in assembly.strategy_registry.active_specs
    } == ACTIVE_IDS
    assert {
        item.strategy_id for item in assembly.strategy_registry.disabled_specs
    } == DISABLED_IDS
    assert all(
        by_id[strategy_id].spec.state is StrategyState.DISABLED_MAINTENANCE
        and by_id[strategy_id].spec.disabled_reason == DISABLED_REASONS[strategy_id]
        for strategy_id in DISABLED_IDS
    )
    assert {field.name for field in fields(composition.WeaponAssembly)} == {
        "strategy_registry",
        "blueprint_registry",
        "detectors",
        "trigger_evaluator_registry",
        "invalidation_evaluator_registry",
        "active_weapon_ids",
    }
    assert assembly.weapon_ids == ACTIVE_IDS | DISABLED_IDS
    assert assembly.active_weapon_ids == frozenset(
        spec.strategy_id for spec in assembly.strategy_registry.active_specs
    ) == ACTIVE_IDS
    for strategy_id in ACTIVE_IDS:
        spec = assembly.strategy_registry.require(strategy_id)
        assembly.blueprint_registry.require_exact(strategy_id, spec.blueprint_id)
    for strategy_id in DISABLED_IDS:
        spec = assembly.strategy_registry.require(strategy_id)
        with pytest.raises(KeyError, match="unknown strategy_id"):
            assembly.blueprint_registry.require_for_strategy(spec.strategy_id)


def test_discovery_rejects_physical_directories_skipped_by_package_scan(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    composition = _composition_module()
    extra_root = tmp_path / "weapons"
    (extra_root / "broken-weapon").mkdir(parents=True)
    (extra_root / "missing_package_init").mkdir()
    (extra_root / "__pycache__").mkdir()
    missing_manifest = extra_root / "missing_manifest"
    missing_manifest.mkdir()
    (missing_manifest / "__init__.py").write_text("", encoding="utf-8")
    _extend_family_path(monkeypatch, composition, extra_root)

    with pytest.raises(composition.WeaponAssemblyError) as exc_info:
        composition.discover_weapon_manifests()

    assert exc_info.value.strategy_ids == frozenset(
        {"broken-weapon", "missing_manifest", "missing_package_init"}
    )
    assert {item.invariant for item in exc_info.value.violations} == {1}


def test_discovery_rejects_duplicate_directory_name_across_package_roots(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    composition = _composition_module()
    extra_root = tmp_path / "weapons"
    (extra_root / "A_pullback_swing").mkdir(parents=True)
    _extend_family_path(monkeypatch, composition, extra_root)

    with pytest.raises(composition.WeaponAssemblyError) as exc_info:
        composition.discover_weapon_manifests()

    assert exc_info.value.strategy_ids == frozenset({"A_pullback_swing"})
    assert {item.invariant for item in exc_info.value.violations} == {1}


def test_active_weapon_missing_evaluators_fails_boot_with_typed_violations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    composition = _composition_module()
    manifests = list(composition.discover_weapon_manifests())
    index = next(
        index
        for index, manifest in enumerate(manifests)
        if manifest.strategy_id == "L2_naked_poc_magnet_scalp"
    )
    manifest = manifests[index]
    # 2026-09-05 로스터: L2 는 PASSIVE_OBSERVE 로 강등됐다(0.30ATR 하한 < 수수료 바닥) — 관측은
    # 계속(runs_detectors) 하되 진입은 하지 않는다.
    assert manifest.spec.state is StrategyState.PASSIVE_OBSERVE
    assert manifest.spec.state.runs_detectors and not manifest.spec.state.may_materialize
    # Strip the owned evaluators to simulate an active weapon whose declared
    # trigger/invalidation rules lack backing evaluators (invariants 5 and 8).
    manifests[index] = replace(
        manifest,
        trigger_evaluators={},
        invalidation_evaluators={},
    )

    monkeypatch.setattr(
        composition,
        "discover_weapon_manifests",
        lambda: tuple(manifests),
    )
    with pytest.raises(composition.WeaponAssemblyError) as exc_info:
        composition.assemble_weapons()

    assert exc_info.value.strategy_ids == frozenset({"L2_naked_poc_magnet_scalp"})
    assert {item.invariant for item in exc_info.value.violations} >= {5, 8}
    assert "L2_naked_poc_magnet_scalp" in str(exc_info.value)


# ── 파라미터 변주축 (A3-b: 번들 parameter_overrides → 무기 SPEC) ──────────────────
_OVERRIDE_WEAPON = "A5_htf_day_pullback"


def test_parameter_overrides_land_on_the_narrowed_weapon_spec() -> None:
    """오버라이드는 SPEC 을 통해 흐른다 — registry 가 내주는 spec 자체가 바뀐 값이다.

    detector 는 ``context.strategy.parameters`` 만 읽으므로(strategy/primitives.py:27), 이
    한 좌표가 바뀌면 판정도 바뀐다. 나머지 다이얼은 선언값 그대로여야 한다(부분 주입 금지).
    """
    composition = _composition_module()
    baseline = composition.assemble_weapons(
        strategy_ids=(_OVERRIDE_WEAPON,)
    ).strategy_registry.require(_OVERRIDE_WEAPON)

    assembly = composition.assemble_weapons(
        strategy_ids=(_OVERRIDE_WEAPON,),
        parameter_overrides={"a5_htf_min_separation_atr": 2.5},
    )
    spec = assembly.strategy_registry.require(_OVERRIDE_WEAPON)

    assert baseline.parameters["a5_htf_min_separation_atr"] == 1.0
    assert spec.parameters["a5_htf_min_separation_atr"] == 2.5
    assert {
        key: value
        for key, value in spec.parameters.items()
        if key != "a5_htf_min_separation_atr"
    } == {
        key: value
        for key, value in baseline.parameters.items()
        if key != "a5_htf_min_separation_atr"
    }
    assert assembly.active_weapon_ids == frozenset({_OVERRIDE_WEAPON})


def test_an_undeclared_parameter_override_is_refused_with_the_declared_keys() -> None:
    """오타 하나가 조용히 무시되면 '오버라이드된 digest 아래의 오버라이드 안 된 런'이 된다."""
    composition = _composition_module()
    with pytest.raises(composition.WeaponParameterOverrideError) as exc_info:
        composition.assemble_weapons(
            strategy_ids=(_OVERRIDE_WEAPON,),
            parameter_overrides={"a5_htf_min_separation": 2.0},
        )

    message = str(exc_info.value)
    assert "a5_htf_min_separation" in message
    assert "a5_htf_min_separation_atr" in message  # 선언 키 전량 인용(고칠 수 있는 오류)
    assert exc_info.value.strategy_ids == frozenset({_OVERRIDE_WEAPON})


def test_parameter_overrides_require_narrowing_to_exactly_one_strategy() -> None:
    """무기고 전체·2개 이상에 얹으면 어느 무기의 성적인지 말할 수 없다 — 조립 자체를 거부."""
    composition = _composition_module()
    with pytest.raises(composition.WeaponParameterOverrideError, match="exactly one"):
        composition.assemble_weapons(
            parameter_overrides={"a5_htf_min_separation_atr": 2.0}
        )
    with pytest.raises(composition.WeaponParameterOverrideError, match="exactly one"):
        composition.assemble_weapons(
            strategy_ids=(_OVERRIDE_WEAPON, "B_breakout_day"),
            parameter_overrides={"a5_htf_min_separation_atr": 2.0},
        )


def test_parameter_overrides_are_rejected_by_the_spec_when_the_window_breaks() -> None:
    """창 파라미터(정수·양수) 계약은 SPEC 이 소유한다 — 조립이 그 거절을 그대로 올린다."""
    composition = _composition_module()
    with pytest.raises(composition.WeaponParameterOverrideError, match="rejected by the weapon spec"):
        composition.assemble_weapons(
            strategy_ids=(_OVERRIDE_WEAPON,),
            parameter_overrides={"a5_atr_period": 14.5},  # 정수 아님
        )
    with pytest.raises(composition.WeaponParameterOverrideError, match="finite number"):
        composition.assemble_weapons(
            strategy_ids=(_OVERRIDE_WEAPON,),
            parameter_overrides={"a5_atr_period": True},  # bool 은 수치가 아니다
        )


def test_a_construction_bound_dial_rebuilds_the_blueprint() -> None:
    """생성자 다이얼은 spec과 도면을 같은 deterministic factory 경로로 바꾼다."""
    composition = _composition_module()
    assembly = composition.assemble_weapons(
        strategy_ids=("L1_fvg_reclaim_day",),
        parameter_overrides={"fvg_entry_trigger_wait_seconds": 1800.0},
    )
    spec = assembly.strategy_registry.require("L1_fvg_reclaim_day")
    blueprint = assembly.blueprint_registry.require_exact(
        "L1_fvg_reclaim_day", spec.blueprint_id
    )
    assert spec.parameters["fvg_entry_trigger_wait_seconds"] == 1800.0
    assert blueprint.entry_trigger_wait_seconds == 1800

    with pytest.raises(
        composition.WeaponParameterOverrideError, match="whole seconds"
    ):
        composition.assemble_weapons(
            strategy_ids=("L1_fvg_reclaim_day",),
            parameter_overrides={"fvg_entry_trigger_wait_seconds": 900.5},
        )

    # 같은 무기의 런타임-판독 다이얼은 여전히 열려 있다(축을 통째로 닫지 않는다).
    runtime_spec = composition.assemble_weapons(
        strategy_ids=("L1_fvg_reclaim_day",),
        parameter_overrides={"fvg_reliability": 0.8},
    ).strategy_registry.require("L1_fvg_reclaim_day")
    assert runtime_spec.parameters["fvg_reliability"] == 0.8


def test_an_empty_override_mapping_leaves_the_live_assembly_untouched() -> None:
    """빈 매핑 = 축 없음 — 라이브 조립(전 무기고)이 그대로여야 한다(거절 아님)."""
    composition = _composition_module()
    assembly = composition.assemble_weapons(parameter_overrides={})

    assert assembly.active_weapon_ids == ACTIVE_IDS


def test_validate_parameter_overrides_shares_the_assembly_rules() -> None:
    """드라이버 사전 게이트는 조립과 **같은 규칙**을 쓴다(이원화 금지)."""
    composition = _composition_module()
    composition.validate_parameter_overrides(
        (_OVERRIDE_WEAPON,), {"a5_htf_min_separation_atr": 2.5}
    )
    composition.validate_parameter_overrides(None, {})
    with pytest.raises(composition.WeaponParameterOverrideError):
        composition.validate_parameter_overrides(
            (_OVERRIDE_WEAPON,), {"nope": 1.0}
        )
    with pytest.raises(composition.WeaponAssemblyError, match="not discovered"):
        composition.validate_parameter_overrides(
            ("A_pullback",), {"a5_htf_min_separation_atr": 2.5}
        )


# ── 로스터 가정축 (PLAN #25: 번들 force_state → 무기 SPEC state) ─────────────────
#: 관측 전용(PASSIVE_OBSERVE) 무기 — 04 가 ``REJECT:passive_observe`` 로 막으므로 리플레이에서
#: 시나리오 0 이고, 그래서 이 축이 없으면 성적표 자체가 만들어지지 않는다.
# 2026-09-14: ``A_pullback_swing`` 은 대표님 판정으로 ACTIVE 승격했으므로 더 이상 이 축의
# 개체가 될 수 없다. 로스터 SSOT 는 ``tests/auto_trade/strategies/test_passive_observe_roster``
# 의 ``PASSIVE_IDS`` 이고, 이 이름은 거기서 고른 한 개체다(승격 시 여기 한 줄만 옮긴다).
_PASSIVE_WEAPON = "BM1_momentum_burst_scalp"


def test_forced_state_flips_may_materialize_for_that_spec_only() -> None:
    """강제는 SPEC 을 통해 흐른다 — 04 가 읽는 그 하나의 ``state`` 가 바뀐다(우회 분기 없음)."""
    composition = _composition_module()
    baseline = composition.assemble_weapons(
        strategy_ids=(_PASSIVE_WEAPON,)
    ).strategy_registry.require(_PASSIVE_WEAPON)
    assert baseline.state is StrategyState.PASSIVE_OBSERVE
    assert baseline.state.may_materialize is False

    assembly = composition.assemble_weapons(
        strategy_ids=(_PASSIVE_WEAPON,), force_state=StrategyState.ACTIVE
    )
    spec = assembly.strategy_registry.require(_PASSIVE_WEAPON)
    assert spec.state is StrategyState.ACTIVE
    assert spec.state.may_materialize is True
    # 상태 말고는 아무것도 바뀌지 않는다(부분 주입·부수효과 금지).
    assert replace(spec, state=baseline.state) == baseline
    assert assembly.active_weapon_ids == frozenset({_PASSIVE_WEAPON})

    # 다른 무기의 선언 상태는 이 조립에 오염되지 않는다(다음 조립도 선언값 그대로).
    assert composition.assemble_weapons(
        strategy_ids=(_PASSIVE_WEAPON,)
    ).strategy_registry.require(_PASSIVE_WEAPON).state is StrategyState.PASSIVE_OBSERVE


def test_forced_state_requires_narrowing_to_exactly_one_strategy() -> None:
    """무기고 전체에 얹으면 관측 전용으로 내려둔 무기가 한꺼번에 진입한다 — 조립 자체를 거부."""
    composition = _composition_module()
    with pytest.raises(composition.WeaponForcedStateError, match="exactly one"):
        composition.assemble_weapons(force_state=StrategyState.ACTIVE)
    with pytest.raises(composition.WeaponForcedStateError, match="exactly one"):
        composition.assemble_weapons(
            strategy_ids=(_PASSIVE_WEAPON, "B_breakout_day"),
            force_state=StrategyState.ACTIVE,
        )


def test_a_non_state_force_value_is_refused_by_the_assembly() -> None:
    """문자열이 상태로 둔갑하면 ``may_materialize`` 조회가 조용히 AttributeError 로 샌다."""
    composition = _composition_module()
    with pytest.raises(composition.WeaponForcedStateError, match="must be a StrategyState"):
        composition.assemble_weapons(strategy_ids=(_PASSIVE_WEAPON,), force_state="active")


def test_forced_state_and_overrides_compose_on_the_same_spec() -> None:
    """두 축은 같은 spec 을 통해 흐른다 — 나중 축이 앞 축을 덮지 않는다."""
    composition = _composition_module()
    spec = composition.assemble_weapons(
        strategy_ids=(_OVERRIDE_WEAPON,),
        parameter_overrides={"a5_htf_min_separation_atr": 2.5},
        force_state=StrategyState.PASSIVE_OBSERVE,
    ).strategy_registry.require(_OVERRIDE_WEAPON)
    assert spec.state is StrategyState.PASSIVE_OBSERVE
    assert spec.parameters["a5_htf_min_separation_atr"] == 2.5


def test_no_forced_state_leaves_the_live_assembly_untouched() -> None:
    """``force_state=None`` = 축 없음 — 라이브 조립(전 무기고·선언 상태)이 그대로여야 한다."""
    composition = _composition_module()
    assembly = composition.assemble_weapons(force_state=None)

    assert assembly.active_weapon_ids == ACTIVE_IDS
    assert {
        spec.strategy_id: spec.state
        for spec in assembly.strategy_registry.specs
        if spec.state is StrategyState.PASSIVE_OBSERVE
    } != {}


def test_weapon_layout_is_colocated_and_obsolete_defaults_are_absent() -> None:
    assert WEAPON_FAMILY_ROOTS and all(root.is_dir() for root in WEAPON_FAMILY_ROOTS)
    assert {
        path.name
        for root in WEAPON_FAMILY_ROOTS
        for path in root.iterdir()
        if path.is_dir() and (path / "manifest.py").is_file()
    } == ACTIVE_IDS | DISABLED_IDS
    weapon_dirs = {
        path.name: path
        for root in WEAPON_FAMILY_ROOTS
        for path in root.iterdir()
        if path.is_dir() and (path / "manifest.py").is_file()
    }
    for strategy_id in ACTIVE_IDS | DISABLED_IDS:
        directory = weapon_dirs[strategy_id]
        assert {
            str(path.relative_to(directory))
            for path in directory.rglob("*.py")
        } == {"__init__.py", "manifest.py", "detectors.py", "blueprint.py", "evaluators.py"}

    obsolete_files = (
        SOURCE_ROOT / "strategies" / "defaults.py",
        SOURCE_ROOT / "setup" / "defaults.py",
    )
    assert not [path for path in obsolete_files if path.exists()]
    obsolete_packages = (
        SOURCE_ROOT / "strategies" / "families",
        SOURCE_ROOT / "setup" / "blueprints",
    )
    assert not [
        source
        for package in obsolete_packages
        for source in package.rglob("*.py")
    ]

    forbidden_symbols = (
        "build_default_strategy_registry",
        "build_default_blueprint_registry",
        "build_default_detectors",
        "build_default_trigger_evaluator_registry",
        "_INVALIDATION_EVALUATORS",
    )
    production = "\n".join(
        path.read_text(encoding="utf-8")
        for path in SOURCE_ROOT.rglob("*.py")
    )
    assert not [symbol for symbol in forbidden_symbols if symbol in production]


def test_weapon_packages_do_not_import_other_weapon_packages() -> None:
    assert WEAPON_FAMILY_ROOTS and all(root.is_dir() for root in WEAPON_FAMILY_ROOTS)
    for root, prefix in zip(WEAPON_FAMILY_ROOTS, WEAPON_PACKAGE_PREFIXES):
        siblings = tuple(item for item in WEAPON_PACKAGE_PREFIXES if item != prefix)
        assert _weapon_import_violations(root, prefix, siblings) == ()


def test_weapon_import_lint_detects_cross_weapon_fixture(tmp_path: Path) -> None:
    weapons = tmp_path / "weapons"
    owner = weapons / "weapon_a"
    owner.mkdir(parents=True)
    (owner / "manifest.py").write_text(
        "from auto_trade.weapons.weapon_b.detectors import Detector\n"
        "from auto_trade.weapons import weapon_b\n",
        encoding="utf-8",
    )
    (owner / "blueprint.py").write_text(
        "from ..weapon_b.blueprint import Blueprint\n"
        "from .. import weapon_b\n",
        encoding="utf-8",
    )
    nested = owner / "nested"
    nested.mkdir()
    (nested / "helper.py").write_text(
        "from auto_trade.weapons.weapon_b.detectors import Detector\n",
        encoding="utf-8",
    )

    assert _weapon_import_violations(weapons) == (
        "weapon_a/blueprint.py:..weapon_b.blueprint",
        "weapon_a/blueprint.py:..weapon_b",
        "weapon_a/manifest.py:auto_trade.weapons.weapon_b.detectors",
        "weapon_a/manifest.py:auto_trade.weapons.weapon_b",
        "weapon_a/nested/helper.py:auto_trade.weapons.weapon_b.detectors",
    )


def test_weapon_import_lint_detects_dynamic_and_literal_cross_weapon_paths(
    tmp_path: Path,
) -> None:
    weapons = tmp_path / "weapons"
    owner = weapons / "weapon_a"
    owner.mkdir(parents=True)
    (owner / "dynamic.py").write_text(
        "import importlib\n"
        "importlib.import_module('auto_trade.weapons.weapon_b.detectors')\n"
        "__import__('auto_trade.weapons.weapon_b.evaluators')\n"
        "OTHER_MANIFEST = 'auto_trade.weapons.weapon_b.manifest'\n"
        "OWN_MANIFEST = 'auto_trade.weapons.weapon_a.manifest'\n",
        encoding="utf-8",
    )

    assert _weapon_import_violations(weapons) == (
        "weapon_a/dynamic.py:auto_trade.weapons.weapon_b.detectors",
        "weapon_a/dynamic.py:auto_trade.weapons.weapon_b.evaluators",
        "weapon_a/dynamic.py:auto_trade.weapons.weapon_b.manifest",
    )


# ── 조립이 detector 접근자 도메인을 본다 (S09 §2-3) ─────────────────────────────
def test_parameter_overrides_outside_the_detector_bound_are_rejected_at_assembly() -> None:
    """SPEC 에 있고 유한해도 detector 범위 밖이면 **조립에서** 죽는다.

    종전에는 이 값이 조립을 통과해 런이 돌기 시작하고, 매 틱 전 셀이
    ``DetectorConfigurationError`` 로 강등된 뒤 드라이버의 사후 게이트에서만 잡혔다 —
    몇 시간짜리 런을 버린 뒤에야 오타를 아는 순서였다.
    """
    composition = _composition_module()
    # L3 의 볼륨 비율 다이얼은 하한 1.0(포함) — 20% 완화(0.96)는 도메인 밖이다.
    with pytest.raises(
        composition.WeaponParameterOverrideError, match="outside the detector bound"
    ):
        composition.assemble_weapons(
            strategy_ids=("L3_trendline_bounce_day",),
            parameter_overrides={"trendline_volume_ratio": 0.96},
        )
    # 같은 다이얼의 5% 완화(1.14)는 도메인 안이라 조립된다.
    assembly = composition.assemble_weapons(
        strategy_ids=("L3_trendline_bounce_day",),
        parameter_overrides={"trendline_volume_ratio": 1.14},
    )
    spec = assembly.strategy_registry.require("L3_trendline_bounce_day")
    assert float(spec.parameters["trendline_volume_ratio"]) == 1.14


def test_the_pre_assembly_override_gate_shares_the_bound_rule() -> None:
    """``validate_parameter_overrides`` 도 같은 함수를 통과한다 — 두 경로의 이원화 금지."""
    composition = _composition_module()
    with pytest.raises(
        composition.WeaponParameterOverrideError, match="outside the detector bound"
    ):
        composition.validate_parameter_overrides(
            ("L3_trendline_bounce_day",), {"trendline_volume_ratio": 0.96}
        )


def test_integer_only_dials_reject_a_fractional_override_at_assembly() -> None:
    """정수 접근자(``integer_parameter``)의 도메인도 조립이 본다."""
    composition = _composition_module()
    with pytest.raises(
        composition.WeaponParameterOverrideError,
        match="must be an integer|rejected by the weapon spec",
    ):
        composition.assemble_weapons(
            strategy_ids=("L3_trendline_bounce_day",),
            parameter_overrides={"trendline_volume_lookback": 20.5},
        )
