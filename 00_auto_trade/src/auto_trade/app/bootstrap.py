"""Full runtime assembly — the single site that wires every concrete port (I-4b).

``build_runtime`` is the one place the paper-shadow runtime is composed from the concrete
01..10 adapters: the public REST transport -> source -> scan pipeline (+ scenario store +
coherent snapshot registry), the fee-co-injected durable stores, the calibration store, the
portfolio reducer, the entry-execution pipeline, the venue bracket, the boot lifecycle, and
the five supervised loops. ``app/composition.py`` stays the weapon-discovery SSOT; this module
imports it plus the concrete adapters (``runtime.py`` and ``loops.py`` remain ports-only).

Assembly invariants enforced here (slice-38 hand-off obligations):

  * FEE CO-INJECTION (real path): the shadow ledger fee and the entry taker fill are fed from
    ONE ``build_fee_injected_stores`` resolve — the effect store is constructed with
    ``shadow_fee_rate == taker_fee_rate`` and the SAME value flows into the pipeline, so a
    persisted fill and a feeless-event recompute can never price at two rates.
  * SINGLE MARK SOURCE: one ``CoherentSnapshotRegistry`` is the scan publisher target, the
    scenario-watch input, AND the reducer's ``MarkSnapshotReader`` (no forked snapshot store).
  * BRACKET VERSION PUBLISH: the boot lifecycle publishes ``config_bracket_version`` to the
    authority ``bracket_version`` so ``VenueBracket.usable`` matches (else every entry fails
    closed). The static ``ConfigVenueBracketPort`` stamps the SAME version.

Correlation clustering: the reducer requires a cluster per allowed symbol. Until a measured
per-symbol correlation map exists, one conservative all-in-one cluster is used (maximum-
correlation assumption -> the tightest cluster-heat cap = the SAFE default). This is a
documented placeholder, not a correlation-edge claim.

Safety: no real orders, no signing. The only network I/O is public unauthenticated GETs in
the REST source; every fill is a public-book shadow simulation.
"""

from __future__ import annotations

import logging
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Collection, Iterable, Mapping, Optional

from auto_trade.app.boot import AppBoot
from auto_trade.app.composition import WeaponAssembly, assemble_weapons
from auto_trade.app.entry_execution import (
    DEFAULT_BAND_DRIFT_MAX_HOLDS,
    EntryExecutionPipeline,
)
from auto_trade.app.entry_service import EntryPreparationService
from auto_trade.app.exit_execution import ExitExecutionPipeline
from auto_trade.app.opportunity_gate import ArbiterOpportunityGate
from auto_trade.app.passive_tape import PassiveTapeCollector
from auto_trade.app.manage_execution import (
    AuthorityKillExitSource,
    InvalidationDecisivenessConfig,
    ManageExecutionPipeline,
)
from auto_trade.app.fees import (
    build_fee_injected_stores,
    resolve_latency_adverse_move_bps,
    resolve_round_trip_cost_fraction,
)
from auto_trade.app.flow_reader import FlowObservationConfig, FlowObservationReader
from auto_trade.app.gamma_pin import GammaPinReader
from auto_trade.app.reservation_reader import EffectStoreReservationReader
from auto_trade.app.runtime import RuntimeController
from auto_trade.app.loops.scan_loop import ScanPipeline
from auto_trade.app.snapshot_registry import CoherentSnapshotRegistry
from auto_trade.app.source_catalog import BinanceSourceCatalog
from auto_trade.app.ticks import RuntimeTicks
from auto_trade.app.venue_bracket import (
    ConfigVenueBracketPort,
    config_bracket_version,
    fetch_venue_quantity_filters,
)
from auto_trade.app.worker_group import SHUTDOWN_DEADLINE_SECONDS, AppWorkerGroup
from auto_trade.app.types import DEFAULT_MANAGE_INTERVAL_SECONDS, DEFAULT_SCAN_INTERVAL_SECONDS
from auto_trade.entry.execution_policy import (
    DEFAULT_PASSIVE_MAX_WAIT_SECONDS,
    DEFAULT_PASSIVE_MIN_SPREAD_BPS,
)
from auto_trade.entry.watcher import ENTRY_QUARTER_COOLOFF_SECONDS_KEY
from auto_trade.storage.candle_history import (
    CandleBackfillRunner,
    SqliteCandleHistoryStore,
)
from auto_trade.storage.config import (
    APP_MANAGE_INTERVAL_KEY,
    APP_SCAN_INTERVAL_KEY,
    ENTRY_BAND_DRIFT_MAX_HOLDS_KEY,
    ENTRY_RECLAIM_REGION_SPAN_MULT_KEY,
    EXECUTION_PASSIVE_CANCELLATION_CREDIT_RATIO_KEY,
    EXECUTION_PASSIVE_MAX_WAIT_KEY,
    EXECUTION_PASSIVE_MIN_SPREAD_BPS_KEY,
    RuntimeConfig,
)
from auto_trade.storage.decision_journal import SqliteDecisionJournal
from auto_trade.storage.effect_store import SqliteEffectStore
from auto_trade.storage.exposure_targets import ExposureTargetsStore
from auto_trade.storage.flow_observations import SqliteFlowObservationStore
from auto_trade.storage.liquidation_estimates import SqliteLiquidationEstimateStore
from auto_trade.storage.gex_observations import SqliteGexObservationStore
from auto_trade.storage.macro_observations import SqliteMacroObservationStore
from auto_trade.storage.kill import (
    AuthorityVersionStore,
    KillPolicyTuning,
    derive_add_rate_count,
    derive_entry_rate_count,
)
from auto_trade.storage.notify import TelegramNotifier, build_telegram_notifier_from_env
from auto_trade.storage.telegram_desk import TelegramCommandDesk, build_telegram_desk_from_env
from auto_trade.storage.observation_snapshots import (
    ObservationSnapshotConfig,
    SqliteObservationSnapshotStore,
)
from auto_trade.storage.ownership import SqliteOwnershipStore
from auto_trade.storage.scenario_store import SqliteScenarioStore
from auto_trade.storage.source_availability import SourceAvailabilityStore
from auto_trade.storage.sqlite_conn import SqliteConnectionPool
from auto_trade.storage.passive_measurement_store import SqlitePassiveMeasurementStore
from auto_trade.research.learn.calibration import SqliteCalibrationStore
from auto_trade.research.learn.excursion_stats import SqlitePositionExcursionStore
from auto_trade.research.learn.exit_review import LedgerKillEpisodeReader, SqliteExitReviewStore
from auto_trade.research.learn.counterfactual import SqliteCounterfactualOutcomeStore
from auto_trade.research.learn.graduation_proposals import SqliteGraduationProposalStore
from auto_trade.research.learn.ledger import SqliteEventLedger
from auto_trade.research.learn.risk_decisions import SqliteRiskDecisionStore
from auto_trade.research.learn.scan_disposition import SqliteScanDispositionStore
from auto_trade.research.learn.watch_disposition import SqliteWatchDispositionStore
from auto_trade.research.learn.capture_completeness import SqliteCaptureCompletenessManifest
from auto_trade.structure.config import LevelConfig
from auto_trade.position.signal_flow import SIGNAL_BASELINE_WINDOW_HOURS_KEY
from auto_trade.position.adds import AddConfig
from auto_trade.position.barrier_facts import ProfitBarrierConfig
from auto_trade.position.disqualifiers import DisqualifierConfig
from auto_trade.position.charter import CharterBook
from auto_trade.position.evidence import ManageEvidenceConfig
from auto_trade.position.evaluations import manage_semantic_code_digest
from auto_trade.position.flow_facts import AdverseFlowConfig, ReversalConfig
# The giveback cap is deliberately NOT a dial (exposing it would fork the constant), so the charter
# book reads the module constant itself — the same cross-module private import ``manage/adds.py`` and
# ``manage/soft_facts.py`` already use for it, i.e. one value with one home.
from auto_trade.position.lifecycle import _DEFAULT_GIVEBACK_CAP
from auto_trade.position.payoff import PayoffConfig
from auto_trade.position.models import ManageMode
from auto_trade.position.playbook import ManagementPlaybook
from auto_trade.position.signal_exit import SignalExitConfig
from auto_trade.position.soft_facts import SoftFactConfig
from auto_trade.market_data.capture import MARK_FIELD, builder_requirements
from auto_trade.market_data.event_window import EventWindowPublisher
from auto_trade.market_data.latest_context import LatestMarketContextHolder
from auto_trade.market_data.macro_collector import (
    MACRO_OBSERVATIONS_DB_FILENAME,
    MacroContextCollector,
    build_macro_collector,
)
from auto_trade.market_data.macro_relation import MacroRelationReader
from auto_trade.market_data.market_view import MarketViewHolder
from auto_trade.market_data.models import (
    CandleBar, Timeframe, timeframe_seconds, condition_witnesses_from_json,
)
from auto_trade.risk.joint_allocation import (
    AllocationBindingHolder,
    CovarianceEstimate,
    CovarianceWindows,
    JointAllocationPolicy,
    ReturnObservation,
    absent_covariance,
    absent_windows,
    estimate_covariance,
    synchronized_samples,
)
from auto_trade.market_data.quality import FreshnessPolicy
from auto_trade.market_data.source_fields import mark_max_age_for_scan_cadence
from auto_trade.market_data.risk_score import RiskScoreConfig
from auto_trade.market_data.sources.base import PublicRestTransport
from auto_trade.market_data.sources.binance_rest import BinancePublicRestSource
from auto_trade.market_data.sources.binance_streams import (
    MarketStreamCache,
    MarketStreamCollector,
    StreamBackedPublicSource,
)
from auto_trade.market_data.sources.binance_ws import ForceOrderCollector
from auto_trade.market_data.sources.exchange_clock import ExchangeClock
from auto_trade.market_data.sources.urllib_transport import UrllibPublicRestTransport
from auto_trade.risk.models import RiskLimits
from auto_trade.risk.portfolio_reducer import SqlitePortfolioSnapshotStore
from auto_trade.risk.economic_geometry import (
    DEFAULT_RECLAIM_REGION_SPAN_MULT,
    EntryGeometryPolicy,
)
from auto_trade.setup.geometry_primitives.ladder import LadderPolicy
from auto_trade.setup.geometry_primitives.structural_target import StructuralTargetPolicy
from auto_trade.strategies.spec import StrategyState

# Conservative all-in-one correlation cluster (see module docstring): every configured symbol
# shares this cluster, so the cluster-heat cap governs the WHOLE portfolio (the tightest, safe
# default). Replace with a measured per-symbol correlation map in a follow-up slice.
logger = logging.getLogger(__name__)

_DEFAULT_CORRELATION_CLUSTER = "crypto-majors"
# Owner identities for the two lease surfaces (the runtime singleton vs the entry lane's
# per-tick effect-outbox fencing lease) — kept distinct so their fences never collide.
_RUNTIME_OWNER_ID = "v3-runtime"
_ENTRY_LEASE_OWNER_ID = "v3-entry"
# The cadence the manage lane judges bars on. Passed EXPLICITLY to both consumers (the manage tick and
# the charter book) instead of relying on each one's own default: the charter's whole job for the "N
# bars" thresholds is to convert AWAY from this cadence into the scenario's own timeframe, so the two
# may not be able to disagree.
_MANAGE_CANDLE_TIMEFRAME = Timeframe.M3
_MAIN_DB_FILENAME = "runtime.sqlite3"
_CALIBRATION_DB_FILENAME = "calibration.sqlite3"
_LEARNING_DB_FILENAME = "learning.sqlite3"
# 42i-h flow-observation history: a DEDICATED file, isolated from the effect store's execution-truth
# write lock (runtime.sqlite3) AND the M9 attribution plane (learning.sqlite3) — its writer (scan) and
# cadence differ from both, so a per-tick observation append never contends with either critical lane.
_OBSERVATIONS_DB_FILENAME = "observations.sqlite3"
# Dedicated file for the always-visible per-symbol observation summary (mark, regime, VPVR levels,
# health) — isolated from every trading store's write lock, same subordinate-plane discipline as the
# flow-observation sink. Distinct from ``observations.sqlite3`` (the flow z-score TIME-SERIES) because
# the summary rows are fat (a JSON level book) and read latest-per-symbol, not windowed.
_OBSERVATION_SNAPSHOTS_DB_FILENAME = "observation_snapshots.sqlite3"
# U9-b1 캔들 이력(수천 봉 x 심볼 x TF). 전용 파일인 이유는 두 가지다 — ①쓰기 주체가 스캔 lane 과
# 백필 lane 둘이고 어느 쪽도 매매 write lock 근처에 있으면 안 된다 ②이 평면만 **데스크가 읽기 전용으로
# 같이 연다**(엔진과 화면이 같은 봉·같은 revision 을 보게 하는 것이 슬라이스의 목적). 행은 얇고
# (봉 하나) 많으므로 fat-row 요약 평면(observation_snapshots)과도 접근 패턴이 다르다.
_CANDLE_HISTORY_DB_FILENAME = "candle_history.sqlite3"
_SOURCE_AVAILABILITY_DB_FILENAME = "source_availability.sqlite3"
# U5 assumption-conditional liquidation-estimate surfaces + their sealed post-hoc evaluations.
# Dedicated file for the same reason every other observation plane has one: its writer is the scan
# lane and nothing on a decision path reads it, so it must never sit behind an execution write lock.
_LIQUIDATION_ESTIMATES_DB_FILENAME = "liquidation_estimates.sqlite3"
# Dedicated file for the P2-D0 scan denominator (one typed disposition per frame x strategy x side).
# It is the highest-volume writer in the tree (~216 cell-observations per 30s tick for the 6-symbol /
# 18-weapon arsenal, run-compressed), so it gets its own WAL plane: sharing ``learning.sqlite3`` would
# put it against the decision journal / event ledger / exit reviews, and ``runtime.sqlite3`` would put
# it against execution truth on the manage tick's critical write lock.
_SCAN_DISPOSITIONS_DB_FILENAME = "scan_dispositions.sqlite3"
# Dedicated file for the P2-D0-b 06 verdict plane (one row per entry/ADD risk evaluation, including
# every deny and every "inputs absent"). Its writes land at the instant the entry / manage tick is
# about to prepare + claim an effect, so sharing ``runtime.sqlite3`` would put a fail-soft evidence
# append against execution truth's critical write lock; ``learning.sqlite3`` would put the ADD lane
# against the decision journal it writes on the same tick.
_RISK_DECISIONS_DB_FILENAME = "risk_decisions.sqlite3"
_WATCH_DISPOSITIONS_DB_FILENAME = "watch_dispositions.sqlite3"
_PASSIVE_MEASUREMENTS_DB_FILENAME = "passive_measurements.sqlite3"
_CAPTURE_COMPLETENESS_DB_FILENAME = "capture_completeness.sqlite3"
# Durable sent-once ledger for the Telegram alert layer — a tiny, dedicated file (alert keys only, no
# credential) so the same fill/kill alert is announced once for the life of the fact, not re-flooded on
# every restart (the 2026-07-20 overnight bomb). Isolated from every trading store: notification
# bookkeeping never touches an execution or learning write lock.
_NOTIFY_LEDGER_FILENAME = "notify_sent_once.sqlite3"
# The INN-1 dealer-gamma journal. Written by the SLOW macro worker (minutes, external venue) and
# read here on the scan lane through a SEPARATE handle: each store INSTANCE owns its connections
# (one per thread, infra/sqlite_conn), so a reader instance never shares a transaction with the
# writer and an options-feed outage cannot touch a trading lane. The filename must equal the
# writer's own (``macro_collector``'s private
# ``_GEX_DB_FILENAME``); restated rather than imported because it is private there, and pinned to it
# by a contract test so the reader can never end up pointed at an empty file.
_GEX_DB_FILENAME = "gex_observations.sqlite3"
_PROCESS_LOCK_FILENAME = "runtime.lock"


