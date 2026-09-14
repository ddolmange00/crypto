"""Explicit, fail-closed accounting for the legacy strategy migration."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Mapping, Optional, Tuple


class CouplingKind(str, Enum):
    COORDINATE = "coordinate"
    EXECUTION = "execution"
    DATA_MISSING = "data_missing"
    DUPLICATE = "duplicate"
    STATEFUL = "stateful"
    NETWORK = "network"


class EngineMigrationState(str, Enum):
    AS_IS_PURE = "as_is_pure"
    REWRITE_REQUIRED = "rewrite_required"
    OWNER_REQUIRED = "owner_required"
    REWRITTEN = "rewritten"
    RETIRED = "retired"


class StrategyMigrationState(str, Enum):
    PILOT_IMPLEMENTED = "pilot_implemented"
    REWRITE_REQUIRED = "rewrite_required"
    REJECTED_CATCHALL = "rejected_catchall"
    MIGRATED = "migrated"
    RETIRED = "retired"


@dataclass(frozen=True)
class LegacyStrategyDisposition:
    strategy_id: str
    legacy_engine_ids: Tuple[str, ...]
    state: StrategyMigrationState
    target_blueprint_id: Optional[str]
    legacy_state: str = "ACTIVE"
    is_catchall: bool = False

    def __post_init__(self) -> None:
        if not self.strategy_id.strip():
            raise ValueError("strategy_id must be non-empty")
        engines = tuple(self.legacy_engine_ids)
        if len(set(engines)) != len(engines):
            raise ValueError("duplicate legacy engine in strategy")
        if any(not engine_id.strip() for engine_id in engines):
            raise ValueError("legacy engine id must be non-empty")
        if self.is_catchall:
            if engines or self.state is not StrategyMigrationState.REJECTED_CATCHALL:
                raise ValueError("catchall must be empty and explicitly rejected")
            if self.target_blueprint_id is not None:
                raise ValueError("rejected catchall cannot own a blueprint")
        elif self.state is StrategyMigrationState.RETIRED:
            if self.target_blueprint_id is not None:
                raise ValueError("retired strategy cannot own a target blueprint")
        elif not self.target_blueprint_id:
            raise ValueError("non-catchall strategy requires a target blueprint")
        object.__setattr__(self, "legacy_engine_ids", engines)


@dataclass(frozen=True)
class LegacyEngineDisposition:
    engine_id: str
    owner_strategy_id: Optional[str]
    state: EngineMigrationState
    couplings: frozenset[CouplingKind]

    def __post_init__(self) -> None:
        if not self.engine_id.strip():
            raise ValueError("engine_id must be non-empty")
        couplings = frozenset(self.couplings)
        if not couplings:
            raise ValueError("engine coupling classification is required")
        if self.owner_strategy_id is None and self.state is not EngineMigrationState.OWNER_REQUIRED:
            raise ValueError("unowned engine must require an explicit owner")
        object.__setattr__(self, "couplings", couplings)


@dataclass(frozen=True)
class MigrationManifest:
    strategies: Tuple[LegacyStrategyDisposition, ...]
    engines: Tuple[LegacyEngineDisposition, ...]

    def __post_init__(self) -> None:
        strategies = tuple(self.strategies)
        engines = tuple(self.engines)
        strategy_by_id = {}
        engine_by_id = {}
        for strategy in strategies:
            if strategy.strategy_id in strategy_by_id:
                raise ValueError("duplicate strategy_id")
            strategy_by_id[strategy.strategy_id] = strategy
        for engine in engines:
            if engine.engine_id in engine_by_id:
                raise ValueError("duplicate engine_id")
            engine_by_id[engine.engine_id] = engine

        declared_ownership = {
            engine_id: strategy.strategy_id
            for strategy in strategies
            for engine_id in strategy.legacy_engine_ids
        }
        if len(declared_ownership) != sum(len(item.legacy_engine_ids) for item in strategies):
            raise ValueError("legacy engine has multiple strategy owners")

        actual_ownership = {
            engine.engine_id: engine.owner_strategy_id
            for engine in engines
            if engine.owner_strategy_id is not None
        }
        if declared_ownership != actual_ownership:
            raise ValueError("strategy and engine ownership records differ")
        if any(engine.owner_strategy_id not in strategy_by_id for engine in engines if engine.owner_strategy_id):
            raise ValueError("engine references unknown strategy owner")

        object.__setattr__(self, "strategies", strategies)
        object.__setattr__(self, "engines", engines)
        object.__setattr__(self, "_strategy_by_id", MappingProxyType(strategy_by_id))
        object.__setattr__(self, "_engine_by_id", MappingProxyType(engine_by_id))
        object.__setattr__(self, "_engine_owners", MappingProxyType(actual_ownership))

    @property
    def strategy_ids(self) -> frozenset[str]:
        return frozenset(self._strategy_by_id)

    @property
    def engine_ids(self) -> frozenset[str]:
        return frozenset(self._engine_by_id)

    @property
    def engine_owners(self) -> Mapping[str, str]:
        return self._engine_owners

    @property
    def unowned_engine_ids(self) -> frozenset[str]:
        return frozenset(
            engine.engine_id for engine in self.engines if engine.owner_strategy_id is None
        )

    def require_strategy(self, strategy_id: str) -> LegacyStrategyDisposition:
        try:
            return self._strategy_by_id[strategy_id]
        except KeyError:
            raise KeyError(f"unknown legacy strategy_id: {strategy_id}") from None

    def require_engine(self, engine_id: str) -> LegacyEngineDisposition:
        try:
            return self._engine_by_id[engine_id]
        except KeyError:
            raise KeyError(f"unknown legacy engine_id: {engine_id}") from None

    def assert_cutover_ready(self) -> None:
        unresolved_strategies = tuple(
            item.strategy_id
            for item in self.strategies
            if item.state
            not in {
                StrategyMigrationState.MIGRATED,
                StrategyMigrationState.RETIRED,
                StrategyMigrationState.REJECTED_CATCHALL,
            }
        )
        unresolved_engines = tuple(
            item.engine_id
            for item in self.engines
            if item.state not in {EngineMigrationState.REWRITTEN, EngineMigrationState.RETIRED}
        )
        if unresolved_strategies or unresolved_engines:
            raise RuntimeError(
                "migration manifest is not cutover-ready: "
                f"strategies={len(unresolved_strategies)}, engines={len(unresolved_engines)}"
            )


def _strategy(
    strategy_id: str,
    engines: Tuple[str, ...],
    blueprint_id: Optional[str],
    *,
    state: StrategyMigrationState = StrategyMigrationState.REWRITE_REQUIRED,
    legacy_state: str = "ACTIVE",
    is_catchall: bool = False,
) -> LegacyStrategyDisposition:
    return LegacyStrategyDisposition(
        strategy_id=strategy_id,
        legacy_engine_ids=engines,
        state=state,
        target_blueprint_id=blueprint_id,
        legacy_state=legacy_state,
        is_catchall=is_catchall,
    )


def _strategy_dispositions() -> Tuple[LegacyStrategyDisposition, ...]:
    # 2026-08-01 실물 동기화: S10 하베스트 웨이브(H1~H3, R_gex)로 착지한 전략은 MIGRATED로 승격.
    # 판정 기준 = weapons/<id>/ 4부품 ACTIVE + 전용 테스트 실재(감사:
    # pipeline/results/session_20260801_flowv3_checkbox_realsync.md). 파일럿 3종(A/B/S)은
    # 레거시 엔진 의미 전량 흡수가 아니라 신규 파일럿 구현이므로 PILOT 유지가 정확하다.
    pilot = StrategyMigrationState.PILOT_IMPLEMENTED
    migrated = StrategyMigrationState.MIGRATED
    return (
        _strategy("A_pullback_swing", ("FibonacciPullback", "SupportDipLong", "TrendPullback", "VWAPReclaim"), "A_PULLBACK_SWING_V1", state=pilot),
        _strategy("A2_cvd_divergence_swing", ("CVDDivergence",), "A2_CVD_DIVERGENCE_SWING_V1"),
        _strategy("A3_elliott_wave3_swing", ("ElliottWave",), "A3_ELLIOTT_WAVE3_SWING_V1"),
        _strategy("A4_mtf_confluence_swing", ("MTFConfluenceSwing",), "A4_MTF_CONFLUENCE_SWING_V1"),
        _strategy("A5_htf_day_pullback", ("Day15m",), "A5_HTF_DAY_PULLBACK_V1", state=migrated),
        _strategy("A6_breakdown_short_swing", ("Breakdown",), "A6_BREAKDOWN_SHORT_SWING_V1", state=migrated),
        _strategy("B_breakout_day", ("AscendingTriangle", "BullFlag", "CupAndHandle", "DonchianVolumeBreakout", "DoubleBottom", "FallingWedge", "InverseHeadAndShoulders", "RangeBreakout", "SessionRangeBreakout", "SymmetricalTriangle"), "B_BREAKOUT_DAY_V1", state=pilot),
        _strategy("S_sweep_reversal_swing", ("HTFSwingFailure", "WyckoffSpring", "WyckoffUTAD"), "S_SWEEP_REVERSAL_SWING_V1", state=pilot),
        _strategy("S_sweep_reversal_scalp", ("LiquidationRecover", "Tier1LiquidationReentry"), "S_SWEEP_REVERSAL_SCALP_V1"),
        _strategy("C1_topping_reversal_swing", ("DoubleTop", "HeadAndShoulders", "RisingWedge"), "C1_TOPPING_REVERSAL_SWING_V1", state=migrated),
        _strategy("C2_bear_continuation_swing", ("BearFlag", "DescendingTriangle"), "C2_BEAR_CONTINUATION_SWING_V1", state=migrated),
        _strategy(
            "L1_fvg_reclaim_day",
            ("FVGSignal",),
            "L1_FVG_RECLAIM_DAY_V1",
            state=StrategyMigrationState.MIGRATED,
        ),
        _strategy(
            "L3_trendline_bounce_day",
            ("TrendlineBounce",),
            "L3_TRENDLINE_BOUNCE_DAY_V1",
            state=StrategyMigrationState.MIGRATED,
        ),
        _strategy(
            "L2_naked_poc_magnet_scalp",
            ("NakedPOCRevisit",),
            "L2_NAKED_POC_MAGNET_SCALP_V1",
            state=StrategyMigrationState.MIGRATED,
        ),
        _strategy(
            "L4_scalp3m_mr_scalp",
            ("Scalp3m",),
            "L4_SCALP3M_MR_SCALP_V1",
            state=StrategyMigrationState.MIGRATED,
        ),
        _strategy(
            "BM1_momentum_burst_scalp",
            ("MomentumBurst",),
            "BM1_MOMENTUM_BURST_SCALP_V1",
            state=StrategyMigrationState.MIGRATED,
        ),
        _strategy("BM2_vol_contraction_scalp", ("VolatilityContraction",), "BM2_VOL_CONTRACTION_SCALP_V1", state=migrated),
        _strategy("BM3_day5m_transition_day", ("Day5m",), "BM3_DAY5M_TRANSITION_DAY_V1", state=migrated),
        _strategy("BM4_funding_flow_scalp", ("FundingFlow",), "BM4_FUNDING_FLOW_SCALP_V1"),
        _strategy("BM5_crowded_squeeze_scalp", ("CrowdedSqueeze",), "BM5_CROWDED_SQUEEZE_SCALP_V1"),
        _strategy("BM6_liquidity_gap_scalp", ("LiquidityGap",), "BM6_LIQUIDITY_GAP_SCALP_V1"),
        _strategy("BM7_1m_momentum_scalp", ("Scalp1m", "Scalp1mAlma"), "BM7_1M_MOMENTUM_SCALP_V1"),
        _strategy("RF1_band_fade_scalp", ("KeltnerRSI", "VWAPBandReversion"), "RF1_BAND_FADE_SCALP_V1", state=migrated),
        _strategy("RF2_basis_cvd_fade_scalp", ("BasisExtremeFade", "SpotPerpCVD"), "RF2_BASIS_CVD_FADE_SCALP_V1"),
        _strategy("RF3_crowd_fade_scalp", ("CrowdFade",), "RF3_CROWD_FADE_SCALP_V1", state=migrated),
        _strategy("RF4_funding_fade_scalp", ("FundingContrarian",), "RF4_FUNDING_FADE_SCALP_V1", state=migrated),
        _strategy("RF5_micro_fade_scalp", ("Tier1FundingCliff", "Tier1OBIExtreme"), "RF5_MICRO_FADE_SCALP_V1"),
        _strategy("RF6_lsr_flat_funding_scalp", ("LongShortRatioFlatFunding",), "RF6_LSR_FLAT_FUNDING_SCALP_V1", state=migrated),
        _strategy("R_range_scalp", ("RangeBundle",), "R_RANGE_SCALP_V1"),
        # A V3 weapon package exists (``weapons/R_gex_reversal_scalp``) and is ACTIVE, but it
        # carries only the SIGN-FREE half of the legacy engine: the expiry max-pain fade. The
        # legacy engine also read the SIGNED dealer gamma, whose convention is unmeasured on
        # Deribit (INN-1b — ``observe/option_gamma.py`` module docstring), so ``GEXReversal``
        # stays REWRITE_REQUIRED rather than REWRITTEN and the strategy is PILOT, not MIGRATED.
        _strategy(
            "R_gex_reversal_scalp",
            ("GEXReversal",),
            "R_GEX_REVERSAL_SCALP_V1",
            state=pilot,
        ),
        _strategy("R_research", (), None, state=StrategyMigrationState.REJECTED_CATCHALL, is_catchall=True),
        _strategy("Z_counter_extreme_fade", ("FearGreedExtreme", "LongShortRatioExtreme", "MaxPainPin"), "Z_COUNTER_EXTREME_FADE_V1", legacy_state="DISABLED_MAINTENANCE"),
        _strategy("SW1_albrooks_2nd_entry_day", ("AlBrooks2ndEntry",), "SW1_ALBROOKS_2ND_ENTRY_DAY_V1"),
    )


_EXECUTION_COUPLED = frozenset(
    {
        "AlBrooks2ndEntry",
        "LiquidationRecover",
        "SupportDipLong",
        "Tier1FundingCliff",
        "Tier1LiquidationReentry",
        "Tier1OBIExtreme",
        "WyckoffSpring",
    }
)
_DATA_MISSING = frozenset(
    {
        "BasisExtremeFade", "CrowdFade", "CrowdedSqueeze", "CVDDivergence",
        "FearGreedExtreme", "FundingContrarian", "FundingFlow", "GEXReversal",
        "LiquidationRecover", "LiquidityGap", "LongShortRatioExtreme",
        "LongShortRatioFlatFunding", "MTFConfluenceSwing", "MaxPainPin", "SpotPerpCVD",
        "Tier1FundingCliff", "Tier1LiquidationReentry", "Tier1OBIExtreme",
    }
)
_DUPLICATE = frozenset(
    {
        "AscendingTriangle", "BearFlag", "BullFlag", "CupAndHandle", "DescendingTriangle",
        "DoubleBottom", "DoubleTop", "FallingWedge", "FibonacciPullback",
        "HeadAndShoulders", "InverseHeadAndShoulders", "KeltnerRSI",
        "LongShortRatioExtreme", "LongShortRatioFlatFunding", "RangeBreakout", "RangeBundle",
        "RisingWedge", "Scalp1m", "Scalp1mAlma", "SymmetricalTriangle",
        "TrendPullback", "VWAPBandReversion", "VWAPReclaim",
    }
)
_STATEFUL = frozenset(
    {"AlBrooks2ndEntry", "GEXReversal", "SpotPerpCVD", "Tier1LiquidationReentry", "Tier1OBIExtreme"}
)
_NETWORK = frozenset({"GEXReversal", "MaxPainPin", "SpotPerpCVD"})


def _couplings(engine_id: str) -> frozenset[CouplingKind]:
    values = {CouplingKind.COORDINATE}
    for engine_ids, kind in (
        (_EXECUTION_COUPLED, CouplingKind.EXECUTION),
        (_DATA_MISSING, CouplingKind.DATA_MISSING),
        (_DUPLICATE, CouplingKind.DUPLICATE),
        (_STATEFUL, CouplingKind.STATEFUL),
        (_NETWORK, CouplingKind.NETWORK),
    ):
        if engine_id in engine_ids:
            values.add(kind)
    return frozenset(values)


def build_legacy_migration_manifest() -> MigrationManifest:
    strategies = _strategy_dispositions()
    engines = tuple(
        LegacyEngineDisposition(
            engine_id=engine_id,
            owner_strategy_id=strategy.strategy_id,
            state=(
                EngineMigrationState.REWRITTEN
                # 2026-08-01 실물 동기화: S10 웨이브별 세션결과가 소유한 이관 완료분.
                # L-계열/BM1 = 초기 5종 · H1(C1/C2) · H2(RF1/RF3/RF4/RF6) · H3(A5/A6/BM2/BM3).
                # GEXReversal은 signed-gamma 미측정으로 의도적 REWRITE_REQUIRED 유지(상단 주석).
                if engine_id in {
                    "FVGSignal",
                    "TrendlineBounce",
                    "NakedPOCRevisit",
                    "Scalp3m",
                    "MomentumBurst",
                    "Day15m",
                    "Breakdown",
                    "DoubleTop",
                    "HeadAndShoulders",
                    "RisingWedge",
                    "BearFlag",
                    "DescendingTriangle",
                    "VolatilityContraction",
                    "Day5m",
                    "KeltnerRSI",
                    "VWAPBandReversion",
                    "CrowdFade",
                    "FundingContrarian",
                    "LongShortRatioFlatFunding",
                }
                else EngineMigrationState.REWRITE_REQUIRED
            ),
            couplings=_couplings(engine_id),
        )
        for strategy in strategies
        for engine_id in strategy.legacy_engine_ids
    ) + (
        LegacyEngineDisposition(
            engine_id="TrendInitiation",
            owner_strategy_id=None,
            state=EngineMigrationState.OWNER_REQUIRED,
            couplings=frozenset({CouplingKind.COORDINATE, CouplingKind.DATA_MISSING}),
        ),
    )
    return MigrationManifest(strategies=strategies, engines=engines)


__all__ = [
    "CouplingKind",
    "EngineMigrationState",
    "LegacyEngineDisposition",
    "LegacyStrategyDisposition",
    "MigrationManifest",
    "StrategyMigrationState",
    "build_legacy_migration_manifest",
]
