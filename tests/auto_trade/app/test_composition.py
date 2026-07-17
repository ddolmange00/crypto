from __future__ import annotations

import ast
import importlib
from dataclasses import fields, replace
from pathlib import Path

import pytest

from auto_trade.strategy.spec import StrategyState


PROJECT_ROOT = Path(__file__).resolve().parents[3]
SOURCE_ROOT = PROJECT_ROOT / "00_auto_trade" / "src" / "auto_trade"
WEAPONS_ROOT = SOURCE_ROOT / "weapons"
ACTIVE_IDS = frozenset(
    {
        "A_pullback_swing",
        "L4_scalp3m_mr_scalp",
        "BM1_momentum_burst_scalp",
    }
)
DISABLED_IDS = frozenset(
    {
        "B_breakout_day",
        "S_sweep_reversal_swing",
        "L1_fvg_reclaim_day",
        "L3_trendline_bounce_day",
        "L2_naked_poc_magnet_scalp",
    }
)
DISABLED_REASONS = {
    "B_breakout_day": (
        "R1b-2 blocked: M15 breakout event conflicts with H1 TriggerSpec "
        "and lacks post-scenario bar boundary"
    ),
    "S_sweep_reversal_swing": (
        "R1b-2 blocked: M15 sweep-reclaim sequence conflicts with H1 TriggerSpec "
        "and lacks post-scenario event boundary"
    ),
    "L1_fvg_reclaim_day": (
        "R1b-2 blocked: mark-only entry window conflicts with closed-bar evaluator contract"
    ),
    "L3_trendline_bounce_day": (
        "R1b-2 blocked: next-index retest timing absent from evaluator input"
    ),
    "L2_naked_poc_magnet_scalp": (
        "R1b-2 blocked: untouched POC lifecycle absent from watcher contract"
    ),
}


def _composition_module():
    try:
        return importlib.import_module("auto_trade.app.composition")
    except ModuleNotFoundError as exc:
        pytest.fail(f"weapon composition is unavailable: {exc}")


def _weapon_import_violations(weapons_root: Path) -> tuple[str, ...]:
    violations = []
    weapon_prefix = "auto_trade.weapons"
    for source in sorted(weapons_root.rglob("*.py")):
        relative_source = source.relative_to(weapons_root)
        if len(relative_source.parts) < 2:
            continue
        owner = relative_source.parts[0]
        package = ".".join((weapon_prefix, *relative_source.parent.parts))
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
                prefix = f"{weapon_prefix}."
                if not resolved_target.startswith(prefix):
                    continue
                imported_owner = resolved_target[len(prefix) :].split(".", 1)[0]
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
    monkeypatch.setattr(
        composition.weapons_package,
        "__path__",
        (str(WEAPONS_ROOT), str(extra_root)),
    )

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
    monkeypatch.setattr(
        composition.weapons_package,
        "__path__",
        (str(WEAPONS_ROOT), str(extra_root)),
    )

    with pytest.raises(composition.WeaponAssemblyError) as exc_info:
        composition.discover_weapon_manifests()

    assert exc_info.value.strategy_ids == frozenset({"A_pullback_swing"})
    assert {item.invariant for item in exc_info.value.violations} == {1}


def test_promoting_incomplete_disabled_weapon_fails_boot_with_typed_violations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    composition = _composition_module()
    manifests = list(composition.discover_weapon_manifests())
    index = next(
        index
        for index, manifest in enumerate(manifests)
        if manifest.strategy_id == "B_breakout_day"
    )
    manifest = manifests[index]
    manifests[index] = replace(
        manifest,
        spec=replace(
            manifest.spec,
            state=StrategyState.ACTIVE,
            disabled_reason="",
        ),
    )

    monkeypatch.setattr(
        composition,
        "discover_weapon_manifests",
        lambda: tuple(manifests),
    )
    with pytest.raises(composition.WeaponAssemblyError) as exc_info:
        composition.assemble_weapons()

    assert exc_info.value.strategy_ids == frozenset({"B_breakout_day"})
    assert {item.invariant for item in exc_info.value.violations} >= {5, 8}
    assert "B_breakout_day" in str(exc_info.value)


def test_weapon_layout_is_colocated_and_obsolete_defaults_are_absent() -> None:
    assert WEAPONS_ROOT.is_dir()
    assert {
        path.name
        for path in WEAPONS_ROOT.iterdir()
        if path.is_dir() and (path / "manifest.py").is_file()
    } == ACTIVE_IDS | DISABLED_IDS
    for strategy_id in ACTIVE_IDS | DISABLED_IDS:
        assert {
            str(path.relative_to(WEAPONS_ROOT / strategy_id))
            for path in (WEAPONS_ROOT / strategy_id).rglob("*.py")
        } == {"__init__.py", "manifest.py", "detectors.py", "blueprint.py", "evaluators.py"}

    obsolete_files = (
        SOURCE_ROOT / "strategy" / "defaults.py",
        SOURCE_ROOT / "scenario" / "defaults.py",
    )
    assert not [path for path in obsolete_files if path.exists()]
    obsolete_packages = (
        SOURCE_ROOT / "strategy" / "families",
        SOURCE_ROOT / "scenario" / "blueprints",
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
    assert WEAPONS_ROOT.is_dir()
    assert _weapon_import_violations(WEAPONS_ROOT) == ()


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