@dataclass(frozen=True)
class AssembledRuntime:
    """The composed runtime plus the concrete parts a caller/test introspects."""

    controller: RuntimeController
    workers: AppWorkerGroup
    ticks: RuntimeTicks
    boot: AppBoot
    weapons: WeaponAssembly
    effect_store: SqliteEffectStore
    scenario_store: SqliteScenarioStore
    ownership_store: SqliteOwnershipStore
    authority_store: AuthorityVersionStore
    portfolio_store: SqlitePortfolioSnapshotStore
    bracket_port: ConfigVenueBracketPort
    snapshot_registry: CoherentSnapshotRegistry
    source: BinancePublicRestSource
    decision_journal: SqliteDecisionJournal
    event_ledger: SqliteEventLedger
    flow_observation_store: SqliteFlowObservationStore
    observation_snapshot_store: SqliteObservationSnapshotStore
    exit_review_store: SqliteExitReviewStore
    counterfactual_outcome_store: SqliteCounterfactualOutcomeStore
    graduation_proposal_store: SqliteGraduationProposalStore
    # None when the evidence sink could not be opened: capture degrades, the runtime still boots.
    scan_disposition_store: Optional[SqliteScanDispositionStore] = None
    risk_decision_store: Optional[SqliteRiskDecisionStore] = None
    watch_disposition_store: Optional[SqliteWatchDispositionStore] = None
    capture_manifest: Optional[SqliteCaptureCompletenessManifest] = None
    telegram_desk: Optional[TelegramCommandDesk] = None
    # Held only so ``close()`` can reach it: the scan lane consumes it through a closure.
    gex_observation_store: Optional[SqliteGexObservationStore] = None
    passive_measurement_store: Optional[SqlitePassiveMeasurementStore] = None
    candle_history_store: Optional[SqliteCandleHistoryStore] = None
    source_availability_store: Optional[SourceAvailabilityStore] = None
    liquidation_estimate_store: Optional[SqliteLiquidationEstimateStore] = None
    source_catalog: Optional[BinanceSourceCatalog] = None

    def close(self) -> None:
        """Close every pooled SQLite handle this runtime opened (infra/sqlite_conn).

        A batch caller composes runtime after runtime in ONE process (replay/batch), so the
        handles a run's stores keep open must be released with the run — dropping the runtime
        does NOT do it (sqlite3 connections are cyclic garbage, so they pin the run directory
        on Windows until a GC pass). Call this after the run's last read.

        Idempotent and non-destructive: a store whose pool was closed reopens on next use.
        RuntimeTicks is closed FIRST. Its close is non-blocking but refuses while any tracked
        executor/default-executor-owning scan operation is still alive, so even a direct batch
        caller cannot close a pool under a cancelled tick's surviving callable. AppWorkerGroup
        normally proves bounded quiescence before reaching this seam; this is the final invariant,
        not a second wait.
        """

        self.ticks.close()
        for store in (
            self.effect_store,
            self.scenario_store,
            self.portfolio_store,
            self.flow_observation_store,
            self.observation_snapshot_store,
            self.scan_disposition_store,
            self.watch_disposition_store,
            self.capture_manifest,
            self.gex_observation_store,
            self.passive_measurement_store,
            self.candle_history_store,
            self.source_availability_store,
            self.liquidation_estimate_store,
            # The LIVE kill authority owns no handle to close (it connects per call, by design —
            # ``infra/kill.py``), so it has no ``close``; the replay-only pooled variant does. Hence
            # the duck-typed skip rather than a type test.
            self.authority_store,
        ):
            if store is None or not hasattr(store, "close"):
                continue
            try:
                store.close()
            except Exception:  # noqa: BLE001 — teardown must never mask the run's outcome
                if store is self.source_availability_store:
                    logger.warning("source availability store close failed during runtime teardown")
                else:
                    logger.warning("store close failed during runtime teardown", exc_info=True)


def _mark_freshness_policy(
    scan_interval_seconds: float = DEFAULT_SCAN_INTERVAL_SECONDS,
) -> FreshnessPolicy:
    """Derive the watch tick's mark freshness policy from the builder's mark requirement SSOT.

    The scenario watcher re-grades the mark against this policy; sourcing it from
    ``observe.capture.builder_requirements()`` (rather than a new dial) keeps the mark freshness
    a single SSOT — the same contract the builder graded the mark under at capture time, no dual
    standard.
    """
    max_age = mark_max_age_for_scan_cadence(scan_interval_seconds)
    for requirement in builder_requirements(max_age):
        if requirement.name == MARK_FIELD:
            return FreshnessPolicy(
                requirement.max_transport_age_seconds,
                requirement.max_cache_age_seconds,
            )
    raise RuntimeError("builder requirements are missing the mark field")


def correlation_clusters_for(symbols: Iterable[str]) -> Mapping[str, str]:
    """심볼 → 상관 클러스터 (이 조립의 SSOT — 오프라인 소비자도 **이 함수**를 부른다).

    라이브 스냅샷과 오프라인 성적표가 서로 다른 군집 축을 쓰면 같은 이름의 ``n_eff`` 가 다른
    수를 뜻하게 된다(리포트가 심볼을 축으로 쓰다가 동시 보유를 독립 표본으로 세었던 것이 그
    사고 — 2026-09-08 검수 S2 #9). 축은 하나여야 하므로 config 를 들지 않은 소비자용 진입점을
    여기에 둔다(맵의 내용은 그대로 이 모듈이 소유한다).
    """
    return {symbol: _DEFAULT_CORRELATION_CLUSTER for symbol in symbols}


def _correlation_clusters(config: RuntimeConfig) -> Mapping[str, str]:
    return correlation_clusters_for(config.symbols)


def _risk_limits_from_tuning(
    config: RuntimeConfig,
    *,
    round_trip_fee_fraction: float,
    # S03: 다리당 지연 슬리피지. 기본값은 consumer(``RiskLimits``)가 소유하는 그 값이고
    # (이 모듈의 "키/범위는 config, 기본값은 consumer" 규약), 프로덕션은 ``app.fees`` 가 해석한
    # 값을 명시 주입한다 — 그 주입은 test_bootstrap_runtime 이 잠근다.
    latency_leg_cost_fraction: float = RiskLimits().latency_leg_cost_fraction,
) -> RiskLimits:
    """Build :class:`RiskLimits` from the registered sizing dials (대표님 2026-07-26 설정화).

    기존엔 사이징 한도가 dataclass 기본값으로 코드에 박혀 있어 수치 변경 = 소스 수정이었다. 이제
    ``infra.config`` 에 등록된 ``risk.*`` 다이얼로 주입한다. **미주입 키는 dataclass 기본값을 그대로
    쓴다** — 기존 다이얼(entry.buffer_atr 등)과 같은 "키/범위는 config, 기본값은 consumer" 규약이라
    다이얼을 하나도 안 넣으면 거동은 byte-identical 이다(현재 라이브가 이 상태).

    범위 검증은 두 겹이다: ``RuntimeConfig`` 가 등록된 bounds 로 1차(오타 차단), ``RiskLimits.
    __post_init__`` 이 정합성으로 2차(트레이드 리스크<=heat 캡, style_base_r<=트레이드 캡 등). 잘못된
    조합은 **부팅 실패**로 드러나며 조용히 클램프되지 않는다.

    ``style_base_r`` 은 Mapping 이라 스타일별 스칼라 키(``risk.style_base_r_scalp`` 등)로 노출하고,
    주입된 스타일만 덮어쓴다(나머지 스타일과 ``tier_mult`` 은 기본값 유지 — dataclass 가 두 키 집합이
    정확히 일치할 것을 요구하므로 스타일을 새로 만들지 않는다).
    """
    tuning = config.numeric_tuning
    defaults = RiskLimits()
    overrides: dict[str, object] = {
        "round_trip_fee_fraction": round_trip_fee_fraction,
        # S03: 06/ADD 의 손익분기는 수수료가 아니라 **왕복 집행 비용**(수수료 + 양 다리 지연)을
        # 쓴다. 지연 몫은 08 관리층이 이미 쓰던 그 SSOT(``app.fees``)에서 해석해 같이 내려보낸다 —
        # ``limits.round_trip_cost_fraction == resolve_round_trip_cost_fraction(...)`` 이 성립하고
        # 그 항등식은 test_bootstrap_runtime 이 잠근다.
        "latency_leg_cost_fraction": latency_leg_cost_fraction,
    }
    for field_name, key in (
        ("target_notional_fraction", "risk.target_notional_fraction"),
        ("max_total_margin_fraction", "risk.max_total_margin_fraction"),
        ("per_leg_margin_fraction", "risk.per_leg_margin_fraction"),
        ("max_trade_risk_fraction", "risk.max_trade_risk_fraction"),
        ("max_portfolio_heat_fraction", "risk.max_portfolio_heat_fraction"),
        ("max_cluster_heat_fraction", "risk.max_cluster_heat_fraction"),
        ("max_symbol_notional_fraction", "risk.max_symbol_notional_fraction"),
        ("max_daily_loss_fraction", "risk.max_daily_loss_fraction"),
        ("min_add_fraction_of_open", "risk.min_add_fraction_of_open"),
        ("min_size_fraction_of_intent", "risk.min_size_fraction_of_intent"),
        ("max_fill_risk_drift", "risk.max_fill_risk_drift"),
        ("min_reward_to_risk", "risk.min_reward_to_risk"),
    ):
        value = tuning.get(key)
        if value is not None:
            overrides[field_name] = float(value)
    leverage = tuning.get("risk.max_leverage")
    if leverage is not None:
        # 다이얼은 float 로 들어오지만 필드는 int (dataclass 가 >=1 을 강제).
        overrides["max_leverage"] = int(leverage)
    style_base_r = dict(defaults.style_base_r)
    style_dirty = False
    for style, key in (
        ("scalp", "risk.style_base_r_scalp"),
        ("day", "risk.style_base_r_day"),
        ("swing", "risk.style_base_r_swing"),
    ):
        value = tuning.get(key)
        if value is not None and style in style_base_r:
            style_base_r[style] = float(value)
            style_dirty = True
    if style_dirty:
        overrides["style_base_r"] = style_base_r
    return RiskLimits(**overrides)  # type: ignore[arg-type]


@dataclass(frozen=True)
class ManageConfigs:
    """Every 08 manage-layer tuning config, built in ONE place (C6).

    Before this bundle each config reached the manage lane by a different route: ``payoff`` was
    constructed inline here, six others relied on ``ManageExecutionPipeline``'s ``or XConfig()``
    fallbacks (so composition never actually injected them), ``signal_exit`` had no seam at all
    (``run_manage_tick`` built its own default every tick) and ``profit_barrier`` was a module-level
    constant in ``manage/service.py``. That meant a numeric change needed a source edit + redeploy
    in four different shapes, and there was no single site an operator dial could enter.
    """

    payoff: PayoffConfig
    signal_exit: SignalExitConfig
    profit_barrier: ProfitBarrierConfig
    soft: SoftFactConfig
    add: AddConfig
    evidence: ManageEvidenceConfig
    disqualifier: DisqualifierConfig
    reversal: ReversalConfig
    adverse_flow: AdverseFlowConfig


def _manage_configs_from_tuning(
    config: RuntimeConfig,
    *,
    round_trip_fee_fraction: float,
    round_trip_cost_fraction: float,
    min_stop_fee_mult: float,
) -> ManageConfigs:
    """Build the whole 08 config set from the registered ``manage.*`` dials (defaults = consumers).

    Same 규약 as :func:`_risk_limits_from_tuning`: the registry (``infra.config``) owns the KEYS and
    sanity BOUNDS, each consumer dataclass owns its DEFAULT VALUES, and an un-tuned runtime is
    byte-identical to the hard-coded behaviour. Range violations fail at ``RuntimeConfig`` load;
    incoherent COMBINATIONS fail in each dataclass ``__post_init__`` — never a silent clamp.

    The three fee arguments are NOT operator dials: they are the fee co-injection this composition
    root resolves once from ``app.fees`` (see the module docstring's FEE CO-INJECTION invariant), and
    they flow only into ``PayoffConfig``'s cost economics.

    ``evidence`` / ``disqualifier`` / ``reversal`` / ``adverse_flow`` have no registered dial yet;
    they are constructed here anyway so the bundle is the ONE site a later dial gets wired (no second
    route back into ``or XConfig()`` fallbacks).
    """
    tuning = config.numeric_tuning
    return ManageConfigs(
        payoff=PayoffConfig.from_tuning(
            tuning,
            round_trip_fee_fraction=round_trip_fee_fraction,
            round_trip_cost_fraction=round_trip_cost_fraction,
            min_stop_fee_mult=min_stop_fee_mult,
        ),
        signal_exit=SignalExitConfig.from_tuning(tuning),
        profit_barrier=ProfitBarrierConfig.from_tuning(tuning),
        soft=SoftFactConfig.from_tuning(tuning),
        add=AddConfig.from_tuning(tuning),
        evidence=ManageEvidenceConfig(),
        disqualifier=DisqualifierConfig(),
        reversal=ReversalConfig(),
        adverse_flow=AdverseFlowConfig(),
    )


