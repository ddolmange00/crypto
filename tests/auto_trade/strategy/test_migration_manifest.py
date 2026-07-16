import pytest

from auto_trade.strategy.migration_manifest import (
    CouplingKind,
    EngineMigrationState,
    LegacyEngineDisposition,
    LegacyStrategyDisposition,
    MigrationManifest,
    StrategyMigrationState,
    build_legacy_migration_manifest,
)
from trade.strategy.registry import live_engine_logical_names
from trade.strategy.strategies import STRATEGIES


def test_manifest_has_exact_legacy_strategy_and_engine_parity() -> None:
    manifest = build_legacy_migration_manifest()

    assert manifest.strategy_ids == frozenset(STRATEGIES)
    assert manifest.engine_ids == live_engine_logical_names()
    assert len(manifest.strategies) == 33
    assert len(manifest.engines) == 57


def test_manifest_assigns_each_owned_engine_once_and_exposes_only_true_orphan() -> None:
    manifest = build_legacy_migration_manifest()
    legacy_owned = {
        engine_id: strategy_id
        for strategy_id, spec in STRATEGIES.items()
        for engine_id in spec.engines
    }

    assert manifest.engine_owners == legacy_owned
    assert manifest.unowned_engine_ids == frozenset({"TrendInitiation"})
    orphan = manifest.require_engine("TrendInitiation")
    assert orphan.owner_strategy_id is None
    assert orphan.state is EngineMigrationState.OWNER_REQUIRED


def test_manifest_records_pilots_without_claiming_full_cutover_readiness() -> None:
    manifest = build_legacy_migration_manifest()
    expected_pilots = {
        "A_pullback_swing": "A_PULLBACK_SWING_V1",
        "B_breakout_day": "B_BREAKOUT_DAY_V1",
        "S_sweep_reversal_swing": "S_SWEEP_REVERSAL_SWING_V1",
    }

    for strategy_id, blueprint_id in expected_pilots.items():
        disposition = manifest.require_strategy(strategy_id)
        assert disposition.state is StrategyMigrationState.PILOT_IMPLEMENTED
        assert disposition.target_blueprint_id == blueprint_id

    catchall = manifest.require_strategy("R_research")
    assert catchall.state is StrategyMigrationState.REJECTED_CATCHALL
    assert catchall.target_blueprint_id is None
    assert catchall.legacy_engine_ids == ()

    with pytest.raises(RuntimeError, match="migration manifest is not cutover-ready"):
        manifest.assert_cutover_ready()


def test_every_legacy_engine_is_explicitly_coordinate_coupled() -> None:
    manifest = build_legacy_migration_manifest()

    assert all(CouplingKind.COORDINATE in engine.couplings for engine in manifest.engines)
    assert all(engine.state is not EngineMigrationState.AS_IS_PURE for engine in manifest.engines)


def test_completed_nonpilot_strategy_rewrites_are_explicit() -> None:
    manifest = build_legacy_migration_manifest()

    assert manifest.require_strategy("L1_fvg_reclaim_day").state is StrategyMigrationState.MIGRATED
    assert manifest.require_engine("FVGSignal").state is EngineMigrationState.REWRITTEN
    assert manifest.require_strategy("L3_trendline_bounce_day").state is StrategyMigrationState.MIGRATED
    assert manifest.require_engine("TrendlineBounce").state is EngineMigrationState.REWRITTEN
    assert manifest.require_strategy("L2_naked_poc_magnet_scalp").state is StrategyMigrationState.MIGRATED
    assert manifest.require_engine("NakedPOCRevisit").state is EngineMigrationState.REWRITTEN
    assert manifest.require_strategy("L4_scalp3m_mr_scalp").state is StrategyMigrationState.MIGRATED
    assert manifest.require_engine("Scalp3m").state is EngineMigrationState.REWRITTEN
    assert manifest.require_strategy("BM1_momentum_burst_scalp").state is StrategyMigrationState.MIGRATED
    assert manifest.require_engine("MomentumBurst").state is EngineMigrationState.REWRITTEN
    assert {
        item.strategy_id
        for item in manifest.strategies
        if item.state is StrategyMigrationState.MIGRATED
    } == {
        "L1_fvg_reclaim_day",
        "L3_trendline_bounce_day",
        "L2_naked_poc_magnet_scalp",
        "L4_scalp3m_mr_scalp",
        "BM1_momentum_burst_scalp",
    }
    assert {
        item.engine_id
        for item in manifest.engines
        if item.state is EngineMigrationState.REWRITTEN
    } == {"FVGSignal", "TrendlineBounce", "NakedPOCRevisit", "Scalp3m", "MomentumBurst"}


def test_manifest_constructor_rejects_duplicate_strategy_or_engine_records() -> None:
    manifest = build_legacy_migration_manifest()

    with pytest.raises(ValueError, match="duplicate strategy_id"):
        MigrationManifest(
            strategies=(manifest.strategies[0], manifest.strategies[0]),
            engines=manifest.engines,
        )
    with pytest.raises(ValueError, match="duplicate engine_id"):
        MigrationManifest(
            strategies=manifest.strategies,
            engines=(manifest.engines[0], manifest.engines[0]),
        )


def test_cutover_readiness_accepts_only_completed_rewrite_or_explicit_retirement() -> None:
    rewritten = LegacyStrategyDisposition(
        strategy_id="rewritten",
        legacy_engine_ids=("EngineRewritten",),
        state=StrategyMigrationState.MIGRATED,
        target_blueprint_id="REWRITTEN_V1",
    )
    retired = LegacyStrategyDisposition(
        strategy_id="retired",
        legacy_engine_ids=("EngineRetired",),
        state=StrategyMigrationState.RETIRED,
        target_blueprint_id=None,
    )
    manifest = MigrationManifest(
        strategies=(rewritten, retired),
        engines=(
            LegacyEngineDisposition(
                engine_id="EngineRewritten",
                owner_strategy_id="rewritten",
                state=EngineMigrationState.REWRITTEN,
                couplings=frozenset({CouplingKind.COORDINATE}),
            ),
            LegacyEngineDisposition(
                engine_id="EngineRetired",
                owner_strategy_id="retired",
                state=EngineMigrationState.RETIRED,
                couplings=frozenset({CouplingKind.COORDINATE}),
            ),
        ),
    )

    manifest.assert_cutover_ready()