def _charter_book(
    configs: ManageConfigs, manage_timeframe: Timeframe = _MANAGE_CANDLE_TIMEFRAME
) -> CharterBook:
    """The book constants a per-position charter normalizes (S1) — read from ONE place.

    Every value is taken from the SAME ``ManageConfigs`` instance the manage lane is given, so the
    charter can never normalize against a threshold different from the one in force. ``manage/charter``
    holds no defaults of its own for exactly this reason (one source per constant).

    ``proof_r`` is the payoff config's ``min_proven_r``, which is the same 0.5 the lifecycle reducer
    calls ``_DEFAULT_PROOF_R`` — one number with two names today. ``manage_timeframe_seconds`` is the
    cadence the "N bars" thresholds are currently counted in, and it is what the charter converts AWAY
    from (into thesis-timeframe bars).

    OPERATOR-DIAL FLOW (audited 2026-07-27, FIX-1). ``configs`` is the ``from_tuning``-resolved bundle,
    so every registered dial that feeds a charter input arrives here ALREADY RESOLVED:
    ``manage.breakeven_earned_r`` -> ``configs.soft.be_earn_r`` and
    ``manage.min_seconds_before_breakeven`` (U9-c: seconds, bars derived) -> ``configs.payoff.min_bars_before_breakeven``. The remaining
    inputs have no dial by design (``min_proven_r`` / ``min_stop_atr_mult`` are unexposed derived-SSOT
    constants — ``infra.config`` states that principle explicitly) or are fee co-injections
    (``min_stop_fee_mult`` / ``round_trip_cost``). Because a charter is birth-immutable, a dial change
    reaches POSITIONS BORN AFTER IT; already-open positions keep the charter they were stamped with.

    ⚠️ ``manage.pyramid_proof_r`` is deliberately NOT pulled in here. It is the PYRAMID GATE's envelope
    (``adds.AddConfig``), not the trail's proof bar, and its own docs state that scope — routing it into
    the charter's single ``proof_r`` would silently move the trail / signal-exit / add-cushion bars too.
    That dial reaches chartered positions the correct way instead: ``charter.effective_proof_r``
    normalizes the CALLER's book value, so the pyramid consumer's dialled number is what gets converted.
    """
    return CharterBook(
        proof_r=configs.payoff.min_proven_r,
        giveback_cap_r=_DEFAULT_GIVEBACK_CAP,
        be_earn_r=configs.soft.be_earn_r,
        min_bars_before_breakeven=configs.payoff.min_bars_before_breakeven,
        noise_floor_atr_mult=configs.payoff.min_stop_atr_mult,
        noise_floor_fee_mult=configs.payoff.min_stop_fee_mult,
        round_trip_cost_fraction=configs.payoff.round_trip_cost(),
        manage_timeframe_seconds=timeframe_seconds(manage_timeframe),
    )


@dataclass(frozen=True)
class _RestProtectiveBackfill:
    """Binds the exit lane's gap back-fill to the SAME public REST source the capture lane reads.

    A thin adapter (no policy): it only renames ``klines_range`` onto the narrow
    ``ProtectiveBackfillSource`` port so the exit lane depends on a four-argument closed-bar range,
    not on the whole market-data source. Public, unauthenticated GET only — the fetch/paging/
    fail-closed contract lives in the source.
    """

    source: BinancePublicRestSource

    def closed_candles(
        self,
        symbol: str,
        timeframe: Timeframe,
        start_open: datetime,
        end_open: datetime,
    ) -> tuple[CandleBar, ...]:
        return self.source.klines_range(symbol, timeframe, start_open, end_open)


#: The authority store's connect timeout (``infra/kill.AuthorityVersionStore._connect``). Restated
#: here because the replay-only pooled variant below must open with the SAME parameters, and a
#: contract test pins the two together so a change there cannot silently diverge here.
_AUTHORITY_SQLITE_TIMEOUT_SECONDS = 10.0


class _ReplayPooledAuthorityVersionStore(AuthorityVersionStore):
    """REPLAY-ONLY authority store that reuses one pooled handle per thread.

    The live class is deliberately UNPOOLED and says why (``infra/kill.py``
    ``AuthorityVersionStore._connect``): its fail-closed contract includes "the durable store file
    was removed/replaced", and an idle handle would keep reading the old file instead of raising.
    That reasoning is about a LIVE runtime, whose ``runtime.sqlite3`` is a long-lived operational
    file an operator (or a restore) can swap under a running process.

    A replay run's authority lives on a per-run store directory this process just created
    (``replay/driver.run_replay`` -> ``runs_root/<run_id>``), nothing outside the run ever touches
    it, and the run is a closed batch — so the detection those ~5 connects/tick buy has nothing to
    detect, while the cost is real: 실측 2026-08-17 (Windows 11 / CPython 3.12.10, 5년 BTCUSDT
    데이터셋 15m 600틱, 워밍업 20틱 분리) — the kill lane spent 13.26 ms/tick on 5.04 connects +
    13.24 statements per tick, and it dropped to 2.21 ms/tick here (the residue is the lane's
    portfolio-reduction read, not the authority). Almost none of the saving is the connect call
    itself (0.40 ms): a FRESH connection re-parses the whole ``runtime.sqlite3`` schema on its first
    statement, which made one ``read()`` cost 4.0 ms against 0.04 ms on a reused handle. The call
    PATTERN is unchanged — the same 5 checkouts/tick, now served by 2 physical opens per RUN.

    Behaviour is otherwise the base class's, untouched: it inherits every read/mutation method, so
    the trip/release/fail-closed judgments are literally the same code. Only ``_connect`` differs,
    and the pool opens with the SAME parameters the base class does (``timeout``,
    ``isolation_level=None``, ``row_factory=sqlite3.Row``).

    ``infra/sqlite_conn`` warns against pointing kill.py's ``with closing(self._connect()) as c, c:``
    shape at a pooled store because it releases the handle at BOTH exits. Verified safe for these
    three call sites (``_initialize``/``is_uninitialized``/``read``): the second release is a no-op
    (``SqliteConnectionPool.release`` returns early once ``_checked_out_by`` is None) and **nothing
    in any of them touches the connection after the block** — ``read`` returns from inside it, and
    ``is_uninitialized`` only inspects rows it already fetched. A ``test_pooled_authority_seam``
    test walks those paths through the pool and pins the parity.
    """

    def __init__(self, path: str | Path) -> None:
        # Built BEFORE the base constructor: ``AuthorityVersionStore.__init__`` runs
        # ``_initialize()``, which already calls ``_connect()``.
        self._pool = SqliteConnectionPool(
            str(path),
            timeout=_AUTHORITY_SQLITE_TIMEOUT_SECONDS,
            name="replay authority store",
        )
        super().__init__(path)

    def _connect(self) -> sqlite3.Connection:
        return self._pool.connect()

    def close(self) -> None:
        """Release this run's pooled handles (``AssembledRuntime.close``; safe to repeat)."""

        self._pool.close()


def open_authority_store(base_path: str | Path) -> AuthorityVersionStore:
    """Open ONLY the durable kill authority at a runtime data-dir (no full runtime assembly).

    Used by the operator kill CLI (``python -m auto_trade.app kill-manual`` / ``kill-clear``) to
    trip/clear the manual kill against a LIVE runtime's store: a separate lightweight sqlite WAL
    writer whose ``BEGIN IMMEDIATE`` serializes with the runtime's own kill producers. It does NOT
    take the runtime process lock (that guards the singleton runtime, not this one-shot admin write),
    and it binds the SAME ``runtime.sqlite3`` file the effect store's ``authority_store()`` binds
    (one authority-row SSOT — the filename is this module's single source of truth).
    """
    base = Path(base_path)
    base.mkdir(parents=True, exist_ok=True)  # match build_runtime's data-dir convention
    return AuthorityVersionStore(base / _MAIN_DB_FILENAME)



class _ObservationCovarianceSource:
    """Sigma_hat producer: observation-ledger marks -> synchronized returns -> shrunk covariance.

    THE COMPOSITION SEAM for S07 (R4 §2-c item 1). The estimators themselves are pure and live in
    ``risk/joint_allocation``; this adapter is the only place that knows the estimate comes from the
    observation plane, which is exactly what a composition root is for. It is constructed here (not
    in the gate) so the replay driver — which builds its runtime through this same function —
    estimates from ITS OWN run store rather than the live one.

    Two windows, per R4 item 2 ("평시 상관과 급변 시 공동 꼬리를 따로 평가합니다"):

      * NORMAL — the full lookback the observation plane retains;
      * STRESS — the most recent slice of it, which is where a joint move shows up first.

    BOTH are returned (:class:`CovarianceWindows`) and the ALLOCATION reconciles them: S07 검수
    (Codex ⑤) — "which window is worse" is only answerable against the leg SIGNS of the book being
    solved, and this producer runs before any candidate exists. Both windows are cut at ``now`` on
    BOTH the market coordinate and the physical ``captured_at`` clock, so the estimate is
    point-in-time honest by construction (``marks_by_tick``).

    SYNCHRONIZATION (S07 검수, Codex ③ — "누락 틱에서는 서로 다른 시작점의 수익률까지 같은 표본으로
    합칩니다"). Returns are differenced ON THE COMMON PANEL — the coordinates at which EVERY symbol
    was read — never per symbol and then re-joined, so the two ends of a row are one clock for every
    symbol in it. A step across a MISSED tick spans two cadences and is therefore a different random
    variable from a one-cadence step; such steps are DROPPED rather than pooled. "One cadence" is the
    configured scan interval (``app.scan_interval_seconds``), and the boundary is structural — a gap
    of one cadence or more beyond it means a tick was skipped — not a tuning dial.

    Cached for one scan cadence: the gate runs ~9x per scan tick and the panel it reads only changes
    when the scan lane appends, so re-estimating per gate tick would re-run the same SQL and the
    same arithmetic for an identical answer. The cache binds the exact visible price panel and
    stress-window membership. A same-coordinate revision or an aged-out stress member invalidates
    it; a stalled writer cannot silently re-stamp the estimate's window end.
    """

    #: Lookback for the normal window. Bounded by the observation plane's own retention (3 days,
    #: ``app/scan`` prune) — asking for more would silently return less and call it a long window.
    NORMAL_WINDOW = timedelta(days=3)
    #: The stress slice: the newest hours of the same panel. A joint drawdown is a recent-history
    #: object; averaging it into three days is precisely the "따로 평가" R4 forbids.
    #:
    #: HONESTY (0-A): the LENGTH is a DECLARED CHOICE, not a measurement. R4 §2-c item 2 requires the
    #: two regimes to be judged separately but does not say where the boundary sits, and no study in
    #: this repo has measured it. 6h is bounded above by the normal window and below by the scan
    #: cadence (~45s x 6h = ~480 rows, enough for a 5x5 covariance to be estimated rather than
    #: asserted). It is deliberately NOT a runtime dial: a dial implies a value someone measured, and
    #: the honest next step is to MEASURE the boundary (a replay sweep over window lengths), not to
    #: let it be tuned by feel. Whichever window is worse still wins, so the choice moves how sharply
    #: a joint move is detected — never whether the conservative side is taken.
    STRESS_WINDOW = timedelta(hours=6)

    def __init__(self, store, symbols: Sequence[str], *, step: timedelta) -> None:
        self._store = store
        self._symbols = tuple(sorted({symbol.strip().upper() for symbol in symbols}))
        #: One scan cadence. A return whose two coordinates are further apart than this crossed a
        #: MISSED tick and is not the same random variable as a one-cadence return.
        self._step = step
        self._cached: Optional[CovarianceWindows] = None
        self._cached_key = None

    def __call__(self, now: datetime) -> CovarianceWindows:
        if len(self._symbols) < 2:
            return absent_windows("single_symbol_universe")
        rows = self._store.marks_by_tick(
            self._symbols, now - self.NORMAL_WINDOW, until=now
        )
        if not rows:
            return absent_windows("no_observations")
        stress_floor = now - self.STRESS_WINDOW
        stress_rows = [row for row in rows if row[0] > stress_floor]
        # Same watermark/count can carry a corrected mark. Bind the cache to
        # the exact visible panel and stress membership, including aging out.
        key = (tuple(rows), len(stress_rows))
        if self._cached is not None and self._cached_key == key:
            return self._cached
        windows = CovarianceWindows(
            normal=self._estimate(rows, source="normal"),
            stress=self._estimate(
                stress_rows, source="stress"
            ),
        )
        self._cached = windows
        self._cached_key = key
        return windows

    def _estimate(self, rows: Sequence[tuple], source: str) -> CovarianceEstimate:
        """One-cadence fractional returns on the COMMON panel, then the shrunk covariance."""
        marks: dict = {}
        for coordinate, symbol, price in rows:
            marks.setdefault(coordinate, {})[symbol] = float(price)
        # The panel = the coordinates where EVERY symbol was read. A coordinate missing any symbol
        # is dropped, never filled: an imputed reading manufactures a correlation the tape never
        # showed (``synchronized_samples`` states the same rule for the pure path).
        panel = [
            (coordinate, marks[coordinate])
            for coordinate in sorted(marks)
            if all(
                symbol in marks[coordinate] and marks[coordinate][symbol] > 0.0
                for symbol in self._symbols
            )
        ]
        observations: list = []
        for position in range(1, len(panel)):
            previous_at, previous = panel[position - 1]
            current_at, current = panel[position]
            if current_at - previous_at >= 2 * self._step:
                # A tick was missed: this step spans more than one cadence, so pooling it with the
                # one-cadence rows would mix two different variances into one sample.
                continue
            for symbol in self._symbols:
                observations.append(
                    ReturnObservation(
                        symbol=symbol,
                        coordinate=current_at,
                        value=(current[symbol] - previous[symbol]) / previous[symbol],
                    )
                )
        if not observations:
            return absent_covariance(f"{source}_no_returns")
        coordinates, returns = synchronized_samples(observations, symbols=self._symbols)
        return estimate_covariance(
            coordinates, returns, symbols=self._symbols, source=source
        )


def build_runtime(
    config: RuntimeConfig,
    *,
    base_path: str | Path,
    transport: Optional[PublicRestTransport] = None,
    clock: Optional[ExchangeClock] = None,
    notifier: Optional[TelegramNotifier] = None,
    macro_collector: Optional[MacroContextCollector] = None,
    strategy_ids: Optional[Collection[str]] = None,
    parameter_overrides: Optional[Mapping[str, float]] = None,
    force_state: StrategyState | None = None,
    playbook: Optional[ManagementPlaybook] = None,
    manage_mode: ManageMode = ManageMode.LATTICE,
    quarter_cooloff_seconds: Optional[float] = None,
    pooled_authority_store: bool = False,
    markout_horizon_bars: Optional[int] = None,
    markout_wait_deadline_seconds: Optional[float] = None,
    allocation_policy: Optional[object] = None,
) -> AssembledRuntime:
    """Compose the paper-shadow runtime. ``transport`` is injected as a fake under test.

    ``clock`` is the same kind of seam as ``transport``, for the SAME reason: a historical
    replay feeds past market data, whose ``event_time`` sits days behind the host clock, and
    ``ExchangeClock`` correctly REFUSES an offset that large as a broken host clock rather
    than drift (its 1.0s bound is the 2026-07-20 fix and must not be widened). A replay
    therefore cannot move the clock through the wire — it must supply the timeline object
    itself. Default ``None`` keeps the live ``ExchangeClock(rest_transport)`` construction, so
    the production path is byte-identical; only a harness/test passes a simulated clock.
    Any injected object must satisfy the consumed surface: ``now()``, ``now_with_monotonic()``,
    and ``refresh()`` (plus ``offset_seconds``/``has_measured``/``is_stale`` for telemetry).

    ``notifier`` is the minimal Telegram alert layer (entry/exit fills, kill trip/clear, worker
    death). Default = built from the runtime env credentials (inert when unset — 미설정 시 조용히
    비활성); a test injects a spy. It is OBSERVATION-ONLY: attached post-commit / at the
    supervisor's critical-failure hook, it never touches the judgment or order path.

    ``strategy_ids`` / ``parameter_overrides`` / ``playbook`` are the Replay Lab's per-bundle seams
    (11_replay R1-6), all ``None`` on the live path so composition is byte-identical there. A
    StrategyBundle names one strategy, may re-dial that strategy's declared parameters, and carries
    one declarative management manual: ``strategy_ids`` narrows the assembled arsenal to that weapon
    and ``parameter_overrides`` re-dials its SPEC parameters (both
    ``app/composition.assemble_weapons``), while ``playbook`` hands the manual to the 08 manage lane,
    where its declared steps overlay the tick plan (``manage/playbook.overlay_playbook``). With no
    playbook injected the manage lane never calls the overlay at all.

    ``force_state`` is the same kind of per-bundle seam (``None`` on the live path, so composition is
    byte-identical there): it overwrites the narrowed weapon's SPEC ``state`` for this assembly only,
    which is how the Replay Lab scores a PASSIVE_OBSERVE weapon that 04 would otherwise refuse to
    materialize. It flows through the SAME assembly path as the other two seams
    (``app/composition._apply_forced_state``) — no branch reads it downstream.

    ``manage_mode`` (11_replay A4-b) is the SCORING authority for the 08 lane and is likewise
    replay-only: ``ManageMode.PLAYBOOK_ONLY`` makes the tick execute ONLY scenario-declared
    coordinates + declared playbook steps and record (never execute) the lattice's discretionary
    actions. The live path is ``LATTICE`` — and cannot be anything else: a manual-only assembly is
    REFUSED below unless BOTH a transport and a clock are injected (the replay harness's structural
    fingerprint — a live runtime builds both itself), so "replay-only" is a property of the
    composition root rather than a convention a future caller can quietly break.

    ``markout_horizon_bars`` / ``markout_wait_deadline_seconds`` (S05) are the exit-review
    maturity dials. ``None`` (the live path) keeps ``learn/exit_review``'s declared defaults
    (240 post-exit bars / 7200s), so live assembly is byte-identical. A replay window is often
    shorter than either, which would leave every close un-reviewed and the excursion census
    permanently empty; passing them lets a scripted window actually reach maturity. They are
    replay-only under the SAME structural gate as ``manage_mode`` because a shorter horizon
    scores a DIFFERENT question, and the run identity must carry that (the replay driver folds
    both into ``run_id``; the verdict's ``review_config_digest`` seals them per row).

    ``pooled_authority_store`` (11_replay, 3라운드 perf) swaps the kill authority for
    :class:`_ReplayPooledAuthorityVersionStore` — the SAME judgments over a reused connection. It is
    replay-only under the SAME structural gate as ``manage_mode`` and for a policy reason: the
    unpooled connect-per-call IS the live fail-closed contract (a swapped/removed store file must
    raise), and that contract is not up for a performance trade on a live runtime. A live assembly
    therefore gets the plain ``AuthorityVersionStore`` and cannot get anything else.
    """
    if not isinstance(manage_mode, ManageMode):
        raise ValueError("manage_mode must be a ManageMode")
    if pooled_authority_store and (transport is None or clock is None):
        # 같은 구조적 지문(transport+clock 동시 주입)을 요구한다 — 라이브에서는 authority 의
        # 연결-매회-개설이 "스토어 파일 교체 감지"라는 fail-closed 계약 그 자체이므로(정책3),
        # 그것을 성능으로 맞바꾸는 조립은 하네스 밖에서 존재할 수 없다.
        raise ValueError(
            "pooled_authority_store is a replay-only seam: it requires BOTH an injected transport "
            "and an injected clock (a live runtime must keep the unpooled kill authority)"
        )
    if (
        markout_horizon_bars is not None or markout_wait_deadline_seconds is not None
    ) and (transport is None or clock is None):
        # 성숙 지평은 **무엇을 채점했는가**를 바꾼다: 지평을 줄이면 더 짧은 markout 으로 verdict 를
        # 봉인하므로 라이브 학습 원장이 조용히 다른 잣대로 채워진다. 그래서 리플레이의 구조적
        # 지문(transport+clock 동시 주입)을 요구하고, 라이브에서는 아예 조립되지 않는다
        # (assert 아닌 raise — ``python -O`` 로 사라지면 게이트가 아니다).
        raise ValueError(
            "markout horizon dials are a replay-only seam: they require BOTH an injected "
            "transport and an injected clock (a live runtime must use the declared defaults)"
        )
    if manage_mode is not ManageMode.LATTICE and (transport is None or clock is None):
        # 리플레이 하네스는 **둘 다** 주입한다: 과거 데이터를 서빙하는 transport 와 그 과거를 가리키는
        # 가상 시계(ExchangeClock 은 그만한 오프셋을 정상적으로 거부하므로 리플레이는 시계를 우회할 수
        # 없다 — build_runtime docstring 참조). 따라서 "transport+clock 동시 주입"은 하네스의 구조적
        # 지문이고, 둘 중 하나라도 없으면 라이브(또는 라이브 시계 위의 스크립트) 조립이다. 조용히
        # 허용하지 않고 크게 실패한다(assert 아닌 raise: ``python -O`` 로 사라지면 게이트가 아니다 —
        # replay/driver 게이트①과 같은 규율).
        raise ValueError(
            "manage_mode is a replay-only scoring seam: it requires BOTH an injected transport and "
            "an injected clock (a live runtime must assemble with ManageMode.LATTICE)"
        )
    base = Path(base_path)
    base.mkdir(parents=True, exist_ok=True)
    main_db = base / _MAIN_DB_FILENAME
    calibration_db = base / _CALIBRATION_DB_FILENAME
    learning_db = base / _LEARNING_DB_FILENAME
    observations_db = base / _OBSERVATIONS_DB_FILENAME
    observation_snapshots_db = base / _OBSERVATION_SNAPSHOTS_DB_FILENAME
    candle_history_db = base / _CANDLE_HISTORY_DB_FILENAME
    scan_dispositions_db = base / _SCAN_DISPOSITIONS_DB_FILENAME
    risk_decisions_db = base / _RISK_DECISIONS_DB_FILENAME
    watch_dispositions_db = base / _WATCH_DISPOSITIONS_DB_FILENAME
    capture_completeness_db = base / _CAPTURE_COMPLETENESS_DB_FILENAME
    process_lock_path = base / _PROCESS_LOCK_FILENAME

    weapons = assemble_weapons(
        strategy_ids=strategy_ids,
        parameter_overrides=parameter_overrides,
        force_state=force_state,
    )
    # ONE TIMELINE (2026-07-20 시계 오차 사고). Every wall-clock instant the runtime compares
    # against an exchange-sourced ``event_time`` must be read from this clock, not from
    # ``datetime.now``. It corrects the local clock by the measured ``serverTime - local``
    # offset, so the 1.0s future-skew tolerance grades genuine lookahead instead of host
    # clock drift. Before its first refresh the offset is 0.0 = the previous local clock,
    # so composition order is not load-bearing.
    #
    # The clock samples ``/fapi/v1/time`` through the SAME allowlisted, host-pinned public
    # transport as the market data (no separate network surface). It is constructed against
    # the raw transport and only afterwards injected back as that transport's stamping clock:
    # the sampler deliberately times its own probes with the RAW local clock, so this is a
    # wiring order, not a feedback loop (exchange_clock.py::_sample_once).
    # The clock/transport reference cycle is resolved by late binding: the lambda is only
    # ever called from ``fetch`` (never during construction), by which point
    # ``exchange_clock`` is bound. An injected test transport keeps its own stamping — the
    # ``PublicRestTransport`` protocol is ``fetch``-only — and its clock simply never
    # refreshes (offset stays 0.0 = raw local, the pre-existing behaviour).
    rest_transport = (
        transport
        if transport is not None
        else UrllibPublicRestTransport(clock=lambda: exchange_clock.now_with_monotonic())
    )
    exchange_clock = clock if clock is not None else ExchangeClock(rest_transport)
    # 관측 밀도 슬라이스 (2026-09-05): the public stream plane's fold target. Created BEFORE the
    # source because the source reads it and the collector writes it — one cache, two owners, no
    # second copy of the market state. Constructing it opens nothing (no thread, no socket), so an
    # injected replay/test transport keeps a permanently EMPTY cache and therefore byte-identical
    # REST behaviour: every preferring override in the source falls through to its ``super()``.
    stream_cache = MarketStreamCache()
    source = StreamBackedPublicSource(
        rest_transport,
        cache=stream_cache,
        monotonic=lambda: exchange_clock.now_with_monotonic()[1],
    )
    # One mark-freshness SSOT object drives BOTH the registry's coherent ``current`` filter (frame-age
    # gate for the reducer's marks) and the watch tick's per-field mark re-grade — no dual standard.
    scan_interval_seconds = float(
        config.numeric_tuning.get(APP_SCAN_INTERVAL_KEY, DEFAULT_SCAN_INTERVAL_SECONDS)
    )
    mark_freshness_policy = _mark_freshness_policy(scan_interval_seconds)
    registry = CoherentSnapshotRegistry(mark_freshness_policy)

    # Capture native source receipts before the first request, on the same clock
    # as the snapshot consumers and the post-commit visibility seal. A missing
    # evidence store degrades the catalog's diagnostics without preventing boot.
    try:
        source_availability_store = SourceAvailabilityStore(
            base / _SOURCE_AVAILABILITY_DB_FILENAME, clock=exchange_clock.now,
        )
    except Exception:  # noqa: BLE001 — evidence persistence cannot block runtime assembly
        source_availability_store = None
        logger.warning("source availability store unavailable; catalog persistence disabled")
    source_catalog = BinanceSourceCatalog(
        source_availability_store,
        symbols=config.symbols,
        clock=exchange_clock.now,
        snapshot_max_age_seconds=mark_max_age_for_scan_cadence(scan_interval_seconds),
        provenance="native_rest" if transport is None else "injected_transport",
    )
    source.set_response_sink(source_catalog.capture_response)

    # Minimal Telegram alerts (V3-self-contained; inert when credentials are unset). Attached as
    # OBSERVATION-ONLY: the effect store's post-commit fill seam (entry/exit), the kill-tick
    # transition, and the supervisor's critical-failure hook — never on the judgment/order path.
    notifier = (
        notifier
        if notifier is not None
        else build_telegram_notifier_from_env(ledger_path=base / _NOTIFY_LEDGER_FILENAME)
    )

    # O6 macro-context collector. A production runtime always builds the public/keyless lanes
    # (Yahoo index levels and Deribit options); Finnhub/FRED sub-lanes are enabled independently
    # only when their own credential exists. An injected market transport identifies a replay or
    # test harness and remains isolated unless it explicitly injects ``macro_collector`` too.
    # Its durable store lives on a DEDICATED macro_observations.sqlite3 at ``base`` (isolated
    # from every trading/learning sqlite plane). It assembles + journals a MarketContext on a slow
    # cadence; scan projects only its raw PIT components into the N5 strategy fact. No active weapon
    # declares that fact yet, so this slice adds no macro direction/order authority.
    # B4 plumbing: one latest-context holder the macro worker publishes to and the manage tick reads
    # (PIT+staleness-guarded). Created unconditionally so the manage pipeline is always wired; it stays
    # empty (manage read → None → 기존 거동) unless a macro collector actually publishes to it.
    macro_context_holder = LatestMarketContextHolder()
    if macro_collector is None and transport is None:
        macro_collector = build_macro_collector(
            base,
            context_sink=macro_context_holder.publish,
            # Same exchange-corrected clock the scan/entry lanes stamp with (2026-07-26 review): with
            # the collector on raw local time, a host clock offset showed up as macro frames dated in
            # the consumer's future, which the PIT read then refuses — the numeric lane would go dark
            # from clock skew alone. One clock, one point-in-time coordinate system.
            clock=exchange_clock.now,
        )
    # P2-O6 EVENT_WINDOW producer — assembled UNCONDITIONALLY (no credential, no network: the
    # FOMC/CPI/NFP schedule is a constant in observe/macro_calendar). This is the gap the 2026-07-26
    # audit found: the scheduled-event hazard could only be published by the credentialed collector
    # above, so on a keyless deploy the ×0.5 release-window sizing never fired once. The scan lane
    # ticks it (see ScanPipeline._refresh_event_window) so the published reading and the frame that
    # consumes it are the same revision. ``supplement`` stays None here: a vendor economic calendar
    # would only ENRICH the schedule, and adding one is a credentialed slice of its own.
    event_window_publisher = EventWindowPublisher(
        sink=macro_context_holder.publish_event_window
    )

    # Fee co-injection: one resolve feeds both the shadow ledger and the entry taker fill.
    fee_stores = build_fee_injected_stores(
        config,
        main_db,
        knowledge_clock=exchange_clock.now,
    )
    effect_store = fee_stores.effect_store
    passive_measurement_store = SqlitePassiveMeasurementStore(
        base / _PASSIVE_MEASUREMENTS_DB_FILENAME,
        knowledge_clock=exchange_clock.now,
    )
    # Post-commit fill observation (fail-soft): every recorded entry/add/reduce/protect-close
    # fill routes to the notifier. No-op when the notifier is inert.
    effect_store.set_fill_observer(notifier.on_fill)
    scenario_store = SqliteScenarioStore(main_db, knowledge_clock=exchange_clock.now)
    ownership_store = SqliteOwnershipStore(main_db)
    # ONE authority file either way: the pooled replay variant binds ``main_db``, which is the very
    # path ``build_fee_injected_stores`` handed the effect store above (whose ``authority_store()``
    # binds ``self._path``) — one authority row, one SSOT, two connection strategies.
    authority_store = (
        _ReplayPooledAuthorityVersionStore(main_db)
        if pooled_authority_store
        else effect_store.authority_store()
    )
    # M9-a/M9-b durable attribution plane. It lives on a DEDICATED ``learning_db`` file (NOT main_db),
    # so a learning-sink write never contends for the effect store's write lock — a lock the manage
    # tick's execution truth holds on the critical path. Both stores also use a short connect timeout
    # so the tick's fail-soft swallow fires fast under any residual contention. The decision journal is
    # the manage-decision content SSOT; the event ledger is the 09 point-in-time evidence plane
    # (durable — was InMemory + runtime import 0 before this slice). Point-in-time safety lives in the
    # EventEnvelope availability clock, not in file location.
    decision_journal = SqliteDecisionJournal(learning_db)
    event_ledger = SqliteEventLedger(learning_db)
    # M9-c exit-review plane (post-hoc trade self-critique — "매매 복기"). Lives on the SAME dedicated
    # learning_db (attribution plane, isolated from the effect store's execution write lock). It is
    # WRITTEN ONLY by the record-only exit-review lane and read by NOTHING on any decision path — the
    # lookahead firewall (it reads post-exit marks) holds because its verdict never re-enters a
    # decision (arch test test_attribution_isolation forbids the decision plane importing it).

    # Record-only graduation proof plane (auto-adjust slice 1). Lives on the SAME dedicated learning_db
    # (its own table, isolated from the effect store's execution write lock). The proof runner reads the
    # calibration store WITHOUT writing it (no transition applied) and persists predicted transitions
    # here as PROPOSALS. Read by NOTHING on a decision/promotion path — an AST arch test forbids the
    # decision plane (and the applying path) from importing it, so the live edge stays byte-identical.
    graduation_proposal_store = SqliteGraduationProposalStore(learning_db)

    # 42i-h flow-observation plane: one store on a dedicated file; scan appends the point-in-time
    # history and the manage tick's reader consumes the rolling z/percentile/run from the SAME store
    # (one observation SSOT, no dual source). One config governs both the reader windows/min-n and the
    # scan-side retention/prune cadence.
    flow_observation_store = SqliteFlowObservationStore(observations_db)
    flow_observation_config = FlowObservationConfig(
        mark_current_max_age_sec=mark_freshness_policy.max_transport_age_seconds
    )
    flow_reader = FlowObservationReader(flow_observation_store, flow_observation_config)
    # ADD-1 venue order-grid source: ONE public, credential-free GET of ``/fapi/v1/exchangeInfo`` at
    # composition, resolved per symbol against the measured fallback snapshot (any fetch failure ->
    # fallback, logged, never a boot abort). It is fetched HERE rather than lazily in the port because
    # ``bracket_port.current`` runs on the risk path of every entry/manage tick and must not do I/O.
    # Built at THIS point (rather than beside the entry pipeline) because the scan lane's U5
    # liquidation-estimate plane reads the SAME port for its maintenance rate — one bracket object
    # per runtime, so the estimate's liquidation geometry and the risk engine's can never drift.
    bracket_port = ConfigVenueBracketPort(
        config,
        quantity_filters=fetch_venue_quantity_filters(rest_transport, config.symbols),
    )
    # U5 assumption-conditional liquidation estimate plane: its own dedicated WAL file, like every
    # other subordinate observation sink. Surfaces are fat (a JSON cell list per symbol per tick) and
    # are read latest-per-symbol by the desk, so they share a file with neither the flow time series
    # nor the fat observation summaries.
    liquidation_estimate_store = SqliteLiquidationEstimateStore(
        base / _LIQUIDATION_ESTIMATES_DB_FILENAME,
        knowledge_clock=exchange_clock.now,
    )
    # N5 Route-B reads the SAME durable files the slow macro writer and scan flow writer append.
    # The reader owns no network path and every read is ceilinged at one pre-capture ``as_of``.
    # A separate store object is intentional: the macro writer runs on another worker/cadence and
    # opens per operation, so sharing mutable connection state would create coupling for no gain.
    macro_observation_store = SqliteMacroObservationStore(
        base / MACRO_OBSERVATIONS_DB_FILENAME
    )
    macro_relation_reader = MacroRelationReader(
        macro_observation_store,
        flow_observation_store,
    )

    # Always-visible observation-summary plane: the scan lane appends one per-symbol summary per tick
    # (mark, regime + overlays, VPVR levels, health) so a downstream consumer can render an
    # observation story for EVERY symbol, not only ones that materialized a scenario. Its own file =
    # no contention with any trading write lock; recording is fail-soft in the scan lane.
    observation_snapshot_store = SqliteObservationSnapshotStore(
        observation_snapshots_db, knowledge_clock=exchange_clock.now,
    )
    observation_snapshot_config = ObservationSnapshotConfig()

    # U9-b1 캔들 이력 저장소. 엔진 capture 가 TF 창을 여기서 읽고(REST 는 증분만), 데스크 차트가
    # 같은 파일을 읽기 전용으로 연다. 구성은 fail-soft 다 — 디스크/권한 결함이 봇의 가용성을
    # 인질로 잡으면 안 되므로 그때는 None 이 되어 capture 가 U9 이전의 직접-REST 경로로 돈다
    # (조용하지 않다: ERROR 로그 + 그 경로에선 L 지평이 계속 insufficient_history 로 보인다).
    candle_history_store: Optional[SqliteCandleHistoryStore]
    try:
        candle_history_store = SqliteCandleHistoryStore(
            candle_history_db, knowledge_clock=exchange_clock.now,
        )
    except Exception:  # noqa: BLE001 — an observation store must never block boot
        candle_history_store = None
        logger.error(
            "candle history store unavailable — capture falls back to per-tick REST windows",
            exc_info=True,
        )

    # P2-D0 scan denominator: EVERY strategy x side cell of every scanned frame, with the decision
    # lane's own typed reasons. Written only by the scan lane (fail-soft) and read by NOTHING on a
    # decision path — the censored-sample fix for promotion-grade tuning evidence.
    #
    # Construction is fail-soft by design (codex S1): an OBSERVATION store must never hold the bot's
    # availability hostage. A disk/permission fault here degrades to "no denominator capture" (the
    # scan lane skips the plane when the store is None) instead of aborting composition — but it is
    # logged at ERROR, because silently losing the promotion-grade evidence plane is a real
    # regression, not a shrug. The run-adjacency tolerance is derived from the RESOLVED scan cadence
    # so a dial change moves it too (a lost tick must break a run, never be absorbed into one).
    scan_disposition_store: Optional[SqliteScanDispositionStore]
    try:
        scan_disposition_store = SqliteScanDispositionStore(
            scan_dispositions_db,
            max_observation_gap_seconds=1.5
            * float(
                config.numeric_tuning.get(
                    APP_SCAN_INTERVAL_KEY, DEFAULT_SCAN_INTERVAL_SECONDS
                )
            ),
        )
    except Exception:  # noqa: BLE001 — an evidence sink never blocks the runtime from assembling
        scan_disposition_store = None
        logger.error(
            "scan-disposition store unavailable — the scan denominator will NOT be captured "
            "this run (%s)",
            scan_dispositions_db,
            exc_info=True,
        )

    # Cross-WAL evidence completeness projection. This plane records no market fact and controls no
    # judgment; it only reconciles expectation-first attempts with receipts committed atomically in
    # each source WAL. Construction is fail-soft for the same reason as every evidence plane.
    capture_manifest: Optional[SqliteCaptureCompletenessManifest]
    try:
        # Every store that seals ``visible_at`` must share ONE clock domain with the effect store
        # (:575) and with the readers' ``as_of`` (2026-08-10). Leaving these on the raw wall clock
        # while the effect store runs on ``exchange_clock.now`` splits the timeline two ways: a
        # replay (VirtualClock) seals the learning planes at real-now and then cuts at dataset time,
        # hiding every row; and live, a ``committed_at`` from the effect store gets compared against
        # a wall-clock ``reconciled_at`` here, which can trip the "reconcile cannot precede commit"
        # invariant purely from the measured exchange offset.
        capture_manifest = SqliteCaptureCompletenessManifest(
            capture_completeness_db, knowledge_clock=exchange_clock.now
        )
        if scan_disposition_store is not None:
            capture_manifest.reconcile_source(
                scan_disposition_store.capture_source_store, scan_dispositions_db
            )
        capture_manifest.reconcile_source(
            decision_journal.capture_source_store, learning_db
        )
        capture_manifest.reconcile_source(
            effect_store.capture_source_store, effect_store.capture_source_path
        )
    except Exception:  # noqa: BLE001 — evidence accounting cannot block runtime assembly
        capture_manifest = None
        logger.error(
            "capture-completeness manifest unavailable — evidence closure is inconclusive this "
            "run (%s)",
            capture_completeness_db,
            exc_info=True,
        )

    # Construct the reviewer after the completeness manifest so EXIT_REVIEW receipts are written
    # atomically with their source row.  The review remains a subordinate/fail-soft runtime lane;
    # completeness failure only removes promotion-grade accounting, never the review itself.
    counterfactual_outcome_store = SqliteCounterfactualOutcomeStore(
        learning_db,
        capture_manifest=capture_manifest,
    )
    # M-A/M-B (2026-09-05 유동 관리): the excursion census (MFE/MAE/give-back/time-to-peak per closed
    # position) and the per-cell coefficient estimates live on the learning db and are fed by the
    # exit-review lane; the entry lane reads them PIT at charter assembly (below). Empty store ⇒
    # n=0 ⇒ book values = pre-slice behaviour (data-only rollback).
    excursion_store = SqlitePositionExcursionStore(
        learning_db, knowledge_clock=exchange_clock.now
    )
    # 성숙 다이얼은 **런 파라미터**다 (S05): ``None`` = 라이브 기본값(240 봉 / 7200s,
    # ``learn/exit_review`` 소유) 이므로 라이브 조립은 종전과 byte-identical 하고, 리플레이만
    # 값을 주어 창 안에서 성숙에 도달시킨다. 두 값은 verdict 의 ``review_config_digest`` 와
    # 리플레이 ``run_id`` 에 함께 들어가므로 다른 지평의 성적표는 자동으로 다른 런이다.
    review_dials = {}
    if markout_horizon_bars is not None:
        review_dials["horizon_bars"] = markout_horizon_bars
    if markout_wait_deadline_seconds is not None:
        review_dials["wait_deadline_seconds"] = markout_wait_deadline_seconds
    exit_review_store = SqliteExitReviewStore(
        learning_db,
        capture_manifest=capture_manifest,
        cash_capture_ledger=event_ledger,
        counterfactual_store=counterfactual_outcome_store,
        knowledge_clock=exchange_clock.now,
        excursion_store=excursion_store,
        **review_dials,
    )
    if capture_manifest is not None:
        capture_manifest.reconcile_source(
            exit_review_store.capture_source_store, learning_db
        )

    # P2-D0-b 06 verdict plane: every entry / ADD risk evaluation — allowed, denied, or "inputs
    # absent" — with its full reason list and the min-combine candidate map that names the binding
    # cap. Same fail-soft construction discipline as the scan denominator above (an evidence sink
    # never holds the bot's availability hostage) and the same ERROR log, because losing the plane
    # means the next tuning campaign is back to grepping stdout for its denominator.
    risk_decision_store: Optional[SqliteRiskDecisionStore]
    try:
        risk_decision_store = SqliteRiskDecisionStore(
            risk_decisions_db, capture_manifest=capture_manifest
        )
        if capture_manifest is not None:
            capture_manifest.reconcile_source(
                risk_decision_store.capture_source_store, risk_decisions_db
            )
    except Exception:  # noqa: BLE001 — an evidence sink never blocks the runtime from assembling
        risk_decision_store = None
        logger.error(
            "risk-decision store unavailable — 06 verdicts will NOT be captured this run (%s)",
            risk_decisions_db,
            exc_info=True,
        )

    # 05 watch-lane DEFER census (2026-09-06, ``learn/watch_disposition``) — the plane the daily
    # report lacked when the book's only armed leg sat in ``market_view:not_selected`` for 3.5h
    # unrecorded. Fail-soft like every evidence plane: a store fault degrades to "no 05 census
    # this run", logged at ERROR, and the watch tick keeps judging.
    watch_disposition_store: Optional[SqliteWatchDispositionStore]
    try:
        watch_disposition_store = SqliteWatchDispositionStore(watch_dispositions_db)
    except Exception:  # noqa: BLE001 — an evidence sink never blocks the runtime from assembling
        watch_disposition_store = None
        logger.error(
            "watch-disposition store unavailable — 05 held verdicts will NOT be captured this "
            "run (%s)",
            watch_dispositions_db,
            exc_info=True,
        )

    # One economic-geometry policy is derived from the SAME resolved fee + RiskLimits that 06
    # consumes. Inject it into scan/materialization before any candidate is born; no scenario
    # module imports app/risk configuration, and a runtime fee override cannot drift by layer.
    limits = _risk_limits_from_tuning(
        config,
        round_trip_fee_fraction=fee_stores.taker_fee_rate * 2.0,
        latency_leg_cost_fraction=resolve_latency_adverse_move_bps(config) / 10_000.0,
    )
    target_policy = StructuralTargetPolicy(
        round_trip_fee_fraction=limits.round_trip_fee_fraction,
        max_cost_to_reward=limits.max_entry_cost_r,
        # S03: 04 의 **거부** 하한(``min_cost_recovery_reward_fraction``)이 읽는 값 = 06 이 읽는
        # 그 왕복 비용. 구 코드는 이 자리에도 목표 선택 배수(fee / 0.33)를 써서 04 가 06 보다 3 배
        # 빡빡했고, 06 이 순보상 > 0 으로 통과시킬 후보를 04 가 DEFER 로 죽였다(Codex REFUTE 4).
        latency_leg_cost_fraction=limits.latency_leg_cost_fraction,
        # S03(2026-09-08): RR 하한 주입을 **거둔다**. 06 의 ``reward_to_risk_below_floor`` 게이트가
        # 기준값으로 강등됐으므로(§15.2), 04 가 계속 1.2 로 목표를 밀면 04 가 06 보다 빡빡해져
        # 살릴 수 있는 목표를 버리게 된다. 06 의 스톱도 더 이상 ``style_base_r /
        # target_notional_fraction`` 이 아니라 **구조 무효화∧노이즈 완충 경계 그 자체**라, 스타일별
        # 스톱 폭 주입은 가리키는 대상 자체가 없어졌다(``_stop_fraction_by_style`` 은 그래서 제거).
        # 04 에 남는 하한 = 수수료 하한(비용에 먹히는 목표를 애초에 안 고르는 층).
    )
    # S03: 진입 허용영역 스팬의 단일 소유자. 진입 tick(pre-claim·체결 fence) · 04 기회 게이트 ·
    # 06 maker resting 검사가 **같은 객체**를 읽어야 네 지점이 같은 영역을 잰다. 기본 *값*은
    # consumer(``risk/economic_geometry``)가 소유하고 등록 다이얼이 덮는다.
    entry_geometry_policy = EntryGeometryPolicy(
        reclaim_region_span_mult=float(
            config.numeric_tuning.get(
                ENTRY_RECLAIM_REGION_SPAN_MULT_KEY, DEFAULT_RECLAIM_REGION_SPAN_MULT
            )
        )
    )
    # C5' (2026-07-26): what counts as TWO structures comes from the SAME resolved fee. Peaks closer
    # than one round trip are one peak (the gap between them is cost, not information), and a window
    # narrower than one round trip has no structure to publish. The GRID stays fine — level
    # coordinate precision must not pay for that predicate. Sourcing the distance from ``limits`` —
    # not a second literal — means a fee dial change moves the predicate with it. ONE config object
    # feeds both the scan lane and the manage lane's rebuild, so both read one level book with one
    # config fingerprint (no dualization).
    level_config = LevelConfig(
        min_structure_separation_fraction=limits.round_trip_fee_fraction
    )
    # C6 (2026-07-26 대표님 "섀도우 모드 돌리면서 튜닝 가능하도록"): the whole 08 config set is built HERE,
    # once, from the registered ``manage.*`` dials — no manage config is left to a per-tick default or a
    # module constant. The three fee arguments stay the composition root's fee co-injection (NOT dials),
    # so the net-BE line / stop noise floor keep pricing the same round trip the shadow fill charges.
    round_trip_cost_fraction = resolve_round_trip_cost_fraction(
        config,
        round_trip_fee_fraction=target_policy.round_trip_fee_fraction,
    )
    manage_configs = _manage_configs_from_tuning(
        config,
        round_trip_fee_fraction=target_policy.round_trip_fee_fraction,
        # FEE-1: the manage lane's two "can this position afford to leave?" lines (net-BE, protective
        # noise floor) price the FULL round trip — fees plus the latency slippage the shadow fill
        # deterministically charges on both legs. Resolved from the same fee SSOT + latency dial
        # (``app/fees``) so neither number is written down twice.
        round_trip_cost_fraction=round_trip_cost_fraction,
        min_stop_fee_mult=1.0 / target_policy.max_cost_to_reward,
    )

    # B1 (2026-07-27): the ONE V3 websocket — public, credential-free liquidation stream. A daemon
    # observation thread: its death degrades the cascade fact to a reasoned abstain (fade weapons
    # go blind WITH a coverage reason), never a runtime failure. Started here so every scan tick
    # after boot reads a warming/live bucket plane.
    prior_liquidation_reads = {}
    recovery_cutoff = exchange_clock.now()
    for symbol in config.symbols:
        try:
            # Search the retained window lazily: a newer reader failure must not
            # erase the last valid read's evidence/cutoff. No old buckets revive.
            with closing(observation_snapshot_store.iter_recent(
                symbol, as_of=recovery_cutoff,
                since=recovery_cutoff - timedelta(seconds=observation_snapshot_config.retention_window_sec),
            )) as history:
                for previous in history:
                    if previous.condition_witnesses_json is None:
                        continue
                    try:
                        fact = condition_witnesses_from_json(previous.condition_witnesses_json)["liquidation_cascade"]
                        fact.validate_as_of(previous.captured_at)
                        if fact.observation is None:
                            continue
                        if fact.observation.symbol != symbol or fact.observation.as_of > recovery_cutoff:
                            raise ValueError("invalid persisted liquidation recovery coordinate")
                    except (ValueError, TypeError, KeyError, AttributeError):
                        logger.warning("invalid force-order recovery witness for %s frame=%s", symbol, previous.frame_id)
                        continue
                    prior_liquidation_reads[symbol] = fact.observation
                    break
        except Exception:
            logger.warning("force-order recovery unavailable for %s; cold start", symbol, exc_info=True)
    force_order_collector = ForceOrderCollector(
        tuple(config.symbols), prior_observations=prior_liquidation_reads,
    )
    # U9-b1 백필 러너 — 스트림 collector 와 **같은 구조적 지문**(``transport is None``)으로 라이브
    # 경로에만 붙인다. 리플레이/테스트 조립은 과거 데이터셋을 서빙하므로 "보관 목표까지 과거로
    # 내려가는" 백필이 뜻을 갖지 않고(데이터셋 경계 밖), 그 하니스의 요청 순서를 바꾸지도 않는다.
    # 증분 동기화(스캔 경로)는 두 조립 모두에서 돈다 — 창을 만드는 것은 그쪽이다.
    candle_backfill_runner: Optional[CandleBackfillRunner] = None
    if transport is None and candle_history_store is not None:
        candle_backfill_runner = CandleBackfillRunner(
            store=candle_history_store,
            source=source,
            symbols=tuple(config.symbols),
            clock=exchange_clock.now,
        )

    # 관측 밀도 슬라이스 (2026-09-05): the SECOND public websocket — one combined socket carrying
    # markPrice@1s / kline_1m / kline_15m / bookTicker / depth@100ms for the core symbols. Public,
    # credential-free, read-only (정책 §2), and structurally fail-soft: it owns no decision, and
    # every consumer of ``stream_cache`` falls back to the REST producer it wraps.
    #
    # Built ONLY on the live path (``transport is None``) — the same structural fingerprint the
    # macro lane already uses. A replay/test assembly serves PAST market data, so opening a LIVE
    # stream there would mix present ticks into a historical timeline; leaving the collector unbuilt
    # keeps that harness on pure REST/replay data with an empty cache.
    market_stream_collector: Optional[MarketStreamCollector] = None
    if transport is None:
        try:
            market_stream_collector = MarketStreamCollector(
                tuple(config.symbols),
                cache=stream_cache,
                clock=exchange_clock.now_with_monotonic,
                # The collector seeds its local books through the pinned REST door. Today
                # ``StreamBackedPublicSource`` does not override ``depth`` (so ``rest_depth`` is
                # an alias of it — safety REFUTE S3-11); the pin exists so that a FUTURE
                # book-preferring ``depth`` override cannot hand the collector the very book it is
                # supposed to synchronize.
                depth_snapshot_fetcher=source.rest_depth,
            )
        except Exception:  # noqa: BLE001 — an observation plane must never block boot
            logger.warning(
                "market stream collector unavailable — observation stays REST-only",
                exc_info=True,
            )
            market_stream_collector = None
    # INN-1b-safe consumer of the dealer-gamma plane: a READ handle on the macro worker's journal,
    # graded into sign-free pin facts. Opening it is fail-soft — if the file cannot be opened the
    # scan lane runs with no reader and every option-chain symbol sees a reasoned abstain, which is
    # exactly the state a keyless deploy is already in.
    gex_observation_store: Optional[SqliteGexObservationStore] = None
    try:
        gex_observation_store = SqliteGexObservationStore(base / _GEX_DB_FILENAME)
        gamma_pin_reader = GammaPinReader(gex_observation_store).read
    except Exception:  # noqa: BLE001 — an observation plane must never block boot
        logger.warning("gamma pin store unavailable — pin facts stay unwired", exc_info=True)
        gex_observation_store = None
        gamma_pin_reader = None
    # V-2/V-3 (2026-09-05): ONE market-view holder per runtime, injected into the producer (scan)
    # and the consumer (04 admission gate). The module-level ``SHARED_MARKET_VIEW_HOLDER`` default
    # is a process global kept only as a no-injection fallback — production never relies on it.
    market_view_holder = MarketViewHolder()
    scan_pipeline = ScanPipeline(
        source=source,
        source_catalog=source_catalog,
        clock=exchange_clock.now_with_monotonic,
        assembly=weapons,
        config=config,
        market_view_holder=market_view_holder,
        scenario_store=scenario_store,
        snapshot_registry=registry,
        flow_observation_store=flow_observation_store,
        flow_observation_config=flow_observation_config,
        observation_snapshot_store=observation_snapshot_store,
        observation_snapshot_config=observation_snapshot_config,
        liquidation_estimate_store=liquidation_estimate_store,
        # The SAME bracket the risk engine evaluates against — one maintenance rate per runtime.
        venue_bracket_reader=bracket_port.current,
        source_availability_store=source_availability_store,
        scan_disposition_store=scan_disposition_store,
        capture_manifest=capture_manifest,
        target_policy=target_policy,
        ladder_policy=LadderPolicy(
            min_rung_improvement_fraction=round_trip_cost_fraction * 1.5,  # unverified initial
        ),
        level_config=level_config,
        event_window_publisher=event_window_publisher,
        market_context_holder=macro_context_holder,
        force_order_collector=force_order_collector,
        # B7: the second-entry judge reads the durable close-reason lineage (protective-stop LOSS
        # closes) — observation tag only until the census sizes the cohort.
        stop_loss_close_reader=effect_store.recent_protective_loss_close,
        gamma_pin_reader=gamma_pin_reader,
        macro_relation_reader=macro_relation_reader.read,
        candle_history=candle_history_store,
    )

    calibration_store = SqliteCalibrationStore(
        calibration_db,
        capture_manifest=capture_manifest,
        knowledge_clock=exchange_clock.now,
    )
    if capture_manifest is not None:
        capture_manifest.reconcile_source(
            calibration_store.capture_source_store, calibration_db
        )
    entry_service = EntryPreparationService(
        effect_store=effect_store,
        calibration_store=calibration_store,
        risk_decision_store=risk_decision_store,
    )

    # KILL-1 (2026-07-27): the freq kill counts ENTRY and ADD claims on SEPARATE axes with SEPARATE
    # thresholds. BOTH ceilings are DERIVED here — at the one place that holds every structural input:
    #   * ADD   = the LIVE concurrent-position ceiling (one open position per allowed symbol, the
    #     ``risk/engine.py`` setup dedup) x the LIVE per-position Turtle unit cap + its single planned
    #     ladder rung. A retuned ``manage.pyramid_max_adds`` moves the kill ceiling with it.
    #   * ENTRY = the SAME concurrent-position ceiling x (1 + one legitimate turnover per symbol). The
    #     hand-picked literal it replaces (5) sat BELOW the structural normal maximum (6 core symbols),
    #     so a normally-full book tripped ``entry_rate:`` on itself — the exact defect KILL-1 fixed for
    #     ADD, left standing on ENTRY.
    # An explicit ``kill.entry_rate_count`` / ``kill.add_rate_count`` dial still overrides its
    # derivation (derived -> dialled ladder).
    kill_tuning = KillPolicyTuning.from_tuning(
        config.numeric_tuning,
        derived_add_count=derive_add_rate_count(
            symbol_count=len(config.symbols),
            pyramid_max_adds=manage_configs.add.pyramid_max_adds,
        ),
        derived_entry_count=derive_entry_rate_count(symbol_count=len(config.symbols)),
    )
    portfolio_store = SqlitePortfolioSnapshotStore(
        main_db,
        mark_reader=registry,
        reservation_reader=EffectStoreReservationReader(effect_store),
        authority_store=authority_store,
        claim_counter=effect_store,
        allowed_symbols=frozenset(config.symbols),
        correlation_clusters=_correlation_clusters(config),
        kill_tuning=kill_tuning,
    )
    # S07 (R4 §2-c): ONE allocation seam per runtime. The 04 gate publishes the batch identity into
    # it and the entry / manage lanes read it back — injected rather than a module global so a replay
    # run cannot read (or overwrite) the allocation another run in the same process published
    # (S07 검수, Codex ② / safety F8). Per-CANDIDATE stamps do not travel through here at all: they
    # ride the intent's own durable outbox row.
    allocation_binding_holder = AllocationBindingHolder()

    entry_pipeline = EntryExecutionPipeline(
        allocation_binding_reader=allocation_binding_holder.latest,
        scenario_store=scenario_store,
        effect_store=effect_store,
        entry_service=entry_service,
        book_source=source,
        portfolio_port=portfolio_store,
        bracket_port=bracket_port,
        lease_store=ownership_store,
        limits=limits,
        # M-C: measured per-cell give-back coefficient + credibility k, read PIT at charter assembly.
        management_coefficient_source=excursion_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        taker_fee_rate=fee_stores.taker_fee_rate,
        latency_adverse_move_bps=resolve_latency_adverse_move_bps(config),
        # maker E resolver 다이얼 — 등록 키(infra/config)로 덮고 기본값은 consumer
        # (entry/execution_policy) 소유. 로스터 전 무기 AGGRESSIVE_REQUIRED 기본이라 라이브
        # 거동 무변경.
        passive_max_wait_seconds=float(
            config.numeric_tuning.get(
                EXECUTION_PASSIVE_MAX_WAIT_KEY, DEFAULT_PASSIVE_MAX_WAIT_SECONDS
            )
        ),
        passive_min_spread_bps=float(
            config.numeric_tuning.get(
                EXECUTION_PASSIVE_MIN_SPREAD_BPS_KEY, DEFAULT_PASSIVE_MIN_SPREAD_BPS
            )
        ),
        # maker E: passive delta fill 의 명시 수수료(단일 resolve — fee_stores 와 동일 원천,
        # 이원화 금지) + X7 취소크레딧 다이얼(0.0 = 보수 기본). S12 부터 이 **같은** 요율이
        # 총비용 비교의 maker 항으로도 들어간다(요율 원천은 하나 — ``app.fees``).
        maker_fee_rate=fee_stores.maker_fee_rate,
        # S12: one cost-measurement plane for both selected styles, conditioned on
        # symbol/side/trigger/horizon/model/fees. Economic fills stay in effect_store.
        passive_measurement_store=passive_measurement_store,
        knowledge_clock=exchange_clock.now,
        passive_cancellation_credit_ratio=float(
            config.numeric_tuning.get(
                EXECUTION_PASSIVE_CANCELLATION_CREDIT_RATIO_KEY, 0.0
            )
        ),
        # E-2: BAND_DRIFTED 연속 보류 상한. 기본값은 consumer(entry_execution)가 소유하고
        # 등록 키로 덮는다 — ``int()`` 절삭은 kill.*_rate_count 와 같은 규약이다.
        band_drift_max_holds=int(
            config.numeric_tuning.get(
                ENTRY_BAND_DRIFT_MAX_HOLDS_KEY, DEFAULT_BAND_DRIFT_MAX_HOLDS
            )
        ),
        # 위험 국면 사이징 축소 3축 배선 (2026-07-26 — 배선 갭 봉합). ``_event_scaled_limits`` 가
        # 예정 이벤트(FOMC/CPI/NFP RELEASE 창 ×0.5)·뉴스 hazard(CRITICAL ×0.5 / ELEVATED ×0.75)·
        # 변동성 레짐(VIX 자기이력 분위수 ×1.0→0.5)을 곱해 ``target_notional_fraction`` 을 줄인다.
        # 로직·단위테스트는 완성돼 있었으나 이 인자가 빠져 holder=None → 라이브에서 **한 번도 발동한
        # 적이 없었다**(대표님 실패 시나리오 "지표 발표 전 진입했다가 사이즈 축소를 못해 털림"에
        # 정확히 대응하는 방어가 죽어 있던 것). 관리 레인(아래 ManageExecutionPipeline)은 같은
        # holder 를 이미 받고 있었다 — 생산자·소비자 한쪽만 배선된 전형(§3-N).
        # 축소 전용(곱이 1.0 이상이면 원본 반환)이라 위험을 늘리는 방향으로는 작동할 수 없다.
        # 재발 방지 = tests/auto_trade/app/test_hazard_sizing_wiring.py (composition 계약).
        market_context_holder=macro_context_holder,
        # S1b 4번째 hazard 축 — 심볼 자신의 실현 레인지 변동성(GK) 백분위. scan 이 publish 하는
        # 코히어런트 스냅샷 레지스트리를 PIT-bounded 로 읽는다(관리 ADD 레인은 자기 snapshot_source
        # 로 같은 축을 소비 — 한쪽만 배선하는 §3-N 전형을 반복하지 않는다).
        snapshot_source=registry,
        # U3e: the structure premise axis measures the SAME level book the scan/materializer
        # build from that registry frame — one recipe, one policy, no second source (§3-O①:
        # a premise axis nobody wires is a producer with no consumer).
        level_config=level_config,
        structural_target_policy=target_policy,
        # S1 per-position charter: the entry fill resolves it from the 04 declaration + the geometry it
        # opens with, and commits it in the fill's own transaction. CENSUS ONLY in this slice — no
        # manage threshold reads it yet (behaviour diff 0 is the slice's completion condition).
        charter_book=_charter_book(manage_configs),
        capture_manifest=capture_manifest,
        # S03: 이 파이프라인의 pre-claim 게이트·체결 fence·(entry_service 경유) 06 이 한 정책을 읽는다.
        geometry_policy=entry_geometry_policy,
    )

    # The exit lane shares the entry lane's effect-outbox owner (they are reducer-serialized,
    # so they never hold the fencing lease at the same instant); it closes open positions off
    # the SAME durable effect store + scan-published snapshot registry.
    closed_candle_source = _RestProtectiveBackfill(source)
    exit_pipeline = ExitExecutionPipeline(
        effect_store=effect_store,
        snapshot_source=registry,
        lease_store=ownership_store,
        # Gap back-fill (2026-07-27): the SAME public REST source the capture lane reads, narrowed
        # to a closed-bar range port. Required — a lane without it cannot prove an observation gap
        # complete and would re-open the gap-through fill path.
        backfill_source=closed_candle_source,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        # B4 S2-1: the protective (dominant settlement) lane pays the SAME config-resolved taker
        # economics as the aggressive lanes — one fee/λ source for every fill the ledger records.
        taker_fee_rate=fee_stores.taker_fee_rate,
        latency_adverse_move_bps=resolve_latency_adverse_move_bps(config),
        capture_manifest=capture_manifest,
    )

    # The 08 manage lane (slice 42h) shares the same effect-outbox owner + durable stores as
    # entry/exit (reducer-serialized, so the fencing lease never overlaps). It closes the
    # judgment loop off the SAME scan-published snapshot registry and public-depth book source.
    def allocate_managed_increase(*, intent, position, edge, feasibility, portfolio, now, **_context):
        # Invoked only after composition has constructed the common 04 gate below.
        # The manage lane consumes the exact request's durable binding.
        solved = opportunity_gate.allocate_management_intent(
            intent, position, edge, feasibility, portfolio, now=now)
        return solved.binding

    def allocate_managed_campaigns(requests, portfolio, *, now, target_requests=()):
        return opportunity_gate.allocate_management_intents(requests, portfolio, now=now,
                                                            target_requests=target_requests)

    def recover_managed_sources():
        # Only seal already committed source facts; the manager then obtains a
        # fresh current book and allocation at its actual knowledge clock.
        return exposure_targets_store.recover_latest()

    from auto_trade.storage.trade_campaign_ledger import CampaignManagementJournal

    manage_pipeline = ManageExecutionPipeline(
        allocation_binding_reader=allocation_binding_holder.latest,
        add_admission=allocate_managed_increase,
        campaign_allocator=allocate_managed_campaigns,
        campaign_journal=CampaignManagementJournal(effect_store.capture_source_path, clock=exchange_clock.now),
        campaign_source_recovery=recover_managed_sources,
        knowledge_clock=exchange_clock.now,
        effect_store=effect_store,
        cash_sample_interval_seconds=float(
            config.numeric_tuning.get(APP_MANAGE_INTERVAL_KEY, DEFAULT_MANAGE_INTERVAL_SECONDS)
        ),
        cash_observation_clock=exchange_clock.now,
        runtime_config_digest=config.digest,
        semantic_replay_code_digest=manage_semantic_code_digest(),
        capture_manifest=capture_manifest,
        scenario_store=scenario_store,
        snapshot_source=registry,
        # S8: the λ̂ plane for the flow-excess judgment (same store the scan pipeline writes) + the
        # registered baseline-window dial (a measurement-window choice, C6).
        scan_disposition_store=scan_disposition_store,
        signal_baseline_window_hours=float(
            config.numeric_tuning.get(SIGNAL_BASELINE_WINDOW_HOURS_KEY, 24.0)
        ),
        # Same mark-freshness SSOT the registry + watch tick use: the manage tick refuses to act on a
        # frame older than this bound (layer parity — a stale frame HOLDs instead of rearm/reduce/ADD).
        mark_freshness_policy=mark_freshness_policy,
        book_source=source,
        bracket_source=bracket_port,
        candle_timeframe=_MANAGE_CANDLE_TIMEFRAME,
        lease_store=ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        limits=limits,
        # C6: every 08 config comes from the ONE ``manage_configs`` bundle above (dial-injected,
        # defaults = consumers). Passing them explicitly retires the pipeline's ``or XConfig()``
        # fallbacks on the production path — those now exist only for direct construction in tests.
        payoff_config=manage_configs.payoff,
        signal_exit_config=manage_configs.signal_exit,
        profit_barrier_config=manage_configs.profit_barrier,
        soft_config=manage_configs.soft,
        add_config=manage_configs.add,
        evidence_config=manage_configs.evidence,
        disqualifier_config=manage_configs.disqualifier,
        reversal_config=manage_configs.reversal,
        adverse_flow_config=manage_configs.adverse_flow,
        # S1 (2026-07-24) chop-shakeout 결정성 게이트: 닫힌봉 무효화 이탈이 ATR 노이즈 밴드를 넘을 때만
        # STRUCTURAL_INVALIDATION → FULL_EXIT. RANGE/TRANSITION(chop·원웨이 끝물)엔 더 큰 밴드. 실측 최근
        # premature-stop 3/3(structural→full_exit→~+0.6R 회복) 대응. 롤백: 작은 양수 dial→밴드≈0≈pre-S1
        # (config bounds 가 exact 0 거부); 하드 disable 은 이 줄을 InvalidationDecisivenessConfig(enabled=
        # False) 또는 None 으로 교체(byte-identical pre-S1). resting SL·P0 는 이 게이트와 독립(안전 불변).
        invalidation_decisiveness_config=InvalidationDecisivenessConfig.from_tuning(
            config.numeric_tuning
        ),
        taker_fee_rate=fee_stores.taker_fee_rate,
        latency_adverse_move_bps=resolve_latency_adverse_move_bps(config),
        # The SAME level config the scan lane builds its book with (C5). The manage tick rebuilds the
        # book from the published snapshot, so an un-injected default here would rebuild it on a
        # different grid than the one every scenario was born on.
        level_config=level_config,
        # 08 ADD lane (42i-g): the SAME calibration edge + portfolio reducer the entry lane reads,
        # so an ADD re-approval sees one edge/portfolio SSOT (no dual source vs 05).
        calibration_store=calibration_store,
        portfolio_port=portfolio_store,
        # P2-D0-b: the SAME verdict plane the entry lane writes, so both lanes' 06 evidence lands in
        # one file with one schema (no per-lane fork).
        risk_decision_store=risk_decision_store,
        # 08 kill-exit axis (42i-h · P2-KX): the concrete durable-authority exit-demand source with its
        # APPROVED policy — ``manual:`` (operator kill CLI) and ``daily_loss:`` FLATTEN; ``drawdown:``
        # is SHADOW-OBSERVED only, because it has no release path (2026-07-27 withdrawal of its
        # 2026-07-26 promotion — a flatten gate that cannot be released is a permanent deadlock).
        # Every non-manual episode records its cost-honest valuation to the 09 ledger, which the
        # exit-review lane joins to the realized outcome. The policy SSOT is ``infra/kill.py`` and the
        # class defaults read from it; pass explicit prefixes here to override. Reason-prefix hard-거부
        # (entry_rate / system-degradation) is enforced in code and is NOT widened by this.
        kill_exit_source=AuthorityKillExitSource(authority_store),
        # 42i-h flow reads: the SAME flow-observation store the scan lane writes, read as a rolling
        # z/percentile/run at each frame watermark. Dormant until the self-collected history clears
        # min-n (정직한 점진 활성) — no live behavior jump on wiring.
        flow_reads_source=flow_reader,
        # M9-a/M9-b: durably attribute every elected manage decision (content SSOT) + a point-in-time
        # 09 reference event (index). Both fail-soft inside the tick, so a durable-write fault never
        # interrupts protection of an open position.
        decision_journal=decision_journal,
        event_ledger=event_ledger,
        # B4 macro consumption: the latest-context holder (fed by the macro worker) + the weight/floor
        # SSOT built from the runtime numeric_tuning dials (defaults = documented research priors). When
        # no macro worker publishes, the holder stays empty → macro_context=None → 기존 거동 그대로.
        market_context_holder=macro_context_holder,
        risk_score_config=RiskScoreConfig.from_tuning(config.numeric_tuning),
        # P2-M6 ①: the SAME cluster map the portfolio snapshot store receives (one SSOT — the
        # relation resolver and 06's cluster budget can never disagree about what is correlated).
        correlation_clusters=_correlation_clusters(config),
        # Replay Lab bundle seam (R1-6): the declarative management manual whose steps overlay the
        # tick plan. ``None`` on the live path (and in every test that does not inject one), where
        # the manage lane never reaches the overlay — byte-identical composition.
        playbook=playbook,
        # Replay Lab 채점 권한 (A4-b). LATTICE = 라이브 = 이 인자 이전과 동일 거동.
        manage_mode=manage_mode,
        # 관리 알림 (2026-07-22, 대표님 "텔레그램 관리 알림도 붙여"). A manage EXIT already reaches
        # 대표님 through the fill observer wired above; a stop RATCHET trades nothing and so was
        # invisible. Passing the same notifier closes that gap. Inert without credentials.
        notifier=notifier,
    )

    # 04-6 Phase 2: the watch tick's opportunity arbitration gate — the SAME producers the
    # entry lane uses (book source, portfolio truth, calibration edge, 06 limits; depth/TTL
    # mirror EntryExecutionPipeline's defaults) feeding scenario/arbiter.OpportunityArbiter.
    # Only arbiter-SELECTED intents reach the READY outbox; deferred legs re-evaluate next
    # tick. 06 remains the final risk gate at the entry tick — this only reduces, never
    # approves.
    exposure_targets_store = ExposureTargetsStore(main_db, clock=exchange_clock.now)
    opportunity_gate = ArbiterOpportunityGate(
        book_source=source,
        portfolio_port=portfolio_store,
        calibration_store=calibration_store,
        limits=limits,
        depth_limit=100,
        feasibility_ttl=timedelta(seconds=30),
        # 교차 틱 이중발행 가드: 앞선 틱이 남긴 READY outbox 를 점유로 취급(같은 심볼
        # 후보 유보 — entry 레인이 소비/은퇴하면 다음 틱 재발화).
        ready_intent_reader=scenario_store.read_ready_intents,
        # entry tick 과 동일한 hazard-scaled limits 로 heat 청구(정적 limits 청구는
        # hazard 구간에서 최대 2배 과청구 = 정상 후보 기아).
        limits_resolver=entry_pipeline.scaled_limits,
        # S03: 심볼 점유 판정이 진입 tick 과 같은 영역을 재게 하는 그 정책(같은 객체).
        geometry_policy=entry_geometry_policy,
        # S07 (R4 §2-c): the cross-symbol market view is now a CONDITIONAL-DISTRIBUTION input, not
        # a membership rule — the gate reads bias / RS to tilt a candidate's mu and lets the joint
        # allocation decide the size. The retired three-symbol universe and the fixed 2R/2R/3R
        # directional budget are gone from the live path entirely; they survive only as
        # ``risk.joint_allocation.LegacyMembershipPolicy`` for the replay A/B baseline.
        market_view_reader=market_view_holder.latest,
        # Staleness follows the CONFIGURED scan cadence, not the code default (safety REFUTE
        # S2-3): the view is stamped at tick START and published at tick END, so "two missed
        # publications" from the stamp is two cadences plus one tick's duration = three cadences.
        # A dial that slows the scan past the code default must not silently drop the tilt.
        market_view_max_age=timedelta(seconds=3.0 * scan_interval_seconds),
        exposure_unit_r_fraction=max(limits.style_base_r.values()),
        # The joint-allocation policy. ``allocation.conditional_tilt_r`` scales the bias/RS tilt on
        # a candidate's mu and defaults to 0.0 — the mechanism is wired and tested, but the
        # coefficient remains UNMEASURED in R units. S10's offline RS/lead-lag study is
        # INCONCLUSIVE; neither its IC nor a return-unit slope is an allocation coefficient.
        # S07 policy axis. ``None`` = the live joint allocation. The Replay Lab injects a policy
        # object here to run the A/B (``replay/driver.run_replay(allocation_policy=...)``) — the
        # ONLY way a different allocation rule can reach this gate, so a policy comparison is
        # always a whole-runtime substitution rather than a flag inside the judgment.
        allocation_policy=(
            allocation_policy
            if allocation_policy is not None
            else JointAllocationPolicy(
                conditional_tilt_r=float(
                    config.numeric_tuning.get("allocation.conditional_tilt_r", 0.0)
                ),
            )
        ),
        allocation_binding_publisher=allocation_binding_holder.publish,
        exposure_targets_store=exposure_targets_store,
        exposure_policy_version="joint-allocation-exposure-v1",
        # Sigma_hat from this runtime's OWN observation ledger (live or replay run store).
        covariance_source=_ObservationCovarianceSource(
            observation_snapshot_store,
            config.symbols,
            # One cadence = one scan tick. A mark pair further apart than this crossed a missed
            # tick and is not a one-cadence return (see the class note on synchronization).
            step=timedelta(seconds=scan_interval_seconds),
        ),
        # Durable scenarios written by a weapon that has since been demoted to PASSIVE_OBSERVE
        # (or disabled) must not keep entering through their READY intents — the materializer
        # only guards NEW candidates (safety REFUTE S2-7; same defence-in-depth 06 applies to
        # pre-policy fee floors). Demoted = every weapon the arsenal knows MINUS the entering
        # roster (the roster property's first consumer, S3-12); see the gate on why a deny-list.
        demoted_strategy_ids=frozenset(
            spec.strategy_id for spec in weapons.strategy_registry.specs
        )
        - frozenset(spec.strategy_id for spec in weapons.strategy_registry.entering_specs),
    )

    ticks = RuntimeTicks(
        clock=exchange_clock.now,
        exchange_clock=exchange_clock,
        scan_pipeline=scan_pipeline,
        opportunity_gate=opportunity_gate,
        scenario_store=scenario_store,
        trigger_evaluators=weapons.trigger_evaluator_registry,
        invalidation_evaluators=weapons.invalidation_evaluator_registry,
        closed_candle_source=closed_candle_source,
        snapshot_registry=registry,
        mark_freshness_policy=mark_freshness_policy,
        entry_pipeline=entry_pipeline,
        exit_pipeline=exit_pipeline,
        manage_pipeline=manage_pipeline,
        effect_store=effect_store,
        portfolio_store=portfolio_store,
        authority_store=authority_store,
        limits=limits,
        kill_tuning=kill_tuning,
        calibration_store=calibration_store,
        shadow_fill_reader=effect_store,
        # M9-c exit-review lane: the verdict store + its two read sources — the decision journal
        # (records_for_position) and the observation-snapshot mark series (marks_after). All read-only
        # inputs; the lane WRITES only the exit_review_store. Wired here so the plane is live; the tick
        # is a fail-soft no-op if any is None.
        exit_review_store=exit_review_store,
        exit_review_decision_reader=decision_journal,
        exit_review_mark_reader=observation_snapshot_store,
        # P2-KX: the SAME evidence ledger the manage tick writes its cost-honest kill-exit valuations
        # to, read back (indexed prefix scan, PIT-bounded) so every closed position's verdict carries
        # "the kill said flatten here" next to "what holding actually produced".
        exit_review_kill_reader=LedgerKillEpisodeReader(event_ledger),
        # Record-only graduation proof lane: the read-only proof runner over the calibration store,
        # persisting predicted transitions as durable proposals. Applies nothing (the store is written
        # only, read by no decision/promotion path), so the tick is a fail-soft no-op when unwired.
        graduation_proposal_store=graduation_proposal_store,
        # maker E tape collector lane: working passive 주문의 aggTrades tape 전진 (active-
        # maker-only — 평시 no-op). 같은 공개 REST source·같은 effect store 를 재사용한다.
        passive_tape_collector=PassiveTapeCollector(
            effect_store=effect_store, source=source,
            measurement_store=passive_measurement_store, book_source=source,
            knowledge_clock=exchange_clock.now,
        ),
        # U9-b1 캔들 이력 백필 lane(라이브 전용 · 비-critical · 예산제). 스캔/워치/매니지 틱과
        # 별도 loop 라서 그 틱 예산을 구조적으로 침범할 수 없다.
        candle_backfill_runner=candle_backfill_runner,
        # Live decision frame (2026-09-05, ``observe/live_frame``): the SAME stream-backed public
        # source the entry lane's band re-check and the manage lane's stop guard already read. The
        # watch tick re-anchors each symbol's coherent snapshot on its <=1s quote mid before the
        # trigger is judged, so an intent is emitted when the market IS in the band — not where it
        # was 45s ago. A REST-only / replay source has no ``live_quote_mid`` seam → byte-identical.
        live_quote_source=source,
        # 05 watch-lane DEFER census (2026-09-06): durable per-leg held-verdict counts + 60s gate
        # census log. Observation only — None here would only silence the census, never a judgment.
        watch_disposition_store=watch_disposition_store,
        # Kill-transition alerts (trip/clear) are observed at the kill tick — the notifier
        # dedups on the authority snapshot and skips worker_critical (that is the worker-death
        # alert). Inert when the notifier is unconfigured.
        notifier=notifier,
        # S2a quarter-boundary cooloff: the operator dial resolved here (None = un-tuned = the
        # watcher's own default), threaded through the watch tick to ``watch_leg`` — registering
        # the key without this injection would be a dead dial (C7 class).
        # 명시 override(코드 seam — 0.0 허용) > 운영자 다이얼 > watcher 기본값. 0.0 은 봉경계
        # 정렬 하네스(리플레이) 전용이라 다이얼 bounds 가 의도적으로 표현하지 못한다.
        quarter_cooloff_seconds=(
            quarter_cooloff_seconds
            if quarter_cooloff_seconds is not None
            else config.numeric_tuning.get(ENTRY_QUARTER_COOLOFF_SECONDS_KEY)
        ),
    )

    boot = AppBoot(
        config=config,
        effect_store=effect_store,
        ownership_store=ownership_store,
        process_lock_path=str(process_lock_path),
        owner_id=_RUNTIME_OWNER_ID,
        # ONE TIMELINE: boot reads the same exchange-corrected clock as every other lane. At boot
        # the offset is still 0.0 (the clock worker starts AFTER boot), so this is byte-identical
        # to the previous local clock today — it simply leaves no raw-local reading on the decision
        # timeline for a future refresh-before-boot to desynchronize (§3-J latent coupling).
        clock=exchange_clock.now,
        # I5 boot reconcile: the manage lane re-derives per-position protection at boot (re-arm via
        # its OWN path — no dualization) so a restart with fully-protected open positions reaches
        # RUNNING instead of the protective-only stall. Shares the SAME effect store + effect-outbox
        # owner as the manage tick (reducer-serialized; boot holds the lease briefly before workers).
        protection_reconciler=manage_pipeline,
    )
    # Inbound Telegram command desk (status / positions / today / market / news / macro /
    # killclear). Same credentials as the notifier; inert when unset. Started with the worker
    # group so assembly-only tests never open getUpdates.
    telegram_desk = build_telegram_desk_from_env(
        data_dir=base,
        authority_store=authority_store,
        symbols=config.symbols,
        # The desk's long-poll hold / HTTP timeout are derived from the SAME shutdown budget the
        # worker group joins it with — a poll in flight must unwind before ``stop()`` raises
        # (2026-09-06 root cause: 25s hold vs 15s budget = RuntimeCleanupError on every restart).
        shutdown_deadline_seconds=SHUTDOWN_DEADLINE_SECONDS,
    )

    workers = AppWorkerGroup(
        force_order_collector=force_order_collector,
        # Second public stream (observation density). Same lifecycle contract as the force-order
        # collector: constructed at build, started only when the runtime actually starts, stopped
        # inside the group's one bounded shutdown deadline. None on an injected-transport assembly.
        market_stream_collector=market_stream_collector,
        ticks=ticks,
        config=config,
        authority_store=authority_store,
        # Worker-death alert: when a critical loop exhausts its restart budget the supervisor
        # trips the kill AND (here) notifies which worker died. Inert when unconfigured.
        notifier=notifier,
        # O6 macro lane (non-critical). Production includes keyless Yahoo/Deribit even without a
        # vendor credential; an injected replay/test transport remains isolated unless explicitly
        # supplied a collector.
        macro_collector=macro_collector,
        telegram_desk=telegram_desk if telegram_desk.configured else None,
    )
    controller = RuntimeController(
        config=config,
        boot=boot,
        workers=workers,
        scan_runner=ticks.scan_tick,
        weapons=weapons,
    )

    # Lifecycle alert #5: announce that the runtime came up, with the facts 대표님이 폰에서 "봇이
    # 제대로 살아있나"를 판정하는 데 필요한 것들 — 모드·심볼·전략 수·킬스위치 초기 상태. This also
    # ARMS the matching shutdown alert (#6), so an on/off pair is always visible on the phone.
    # Observation-only and fail-soft inside the notifier: an alert fault cannot fail composition.
    # The authority read is guarded here too — an unreadable store degrades to "상태 미상"
    # (kill_snapshot=None omits the line) rather than blocking the runtime from assembling.
    boot_kill_snapshot = None
    try:
        boot_kill_snapshot = authority_store.read()
    except Exception:  # noqa: BLE001 — a decoration read never gates composition
        logger.debug("startup kill snapshot unavailable", exc_info=True)
    notifier.notify_startup(
        mode=config.mode.value,
        symbols=config.symbols,
        strategy_count=len(weapons.weapon_ids),
        kill_snapshot=boot_kill_snapshot,
    )

    return AssembledRuntime(
        controller=controller,
        workers=workers,
        ticks=ticks,
        boot=boot,
        weapons=weapons,
        effect_store=effect_store,
        scenario_store=scenario_store,
        ownership_store=ownership_store,
        authority_store=authority_store,
        portfolio_store=portfolio_store,
        bracket_port=bracket_port,
        snapshot_registry=registry,
        source=source,
        decision_journal=decision_journal,
        event_ledger=event_ledger,
        flow_observation_store=flow_observation_store,
        observation_snapshot_store=observation_snapshot_store,
        scan_disposition_store=scan_disposition_store,
        risk_decision_store=risk_decision_store,
        watch_disposition_store=watch_disposition_store,
        capture_manifest=capture_manifest,
        exit_review_store=exit_review_store,
        counterfactual_outcome_store=counterfactual_outcome_store,
        graduation_proposal_store=graduation_proposal_store,
        telegram_desk=telegram_desk if telegram_desk.configured else None,
        gex_observation_store=gex_observation_store,
        passive_measurement_store=passive_measurement_store,
        candle_history_store=candle_history_store,
        source_availability_store=source_availability_store,
        liquidation_estimate_store=liquidation_estimate_store,
        source_catalog=source_catalog,
    )


__all__ = ["AssembledRuntime", "build_runtime", "config_bracket_version"]
