"""Manage execution tick — the 08 hard-fact judgment lane wired to concrete ports (slice 42h).

One tick re-evaluates every open protected position through the pure 08 judgment spine and
executes the single resulting directive (mirrors ``ExitExecutionPipeline``; assembly only —
this module invents no fill economics of its own):

    read_open_protective_positions   (10 effect store — current open qty + entry leverage + bracket)
      -> assemble ManageFrame        (mark from the coherent snapshot, closed candles, the STOP
         (frame identity)              leg stop, the isolated projected-liquidation guard, the 04
                                       scenario invalidation/tp1/expiry — 소스 없으면 None=abstain)
      -> run_manage_tick             (08 pure: classify -> resolve -> lifecycle -> directive)
      -> execute the plan (F2 reduce-first — protection is never dropped before its replacement):
           * FULL_EXIT/EXIT_ONLY -> market REDUCE close FIRST, then best-effort cancel the now-
             orphaned legs (excluded by the exit lane's live-position join regardless).
           * PARTIAL_EXIT (TP1)  -> market REDUCE the partial FIRST (old bracket keeps protecting
             the residual via F1), then re-arm the residual STOP, then cancel the old legs.
           * REARM/PROTECT_OR_EXIT -> if an active STOP already sits at the target it is valid
             protection (F6 no_change, no churn); else arm a fresh STOP then cancel the old.
           * HOLD / deferred ADD / soft-abstain -> journal only.

Safety invariants (non-negotiable):
  * No real orders / no signing. Every reduce fill is a deterministic public-book aggressive-fill
    simulation against a public unauthenticated GET depth snapshot; nothing here can place a real
    order.
  * Risk-REDUCING lane (구조확정2): a reduce/re-arm never asks 06 and the kill gate never blocks it
    (the effect store gates only ENTRY/ADD for the claim->fill kill TOCTOU). The protective STOP
    level is OWNED upstream (04 invalidation / 06 buffer); this lane reads it, never widens it.
  * Protection continuity (F1+F2): a closePosition protective fill closes the CURRENT open (exit
    lane, F1), so the OLD bracket protects the residual until a replacement is armed. The reduce
    always commits BEFORE any protective leg is canceled, and for a partial the residual STOP is
    armed BEFORE the old legs are canceled — so at every commit boundary the open position is
    protected by at least one live leg. A crash that leaves surviving old legs is safe (they are
    valid residual protection); a full close leaves orphan NEW legs that the exit lane's live-
    position join excludes and the reduce path's fail-closed guard never re-fires.
  * Double-close race (설계 패스 판정 2): manage and exit share the reducer serialization; a
    bracket-triggered close settles first and the closed position is excluded by
    ``read_open_protective_positions``; the claim-time residual bound (effect_store
    ``_reduce_residual_denial``) plus the fill-time full-equality guard deny any stale reduce.
  * Crash idempotency (F2): client_order_id / event_id are deterministic in the decision
    idempotency key; a committed reduce is reused (never re-simulated), a re-armed STOP is skipped
    if already durable, and a re-run's supersede excludes the just-armed leg and only touches
    still-active legs — so re-running any tick converges with no double effect and no gap.

Deferred / out of scope (42i notes):
  * TP1 double mechanism (F8): the ENTRY lane arms a full-close TP bracket at the same target the
    08 partial exits at. Whichever the market triggers first wins (different economics: the entry
    TP full-closes the runner at the target, the manage partial banks a fraction and runs the
    rest). This slice cancels the old TP AFTER the partial so a re-armed runner has no TP (it runs
    on the STOP only); reconciling the entry-TP ownership + a runner-TP re-arm is 42i.
  * Thin-book partial (F3, X7): a reduce that only partially fills reports ``partial`` and keeps
    the old bracket (valid residual protection); repeating the remainder is X7 (deferred).
  * Exit-demand kill (F4, now LIVE): the durable authority carries only ``kill_entries`` (an entry
    gate), so the exit demand is derived by ``AuthorityKillExitSource`` from the kill REASON — never
    proxied from ``kill_entries`` (a freq-kill would flatten every position). Current policy (SSOT =
    ``infra/kill.DEFAULT_EXIT_FLATTEN_PREFIXES``): ``manual:`` and ``daily_loss:`` FLATTEN, while
    ``drawdown:`` is observed-only until its release path is wired (a flatten gate with no release is
    a deadlock — the 2026-07-26 promotion of that axis was withdrawn on 2026-07-27). Every non-manual
    episode records a cost-honest valuation for the 09 outcome join, written AFTER the tick's
    directive executes so no measurement sits in front of an exit.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Callable, Mapping, NamedTuple, Optional, Protocol, Sequence, Tuple

from auto_trade.app.entry_service import EdgeCalibrationPort, RiskDecisionSink, _campaign_cost_arguments
from auto_trade.app.types import PhaseStopwatch
from auto_trade.app.execution_capture import ExecutionCapture
from auto_trade.app.ports import PortfolioSnapshotPort, ReconcileReport
from auto_trade.app.opportunity_gate import ManagementAllocationRequest, ManagementExposureBatch, ManagementTargetRequest
from auto_trade.execution.approval import ApprovalConflict, ApprovalContext
from auto_trade.execution.lifecycle import ExecutionEvent, ExecutionStatus
from auto_trade.execution.models import (
    CampaignDispatchRef,
    ManagementApproval,
    OrderAction,
    OrderKind,
    PositionRef,
    build_add_approved_order,
    build_protective_order,
    build_reduce_order,
)
from auto_trade.execution.protection import (
    PROTECTION_QUANTITY_TOLERANCE,
    ProtectionExpectationV1,
    plan_protection_topology,
    protection_ack_event,
    protection_child_id,
)
from auto_trade.execution.shadow import ShadowBook, ShadowLevel, simulate_aggressive_fill
from auto_trade.app.types import DEFAULT_MANAGE_INTERVAL_SECONDS
from auto_trade.storage.decision_journal import (
    DecisionContextConflict,
    DecisionJournalConflict,
    SqliteDecisionJournal,
)
from auto_trade.storage.effect_store import (
    PENDING_EXIT_CLAIMED_UNFILLED,
    ReservationCapExceeded,
    PENDING_EXIT_NONE,
    PENDING_EXIT_PREPARED,
    EffectState,
    OpenProtectedPosition,
    PendingExitEffect,
    PositionMarker,
    SqliteEffectStore,
    position_identity,
    cash_path_digest,
)
from auto_trade.storage.kill import (
    DEFAULT_EXIT_FLATTEN_PREFIXES,
    DEFAULT_EXIT_OBSERVE_PREFIXES,
    FORBIDDEN_EXIT_KILL_PREFIXES,
    AuthorityVersionSnapshot,
    reason_demands_flatten,
)
from auto_trade.storage.ownership import OwnerLease
from auto_trade.storage.scenario_store import SqliteScenarioStore
from auto_trade.storage.trade_campaign_ledger import CampaignManagementJournal, CampaignParentPlan
from auto_trade.research.learn.events import build_event
from auto_trade.research.learn.ledger import EventConflict, SqliteEventLedger
from auto_trade.research.learn.capture_completeness import (
    CaptureCoordinator,
    CaptureExpectation,
    CapturePlane,
    SqliteCaptureCompletenessManifest,
)
from auto_trade.research.learn.risk_decisions import (
    RiskDecisionRecord,
    RiskLane,
    RiskVerdict,
)
from auto_trade.structure.book import build_level_book
from auto_trade.structure.config import LevelConfig
from auto_trade.structure.models import LevelBook
from auto_trade.entry.invalidation import (
    closed_boundary_invalidation_decisive,
    closed_boundary_invalidation_evaluator,
    closed_boundary_invalidation_held,
)
from auto_trade.entry.lifecycle import (
    EntryEvent,
    EntryEventType,
    LegState,
    reduce_leg,
)
from auto_trade.position.adds import (
    PYRAMID_LEG_PREFIX,
    AddConfig,
    PlannedAddLeg,
    pyramid_permission,
)
from auto_trade.position.kill_counterfactual import (
    DISPOSITION_FLATTENED,
    DISPOSITION_OBSERVED,
    KillFlattenEstimate,
    estimate_kill_flatten,
)
from auto_trade.position.conviction import (
    ConvictionGroup,
    GroupEvidence,
    synthesize_conviction,
    thesis_group_weights,
)
from auto_trade.position.barrier_facts import ProfitBarrierConfig
from auto_trade.position.charter import (
    effective_add_unit_budget,
    PositionManagementCharter,
    load_charter,
    signal_window_seconds,
)
from auto_trade.position.disqualifiers import DisqualifierConfig
from auto_trade.position.evidence import (
    MANAGE_CANDLE_WINDOW_BARS,
    ManageEvidenceConfig,
    build_group_evidence,
)
from auto_trade.position.flow_facts import AdverseFlowConfig, FlowReads, ReversalConfig
from auto_trade.position.evaluations import evaluation_input_digest, replay_payload_json
from auto_trade.position.intent import (
    CancelRestingDirective,
    FlattenDirective,
    ManageIntent,
    ReduceDirective,
    SupersedeScope,
    TightenDirective,
    build_flatten_directive,
    build_reduce_directive,
)
from auto_trade.position.journal import (
    build_decision_context_snapshot,
    build_decision_record,
    decision_context_semantic_digest,
    decision_record_digest,
)
from auto_trade.position.lifecycle import LifecyclePendingFacts, LifecycleState, propose_campaign_actions
from auto_trade.position.models import (
    ManageAction, ManageMode, Situation, Priority, campaign_rebalance_bracket_digest,
)

if TYPE_CHECKING:  # annotation-only names (ruff F821 sweep 2026-09-05) — never imported at runtime
    from auto_trade.position.conviction import Conviction
    from auto_trade.position.journal import DecisionContextSnapshotV1, ManageDecisionRecord
    from auto_trade.position.models import ManageDecision
from auto_trade.position.payoff import PayoffConfig
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.position.secondary import SECONDARY_LEG_PREFIX, FreshScenarioRead
from auto_trade.research.learn.scan_disposition import SqliteScanDispositionStore
from auto_trade.position.outlook import PositionOutlook
from auto_trade.position.signal_flow import (
    SignalFlowCensus,
    SignalFlowExcess,
    flow_excess,
    signal_arrivals,
)
from auto_trade.position.playbook import (
    ManagementPlaybook,
    is_playbook_decision,
    overlay_playbook,
)
from auto_trade.position.service import (
    REASON_EXIT_ALREADY_IN_FLIGHT,
    ManageTickPlan,
    more_protective_stop,
    run_manage_tick,
)
from auto_trade.position.signal_exit import SignalExitConfig
from auto_trade.position.soft_facts import SoftFactConfig
from auto_trade.risk.management import (
    build_open_position_context,
    evaluate_management_intent,
)
from auto_trade.setup.edge import CellKey, EdgeEstimate
from auto_trade.setup.feasibility import ExecutionFeasibility
from auto_trade.risk.economic_geometry import solve_economic_geometry
from auto_trade.setup.feasibility_builder import build_execution_feasibility
from auto_trade.setup.geometry_primitives.structural_target import (
    add_rung_reward_fraction,
)
from auto_trade.setup.models import LegRole, ScenarioCandidate, ThesisKind
from auto_trade.market_data.capture import FUNDING_FIELD, MARK_FIELD
from auto_trade.market_data.latest_context import LatestMarketContextHolder
from auto_trade.market_data.live_frame import (
    base_frame_id,
    is_live_frame,
    mark_basis_for_frame,
    overlay_live_quote,
)
from auto_trade.market_data.indicators import TREND_ATR_PERIOD, warmed_wilder_atr
from auto_trade.market_data.market_context import MarketContext
from auto_trade.market_data.market_view import (
    STRUCTURE_EMA_FAST,
    STRUCTURE_EMA_SLOW,
    held_structure_direction,
)
from auto_trade.market_data.risk_score import RiskScoreConfig, synthesize_risk_score
from auto_trade.market_data.models import (
    FundingScheduleFact,
    MarketRegime,
    OrderBookSnapshot,
    SymbolSnapshot,
    Timeframe,
    timeframe_seconds,
)
from auto_trade.market_data.sources.binance_rest import CROWD_TOP_DIVERGENCE_Z_FIELD
from auto_trade.market_data.sources.binance_streams import (
    QUOTE_MID_BASIS,
    SNAPSHOT_MARK_BASIS,
)
from auto_trade.market_data.quality import FieldQuality, FreshnessPolicy
from auto_trade.risk.hazard_sizing_policy import hazard_size_multiplier
from auto_trade.risk.liquidation import (
    isolated_stop_leverage_cap,
    projected_liquidation_price,
)
from auto_trade.risk.models import (
    CampaignRiskCapacity, OpenPositionContext, PortfolioRiskSnapshot, RiskDecision, RiskLimits, VenueBracket,
    ParentExposureDemand, ExposureDemandValidity,
)
from auto_trade.risk.joint_allocation import AllocationBinding
from auto_trade.risk.sizing import (
    SizingTrace,
    active_symbol_exposure,
    available_margin_at_fill,
)
from auto_trade.risk.units import fill_risk_drift, risk_geometry
from auto_trade.strategies.models import Side

logger = logging.getLogger(__name__)

_EFFECT_OUTBOX_KEY = "effect-outbox"


_MANAGE_FILL_MODEL = "manage-reduce-fill"
_MANAGE_PROTECT_MODEL = "manage-protect-new"
_QTY_TOLERANCE = 1e-12
# 08 ADD-lane (42i-g) durable model versions — distinct id axes from the reduce/protect scheme so
# an ADD fill / its protective stop never collide in event-id space with a management reduce.
_MANAGE_ADD_FILL_MODEL = "manage-add-fill"
_MANAGE_ADD_PROTECT_MODEL = "manage-add-protect"
_FILL_COMPLETE_TOLERANCE = 1e-9
#: 증거금 비교의 부동소수 여유(quote) - ``app/entry_execution`` 과 같은 규약.
_MARGIN_TOLERANCE = 1e-9

# F7 (SL-1) no-effect stop telemetry — the 09 event type + the bound on its in-process dedup memo.
# The memo holds ONE entry per position (the last emitted ``(decision_id, reason)``), so its natural
# size is the open-position count; the cap is a memory backstop for a long-lived process that has
# cycled through many positions. Dropping the memo can only re-emit an event that is idempotent by
# content (same event_id), never lose one.
_MANAGE_STOP_NO_EFFECT_EVENT = "manage.stop_no_effect"
_NO_EFFECT_MEMO_CAP = 512

# P2-KX kill-exit evidence memo bound (one entry per (position, kill episode) this process wrote).
# Same backstop discipline as the no-effect memo above: dropping it can only cost a redundant public
# depth read, never a lost or duplicated record (the ledger's source_sequence uniqueness is the real
# dedup authority).
_KILL_ESTIMATE_MEMO_LIMIT = 512

# LSR positioning field name (mirrors manage/evidence.py::_LSR_FIELD; both drift-locked against the
# producer SSOT ``binance_rest.CORE_FIELD_NAMES`` by a unit test). ``funding_rate`` and the crowd
# divergence-z name are imported as public constants above; LSR has no exported per-name constant.
_LSR_FIELD = "long_short_ratio"

# The scenario ADD-role leg's LegRuntime states that leave a rung RE-AVAILABLE (batch-2 allow-list):
# the pre-order states PLUS a CANCELLED leg (the clean-cancel re-open — a fully-unfilled CANCELLED
# rung is re-usable; a partial-then-cancelled 08 rung is caught by the DURABLE ``filled_add_rung_ids``
# check, not here). Every OTHER LegRuntime state (in-flight INTENT_EMITTED..CANCEL_PENDING, or a
# genuine 05-lane terminal FILLED/PARTIALLY_FILLED/REJECTED/EXPIRED/INVALIDATED) blocks a fresh 08 ADD.
# The ladder producer IS now wired (pullback/continuation weapons emit a ``LegRole.ADD`` scenario rung
# — geometry_primitives/ladder.py), but that rung is consumed by the 08 MANAGE lane, not armed by the
# 05 ENTRY watcher (``app/watch.py`` excludes ``LegRole.ADD``); so THIS in-flight guard — which keys on
# a 05-lane LEG2 ENTRY order for the add-leg — stays DORMANT (no 05-lane ``LegRole.ADD`` ENTRY producer
# emits a LEG2), kept for that future wiring (L4 lock). The 08 rung-consumption SSOT is the DURABLE
# effect store, which a filled 08 ADD stamps even though it never touches LegRuntime.
_ADD_LEG_REOPEN_STATES = frozenset(
    {
        LegState.WAITING,
        LegState.APPROACHING,
        LegState.ARMED,
        LegState.CANCELLED,
    }
)


def _favorable_r(
    side: Side,
    price: float,
    average_entry_price: float,
    initial_risk_cash: Optional[float],
    initial_quantity: Optional[float],
) -> Optional[float]:
    """Favorable excursion as a price-based R-multiple (42i-a, standard Turtle R unit):

        stop_distance = initial_risk_cash / initial_quantity   (per-unit risk at entry)
        favorable_r   = sign · (price − avg_entry) / stop_distance

    ``sign`` is +1 for a LONG, −1 for a SHORT, so a favorable move is positive for both sides.
    The denominator is the ORIGINAL entry's per-unit risk (immutable), so R is QUANTITY-INDEPENDENT
    — a partial reduce (which drops open quantity but not ``avg_entry``) leaves R unchanged, and an
    ADD moves ``avg_entry`` (a meaningful blended-basis change) without doubling R.

    42i-f DENOMINATOR LOCK (lead judgment 1, no longer deferred): the manage-side ``favorable_r``
    denominator stays the ORIGINAL entry per-unit risk EVEN AFTER AN ADD — it is NOT re-based to the
    post-ADD blended risk. This is the 08 payoff/lifecycle R unit (plan.md MF4 "initial_r_cash 분모
    고정"): re-basing on an ADD would silently reset a proven runner's R (a pyramid ADD, taken because
    the position is winning, would drop favorable_r toward ~0 and mis-fire the EXHAUSTION/BE/proof
    facts that key on it). The blended-basis change is already captured by ``avg_entry`` moving; the
    risk unit is deliberately held constant so R measures excursion in the ORIGINAL trade's risk.

    This is a DIFFERENT unit from the learning-side blended net-R (effect_store.py:3006-3055), which
    on a risk-reducing close divides realized P&L by the SUM of every ENTRY+ADD leg's immutable
    ``initial_risk_cash`` (a blended, quantity-weighted attribution unit). The two are intentionally
    separate: 08 favorable_r shapes live payoff decisions in the entry R unit; 09 net-R attributes
    realized P&L across all funded legs. Neither is a bug in terms of the other.

    Returns ``None`` (conservative abstain) when the risk denominator is unavailable/non-positive.
    """
    if (
        initial_risk_cash is None
        or initial_risk_cash <= 0
        or initial_quantity is None
        or initial_quantity <= 0
    ):
        return None
    stop_distance = initial_risk_cash / initial_quantity
    if not math.isfinite(stop_distance) or stop_distance <= 0:
        return None
    sign = 1.0 if side is Side.LONG else -1.0
    value = sign * (price - average_entry_price) / stop_distance
    if not math.isfinite(value):
        return None
    return value


def _group_value(
    evidence: Mapping[ConvictionGroup, GroupEvidence], group: ConvictionGroup
) -> Optional[float]:
    """The finite thesis-support scalar of one soft group, or ``None`` (missing/corrupt/absent).

    Reads the SAME ``build_group_evidence`` mapping the conviction synthesizer consumes, so the
    42i-d soft classifier's momentum/structure inputs are never a second, drifting computation of
    the group evidence (dualization guard §3-J).
    """
    observed = evidence.get(group)
    if observed is None or observed.value is None or not math.isfinite(observed.value):
        return None
    return float(observed.value)


def _regime_from_stored(value: Optional[str]) -> Optional[MarketRegime]:
    """Map the durable birth-regime string (entry ``CellKey.regime``) back to a ``MarketRegime``.

    The entry lane stamps ``snapshot.market_conditions.primary_regime.value`` — the SAME taxonomy
    the manage tick reads as ``current_regime`` — so a stored value round-trips through the enum.
    ``None`` for a legacy/absent stamp OR an unrecognized string, so REGIME_TRANSITION abstains
    (판정 불가) rather than firing on a fabricated regime.
    """
    if value is None:
        return None
    try:
        return MarketRegime(value)
    except ValueError:
        return None


class DepthSource(Protocol):
    """Public unauthenticated depth reads (BinancePublicRestSource) — the close-side fill book."""

    def depth(self, symbol: str, limit: int) -> OrderBookSnapshot: ...


class VenueBracketSource(Protocol):
    """Per-symbol venue maintenance bracket (ConfigVenueBracketPort) — the liquidation MMR."""

    def current(self, symbol: str, now: datetime) -> object: ...


class KillExitSource(Protocol):
    """Exit-demand kill axis: the account-wide durable kill reason -> per-position exit demand.

    Wired to :class:`AuthorityKillExitSource` (bootstrap). ``exit_required`` returns True ONLY for an
    operator-approved flatten reason (건의 2026-07-20 판정: ``manual:`` active by default), never a
    forbidden freq-kill / system-degradation reason (:data:`FORBIDDEN_EXIT_KILL_PREFIXES`, a
    code-hard veto). A concrete source MAY additionally expose ``observe_reason`` — the dormant
    would-flatten counterfactual seam the manage tick calls via ``getattr`` — so an exit-only fake
    (this minimal Protocol) stays a valid source."""

    def exit_required(self, symbol: str, now: datetime) -> bool: ...


class FlowReadsSource(Protocol):
    """Optional 42i-h flow-observation reader (FlowObservationReader) — the P2 detector input SSOT.

    Injected as ``None`` where no durable observation history exists (existing callers/tests), so the
    two P2 flow detectors stay dormant (``flow_reads=None`` -> both abstain, 현행 거동 불변). When wired
    it derives the rolling z/percentile/run reads from the self-collected history for ``(symbol,
    as_of)``; a read fault is swallowed to ``None`` (abstain) so protection is never interrupted."""

    def read(self, symbol: str, as_of: datetime) -> FlowReads: ...


class _KillAuthorityReader(Protocol):
    """The narrow read the exit-demand axis needs from the durable authority (AuthorityVersionStore)."""

    def read(self) -> AuthorityVersionSnapshot: ...


# 승인된 exit-axis 처분 (정책 SSOT = ``infra/kill.py``, 2026-07-27 이동):
#   * FLATTEN allowlist = :data:`~auto_trade.storage.kill.DEFAULT_EXIT_FLATTEN_PREFIXES`
#     = {``manual:``, ``daily_loss:``} — **해제 경로가 있는 축만** (KILL-2 규율).
#   * OBSERVE  set      = :data:`~auto_trade.storage.kill.DEFAULT_EXIT_OBSERVE_PREFIXES`
#     = {``drawdown:``} — 청산은 안 하되 would-flatten 반사실은 계속 기록(측정을 끄지 않는다).
#   * 금지 veto        = :data:`~auto_trade.storage.kill.FORBIDDEN_EXIT_KILL_PREFIXES` (code-hard).
#
# WHY THE SETS MOVED: "어느 사유가 청산하나"(여기)와 "그 사유가 어떻게 풀리나"(kill.py ``release_prefix``
# / ``OPERATOR_CLEARABLE_METRIC_PREFIXES`` / ``clear_manual``)가 서로 참조 없는 두 모듈에 나뉘어 있어서,
# 2026-07-26 승격 때 ``drawdown:`` 이 **해제 경로 없이** 청산 권한만 얻었다(영구 교착). 셋을 한 모듈에
# 두면 lock 테스트가 둘을 묶을 수 있고(tests/auto_trade/app/test_manage_kill_exit.py), 운영자 표면
# (notify/dashboard)도 문장을 하드코딩하는 대신 같은 정책에 물어볼 수 있다.
#
# 관찰 lane 은 forbidden veto 의 적용을 받지 않는다 — record-only 라 아무것도 집행하지 않으므로, 운영자가
# 원하면 금지 사유조차 반사실로 관찰할 수 있다(veto 는 실제 청산 경로만 지킨다).


def _authority_available_anchor(
    snapshot: AuthorityVersionSnapshot,
) -> Optional[datetime]:
    """The durable instant this snapshot's kill knowledge became true (Slice-10 anchor, Slice-11 fix).

    A record/event whose payload carries kill-authority knowledge (reason / epoch / flatten disposition
    / would-flatten counterfactual) must not be replay-visible before that knowledge became durable.

    The anchor is the MAX over three durable stamps:

      * each ACTIVE axis's own ``tripped_at`` (an axis is active iff its reason string is non-empty;
        ``kill_entries`` is their OR) — the instant that axis's reason became true;
      * ``epoch_bumped_at`` — the instant ``kill_epoch`` last advanced.

    The epoch stamp is what makes epoch and clock derive from the SAME event. Taking only the active
    axes' stamps was unsound because the epoch OUTLIVES the axis that bumped it: a metric ``clear``
    nulls ``kill_tripped_at`` but deliberately KEEPS ``kill_epoch``, so ``manual t1 (E1) → metric t2
    (E2) → metric clear`` left the surviving manual stamp t1 paired with epoch E2 — a payload carrying
    E2 exposed over ``[t1, t2)``. ``epoch_bumped_at`` is never cleared (neither is the epoch it dates),
    so the max can no longer precede the epoch's own bump.

    The epoch stamp counts only while a kill is actually ACTIVE (``kill_entries``): a fully cleared
    authority carries no kill knowledge to anchor, and reading a stale bump time there would push
    innocent availabilities forward for nothing. Returns ``None`` when nothing durable applies (a legacy
    pre-Slice-9/11 row) — the caller falls back to the frame watermark (byte-identical to the prior lane).
    """
    candidates = []
    if snapshot.manual_reason and snapshot.manual_tripped_at is not None:
        candidates.append(snapshot.manual_tripped_at)
    if snapshot.kill_reason and snapshot.kill_tripped_at is not None:
        candidates.append(snapshot.kill_tripped_at)
    if snapshot.kill_entries and snapshot.epoch_bumped_at is not None:
        candidates.append(snapshot.epoch_bumped_at)
    return max(candidates) if candidates else None


class KillExitObservation(NamedTuple):
    """A DORMANT exit-eligible kill matched an observe prefix — a would-flatten counterfactual seed.

    ``reason`` is the active durable ``kill_reason``; ``kill_epoch`` scopes the dedup (one would-flatten
    per kill episode per position — a NEW episode advances the epoch and re-records). ``tripped_at`` is
    the Slice-10 availability anchor (max active-axis durable trip time from the SAME single authority
    read) so the would-flatten 09 event's ``available_at`` = ``max(watermark, tripped_at)`` — a dormant
    drawdown counterfactual observed on a STALE frame is never replay-visible before the kill tripped."""

    reason: str
    kill_epoch: int
    tripped_at: Optional[datetime] = None


class KillExitFlatten(NamedTuple):
    """A REAL flatten demand derived from ONE durable authority read (Slice-9 single-snapshot).

    The manage tick reads the authority exactly once per position (``flatten_decision``) and threads
    this structured result to BOTH the frame (``manual_origin`` -> the degraded co-fire carve-out) and
    the decision recorder (``kill_epoch`` + ``tripped_at`` -> the 09 event provenance). Reading once
    removes the TOCTOU between the flatten decision and a second ``flatten_epoch`` re-read (a clear /
    retrip in between would otherwise attribute a DIFFERENT epoch).

      * ``reason``       — the active durable reason that matched the flatten allowlist.
      * ``kill_epoch``   — the monotonic kill epoch (stable across crash-retries; the honest provenance
                           when the 09 event availability is backdated to a stale frame watermark).
      * ``manual_origin``— True when the flattening reason is on the operator MANUAL axis
                           (``manual_reason``); False for an operator-allowlisted METRIC-axis reason.
                           Only a manual-origin flatten out-ranks EXCHANGE_DEGRADED (priority carve-out).
      * ``tripped_at``   — the Slice-10 availability ANCHOR = the MAX durable trip time across the
                           snapshot's ACTIVE axes (manual + metric), NOT just the flattening axis, or
                           None (a legacy pre-Slice-9 row). The 09 event + the durable record
                           ``available_at`` = ``max(watermark, tripped_at)`` so neither the flatten NOR
                           the global ``kill_epoch`` it carries is replay-visible before the kill
                           actually tripped (no-lookahead). None falls back to the watermark.
    """

    reason: str
    kill_epoch: Optional[int]
    manual_origin: bool
    tripped_at: Optional[datetime]


class AuthorityKillExitSource:
    """Concrete exit-demand kill axis (42i-h + 건의 2026-07-20 판정): durable kill_reason -> 3 처분.

    Reads the account-wide durable kill authority and classifies the active kill's ``kill_reason``
    into three dispositions (건의 처분표):

      * FLATTEN — ``exit_required`` is True when the reason matches an operator-approved flatten
        PREFIX (``exit_reason_prefixes``, default ``{"manual:", "daily_loss:"}``) AND is not one of the
        code-hard forbidden prefixes (:data:`FORBIDDEN_EXIT_KILL_PREFIXES`). The forbidden veto is
        checked FIRST and always wins, so a forbidden prefix placed in the allowlist by mistake is
        silently IGNORED (건의 2026-07-19-01 불변식 "entry_rate/시스템열화 = 전량청산 절대 금지" — a
        runtime hard-거부, never overridable). A construction-time warning surfaces the
        misconfiguration without changing behavior (§3-J 침묵 금지).
      * OBSERVE — ``observe_reason`` returns the reason (a would-flatten counterfactual seed) when it
        matches an observe PREFIX (``observe_reason_prefixes``, default ``{"drawdown:"}``) AND does
        NOT actually flatten. This axis is record-only (the manage tick keeps ``kill_exit_required``
        False and appends a 09 event), so it is DELIBERATELY free of the forbidden veto — an operator
        may observe even a forbidden reason to validate the veto with counterfactual data (the veto
        guards only the real flatten path; observing never executes anything).
      * IGNORE — a reason in neither set is fully dormant.

    Dormant short-circuit: an EMPTY flatten allowlist makes ``exit_required`` return False with NO
    authority read; an EMPTY observe set makes ``observe_reason`` return None with NO read — each axis
    is byte-identical AND zero-cost vs a ``None`` source when its set is empty. The defaults ARE the
    approved policy (SSOT = ``infra/kill.py``); passing explicit sets overrides it (config seam).

    The kill is ACCOUNT-WIDE (one durable row), so ``symbol`` / ``now`` are accepted for the port
    signature but the same disposition applies to every open position on a matching kill.
    """

    def __init__(
        self,
        authority: _KillAuthorityReader,
        *,
        exit_reason_prefixes: frozenset[str] = DEFAULT_EXIT_FLATTEN_PREFIXES,
        observe_reason_prefixes: frozenset[str] = DEFAULT_EXIT_OBSERVE_PREFIXES,
    ) -> None:
        cleaned = frozenset(
            prefix.strip() for prefix in exit_reason_prefixes if prefix and prefix.strip()
        )
        forbidden_in_allowlist = {
            prefix
            for prefix in cleaned
            if any(
                prefix.startswith(veto) or veto.startswith(prefix)
                for veto in FORBIDDEN_EXIT_KILL_PREFIXES
            )
        }
        if forbidden_in_allowlist:
            # Ignored at eval (the forbidden veto wins), but surfaced so an operator sees the mistake.
            logger.warning(
                "kill-exit allowlist contains forbidden prefixes (ignored, never flatten): %s",
                sorted(forbidden_in_allowlist),
            )
        self._authority = authority
        self._allowlist = cleaned
        self._observe = frozenset(
            prefix.strip() for prefix in observe_reason_prefixes if prefix and prefix.strip()
        )
        # P2-KX provenance: the exact disposition policy this source applied, stamped on every
        # kill-exit counterfactual/estimate event (``build_event(policy_version=...)``). Self-describing
        # rather than an opaque digest so a 09 consumer reading an old row can see WHICH policy priced
        # it — any promotion OR demotion (e.g. ``drawdown:`` flatten -> observe, 2026-07-27) changes
        # this string, so evidence priced under different dispositions can never be silently pooled.
        self.policy_version = "kill_exit;flatten={};observe={}".format(
            "+".join(sorted(self._allowlist)) or "-",
            "+".join(sorted(self._observe)) or "-",
        )

    def _flatten_active(self, reason: str) -> bool:
        """True when ``reason`` would demand a real flatten (allowlist match, forbidden-vetoed off).

        Delegates to the policy SSOT (:func:`~auto_trade.storage.kill.reason_demands_flatten`) so this
        lane and the operator-facing surfaces (notify / dashboard) can never disagree about what a
        given kill reason does — ONE arithmetic, no second copy.
        """
        return reason_demands_flatten(reason, flatten_prefixes=self._allowlist)

    def _any_flatten(self, snapshot: AuthorityVersionSnapshot) -> bool:
        """Flatten if EITHER kill axis carries a reason in the flatten allowlist (#1 axis split).

        The manual axis (``manual_reason``) is the default flatten channel (``{"manual:"}``); the
        metric axis (``kill_reason``) is checked too so an operator-configured metric flatten prefix
        still works, always subject to the forbidden veto inside ``_flatten_active``.
        """
        return self._flatten_active(snapshot.manual_reason) or self._flatten_active(
            snapshot.kill_reason
        )

    def exit_required(self, symbol: str, now: datetime) -> bool:
        if not self._allowlist:
            return False  # dormant (empty allowlist) — no authority read, byte-identical to None source
        snapshot = self._authority.read()
        if not snapshot.kill_entries:
            return False  # no active kill -> no exit demand
        return self._any_flatten(snapshot)

    def observe_reason(self, symbol: str, now: datetime) -> Optional[KillExitObservation]:
        """The dormant would-flatten counterfactual for the active kill, or ``None`` (no observation).

        Returns a :class:`KillExitObservation` when an active kill's reason matches an observe prefix
        but does NOT actually flatten (``_flatten_active`` False) — i.e. the kill would have been a
        candidate to flatten but the operator kept it dormant, so it is worth recording "what a
        flatten would have looked like". A reason that DOES flatten returns None (the real exit is the
        record, not a counterfactual). An empty observe set short-circuits with NO authority read.
        """
        if not self._observe:
            return None  # dormant observe — no authority read
        snapshot = self._authority.read()
        if not snapshot.kill_entries:
            return None  # no active kill -> nothing to observe
        if self._any_flatten(snapshot):
            return None  # a real flatten (either axis) — the exit lane records it, not a counterfactual
        # Observe the METRIC axis (drawdown: by default); the manual axis is the flatten channel.
        reason = snapshot.kill_reason
        if any(reason.startswith(prefix) for prefix in self._observe):
            return KillExitObservation(
                reason=reason,
                kill_epoch=snapshot.kill_epoch,
                tripped_at=_authority_available_anchor(snapshot),
            )
        return None

    def flatten_epoch(self, symbol: str, now: datetime) -> Optional[int]:
        """The kill EPOCH of the active flatten episode, or ``None`` when no real flatten is demanded.

        The kill-exit decision is read at wall-clock ``now`` (>= the frame watermark), but the manage
        decision journal stamps the elected decision at the frame watermark for crash-retry idempotency.
        On an UNFRESH (stale) frame that would backdate the kill knowledge; this stable epoch (monotonic,
        reproducible across retries — never a wall-clock) is recorded on the 09 manage.decision event so
        a point-in-time reader aligns the flatten with the authority's real kill-trip episode instead of
        the backdated watermark (A — the honest provenance the would-flatten counterfactual already
        records via ``kill_epoch``). Returns None on the same empty-allowlist / no-kill / vetoed paths as
        ``exit_required`` (an epoch is provenance for a REAL flatten only).
        """
        if not self._allowlist:
            return None
        snapshot = self._authority.read()
        if not snapshot.kill_entries or not self._any_flatten(snapshot):
            return None
        return snapshot.kill_epoch

    def flatten_decision(self, symbol: str, now: datetime) -> Optional["KillExitFlatten"]:
        """The FULL flatten disposition from ONE authority read, or ``None`` (Slice-9 single-snapshot).

        Consolidates ``exit_required`` + ``flatten_epoch`` + the flatten reason's AXIS origin + that
        axis's durable trip time into a single structured read, so the manage tick reads the authority
        exactly once and threads the result to the frame (manual origin) and the decision recorder
        (epoch + tripped_at). The manual axis is the DEFAULT flatten channel, so it is checked FIRST;
        an operator-allowlisted METRIC-axis reason flattens second. Returns ``None`` on the same
        empty-allowlist / no-kill / vetoed paths as ``exit_required`` (a decision is a REAL flatten
        only). ``symbol`` / ``now`` are accepted for the port signature (the kill is account-wide).
        """
        if not self._allowlist:
            return None
        snapshot = self._authority.read()
        if not snapshot.kill_entries:
            return None
        # Manual axis FIRST (the operator flatten channel, allowlist default), then the metric axis.
        # Slice-10: ``tripped_at`` is the UNIFIED availability anchor (max active-axis trip), NOT just
        # the flattening axis's own trip — the payload carries the GLOBAL ``kill_epoch`` (bumped by the
        # latest trip of EITHER axis), so anchoring on a single axis's earlier trip would replay-expose
        # that epoch before it existed. ``manual_origin`` still reflects the flattening axis (the
        # degraded carve-out predicate); only the availability anchor widens to max-over-active.
        anchor = _authority_available_anchor(snapshot)
        if self._flatten_active(snapshot.manual_reason):
            return KillExitFlatten(
                reason=snapshot.manual_reason,
                kill_epoch=snapshot.kill_epoch,
                manual_origin=True,
                tripped_at=anchor,
            )
        if self._flatten_active(snapshot.kill_reason):
            return KillExitFlatten(
                reason=snapshot.kill_reason,
                kill_epoch=snapshot.kill_epoch,
                manual_origin=False,
                tripped_at=anchor,
            )
        return None


class ManageLeaseStore(Protocol):
    def acquire(
        self, aggregate_key: str, owner_id: str, now: datetime, ttl: timedelta
    ) -> OwnerLease: ...


class SnapshotSource(Protocol):
    def latest(self) -> Mapping[str, SymbolSnapshot]: ...

    # PIT-bounded view (결정시계 미래 프레임 차단) — S1b range-vol 축이 요구한다. 프로덕션 구현은
    # ``app/snapshot_registry.CoherentSnapshotRegistry.current``; 이 메서드가 없는 소스에서 축은
    # 조용히가 아니라 **debug 로그와 함께** 기권한다(_range_vol_pct).
    def current(
        self, watermark: datetime, *, max_age_seconds: Optional[float] = None
    ) -> Mapping[str, SymbolSnapshot]: ...


@dataclass(frozen=True)
class _Outcome:
    """Per-position tick outcome (aggregated into the report)."""

    flattened: bool = False
    reduced: bool = False
    rearmed: bool = False
    held: bool = False
    partial: bool = False
    added: bool = False


_HOLD = _Outcome(held=True)


def defers_ordinary_reduction(*, campaign_lane: bool, directive, priority) -> bool:
    """Whether an elected reduction is HANDED OFF to the campaign lane instead of executed now.

    Pure and module-level so the routing itself is testable: the caller adds the one fact this
    predicate must not assume — that the parent actually reaches the campaign lane (a legacy,
    uncampaigned parent never does, so a deferral there is a permanent skip, astra A5).
    Urgent/P1 protection and every non-reducing directive keep executing inline as before.
    """
    return (
        campaign_lane
        and isinstance(directive, (ReduceDirective, FlattenDirective))
        and priority > Priority.P1_HARD_INVALIDATION
    )


@dataclass(frozen=True)
class _PendingCampaignPlan:
    """Normal judgment retained while urgent/protective effects settle first."""

    position: OpenProtectedPosition
    plan: ManageTickPlan
    frame: ManageFrame
    base_mark: float
    snapshot: Optional[SymbolSnapshot] = None
    evidence_digest: Optional[str] = None
    deferred_reduction: bool = False
    #: Tri-state campaign-attribution verdict for this parent: ``True`` = probed and it owns NO
    #: campaign inventory layer (pre-ledger / legacy), ``False`` = probed and it does, ``None`` =
    #: NOT probed on this tick (no reduction was elected, or the plan was assembled by a caller
    #: that predates the probe). The batch below re-probes ONLY for ``None`` — a two-valued flag
    #: short-circuited in one direction only, so a campaigned parent was re-probed and a probe
    #: that flipped between the two reads in one tick could route a reduction into a lane that
    #: then skipped it (quant REFUTE F-9, 2026-09-13). One probe, one verdict, both directions.
    legacy_uncampaigned: Optional[bool] = None
    #: The probe RAISED rather than answered (astra A7d S2). The reduction still executes on the
    #: pre-campaign lane — the fail-direction below is unchanged — but "execute now" and
    #: "this parent IS legacy" are different claims and only the second may be written down.
    legacy_probe_failed: bool = False


@dataclass(frozen=True)
class ManageExecutionReport:
    """Structured result of one manage tick (all counts non-negative).

    ``rearmed`` counts every fresh protective re-arm — the standalone rearm lane AND the
    residual STOP re-armed after a partial (F9), so a partial reduce increments both ``reduced``
    and ``rearmed``. ``partial`` counts thin-book reduces that only partially filled (F3).
    ``added`` counts positions grown by a filled 08 ADD (42i-g); it is orthogonal to the
    protective counts — a Turtle tighten+add tick increments both ``rearmed`` and ``added``.
    """

    open_positions: int
    flattened: int
    reduced: int
    rearmed: int
    held: int
    partial: int
    added: int = 0
    position_errors: Tuple[Tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        for name in (
            "open_positions", "flattened", "reduced", "rearmed", "held", "partial", "added"
        ):
            if getattr(self, name) < 0:
                raise ValueError("manage tick counts must be non-negative")


@dataclass(frozen=True)
class InvalidationDecisivenessConfig:
    """S1 (2026-07-24) chop-shakeout gate parameters — injected, env-configured at composition.

    A closed-bar invalidation breach only fires STRUCTURAL_INVALIDATION when it clears an
    ATR-scaled noise band, so a marginal chop / end-of-trend false-break holds instead of
    full-exiting (and reverting). ``enabled=False`` (or injecting ``None``) is byte-identical to
    the pre-S1 behaviour. ``atr_mult_chop`` applies in RANGE/TRANSITION regimes (wider band for
    chop, where the shakeouts concentrate); ``atr_mult`` applies otherwise (TREND/UNKNOWN — a
    break against a live trend is more meaningful, so a tighter band). 0.25/0.5 mirror the
    entry-side ``invalidation_buffer_atr`` precedent (L3/C1/C2 weapons).
    """

    enabled: bool = True
    atr_mult: float = 0.25
    atr_mult_chop: float = 0.5
    atr_period: int = 14

    def __post_init__(self) -> None:
        for name in ("atr_mult", "atr_mult_chop"):
            value = getattr(self, name)
            if not math.isfinite(value) or value < 0.0:
                raise ValueError(f"{name} must be finite and non-negative")
        if not isinstance(self.atr_period, int) or self.atr_period < 2:
            raise ValueError("atr_period must be an integer of at least two")

    def mult_for_regime(self, regime: Optional[MarketRegime]) -> float:
        """The noise-band ATR multiplier for this live regime (chop = RANGE/TRANSITION)."""
        if regime in (MarketRegime.RANGE, MarketRegime.TRANSITION):
            return self.atr_mult_chop
        return self.atr_mult

    @classmethod
    def from_tuning(
        cls, tuning: Optional[Mapping[str, float]]
    ) -> "InvalidationDecisivenessConfig":
        """Build from the runtime ``numeric_tuning`` dials (defaults = the entry-side precedent).

        Only the two load-bearing ATR multipliers are dials (§7-6 no dial sprawl); ``enabled`` and
        ``atr_period`` stay fixed defaults.

        ROLLBACK CONTRACT (a protection-suppressing gate must have a real one):
          * SOFTEN toward pre-S1 (fire on ~every closed breach): set the two dials to their
            smallest allowed positive value — the band ``mult*ATR`` shrinks toward 0 so only a
            near-zero breach is suppressed. NOTE the config bounds are lower-EXCLUSIVE ``(0.0, 5.0)``
            so an *exact* ``0.0`` dial is REJECTED at ``RuntimeConfig`` load — never document 0.0.
          * HARD DISABLE (byte-identical pre-S1): construct with ``enabled=False`` (below the
            ``enabled`` gate skips the band entirely → ``invalidation_decisive`` stays ``None`` →
            the classifier fires on every closed breach), or inject ``None`` for the whole config.
            The bootstrap wiring can flip to either without touching this method.
        """
        if not tuning:
            return cls()
        base = cls()
        d = dict(tuning)
        return cls(
            atr_mult=float(d.get("manage.invalidation_decisive_atr_mult", base.atr_mult)),
            atr_mult_chop=float(
                d.get("manage.invalidation_decisive_atr_mult_chop", base.atr_mult_chop)
            ),
        )


@dataclass
class _AddEvaluationCapture:
    """Out-parameter carrying ONE ADD evaluation's evidence back to its caller (P2-D0-b).

    ``_evaluate_add`` owns the inputs (so it owns the sizing trace and the consumed book's receive
    clock) while ``_execute_add`` owns WHEN an approved verdict may be written (after the effect is
    durable — codex S1). An explicit per-evaluation object passes the two across that boundary without
    changing ``_evaluate_add``'s return contract and without any pipeline-level state two evaluations
    could share.
    """

    sizing: SizingTrace = field(default_factory=SizingTrace)
    book_received_at: Optional[datetime] = None
    decision_at: Optional[datetime] = None
    campaign_capacity: Optional[CampaignRiskCapacity] = None


@dataclass(frozen=True)
class _AddRiskInputs:
    """One observed ADD input set, shared by batch pricing and the final 06 pass."""

    context: OpenPositionContext
    edge: EdgeEstimate
    feasibility: ExecutionFeasibility
    portfolio: PortfolioRiskSnapshot
    bracket: VenueBracket
    campaign_capacity: Optional[CampaignRiskCapacity]
    campaign_root: Optional[str]
    candidate: Optional[ScenarioCandidate]
    size_multiplier: float
    now: datetime


class AddAdmissionPort(Protocol):
    """Existing joint gate publishes an intent/parent target and returns ITS binding.

    None withholds the increase. The callback owns joint solving and durable
    target publication; the app never derives a binding from a global latest.
    """

    def __call__(self, *, intent: ManageIntent, position: OpenPositionContext,
                 candidate: ScenarioCandidate, edge: EdgeEstimate,
                 feasibility: ExecutionFeasibility, portfolio: PortfolioRiskSnapshot,
                 bracket: VenueBracket, limits: RiskLimits,
                 campaign_capacity: Optional[CampaignRiskCapacity],
                 now: datetime) -> Optional[AllocationBinding]: ...


class CampaignAllocationPort(Protocol):
    def __call__(self, requests: Sequence[ManagementAllocationRequest],
                 portfolio: PortfolioRiskSnapshot, *, now: datetime,
                 target_requests: Sequence[ManagementTargetRequest] = ()) -> ManagementExposureBatch: ...



def _topology_matches(
    current: Tuple[ProtectionExpectationV1, ...],
    expected: Tuple[ProtectionExpectationV1, ...],
) -> bool:
    """Decision-time vs arm-time protection topology equality, quantity-tolerant.

    Identity (parent/protective ids, order, count) is compared EXACTLY — an id/parent-set change is
    the real "topology changed after decision" hazard the guard exists for. Quantities compare within
    ``PROTECTION_QUANTITY_TOLERANCE`` (1e-9): the expectation's residual comes from plan arithmetic
    (``open - allowed``) while the arm-time residual is the store's post-fill open, whose fill is a
    per-level accumulation the shadow book treats as complete at ``unfilled <= 1e-9`` — a bit-exact
    ``!=`` re-fails the capped-partial retry on a 1-ulp fill residue, which is exactly the
    non-convergence the pure-lane cap was fixed to end (2렌즈 REFUTE S2, 2026-09-02).
    """
    if len(current) != len(expected):
        return False
    for lhs, rhs in zip(current, expected):
        if (
            lhs.parent_client_order_id != rhs.parent_client_order_id
            or lhs.protective_client_order_id != rhs.protective_client_order_id
        ):
            return False
        if abs(lhs.protected_quantity - rhs.protected_quantity) > PROTECTION_QUANTITY_TOLERANCE:
            return False
    return True


def _partial_budget_exhausted(position) -> bool:
    """Is the durable runner floor already reached, i.e. can a CAPPED partial still reduce anything?

    The SAME arithmetic ``ManageExecutionPipeline._cap_partial_reduce`` uses for its ``exhausted``
    return, named once so the manage lattice's release seam and the executor cannot drift apart.

    Deliberately STRONGER than ``tp1_residual_floor is not None`` (= the episode is merely OPEN,
    which is what ``manage/barrier_facts.py`` self-latches on): a first partial that UNDER-FILLED its
    approval leaves the floor pinned while real reduction budget remains, and that situation must
    keep re-firing to finish the reduction
    (``test_partial_refire_never_over_closes_past_the_target``). Releasing on merely-open cancels
    that legitimate re-fire.
    """
    floor = position.tp1_residual_floor
    if floor is None:
        return False
    return (position.open_quantity - floor) <= _QTY_TOLERANCE


class ManageExecutionPipeline:
    """Concrete manage tick — assembles the 08 judgment lane from injected parts."""

    def __init__(
        self,
        *,
        effect_store: SqliteEffectStore,
        scenario_store: SqliteScenarioStore,
        snapshot_source: SnapshotSource,
        book_source: DepthSource,
        bracket_source: VenueBracketSource,
        lease_store: ManageLeaseStore,
        lease_owner_id: str,
        limits: RiskLimits,
        payoff_config: PayoffConfig,
        taker_fee_rate: float,
        latency_adverse_move_bps: float,
        mark_freshness_policy: Optional[FreshnessPolicy] = None,
        kill_exit_source: Optional[KillExitSource] = None,
        flow_reads_source: Optional[FlowReadsSource] = None,
        calibration_store: Optional[EdgeCalibrationPort] = None,
        portfolio_port: Optional[PortfolioSnapshotPort] = None,
        # P2-D0-b: the durable 06 verdict plane for THIS lane's ADD evaluations (allowed / deny /
        # no_inputs). Optional so existing constructions stay byte-identical — None = the ADD verdicts
        # remain logger-only, exactly as before.
        risk_decision_store: Optional[RiskDecisionSink] = None,
        # S07 (R4 §2-c): reader for the latest published joint allocation — the seam this lane
        # binds an ADD to. INJECTED, never a module global: a replay run must not read the
        # allocation another run published (S07 검수, Codex ② / safety F8). ``None`` = no
        # allocation context, and the ADD then carries no allocation ceiling (byte-identical).
        allocation_binding_reader=None,
        decision_journal: Optional[SqliteDecisionJournal] = None,
        event_ledger: Optional[SqliteEventLedger] = None,
        level_config: Optional[LevelConfig] = None,
        evidence_config: Optional[ManageEvidenceConfig] = None,
        soft_config: Optional[SoftFactConfig] = None,
        disqualifier_config: Optional[DisqualifierConfig] = None,
        add_config: Optional[AddConfig] = None,
        reversal_config: Optional[ReversalConfig] = None,
        adverse_flow_config: Optional[AdverseFlowConfig] = None,
        # C6 (2026-07-26) 관리층 튜닝 표면: 이 둘은 주입 seam 자체가 없어서 ``run_manage_tick`` 이
        # 매 tick 자기 기본 인스턴스를 만들어 썼다(signal-exit 라쳇) / 모듈 상수였다(profit barrier).
        # None = consumer 기본값(byte-identical); composition root 가 다이얼로 만든 인스턴스를 넣는다.
        signal_exit_config: Optional[SignalExitConfig] = None,
        profit_barrier_config: Optional[ProfitBarrierConfig] = None,
        # S1 (2026-07-24) chop-shakeout 결정성 게이트. None = 게이트 휴면 → STRUCTURAL_INVALIDATION 은
        # 닫힌봉 이탈이면 즉시 발화(pre-S1 byte-identical). composition 이 env 로 활성 config 를 주입한다.
        invalidation_decisiveness_config: Optional[InvalidationDecisivenessConfig] = None,
        candle_timeframe: Timeframe = Timeframe.M3,
        reversal_htf_timeframe: Timeframe = Timeframe.H1,
        # S8: the λ̂ plane (scan_dispositions) for the flow-excess judgment. None = the excess reads
        # None everywhere = every S8 consumer keeps its pre-S8 shape (계측만 있는 조립도 무결).
        scan_disposition_store: Optional[SqliteScanDispositionStore] = None,
        signal_baseline_window_hours: float = 24.0,
        protection_expiry: timedelta = timedelta(minutes=5),
        lease_ttl: timedelta = timedelta(seconds=60),
        feasibility_ttl: timedelta = timedelta(seconds=30),
        depth_limit: int = 100,
        market_context_holder: Optional[LatestMarketContextHolder] = None,
        risk_score_config: Optional[RiskScoreConfig] = None,
        macro_context_max_age_seconds: float = 600.0,
        # P2-M6 ①: the symbol -> correlation-cluster map the SAME/OPPOSITE/CORRELATED resolver
        # needs. Injected from the composition root's ONE cluster SSOT (``app/bootstrap.py``
        # ``_correlation_clusters``, the same map the portfolio snapshot store gets), never a second
        # derivation. Empty default = no cross-symbol relation is evaluable, which only ever makes
        # the resolver ABSTAIN (CORRELATED is never fabricated from an unmapped symbol).
        correlation_clusters: Optional[Mapping[str, str]] = None,
        # 관리 알림 (2026-07-22). Optional so every existing construction — tests, keyless deploys —
        # stays byte-identical: None means the manage lane simply never announces.
        notifier: Optional[object] = None,
        # Replay Lab bundle seam (11_replay R1-6): the strategy's DECLARATIVE management manual. When
        # injected, its reached steps overlay this tick's plan right after the 08 pure tick produced
        # it (see ``run_once``). ``None`` — the live path and every existing construction — means the
        # overlay is never called at all, so composition and behaviour are byte-identical.
        playbook: Optional[ManagementPlaybook] = None,
        # Replay Lab 채점 seam (11_replay A4-b): 이 레인이 어떤 관리 권한으로 판정하는가.
        # ``LATTICE``(기본 · 라이브 유일값)면 이 인자가 없던 때와 조립·거동이 바이트 동일하다.
        # ``PLAYBOOK_ONLY`` 은 리플레이 하네스 전용이며 ``app/bootstrap.build_runtime`` 이 라이브
        # transport 조립에서 구조적으로 거부한다.
        manage_mode: ManageMode = ManageMode.LATTICE,
        # P2-D0/DC1: immutable runtime configuration identity for decision context capture.
        # Optional keeps direct fixtures compatible; production bootstrap always injects it.
        runtime_config_digest: Optional[str] = None,
        semantic_replay_code_digest: Optional[str] = None,
        capture_manifest: Optional[SqliteCaptureCompletenessManifest] = None,
        cash_sample_interval_seconds: float = DEFAULT_MANAGE_INTERVAL_SECONDS,
        cash_observation_clock=None,
        knowledge_clock: Optional[Callable[[], datetime]] = None,
        add_admission: Optional[AddAdmissionPort] = None,
        campaign_allocator: Optional[CampaignAllocationPort] = None,
        campaign_journal: Optional[CampaignManagementJournal] = None,
        campaign_source_recovery: Optional[Callable[[], object]] = None,
    ) -> None:
        if (campaign_allocator is None) != (campaign_journal is None):
            raise ValueError("campaign allocator and journal must be assembled together")
        self._campaign_allocator = campaign_allocator
        self._campaign_journal = campaign_journal
        self._campaign_source_recovery = campaign_source_recovery
        self._campaign_flat_cursor = None
        self._campaign_flat_key = None
        # Legacy (pre-ledger) parents already reported as skipped by the campaign batch — one
        # WARNING per position, never one per tick.
        self._legacy_uncampaigned_logged: set[str] = set()
        self._knowledge_clock = knowledge_clock or (lambda: datetime.now(timezone.utc))
        self._add_admission = add_admission
        if (isinstance(cash_sample_interval_seconds, bool)
                or not math.isfinite(cash_sample_interval_seconds) or cash_sample_interval_seconds <= 0):
            raise ValueError("cash sample interval must be finite and positive")
        self._cash_sample_interval_seconds = cash_sample_interval_seconds
        self._cash_observation_clock = cash_observation_clock
        self._cash_capture_coordinator = (
            None if capture_manifest is None
            else CaptureCoordinator(capture_manifest, worker="manage-cash-path")
        )
        self._notifier = notifier
        self._playbook = playbook
        if not isinstance(manage_mode, ManageMode):
            raise ValueError("manage_mode must be a ManageMode")
        self._manage_mode = manage_mode
        self._runtime_config_digest = (
            runtime_config_digest.strip()
            if isinstance(runtime_config_digest, str) and runtime_config_digest.strip()
            else None
        )
        self._semantic_replay_code_digest = (
            semantic_replay_code_digest.strip()
            if isinstance(semantic_replay_code_digest, str)
            and semantic_replay_code_digest.strip()
            else None
        )
        self._decision_capture_coordinator = (
            None
            if capture_manifest is None
            or decision_journal is None
            or not hasattr(decision_journal, "capture_source_store")
            else CaptureCoordinator(
                capture_manifest,
                worker="manage-decision",
            )
        )
        self._execution_capture = ExecutionCapture(
            capture_manifest,
            source_path=(effect_store.capture_source_path if capture_manifest is not None else ""),
            source_store=(effect_store.capture_source_store if capture_manifest is not None else ""),
            worker="manage-execution",
            filled_quantity_reader=lambda client_order_id: effect_store.read_projection(
                client_order_id
            ).cumulative_filled_quantity,
            fill_event_exists_reader=effect_store.has_shadow_fill_event,
        )
        if not lease_owner_id.strip():
            raise ValueError("lease_owner_id must be non-empty")
        if not math.isfinite(taker_fee_rate) or not 0 <= taker_fee_rate < 1:
            raise ValueError("taker_fee_rate must be in [0, 1)")
        if not math.isfinite(latency_adverse_move_bps) or latency_adverse_move_bps < 0:
            raise ValueError("latency_adverse_move_bps must be finite and non-negative")
        if depth_limit < 1:
            raise ValueError("depth_limit must be positive")
        for name, value in (
            ("protection_expiry", protection_expiry),
            ("lease_ttl", lease_ttl),
        ):
            if value.total_seconds() <= 0:
                raise ValueError(f"{name} must be positive")
        self._effect_store = effect_store
        self._scenario_store = scenario_store
        self._allocation_binding_reader = allocation_binding_reader
        self._snapshot_source = snapshot_source
        # Mark-freshness SSOT (same policy the watch tick + registry use). Optional so the pre-existing
        # reduce/protect-only callers/tests construct byte-identically (gate dormant = no frame-age
        # check, prior behavior); bootstrap wires it so the production manage tick refuses to act on a
        # stale frame (layer parity with watch — the watch tick already gates the mark this way).
        self._mark_freshness_policy = mark_freshness_policy
        self._book_source = book_source
        self._bracket_source = bracket_source
        self._lease_store = lease_store
        self._lease_owner_id = lease_owner_id.strip()
        self._limits = limits
        self._payoff_config = payoff_config
        # Charters this process has already REFUSED, as (position_id, reason). The refusal notice must be
        # visible but not repeated every manage tick (:meth:`_position_charter`); a durable document's
        # verdict is deterministic, so one line per reason is the whole information.
        self._rejected_charters: set[tuple[str, str]] = set()
        # S1 chop-shakeout gate (None = dormant, pre-S1 byte-identical).
        self._invalidation_decisiveness = invalidation_decisiveness_config
        self._taker_fee_rate = taker_fee_rate
        self._latency_adverse_move_bps = latency_adverse_move_bps
        self._kill_exit_source = kill_exit_source
        # 42i-h flow-observation reader (Optional so the pre-producer manage tick — existing
        # callers/tests — constructs unchanged and both P2 flow detectors stay dormant, byte-identical
        # to ``flow_reads=None``). When wired it turns the durable observation history into the rolling
        # z/percentile/run FlowReads for each open position's symbol at the frame watermark.
        self._flow_reads_source = flow_reads_source
        # 08 ADD-lane (42i-g) 06/07 dependencies. Optional so the reduce/protect-only manage tick
        # (existing callers/tests) constructs unchanged; when either is absent an assembled ADD
        # intent defers (journaled), never crashes. bootstrap wires both from the SAME calibration
        # store + portfolio reducer the entry lane uses (one edge/portfolio SSOT, no dual source).
        self._calibration_store = calibration_store
        self._portfolio_port = portfolio_port
        # P2-D0-b ADD verdict plane (see ``_record_risk_decision``): every 06 ADD evaluation — and
        # every "06 was never asked" input gap — becomes a durable row instead of a log line.
        self._risk_decision_store = risk_decision_store
        # M9-a/M9-b durable attribution sinks (both Optional so the reduce/protect-only manage tick
        # — existing callers/tests — constructs unchanged and stays byte-identical). When present the
        # tick durably records the elected decision (M9-a content SSOT) AND appends a point-in-time
        # 09 reference event (M9-b index — digest link only, no content copy). Both writes are
        # fail-soft: a journal/ledger error is logged and swallowed, never aborting the manage tick.
        self._decision_journal = decision_journal
        self._event_ledger = event_ledger
        # F7: position_id -> the last (decision_id, reason) emitted as no-effect stop telemetry.
        # See ``_record_stop_no_effect`` for the dedup contract.
        self._no_effect_memo: dict[str, tuple] = {}
        # Hold-window memo (2026-09-05 live frame; widened 2026-09-06): position_id -> the set of
        # (scan window, basis, version, situation, action, reason) keys of the no-directive judgments
        # ALREADY JOURNALED for the position's CURRENT scan window. A live frame gives every ~5s tick
        # its own decision_id, so identical HOLD-class re-judgments of ONE scan window would otherwise
        # be journaled ~9x (decision record + DC1 context + 09 event, on learning.sqlite3, in FRONT of
        # the risk-reducing execution — a measured lock-contention surface). Scan-frame re-ticks share
        # ONE decision_id, but their record is NOT byte-identical any more: the evidence fields
        # (``conviction_delta`` / ``signal_opposite_expected`` / ``outlook_conformance``) are read off
        # the stream plane and drift tick to tick, so the second write under the same decision_id was a
        # DecisionJournalConflict — an ERROR every 5s plus a phantom ``manage.decision_divergence``
        # event (measured 2026-09-06 01:01:33–48Z BNB ×4; the class existed since the fields did:
        # 09-02~09-04 = 50 divergence events on hold/tighten/add). One journaled record per (window,
        # basis) is the contract for BOTH frame kinds; every EFFECTFUL decision (directive / add /
        # cancel) is still journaled per tick. The basis bit keeps the "1 scan + 1 live record per
        # window" density the ``~live`` share census reads. A SET, not one slot: a window can flicker
        # scan → live → scan (a quote missing for one tick), and a single slot would let the second
        # scan tick re-collide. Pruned with the open-position set (see ``_prune_add_frame_latch``).
        self._hold_window_memo: dict[str, frozenset] = {}
        # Per-tick cache: symbol -> the (possibly quote-anchored) snapshot every position on that symbol
        # is judged on THIS tick, so two positions on one symbol never read two different quote events
        # (intra-tick cross-position price coherence). Reset at the top of every ``_run_once``.
        self._live_tick_cache: dict[str, SymbolSnapshot] = {}
        # P2-KX: kill-exit evidence source_sequences this process already wrote (or found durable).
        # An in-process short-circuit BEFORE the depth fetch — see ``_record_kill_exit_estimate``.
        self._kill_estimate_keys: set[str] = set()
        self._feasibility_ttl = feasibility_ttl
        # Level-book config SSOT: bootstrap injects the SAME LevelConfig object into both the scan
        # pipeline and this manage pipeline (C5': min_structure_separation_fraction derives from
        # the fee SSOT),
        # so the book manage rebuilds from the same published snapshot has an identical config
        # fingerprint — no dualization. The ``or LevelConfig()`` fallback exists only for direct
        # construction in tests; production composition always injects. The book is not published
        # to the registry (only the SymbolSnapshot is), so rebuilding via the shared
        # build_level_book seam + shared config is the single non-dual path.
        self._level_config = level_config or LevelConfig()
        self._evidence_config = evidence_config or ManageEvidenceConfig()
        self._soft_config = soft_config or SoftFactConfig()
        self._disqualifier_config = disqualifier_config or DisqualifierConfig()
        self._add_config = add_config or AddConfig()
        self._reversal_config = reversal_config or ReversalConfig()
        self._adverse_flow_config = adverse_flow_config or AdverseFlowConfig()
        # C6: resolved ONCE per pipeline (not per tick) and threaded into run_manage_tick, so the
        # classify pass and the geometry pass read one config instance — same discipline as the
        # payoff/soft/add configs above.
        self._signal_exit_config = signal_exit_config or SignalExitConfig()
        self._profit_barrier_config = profit_barrier_config or ProfitBarrierConfig()
        self._candle_timeframe = candle_timeframe
        self._reversal_htf_timeframe = reversal_htf_timeframe
        self._scan_disposition_store = scan_disposition_store
        self._signal_baseline_window_hours = float(signal_baseline_window_hours)
        self._protection_expiry = protection_expiry
        self._lease_ttl = lease_ttl
        self._depth_limit = depth_limit
        # B4 macro consumption (Optional so the reduce/protect-only manage tick — existing
        # callers/tests — constructs unchanged and stays byte-identical). ``market_context_holder`` is
        # the latest O6 MarketContext the SLOW macro worker publishes; when absent (keyless deploy /
        # every test) the read returns None and run_manage_tick's macro seam is dormant. The read is
        # PIT- and staleness-guarded (holder.latest_within): a future-dated or ancient context yields
        # None → 기존 거동 그대로. The RiskScoreConfig is the weight/floor SSOT the manage tick threads
        # into both the observability fact and the trail-and-hold seam.
        self._market_context_holder = market_context_holder
        self._risk_score_config = risk_score_config or RiskScoreConfig()
        if not math.isfinite(macro_context_max_age_seconds) or macro_context_max_age_seconds <= 0:
            raise ValueError("macro_context_max_age_seconds must be finite and positive")
        self._macro_context_max_age_seconds = macro_context_max_age_seconds
        self._correlation_clusters: Mapping[str, str] = correlation_clusters or {}
        # PYR-1 S2-2 / ADD-1 S1: per-(position, ADD FAMILY) latch of the frame that family's add
        # permission was last ISSUED on. A frozen frame (same coherent watermark, ~30s of ticks) would
        # otherwise let a chain of small 06-approved units fire inside ONE observation window, each
        # paying a taker round trip. A per-unit size cap bounds a unit's SIZE, not the chain, so the
        # chain is bounded here: one permission per (position, family, frame).
        #
        # ADD-1 generalized the key from ``position_id`` to ``(position_id, family)`` because the
        # latch guarded PYRAMID only, while the S2-2 comment above described the SECONDARY lane
        # verbatim — and that lane is the one that actually chained (15 filled adds on one DOGE
        # position, 10 on each of two ETH positions, ledger 2026-07-26). Including the family in the
        # key preserves the pyramid behaviour exactly (its entries are simply keyed
        # ``(position_id, "pyramid")``) and lets each family latch independently, which is correct:
        # they consume different rungs and are justified by different reads.
        # In-process only (a restart re-opens the current frame at most once) — the same shape as the
        # stop-no-effect memo.
        self._add_frame_latch: dict[tuple[str, str], str] = {}
        # The OPEN positions of the current tick, published by ``run_once`` (ADD-1 FIX-A). It is the
        # eviction ORACLE for the latch above: an entry may only be dropped when its position is no
        # longer open, so a live position's latch can never be evicted by unrelated growth.
        self._latch_active_position_ids: frozenset[str] = frozenset()
        # PYR-1 S2-3: positions whose pyramid permission was RETIRED by a rung-retirement directive
        # (thesis invalidation). In-process (see _execute_cancel_resting for the durability caveat).
        self._pyramid_retired: set[str] = set()

    def _add_frame_latched(self, position_id: str, family: str, frame_id: Optional[str]) -> bool:
        """Whether this (position, family) already issued an add permission on ``frame_id``.

        ``frame_id is None`` (a caller with no frame identity) is never latched — the latch is a
        per-OBSERVATION-WINDOW bound and has nothing to compare without one.
        """
        if frame_id is None:
            return False
        # SCAN-FRAME granularity, deliberately: the latch bounds one permission per OBSERVATION
        # WINDOW. A live decision frame (``observe/live_frame`` — same scan frame, a fresher quote
        # every ~5s) is a re-judgment inside that window, not a new window; keying on the derived id
        # would re-open the permission every tick and re-create the chained-units defect (ADD-1 S1).
        return self._add_frame_latch.get((position_id, family)) == base_frame_id(frame_id)

    def _prune_add_frame_latch(self, active_position_ids: frozenset[str]) -> None:
        """Drop latch entries whose position is no longer open, and publish the active set (FIX-A).

        Called once per tick with the tick's OWN open-position ids. Closed-position turnover is what
        makes the latch grow at all, so removing exactly those entries is a natural, correct bound —
        the residual size is ``open positions x add families``, which is a handful. Publishing the set
        gives :meth:`_latch_add_frame` its eviction oracle.
        """
        self._latch_active_position_ids = active_position_ids
        stale = [key for key in self._add_frame_latch if key[0] not in active_position_ids]
        for key in stale:
            del self._add_frame_latch[key]
        for position_id in [p for p in self._hold_window_memo if p not in active_position_ids]:
            del self._hold_window_memo[position_id]

    def _latch_add_frame(self, position_id: str, family: str, frame_id: Optional[str]) -> None:
        """Record that this (position, family) issued its add permission on ``frame_id``.

        FIX-A (codex S2): the memory backstop is a SELECTIVE eviction, never a wholesale ``clear()``.
        A blanket clear coupled the families it is supposed to isolate — secondary entries accumulating
        past the cap would evict a LIVE pyramid latch and re-open its permission on the same frozen
        frame, which is precisely the chain the latch exists to stop. Eviction order is therefore:
        inactive entries first (oldest-inserted first — dict order), and only if the cap is still met
        with EVERY entry belonging to a live position does it drop the oldest live one, loudly. That
        last branch is unreachable in practice (the residual is ``open positions x families``, single
        digits) and is a memory guarantee, not a policy.
        """
        if frame_id is None:
            return
        if len(self._add_frame_latch) >= _NO_EFFECT_MEMO_CAP:
            active = self._latch_active_position_ids
            for key in [k for k in self._add_frame_latch if k[0] not in active]:
                del self._add_frame_latch[key]
            if len(self._add_frame_latch) >= _NO_EFFECT_MEMO_CAP:
                oldest = next(iter(self._add_frame_latch))
                logger.warning(
                    "add-frame latch at cap with every entry live; evicting the oldest %s "
                    "(latch size=%d) — a stuck open-position set is the likely cause",
                    oldest,
                    len(self._add_frame_latch),
                )
                del self._add_frame_latch[oldest]
        # Stored at SCAN-FRAME granularity (see ``_add_frame_latched``).
        self._add_frame_latch[(position_id, family)] = base_frame_id(frame_id)

    def _live_snapshot(self, snapshot: SymbolSnapshot, now: datetime) -> SymbolSnapshot:
        """``snapshot`` re-anchored on the stream plane's fresher quote mid, or ``snapshot`` itself.

        The re-anchoring is :func:`~auto_trade.market_data.live_frame.overlay_live_quote` (pure): the
        ``mark`` field becomes the labelled quote mid, ``captured_at`` / ``coherent_watermark`` advance
        to the quote's clocks, every closed-bar organ stays byte-identical. The reading comes from the
        SAME duck-typed ``live_quote_mid`` seam ``_live_price`` already validates (label, finiteness,
        fail-soft). The clause-(a) lookahead guard the registry applies to a scan frame is applied to
        the derived frame too: a quote whose venue stamp leads the decision clock is not used.
        """
        cached = self._live_tick_cache.get(snapshot.symbol)
        if cached is not None and base_frame_id(cached.frame_id) == snapshot.frame_id:
            return cached  # every position on this symbol judges ONE quote event this tick
        reading = self._live_price(snapshot.symbol)
        resolved = snapshot
        if reading is not None:
            try:
                live = overlay_live_quote(snapshot, reading)
            except Exception:  # noqa: BLE001 — an observation plane never aborts a protective tick
                logger.warning(
                    "live frame overlay failed symbol=%s", snapshot.symbol, exc_info=True
                )
                live = None
            if live is not None and live.coherent_watermark <= now:
                resolved = live
        self._live_tick_cache[snapshot.symbol] = resolved
        return resolved

    @staticmethod
    def _h1_separation_atr(snapshot: SymbolSnapshot) -> Optional[float]:
        """``|EMA20 - EMA50| / ATR14(1h)`` on the frame's closed H1 bars, or ``None`` (abstain).

        The A5 entry gate's own magnitude (``weapons/A5_htf_day_pullback/detectors.py``: EMA pair =
        the market-view structure pair, ATR period = ``TREND_ATR_PERIOD`` = A5's ``a5_atr_period_1h``
        = 14), recomputed from the SAME closed-bar organs the structure direction is read from — never
        a forming bar. ``None`` when the H1 trend facts / EMAs / ATR are unavailable, so the A5
        disqualifier stays UNEVALUABLE rather than guessing a magnitude.
        """
        facts = snapshot.trend_facts.get(Timeframe.H1)
        if facts is None:
            return None
        try:
            fast = facts.ema(STRUCTURE_EMA_FAST)
            slow = facts.ema(STRUCTURE_EMA_SLOW)
        except ValueError:
            return None
        if fast is None or slow is None:
            return None
        atr = warmed_wilder_atr(snapshot.candles.get(Timeframe.H1, ()), TREND_ATR_PERIOD)
        if atr is None or not math.isfinite(atr) or atr <= 0.0:
            return None
        separation = abs(float(fast) - float(slow)) / atr
        return separation if math.isfinite(separation) else None

    def _latest_macro_context(self, as_of: datetime) -> Optional[MarketContext]:
        """The freshest PIT-safe MarketContext as-of ``as_of``, or None (holder absent/stale/future).

        ``as_of`` is the DECISION's point-in-time coordinate — the frame watermark
        (``frame.observed_at``), NOT wall-clock now. Gating on the watermark guarantees the returned
        context's ``resolved_at`` is <= the watermark, which is exactly the ``available_at`` the 09
        decision record is journaled at (M9-a/b). So a macro-influenced action can never be recorded
        as available before the macro that shaped it — the same PIT-availability discipline the
        kill-exit anchor enforces (``available_at = max(watermark, tripped_at)``), applied at the read
        instead of the write. Reading against wall-clock now (>= watermark) would let a context that
        resolved AFTER the watermark shape a decision stamped at the watermark (a backdating).
        """
        if self._market_context_holder is None:
            return None
        return self._market_context_holder.latest_within(
            as_of, self._macro_context_max_age_seconds
        )

    def _range_vol_pct(self, symbol: str, as_of: datetime) -> Optional[float]:
        """The ADD symbol's own ``RangeVolFacts.gk_pct`` from the lane's snapshot source.

        Entry-lane parity (S1b fourth hazard axis) INCLUDING the PIT bound (2026-08-04
        codex S0-class REFUTE): an unbounded ``latest()`` could hand this ADD a frame published
        AFTER its decision clock — same-instant entry and ADD would then size off two different
        readings, and the newer one is a future fact. So the read is ``current(as_of)`` (never
        from the decision clock's future); a source without that PIT surface ABSTAINS — it must
        never silently fall back to ``latest()``. Fail-soft to ``None`` on every absence/fault:
        an unreadable axis never blocks (or shrinks) an ADD, and ``None`` = the axis does not
        participate, never a measured neutral.
        """
        reader = getattr(self._snapshot_source, "current", None)
        if not callable(reader):
            logger.debug("range vol axis abstains: snapshot source has no PIT current() surface")
            return None
        try:
            snapshot = reader(as_of).get(symbol)
            if snapshot is None:
                return None
            facts = snapshot.range_vol_facts.get(Timeframe.H1)
            return None if facts is None else facts.gk_pct
        except Exception:  # noqa: BLE001 — observation never blocks a manage decision
            logger.debug("manage range vol read failed", exc_info=True)
            return None

    def _hazard_size_multiplier(self, as_of: datetime, *, symbol: Optional[str] = None) -> float:
        """The hazard size multiplier in ``(0, 1]`` for a RISK-INCREASING manage action (ADD).

        Same policy module and same composition as the entry lane (``risk/hazard_sizing_policy``) — the
        ADD lane must not re-derive its own version of "how big during a FOMC release". Returns the
        MULTIPLIER rather than shrunken ``RiskLimits`` (HF-2 item 1): the caller applies it to the ADD's
        approved QUANTITY, because an ADD nets the existing leg's risk out of the per-trade R budget, so
        shrinking that budget denied scale-ins that calm conditions allowed.

        Reads are isolated per lane and the whole thing is fail-soft: any fault yields ``1.0`` (no
        scaling), so a FAILED hazard read can never refuse an ADD. (A SUCCESSFUL read can contribute to
        one: 06 denies when the shrunken leg lands under an absolute floor — ``below_venue_minimum`` /
        ``add_below_min_unit``, ADD-1. The refusal is always 06's, never this read's.)

        Risk-REDUCING actions (exits, stop tightening) never call this: shrinking them could only get in
        the way of a protective action.
        """
        holder = self._market_context_holder
        if holder is None:
            # 2026-08-04 축 독립성(codex+grok REFUTE): 매크로 홀더 부재가 심볼 자신의 range-vol
            # 축까지 침묵시키면 안 된다 — 홀더 의존 축만 기권하고 4번째 축은 그대로 판정한다.
            return float(
                hazard_size_multiplier(
                    range_vol_pct=None if symbol is None else self._range_vol_pct(symbol, as_of),
                )
            )
        fact = None
        reader = getattr(holder, "latest_event_window", None)
        if callable(reader):
            try:
                fact = reader(as_of, self._macro_context_max_age_seconds)
            except Exception:  # noqa: BLE001 — observation never blocks a manage decision
                logger.debug("manage event window read failed", exc_info=True)
        try:
            context = self._latest_macro_context(as_of)
        except Exception:  # noqa: BLE001 — numeric-lane fault takes down neither hazard axis
            logger.debug("manage macro context read failed", exc_info=True)
            context = None
        return float(
            hazard_size_multiplier(
                event_window=fact,
                macro_context=context,
                range_vol_pct=None if symbol is None else self._range_vol_pct(symbol, as_of),
            )
        )

    # -- tick ----------------------------------------------------------------

    def _record_execution(self, event: ExecutionEvent, lease, **kwargs):
        capture = self._execution_capture.begin((event,))
        try:
            result = self._effect_store.record_execution(
                event,
                lease,
                capture_expectations=capture.intents,
                **kwargs,
            )
        except Exception:
            self._execution_capture.fail(capture, stage="manage_execution_source_write_failed")
            raise
        self._execution_capture.reconcile(capture)
        return result

    def _record_execution_batch(self, events, lease, **kwargs):
        normalized = tuple(events)
        capture = self._execution_capture.begin(normalized)
        try:
            result = self._effect_store.record_execution_batch(
                normalized,
                lease,
                capture_expectations=capture.intents,
                **kwargs,
            )
        except Exception:
            self._execution_capture.fail(capture, stage="manage_execution_source_write_failed")
            raise
        self._execution_capture.reconcile(capture)
        return result

    def run_once(self, now: datetime) -> ManageExecutionReport:
        # 국면 계측은 ``finally`` 가 소유한다: 예외로 끝난 틱(실측 실패모드 = 수 초 블록 후
        # ``database is locked``)이야말로 비용 귀속이 가장 필요한 표본이라, 정상 종료 경로에만
        # 로그를 걸면 찾는 표본이 체계적으로 빠진다(quant REFUTE S1-1 채택).
        phases = PhaseStopwatch("manage", logger)
        try:
            return self._run_once(now, phases)
        finally:
            phases.log_if_slow()

    def _run_once(
        self, now: datetime, phases: PhaseStopwatch
    ) -> ManageExecutionReport:
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        snapshots = self._snapshot_source.latest()
        # One quote event per symbol per tick (see ``_live_tick_cache``) — resolved HERE, at the
        # decision clock, not when a position's turn comes. The live-frame lookahead guard compares
        # the quote's venue stamp with ``now``; a quote read tens of ms after ``now`` was taken (the
        # position/funding sqlite reads and the earlier positions' judgments sit in between) is then
        # already "in the decision clock's future" once the receive delay is shorter than that gap
        # (this host: clock +18ms ahead of the venue, ~35–55ms one-way, 73–440 quotes/s), and the tick
        # falls back to the ~45s-old scan mark. Measured 2026-09-06 00:34–01:21Z: the watch lane, which
        # reads at its own clock, judged 60/60 symbol-ticks live while the manage lane journaled BNB on
        # the scan mark 22× vs live 15× — the position judged second paid the delay. Reading every
        # symbol first makes the two lanes agree on what "now" holds.
        self._live_tick_cache = {}
        for snapshot in snapshots.values():
            self._live_snapshot(snapshot, now)
        positions = self._effect_store.read_open_protective_positions()
        phases.mark("funding_reconcile")
        # Exact funding facts can be published after a protective close has already retired the
        # position row.  Reconcile the cached public snapshots before the no-position early return,
        # so a fully closed book still repairs its learning economics on the next scan/manage tick.
        for snapshot in snapshots.values():
            funding_batches = []
            try:
                for position_id, opened_at, checked_through in (
                    self._effect_store.read_incomplete_funding_windows(snapshot.symbol)
                ):
                    exact_window = tuple(
                        fact
                        for fact in snapshot.funding_settlements
                        if opened_at <= fact.settlement_at <= checked_through
                    )
                    funding_batches.append(
                        self._execution_capture.begin_funding(
                            position_id,
                            exact_window,
                            as_of=now,
                        )
                    )
                self._effect_store.reconcile_exact_funding_for_symbol(
                    snapshot.symbol,
                    settlements=snapshot.funding_settlements,
                    schedule=snapshot.funding_schedule,
                    now=now,
                    capture_expectations=tuple(
                        intent
                        for batch in funding_batches
                        for intent in batch.intents
                    ),
                )
            except Exception:  # noqa: BLE001 — accounting evidence never blocks protection
                for batch in funding_batches:
                    self._execution_capture.fail(
                        batch, stage="late_funding_source_write_failed"
                    )
                logger.exception(
                    "late exact funding reconciliation failed symbol=%s", snapshot.symbol
                )
            else:
                for batch in funding_batches:
                    self._execution_capture.reconcile(batch)
        # ADD-1 FIX-A: retire add-frame latches for positions that are no longer open, and publish the
        # live set as the eviction oracle. Done BEFORE the early return so a tick that closed the last
        # position still cleans up (otherwise the latch would only ever be pruned while positions
        # exist, i.e. never at the moment its entries actually become stale).
        phases.mark("add_latch_prune")
        self._prune_add_frame_latch(
            frozenset(self._position_id(position) for position in positions)
        )
        if not positions:
            errors = []
            self._record_campaign_flat(now, errors)
            return ManageExecutionReport(0, 0, 0, 0, 0, 0, 0, position_errors=tuple(errors))
        phases.mark("scenario_join")
        phases.note_units(len(positions))

        # Join-gap fix (42i-e): a live position may hold a scenario that has already expired. The
        # TTL reaper preserves that row (``reap_expired``'s ``protected_scenario_ids``), but the
        # plain expiry filter in ``active_scenarios`` would still drop it — so this join would lose
        # the SL/TP/invalidation/thesis spec the manage tick reads. Pass the SAME open-position set
        # the reaper protects (``open_position_scenario_ids``) so the reaper's protect-set and this
        # join stay on one SSOT: every scenario the reaper keeps alive, this join can still surface.
        protected_scenario_ids = self._effect_store.open_position_scenario_ids()
        scenarios = {
            stored.candidate.scenario_id: stored
            for stored in self._scenario_store.active_scenarios(
                now, include_scenario_ids=protected_scenario_ids
            )
        }
        phases.mark("lease_acquire")
        lease = self._lease_store.acquire(
            _EFFECT_OUTBOX_KEY, self._lease_owner_id, now, self._lease_ttl
        )

        totals = {
            "flattened": 0, "reduced": 0, "rearmed": 0, "held": 0, "partial": 0, "added": 0
        }
        errors: list[Tuple[str, str]] = []
        campaign_plans: list[_PendingCampaignPlan] = []
        for position in positions:
            try:
                outcome = self._manage_position(
                    position, snapshots, scenarios, lease, now, phases=phases,
                    campaign_plans=campaign_plans,
                )
            except Exception as exc:  # per-position isolation — never abort the tick
                errors.append(
                    (position.entry_client_order_id, f"{type(exc).__name__}: {exc}")
                )
                continue
            for name in totals:
                if getattr(outcome, name):
                    totals[name] += 1
        phases.mark("campaign_increases")
        campaign_totals = self._execute_campaign_plans(campaign_plans, lease, now, errors)
        for name, count in campaign_totals.items():
            totals[name] += count
        self._record_cash_observations(positions, now)
        self._record_campaign_flat(self._add_knowledge_time(now), errors)
        return ManageExecutionReport(
            open_positions=len(positions),
            position_errors=tuple(errors),
            **totals,
        )

    def _record_campaign_flat(self, now, errors):
        """Publish bounded physical lifecycle observations after all effects.

        The journal proves closure separately from funding/root settlement. No
        target or order is minted to describe an already closed position.
        """
        if self._campaign_journal is None:
            return
        # I4: a physically closed root stays a candidate forever (the scan has no
        # "already observed at this digest" exclusion) and the keyset cursor restarts at
        # None whenever a page is not full, so every tick re-read and re-committed sealed
        # history: six closed roots cost 19 SQLite connections and 12 BEGIN IMMEDIATE
        # write fences against the live store, 2.25s wall for 0.20s CPU on a flat tick.
        # Latch the settled durable inputs instead and skip the pass while they are
        # identical. Not a TTL and not a clock window: only a ledger write moves the key,
        # an unsettled store (unsealed or future-stamped rows) refuses to arm it, and an
        # error or a partially drained page clears it so the next tick retries.
        reported = len(errors)
        try:
            key = self._campaign_journal.flat_observation_key(as_of=self._add_knowledge_time(now))
            if key is not None and key == self._campaign_flat_key:
                return
            page = self._campaign_journal.flat_candidates(as_of=self._add_knowledge_time(now),
                after_campaign_id=self._campaign_flat_cursor)
            self._campaign_flat_cursor = page.next_after
        except Exception as exc:
            self._campaign_flat_key = None
            errors.append(("campaign_lifecycle", f"{type(exc).__name__}: {exc}"))
            return
        for campaign_id in page.trade_campaign_ids:
            try:
                self._campaign_journal.recover_flat(campaign_id)
                observation = self._campaign_journal.capture_flat(campaign_id,
                    as_of=self._add_knowledge_time(now))
                if observation is not None:
                    self._campaign_journal.commit_flat(observation)
            except Exception as exc:
                errors.append((campaign_id, f"{type(exc).__name__}: {exc}"))
        self._campaign_flat_key = None
        if len(errors) != reported or page.next_after is not None:
            return  # A reported fault or an undrained page must be walked again, not latched.
        try:
            # Re-read AFTER the writes so the observations this pass sealed are already
            # inside the latched value; a fresh cutoff also refuses to latch a store that
            # is still settling. A failure here only costs the skip, never the evidence.
            self._campaign_flat_key = self._campaign_journal.flat_observation_key(
                as_of=self._add_knowledge_time(now))
        except Exception:  # noqa: BLE001 — the latch is an optimisation, never protection
            logger.exception("campaign physical lifecycle settle key unavailable")

    def _execute_campaign_plans(self, plans, lease, now, errors) -> dict[str, int]:
        """One jointly priced, persisted campaign judgment after urgent execution."""
        totals = {name: 0 for name in ("flattened", "reduced", "rearmed", "partial", "added")}
        if self._campaign_allocator is not None:
            try:
                return self._execute_joint_campaign_plans(plans, lease, now, errors)
            except Exception as exc:
                errors.append(("campaign_batch", f"{type(exc).__name__}: {exc}"))
                return totals
        # Direct reduce/protect test assemblies have no common 04 allocation store.
        # Production always supplies the paired allocator and durable journal.
        for pending in plans:
            intent = pending.plan.add_intent
            if intent is None:
                continue
            try:
                if self._execute_add(intent, pending.base_mark, lease, now):
                    totals["added"] += 1
            except Exception as exc:
                errors.append((pending.position.entry_client_order_id, f"{type(exc).__name__}: {exc}"))
        return totals

    def _execute_joint_campaign_plans(self, plans, lease, now, errors):
        totals = {name: 0 for name in ("flattened", "reduced", "rearmed", "partial", "added")}
        if not callable(self._campaign_source_recovery):
            raise ApprovalConflict("campaign source recovery unavailable")
        # Urgent position protection already ran. Publish committed source/target
        # receipts before any ordinary source read, then obtain actual knowledge time.
        self._campaign_source_recovery()
        if self._portfolio_port is None:
            raise ApprovalConflict("campaign portfolio source unavailable")
        normal_at = self._add_knowledge_time(now)
        # A legacy (pre-ledger) parent has no campaign root: no campaign plan can be allocated,
        # published or journaled for it — each attempt burned 4–9 s of CPU in the joint solve and
        # then failed at the ledger, which starved the manage lane past its tick budget and killed
        # the worker (2026-09-13). Skip such plans before any allocation work: once loudly, then
        # silently. Urgent/protective management of the position already ran above this call.
        # The probe already ran once per parent in ``_manage_one`` (it is what decided NOT to
        # defer a legacy parent's ordinary reduction into this lane). Read that carried verdict
        # instead of probing again: one fact, one decision — two probes of the same row in one
        # tick could disagree and route a reduction into a lane that then skips it, which is
        # the exact failure this slice removes. A plan assembled by an older caller that does
        # not carry the flag still falls back to the probe.
        # A plan whose probe FAILED carries no verdict to read (astra A7d S2): it is re-probed
        # here rather than inheriting "legacy", so a transient store fault can neither skip a
        # campaigned parent's allocation nor write a permanent legacy receipt about it. If the
        # re-probe raises too, the exception propagates exactly as it did before this slice for
        # a plan with no carried flag — this path never invents an attribution.
        legacy_ids = {
            self._position_id(p.position) for p in plans
            if (
                p.legacy_uncampaigned
                if p.legacy_uncampaigned is not None and not p.legacy_probe_failed
                else not self._effect_store.parent_has_campaign_layers(
                    self._position_id(p.position)
                )
            )
        }
        if legacy_ids:
            by_position = {self._position_id(p.position): p.position for p in plans}
            for pid in sorted(legacy_ids - self._legacy_uncampaigned_logged):
                logger.warning(
                    "campaign batch: legacy uncampaigned parent skipped (no inventory layer rows; "
                    "protection/exit paths unaffected) position=%s", pid,
                )
                # The WARNING is one line in a log that rotates; the disposition is a fact the desk
                # and the ledger must still be able to read tomorrow. Written HERE because this is
                # where the skip is decided — a legacy-only tick never reaches an exposure capture.
                # Fail-soft: an audit receipt must never break a manage tick.
                try:
                    from auto_trade.storage.exposure_targets import record_legacy_parent

                    position = by_position[pid]
                    record_legacy_parent(
                        self._effect_store.capture_source_path, position_id=pid,
                        symbol=position.symbol, side=position.position_side.value,
                        position_version=position.position_version, as_of=normal_at,
                    )
                except Exception:  # noqa: BLE001 — observation only, never blocks management
                    logger.warning("legacy uncampaigned disposition not recorded position=%s",
                                   pid, exc_info=True)
                    continue  # NOT registered: the next tick retries the receipt (astra A5 #7)
                # Registered only once the receipt is durable. A landed receipt makes the repeat a
                # no-op anyway (parent PK + ON CONFLICT DO NOTHING), so this suppresses the log line
                # without ever suppressing the write.
                self._legacy_uncampaigned_logged.add(pid)
            plans = tuple(p for p in plans if self._position_id(p.position) not in legacy_ids)
            if not plans:
                return totals
        origins = self._campaign_add_origins(plans, normal_at)
        restored = []
        for pending in plans:
            origin = origins.get(self._position_id(pending.position))
            if origin is None or pending.deferred_reduction or (
                    pending.plan.add_intent is None and pending.plan.decision.action is not ManageAction.HOLD):
                restored.append(pending)
                continue
            # Restore the full original payload, including its own deadline. The
            # new frame/receipt is current evidence for re-evaluation, not a grant.
            restored.append(replace(pending, plan=replace(pending.plan, add_intent=origin.intent)))
            attempt_at = self._add_knowledge_time(normal_at)
            coid = self._effect_store.resolve_add_attempt_client_order_id(
                f"mng-add:{origin.intent.manage_intent_id}", attempt_at)
            if self._effect_store.outbox_state(coid) is EffectState.CLAIMED:
                # A still-valid original approval can resume before a fresh target
                # publication supersedes it. This call cannot create a new attempt.
                # Changed inventory/reservations require next tick's fresh batch.
                totals["added"] += int(self._execute_add(origin.intent, pending.base_mark, lease, attempt_at,
                    requested_quantity_cap=origin.ref.quantity_cap, existing_attempt_only=coid))
                return totals
        plans = tuple(restored)
        normal_at = self._add_knowledge_time(normal_at)
        requests = []
        by_parent = {self._position_id(p.position): p for p in plans}
        if len(by_parent) != len(plans):
            raise ApprovalConflict("duplicate normal campaign parent")
        for pending in plans:
            intent = pending.plan.add_intent
            if intent is None:
                continue
            fresh = self._fresh_position(intent.position_id)
            if fresh is None or fresh.position_version != intent.position_version:
                self._record_risk_decision(intent, normal_at, no_input_reason="campaign_parent_changed")
                continue
            inputs = self._evaluate_add_inputs(intent, fresh, self._add_knowledge_time(normal_at))
            if not isinstance(inputs, _AddRiskInputs):
                continue
            preliminary = evaluate_management_intent(
                intent, inputs.context, inputs.edge, inputs.feasibility, inputs.portfolio,
                inputs.bracket, self._limits, inputs.now, size_multiplier=inputs.size_multiplier,
                campaign_capacity=inputs.campaign_capacity, campaign_thesis_root_id=inputs.campaign_root,
            )
            if not preliminary.allowed:
                self._record_risk_decision(intent, inputs.now, decision=preliminary)
                continue
            origin = origins.get(intent.position_id)
            requests.append(ManagementAllocationRequest(intent, inputs.context, inputs.edge, inputs.feasibility,
                requested_quantity_cap=None if origin is None or origin.intent != intent else origin.ref.quantity_cap))
        # This reducer reads current physical truth. Give that read its actual
        # knowledge time; its mark reader retains each source's own timestamp
        # and applies the existing freshness bound.
        allocation_at = self._add_knowledge_time(normal_at)
        portfolio = self._portfolio_port.current(allocation_at)
        rebalance_brackets = {symbol: self._campaign_rebalance_bracket(
            symbol, allocation_at, portfolio.bracket_version) for symbol in sorted(
                {pending.position.symbol for pending in plans})}
        target_requests = self._campaign_target_requests(plans, portfolio, allocation_at)
        batch = self._campaign_allocator(tuple(requests), portfolio, now=allocation_at,
            **({"target_requests": target_requests} if target_requests else {}))
        if type(batch) is not ManagementExposureBatch:
            raise TypeError("campaign allocator must return ManagementExposureBatch")
        if batch.targets is None:
            return totals
        dispatches = []
        for target in batch.targets.campaigns:
            try:
                parent_ids = {p.parent_position_id for p in batch.targets.parents
                              if p.campaign_id == target.campaign_id and p.side == target.side
                              and p.parent_position_id is not None}
                selected = tuple(by_parent[key] for key in sorted(parent_ids) if key in by_parent)
                if any(p.evidence_digest is None for p in selected):
                    raise ApprovalConflict("normal campaign source evidence unavailable")
                normal_plans = tuple(CampaignParentPlan(
                    position_id=self._position_id(p.position), position_version=p.position.position_version,
                    scenario_id=p.position.scenario_id, available_at=normal_at, facts=p.plan.firing_facts,
                    add_intent=p.plan.add_intent,
                    lifecycle=None if p.plan.lifecycle_transition is None else p.plan.lifecycle_transition.after,
                ) for p in selected)
                evidence = hashlib.sha256(replay_payload_json(tuple(sorted(
                    {p.evidence_digest for p in selected}))).encode()).hexdigest()
                invalid = any(any(f.situation is Situation.STRUCTURAL_INVALIDATION
                                  for f in p.plan.firing_facts) for p in selected)
                invalidation = True if invalid else (
                    False if selected and all(p.frame.position.invalidation_price is not None for p in selected)
                    else None)
                # Recover only publishes a prior committed receipt at this actual
                # clock. Capture below still rechecks today's book and target.
                self._campaign_journal.recover(target.campaign_id)
                captured_at = self._add_knowledge_time(batch.decision_at)
                captured = self._campaign_journal.capture(
                    target=target, portfolio=portfolio, plans=normal_plans, rates=self._limits.cost_rates,
                    as_of=captured_at, evidence_digest=evidence, invalidation=invalidation,
                    margin_available_cash=portfolio.available_balance,
                    rebalance_bracket=rebalance_brackets.get(target.symbol),
                )
                decisions = captured.recorded_decisions
                if decisions is None:
                    decisions = propose_campaign_actions(captured.view, target)
                receipt = self._campaign_journal.commit(captured, decisions, state_after=(
                    captured.recorded_state_after or captured.view.state))
                if receipt.visible_at is None:
                    raise ApprovalConflict("campaign decision publication unavailable")
                dispatch_at = self._add_knowledge_time(receipt.visible_at)
                for decision in decisions:
                    pending = by_parent.get(decision.position_id)
                    if pending is None:
                        raise ApprovalConflict("campaign decision has no normal parent plan")
                    dispatches.append((decision, pending, dispatch_at, captured.view.rebalance_bracket))
            except Exception as exc:
                errors.append((target.campaign_id, f"{type(exc).__name__}: {exc}"))
        # Every root commits against the same physical book before any normal
        # effect can mutate it. Cancels/reductions precede increases across roots.
        dispatches.sort(key=lambda item: (item[0].action is ManageAction.ADD_PARTIAL,
                                         item[0].priority.value, item[0].decision_id))
        for decision, pending, dispatch_at, rebalance_bracket in dispatches:
            try:
                outcome = self._dispatch_campaign_decision(decision, pending, batch, lease,
                    self._add_knowledge_time(dispatch_at), rebalance_bracket=rebalance_bracket)
                for name in totals:
                    totals[name] += int(getattr(outcome, name))
            except Exception as exc:
                errors.append((pending.position.entry_client_order_id, f"{type(exc).__name__}: {exc}"))
        return totals

    def _campaign_add_origins(self, plans, now):
        """Restore unresolved elections by current physical owner and exact journal PK."""
        parents = {self._position_id(p.position) for p in plans}
        owners, _ = self._effect_store.read_management_exposure_basis(as_of=now)
        roots = {owner["campaign_id"] for owner in owners
                 if owner["parent_position_id"] in parents and owner["campaign_id"] is not None}
        result = {}
        for root in sorted(roots):
            receipt = self._campaign_journal.recover(root)
            if receipt is not None:
                for decision in receipt.decisions:
                    if decision.action is ManageAction.ADD_PARTIAL:
                        origin = decision.campaign_plan.add_origin
                        self._campaign_journal.recover_add_disposition(CampaignDispatchRef(root,
                            receipt.revision, decision.decision_id,
                            None if origin is None else origin.revision,
                            None if origin is None else origin.decision_id))
            at = self._add_knowledge_time(now)
            origins = self._campaign_journal.pending_add_origins(root, as_of=at)
            for origin in sorted(origins, key=lambda item: (item.ref.revision, item.ref.decision_id)):
                if origin.intent.position_id in parents:
                    # Preserve the first unresolved permission when older records
                    # contain multiple selections; a fill consumes its actual rung.
                    result.setdefault(origin.intent.position_id, origin)
        return result

    def _campaign_target_requests(self, plans, portfolio, now):
        """Bind capped normal reductions to the actual physical source snapshot.

        A repeated observation carries the original source. Its receipt time,
        current quantity and new decision ID never renew the desired episode.
        """
        from auto_trade.storage.exposure_targets import exposure_decision_digest
        selected = tuple(p for p in plans if p.deferred_reduction)
        if not selected:
            return ()
        owners, previous = self._effect_store.read_management_exposure_basis(as_of=now)
        owners = {row["parent_position_id"]: row for row in owners if row["parent_position_id"] is not None}
        positions = {p.position_id: p for p in portfolio.positions}
        requests = []
        for pending in selected:
            decision, directive = pending.plan.decision, pending.plan.directive
            parent_id = self._position_id(pending.position)
            owner, physical = owners.get(parent_id), positions.get(parent_id)
            if owner is None or physical is None or (
                    owner["position_version"], owner["filled_quantity"]) != (
                    decision.position_version, pending.position.open_quantity):
                raise ApprovalConflict("normal desired source physical parent changed")
            if pending.evidence_digest is None:
                raise ApprovalConflict("normal desired source evidence unavailable")
            desired = directive.supersede.residual_quantity
            prior = previous.get(parent_id)
            source_evidence = hashlib.sha256(replay_payload_json((pending.evidence_digest,
                decision.situation.value, decision.policy_version)).encode()).hexdigest()
            if prior is not None:
                old = prior.demand
                # An old absolute reduction is never weakened by recomputing a
                # fraction from its own fill. HOLD retains the same source too.
                if old.source_evidence_digest == source_evidence or (
                        old.desired_quantity is not None and desired >= old.desired_quantity):
                    continue
            kind = ("terminal-exit" if isinstance(directive, FlattenDirective) else
                    "signal-ratchet" if decision.situation is Situation.SIGNAL_DECAY else
                    "playbook" if is_playbook_decision(decision) else "runner-floor")
            episode = hashlib.sha256(replay_payload_json((parent_id,
                pending.position.entry_client_order_id, kind)).encode()).hexdigest()
            origin = exposure_decision_digest(decision)
            demand = ParentExposureDemand(
                request_id="desired-" + hashlib.sha256(replay_payload_json((parent_id, origin,
                    source_evidence, None if prior is None else prior.demand.request_id)).encode()).hexdigest(),
                parent_position_id=parent_id, symbol=physical.symbol, side=physical.side,
                source_position_version=decision.position_version, source_quantity=owner["filled_quantity"],
                source_pending_increase_quantity=owner["pending_increase_quantity"], desired_quantity=desired,
                source_decision_id=decision.decision_id, source_decision_digest=origin,
                source_evidence_digest=source_evidence, source_policy_version=decision.policy_version,
                available_at=now, validity_kind=ExposureDemandValidity.EPISODE, episode_id=episode,
                supersedes_request_id=None if prior is None else prior.demand.request_id)
            context = build_open_position_context(position_id=parent_id,
                position_version=physical.position_version, symbol=physical.symbol, side=physical.side,
                open_quantity=physical.quantity, entry_price=physical.entry_price,
                current_stop=physical.stop_price, leverage=float(physical.leverage),
                consumed_leg_ids=tuple(self._effect_store.filled_add_rung_ids(pending.position.scenario_id,
                    pending.position.leg_id, physical.symbol, physical.side)),
                unknown_order_count=self._effect_store.count_unknown_orders_for_position(
                    pending.position.scenario_id, pending.position.leg_id, physical.symbol, physical.side))
            requests.append(ManagementTargetRequest(context, demand, decision))
        return tuple(requests)

    def _campaign_rebalance_bracket(self, symbol, now, version):
        try:
            bracket = self._bracket_source.current(symbol, now)
            if type(bracket) is VenueBracket and bracket.usable(now, version=version, symbol=symbol):
                return bracket
        except Exception:
            logger.warning("campaign rebalance bracket unavailable symbol=%s", symbol, exc_info=True)
        return None

    def _dispatch_campaign_decision(self, decision, pending, batch, lease, now, *, rebalance_bracket=None):
        action = decision.campaign_plan
        if action is None:
            raise ApprovalConflict("campaign decision requires its exact target action")
        origin = action.add_origin
        dispatch_ref = CampaignDispatchRef(action.trade_campaign_id, action.campaign_revision,
            decision.decision_id, None if origin is None else origin.revision,
            None if origin is None else origin.decision_id)
        # A cancel request cannot release capacity. The existing passive consumer
        # owns coverage, late fills, residual reconciliation and terminal effects.
        for order_id, request_id in action.cancel_requests:
            identity = self._effect_store.read_execution_order_identity(order_id, as_of=now)
            if identity is None or identity[0] != decision.position_id:
                raise ApprovalConflict("campaign cancellation physical owner changed")
            if identity[1] is OrderAction.REDUCE:
                if not self._effect_store.abandon_stale_management_exit(order_id, now, lease,
                        reason=request_id, campaign_cancel_decision_id=decision.decision_id):
                    raise ApprovalConflict("campaign reduce cancellation requires reconciliation")
                continue
            if identity[1] not in (OrderAction.ENTRY, OrderAction.ADD):
                raise ApprovalConflict("campaign cancellation cannot target protective orders")
            passive = self._effect_store.read_passive_order(order_id)
            if passive is not None:
                self._effect_store.cancel_passive_order(order_id, reason=request_id,
                    expected_version=passive.version, requested_at=now)
            else:
                self._effect_store.resume_entry_or_abandon(
                    order_id, now, lease, forced_reason=request_id)
        fresh = self._fresh_position(decision.position_id)
        if fresh is None or fresh.position_version != decision.position_version:
            return _HOLD
        if decision.action is ManageAction.ADD_PARTIAL:
            intent = pending.plan.add_intent
            if intent is None or intent.planned_add_leg_id != action.planned_add_leg_id:
                raise ApprovalConflict("campaign ADD has no matching normal intent")
            binding = batch.bindings.get(intent.manage_intent_id)
            if binding is None or binding.allocated_r <= 0:
                return _HOLD
            return _Outcome(added=self._execute_add(intent, pending.base_mark, lease, now,
                allocation_binding=binding, requested_quantity_cap=action.requested_quantity,
                campaign_dispatch_ref=dispatch_ref))
        if decision.action not in (ManageAction.PARTIAL_EXIT, ManageAction.FULL_EXIT, ManageAction.EXIT_ONLY):
            return _HOLD
        if decision.action is ManageAction.PARTIAL_EXIT:
            original = rebalance_bracket
            if (original is None or action.rebalance_bracket_digest != campaign_rebalance_bracket_digest(original)
                    or action.rebalance_bracket_version != original.version
                    or not original.usable(now, version=original.version, symbol=fresh.symbol)):
                return _HOLD
            current = self._campaign_rebalance_bracket(fresh.symbol, now, original.version)
            # current() wraps the same configured filters with its own read time.
            # Check both validity windows without renewing the original one.
            if current is None or any(getattr(current, field) != getattr(original, field)
                    for field in original.__dataclass_fields__ if field not in ("as_of", "expires_at")):
                return _HOLD
            quantity = action.requested_quantity
            if quantity is None or quantity <= 0 or original.quantize_quantity(quantity) != quantity:
                return _HOLD
        # Successful earlier fills change/close the physical parent and were
        # rejected above. A stop repair/tighten is not evidence that this exit
        # executed; it must never suppress a newly elected hard invalidation.
        builder = build_reduce_directive if decision.action is ManageAction.PARTIAL_EXIT else build_flatten_directive
        directive = builder(decision, pending.frame, issued_at=now, ttl_sec=self._protection_expiry.total_seconds())
        plan = replace(pending.plan, decision=decision, directive=directive, add_intent=None, cancel_resting=None,
                       suppressed_action=None)
        source = batch.demand_sources.get(decision.position_id)
        partial_floor = None
        if (source is not None and source.decision.action is ManageAction.PARTIAL_EXIT
                and source.decision.situation is not Situation.SIGNAL_DECAY
                and not is_playbook_decision(source.decision)):
            partial_floor = source.demand.desired_quantity
        return self._execute_plan(plan, fresh, pending.frame.mark_price, lease, now, snapshot=pending.snapshot,
            expected_protection_topology=self._expected_residual_protection_topology(plan, fresh, as_of=now),
            campaign_partial_floor=partial_floor, campaign_dispatch_ref=dispatch_ref)

    def _record_cash_observations(self, positions, now: datetime) -> None:
        """Observe after ALL positions execute; never issue an observation REST request.

        Observed public depth supplies its original levels and receipt clock.
        Missing depth is recorded as unavailable, not substituted with a mark/candle.
        """
        books = {}
        reader = getattr(self._book_source, "observed_depth", None)
        if not callable(reader):
            reader = getattr(self._book_source, "local_book_census", None)
        for position in positions:
            position_id = self._position_id(position)
            expectation = None
            try:
                if position.symbol not in books:
                    try:
                        depth = reader(position.symbol) if callable(reader) else None
                        if depth is not None:
                            depth = replace(depth, bids=depth.bids[:self._depth_limit],
                                            asks=depth.asks[:self._depth_limit])
                        books[position.symbol] = (
                            None if depth is None else self._shadow_book(position.symbol, depth)
                        )
                    except Exception:
                        logger.warning("cash path cached book unavailable symbol=%s",
                                       position.symbol, exc_info=True)
                        books[position.symbol] = None
                book = books[position.symbol]
                # Never backdate a cache read delivered during this tick to the tick-start clock.
                attempted_at = (
                    now if self._cash_observation_clock is None else self._cash_observation_clock()
                )
                observation_id = cash_path_digest([position_id, attempted_at.isoformat()])
                coordinator = self._cash_capture_coordinator
                if coordinator is not None:
                    expectation = coordinator.begin(
                        tick_id=f"cash:{attempted_at.isoformat()}", plane=CapturePlane.CASH_PATH,
                        source_store=self._effect_store.capture_source_store,
                        scope_key=observation_id, expected=1, expected_digest=observation_id,
                        opened_at=attempted_at, settle_after=attempted_at,
                    )
                receipt = self._effect_store.record_cash_observation(
                    position_id, attempted_at=attempted_at, book=book,
                    sampling_interval_seconds=self._cash_sample_interval_seconds,
                    taker_fee_rate=self._taker_fee_rate,
                    latency_adverse_move_bps=self._latency_adverse_move_bps,
                    capture_expectation=None if expectation is None else expectation.receipt_intent,
                )
                if receipt is not None and coordinator is not None:
                    coordinator.reconcile(receipt)
            except Exception:
                # ERROR, not WARNING: every raise here means this position's cash-path row was
                # NOT written, and the plane degrades silently — the live bot logged this same
                # line 146,636 times from 09-11 with ``position_cash_observations_v1`` empty
                # because a WARNING flood reads as noise. Still caught (manage/protection must
                # not depend on an observation plane), but loud enough to be found.
                logger.error("cash path observation NOT recorded position=%s (plane degraded)",
                             position_id, exc_info=True)
                if expectation is not None and self._cash_capture_coordinator is not None:
                    try:
                        self._cash_capture_coordinator.fail(
                            expectation.attempt_id, error_stage="cash_path_source_write_failed",
                            recorded_at=now,
                        )
                    except Exception:
                        logger.warning("cash path gap receipt failed position=%s",
                                       position_id, exc_info=True)

    # -- per position --------------------------------------------------------

    def _manage_position(
        self,
        position: OpenProtectedPosition,
        snapshots: Mapping[str, SymbolSnapshot],
        scenarios: Mapping[str, object],
        lease: OwnerLease,
        now: datetime,
        *,
        phases: PhaseStopwatch,
        campaign_plans: Optional[list[_PendingCampaignPlan]] = None,
    ) -> _Outcome:
        phases.mark("kill_authority")
        snapshot = snapshots.get(position.symbol)
        if snapshot is None:
            return _HOLD  # no coherent mark this tick — retried next tick
        # #7 구조확정 2 (탈출은 kill/게이트가 차단하지 않는다): read the exit-authority BEFORE the frame-age
        # gate. An operator manual flatten (CLI ``kill-manual`` — contract: flatten before the next manage
        # tick) is a risk-REDUCING FULL_EXIT that must fire even on a STALE/future frame; the frame-age
        # gate only guards risk-CHANGING evidence (rearm/reduce/ADD). Computed ONCE and threaded into the
        # frame below (no dual read, §3-J). A demanded flatten elects KILL_EXIT_REQUIRED → a P1 FULL_EXIT
        # (priority.py rank 0) that dominates every risk-increasing action, so bypassing the gate cannot
        # let a stale-evidence ADD/rearm through.
        # Slice-9 single authority read: derive the FULL flatten disposition once (exit_required +
        # manual origin + epoch + tripped_at) and thread it to the frame + the decision recorder — no
        # second ``flatten_epoch`` re-read (removes the clear/retrip TOCTOU that could attribute a
        # different epoch between the flatten decision and its provenance record, S2).
        kill_exit = self._kill_exit_decision(position.symbol, now)
        phases.mark("frame_gate")
        kill_exit_required = kill_exit is not None
        # Frame-age gate (layer parity with the watch tick's MANDATORY freshness triple): the manage
        # tick reads ``latest()`` — the freshest published frame — but a frame whose coherent watermark
        # is older than the mark-freshness bound is STALE (the mark field graded VALID at capture stays
        # VALID in the frozen snapshot, so ``_mark`` alone cannot catch a stale FRAME). Acting on stale
        # evidence (rearm/reduce/ADD) on a fast-moving symbol is unsafe, so HOLD and retry next tick.
        # Dormant when unwired (pre-existing reduce/protect-only callers) — byte-identical prior path.
        # Frame-age classification. ``unfresh`` = a future (negative age, coherent watermark LEADS the
        # decision clock — a clock skew / mis-published frame) OR a stale (age past the transport bound)
        # frame. Symmetric with ``snapshot_registry.current()`` (coherent_watermark <= watermark): the
        # manage tick reads ``latest()`` (no future-frame filter), so acting on such a frame consumes
        # evidence from the FUTURE of the decision (a lookahead) or from stale evidence.
        skip_state_mutation = False
        if self._mark_freshness_policy is not None:
            frame_age = (now - snapshot.coherent_watermark).total_seconds()
            unfresh_future = frame_age < 0.0
            unfresh_stale = (
                frame_age > self._mark_freshness_policy.max_transport_age_seconds
            )
            if unfresh_future or unfresh_stale:
                if not kill_exit_required:
                    # A risk-CHANGING decision (rearm/reduce/ADD) must not act on unfresh evidence.
                    if unfresh_future:
                        logger.info(
                            "manage hold (future frame) position=%s frame_age=%.1fs",
                            self._position_id(position),
                            frame_age,
                        )
                    else:
                        logger.info(
                            "manage hold (stale frame) position=%s frame_age=%.1fs bound=%.1fs",
                            self._position_id(position),
                            frame_age,
                            self._mark_freshness_policy.max_transport_age_seconds,
                        )
                    return _HOLD
                # METRIC-origin flatten on an unfresh frame -> HOLD the EXECUTION for one tick
                # (2026-07-27, S1). The kill TRIP itself is untouched and stays fail-closed: the kill
                # tick may compute equity/drawdown/daily_pnl from a last-good mark up to
                # ``DEFAULT_MARK_HOLD_MAX_AGE_SECONDS`` (900s) old (risk/portfolio_reducer.py), which is
                # right for BLOCKING entries but became load-bearing the moment a financial axis gained
                # the power to LIQUIDATE the book: a 900s-stale mark could market-out every position.
                # So the trip blocks entries as before, and only the EXECUTION waits for evidence that
                # is fresh under the SAME 90s mark-freshness contract the entry lane uses (this
                # ``_mark_freshness_policy``, derived from the builder mark requirement — no new dial,
                # no second freshness standard).
                #   RELEASE PATH (the thing "푸는 경로 없는 차단" keeps costing us): none is needed —
                #   this is a per-tick deferral, not a latch. The very next manage tick that carries a
                #   fresh frame flattens. Meanwhile the mechanical floor is intact: entries stay blocked
                #   by the kill, the protective STOP stays armed, and the exit lane still triggers it.
                #   NO TIME CAP, DELIBERATELY (판정 2026-07-27, S1 accepted-as-designed): a cap that
                #   force-executes after N seconds of staleness would be a REGRESSION here, not a
                #   safety net. This is a PAPER-SHADOW venue: every fill is priced from the same public
                #   book the frame comes from, so if the feed is dead there is no price to flatten at —
                #   forcing the exit would just re-introduce the "liquidate on a 900s-stale mark"
                #   defect this gate exists to stop, and a sustained feed gap already escalates to a
                #   durable ``reducer:`` kill on its own timer (app/ticks). ⚠️ RE-EXAMINE IF WE EVER
                #   LEAVE PAPER: on a real venue the resting STOP executes independently of our
                #   process, so an unbounded deferral there would mean the exchange (not us) decides
                #   the exit — that trade-off changes, and this comment is the trigger to revisit it.
                #   LIMIT (§3-N, stated so no one over-trusts it): this gates on THIS tick's frame age,
                #   which is the freshness of the mark the flatten would be priced on — it is NOT a
                #   direct read of how stale the mark that TRIPPED the kill was (the authority stores no
                #   mark age). Both marks come from the same snapshot registry, so a feed gap that makes
                #   one stale makes the other stale too, but a kill tripped on a stale mark and executed
                #   on a fresh one still executes (correctly: the fresh frame is real evidence).
                # ``manual:`` is EXEMPT — an operator's explicit command is executed unconditionally
                # (건의 2026-07-20 contract: flatten before the next manage tick), so that lane is
                # byte-identical to before.
                if not kill_exit.manual_origin:
                    logger.warning(
                        "manage kill-exit flatten deferred (unfresh frame, metric origin) "
                        "position=%s reason=%s frame_age=%.1fs bound=%.1fs",
                        self._position_id(position),
                        kill_exit.reason,
                        frame_age,
                        self._mark_freshness_policy.max_transport_age_seconds,
                    )
                    return _HOLD
                # A demanded operator flatten (KILL_EXIT_REQUIRED) is a risk-REDUCING safety path that
                # must still fire even on an unfresh frame (구조확정 2). But this frame's mark is NOT
                # point-in-time evidence for the decision clock, so it must never mutate the durable
                # MFE high-water or the funding accrual ledgers (a PIT lookahead into a future/stale
                # mark, recorded at the current observed_at). Flatten ONLY; skip the state mutations.
                skip_state_mutation = True
                logger.info(
                    "manage kill-exit on unfresh frame (MFE/funding mutation skipped) "
                    "position=%s frame_age=%.1fs",
                    self._position_id(position),
                    frame_age,
                )
        # LIVE DECISION FRAME (2026-09-05, ``observe/live_frame``) — applied AFTER the frame-age gate
        # above, deliberately: the gate judges whether the REST evidence this frame carries (closed
        # bars, regime, flow, funding) is fresh enough to act on; a fresh quote cannot make a dead
        # REST feed acceptable, so it must not be able to pass that gate. Once the base frame is
        # admitted, the price the position is judged on becomes the stream plane's <=1s mid when it
        # is fresher than the snapshot mark, with the frame clock advanced to the quote's own event
        # (PIT-honest: ``observed_at`` moves WITH the price, so the decision record's ``available_at``
        # never backdates post-watermark knowledge — the release path ``_live_price`` names).
        # No seam / no fresher quote = the snapshot is judged exactly as before.
        # The scan snapshot's OWN mark is kept beside the judged price: the two MEASUREMENTS whose
        # definition is "the frame mark vs the executing book" — the kill-exit valuation's ``drift_r``
        # (``manage/kill_counterfactual``) and the shadow ADD fill's ``slippage_bps`` reference — stay
        # on the premiumIndex mark, so their durable series keep one meaning across live and non-live
        # ticks (2026-09-05 safety REFUTE S1-2 / S2-7). Judgment uses the live frame; measurement of
        # "how far did the market move since the frame" keeps the frame it was defined against.
        base_mark = self._mark(snapshot)
        snapshot = self._live_snapshot(snapshot, now)
        mark = self._mark(snapshot)
        if mark is None:
            return _HOLD  # mark not valid — cannot classify safely
        if base_mark is None:
            base_mark = mark
        # Persist the coherent mark into THIS position's durable favorable high-water mark (42i-a
        # MFE ledger), scoped by position_id, BEFORE frame assembly so a peak reached this tick
        # survives a later lower mark (and never bleeds into a co-symbol position). Skipped on an
        # unfresh kill-exit frame (B: the future/stale mark must not enter the MFE ledger).
        phases.mark("position_marks")
        if not skip_state_mutation:
            self._effect_store.note_position_mark(self._position_id(position), mark)
            # SYMMETRY WITH THE LOSS SIDE (2026-08-11). The mark alone made this peak a ~45s POINT
            # SAMPLE (its only producer is the scan publish, ``app/scan.py``), while the protective
            # stop is resolved against the CONTINUOUS path — ``execute/shadow.py`` fires it on a
            # closed bar's low/high, so any wick inside the bar realises the loss. Measuring the two
            # sides on different price paths biases every trail: ``max_favorable_r`` gates the proof
            # bar the trail needs, so profit protection was systematically LATE relative to loss
            # realisation, and a favorable excursion that happened between two scans simply never
            # existed. Folding the same closed bars' favorable extreme in removes that asymmetry —
            # it is not a lookahead: these are the identical watermark-truncated confirmed bars the
            # stop lane resolves against (``SymbolSnapshot`` admits closed bars only), so both sides
            # now read one price path with one PIT provenance.
            favorable_extreme = self._closed_favorable_extreme(snapshot, position)
            if favorable_extreme is not None:
                self._effect_store.note_position_mark(
                    self._position_id(position), favorable_extreme
                )
        # Slice-5 perpetual-funding accrual: settle any 8h funding boundary this open position has
        # crossed since the last tick, from the SAME coherent mark + the current VALID funding rate
        # (computed ONCE here and reused for the disqualifier input below — no dual read, §3-J). A
        # missing funding rate this tick defers accrual (the store is idempotent per boundary, so a
        # later tick with a valid rate settles it exactly once). Fail-soft: a funding-accrual error
        # must never abort the manage tick for this position. Accrual is a durable state mutation, so
        # it too is skipped on an unfresh kill-exit frame (B) — the field is still READ (not a
        # mutation) so the disqualifier input below is unchanged.
        funding_rate = self._valid_field_value(snapshot, FUNDING_FIELD)
        exact_funding = tuple(
            fact
            for fact in snapshot.funding_settlements
            if position.first_fill_at is not None
            and fact.settlement_at >= position.first_fill_at
        )
        if exact_funding and not skip_state_mutation:
            funding_capture = self._execution_capture.begin_funding(
                self._position_id(position),
                exact_funding,
                as_of=now,
            )
            try:
                self._effect_store.accrue_exact_position_funding(
                    self._position_id(position),
                    settlements=exact_funding,
                    now=now,
                    capture_expectations=funding_capture.intents,
                )
            except Exception:  # pragma: no cover - defensive; accrual never breaks a tick
                self._execution_capture.fail(
                    funding_capture, stage="manage_funding_source_write_failed"
                )
                logger.exception(
                    "funding accrual failed position=%s", self._position_id(position)
                )
            else:
                self._execution_capture.reconcile(funding_capture)
        favorable_r, max_favorable_r = self._favorable_r_pair(position, mark)
        phases.mark("frame_assemble")
        frame = self._assemble_frame(
            position,
            snapshot,
            mark,
            scenarios,
            now,
            kill_exit_required=kill_exit_required,
            kill_exit_manual_origin=(kill_exit.manual_origin if kill_exit is not None else False),
        )
        # B4: the symbol-agnostic O6 macro read, PIT-gated to THIS frame's watermark (frame.observed_at
        # == the decision's available_at), not wall-clock now — so a macro-influenced action can never
        # be journaled as available before the macro that shaped it (PIT-availability discipline). None
        # when the holder is absent / the context is stale or resolved after the watermark.
        phases.mark("macro_context")
        macro_context = self._latest_macro_context(frame.observed_at)
        # Build the real level book once (from the SAME published coherent snapshot the scan
        # produced, via the shared config SSOT) and reuse it for BOTH the soft-conviction evidence
        # and the payoff/trail routes a later slice reaches — one build per position, no dual book.
        # Cross-lane TF dependency (latent): the payoff trail consumes ``_closed_candles`` (M3) for
        # its ATR/swing while the soft evidence reads HTF (H1) candles + this VPVR book; if the M3
        # window is not fetched the trail silently abstains (a valid fail-safe, but the reason lives
        # in the fetch config, not here).
        phases.mark("level_book")
        level_book = self._level_book(snapshot)
        phases.mark("group_evidence")
        # Build the soft-group evidence ONCE and feed it to BOTH the conviction synthesizer and the
        # 42i-d soft-fact momentum/structure inputs — one computation, no dual read (§3-J). The
        # regime pair is the coherent snapshot's live regime vs the position's birth regime, and
        # ``bars_held`` gates the breakeven move.
        evidence = build_group_evidence(
            frame,
            snapshot.fields,
            snapshot.candles,
            level_book,
            self._evidence_config,
        )
        # S2 charter F7: the group weights follow THIS position's thesis (a fade is argued from
        # structure, a burst from momentum). The per-thesis multipliers are empty until 09 IC measures
        # them, so this resolves to the book weights and the blend is byte-identical — the seam exists so
        # the reweight has one home instead of being unreachable. No charter (legacy row / no declared
        # thesis) -> the book weights too.
        frame_charter = frame.position.charter
        conviction = synthesize_conviction(
            evidence,
            thesis_group_weights(
                None if frame_charter is None else frame_charter.thesis_kind
            ),
        )
        # 42i-e: the scenario's DECLARED thesis disqualifiers + the positioning reads their
        # (regime/positioning) predicates evaluate. ``stored`` is the live scenario (now surfaced
        # past expiry via the protected-scenario join above); an absent one leaves the labels empty
        # so the disqualifier lane abstains. Positioning fields are read with the SAME VALID/finite
        # gate as the mark, so a STALE/MISSING field -> None -> the predicate abstains (결측=발화 없음).
        stored = scenarios.get(position.scenario_id)
        declared_disqualifiers = self._declared_disqualifiers(stored)
        # 42i-f/g P5 add inputs. ``planned_add_leg`` = the scenario's ADD-role leg only when it is NOT
        # durably consumed by a filled 08 ADD (batch-2 durable SSOT — ``filled_add_rung_ids``); a
        # re-approval cell_key keyed on the CURRENT regime; and the real durable unknown-order count.
        planned_add_leg = self._planned_add_leg(
            stored,
            position,
            frame.frame_id,
            # S5 (F5 판정 1): a chartered position's pyramid draws from the UNIFIED family budget.
            unit_budget=effective_add_unit_budget(frame.position.charter),
        )
        phases.mark("add_inputs")
        has_unknown_orders = self._unknown_orders_for(position)
        add_cell_key = self._add_cell_key(stored, snapshot, position.position_side)
        # P2-M6 ③: the symbol's FRESH scenario reads. Derived from the SAME ``scenarios`` map this tick
        # already read (no second store query, no second availability clock), minus the position's own
        # birth scenario. ``consumed_secondary_ids`` reuses the SAME durable consumption set the ladder
        # lane reads (``filled_add_rung_ids`` — a filled secondary ADD records its
        # ``secondary:<scenario_id>`` rung there), so one SSOT decides "already spent" for every add
        # family.
        secondary_reads = self._secondary_reads(scenarios, position)
        consumed_secondary_ids = self._effect_store.filled_add_rung_ids(
            position.scenario_id,
            position.leg_id,
            position.symbol,
            position.position_side,
        )
        # M10: the lifecycle's durable process inputs (prior / in-flight exit / fill grace) + the
        # pending effect's provenance. ``bars_held`` is computed ONCE here and shared by the fill-grace
        # read and the soft-fact input below (one source — the two can never disagree).
        bars_held = self._bars_held(position, snapshot)
        lifecycle_pending, outlook_prior_revision = self._lifecycle_pending(
            position,
            frame_id=frame.frame_id,
            observed_at=frame.observed_at,
            now=now,
            bars_held=bars_held,
            has_unknown_orders=has_unknown_orders,
            lease=lease,
        )
        # S8: the arrival census is read BEFORE the tick (it is now a decision input, not only the
        # journal's) and the SAME read is reused for the decision record below — one read per tick.
        phases.mark("flow_reads")
        signal_census = self._signal_flow_census(
            frame, regime=snapshot.market_conditions.primary_regime.value
        )
        signal_excess = self._signal_flow_excess_read(
            frame,
            signal_census,
            snapshot.market_conditions.primary_regime.value,
        )
        # P2-D0/DC1: read the flow plane exactly once.  The same frozen object drives the pure
        # classifiers and the durable context; a post-decision re-read would be lookahead.
        flow_reads = self._flow_reads(position.symbol, frame.observed_at)
        phases.mark("decide")
        plan = run_manage_tick(
            frame,
            candles=self._closed_candles(snapshot),
            level_book=level_book,
            conviction=conviction,
            config=self._payoff_config,
            now=now,
            signal_flow_excess=signal_excess,
            outlook_prior_revision=outlook_prior_revision,
            # 채점 모드(기본 LATTICE = 라이브). PLAYBOOK_ONLY 면 격자의 재량 액션이 이 틱에서
            # 집행되지 않고 사유와 함께 기록된다 — 억제 판정은 순수 08 계층이 소유한다.
            manage_mode=self._manage_mode,
            semantic_replay_code_digest=self._semantic_replay_code_digest,
            directive_ttl_sec=self._protection_expiry.total_seconds(),
            favorable_r=favorable_r,
            max_favorable_r=max_favorable_r,
            momentum_value=_group_value(evidence, ConvictionGroup.MOMENTUM),
            structure_value=_group_value(evidence, ConvictionGroup.STRUCTURE),
            current_regime=snapshot.market_conditions.primary_regime,
            # 42i-d: the position's BIRTH regime is the entry order's CellKey.regime
            # (``snapshot.market_conditions.primary_regime.value`` at open — the SAME source as
            # current_regime), joined onto OpenProtectedPosition from the immutable entry order fact
            # and mapped back to the enum. A legacy/absent stamp -> None -> REGIME_TRANSITION
            # abstains (판정 불가) rather than firing on a fabricated regime.
            birth_regime=_regime_from_stored(position.birth_regime),
            bars_held=bars_held,
            soft_config=self._soft_config,
            declared_disqualifiers=declared_disqualifiers,
            funding_rate=funding_rate,
            long_short_ratio=self._valid_field_value(snapshot, _LSR_FIELD),
            crowd_divergence_z=self._valid_field_value(
                snapshot, CROWD_TOP_DIVERGENCE_Z_FIELD
            ),
            # 2026-09-05: the symbol's own HTF structure (the SAME organ the market view reads for the
            # BTC anchor), reduced from the coherent frame's closed-bar trend facts — never a forming
            # bar, never re-derived here. None when the frame carries no H1/H4 trend facts or the stack
            # is ambiguous, so the HTF-flipped disqualifiers abstain rather than guess.
            h1_structure=held_structure_direction(snapshot.trend_facts.get(Timeframe.H1)),
            h4_structure=held_structure_direction(snapshot.trend_facts.get(Timeframe.H4)),
            h1_separation_atr=self._h1_separation_atr(snapshot),
            disqualifier_config=self._disqualifier_config,
            # 42i-h P2 detectors. ``htf_candles`` (REVERSAL category (1) pattern+volume) is the live
            # HTF series; ``momentum_value`` above is reused for category (2). ``flow_reads`` now comes
            # from the durable flow-observation history reader (the follow-up producer slice): it
            # derives the rolling 1h-ΔOI z, 1h price return, taker ratio z + run, and funding percentile
            # at THIS frame's watermark. Per-statistic min-n gating: a thin history yields None for
            # that read only. LIVE STATUS (lead probe 2026-07-26): ADVERSE has fired 102x in the
            # decision journal — the flow stats are past min-n; REVERSAL 0x so far (which of its
            # non-flow categories was missing is unmeasured — see manage/flow_facts.py module doc).
            htf_candles=snapshot.candles.get(self._reversal_htf_timeframe, ()),
            flow_reads=flow_reads,
            reversal_config=self._reversal_config,
            adverse_flow_config=self._adverse_flow_config,
            planned_add_leg=planned_add_leg,
            has_unknown_orders=has_unknown_orders,
            lifecycle_pending=lifecycle_pending,
            cell_key=add_cell_key,
            add_config=self._add_config,
            # B4: the symbol-agnostic O6 macro read (None when the holder is absent/stale) + the
            # weight/floor SSOT. run_manage_tick emits the MACRO_FAVORABLE_HOLD fact and, for a
            # side aligned with a favorable read, extends the trail-and-hold seam past the profit
            # line down to the bounded hold_floor_r. None → byte-identical to the pre-B4 tick.
            macro_context=macro_context,
            risk_score_config=self._risk_score_config,
            # C6: the tuned manage configs (defaults when no dial is set → byte-identical).
            signal_exit_config=self._signal_exit_config,
            profit_barrier_config=self._profit_barrier_config,
            # P2-M6 ①②: SAME-relation support + its own add geometry/leg. Empty reads (a symbol with
            # no other live scenario) => every secondary read abstains => byte-identical tick.
            secondary_reads=secondary_reads,
            correlation_clusters=self._correlation_clusters,
            consumed_secondary_ids=consumed_secondary_ids,
            # ADD-1 S1: the SECONDARY family's per-(position, frame) latch, read here (the app owns the
            # in-process latch) and applied by the pure service to the PERMISSION only — the support
            # FACT still fires, so the journal keeps an honest denominator for the lane.
            secondary_add_latched=self._add_frame_latched(
                self._position_id(position), SECONDARY_LEG_PREFIX, frame.frame_id
            ),
        )
        if self._playbook is not None:
            # Replay Lab bundle seam (R1-6): the strategy's declarative manual overlays the plan the
            # 08 lattice just produced — the ONE point where a step can act, before the plan is
            # journalled, recorded and executed (so the manual's decision is what all three see, with
            # no second execution path). It only ADDS an action to a tick the lattice left idle: a
            # plan that already carries a directive / add / rung-retirement, or a kill-demanded
            # flatten, is returned untouched (manage/playbook.overlay_playbook owns that contract, and
            # the no-retreat invariant, since it assembles through the SAME directive builders).
            overlay_input_json = replay_payload_json(
                {
                    "frame": frame,
                    "playbook": self._playbook,
                    "favorable_r": favorable_r,
                    "max_favorable_r": max_favorable_r,
                    "now": now,
                    "directive_ttl_sec": self._protection_expiry.total_seconds(),
                }
            )
            plan = overlay_playbook(
                plan,
                frame,
                self._playbook,
                favorable_r=favorable_r,
                max_favorable_r=max_favorable_r,
                now=now,
                directive_ttl_sec=self._protection_expiry.total_seconds(),
            )
            plan = replace(
                plan,
                semantic_replay_overlay_kind="playbook",
                semantic_replay_overlay_input_json=overlay_input_json,
            )
        phases.mark("post_decide")
        for entry in plan.journal_entries:
            logger.info(
                "manage decision position=%s situation=%s action=%s route=%s reason=%s",
                entry.position_id,
                entry.situation,
                entry.action,
                entry.route,
                entry.reason,
            )
        expected_protection_topology = self._expected_residual_protection_topology(
            plan,
            position,
            as_of=frame.observed_at,
        )
        # S8: the census IS a decision input now — it was read ONCE above (before ``run_manage_tick``)
        # and that same read feeds both the tick and this record (no second read = no intra-tick
        # drift between what was judged and what is journalled). The WRITE stays deliberately
        # downstream of execution (see ``_record_signal_arrivals`` past ``_execute_plan``) — a WAL
        # reader never waits on a lock, whereas a write to this DB in front of a risk-REDUCING
        # action could (측정은 실행 앞을 막지 않는다).
        # M9-a/M9-b: durably record the ELECTED decision (content SSOT) + a point-in-time 09 reference
        # event (index) alongside the logger line — fail-soft (never aborts the tick, never silent).
        phases.mark("record_decision")
        self._record_decision(
            plan,
            frame,
            favorable_r,
            max_favorable_r,
            kill_exit,
            evaluated_at=now,
            # DC1 output did not exist at the market watermark/capture alone. ``now`` is this
            # manage evaluation's injected knowledge clock; max with the snapshot receipt prevents
            # either input or computed lattice from being backdated. A same-frame later re-tick is
            # normalized by the journal to the already-committed earliest availability only when
            # every semantic context field is identical.
            context_available_at=max(now, snapshot.captured_at),
            pending=lifecycle_pending,
            # P2-D0-c: WHOSE position this decision managed (birth weapon/regime/side/style). Stamped
            # here because the ``scenarios`` join that used to answer it is reaped — without it a loss
            # cannot be attributed to a weapon after the fact.
            cell_key=self._birth_cell_key(stored, position),
            # S7: what the strategy layer was saying about this symbol while the decision was taken
            # (None when the plane could not measure -> the record is byte-identical to a pre-slice one).
            signal_flow=signal_census,
            # S8: the judgment that census fed this tick + the λ̂ expectations it was judged against —
            # the ONLY durable trace of the excess seam (검수 S2: the expectation is not
            # reconstructible post-hoc from the run-compressed plane).
            signal_flow_excess=signal_excess,
            # S9/S10 (safety S2-c): the COMPOSED outlook only — a no_evidence tick journals no
            # outlook keys at all (its 0.0 is a fallback marker, not a judgment; labelling it
            # "judged 0.0" would contaminate the 09 IC reweight cohort). Chartered-but-keyless
            # rows ARE that fallback cohort — the charter keys on the row disambiguate them from
            # the charter-less cohort.
            outlook=(
                plan.outlook
                if plan.outlook is not None and plan.outlook.reason == "composed"
                else None
            ),
            conviction=conviction,
            group_evidence=evidence,
            flow_reads=flow_reads,
            expected_protection_topology=expected_protection_topology,
        )
        phases.mark("conformance_fold")
        # S9: fold this tick's conformance into the durable trough (monotone MIN — the
        # ``peak_favorable_price`` twin: idempotent, crash-safe, never rewinds). "그림에서 한 번
        # 크게 벗어났다"는 회복 후에도 관리에 남는다(§6.3) — reader = 차기 슬라이스(S11)의 add
        # 점화 보수화(미배선, 정직 표기); 오늘의 소비자는 이 durable 컬럼 + 저널 코호트뿐.
        # composed-only (grok S2: a ``no_evidence`` 0.0 would seed the monotone MIN forever — 결측은
        # 중립이지 worst extremum 이 아니다) and never on a stale-frame kill lane (safety S2: the
        # ``skip_state_mutation`` gate that already protects the MFE peak — a stale conformance
        # would poison an unrewindable trough). ``_position_id`` is the id SSOT (S0 봉합:
        # OpenProtectedPosition carries no ``position_id`` attribute — the previous form raised in
        # the call AND again in its own except handler, aborting the protective tick).
        if (
            plan.outlook is not None
            and plan.outlook.reason == "composed"
            and not skip_state_mutation
        ):
            position_key = self._position_id(position)
            try:
                self._effect_store.note_conformance_trough(
                    position_key, plan.outlook.conformance
                )
            except Exception:  # an instrument never aborts a protective tick
                logger.warning(
                    "conformance trough fold failed (fail-soft) position=%s",
                    position_key,
                    exc_info=True,
                )
        phases.mark("execute_plan")
        # Urgent exits and protection execute before the joint book capture.
        # Ordinary elected reductions become immutable absolute desired sources;
        # the same existing effect lane executes their reconciled Q/I/R delta.
        # LEGACY PARENTS ARE NOT DEFERRABLE (astra A5, 2026-09-13). Deferring an ordinary
        # reduction hands it to the campaign lane — but that lane SKIPS every parent with no
        # campaign inventory layer (``_execute_joint_campaign_plans`` filters them out before
        # any allocation work), and a pre-ledger parent never acquires one. So for such a
        # parent the deferral was not "execute later", it was a PERMANENT SKIP: the reduction
        # this tick elected was simply never executed, on this tick or any other, and the only
        # trace was a durable receipt saying the parent is outside the campaign lane. The live
        # BTCUSDT legacy short has been in exactly that state.
        #
        # The root cause is the deferral's own premise ("every parent reaches the campaign
        # lane"), so the fix is to stop asserting it here rather than to add a second, parallel
        # execution path: a parent with no campaign relationship keeps the PRE-CAMPAIGN lane it
        # already has (``_execute_plan`` below, the same lane that runs when the campaign
        # allocator is not wired at all), which is a real execution, not a deferral.
        # ``parent_has_campaign_layers`` is the same cheap indexed probe the campaign batch
        # uses, and the verdict travels on the pending plan below so the two sites read ONE
        # fact instead of two probes that can disagree.
        # The probe is evaluated ONLY on a tick that would otherwise defer — i.e. one that has
        # actually elected an ordinary reduce/flatten — so the steady-state manage tick adds no
        # store read at all (the campaign batch keeps doing its own probe for every other plan,
        # exactly as before). Manage-tick latency is a measured live failure mode here
        # (4.5~8.9s -> 2.1s, 888e6a10), so this stays paid only where it changes an outcome.
        would_defer = defers_ordinary_reduction(
            campaign_lane=campaign_plans is not None and self._campaign_allocator is not None,
            directive=plan.directive,
            priority=plan.decision.priority,
        )
        legacy_uncampaigned = None
        legacy_probe_failed = False
        if would_defer:
            try:
                legacy_uncampaigned = not self._effect_store.parent_has_campaign_layers(
                    self._position_id(position)
                )
            except Exception:  # noqa: BLE001 — see the fail-direction note below
                # FAIL TOWARD EXECUTION (safety REFUTE S1-2, 2026-09-13). The first cut treated an
                # unreadable probe as "campaigned", i.e. it DEFERRED — and the campaign batch then
                # ran its own probe, found a genuinely legacy parent and dropped the plan, so the
                # elected reduction executed nowhere and repeated every tick the fault lasted. That
                # is the permanent skip this change exists to remove, re-entered through the error
                # path (and store-lock contention is a MEASURED live mode here, 2026-07-25). The
                # unknown verdict for a risk-REDUCING action must therefore be "execute it now on
                # the pre-campaign lane": the worst case is a campaigned parent reducing through
                # the lane it used before the campaign ledger existed, which is a real, bounded,
                # risk-reducing execution rather than a silent no-op.
                logger.warning(
                    "campaign layer probe failed position=%s — the elected reduction executes on "
                    "the pre-campaign lane rather than being deferred into a lane that may skip it",
                    self._position_id(position), exc_info=True,
                )
                legacy_uncampaigned = True
                # ...but a FAILED READ IS NOT AN ATTRIBUTION (astra A7d S2). U3d handed this
                # verdict on to the campaign batch, which wrote a PERMANENT legacy receipt for a
                # genuinely campaigned parent whose first lookup happened to hit an
                # OperationalError — and the receipt outlived the fault. The execution decision
                # (reduce now, on the pre-campaign lane) is kept exactly as it was; what is
                # withheld is the durable CLAIM about this parent, which the next tick re-probes.
                legacy_probe_failed = True
            if legacy_uncampaigned:
                logger.info(
                    "legacy uncampaigned parent: ordinary %s executed on the pre-campaign lane "
                    "(no campaign inventory layer to defer into) position=%s",
                    type(plan.directive).__name__, self._position_id(position),
                )
        deferred_reduction = would_defer and legacy_uncampaigned is False
        outcome = _Outcome() if deferred_reduction else self._execute_plan(
            plan,
            position,
            mark,
            lease,
            now,
            snapshot=snapshot,
            expected_protection_topology=expected_protection_topology,
        )
        # P2-KX kill-exit evidence lane: price THIS position's kill-demanded flatten on executable
        # book + fee + latency and record it point-in-time. Orthogonal to the directive, fail-soft,
        # deduped per (reason, position, kill epoch).
        #
        # ORDERING (S0 — 측정은 실행 앞을 막지 않는다): BOTH lanes (real flatten AND the dormant
        # would-flatten counterfactual) record only HERE, after the tick's directive has executed. The
        # valuation does a LIVE public depth GET (up to the transport's 10s timeout) plus a durable
        # ledger write; sitting in front of ``_execute_plan`` that is pure latency added to whatever
        # risk-REDUCING action this tick elected. The first revision moved only the flatten lane and
        # left the observe lane in front, on the reasoning that "an observed kill flattens nothing" —
        # WRONG (codex REFUTE 2026-07-27): a dormant ``drawdown:`` kill does not stop the SAME tick
        # from electing a liquidation-imminent exit, a structural full-exit or a stop tighten, and the
        # exit/manage lanes share one reducer executor, so the delay spread account-wide. Measuring
        # must never delay execution, whatever the kill's own disposition is.
        #
        # ``position`` is this tick's immutable pre-exit snapshot, so the recorded size is still the
        # size the kill demanded; only the BOOK is read later (its own ``as_of`` rides the payload and
        # anchors the record's availability, so the later read can never present as earlier knowledge).
        # ``outcome`` decides whether a flatten demand actually became a flatten — see
        # ``_kill_exit_estimate_case``.
        phases.mark("kill_estimate")
        # Measured against the SCAN mark (the definition ``drift_r`` states — see ``base_mark`` above),
        # with the favorable-R re-read at that same mark so the payload's ``mark`` / ``favorable_r`` /
        # ``mark_only_net_r`` stay one quantity.
        base_favorable_r = (
            favorable_r
            if base_mark == mark
            else _favorable_r(
                position.position_side,
                base_mark,
                position.average_entry_price,
                position.initial_risk_cash,
                position.initial_quantity,
            )
        )
        self._record_kill_exit_estimate(
            position, frame, base_mark, base_favorable_r, kill_exit, now, outcome
        )
        # Then the AUGMENTATION ADD lane (42i-g), if the plan assembled one. It is orthogonal to the
        # protective directive (a Turtle tighten+add tick carries both): a *risk increase* through the
        # full 06 re-approval + 07 submit -> shadow fill -> ADD-parented protective re-arm. The 08 ADD
        # never bypasses 06 (kill/blended-buffer/protection-debt all re-checked there). Re-read the
        # position AFTER the directive so the ADD sees the post-tighten stop (Turtle: raise then add).
        phases.mark("add_lane")
        if plan.add_intent is not None:
            # ADD-1 S1: latch the SECONDARY family on this frame as soon as its permission became an
            # intent — the same set-point the pyramid uses (permission issued, not fill observed), so a
            # 06 refusal cannot be retried on the SAME frozen frame with the NEXT fresh scenario id.
            # Keyed off the intent's rung namespace, which is the family identity itself.
            if plan.add_intent.planned_add_leg_id.startswith(f"{SECONDARY_LEG_PREFIX}:"):
                self._latch_add_frame(
                    self._position_id(position), SECONDARY_LEG_PREFIX, frame.frame_id
                )
            # ``base_mark``: the shadow fill's ``slippage_bps`` reference keeps its pre-live definition
            # (fill vs the scan mark) — a same-book quote mid would collapse it toward the half-spread
            # with no basis marker on the fill row (safety REFUTE S2-7). The ADD's GEOMETRY and
            # permission were already judged on the live frame inside ``run_manage_tick``.
            if campaign_plans is None and self._execute_add(plan.add_intent, base_mark, lease, now):
                outcome = replace(outcome, added=True)
        # 42j-b COMPANION CANCEL_RESTING: retire the planned add rung durably when its thesis was
        # invalidated this tick (the position is NOT being fully flattened — a flatten reaps the
        # scenario). Orthogonal to the protective directive; never co-fires with an ADD (the <=P2 gate
        # blocked add production). A no-op if the rung is already gone/retired (idempotent).
        if plan.cancel_resting is not None:
            self._execute_cancel_resting(plan.cancel_resting, now)
        # S7 SignalFlow WRITE (계측 전용). Downstream of every effect for the ordering reason above: this
        # is the only write this lane adds to the runtime DB, and that DB's write lock is exactly what
        # the protective/exit path needs (contention on it is a MEASURED live failure mode —
        # 2026-07-25 database-is-locked). A tick that FLATTENED skips it: the position row is gone, so
        # its arrivals would be born orphaned (the reaper would clear them, but writing them is pointless).
        phases.mark("signal_arrivals")
        if not outcome.flattened:
            self._record_signal_arrivals(frame, secondary_reads)
        if campaign_plans is not None:
            source_digest = None
            if self._campaign_allocator is not None:
                try:
                    source_digest = self._campaign_evidence_digest(snapshot, flow_reads, macro_context)
                except Exception:
                    logger.exception("campaign source evidence unavailable position=%s", self._position_id(position))
            campaign_plans.append(_PendingCampaignPlan(position, plan, frame, base_mark, snapshot,
                                                       source_digest, deferred_reduction,
                                                       legacy_uncampaigned, legacy_probe_failed))
        return outcome

    def _campaign_evidence_digest(self, snapshot, flow_reads, macro_context):
        """Market inputs can renew evidence; polling clocks and own fills cannot.

        Closed candle identities are actual market events. Field receipts, frame
        IDs and position/target revisions are outside this digest. The complete
        timed normal inputs remain in the existing decision journal.
        """
        fields = {name: (self._valid_field_value(snapshot, name),
                         None if name not in snapshot.fields else snapshot.fields[name].meta.quality)
                  for name in (MARK_FIELD, FUNDING_FIELD, _LSR_FIELD, CROWD_TOP_DIVERGENCE_Z_FIELD)}
        flow = {name: getattr(flow_reads, name) for name in (
            "oi_delta_z", "price_change_frac", "taker_ratio_z", "taker_ratio_run_signed", "funding_pct_rank")}
        payload = dict(symbol=snapshot.symbol, fields=fields, candles=self._closed_candles(snapshot),
            htf_candles=snapshot.candles.get(self._reversal_htf_timeframe, ()),
            regime=snapshot.market_conditions.primary_regime, flow=flow,
            macro_score=synthesize_risk_score(None if macro_context is None else macro_context.us_market,
                                              self._risk_score_config))
        return hashlib.sha256(replay_payload_json(payload).encode()).hexdigest()

    def _record_decision(
        self,
        plan: ManageTickPlan,
        frame: ManageFrame,
        favorable_r: Optional[float],
        max_favorable_r: Optional[float],
        kill_exit: Optional["KillExitFlatten"] = None,
        evaluated_at: Optional[datetime] = None,
        context_available_at: Optional[datetime] = None,
        pending: Optional[LifecyclePendingFacts] = None,
        cell_key: Optional[CellKey] = None,
        signal_flow: Optional[SignalFlowCensus] = None,
        signal_flow_excess: Optional["SignalFlowExcess"] = None,
        outlook: Optional["PositionOutlook"] = None,
        conviction: Optional["Conviction"] = None,
        group_evidence: Optional[Mapping[ConvictionGroup, GroupEvidence]] = None,
        flow_reads: Optional[FlowReads] = None,
        expected_protection_topology: Optional[
            Tuple[ProtectionExpectationV1, ...]
        ] = None,
    ) -> None:
        """Durably attribute the elected decision (M9-a) + append its 09 reference event (M9-b).

        Fail-soft by contract: the manage tick's job is to protect an open position, so a durable
        attribution failure (a locked db) is logged and swallowed — it must never abort the tick. Both
        sinks are Optional; when unwired this is a no-op (byte-identical to the pre-M9 lane). The
        elected decision is the single content SSOT (M9-a); the 09 event carries only this record's
        digest + routing labels (the dualization boundary — no suppressed/R/directive copy).

        Content-idempotent clocks (S1-3): ALL four event clocks are the frame's observation watermark
        (the decision instant), NOT wall-clock ``now``. The ELECTED decision is a pure function of its
        frame (the record's evidence fields read off the stream plane are not — which is why re-ticks
        of one window are collapsed before the write, see ``_hold_window_memo``), so its evidence is
        available exactly at the watermark; deriving the clocks from it makes
        a crash-retry of the SAME decision reproduce the SAME ``event_id`` (idempotent no-op) instead
        of a wall-clock-driven EventConflict — and it is MORE point-in-time correct than the prior
        ``now`` (the information existed at observation, not at the later write).

        A :class:`DecisionJournalConflict` (a crash-replay recorded a DIFFERENT payload under an
        existing decision_id) is NOT swallowed silently — it is surfaced by
        :meth:`_record_decision_divergence` (error log + a point-in-time divergence event).
        """
        if self._decision_journal is None and self._event_ledger is None:
            return
        decision = plan.decision
        # Intra-frame no-op suppression (2026-07-22, tighten_stop DIVERGENCE root fix — MEASURED):
        # manage runs every ~5s but the snapshot mark is frozen for the ~30s scan window, so ~6 manage
        # ticks re-process ONE frame. A protective TIGHTEN/REARM that moved the stop on the FIRST tick
        # (a real ``protect`` directive — which does NOT bump position_version) finds ``no_stop_candidate``
        # on the later ticks (already at its most-protective) → a NULL-directive no-op re-recorded under
        # the SAME decision_id (frame+version+situation+action all identical) → a journal DIVERGENCE flood
        # (measured DRIFT: directive_action 'protect' → None). Such a decision executed NOTHING, so it has
        # nothing to attribute — skip journaling it. This removes the collision AT THE SOURCE while leaving
        # the FIRST (real) record intact and STILL catching a genuine crash-replay divergence (a DIFFERENT
        # REAL directive under the same decision_id). HOLD (its own action, no collision) and
        # ADD/PARTIAL/EXIT (real effects via directive/add_intent) are unaffected.
        # F7 (SL-1): the tick is still EVIDENCE — "왜 스톱이 안 움직였나" is the question the capture-rate
        # campaign has to answer — so it is recorded on the 09 evidence plane instead of vanishing.
        # It is NOT written to the decision journal: that store is keyed by ``decision_id``, which is
        # IDENTICAL to the first (real) tick's, so a second, different payload under it is exactly the
        # DecisionJournalConflict this early return was added to stop. See ``_record_stop_no_effect``.
        if plan.directive is None and decision.action in (
            ManageAction.TIGHTEN_STOP,
            ManageAction.REARM_PROTECTION,
        ):
            self._record_stop_no_effect(plan, frame, evaluated_at=evaluated_at)
            return
        # M10 S0-1: a PARTIAL_EXIT suppressed because a fresh exit is already in flight executed
        # NOTHING, and its ``reason`` is frame-VOLATILE (the first tick of this frame journalled
        # ``accepted``; a re-tick after the claim landed would present ``exit_already_in_flight`` under
        # the SAME decision_id = exactly the phantom DecisionJournalConflict the tighten no-effect
        # suppression above exists to prevent). So it rides the 09 no-effect census instead, where the
        # typed reason is the discriminator.
        if plan.directive is None and plan.reason == REASON_EXIT_ALREADY_IN_FLIGHT:
            self._record_stop_no_effect(plan, frame, evaluated_at=evaluated_at)
            return
        # Collapse the no-directive re-judgments of ONE scan window (per judged basis) into the first
        # journaled record — see ``_hold_window_memo``. Effectful decisions never take this exit.
        hold_window_key = self._hold_window_key(plan, frame)
        if (
            hold_window_key is not None
            and hold_window_key in self._hold_window_memo.get(decision.position_id, frozenset())
        ):
            return
        # A (honest kill provenance): a KILL_EXIT_REQUIRED flatten is a risk-reducing safety path that
        # fires even on an UNFRESH frame (구조확정 2). The 09 event's event_time/observed_at/ingested_at
        # stay at the frame watermark for crash-retry idempotency (see the clock note below), but on a
        # STALE frame the watermark is BEFORE the wall-clock at which the kill was actually read — so
        # stamping ``available_at`` at the watermark would let a point-in-time replay see this flatten
        # decision BEFORE the kill tripped (a lookahead, violating the ledger no-lookahead contract).
        # Slice-9/10: the flatten disposition (``kill_exit``) came from the SAME single authority read
        # that elected the exit (no ``flatten_epoch`` re-read -> no clear/retrip TOCTOU). Its durable
        # ``tripped_at`` (the Slice-10 max active-axis anchor) anchors ``available_at`` = max(watermark,
        # tripped_at) below (durable+immutable within the episode, so the record digest + event_id stay
        # crash-retry idempotent).
        #
        # Slice-10 UNIFIED RULE: the availability correction applies whenever kill-authority knowledge is
        # in the RECORD payload — an elected KILL_EXIT flatten OR a SUPPRESSED ``KILL_EXIT_REQUIRED``
        # (``LIQUIDATION_IMMINENT`` P0 out-ranks the P1 kill and demotes it to ``suppressed_situations``,
        # yet the kill fact still rides the record). The anchor then corrects BOTH the durable RECORD's
        # and the 09 event's ``available_at``, so the M9-c consumer (which reads the record DIRECTLY,
        # bypassing the event) can never see the decision before the kill tripped. The event's
        # ``kill_epoch`` PAYLOAD stays gated to the ELECTED flatten (the event LABELS that decision), so a
        # suppressed-kill LIQ event is byte-identical to before except for its (now-corrected) availability.
        watermark = frame.observed_at
        kill_in_payload = kill_exit is not None and (
            decision.situation is Situation.KILL_EXIT_REQUIRED
            or Situation.KILL_EXIT_REQUIRED in decision.suppressed_situations
        )
        kill_epoch: Optional[int] = None
        kill_tripped_at: Optional[datetime] = None
        if kill_in_payload:
            kill_tripped_at = kill_exit.tripped_at
            if decision.situation is Situation.KILL_EXIT_REQUIRED:
                kill_epoch = kill_exit.kill_epoch
        # event_time/observed_at/ingested_at stay at the watermark (the decision observed THIS frame),
        # and the ``observed <= ingested <= available`` clock order still holds because available_at >=
        # watermark. On a NON-stale frame (tripped_at <= watermark), a non-kill decision, or a legacy row
        # (tripped_at None) this is exactly the watermark — byte-identical to the prior lane.
        available_at = watermark
        if kill_tripped_at is not None and kill_tripped_at > watermark:
            available_at = kill_tripped_at
        # M10 HF-2 item 4 — ``pending_since`` is deliberately NOT folded into ``available_at``.
        # It was, for one batch (S0-2: a claim landing mid-frame is stamped at wall time, past the
        # frozen watermark). That broke crash-retry idempotency: the FIRST write of a decision has no
        # pending effect yet (available_at = watermark) and a retry of the SAME decision_id — after its
        # own claim landed — computed available_at = pending_since. The content digest matched (pending_*
        # is provenance, outside the digest) but the availability column did not, which the append-only
        # store correctly reports as a conflict. Since the DIGESTED content is entirely frame-derived,
        # the watermark (plus the kill anchor) already bounds every PIT claim the record makes about its
        # CONTENT, so the fold bought nothing and cost idempotency.
        # LIMIT, stated so no consumer over-trusts it: ``available_at`` bounds the record's CONTENT, not
        # its M10 provenance columns. A provenance value may have become durable slightly AFTER
        # ``available_at`` (up to one frame window), so a point-in-time consumer must not treat
        # ``pending_*`` / ``protection_version`` as available at that instant.
        capture_expectation = self._open_decision_capture(
            decision=decision, available_at=available_at
        )
        try:
            record = build_decision_record(
                decision=decision,
                frame=frame,
                directive=plan.directive,
                add_intent=plan.add_intent,
                reason=plan.reason,
                suppressed_action=plan.suppressed_action,
                favorable_r=favorable_r,
                max_favorable_r=max_favorable_r,
                available_at=available_at,
                # M10: the reduced transition + the durable pending provenance this tick ran on.
                # Both None for a caller without the seam -> the record is byte-identical to pre-M10.
                lifecycle=plan.lifecycle_transition,
                pending=pending,
                # P2-D0-c: the birth attribution cell (None when unresolvable -> axes stay absent and
                # the record is byte-identical to a pre-slice one).
                cell_key=cell_key,
                # S7: the signal-arrival census (None -> the four keys stay absent).
                signal_flow=signal_flow,
                # S8: the excess judgment + its λ̂ expectations (None / all-None -> keys stay absent).
                signal_flow_excess=signal_flow_excess,
                # S9: the outlook's journal projection (stage/conformance/revision — hysteresis prior).
                outlook=outlook,
                # S10 measurement cohort: the old judge's inputs, so the disagreement rate and the
                # cut-0.0 calibration are computable from real rows (quant-A).
                conviction_delta=None if conviction is None else conviction.delta,
                conviction_n_groups=(
                    None if conviction is None else conviction.n_groups
                ),
                # S3: the barrier-bank suppression audit (None -> the key stays absent) — the only
                # durable trace of an approach-suppressed bank tick (sensor-off REFUTE fix).
                barrier_bank_suppressed=plan.barrier_bank_suppressed,
                expected_protection_topology=expected_protection_topology,
                abstain_reasons=tuple(
                    entry.reason
                    for entry in plan.journal_entries
                    if entry.reason.startswith("no_stop_candidate:")
                    or entry.reason.startswith("add_lane_deferred_42i")
                ),
            )
        except Exception:  # never let record assembly abort the tick
            self._fail_decision_capture(capture_expectation, "record_build")
            logger.warning(
                "manage decision record assembly failed position=%s decision=%s",
                decision.position_id,
                decision.decision_id,
                exc_info=True,
            )
            return
        context = None
        # Same logical decision may be re-ticked after mutable durable provenance advances (for
        # example its own exit becomes pending).  The journal's context is first-capture evidence;
        # never replace it with a later read or manufacture a divergence for a normal retry.
        existing_context = None
        if self._decision_journal is not None and hasattr(
            self._decision_journal, "read_context"
        ):
            try:
                existing_context = self._decision_journal.read_context(decision.decision_id)
            except Exception:
                logger.warning(
                    "manage decision context pre-read failed position=%s decision=%s",
                    decision.position_id,
                    decision.decision_id,
                    exc_info=True,
                )
        if (
            self._runtime_config_digest is not None
            and flow_reads is not None
            and group_evidence is not None
            and conviction is not None
            and plan.firing_facts
            and plan.flow_factor_evaluations
        ):
            try:
                context = existing_context or build_decision_context_snapshot(
                    record=record,
                    decision=decision,
                    # Semantic decision time is the frozen frame watermark. Wall-clock re-ticks of
                    # the same frame must produce the same context identity.
                    evaluated_at=watermark,
                    available_at=max(
                        record.available_at,
                        watermark if context_available_at is None else context_available_at,
                    ),
                    runtime_config_digest=self._runtime_config_digest,
                    frame=frame,
                    adverse_flow_config=self._adverse_flow_config,
                    firing_facts=plan.firing_facts,
                    flow_reads=flow_reads,
                    flow_factor_evaluations=plan.flow_factor_evaluations,
                    group_evidence=group_evidence,
                    conviction=conviction,
                    producer_evaluations=plan.producer_evaluations,
                    resolver_replay_inputs=plan.resolver_replay_inputs,
                    semantic_replay_input_json=plan.semantic_replay_input_json,
                    semantic_replay_code_digest=plan.semantic_replay_code_digest,
                    semantic_replay_overlay_kind=plan.semantic_replay_overlay_kind,
                    semantic_replay_overlay_input_json=(
                        plan.semantic_replay_overlay_input_json
                    ),
                    # A legacy/test pipeline may intentionally omit the semantic code identity.
                    # In that case the context is schema-v2 resolver evidence, not a half-v3 packet:
                    # carrying only a plan digest would make the child invalid and silently drop it.
                    semantic_plan_digest=(
                        evaluation_input_digest(plan)
                        if plan.semantic_replay_input_json is not None
                        else None
                    ),
                )
            except Exception:
                # Existing parent decision capture remains fail-soft and truthful.  A context build
                # failure writes a legacy-grade parent only; it is never backfilled and therefore
                # cannot masquerade as an atomic promotion-grade bundle.
                logger.warning(
                    "manage decision context assembly failed position=%s decision=%s",
                    decision.position_id,
                    decision.decision_id,
                    exc_info=True,
                )
        # The 09 reference event carries only a DIGEST link to this record (the content SSOT).
        # If the record never reaches the journal (pure write failure), appending the digest event
        # would leave a dangling reference to a record that does not exist — so the digest event is
        # gated on journal persistence. A conflict is NOT a failure: the record's content is already
        # journalled under this decision_id and the divergence is surfaced as its own 09 event, so
        # the digest link is still sound.
        journal_ok = True
        # The 09 digest event links to the CONTENT SSOT by digest. On a conflict the journal already
        # holds a DIFFERENT record under this decision_id, so publishing THIS (unstored) payload's
        # digest would dangle (reference a record the journal does not hold). Default to this record's
        # digest (success/no-journal path); override to the STORED record's digest on conflict (참조
        # 무결), or None when it cannot be read (omit the event below rather than dangle).
        record_digest_for_event: "str | None" = decision_record_digest(record)
        # The record whose situation/action/route/reason LABEL the 09 digest event. On a conflict the
        # journal holds a DIFFERENT (stored) record under this decision_id, so the event must describe
        # THAT content SSOT — its digest AND its labels together — never the divergent payload we
        # failed to write (C: pre-fix the digest was the stored record's but the labels were the
        # rejected payload's — an inconsistent event).
        event_source_record = record
        if self._decision_journal is not None:
            try:
                if context is None:
                    if capture_expectation is None:
                        self._decision_journal.record(record)
                    else:
                        self._decision_journal.record(
                            record,
                            capture_expectation=capture_expectation.receipt_intent,
                        )
                elif not hasattr(self._decision_journal, "record_bundle"):
                    # Compatibility for narrow test/adapter ports. Production SqliteDecisionJournal
                    # owns record_bundle; a legacy adapter can only persist the parent record.
                    self._decision_journal.record(record)
                else:
                    if capture_expectation is None:
                        self._decision_journal.record_bundle(record, context)
                    else:
                        self._decision_journal.record_bundle(
                            record,
                            context,
                            capture_expectation=capture_expectation.receipt_intent,
                        )
                self._reconcile_decision_capture(capture_expectation)
                if hold_window_key is not None:
                    # Armed only AFTER the durable write: a transient lock retries next tick. Keys of
                    # an OLDER scan window are dropped here (bounded: one window's few variants).
                    self._hold_window_memo[decision.position_id] = frozenset(
                        key
                        for key in self._hold_window_memo.get(decision.position_id, frozenset())
                        if key[0] == hold_window_key[0]
                    ) | {hold_window_key}
            except DecisionContextConflict:
                self._fail_decision_capture(capture_expectation, "context_conflict")
                # The parent decision is already the content SSOT, but its DC1 child is absent or
                # different.  This is a capture-completeness conflict, not a decision-content
                # divergence; do not mislabel it through the parent divergence event.
                try:
                    if context is None:
                        self._record_context_missing_retry(
                            decision,
                            record,
                            watermark,
                            available_at=max(
                                record.available_at,
                                watermark
                                if context_available_at is None
                                else context_available_at,
                            ),
                        )
                    else:
                        stored_context = None
                        if hasattr(self._decision_journal, "read_context"):
                            stored_context = self._decision_journal.read_context(
                                decision.decision_id
                            )
                        self._record_context_divergence(
                            decision,
                            record,
                            context,
                            watermark,
                            stored=stored_context,
                        )
                except Exception:
                    logger.warning(
                        "manage decision context conflict surfacing failed (fail-soft) "
                        "position=%s decision=%s",
                        decision.position_id,
                        decision.decision_id,
                        exc_info=True,
                    )
            except DecisionJournalConflict:
                self._fail_decision_capture(capture_expectation, "decision_conflict")
                # "executed decision != journalled decision": never silent. Log + record the
                # divergence as point-in-time evidence, then continue (fail-soft). The digest event
                # must reference the STORED record (content SSOT), not the divergent payload we failed
                # to write — load it and publish ITS digest + labels; omit the event if it cannot be
                # read.
                record_digest_for_event = None
                stored: "ManageDecisionRecord | None" = None
                # Fail-soft boundary (A, S0) — the re-read AND everything derived from it (the digest,
                # the availability adoption) live inside this swallow. _record_decision runs BEFORE the
                # protective/flatten lane, so a fault on any of them (a corrupted/locked re-read, an
                # injected store returning a malformed record) must never propagate out of
                # _record_decision and strand a risk-reducing manual flatten. On any fault the state is
                # reset to "no stored record" and the digest event is simply omitted.
                try:
                    stored = self._decision_journal.read(decision.decision_id)
                    if stored is not None:
                        event_source_record = stored
                        record_digest_for_event = decision_record_digest(stored)
                        available_at = self._availability_with_stored(available_at, stored)
                except Exception:
                    stored = None
                    event_source_record = record
                    record_digest_for_event = None
                    logger.warning(
                        "manage decision conflict re-read failed (fail-soft) "
                        "position=%s decision=%s",
                        decision.position_id,
                        decision.decision_id,
                        exc_info=True,
                    )
                try:
                    self._record_decision_divergence(
                        decision,
                        record,
                        watermark,
                        stored=stored,
                        available_at=available_at,
                    )
                except Exception:
                    logger.warning(
                        "manage decision divergence surfacing failed (fail-soft) "
                        "position=%s decision=%s",
                        decision.position_id,
                        decision.decision_id,
                        exc_info=True,
                    )
            except Exception:
                journal_ok = False
                self._fail_decision_capture(capture_expectation, "source_write")
                logger.warning(
                    "manage decision journal write failed position=%s decision=%s",
                    decision.position_id,
                    decision.decision_id,
                    exc_info=True,
                )
        if self._event_ledger is not None and not journal_ok:
            # Journal persistence failed — do NOT append a digest event that would reference a
            # record the content SSOT never stored (dangling reference).
            logger.warning(
                "skipping manage decision digest event (journal persistence failed) "
                "position=%s decision=%s",
                decision.position_id,
                decision.decision_id,
            )
        elif self._event_ledger is not None and record_digest_for_event is None:
            # Conflict record unreadable — omit the digest event rather than publish a link to a
            # record the journal does not hold (dangling reference).
            logger.warning(
                "skipping manage decision digest event (conflict record unreadable) "
                "position=%s decision=%s",
                decision.position_id,
                decision.decision_id,
            )
        elif self._event_ledger is not None:
            try:
                payload = {
                    "record_digest": record_digest_for_event,
                    "situation": event_source_record.situation,
                    "action": event_source_record.action,
                    "route": event_source_record.route,
                    "reason": event_source_record.reason,
                }
                # A: attach the stable kill-episode provenance ONLY on the non-conflict path (the event
                # describes THIS decision's record). On a conflict ``event_source_record`` is a DIFFERENT
                # stored record, so the current decision's epoch would mislabel it — omit it there.
                if kill_epoch is not None and event_source_record is record:
                    payload["kill_epoch"] = kill_epoch
                event = build_event(
                    event_type="manage.decision",
                    source="manage",
                    source_sequence=decision.decision_id,
                    payload=payload,
                    event_time=watermark,
                    observed_at=watermark,
                    ingested_at=watermark,
                    available_at=available_at,
                    schema_version=1,
                    decision_id=decision.decision_id,
                    position_id=decision.position_id,
                    frame_id=frame.frame_id,
                    policy_version=decision.policy_version or None,
                )
                self._event_ledger.append(event)
            except Exception:
                logger.warning(
                    "manage decision event append failed position=%s decision=%s",
                    decision.position_id,
                    decision.decision_id,
                    exc_info=True,
                )

    def _record_stop_no_effect(
        self,
        plan: ManageTickPlan,
        frame: ManageFrame,
        evaluated_at: Optional[datetime] = None,
    ) -> None:
        """Record a protective tick that moved NOTHING (F7, SL-1) — the stop-advance failure census.

        A TIGHTEN_STOP / REARM_PROTECTION that assembled no directive used to leave NO trace at all
        (the intra-frame no-op suppression above returned before any sink), so the single most common
        protective outcome — the stop did not advance — was unmeasurable, and with it the winner
        capture-rate / ADD-budget chain that depends on stop advance.

        WHERE. The 09 evidence ledger, NOT the decision journal. The decision journal is keyed on
        ``decision_id`` and is the content SSOT for EXECUTED decisions; the ~6 manage ticks that
        re-process one frozen frame all carry the SAME ``decision_id``, so writing a no-effect payload
        there would either collide with the first tick's real record (the measured DIVERGENCE flood
        this suppression exists to prevent) or, if it landed first, DISPLACE a later real directive's
        record. The evidence event carries its own ``source_sequence`` namespace, so neither can happen.

        DEDUP (two layers, both required):

        * ``source_sequence`` = ``stop_no_effect:<decision_id>:<reason>``. Same decision + same reason
          ⇒ the FIRST durable append wins; a retry after a changed ``available_at`` lands as an
          EventConflict no-op. A CHANGED reason gets its own sequence, so a genuine transition
          (e.g. ``below_proof`` → ``no_improvement``) is never lost to a source clash.
        * an in-process memo keyed by position ⇒ the repeat ticks do not even touch sqlite. The memo
          is written only AFTER a successful append (codex S2, 2026-07-26): memoizing before the
          append turned one transient sqlite lock into a PERMANENT census hole for that
          (decision, reason) — the retry every ~5s until durable is the honest behaviour, and the
          fail-soft warning below keeps the failure visible instead of silently absorbed.

        PIT clocks (codex S0, 2026-07-26): the no-effect outcome is NOT a pure function of the frozen
        market frame — ``current_stop`` is re-read from the position store each tick, so a tick-2
        ``no_improvement`` can depend on a stop that tick-1 moved AFTER the frame watermark. Stamping
        all four clocks at the watermark backdated that future knowledge (lookahead in the learning
        plane). ``event_time/observed_at/ingested_at`` stay at the watermark (the market instant the
        decision was about), but ``available_at = max(watermark, evaluated_at)`` — the Slice-10/11
        deferred-availability pattern (kill-exit ``max(watermark, tripped_at)``).

        Fail-soft like every other sink here: a ledger error is logged and swallowed — the tick that
        protects an open position must never abort on a telemetry write.
        """
        decision = plan.decision
        reason = plan.reason
        memo_value = self._no_effect_memo_key(decision, frame, reason)
        if self._no_effect_memo.get(decision.position_id) == memo_value:
            return
        logger.info(
            "manage stop no-effect position=%s decision=%s situation=%s action=%s reason=%s",
            decision.position_id,
            decision.decision_id,
            decision.situation.value,
            decision.action.value,
            reason,
        )
        if self._event_ledger is None:
            if len(self._no_effect_memo) >= _NO_EFFECT_MEMO_CAP:
                self._no_effect_memo.clear()
            self._no_effect_memo[decision.position_id] = memo_value
            return
        watermark = frame.observed_at
        available_at = watermark
        if evaluated_at is not None and evaluated_at > available_at:
            available_at = evaluated_at
        try:
            event = build_event(
                event_type=_MANAGE_STOP_NO_EFFECT_EVENT,
                source="manage",
                source_sequence=self._no_effect_source_sequence(decision, frame, reason),
                payload={
                    "situation": decision.situation.value,
                    "action": decision.action.value,
                    "route": decision.required_downstream_route.value,
                    "reason": reason,
                },
                event_time=watermark,
                observed_at=watermark,
                ingested_at=watermark,
                available_at=available_at,
                schema_version=1,
                decision_id=decision.decision_id,
                position_id=decision.position_id,
                frame_id=frame.frame_id,
                policy_version=decision.policy_version or None,
            )
            self._event_ledger.append(event)
            if len(self._no_effect_memo) >= _NO_EFFECT_MEMO_CAP:
                self._no_effect_memo.clear()
            self._no_effect_memo[decision.position_id] = memo_value
        except EventConflict:
            # Already durable under this (source, source_sequence) — a memo eviction (cap clear or
            # restart) re-emitted the same (decision, reason) with a later ``available_at`` ⇒ a
            # different event_id. The census row exists; treat as success so the memo re-arms and
            # the tick loop does not retry-flood until the reason changes.
            if len(self._no_effect_memo) >= _NO_EFFECT_MEMO_CAP:
                self._no_effect_memo.clear()
            self._no_effect_memo[decision.position_id] = memo_value
        except Exception:
            logger.warning(
                "manage stop no-effect event append failed position=%s decision=%s",
                decision.position_id,
                decision.decision_id,
                exc_info=True,
            )

    @staticmethod
    def _hold_window_key(plan: ManageTickPlan, frame: ManageFrame) -> Optional[tuple]:
        """The (scan window, judged basis) identity of a no-directive judgment, or ``None`` (always journal).

        ``None`` only for a plan that carries an effect (protective directive, ADD intent, rung
        cancel) — an effect is journaled per tick, exactly as before. A scan (non-live) frame gets a key
        too: its decision_id does collapse re-ticks, but the record under it no longer does (the
        stream-derived evidence fields drift tick to tick — see ``_hold_window_memo``), so the collapse
        has to happen HERE, before the write, for both frame kinds. The basis bit separates the scan
        judgment from the live judgment of the same window (each is journaled once).
        """
        if plan.directive is not None or plan.add_intent is not None or plan.cancel_resting is not None:
            return None
        decision = plan.decision
        return (
            base_frame_id(frame.frame_id),
            is_live_frame(frame.frame_id),
            decision.position_version,
            decision.situation.value,
            decision.action.value,
            plan.reason,
        )

    @staticmethod
    def _no_effect_memo_key(decision, frame: ManageFrame, reason: str) -> tuple:
        """The dedup unit of the stop-no-effect census: one record per OBSERVATION WINDOW per reason.

        On a scan frame the ``decision_id`` already IS the window (frame + version + facts + action),
        so the memo stays ``(decision_id, reason)`` — byte-identical to the pre-live contract. On a
        live decision frame (``observe/live_frame`` — the same scan frame re-anchored on a fresher
        quote every ~5s) every tick carries its own ``decision_id``, and keying on it would append one
        census event per tick while a stop stalls (~9x the pre-live volume) without adding one bit of
        information; the window those ticks re-judge is the SCAN frame, so that is the key, with the
        same facts identity ``decision_id`` folds (version / situation / action).
        """
        if not is_live_frame(frame.frame_id):
            return (decision.decision_id, reason)
        return (
            base_frame_id(frame.frame_id),
            decision.position_version,
            decision.situation.value,
            decision.action.value,
            reason,
        )

    @staticmethod
    def _no_effect_source_sequence(decision, frame: ManageFrame, reason: str) -> str:
        """The census event's durable dedup key — the SAME window identity as the memo.

        On a live frame the ``decision_id`` changes every tick, so a sequence built on it would let the
        ``EventConflict`` layer dedup nothing once the single-slot memo is evicted or two reasons
        alternate tick to tick (safety REFUTE S2-5). The window key makes the durable layer and the
        memo agree; on a scan frame the pre-live sequence is kept byte-for-byte.
        """
        if not is_live_frame(frame.frame_id):
            return f"stop_no_effect:{decision.decision_id}:{reason}"
        return (
            f"stop_no_effect:{decision.position_id}:{base_frame_id(frame.frame_id)}:"
            f"{decision.position_version}:{decision.situation.value}:{decision.action.value}:{reason}"
        )

    @staticmethod
    def _availability_with_stored(
        available_at: datetime, stored: "ManageDecisionRecord"
    ) -> datetime:
        """Availability for events that DESCRIBE ``stored`` (Slice-11 S0).

        On a journal conflict the 09 digest + divergence events carry the STORED record's digest and
        labels, so they must inherit its AVAILABILITY too — publishing the stored payload under THIS
        decision's availability leaked the stored record's kill knowledge before it was durable
        (stored ``available_at=t2`` exposed at ``t0 < t2``).

        Two guards on the adoption:

        * MAX, never a step back — availability may only be deferred, so the write clocks (which stay
          at the watermark) keep satisfying ``observed <= ingested <= available``;
        * VERIFIED only — a legacy stored record's ``available_at`` is the ``observed_at`` placeholder
          (0-A), not a measurement, so it never defers anything.

        Equal availabilities (the common case) make this a no-op.
        """
        if stored.available_at_verified and stored.available_at > available_at:
            return stored.available_at
        return available_at

    def _record_decision_divergence(
        self,
        decision: "ManageDecision",
        record: "ManageDecisionRecord",
        watermark: datetime,
        *,
        stored: "ManageDecisionRecord | None",
        available_at: datetime,
    ) -> None:
        """Surface a decision-journal conflict (crash-replay divergence) — never silent (S1-2).

        The append-only journal already holds a DIFFERENT payload under this ``decision_id`` (the
        executed decision diverged from the journalled one). Log at error with both digests and append
        a point-in-time ``manage.decision_divergence`` 09 event so Stage-4 attribution can identify the
        contaminated window. The tick continues (fail-soft) — the divergence is evidence, not an abort.

        ``stored`` is the already-re-read journalled record (``None`` when it could not be read) —
        passed in rather than re-read here so the caller and this event agree on one view of the
        content SSOT. The WRITE clocks are the watermark (content-idempotent: a retry of the same
        divergence is a no-op), but ``available_at`` is the caller's corrected availability — the max
        of this decision's and the STORED record's — because this event carries BOTH payloads' identity
        and must not be replay-visible before either one's kill knowledge was durable (Slice-11 S0).
        """
        new_digest = decision_record_digest(record)
        existing_digest = None if stored is None else decision_record_digest(stored)
        logger.error(
            "manage decision journal DIVERGENCE position=%s decision=%s "
            "existing_digest=%s new_digest=%s",
            decision.position_id,
            decision.decision_id,
            existing_digest,
            new_digest,
        )
        if self._event_ledger is None:
            return
        try:
            event = build_event(
                event_type="manage.decision_divergence",
                source="manage",
                source_sequence=f"decision_divergence:{decision.decision_id}:{new_digest}",
                payload={
                    "existing_digest": existing_digest,
                    "new_digest": new_digest,
                    "situation": record.situation,
                    "action": record.action,
                },
                event_time=watermark,
                observed_at=watermark,
                ingested_at=watermark,
                available_at=available_at,
                schema_version=1,
                decision_id=decision.decision_id,
                position_id=decision.position_id,
            )
            self._event_ledger.append(event)
        except Exception:
            logger.warning(
                "manage decision divergence event append failed position=%s decision=%s",
                decision.position_id,
                decision.decision_id,
                exc_info=True,
            )

    def _record_context_divergence(
        self,
        decision: "ManageDecision",
        record: "ManageDecisionRecord",
        context: "DecisionContextSnapshotV1",
        watermark: datetime,
        *,
        stored: "DecisionContextSnapshotV1 | None",
    ) -> None:
        """Surface a DC1 child conflict without mislabelling the parent decision as divergent."""
        new_digest = decision_context_semantic_digest(context)
        existing_digest = (
            None if stored is None else decision_context_semantic_digest(stored)
        )
        conflict_kind = "missing_child" if stored is None else "different_child"
        available_at = context.available_at
        if stored is not None and stored.available_at > available_at:
            available_at = stored.available_at
        payload = {
            "conflict_kind": conflict_kind,
            "existing_context_digest": existing_digest,
            "new_context_digest": new_digest,
            "context_digest_scope": "semantic_without_availability",
            "parent_record_digest": decision_record_digest(record),
        }
        appended = self._append_context_evidence_once(
            event_type="manage.decision_context_divergence",
            source_sequence=f"decision_context_divergence:{decision.decision_id}",
            payload=payload,
            decision=decision,
            watermark=watermark,
            available_at=available_at,
        )
        if appended:
            logger.error(
                "manage decision context DIVERGENCE position=%s decision=%s kind=%s "
                "existing_digest=%s new_digest=%s",
                decision.position_id,
                decision.decision_id,
                conflict_kind,
                existing_digest,
                new_digest,
            )

    def _record_context_missing_retry(
        self,
        decision: "ManageDecision",
        record: "ManageDecisionRecord",
        watermark: datetime,
        *,
        available_at: datetime,
    ) -> None:
        """Surface a retry that lost DC1 assembly after the parent+child was already committed."""
        payload = {
            "conflict_kind": "omitted_retry",
            "parent_record_digest": decision_record_digest(record),
        }
        appended = self._append_context_evidence_once(
            event_type="manage.decision_context_missing",
            source_sequence=f"decision_context_missing:{decision.decision_id}",
            payload=payload,
            decision=decision,
            watermark=watermark,
            available_at=available_at,
        )
        if appended:
            logger.error(
                "manage decision retry omitted committed context position=%s decision=%s",
                decision.position_id,
                decision.decision_id,
            )

    def _append_context_evidence_once(
        self,
        *,
        event_type: str,
        source_sequence: str,
        payload: Mapping[str, object],
        decision: "ManageDecision",
        watermark: datetime,
        available_at: datetime,
    ) -> bool:
        """Append one semantic context anomaly, reusing the first availability on later retries."""
        if self._event_ledger is None:
            return True
        if hasattr(self._event_ledger, "events_by_source_prefix"):
            matches = tuple(
                event
                for event in self._event_ledger.events_by_source_prefix(
                    "manage", source_sequence
                )

                if event.source_sequence == source_sequence
            )
            if matches:
                existing = matches[0]
                # A context anomaly is an episode-level signal.  The first immutable payload keeps
                # the evidence that opened the episode; later re-ticks must not manufacture a new
                # event merely because their unavailable child or availability clock differs.
                if existing.event_type == event_type:
                    return False
                raise EventConflict("context evidence source sequence payload conflict")
        event = build_event(
            event_type=event_type,
            source="manage",
            source_sequence=source_sequence,
            payload=payload,
            event_time=watermark,
            observed_at=watermark,
            ingested_at=watermark,
            available_at=available_at,
            schema_version=1,
            decision_id=decision.decision_id,
            position_id=decision.position_id,
        )
        self._event_ledger.append(event)
        return True

    def _open_decision_capture(
        self, *, decision, available_at: datetime
    ) -> Optional[CaptureExpectation]:
        coordinator = self._decision_capture_coordinator
        journal = self._decision_journal
        if coordinator is None or journal is None:
            return None
        try:
            return coordinator.begin(
                tick_id=decision.decision_id,
                plane=CapturePlane.MANAGE_DECISION,
                source_store=journal.capture_source_store,
                scope_key=decision.decision_id,
                expected=2,
                expected_digest=decision.decision_id,
                opened_at=available_at,
                settle_after=available_at + timedelta(seconds=120),
            )
        except Exception:
            logger.warning(
                "manage decision capture expectation failed decision=%s",
                decision.decision_id,
                exc_info=True,
            )
            return None

    def _reconcile_decision_capture(
        self, expectation: Optional[CaptureExpectation]
    ) -> None:
        if expectation is None or self._decision_capture_coordinator is None:
            return
        journal = self._decision_journal
        try:
            receipt = journal.capture_receipt(expectation.attempt_id)
            if receipt is None:
                raise RuntimeError("decision source committed without capture receipt")
            self._decision_capture_coordinator.reconcile(receipt)
        except Exception:
            # Source receipt remains in learning.sqlite3 for bootstrap reconciliation.
            logger.warning(
                "manage decision capture reconciliation failed decision=%s",
                expectation.scope_key,
                exc_info=True,
            )

    def _fail_decision_capture(
        self, expectation: Optional[CaptureExpectation], error_stage: str
    ) -> None:
        if expectation is None or self._decision_capture_coordinator is None:
            return
        try:
            self._decision_capture_coordinator.fail(
                expectation.attempt_id,
                error_stage=error_stage,
                recorded_at=max(datetime.now(timezone.utc), expectation.opened_at),
            )
        except Exception:
            logger.warning(
                "manage decision capture terminal accounting failed decision=%s",
                expectation.scope_key,
                exc_info=True,
            )

    def _favorable_r_pair(
        self, position: OpenProtectedPosition, mark: float
    ) -> Tuple[Optional[float], Optional[float]]:
        """(favorable_r at the mark, max_favorable_r at the peak) — 42i-a lifecycle inputs.

        Both use the price-based R unit (quantity-independent, partial-invariant). The effective
        peak for this tick folds the current mark into the durable peak (the same monotonic value
        ``note_position_mark`` just persisted), so ``max_favorable_r`` is never below
        ``favorable_r``. Both are ``None`` when the risk denominator is unavailable.
        """
        side = position.position_side
        entry = position.average_entry_price
        risk = position.initial_risk_cash
        qty0 = position.initial_quantity
        favorable_r = _favorable_r(side, mark, entry, risk, qty0)
        peak = position.peak_favorable_price
        if peak is None:
            effective_peak = mark
        elif side is Side.LONG:
            effective_peak = max(peak, mark)
        else:
            effective_peak = min(peak, mark)
        max_favorable_r = _favorable_r(side, effective_peak, entry, risk, qty0)
        return favorable_r, max_favorable_r

    def _lifecycle_pending(
        self,
        position: OpenProtectedPosition,
        *,
        frame_id: str,
        observed_at: datetime,
        now: datetime,
        bars_held: Optional[int],
        has_unknown_orders: bool,
        lease: Optional[OwnerLease] = None,
    ) -> tuple[LifecyclePendingFacts, Optional[int]]:
        """Restore the manage lifecycle's DURABLE process inputs for this position (M10 / I10a).

        Replaces the three literals ``run_manage_tick`` used to pass (``prior=None`` /
        ``exit_pending=False`` / ``within_grace=False``) with real durable reads, and carries the
        provenance of whatever made them true so the decision journal can answer "why was this tick
        EXIT_PENDING/SEED":

        * ``prior`` — the last journaled ``lifecycle_after`` for this position from a STRICTLY EARLIER
          observation (``latest_record_for_position(before_observed_at=...)``). This is the only
          durable history of the reducer's own output, so it is what a restart resumes from. A pre-M10
          row has no such field and a fresh position has no row → ``None`` = exactly the pre-M10
          behaviour.
        * ``exit_pending`` + provenance — the position's unsettled REDUCE effect
          (``read_pending_exit_effect``): a crash between the reduce claim and its fill leaves a
          durable claimed-unfilled effect that the old literal ``False`` forgot. A settled-partial
          episode is journaled as provenance but is NOT in-flight (the shadow venue fills
          synchronously, so nothing is working at the venue).
        * ``within_grace`` — no confirmed bar has closed since the first fill (``bars_held == 0``).
          Reuses the EXISTING ``_bars_held`` producer (first_fill_at + the manage candle cadence) —
          one fill-grace definition, no new dial. ``None`` bars (legacy row / unknown open instant)
          stays ``False``: conservative and byte-identical to before.
        * ``protection_version`` — the monotonic count of durable protection events across this
          position's parent (ENTRY + ADD) projections, already in memory from
          ``read_open_protective_positions``. Append-only, so it is restart-stable and non-decreasing.

        Fail-soft on the durable reads (a locked/corrupt store must never abort a protective tick):
        each read degrades to "unknown" (``prior=None`` / no pending effect), which is the
        conservative pre-M10 input, and is logged.
        """
        prior: Optional[LifecycleState] = None
        prior_outlook_revision: Optional[int] = None
        if self._decision_journal is not None:
            try:
                latest = self._decision_journal.latest_record_for_position(
                    self._position_id(position),
                    # FRAME IDENTITY decides what "previous" means (S2-d): manage re-ticks one frozen
                    # frame several times per scan, and those re-ticks are this same observation being
                    # re-processed — not prior evidence. Excluding by frame (rather than by "strictly
                    # earlier watermark") also survives a FROZEN watermark: during a required-field
                    # event_time stall (the live fapi TLS-stall class) the watermark stops advancing
                    # while new frames keep arriving, and a watermark-only filter would silently
                    # degrade every such tick to ``no_prior``. ``not_after_observed_at`` stays as the
                    # PIT guard so an out-of-order publication can never seed a future prior.
                    exclude_frame_id=frame_id,
                    not_after_observed_at=observed_at,
                )
            except Exception:
                latest = None
                logger.warning(
                    "lifecycle prior restore failed (fail-soft) position=%s",
                    self._position_id(position),
                    exc_info=True,
                )
            # S9: the prior outlook revision rides the SAME read (§8.3-2 — hysteresis prior 는 기존
            # API 재사용, 신규 저장소 0). None (pre-slice row / no prior) restarts the counter at 0.
            if latest is not None:
                prior_outlook_revision = latest.outlook_revision
            if latest is not None and latest.lifecycle_after is not None:
                try:
                    prior = LifecycleState(latest.lifecycle_after)
                except ValueError:
                    # An unrecognised stored state (a future/renamed value) is NOT guessed at.
                    logger.warning(
                        "lifecycle prior unrecognised position=%s value=%s",
                        self._position_id(position),
                        latest.lifecycle_after,
                    )
        try:
            pending_exit = self._effect_store.read_pending_exit_effect(
                position.scenario_id,
                position.leg_id,
                position.symbol,
                position.position_side,
            )
        except Exception:
            pending_exit = None
            logger.warning(
                "pending exit read failed (fail-soft) position=%s",
                self._position_id(position),
                exc_info=True,
            )
        # M10 STALE-EXIT RECOVERY SWEEP (T4 투어 codex S1, 2026-08-05 — 이월 1순위 봉합): an
        # in-flight exit that is NOT provably fresh used to make the duplicate gate FAIL OPEN
        # ("no REDUCE recovery sweep today"), leaving the orphan CLAIMED forever — and a frozen
        # frame across a restart could re-fire the same idempotency key and resume-fill it ON TOP
        # of the replacement partial (the measured over-close). Resolve instead of failing open:
        # seal the never-settled orphan (READY|CLAIMED x PREPARED x fill 0 — the only dispositions
        # the store primitive accepts) so it can never fill, THEN report a clean no-pending fact.
        # UNKNOWN/NEW rows are left to their owner (boot reconcile) exactly as before. Fail-soft:
        # a failed seal keeps the old facts (gate still fails open — one-tick regression at worst,
        # the sweep retries every tick).
        if (
            pending_exit is not None
            and pending_exit.in_flight
            and pending_exit.disposition
            in (PENDING_EXIT_PREPARED, PENDING_EXIT_CLAIMED_UNFILLED)
            and not self._exit_pending_fresh(pending_exit, now)
            and lease is not None
        ):
            try:
                sealed = self._effect_store.abandon_stale_management_exit(
                    pending_exit.client_order_id,
                    now,
                    lease,
                    reason="stale_exit_swept",
                )
            except Exception:
                sealed = False
                logger.warning(
                    "stale exit sweep failed (fail-soft) position=%s coid=%s",
                    self._position_id(position),
                    pending_exit.client_order_id,
                    exc_info=True,
                )
            if sealed:
                logger.info(
                    "stale in-flight exit sealed position=%s coid=%s disposition=%s since=%s",
                    self._position_id(position),
                    pending_exit.client_order_id,
                    pending_exit.disposition,
                    pending_exit.since,
                )
                pending_exit = None
        # SINGLE AXIS (S3-a): ``resume_disposition`` describes the pending-EFFECT axis only. The
        # orthogonal UNKNOWN_RECONCILE axis (``has_unknown_orders``, action-agnostic) is reported by
        # ``lifecycle_after`` itself — folding it in here let one axis overwrite the other and could
        # contradict the lifecycle state when both were true.
        disposition = (
            PENDING_EXIT_NONE if pending_exit is None else pending_exit.disposition
        )
        return (
            LifecyclePendingFacts(
                prior=prior,
                exit_pending=pending_exit is not None and pending_exit.in_flight,
                exit_pending_fresh=self._exit_pending_fresh(pending_exit, now),
                within_grace=bars_held is not None and bars_held < 1,
                pending_effect_id=None if pending_exit is None else pending_exit.client_order_id,
                pending_action=None if pending_exit is None else pending_exit.action,
                pending_since=None if pending_exit is None else pending_exit.since,
                protection_version=self._protection_version(position),
                resume_disposition=disposition,
            ),
            prior_outlook_revision,
        )

    def _exit_pending_fresh(
        self, pending_exit: Optional["PendingExitEffect"], now: datetime
    ) -> bool:
        """Is the in-flight exit effect PROVABLY still working (M10 S0-1 duplicate-exit gate input)?

        True only when the effect is in-flight AND carries a durable instant AND that instant is inside
        the manage protection window (``self._protection_expiry`` — the same bound the tick already uses
        for its directive TTL, so no new dial). Everything else is False:

        * no pending effect / a settled-partial one -> nothing to duplicate;
        * ``since is None`` (a PREPARED-but-never-claimed row, or a row claimed before M10 recorded
          ``claimed_at`` for reductions) -> age UNKNOWN, so freshness is unprovable;
        * older than the window -> the effect is orphaned. Since 2026-08-05 the RECOVERY SWEEP in
          ``_lifecycle_pending`` SEALS such a never-settled orphan (``abandon_stale_management_exit``)
          before these facts are reported, so a stale row normally never reaches this gate — the
          fail-open below survives only as the fail-soft remnant (sweep unavailable/failed, retried
          next tick) and for UNKNOWN/NEW dispositions the sweep deliberately leaves to reconcile.

        The two failure directions are NOT symmetric, which is why this fails OPEN: a false "fresh"
        blocks a legitimate exit (unbounded harm), a false "stale" allows a duplicate partial (bounded,
        and still bounded again by the store's residual/`position_not_open` guards — and now by the
        sweep sealing the orphan so it can never resume-fill on top of the replacement).
        """
        if pending_exit is None or not pending_exit.in_flight:
            return False
        since = pending_exit.since
        if since is None or since.tzinfo is None or since.utcoffset() is None:
            # Defence in depth (HF-2 item 3): the store already normalizes a naive durable instant to
            # UTC, but an aware-naive subtraction here would raise TypeError and — since this call sits
            # on the tick's main path — abort the WHOLE position tick, skipping the kill exit and the
            # protective lane. An unusable instant is simply "age unknown" = not fresh = no suppression.
            return False
        age = (now - since).total_seconds()
        if age < 0:
            # A future durable instant (clock skew) is not evidence of freshness either — unprovable.
            return False
        return age <= self._protection_expiry.total_seconds()

    def _protection_version(self, position: OpenProtectedPosition) -> Optional[int]:
        """The position's MONOTONIC durable protection version = its total protection-event count.

        Protection events (ACKNOWLEDGED / LOST / CONSUMED) append to the PARENT order's projection
        (``execute.lifecycle.apply_protection_event``), and a parent's event list is append-only, so a
        count over a FIXED parent set can only grow.

        The parent set must therefore be the position's FUNDED parents (every FILLED ENTRY + ADD order —
        ``read_position_funded_orders``, the same set the re-arm lane uses), NOT the parents visible
        through the currently-ACTIVE protective legs: an ADD parent whose last active leg is retired
        drops out of the active view, so counting that way would make the version DECREASE (a
        non-monotonic "version" is a lie the restart matrix would inherit). Returns ``None`` when the
        durable read fails — unknown, never a fabricated count.
        """
        try:
            parents = self._effect_store.read_position_funded_orders(
                position.scenario_id,
                position.leg_id,
                position.symbol,
                position.position_side,
            )
        except Exception:
            logger.warning(
                "protection version read failed (fail-soft) position=%s",
                self._position_id(position),
                exc_info=True,
            )
            return None
        return sum(len(parent.protection_event_digests) for parent in parents)

    def _bars_held(
        self, position: OpenProtectedPosition, snapshot: SymbolSnapshot
    ) -> Optional[int]:
        """Confirmed bars survived since the position's first fill (breakeven guard input, 42i-d).

        Anchored on ``first_fill_at`` (the true open instant — the same anchor the time-budget
        deadline uses) and the manage candle cadence, measured to the coherent watermark. ``None``
        when the first-fill instant is unavailable (legacy row) so the breakeven move abstains
        rather than firing at an unknown bar count (the bar-0 BE the payoff layer guards against).
        """
        first_fill_at = position.first_fill_at
        if first_fill_at is None:
            return None
        cadence = timeframe_seconds(self._candle_timeframe)
        elapsed = (snapshot.coherent_watermark - first_fill_at).total_seconds()
        if elapsed < 0 or cadence <= 0:
            return None
        return int(elapsed // cadence)

    def _execute_plan(
        self,
        plan: ManageTickPlan,
        position: OpenProtectedPosition,
        mark: float,
        lease: OwnerLease,
        now: datetime,
        *,
        snapshot: SymbolSnapshot | None = None,
        expected_protection_topology: Optional[
            Tuple[ProtectionExpectationV1, ...]
        ] = None,
        campaign_partial_floor: Optional[float] = None,
        campaign_dispatch_ref: Optional[CampaignDispatchRef] = None,
    ) -> _Outcome:
        funding_schedule = None if snapshot is None else snapshot.funding_schedule
        directive = plan.directive
        if directive is None:
            return _HOLD  # HOLD, deferred ADD, or a soft builder that abstained (journaled above)

        if isinstance(directive, FlattenDirective):
            result = self._market_reduce(
                plan,
                directive.approval,
                position,
                mark,
                lease,
                now,
                funding_schedule=funding_schedule,
                campaign_dispatch_ref=campaign_dispatch_ref,
            )
            if result == "denied":
                return _HOLD
            if result == "partial":
                return _Outcome(partial=True)  # thin book — old bracket keeps protecting (F3)
            # Full close: the position row is gone. Cancel the now-orphaned legs (best effort — the
            # exit lane's live-position join excludes them regardless; skipped cleanly on a crash-
            # resume where the position no longer reads).
            self._supersede(
                position,
                SupersedeScope.ALL_PROTECTIVE_LEGS,
                plan.decision.idempotency_key,
                lease,
                now,
                frozenset(),
            )
            return _Outcome(flattened=True)

        if isinstance(directive, ReduceDirective):
            # A partial at/past the TP1 coordinate banks the tp1_consumed marker ATOMICALLY with the
            # reduce fill (42i-a repeated-TP1 fix) — committed only on a full fill, so the next
            # tick's frame suppresses the target. Gated on TP1_REACHED being AMONG THE FIRING
            # situations (elected OR suppressed), not just elected. Since S3 the fact is P4 HOLD
            # (never elected beside a partial), so on this branch it is always a SUPPRESSED
            # observation under the elected P<=3 partial — the marker still banks (a reduce at/past
            # the coordinate consumed it; keeping the fact firing forever would only churn the
            # journal). The attribution label stays the elected situation (M9 consumes
            # suppressed_situations); only the marker banks. We are inside the ReduceDirective
            # branch, so a PARTIAL actually executes; a HOLD tick never reaches here.
            # Playbook reduces PRESERVE the lattice's situation for journal honesty, so a manual
            # step firing on a TP1_REACHED (P4 HOLD) tick would otherwise bank ``tp1_consumed`` and
            # permanently suppress the scenario's own TP1 (2-lens A1/S3-H, 2026-08-02). The marker
            # belongs to the lattice: a manual partial is a DECLARED coordinate, not the scenario's
            # TP1 being consumed — exclude playbook provenance from the marker bank.
            tp1_partial = not is_playbook_decision(plan.decision) and (
                plan.decision.situation is Situation.TP1_REACHED
                or Situation.TP1_REACHED in plan.decision.suppressed_situations
            )
            # ZENO GUARD (2026-07-20 live incident): the durable runner floor caps EVERY partial,
            # not just TP1's. A PARTIAL_EXIT reduces ``exit_fraction * open_quantity`` recomputed
            # against the CURRENT residual each tick (intent.py:575), so a LATCHING situation — one
            # that stays true once true (SCENARIO_EXPIRED past its expiry instant,
            # TIME_BUDGET_EXHAUSTED past its deadline) or merely persists for many ticks
            # (REGIME_TRANSITION, ADVERSE_LIQUIDITY_SHIFT, EVENT_WINDOW_APPROACHING) — re-fires the
            # fraction forever: q_n = f(1-f)^n * Q0, a geometric decay that approaches zero without
            # reaching it, minting one dust fill per tick (live: 47 sub-1e-6 fills on BNBUSDT
            # scenario-5e12dc1babfed77d21e2 in 8 minutes, half of all fills that session, poisoning
            # the 09 attribution ledger). Only TP1 was bounded before (its ``tp1_partial`` gate), and
            # the incident's driver was SCENARIO_EXPIRED, so nothing capped it.
            #
            # Pinning the floor on the FIRST partial of ANY situation makes the episode terminal:
            # the second latching tick finds ``allowed == open_now - floor <= 0`` and exhausts to
            # HOLD, leaving the runner on its protective stop. This never blocks risk REDUCTION that
            # matters — a situation severe enough to warrant leaving is a FULL_EXIT / EXIT_ONLY
            # (a FlattenDirective, which does not pass through here), and PARTIAL_EXIT is only ever
            # the conviction-softened leg. One partial episode per position, then hold-or-flatten.
            approval = directive.approval
            if getattr(plan.decision, "campaign_plan", None) is not None or plan.decision.situation is Situation.SIGNAL_DECAY or is_playbook_decision(
                plan.decision
            ):
                # Campaign proposals also reconcile an absolute Q/I/R target;
                # reapplying the fraction-of-residual episode floor would block
                # a later, genuinely smaller target. Their target/CAS is the bound.
                # S4 (quant REFUTE A/B fix): the signal ratchet reduces to an ABSOLUTE health-implied
                # target (``desired = runner + (1-runner)·health``, so open never drops below
                # ``runner_fraction`` = the runner floor) and self-latches (classify_signal_exit
                # abstains once ``open <= desired``). It is NOT the fraction-of-residual partial the
                # Zeno cap guards, so ``_cap_partial_reduce`` must not apply: pinning its first-fire
                # floor would (a) freeze the progressive scale-out at one episode and (b) — because a
                # capped-to-no-op SIGNAL_DECAY keeps winning the P3 election every tick — perpetually
                # SUPPRESS the EXHAUSTION/TREND/BREAKEVEN runner trails, leaving the runner on a frozen
                # SL. Bypassing lets each new health-low actually reduce; once latched, SIGNAL_DECAY
                # stops firing and the trails resume. No durable floor is persisted — the live
                # ``open_quantity`` is the ratchet's memory.
                #
                # R1-6: a declarative PLAYBOOK partial has the SAME shape and is bypassed for the SAME
                # reason — it reduces to an ABSOLUTE cumulative target of the ORIGINAL quantity, never a
                # fraction of the current residual re-applied per tick. Here the floor would not bound a
                # loop; it would silently delete the manual's SECOND declared step (the floor pinned by
                # the first leaves ``allowed == 0``). Termination is structural instead: finite ascending
                # steps whose fractions sum below 1, plus a fire test re-derived from the live quantity.
                # Unreachable on the live path — no playbook is injected there.
                partial_floor = campaign_partial_floor if getattr(plan.decision, "campaign_plan", None) is not None else None
            else:
                approval, partial_floor, exhausted = self._cap_partial_reduce(position, approval)
                if exhausted:
                    return _HOLD  # episode target already met (the partial budget is spent)
            result = self._market_reduce(
                plan, approval, position, mark, lease, now,
                tp1_partial=tp1_partial,
                partial_floor=partial_floor,
                funding_schedule=funding_schedule,
                campaign_dispatch_ref=campaign_dispatch_ref,
            )
            if result == "denied":
                return _HOLD
            if result == "partial":
                return _Outcome(partial=True)  # thin book — old bracket keeps protecting (F3)
            # PARTIAL GAP GUARD (grok REFUTE S1, 2026-08-05 — _rearm 과 동일 클래스의 partial
            # 인스턴스): 잔여 재무장+ALL_PROTECTIVE_LEGS supersede 도 구 STOP 판정자를 소거한다.
            # 미소진 hole 동안은 구 브래킷을 그대로 둔다 — 아래 no-stop-source 분기와 동일한
            # 기왕의 폴백 의미론(구 close_position STOP 이 잔여를 F1 로 계속 보호; gap 봉이
            # 구 STOP 을 관통했다면 exit 레인이 잔여를 거기서 청산하는 것이 정확한 회계).
            # hole 소진 후 REARM 경로(같은 가드)가 잔여 재무장을 회복한다.
            if self._has_live_stop_leg(position) and self._protective_eval_gap_exists(
                position, now
            ):
                logger.info(
                    "partial residual re-arm deferred (unconsumed exit-eval gap) position=%s",
                    self._position_id(position),
                )
                return _Outcome(reduced=True)
            # Full partial: re-arm the residual STOP(s) FIRST (no unprotected window), then cancel the
            # old legs — excluding the just-armed legs so a re-run never cancels its own re-arm. The
            # directive's residual_stop_price (a BE graft when BREAKEVEN_EARNED co-fired, 42j-a) raises
            # the residual stop to breakeven on this tick when it is more protective than the recorded.
            rearm_coids = self._arm_residual_stop(
                plan,
                position,
                mark,
                lease,
                now,
                graft_stop=directive.residual_stop_price,
                expected_protection_topology=expected_protection_topology,
            )
            if not rearm_coids:
                # No stop source to re-arm the residual: leave the old bracket in place (it still
                # protects the residual via F1) rather than strand it unprotected.
                return _Outcome(reduced=True)
            self._supersede(
                position,
                SupersedeScope.ALL_PROTECTIVE_LEGS,
                plan.decision.idempotency_key,
                lease,
                now,
                rearm_coids,
            )
            return _Outcome(reduced=True, rearmed=True)

        # RearmDirective / TightenDirective (stop-source protective re-arm).
        return self._rearm(plan, position, directive, mark, lease, now)

    # -- frame assembly ------------------------------------------------------

    def _assemble_frame(
        self,
        position: OpenProtectedPosition,
        snapshot: SymbolSnapshot,
        mark: float,
        scenarios: Mapping[str, object],
        now: datetime,
        *,
        kill_exit_required: bool | None = None,
        kill_exit_manual_origin: bool | None = None,
    ) -> ManageFrame:
        side = position.position_side
        entry = position.average_entry_price
        current_stop = self._stop_price(position)
        guard = self._liquidation_guard(position, side, now)
        invalidation_price = take_profit_1 = scenario_expiry = None
        invalidation_judgment_price = None
        invalidation_closed_confirmed: Optional[bool] = None
        invalidation_decisive: Optional[bool] = None
        invalidation_held: Optional[bool] = None
        time_budget_deadline = None
        exit_policy = None
        stored = scenarios.get(position.scenario_id)
        if stored is not None:
            candidate = stored.candidate
            invalidation_price = candidate.invalidation.boundary
            # The noise-buffer edge nearer entry begins judgment before the hard invalidation.
            # It is only carried when it is genuinely between entry and the hard boundary;
            # malformed/wrong-side geometry abstains here instead of crashing the manage tick.
            proposed_judgment = (
                invalidation_price + candidate.invalidation.noise_buffer
                if side is Side.LONG
                else invalidation_price - candidate.invalidation.noise_buffer
            )
            judgment_between = (
                invalidation_price <= proposed_judgment < entry
                if side is Side.LONG
                else entry < proposed_judgment <= invalidation_price
            )
            if judgment_between:
                invalidation_judgment_price = proposed_judgment
            # premature-stop 근본수정 (2026-07-23): 무효화 이탈을 intra-bar mark(wick)가 아니라 무효화
            # TF의 마지막 닫힌봉 종가로 확인한다. 엔트리와 동일한 closed_boundary evaluator 재사용(일관성).
            # 닫힌봉/TF 미가용(ValueError) 또는 leg 미발견 → None → classifier 가 mark 로 폴백(기존 거동,
            # fail-safe). 레지스트리(observation_rule→evaluator) 우회는 의도적: 관리층 STRUCTURAL_
            # INVALIDATION 은 *항상* boundary 만 봤지 무기별 엔트리 규칙(예: L2 POC pre-touch)은 안 봤다
            # (safety-auditor/quant 확인). 그러니 boundary 를 닫힌봉으로 확인하는 것은 전 무기에 보편타당
            # (경계는 가격 레벨이고, 그 레벨을 닫힌봉이 넘었나는 규칙 무관). 미래에 boundary 를 못 키잉하는
            # 비-closed-boundary 규칙이 생기면 evaluator 가 그 규칙엔 안 맞을 수 있으나, 그건 여전히 mark
            # 폴백 수준(fail-safe)이지 보호 약화가 아니다.
            leg = next(
                (lg for lg in candidate.legs if lg.leg_id == position.leg_id), None
            )
            if leg is not None:
                try:
                    invalidation_closed_confirmed = closed_boundary_invalidation_evaluator(
                        candidate, leg, snapshot
                    )
                except ValueError:
                    invalidation_closed_confirmed = None
                # S1 (2026-07-24) chop-shakeout 결정성 게이트: 닫힌봉이 경계를 넘었을 때(True)만 그 이탈이
                # ATR 노이즈 밴드를 넘는 결정적 이탈인지 판정한다. False(=marginal chop false-break)면
                # classifier 가 STRUCTURAL_INVALIDATION 을 억제(홀드) → premature-stop 방지. None(닫힌봉
                # 미이탈/ATR 미가용/게이트 휴면)이면 결정성 미기입 → classifier 기존 거동(발화) fail-safe.
                decisiveness = self._invalidation_decisiveness
                if (
                    invalidation_closed_confirmed
                    and decisiveness is not None
                    and decisiveness.enabled
                ):
                    mult = decisiveness.mult_for_regime(
                        snapshot.market_conditions.primary_regime
                    )
                    try:
                        verdict = closed_boundary_invalidation_decisive(
                            candidate,
                            leg,
                            snapshot,
                            atr_mult=mult,
                            atr_period=decisiveness.atr_period,
                        )
                    except Exception:
                        verdict = None
                    # False = marginal(억제). True/None = 발화(None = ATR 미가용 fail-safe).
                    invalidation_decisive = False if verdict is False else True
                # Reclaim-tolerance hold (2026-07-25 premature-stop 근본수정): when the CURRENT closed bar
                # breached, require the break to have PERSISTED one confirmation bar (prior closed bar also
                # beyond the boundary) before STRUCTURAL_INVALIDATION full-exits. A fresh single-bar break is
                # provisional → the classifier holds for ONE CLOSED INVALIDATION BAR (not one manage tick —
                # every manage tick within that bar re-reads the same series[-2], 3렌즈 정정); a next-bar
                # reclaim then closes back inside so
                # ``invalidation_closed_confirmed`` is False and nothing fires. Always on (a fixed 1-bar
                # confirmation, not a dial, §7-6); computed only under a confirmed breach so a non-breach /
                # mark-fallback leaves ``held`` None (classifier fail-safe single-bar fire, unchanged).
                if invalidation_closed_confirmed:
                    try:
                        invalidation_held = closed_boundary_invalidation_held(
                            candidate, leg, snapshot
                        )
                    except Exception:
                        invalidation_held = None
            # S2 (2026-07-22): carry the birth scenario's signal-driven exit declaration onto the
            # snapshot so the single manage path can read it (thesis_kind/style parameterization,
            # slices S3/S4). ``None`` until a weapon declares one (S6) → behaviour byte-identical.
            exit_policy = candidate.payoff.exit_policy
            # CHURN FIX (2026-07-22 라이브 실사고): a signal-driven scenario dies by SIGNAL DECAY (the
            # ratchet toward its runner) or a HARD line (invalidation / SL / liquidation / kill) — NOT a
            # clock. Suppress the clock exits SCENARIO_EXPIRED (candidate.expires_at) and
            # TIME_BUDGET_EXHAUSTED (max_holding_seconds, below) so a still-valid position is not
            # full-exited on a timer and immediately re-entered by a fresh scenario (대표님 "글러거면 청산
            # 왜한거임"). The design intent ("수명 없앰 — 가격 무효화로만 죽인다") reached single_leg
            # (expires_at=None) but not the other 16 weapons; this centralizes it for every exit_policy
            # scenario, on top of the hard lines which still bound it.
            #
            # WHAT THE SUPPRESSION IS *NOT* ABOUT (3채널 검수 2026-07-28). It removes the position's OWN
            # AGE as a killer. An OUTSIDE EVENT that ends the premise is a different class entirely: an
            # option expiry settles and the max-pain pin it created stops existing at that instant, so
            # holding past it is holding a thesis that is already dead. That line is a HARD line like
            # invalidation, not churn — a weapon declares it via ``ExitPolicy.external_deadline_at``
            # (default ``None`` = no external clock = suppression unchanged, which is every weapon but
            # the options-pin fade).
            scenario_expiry = None if exit_policy is not None else candidate.expires_at
            # S4 (2026-07-22): a scenario that DECLARES a signal-driven exit_policy has the signal
            # path (SIGNAL_DECAY) own its partials — suppress the price-target TP1 so the two never
            # both drive one scenario (single path, "TP 의존 제거"). And S1 made ``targets`` OPTIONAL,
            # so a TP-less scenario has an EMPTY target tuple — guard the ``targets[0]`` index (else
            # every tick crash-skips the position). Both cases leave take_profit_1 = None (safe: TP1
            # is a soft profit fact whose absence just abstains the price-target partial).
            if exit_policy is None and candidate.payoff.targets:
                # F5: a target on the wrong side of entry (a corrupt/mismatched scenario) would raise
                # in PositionSnapshot and crash-skip the whole position every tick. Abstain instead.
                target = candidate.payoff.targets[0].band.reference
                gain_side = target > entry if side is Side.LONG else target < entry
                take_profit_1 = target if gain_side else None
                # 42i-a repeated-TP1 fix: once a TP1 partial has banked (durable marker), suppress the
                # target so the classifier abstains — no re-partial each tick (the classifier is
                # unmodified; the frame owns the suppression).
                if position.tp1_consumed:
                    take_profit_1 = None
            # 42i-b time budget: the EARLIEST entry-fill instant + the scenario's max_holding_seconds.
            # SUPPRESSED for a signal-driven scenario (see the churn fix above) — the clock must not
            # full-exit a still-valid position. Anchored on ``first_fill_at`` (not the projection's LAST
            # observation, which a multi-fill entry would drift later = a fail-open budget); a missing
            # first-fill instant leaves the deadline unset (classifier abstains).
            #
            # EXTERNAL EVENT CLOCK wins over both branches when a weapon declares one: it is an
            # ABSOLUTE instant (not ``first_fill + budget``) and carries NO grace, because the event
            # does not wait for our fill — a position opened one minute before an option expiry gets
            # one minute, not a fresh budget. It is also independent of ``first_fill_at``: the premise
            # dies at that instant whether or not we recorded a fill time.
            if exit_policy is not None and exit_policy.external_deadline_at is not None:
                time_budget_deadline = exit_policy.external_deadline_at
            elif exit_policy is None and position.first_fill_at is not None:
                time_budget_deadline = position.first_fill_at + timedelta(
                    seconds=candidate.payoff.max_holding_seconds
                )
        # S5 (⑧-2): filled UNCONDITIONALLY — ``scaling_cap_active`` now consults this to close the
        # partial-then-add hole (``open <= initial`` after a partial hides the enlarged-position
        # phase-2 cap), so an exit_policy=None legacy scenario must carry it too. The pre-S5
        # exit_policy-gated skip saved one indexed read per legacy tick at the cost of that hole
        # (B1 잔여 S2); the read is a PK-indexed lookup on a small table — correctness wins.
        has_filled_add = bool(
            self._effect_store.filled_add_rung_ids(
                position.scenario_id, position.leg_id, position.symbol, side
            )
        )
        # S5-b: the ratchet's enlarged base — summed whenever an ADD actually filled (the flag
        # above is the cheap existence read; safety REFUTE S2-1: gating on exit_policy left a
        # snapshot carrying the CONTRADICTION has_filled_add=True ∧ add_filled_quantity=0.0 for
        # legacy scenarios, priming the next consumer to silently read an understated base — the
        # same correctness-over-one-indexed-read judgment as the flag itself).
        add_filled_quantity = (
            self._effect_store.filled_add_quantity(
                position.scenario_id, position.leg_id, position.symbol, side
            )
            if has_filled_add
            else 0.0
        )
        position_id = position_identity(
            position.scenario_id, position.leg_id, position.symbol, side.value
        )
        snap = PositionSnapshot(
            position_id=position_id,
            position_version=position.position_version,
            symbol=position.symbol,
            side=side,
            entry_price=entry,
            open_quantity=position.open_quantity,
            scenario_id=position.scenario_id,
            leg_id=position.leg_id,
            current_stop=current_stop,
            liquidation_guard_price=guard,
            take_profit_1=take_profit_1,
            invalidation_price=invalidation_price,
            invalidation_judgment_price=invalidation_judgment_price,
            invalidation_closed_confirmed=invalidation_closed_confirmed,
            invalidation_decisive=invalidation_decisive,
            invalidation_held=invalidation_held,
            initial_quantity=position.initial_quantity,
            scenario_expiry=scenario_expiry,
            time_budget_deadline=time_budget_deadline,
            exit_policy=exit_policy,
            has_filled_add=has_filled_add,
            add_filled_quantity=add_filled_quantity,
            # S3b self-latch: the durable partial-exit episode marker (first-write-wins across TP1 /
            # SIGNAL_DECAY / barrier). Non-None => an episode is open => the barrier producer abstains
            # so it banks once and then yields the P3 election to the protective trail (quant S1 fix).
            partial_episode_consumed=position.tp1_residual_floor is not None,
            # SPENT, not merely open — the same arithmetic ``_cap_partial_reduce`` uses to decide
            # ``exhausted``. A spent capped partial can no longer reduce anything, so it must stop
            # occupying the P3 election and starving the P4 trail (2026-08-11 c527 second instance).
            partial_budget_exhausted=_partial_budget_exhausted(position),
            partial_residual_floor=position.tp1_residual_floor,
            # The immutable per-position threshold document stamped at the entry fill. Decoded ONCE per
            # tick here: S2's consumers read their payoff-core thresholds off it (proof / giveback cap +
            # ladder / breakeven R / breakeven bar delay) and the decision journal records its birth
            # normalizers. A malformed/absent document degrades to ``None`` = the book thresholds (the
            # legacy state), never a tick failure.
            charter=self._position_charter(position),
        )
        # #7 / Slice-9: reuse the pre-gate SINGLE read when the caller supplied it (no dual read);
        # otherwise derive BOTH the exit flag AND its manual origin here for the reduce/protect-only
        # callers that assemble a frame directly (one authority read, never two).
        if kill_exit_required is None:
            fallback = self._kill_exit_decision(position.symbol, now)
            resolved_kill_exit_required = fallback is not None
            resolved_manual_origin = fallback.manual_origin if fallback is not None else False
        else:
            resolved_kill_exit_required = kill_exit_required
            resolved_manual_origin = bool(kill_exit_manual_origin)
        return ManageFrame(
            frame_id=f"manage:{snapshot.frame_id}:{position_id}",
            observed_at=snapshot.coherent_watermark,
            mark_price=mark,
            # Which price definition ``mark`` is on — a quote-anchored derived frame carries the
            # stream mid (``observe/live_frame``); the plain scan snapshot carries the premiumIndex
            # mark. Recorded beside the price in the decision journal (a mid is not a mark).
            mark_basis=mark_basis_for_frame(snapshot.frame_id),
            kill_exit_required=resolved_kill_exit_required,
            # Slice-9 (S2 carve-out origin): True only when the flattening reason is on the operator
            # MANUAL axis — the ONLY origin whose flatten out-ranks EXCHANGE_DEGRADED (a metric-origin
            # flatten yields to degraded's conservative protect-or-exit).
            kill_exit_manual_origin=resolved_manual_origin,
            # Aggregated ENTRY+ADD protection credit (effect store), NOT the entry projection's own
            # credit: after an 08 ADD the blended position is protected by the entry stop (entry_qty)
            # + the ADD-parented stop (add_qty), so the frame must see the SUM or PROTECTION_DEBT
            # would false-fire on the blended open every tick. ENTRY-only -> equals the entry
            # projection's protected_quantity (byte-identical to the prior value).
            protected_quantity=position.protected_quantity,
            position=snap,
        )

    def _kill_exit_required(self, symbol: str, now: datetime) -> bool:
        # Exit demand only for an operator-approved flatten reason (건의 2026-07-20: ``manual:`` active
        # by default). Never proxied from kill_entries (that entry gate must not flatten positions);
        # forbidden freq-kill / degradation reasons are code-hard vetoed inside the source.
        if self._kill_exit_source is None:
            return False
        return bool(self._kill_exit_source.exit_required(symbol, now))

    def _kill_exit_decision(
        self, symbol: str, now: datetime
    ) -> Optional["KillExitFlatten"]:
        """The FULL flatten disposition from ONE authority read (Slice-9), or ``None``.

        Prefers the source's structured ``flatten_decision`` (the concrete AuthorityKillExitSource).
        A minimal exit-only source (a fake without that method, exercised by some tests) degrades to
        the ``exit_required`` bool with no durable provenance: ``manual_origin=True`` preserves the
        pre-Slice-9 degraded-override behavior (the carve-out was unconditionally on), and a None
        ``tripped_at`` falls the 09 ``available_at`` back to the frame watermark (byte-identical to
        the prior lane). ``kill_epoch=None`` records no epoch payload (byte-identical to the prior
        minimal-fake lane, whose ``getattr(flatten_epoch)`` was absent).
        """
        if self._kill_exit_source is None:
            return None
        decide = getattr(self._kill_exit_source, "flatten_decision", None)
        if decide is not None:
            return decide(symbol, now)
        if self._kill_exit_source.exit_required(symbol, now):
            return KillExitFlatten(
                reason="", kill_epoch=None, manual_origin=True, tripped_at=None
            )
        return None

    def _kill_exit_estimate_case(
        self,
        position: OpenProtectedPosition,
        kill_exit: Optional["KillExitFlatten"],
        now: datetime,
        outcome: _Outcome,
    ) -> Optional[Tuple[str, str, str, str, Optional[int], Optional[datetime]]]:
        """Resolve (disposition, event_type, sequence, reason, epoch, tripped_at) or ``None``.

        Two kill-exit dispositions produce an evidence record, and both are priced by the SAME
        cost-honest evaluator (P2-KX — one arithmetic, no dual model). Both are resolved AFTER the
        tick's directive has executed (구조확정 2 — no measurement in front of a risk-reducing action):

          * FLATTEN on a METRIC axis (``daily_loss:``) -> ``kill_exit.flatten_estimate``: the cost of
            the exit this tick ACTUALLY made. Not an ex-ante number: the size and the mark are this
            tick's pre-exit frame values, while the BOOK is the one visible just after the exit, so a
            consumer must read it as "what this exit cost on the book around it", not "the price we
            saw before deciding". It keeps the promotion measurable — the evaluator does not go dark
            when the kill stops being a counterfactual.
          * OBSERVE (a dormant kill reason, ``drawdown:``) -> ``kill_exit.would_flatten``: the classic
            counterfactual — the kill demanded nothing, so there is no execution to gate on.

        DISPOSITION IS AN EXECUTION FACT, NOT A DEMAND (S2, codex REFUTE 2026-07-27). A flatten DEMAND
        does not always become a flatten: the claim can be refused (``_market_reduce`` -> "denied" ->
        HOLD), the elected directive can be something else entirely (a metric-origin flatten yields to
        EXCHANGE_DEGRADED's protect-or-exit and the tick REARMs), or a thin book fills only part of it.
        Recording ``flattened`` off the demand alone wrote a durable claim that the position was closed
        when it was not — and because the memo/``source_sequence`` dedup is per kill EPOCH, the real
        close on a later tick could never correct it, while the FIX-3 join deliberately PREFERS a
        ``flattened`` episode as "the decision that ended the position". A refused claim would then
        outrank the true exit in the learning plane. So:

          * the exit executed (fully or partially) -> record, ``flattened``;
          * anything else (denied claim / HOLD / a different directive / suppressed) -> return ``None``:
            no record AND no memo consumption, so the NEXT tick's real exit is still captured.
        """
        if kill_exit is not None:
            if kill_exit.manual_origin or not kill_exit.reason.strip():
                return None  # operator manual lane (or a degraded exit-only fake) — byte-identical
            if not (outcome.flattened or outcome.partial):
                logger.debug(
                    "kill-exit estimate skipped (demand did not execute this tick) position=%s "
                    "reason=%s",
                    self._position_id(position),
                    kill_exit.reason,
                )
                return None
            return (
                DISPOSITION_FLATTENED,
                "kill_exit.flatten_estimate",
                f"kill_exit_flatten_estimate:{kill_exit.kill_epoch}:"
                f"{kill_exit.reason}:{self._position_id(position)}",
                kill_exit.reason,
                kill_exit.kill_epoch,
                kill_exit.tripped_at,
            )
        observe = getattr(self._kill_exit_source, "observe_reason", None)
        if observe is None:
            return None  # exit-only source (minimal Protocol) — no counterfactual seam
        try:
            observation = observe(position.symbol, now)
        except Exception:
            logger.debug("kill-exit observe unavailable for %s", position.symbol)
            return None
        if observation is None:
            return None
        return (
            DISPOSITION_OBSERVED,
            "kill_exit.would_flatten",
            f"kill_exit_would_flatten:{observation.kill_epoch}:"
            f"{observation.reason}:{self._position_id(position)}",
            observation.reason,
            observation.kill_epoch,
            observation.tripped_at,
        )

    def _record_kill_exit_estimate(
        self,
        position: OpenProtectedPosition,
        frame: ManageFrame,
        mark: float,
        favorable_r: Optional[float],
        kill_exit: Optional["KillExitFlatten"],
        now: datetime,
        outcome: _Outcome,
    ) -> None:
        """Append the point-in-time COST-HONEST kill-exit valuation 09 event for this position.

        P2-KX. The pre-slice record was a MARK-only seed (reason / mark / favorable_r / open qty) —
        it valued the exit at a price nobody can trade at, so it read as if flattening were free. This
        records what the exit actually costs: the position walked out against the OPPOSITE side of the
        live public book, paying the taker fee and the latency adverse move
        (:func:`auto_trade.position.kill_counterfactual.estimate_kill_flatten`, which composes the SAME
        ``simulate_aggressive_fill`` the live reduce path uses — no second fill model). The mark-only
        number is kept alongside as ``mark_only_net_r`` so ``cost_r`` states exactly what the old seed
        hid — split into ``execution_cost_r`` (fee + book walk + latency) and ``drift_r`` (the price
        move between the frame mark and the book), because the two are on DIFFERENT clocks and only
        the former is an execution cost.

        CALL ORDER (구조확정 2): the caller invokes this AFTER ``_execute_plan`` for BOTH lanes — see
        ``_manage_position``. Nothing here may run in front of an executing directive.

        EXECUTION FACTS (S2 — a demand is not an outcome): ``outcome`` gates the flatten lane in
        :meth:`_kill_exit_estimate_case` (no record at all unless the exit really executed) and, for a
        PARTIAL fill, the payload states so: ``executed_quantity`` is MEASURED (the durable open
        quantity before vs after this tick, not a simulation) and ``complete`` is forced False, which
        keeps the 09 join's comparability gate fail-closed — a partially covered exit is not
        comparable, in the same R unit, with a whole position's realized R.

        Fail-soft by contract (mirrors :meth:`_record_decision`): the manage tick's job is to protect
        an open position, so an observation-plane fault (a locked db, an unavailable book, a reader
        raise) is logged and swallowed, never aborting the tick — and a depth failure degrades to the
        mark-only seed (the cost keys are simply ABSENT, never zero-filled) rather than losing the
        episode. No-op when the ledger or the kill source is unwired.

        Dedup — one event per (reason, position, kill epoch): the ``source_sequence`` is deterministic
        in exactly those three, so the FIRST tick of a kill episode appends and a later tick's differing
        point-in-time snapshot (a new mark/book) collides on it -> the expected :class:`EventConflict`
        is swallowed (a same-tick crash-retry reproduces the SAME event_id and is an idempotent no-op).
        The in-process ``_kill_estimate_keys`` memo short-circuits BEFORE the depth fetch, so a kill
        that stays tripped for hours costs exactly one public-book read per (position, episode) instead
        of one per tick on the protective path.

        The write clocks (event_time / observed_at / ingested_at) are the frame watermark (mirrors
        :meth:`_record_decision`), NOT wall-clock ``now``. This is LOAD-BEARING for the crash-retry
        idempotency above — a wall-clock clock would make a retry a distinct event_id (a spurious
        conflict) — and it keeps the record on the same point-in-time plane as the decision events (the
        position state IS the watermark's). The AVAILABILITY is anchored at ``max(watermark,
        tripped_at, book.as_of)``: the payload carries kill-authority knowledge (reason + epoch, the
        Slice-10 rule) AND book knowledge, so on a STALE frame the record must not be replay-visible
        before EITHER the kill tripped or the book that priced it existed (no-lookahead).
        """
        if self._event_ledger is None or self._kill_exit_source is None:
            return
        case = self._kill_exit_estimate_case(position, kill_exit, now, outcome)
        if case is None:
            return
        disposition, event_type, source_sequence, reason, kill_epoch, tripped_at = case
        if source_sequence in self._kill_estimate_keys:
            return  # this (reason, position, episode) is already durable — skip the book fetch
        position_id = frame.position.position_id
        # Finite-symmetry with mark (upstream _mark gate) / favorable_r (_favorable_r gate): a non-finite
        # open quantity would make build_event's allow_nan=False raise into the swallow below (a silent
        # drop), so abstain explicitly instead (결측=기록 없음, never a masked exception). Practically
        # unreachable (shadow fills persist finite positive qty) but closes the asymmetry at the source.
        if not math.isfinite(position.open_quantity):
            logger.debug(
                "kill-exit estimate skipped (non-finite open_quantity) position=%s", position_id
            )
            return
        watermark = frame.observed_at
        available_at = watermark
        if tripped_at is not None and tripped_at > watermark:
            available_at = tripped_at
        payload: dict[str, object] = {
            "reason": reason,
            "kill_epoch": kill_epoch,
            "mark": mark,
            # WHICH DEFINITION THIS NUMBER IS (WS 2차, 2026-09-05). The runtime now holds two
            # current-price definitions (``_live_price``), so a bare ``mark`` column in a durable
            # ledger is ambiguous to any later reader. It is stamped ``snapshot_mark`` and NOT
            # substituted with the live quote mid on purpose: ``drift_r`` below is defined as the
            # move between THE FRAME MARK and the executing book, and swapping in a quote mid would
            # silently collapse that measurement toward zero — the number would still be computable
            # and would no longer mean what its name says.
            "mark_basis": SNAPSHOT_MARK_BASIS,
            "favorable_r": favorable_r,
            "open_quantity": position.open_quantity,
            "disposition": disposition,
        }
        estimate = self._kill_flatten_estimate(position, mark, disposition, now)
        if estimate is not None:
            payload.update(estimate.payload())
            if estimate.book_as_of > available_at:
                available_at = estimate.book_as_of
        if disposition == DISPOSITION_FLATTENED:
            # What the exit ACTUALLY did, measured against the durable account (never simulated): the
            # open quantity this tick removed. A PARTIAL fill also forces ``complete`` False so the 09
            # comparability gate cannot treat a half-covered exit as a whole-position flatten — the
            # valuation's own ``complete`` describes the book walk it simulated on the post-exit book,
            # which can disagree with what the (earlier, thinner) executing book actually absorbed.
            executed = position.open_quantity - self._current_open_quantity(position)
            if math.isfinite(executed):
                payload["executed_quantity"] = max(executed, 0.0)
            if outcome.partial:
                payload["complete"] = False
        try:
            event = build_event(
                event_type=event_type,
                source="manage",
                source_sequence=source_sequence,
                payload=payload,
                event_time=watermark,
                observed_at=watermark,
                ingested_at=watermark,
                available_at=available_at,
                schema_version=1,
                position_id=position_id,
                frame_id=frame.frame_id,
                policy_version=getattr(self._kill_exit_source, "policy_version", None),
            )
            self._event_ledger.append(event)
        except EventConflict:
            # Dedup no-op: this (reason, position, kill epoch) was already recorded on an earlier tick
            # (the episode is captured once, at its first observing tick).
            logger.debug(
                "kill-exit estimate already recorded position=%s epoch=%s",
                position_id,
                kill_epoch,
            )
        except Exception:
            logger.warning(
                "kill-exit estimate append failed position=%s", position_id, exc_info=True
            )
            return  # a transient sink fault must be RETRIED next tick — do not memoize it
        # Memoized only after the write reached a terminal state (appended or already durable). Bounded
        # so a flapping kill (a new epoch per trip) cannot grow it without limit; clearing only costs a
        # redundant depth fetch, since the durable conflict remains the real dedup authority.
        if len(self._kill_estimate_keys) >= _KILL_ESTIMATE_MEMO_LIMIT:
            self._kill_estimate_keys.clear()
        self._kill_estimate_keys.add(source_sequence)

    def _kill_flatten_estimate(
        self,
        position: OpenProtectedPosition,
        mark: float,
        disposition: str,
        now: datetime,
    ) -> Optional[KillFlattenEstimate]:
        """The executable flatten valuation for this position, or ``None`` (book unavailable).

        Prices the exit on the SAME public depth + fee + latency inputs the live reduce path uses
        (``_book_source.depth`` -> ``_shadow_book`` -> the shared aggressive-fill model). PIT: the fill
        is accepted at the instant the book was actually received (``book.as_of``), exactly like
        :meth:`_fill_reduce`, so the valuation can never consume liquidity from after its own clock.

        ``None`` (never a fabricated price) when the book is missing/unusable — the caller then records
        the mark-only seed with the cost keys absent.
        """
        try:
            depth = self._book_source.depth(position.symbol, self._depth_limit)
            book = self._shadow_book(position.symbol, depth)
            return estimate_kill_flatten(
                disposition=disposition,
                position_side=position.position_side,
                open_quantity=position.open_quantity,
                average_entry_price=position.average_entry_price,
                initial_risk_cash=position.initial_risk_cash,
                initial_quantity=position.initial_quantity,
                mark=mark,
                book=book,
                accepted_at=book.as_of,
                taker_fee_rate=self._taker_fee_rate,
                latency_adverse_move_bps=self._latency_adverse_move_bps,
            )
        except Exception:
            logger.debug(
                "kill-exit executable valuation unavailable for %s (mark-only seed recorded)",
                position.symbol,
                exc_info=True,
            )
            return None

    def _flow_reads(self, symbol: str, as_of: datetime) -> FlowReads:
        """The 42i-h flow reads plus an explicit source-status for this frame.

        Returns ``None`` when no reader is wired (byte-identical to the pre-producer dormant seam) OR
        when the reader raises (fail-soft — an observation-plane fault must never abort protection of
        an open position). ``as_of`` is the frame's coherent watermark, so every history query ceilings
        at the decision instant (no lookahead: a later scan's observation is never read).
        """
        if self._flow_reads_source is None:
            return FlowReads(
                source_status="unwired", source_reason="flow_reads_source_unwired"
            )
        try:
            return self._flow_reads_source.read(symbol, as_of)
        except Exception as exc:
            logger.debug("flow reads unavailable for %s", symbol, exc_info=True)
            return FlowReads(
                source_status="error", source_reason=f"{type(exc).__name__}:read_failed"
            )

    def _liquidation_guard(
        self, position: OpenProtectedPosition, side: Side, now: datetime
    ) -> Optional[float]:
        """Isolated projected-liquidation guard, or ``None`` to abstain (P0 degraded fail-safe).

        margin = open_qty · avg_entry / entry_leverage; guard = the projected liquidation price
        moved toward entry by ``limits.liquidation_buffer_fraction`` of the entry gap (a
        conservative force-exit level strictly on the loss side). Any unavailable input (no
        bracket, degenerate math, or a guard that would not sit on the loss side) yields ``None``
        — an EXCEPTIONAL state (classifier -> EXCHANGE_DEGRADED), not the常시 default.
        """
        try:
            bracket = self._bracket_source.current(position.symbol, now)
            mmr = float(bracket.maintenance_margin_rate)
            entry = position.average_entry_price
            quantity = position.open_quantity
            leverage = position.entry_leverage
            if leverage <= 0 or quantity <= 0 or entry <= 0:
                return None
            margin = quantity * entry / leverage
            liq = projected_liquidation_price(
                side=side,
                entry_price=entry,
                quantity=quantity,
                margin=margin,
                bracket_mmr=mmr,
            )
            buffer = self._limits.liquidation_buffer_fraction
            if side is Side.LONG:
                guard = liq + buffer * (entry - liq)
                if not (math.isfinite(guard) and 0 < guard < entry):
                    return None
            else:
                guard = liq - buffer * (liq - entry)
                if not (math.isfinite(guard) and guard > entry):
                    return None
            return guard
        except Exception:
            logger.debug("liquidation guard unavailable for %s", position.symbol)
            return None

    def _stop_price(self, position: OpenProtectedPosition) -> Optional[float]:
        """The MOST-PROTECTIVE active STOP price across ALL legs (batch-2 S2 — side-aware).

        A post-ADD position carries one STOP per funded parent (ENTRY + each ADD). In steady state the
        re-arm keeps them at one price, but during a transient (e.g. a partial parent re-arm) they can
        differ; returning the FIRST leg's price could surface a stale/looser value into the frame's
        current_stop and the ADD F3/liquidation-buffer sizing. Selecting the tighter (LONG max /
        SHORT min) is fail-safe: it never under-states the protection the position actually has.
        """
        prices = [
            leg.stop_price
            for leg in position.protective_legs
            if leg.order_kind is OrderKind.STOP_MARKET
            and not leg.projection.terminal
            and leg.stop_price is not None
        ]
        if not prices:
            return None
        return max(prices) if position.position_side is Side.LONG else min(prices)

    def _mark(self, snapshot: SymbolSnapshot) -> Optional[float]:
        observed = snapshot.fields.get(MARK_FIELD)
        if observed is None or observed.meta.quality is not FieldQuality.VALID:
            return None
        value = observed.value
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value <= 0
        ):
            return None
        return float(value)

    def _live_price(self, symbol: str):
        """The stream plane's freshest TRADEABLE mid for ``symbol``, or ``None`` to keep the mark.

        WHY A SECOND PRICE EXISTS AT ALL (2026-09-05, WS 2차). ``_mark`` reads the coherent
        snapshot's premiumIndex MARK, and the scan publishes that snapshot on a ~45s cadence while
        this tick runs every ~5s — so roughly nine manage ticks re-answer every question against one
        frozen price (the same arithmetic ``_record_decision``'s intra-frame suppression documents).
        The public quote stream is <=1s old and is the same book ``execute/shadow`` walks, so for the
        subset of questions that are genuinely about "right now" it is the better reading.

        WHAT IT IS NOT. A mid is not a mark: they are different definitions (:data:`QUOTE_MID_BASIS`
        vs :data:`SNAPSHOT_MARK_BASIS`) separated by the basis. So this returns a LABELLED reading
        rather than a bare float, and every consumer below states which label it judged on.

        HOW IT REACHES ``ManageFrame.mark_price`` (2026-09-05, live decision frame). Substituting the
        mid into a frame whose watermark stayed at the scan capture would backdate post-watermark
        knowledge into a digested record (a lookahead) and make crash-retry availability wall-clock-
        varying — the ``pending_since`` note at ``_record_decision`` measured exactly that. So the
        frame is NOT patched: ``_live_snapshot`` derives a NEW coherent snapshot whose ``mark`` is the
        quote AND whose ``captured_at`` / ``coherent_watermark`` are the quote's own clocks
        (``observe/live_frame.overlay_live_quote``), so ``observed_at`` = ``available_at`` moves WITH
        the price and the same quote event reproduces the same ``frame_id`` / ``decision_id`` on a
        retry. The frame records which basis it judged on (``ManageFrame.mark_basis``).

        Duck-typed seam (``getattr``), exactly like the D6 census's ``local_book_census``: a REST
        source, a replay source, or a reduce/protect-only test source has no such method and every
        consumer then keeps the snapshot mark byte-identically.
        """
        reader = getattr(self._book_source, "live_quote_mid", None)
        if not callable(reader):
            return None
        try:
            reading = reader(symbol)
        except Exception:  # noqa: BLE001 — an observation plane never aborts a protective tick
            logger.warning("live quote mid unavailable symbol=%s", symbol, exc_info=True)
            return None
        if reading is None:
            return None
        mid = getattr(reading, "mid", None)
        # The LABEL is validated, not assumed: an unlabelled (or differently-labelled) reading would
        # let a consumer below record "quote_mid" over a number that is not one — the silent
        # substitution this whole seam exists to prevent.
        if (
            getattr(reading, "basis", None) != QUOTE_MID_BASIS
            or isinstance(mid, bool)
            or not isinstance(mid, (int, float))
            or not math.isfinite(mid)
            or mid <= 0
        ):
            logger.debug("live quote mid rejected (unusable reading) symbol=%s", symbol)
            return None
        return reading

    def _valid_field_value(self, snapshot: SymbolSnapshot, name: str) -> Optional[float]:
        """A finite VALID positioning field value (any sign), or ``None`` to abstain (42i-e).

        Same VALID/finite gate as ``_mark`` but WITHOUT the positivity guard: funding and the crowd
        divergence-z are legitimately negative and long_short_ratio is a positive ratio, so a sign
        constraint belongs in each disqualifier predicate, not here. A STALE/MISSING field (absent
        by key or non-VALID grade) -> ``None`` -> the predicate abstains (결측=발화 없음).
        """
        observed = snapshot.fields.get(name)
        if observed is None or observed.meta.quality is not FieldQuality.VALID:
            return None
        value = observed.value
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
        ):
            return None
        return float(value)

    @staticmethod
    def _declared_disqualifiers(stored: Optional[object]) -> Tuple[str, ...]:
        """The live scenario's declared thesis disqualifier labels, or ``()`` (abstain) if absent."""
        if stored is None:
            return ()
        return tuple(stored.candidate.thesis_plan.disqualifiers)

    def _unknown_orders_for(self, position: OpenProtectedPosition) -> bool:
        """Whether any of this position's orders is durably in UNKNOWN_RECONCILE (Goal §4.3-4).

        The real durable read (never a literal): counts the position's own orders in the
        UNKNOWN_RECONCILE effect state. 0 in the deterministic shadow venue today (no reconcile
        producer), so this is normally False; it also gates the lifecycle's UNKNOWN_RECONCILE state.
        """
        return (
            self._effect_store.count_unknown_orders_for_position(
                position.scenario_id,
                position.leg_id,
                position.symbol,
                position.position_side,
            )
            > 0
        )

    def _planned_add_leg(
        self,
        stored: Optional[object],
        position: OpenProtectedPosition,
        frame_id: Optional[str] = None,
        unit_budget: Optional[int] = None,
    ) -> Optional[PlannedAddLeg]:
        """The scenario's ADD-role leg as a ``PlannedAddLeg`` when AVAILABLE for a fresh add, else None.

        CONSUMPTION SSOT = the DURABLE effect store (batch-2 S1-2), NOT the scenario-store leg mark:
        a rung is consumed when a (partly) filled 08 ADD order carries its ``planned_add_leg_id``
        (:meth:`filled_add_rung_ids`) — recorded atomically with the fill. This closes the
        arm->mark crash-window double-add (the scenario mark was non-atomic with the fill, so a lost
        mark let the SAME rung re-fire under a fresh version-bumped add_coid). It also RELAXES the
        42i-f fail-CLOSED to a precise clean-cancel re-open: a ZERO-FILL terminal rung (a fully
        un-filled CANCELLED) is NOT in the filled set, so it is re-available; only a genuinely-filled
        (or partial-then-cancelled) rung stays consumed.

        A candidate carries at most one ``LegRole.ADD`` leg (roles are unique) — now genuinely emitted
        by the ladder producer and consumed HERE by the 08 lane. The 05-lane in-flight guard
        (``_ADD_LEG_REOPEN_STATES`` allow-list) is still DORMANT today (the ladder rung is an
        08-consumed scenario leg, never armed by the 05 ENTRY watcher, so no 05-lane ``LegRole.ADD``
        ENTRY order exists), but kept so a future 05 LEG2 order in flight for this add-leg cannot be
        raced by an 08 ADD; pre-order / terminal LegRuntime states leave the rung to the durable fill
        check.
        """
        if stored is None:
            return None
        filled = self._effect_store.filled_add_rung_ids(
            position.scenario_id,
            position.leg_id,
            position.symbol,
            position.position_side,
        )
        add_leg = next(
            (leg for leg in stored.candidate.legs if leg.role is LegRole.ADD), None
        )
        if add_leg is not None:
            # Fee-covered LADDER rung (unchanged path): a real (low, high) pullback band.
            if add_leg.leg_id in filled:
                return None  # durably consumed by a filled 08 ADD order (never re-fire)
            runtime = next(
                (sl.runtime for sl in stored.legs if sl.leg_id == add_leg.leg_id), None
            )
            if runtime is not None and runtime.state not in _ADD_LEG_REOPEN_STATES:
                return None  # a 05 LEG2 order is in flight / terminal for this leg (dormant guard)
            target_near_edge = self._scenario_target_near_edge(
                stored.candidate, position.position_side
            )
            leg1 = next(
                (leg for leg in stored.candidate.legs if leg.role is LegRole.LEG1),
                None,
            )
            if leg1 is None:
                return None  # malformed ladder cannot prove its birth entry edge
            return PlannedAddLeg(
                leg_id=add_leg.leg_id,
                band=(add_leg.band.low, add_leg.band.high),
                target_near_edge=target_near_edge,
                ladder_entry_near_edge=(
                    leg1.band.low
                    if position.position_side is Side.LONG
                    else leg1.band.high
                ),
            )
        # NO fee-covered ladder rung -> a PERMISSION-ONLY PYRAMID plan (2026-07-23 #1-body 불타기 부활).
        # The winner add anchors its OWN dynamic band (pyramid_add_band); permission is granted by
        # thesis_kind — MOMENTUM/CONTINUATION get it, MEAN_REVERSION and a policy-less scenario get NO
        # plan (adverse late-chase; ExitStyle.SCALP is NOT separately gated). The fee-covered ladder RUNG is
        # deliberately NOT synthesized (adverse-selected 물타기, ladder.py:121-134).
        #
        # PYR-1 (2026-07-26) UNIT CAP — the single-add-per-scenario rule is replaced by the Turtle unit
        # cap (``AddConfig.pyramid_max_adds``, default 3 adds = LEG1 + 3 = 4 units), decided by the pure
        # :func:`~auto_trade.position.adds.pyramid_permission` off the SAME durable consumption set this
        # method already reads. No new state, and the LADDER rung above is untouched by the cap.
        #
        # S2-2 FRAME LATCH: the cushion bound caps how BIG one unit may be, not how MANY units a single
        # observation window may issue — with a frozen frame (same watermark across ~30s of ticks) a
        # chain of small 06-approved units could still stack, each paying its own taker round trip. So a
        # permission is issued at most ONCE per (position, frame): the next unit needs a NEW frame (a
        # fresh scan window), which is also the only way the reads that justify it can have changed.
        exit_policy = stored.candidate.payoff.exit_policy
        if exit_policy is None or exit_policy.thesis_kind is ThesisKind.MEAN_REVERSION:
            return None
        # The SAME composite identity the directives/journal use (``_position_id``), never a second
        # derivation — the retirement latch is keyed on the id CancelRestingDirective carries.
        position_id = self._position_id(position)
        if self._add_frame_latched(position_id, PYRAMID_LEG_PREFIX, frame_id):
            return None  # already issued a pyramid permission on this frame
        permission = pyramid_permission(
            position.scenario_id,
            filled,
            self._add_config,
            retired=position_id in self._pyramid_retired,
            unit_budget=unit_budget,
        )
        if permission is not None:
            self._latch_add_frame(position_id, PYRAMID_LEG_PREFIX, frame_id)
        return permission

    @staticmethod
    def _scenario_target_near_edge(candidate, side: Side) -> Optional[float]:
        """A scenario candidate's reward objective, reduced to the band edge NEAREST entry.

        ONE derivation for both add families that need it (ADD-1 S3): the LADDER rung on the
        position's birth scenario and the SECONDARY rung on a fresh scenario. The conservative edge
        (LONG low / SHORT high) is the nearest point that still counts as reaching the objective, so
        pricing it against the fee floor can only UNDER-state the reward. Priority: the exit policy's
        structural ceiling (the thesis's own structural objective) else the first declared target
        band; neither present -> ``None`` (open runway / signal-only, no fixed coordinate to prove).
        """
        payoff = candidate.payoff
        exit_policy = payoff.exit_policy
        target_band = (
            exit_policy.structural_ceiling
            if exit_policy is not None and exit_policy.structural_ceiling is not None
            else payoff.targets[0].band
            if payoff.targets
            else None
        )
        if target_band is None:
            return None
        return target_band.low if side is Side.LONG else target_band.high

    def _secondary_reads(
        self, scenarios: Mapping[str, object], position: OpenProtectedPosition
    ) -> Tuple[FreshScenarioRead, ...]:
        """Project this symbol's OTHER live scenarios into :class:`FreshScenarioRead` (P2-M6 ③).

        Source = the tick's existing active-scenario map, so there is no second store read and no
        second availability clock. Per candidate:

        * ``available_at`` = ``candidate.created_at`` — the scenario's own birth/availability instant.
          The pure producer's PIT gate then drops anything newer than the frame watermark.
        * ``entry_band`` = the LEG1 leg's band (the scenario's declared entry zone). A candidate with
          no LEG1 is skipped: without a declared entry zone there is no secondary geometry to own.
        * ``invalidation_price`` = ``candidate.invalidation.boundary``.
        * ``evidence_digest`` = ``candidate.input_digest`` (dedup + provenance).
        * ``target_near_edge`` (ADD-1 S3) = the candidate's OWN reward objective, reduced to the band
          edge nearest entry, resolved by :meth:`_scenario_target_near_edge` — the SAME derivation the
          LADDER rung uses on the position's birth scenario (structural ceiling first, else the first
          declared target band). It is what lets 06 price a secondary add's REWARD at all (S03: the
          gate is now the break-even ``net_reward > 0`` of the shared economic geometry, not the
          demoted ``target_reward_under_fee_floor`` fee multiple); a candidate with no derivable
          objective yields ``None`` and the permission refuses the add.

        The position's OWN birth scenario is excluded here as well as in the pure producer (a
        secondary signal is by definition a different scenario) — belt and braces, and it keeps this
        projection honest about what it is handing over. A candidate whose geometry does not validate
        (a malformed band / an invalidation on the profit side) is SKIPPED with a log rather than
        aborting the tick: one bad scenario must not cost this position its management tick.
        """
        reads: list[FreshScenarioRead] = []
        for stored in scenarios.values():
            candidate = getattr(stored, "candidate", None)
            if candidate is None or candidate.symbol != position.symbol:
                continue
            if candidate.scenario_id == position.scenario_id:
                continue
            leg1 = next(
                (leg for leg in candidate.legs if leg.role is LegRole.LEG1), None
            )
            if leg1 is None:
                continue
            try:
                reads.append(
                    FreshScenarioRead(
                        scenario_id=candidate.scenario_id,
                        strategy_id=candidate.strategy_id,
                        symbol=candidate.symbol,
                        side=candidate.side,
                        available_at=candidate.created_at,
                        entry_band=(leg1.band.low, leg1.band.high),
                        invalidation_price=candidate.invalidation.boundary,
                        evidence_digest=candidate.input_digest,
                        target_near_edge=self._scenario_target_near_edge(
                            candidate, candidate.side
                        ),
                        regime=(
                            None
                            if candidate.charter_spec is None
                            else candidate.charter_spec.birth_regime
                        ),
                    )
                )
            except ValueError as exc:
                logger.info(
                    "skipping a malformed secondary scenario read scenario=%s symbol=%s reason=%s",
                    candidate.scenario_id,
                    candidate.symbol,
                    exc,
                )
        return tuple(reads)

    def _execute_cancel_resting(
        self, directive: CancelRestingDirective, now: datetime
    ) -> bool:
        """Retire a planned add rung durably (42j-b) — a scenario-store leg CAS to INVALIDATED.

        NOT a physical order cancel: the 08 lane holds no resting physical order for a planned add
        rung; the rung lives only as a scenario-store ``LegRole.ADD`` leg. Transitioning it to
        INVALIDATED moves it OUT of ``_ADD_LEG_REOPEN_STATES``, so ``_planned_add_leg`` returns None on
        every future tick and a LADDER can never re-arm it (``이후 LADDER 미발화``). Idempotent and
        crash-safe: a monotonic +1 CAS (a lost race re-reads next tick), a deterministic event id, and
        an early return when the rung is already gone (reaped) or already out of the re-open states.
        Retirement is legal from EVERY re-open state — WAITING/APPROACHING/ARMED AND CANCELLED (the
        zero-fill clean-cancel re-open): CANCELLED was added to the lifecycle ``_INVALIDATABLE`` set so
        the permanent-death transition of a re-openable rung succeeds (grok REFUTE batch-2 S2-1). The
        remaining ``ValueError`` guard covers only a genuine illegal transition / time regress (a
        fail-safe no-op retried next tick), never the CANCELLED case.
        """
        # PYR-1 S2-3 — a PYRAMID permission has no scenario leg row (its id is synthetic), so the
        # scenario-store CAS below can never retire it and used to fall through the ``stored_leg is
        # None`` arm as a SILENT no-op. Handled first and explicitly: journal it (a retirement that
        # leaves no trace is indistinguishable from one that never fired) and latch the permission off
        # so it is not simply re-derived on the next tick. Reachability today: the SCALE_IN_INVALIDATED
        # producer is gated on a REAL ladder rung (``service._plan_has_ladder_rung``), so no pyramid id
        # currently reaches here — this is the lock that keeps a future wiring honest rather than a
        # live-leak fix. Caveat (documented, not hidden): the latch is IN-PROCESS. A durable tombstone
        # would need a new store surface (the consumption SSOT ``filled_add_rung_ids`` only registers
        # FILLED orders), so a restart re-opens the permission — bounded by the thesis re-check that
        # gates every add (a still-dead thesis blocks production at ≤P2 again).
        if directive.planned_add_leg_id.startswith(f"{PYRAMID_LEG_PREFIX}:"):
            self._pyramid_retired.add(directive.position_id)
            logger.info(
                "manage cancel_resting retired_pyramid_permission position=%s scenario=%s leg=%s reason=%s",
                directive.position_id,
                directive.scenario_id,
                directive.planned_add_leg_id,
                directive.reason,
            )
            return True
        stored_leg = self._scenario_store.read_leg(
            directive.scenario_id, directive.planned_add_leg_id
        )
        if stored_leg is None:
            # A reaped scenario row — nothing to retire, but never silent (the census would otherwise
            # show a retirement directive with no outcome at all).
            logger.info(
                "manage cancel_resting skipped (scenario leg row already reaped) scenario=%s leg=%s",
                directive.scenario_id,
                directive.planned_add_leg_id,
            )
            return False
        runtime = stored_leg.runtime
        if runtime.state not in _ADD_LEG_REOPEN_STATES:
            return False  # already retired / consumed / in-flight — the rung is not re-available
        event = EntryEvent(
            event_id=(
                f"scale-in-invalidated|{directive.idempotency_key}"
                f"|{directive.planned_add_leg_id}"
            ),
            scenario_id=directive.scenario_id,
            leg_id=directive.planned_add_leg_id,
            kind=EntryEventType.INVALIDATED,
            revision=runtime.revision + 1,
            occurred_at=now,
        )
        try:
            retired = reduce_leg(runtime, event)
        except ValueError:
            # Every re-open state (incl. CANCELLED) is now INVALIDATABLE, so this only fires on a
            # genuine illegal transition / time regress — a fail-safe no-op retried next tick, never a
            # crash of the per-position tick.
            logger.info(
                "manage cancel_resting skipped (illegal transition/time regress) scenario=%s leg=%s state=%s",
                directive.scenario_id, directive.planned_add_leg_id, runtime.state.value,
            )
            return False
        landed = self._scenario_store.apply_leg_event(
            directive.scenario_id,
            directive.planned_add_leg_id,
            retired,
            expected_revision=runtime.revision,
        )
        logger.info(
            "manage cancel_resting %s scenario=%s leg=%s reason=%s",
            "retired" if landed else "lost_cas",
            directive.scenario_id,
            directive.planned_add_leg_id,
            directive.reason,
        )
        return landed

    @staticmethod
    def _add_cell_key(
        stored: Optional[object], snapshot: SymbolSnapshot, side: Side
    ) -> Optional[CellKey]:
        """The ADD re-approval cell_key (candidate strategy/style + CURRENT regime + position side).

        06 cross-checks ``edge.cell_key == intent.cell_key`` at the 42i-g re-approval, so the intent
        is keyed on the CURRENT regime a fresh edge would carry (and the position's own side).
        ``None`` when the scenario or a resolvable regime is unavailable (the intent then defers).
        """
        if stored is None:
            return None
        regime = snapshot.market_conditions.primary_regime
        if regime is None or regime is MarketRegime.UNKNOWN:
            return None
        candidate = stored.candidate
        try:
            return CellKey(
                strategy_id=candidate.strategy_id,
                regime=regime.value,
                side=side,
                style=candidate.style,
            )
        except (ValueError, AttributeError):
            return None

    @staticmethod
    def _birth_cell_key(
        stored: Optional[object], position: OpenProtectedPosition
    ) -> Optional[CellKey]:
        """The position's BIRTH attribution cell (P2-D0-c) — for the durable decision record only.

        Deliberately NOT :meth:`_add_cell_key`: that one keys an ADD *re-approval* on the CURRENT
        regime (06 cross-checks it against a fresh edge), whereas attribution asks "which weapon/cell
        opened this exposure" and must therefore use the regime bound at OPEN — the immutable entry
        order fact ``OpenProtectedPosition.birth_regime`` (the same value the 42i-d REGIME_TRANSITION
        fact reads). Using the current regime here would relabel a position's owner mid-flight and make
        the loss attribution non-reproducible.

        Every axis comes from the IMMUTABLE ENTRY ORDER FACTS (HF-2 item 5b): ``birth_regime`` /
        ``birth_strategy_id`` / ``birth_style``. The live scenario row is only a FALLBACK for a legacy
        entry whose facts predate the stamp, because that row is reaper-eligible — sourcing the cell
        there erased the axes for exactly the closed positions attribution cares about, and left the
        manage plane naming a different owner than ``learn/exit_review`` (which reads order facts).
        ``None`` when no source has the axes — the record then carries no cell rather than a guess.
        """
        if position.birth_regime is None:
            return None
        strategy_id = position.birth_strategy_id
        style = position.birth_style
        if strategy_id is None or style is None:
            candidate = getattr(stored, "candidate", None)
            strategy_id = strategy_id or getattr(candidate, "strategy_id", None)
            style = style or getattr(candidate, "style", None)
        try:
            return CellKey(
                strategy_id=strategy_id,
                regime=position.birth_regime,
                side=position.position_side,
                style=style,
            )
        except (ValueError, AttributeError, TypeError):
            return None

    def _closed_candles(self, snapshot: SymbolSnapshot):
        # Already truncated to the coherent watermark by SymbolSnapshot construction (closed
        # bars only) — the 42e closed-bar contract the service re-validates.  The fixed suffix
        # prevents an unrelated weapon/fetch-depth change from moving manage ATR/ADX/swing facts.
        available = snapshot.candles.get(self._candle_timeframe, ())
        # A successful exchange response may still contain fewer rows than requested.  Do not
        # silently run recursive manage organs on an under-warmed prefix: missing evidence is the
        # honest fail-closed result until the complete fixed suffix is available.
        if len(available) < MANAGE_CANDLE_WINDOW_BARS:
            return ()
        return available[-MANAGE_CANDLE_WINDOW_BARS:]

    def _closed_favorable_extreme(self, snapshot, position) -> Optional[float]:
        """The best price this position's side actually traded at, over the confirmed manage bars.

        LONG -> the highest confirmed high; SHORT -> the lowest confirmed low. ``None`` when the
        fixed suffix is not yet available (the same fail-closed stance as every other manage organ)
        — an absent read leaves the peak on the mark path rather than inventing an excursion.

        Reads the SAME window (``_closed_candles``) the payoff trail consumes, so the peak, the
        trail and the stop lane cannot disagree about what the price did.

        BOUNDED AT THE ENTRY FILL. The manage suffix is 140 M3 bars = ~7 hours, so the raw extreme
        over it is mostly price action from BEFORE this position existed — and ``note_position_mark``
        is a monotone high-water write, so once such a price lands it never rewinds. Crediting it
        would invent a favorable excursion the position never held, and ``max_favorable_r`` gates
        every trail proof bar, the giveback ladder and the 09 MFE ledger. Only bars that OPENED at or
        after ``first_fill_at`` count; a bar straddling the fill is dropped whole rather than
        pro-rated, because its high may have printed before the entry (fail-closed — never credit an
        excursion we cannot prove the position was in).
        """
        first_fill_at = position.first_fill_at
        if first_fill_at is None:
            return None
        candles = [
            candle
            for candle in self._closed_candles(snapshot)
            if candle.open_time >= first_fill_at
        ]
        if not candles:
            return None
        if position.position_side is Side.LONG:
            extreme = max(candle.high for candle in candles)
        else:
            extreme = min(candle.low for candle in candles)
        if not math.isfinite(extreme) or extreme <= 0:
            return None
        return float(extreme)

    def _level_book(self, snapshot: SymbolSnapshot) -> LevelBook:
        # The real VPVR level book, rebuilt from the published coherent snapshot via the shared
        # build_level_book seam + the shared LevelConfig SSOT (same fingerprint as the scan build, so
        # no dualization). It feeds the soft-conviction structure evidence now and the payoff-stop
        # routes a later slice reaches. Fail-safe grading: build_level_book returns UNUSABLE only when
        # the mark / observation health is unusable; a candle-poor snapshot (fewer than
        # ``minimum_candles`` per TF) returns a DEGRADED book with EMPTY levels — the structure/trail
        # routes then abstain on the absent anchors, not on an UNUSABLE flag.
        return build_level_book(snapshot, self._level_config)

    # -- reduce (F2 durable-state-first) -------------------------------------

    def _cap_partial_reduce(
        self, position: OpenProtectedPosition, approval: ManagementApproval
    ) -> tuple[ManagementApproval, Optional[float], bool]:
        """Bound a PARTIAL reduce to the episode's REMAINING quantity (#6 durable target).

        Applies to every PARTIAL_EXIT situation, not just TP1 (the Zeno fix — see ``_execute_plan``).
        The persisted column is still named ``tp1_residual_floor`` for schema stability; it holds the
        partial-exit runner floor of whichever situation opened the episode first.

        Returns ``(approval, floor_to_persist, exhausted)``. The runner FLOOR — the open quantity the
        partial episode must retain — is pinned on the FIRST partial fire (``open_at_first_fire -
        target``, where the target is the directive's quantity = ``exit_fraction * open``) and stored
        durably first-write-wins. Every retry then caps the reduce to ``open_now - floor``.
        ``floor_to_persist`` is non-None only on the first fire (the caller writes it atomically with
        the fill); ``exhausted`` True means the target is already met — nothing left to reduce, so the
        lane holds (for TP1 the banked ``tp1_consumed`` normally suppresses the re-fire before this;
        for a LATCHING non-TP1 situation this exhaustion IS the loop terminator).

        Invariant guaranteed = the RUNNER FLOOR (safety): cumulative partial reduction can never push
        ``open`` below ``floor`` — the retained winner-runner is protected regardless of interleaving.

        ADD-intervention caveat (§3-J, honest bound): the cap equals ``target - already_reduced``
        (the absolute original target) ONLY ABSENT an ADD between the first fire and a retry. A filled
        08 ADD raises ``open_now`` by ``add_qty`` (the ADD units join the runner, and the durable floor
        is a first-write-wins scalar that does NOT track them), so ``allowed = open_now - floor`` then
        equals ``target - already_reduced + add_qty`` and the cumulative TP1 reduce may exceed the
        original absolute target by up to ``add_qty``. This is a benign winner-runner accounting effect
        (the runner-floor invariant above still holds; the extra reduce comes from ADD-added exposure,
        never from the protected floor). An ADD and a TP1 reduce are mutually exclusive WITHIN one tick
        (a plan carries one or the other), so this only arises across the ticks first-fire -> ADD-fill
        -> retry. Locked by ``test_cap_partial_reduce_add_intervention_raises_allowed_but_holds_floor``.
        """
        floor = position.tp1_residual_floor
        floor_to_persist: Optional[float] = None
        if floor is None:
            floor = max(0.0, position.open_quantity - approval.quantity)
            floor_to_persist = floor
        allowed = position.open_quantity - floor
        if allowed <= _QTY_TOLERANCE:
            return approval, None, True
        if approval.quantity > allowed:
            approval = replace(approval, quantity=allowed)
        return approval, floor_to_persist, False

    def _market_reduce(
        self,
        plan: ManageTickPlan,
        approval: ManagementApproval,
        position: OpenProtectedPosition,
        mark: float,
        lease: OwnerLease,
        now: datetime,
        *,
        tp1_partial: bool = False,
        partial_floor: Optional[float] = None,
        funding_schedule: FundingScheduleFact | None = None,
        campaign_dispatch_ref: Optional[CampaignDispatchRef] = None,
    ) -> str:
        """Prepare + claim + fill a market REDUCE. Returns ``"full"`` / ``"partial"`` / ``"denied"``.

        Durable-state-first (crash idempotency): the effect is claimed only on the FRESH path
        (the rebuilt order's clock cannot be reproduced to re-claim); a crash-resume drives off
        the durable projection alone. A committed fill is reused, never re-simulated, so a re-run
        never double-reduces. The claim enforces the residual bound on the fresh path; the effect
        store's fill-time full-equality guard bounds any resume fill. ``tp1_partial`` banks the
        tp1_consumed marker atomically with a fully-filled reduce (repeated-TP1 suppression);
        ``partial_floor`` banks the durable partial-exit runner floor that bounds the episode.
        """
        reduce_coid = f"mng-reduce:{plan.decision.idempotency_key}"
        outbox = self._effect_store.outbox_state(reduce_coid)
        if outbox is None:
            # Bound the partial reduce by the CURRENT (blended) open, not the entry projection's own
            # fill (batch-3): after an 08 ADD the open is entry_qty + add_qty, and a TP1 partial
            # (fraction * open) can EXCEED entry_qty -> ``build_reduce_order`` would reject it against
            # the raw entry projection. Sizing the projection to ``open_quantity`` (the same read the
            # exit lane closes against) admits the blended partial; the claim-time residual bound +
            # the fill-time reduce accounting still gate the real fill. Byte-identical for an
            # ENTRY-only position (open_quantity == the entry projection's filled).
            reduce_projection = replace(
                position.entry_projection,
                cumulative_filled_quantity=position.open_quantity,
            )
            order = build_reduce_order(
                approval,
                reduce_projection,
                client_order_id=reduce_coid,
                # B7+B3-① lineage: WHY this reduce exists. KILL flatten is a SYSTEM event the
                # learning cohort must exclude; every other reduce is the manage layer's own
                # judgment, tagged with its situation so cohorts can split further later.
                # A PLAYBOOK reduce preserves the lattice situation for journal honesty, but its
                # close_reason must carry the REAL producer — labelling a manual step as
                # ``manage:trend_alive`` would poison the 09 cohort splitter (2-lens A2, 2026-08-02:
                # one effect's provenance must not differ by which column you read).
                close_reason=(
                    "kill_flatten"
                    if plan.decision.situation is Situation.KILL_EXIT_REQUIRED
                    else (
                        f"playbook:{plan.decision.situation.value}"
                        if is_playbook_decision(plan.decision)
                        else f"manage:{plan.decision.situation.value}"
                    )
                ),
            )
            self._effect_store.prepare_management(order,
                **({} if campaign_dispatch_ref is None else {"campaign_dispatch_ref": campaign_dispatch_ref}))
            claim = self._effect_store.claim(
                order, self._management_context(order, now), lease
            )
            if claim.state is EffectState.DENIED:
                logger.info(
                    "manage reduce denied position=%s reason=%s",
                    position.entry_client_order_id,
                    claim.reason,
                )
                return "denied"
        elif outbox is EffectState.DENIED:
            return "denied"
        else:
            # RESUME path (HF-2 item 5a): a durable effect already exists, so the claim — and with it
            # the store's claim-time residual guard (``reduce_exceeds_open`` / ``position_not_open``) —
            # is NOT re-run. A prepare/claim-crash row can therefore sit here for many ticks while the
            # position shrinks underneath it (a stop fires, another partial settles), and filling its
            # ORIGINAL requested quantity would over-close. Re-check the residual against the CURRENT
            # durable open before resuming and refuse with a typed reason otherwise.
            #
            # Refuse, never re-size: the recorded quantity is the economic effect 06 approved, so
            # shrinking it here would be the app inventing an approval. A refusal is safe — the next
            # tick's fresh decision mints its own coid and passes through the REAL claim guard, and the
            # store's fill-time accounting remains the last line either way. A full flatten
            # (``close_position``) is exempt: it closes whatever is open by definition.
            open_now = self._current_open_quantity(position)
            if open_now <= _QTY_TOLERANCE:
                logger.info(
                    "manage reduce resume refused (position not open) position=%s coid=%s",
                    self._position_id(position),
                    reduce_coid,
                )
                return "denied"
            resume_projection = self._effect_store.read_projection(reduce_coid)
            if (
                not resume_projection.close_position
                and resume_projection.requested_quantity > open_now + _QTY_TOLERANCE
            ):
                logger.info(
                    "manage reduce resume refused (exceeds current open) position=%s coid=%s "
                    "requested=%s open=%s",
                    self._position_id(position),
                    reduce_coid,
                    resume_projection.requested_quantity,
                    open_now,
                )
                return "denied"
        projection = self._effect_store.read_projection(reduce_coid)
        if projection.status is ExecutionStatus.PREPARED:
            self._fill_reduce(
                reduce_coid,
                projection.requested_quantity,
                position,
                mark,
                lease,
                now,
                tp1_partial=tp1_partial,
                partial_floor=partial_floor,
                funding_schedule=funding_schedule,
            )
            projection = self._effect_store.read_projection(reduce_coid)
        if projection.status is ExecutionStatus.FILLED:
            return "full"
        if projection.status is ExecutionStatus.PARTIALLY_FILLED:
            return "partial"
        return "denied"

    def _fill_reduce(
        self,
        reduce_coid: str,
        requested_quantity: float,
        position: OpenProtectedPosition,
        mark: float,
        lease: OwnerLease,
        now: datetime,
        *,
        tp1_partial: bool = False,
        partial_floor: Optional[float] = None,
        funding_schedule: FundingScheduleFact | None = None,
    ) -> None:
        close_side = Side.SHORT if position.position_side is Side.LONG else Side.LONG
        depth = self._book_source.depth(position.symbol, self._depth_limit)
        book = self._shadow_book(position.symbol, depth)
        # Honest fill clock (no lookahead): the fill is accepted at the instant the executing
        # book was actually received (its transport receive time), and the recorded event's
        # observed_at MUST equal that same instant — stamping the tick-start ``now`` would
        # backdate a book received later in the tick, laundering future data into the past
        # (PIT/learning lookahead). Mirrors the entry lane (_fill_entry: observed_at=accepted_at).
        accepted_at = book.as_of
        fill = simulate_aggressive_fill(
            side=close_side,
            requested_quantity=requested_quantity,
            reference_price=mark,
            book=book,
            accepted_at=accepted_at,
            taker_fee_rate=self._taker_fee_rate,
            latency_adverse_move_bps=self._latency_adverse_move_bps,
        )
        complete = fill.unfilled_quantity <= 1e-9
        status = ExecutionStatus.FILLED if complete else ExecutionStatus.PARTIALLY_FILLED
        # Bank the tp1_consumed marker IN the reduce fill's transaction (atomic) only on a full
        # fill — a thin partial (F3) does not suppress TP1 so the remainder can retry.
        #
        # The runner floor is banked ALONGSIDE it whenever this fill OPENED the partial episode
        # (``partial_floor`` non-None = the cap pinned it on this fire), for EVERY situation and
        # regardless of completeness — that write is what terminates the Zeno loop, so it must not
        # be conditional on TP1 (the live incident's driver was SCENARIO_EXPIRED) nor skipped on a
        # complete fill (only TP1 gets the ``tp1_consumed`` suppression that would otherwise stand in
        # for the floor; a latching non-TP1 situation has no such marker and would re-fire forever).
        # Both are first-write-wins, so a re-run never moves an already-pinned floor.
        markers: tuple[PositionMarker, ...] = ()
        if tp1_partial and complete:
            markers += (PositionMarker(self._position_id(position), "tp1_consumed", now),)
        if partial_floor is not None:
            markers += (
                PositionMarker(
                    self._position_id(position),
                    "tp1_residual_floor",
                    now,
                    value=partial_floor,
                ),
            )
        self._record_execution_batch(
            (
                ExecutionEvent(
                    event_id=f"{_MANAGE_FILL_MODEL}|{reduce_coid}|{status.value}",
                    client_order_id=reduce_coid,
                    exchange_order_id=f"shadow-mng:{reduce_coid}",
                    status=status,
                    cumulative_filled_quantity=fill.filled_quantity,
                    average_fill_price=fill.average_fill_price,
                    source_sequence=1,
                    observed_at=accepted_at,
                    fee_quote=fill.fee_quote,
                    liquidity_role="taker",
                    slippage_bps=fill.slippage_bps,
                    source_frame_id=fill.source_frame_id,
                    book_observed_at=book.as_of,
                    book_available_at=book.as_of,
                    benchmark_price=fill.benchmark_price,
                    book_digest=fill.book_digest,
                ),
            ),
            lease,
            position_markers=markers,
            funding_schedule=funding_schedule,
            funding_schedule_checked=True,
        )

    # -- supersede + re-arm --------------------------------------------------

    def _supersede(
        self,
        position: OpenProtectedPosition,
        scope: SupersedeScope,
        idempotency_key: str,
        lease: OwnerLease,
        now: datetime,
        exclude_coids: frozenset[str],
    ) -> None:
        """Cancel the scoped protective legs (record CANCELED) AFTER the reduce / re-arm.

        The effect store auto-retires the STOP leg's protection credit on a zero-fill cancel, so
        this only records the CANCELED lifecycle events. ``exclude_coids`` are the just-armed
        residual STOP(s) — never cancel them (a blended re-arm arms one STOP per funded parent).
        Idempotent: the reader returns only still-active legs, so a leg canceled on a prior attempt
        is not re-canceled (no digest/source-sequence conflict); the event ids are deterministic in
        ``idempotency_key`` (the manage tick passes ``plan.decision.idempotency_key``; the boot
        reconcile passes its stable per-(position,version,stop) boot key — one supersede path, no
        dualization).
        """
        cancels: list[ExecutionEvent] = []
        for leg in position.protective_legs:
            if leg.client_order_id in exclude_coids:
                continue
            if scope is SupersedeScope.STOP_LEG_ONLY and leg.order_kind is not OrderKind.STOP_MARKET:
                continue
            projection = leg.projection
            if projection.terminal:
                continue  # already resolved — nothing to cancel
            cancels.append(
                ExecutionEvent(
                    event_id=(
                        f"{_MANAGE_PROTECT_MODEL}-cancel|{leg.client_order_id}|"
                        f"{idempotency_key}"
                    ),
                    client_order_id=leg.client_order_id,
                    exchange_order_id=projection.exchange_order_id,
                    status=ExecutionStatus.CANCELED,
                    cumulative_filled_quantity=projection.cumulative_filled_quantity,
                    average_fill_price=None,
                    source_sequence=projection.last_source_sequence + 1,
                    observed_at=now,
                )
            )
        if cancels:
            self._record_execution_batch(tuple(cancels), lease)

    def _rearm(
        self,
        plan: ManageTickPlan,
        position: OpenProtectedPosition,
        directive,
        mark: float,
        lease: OwnerLease,
        now: datetime,
    ) -> _Outcome:
        target_stop = directive.approval.stop_price
        if target_stop is None:
            return _HOLD  # no stop source (a stop-less PROTECT_OR_EXIT would have flattened)
        # F6 churn suppression (batch-3 MAJOR-2): no cancel+rearm churn when the position is ALREADY
        # fully covered — the aggregated ENTRY+ADD credit covers the open (debt 0) AND an active STOP
        # already sits at the target price. The earlier "every funded parent holds a stop at target"
        # model was WRONG: after a partial reduce the per-parent credit distribution
        # (min(remaining, parent_fill)) legitimately leaves some funded parent with NO stop (its
        # credit fell to 0), so that model could never no-op -> a rearm-elected loop
        # (EXCHANGE_DEGRADED / PROTECTION_DEBT) would cancel+rearm every tick. Debt-covered + a valid
        # target STOP is the true "nothing to do"; an orphaned-ADD debt (protected < open) still
        # forces the re-arm (S1-1 recovery), and a moved target still re-arms (no stop at target yet).
        debt_covered = (
            position.protected_quantity + _QTY_TOLERANCE >= position.open_quantity
        )
        stop_at_target = any(
            leg.order_kind is OrderKind.STOP_MARKET
            and not leg.projection.terminal
            and leg.stop_price is not None
            and math.isclose(
                leg.stop_price, target_stop, rel_tol=1e-12, abs_tol=_QTY_TOLERANCE
            )
            for leg in position.protective_legs
        )
        if debt_covered and stop_at_target:
            logger.info(
                "manage rearm no_change position=%s stop=%s",
                position.entry_client_order_id,
                target_stop,
            )
            return _HOLD
        # RE-ARM GAP GUARD (T4 투어 codex S1-2 봉합, 2026-08-05 — exit 레인 헤더가 backlog 로
        # 명시하던 "manage-side gap guard"): supersede 는 구 STOP 을 취소하고 새 STOP 을 지금부터
        # 활성화한다 — exit 레인이 아직 소진하지 못한 gap 봉이 남아 있으면, 그 봉이 구 STOP 을
        # 이미 관통했더라도 판정자가 사라진다(새 레그의 per-bar activation 게이트는 과거 봉을
        # 정당하게 제외). 그래서 미소진 hole 이 증명되는 동안은 교체를 DEFER 한다 — 구 STOP 이
        # 계속 살아 보호는 유지되고(지연은 안전 방향), exit 레인이 hole 을 소진하면(관통이면
        # 거기서 체결) 다음 틱의 re-arm 이 그대로 진행된다. TIGHTEN 지연도 같은 이유로 안전
        # (no-retreat 는 구 STOP 유지와 양립).
        # 단 **보존할 판정자가 실재할 때만**(grok REFUTE S2 정밀화): 살아있는 구 STOP 레그가
        # 없으면(ADD 고아 debt 회복 등) supersede 는 취소할 것이 없고, 지연은 무보호 상태만
        # 늘린다 — 그 경우는 gap 여부와 무관하게 즉시 무장한다.
        if self._has_live_stop_leg(position) and self._protective_eval_gap_exists(position, now):
            logger.info(
                "manage rearm deferred (unconsumed exit-eval gap) position=%s stop=%s",
                position.entry_client_order_id,
                target_stop,
            )
            return _HOLD
        # RECOVERY exemption (batch-3 MAJOR-1): a RearmDirective RESTORES the recorded current_stop
        # (intent.py ``_assemble_rearm`` ``effective = current`` — NO loss-side check by contract), so
        # it must NOT be blocked by the loss-side gate. If the mark has already passed the recorded
        # stop (LONG mark <= stop, unfilled), blocking the restoration would leave the debt stuck and
        # REARM elected every tick; instead the restored STOP is triggered by the next exit tick's
        # standard sim (single exit path preserved). Only a genuine TIGHTEN (a NEW tighter level, its
        # own loss-side already validated by build_tighten_directive) keeps the defense-in-depth gate.
        enforce_loss_side = isinstance(directive, TightenDirective)
        rearm_coids = self._arm_stop(
            plan.decision.idempotency_key,
            position,
            target_stop,
            position.open_quantity,
            mark,
            lease,
            now,
            enforce_loss_side=enforce_loss_side,
            source_decision_id=getattr(plan.decision, "decision_id", None),
        )
        if not rearm_coids:
            return _HOLD
        self._supersede(
            position,
            directive.supersede.scope,
            plan.decision.idempotency_key,
            lease,
            now,
            rearm_coids,
        )
        # 관리 알림 (2026-07-22, 대표님 "관리되는게 텔레그램으로 알림도 안오고"). A manage EXIT
        # already surfaces via the fill observer; a stop ratchet trades nothing and was therefore
        # invisible. Announce it here — AFTER the re-arm is durably committed, so a message can only
        # ever describe protection that actually exists. The notifier itself decides what is worth
        # sending (it alerts on crossing into breakeven / profit, not on every tick's micro-move).
        self._announce_stop_move(position, target_stop, plan, now)
        return _Outcome(rearmed=True)

    def _has_live_stop_leg(self, position: OpenProtectedPosition) -> bool:
        """살아있는(비터미널) STOP 레그가 하나라도 있는가 — gap guard 의 '보존할 판정자' 술어."""
        return any(
            leg.order_kind is OrderKind.STOP_MARKET and not leg.projection.terminal
            for leg in position.protective_legs
        )

    def _protective_eval_gap_exists(self, position: OpenProtectedPosition, now: datetime) -> bool:
        """Does this position carry an UNCONSUMED exit-evaluation hole? (re-arm gap guard input)

        Reads the exit lane's own durable resume point (``protective_eval_watermarks`` — the row is
        SELF-DESCRIBING: it carries the bar cadence the exit lane judges on, so no cross-pipeline
        timeframe injection is needed). Gap = the watermark lags ``now`` by MORE than two of that
        cadence's steps: one step for the bar currently in flight (a closed bar the exit lane has
        not judged yet is normal steady state) plus one for the exit-before-manage cycle ordering
        slack. Steady state (exit tick advances every ~cadence) never trips this; an outage resume
        (watermark frozen at the pre-outage bar) or an exit back-fill still consuming its bounded
        chunks does — exactly the window where a supersede would erase a pierced old stop's judge.

        ``None`` row = never a successful no-trigger evaluation. Usually a FRESH position — but
        (grok REFUTE S1, 2026-08-05) the exit lane advances ONLY on a no-trigger SUCCESS run, so a
        position whose exit ticks kept deferring (snapshot absent / backfill backoff / exception)
        can stay row-less for its whole life; treating that as no-gap reopened the original defect.
        Bound the row-less case by the earliest LEG ACTIVATION instead (the exit lane's own
        ``_resume_from`` fallback — same anchor, no invention), measured against THIS pipeline's
        candle cadence (production wiring: manage and exit both default M3 — bootstrap owns the
        pairing; a deploy that splits them should revisit this stand-in). Fail-soft: an unreadable
        row is logged and treated as no-gap (blocking every re-arm forever on a corrupt read would
        be the worse failure — the guard is defence for a bounded outage window, not a load-bearing
        invariant; the exit lane's own per-bar activation gate stays authoritative).
        """
        try:
            stored = self._effect_store.read_protective_eval_watermark(
                self._position_id(position)
            )
        except Exception:
            logger.warning(
                "protective eval watermark read failed (fail-soft, no-gap) position=%s",
                self._position_id(position),
                exc_info=True,
            )
            return False
        if stored is None:
            activations = tuple(
                leg.projection.last_observed_at for leg in position.protective_legs
            )
            earliest = min(
                (value for value in activations if value is not None), default=None
            )
            if earliest is None:
                return False  # 무장 증명 시각 자체가 없음 — exit 레인도 판정 불가(소거할 이력 0)
            step = timeframe_seconds(self._candle_timeframe)
            return (now - earliest).total_seconds() > 2.0 * step
        cadence, evaluated_through = stored
        try:
            step = timeframe_seconds(Timeframe(cadence))
        except ValueError:
            logger.warning(
                "protective eval watermark carries unknown timeframe %r (fail-soft, no-gap) "
                "position=%s",
                cadence,
                self._position_id(position),
            )
            return False
        lag = (now - evaluated_through).total_seconds()
        return lag > 2.0 * step

    def _announce_stop_move(
        self,
        position: OpenProtectedPosition,
        new_stop: float,
        plan: ManageTickPlan,
        now: datetime,
    ) -> None:
        """Route a committed stop ratchet to the notifier. Fail-soft, never raises."""
        notifier = self._notifier
        if notifier is None:
            return
        try:
            notifier.on_stop_moved(
                position_id=f"{position.scenario_id}:{position.leg_id}",
                symbol=position.symbol,
                side=position.position_side,
                entry_price=position.average_entry_price,
                previous_stop=self._stop_price(position),
                new_stop=new_stop,
                situation=str(getattr(plan.decision.situation, "value", "")),
                observed_at=now,
            )
        except Exception:  # noqa: BLE001 — 알림이 보호 경로를 방해할 수 없다
            logger.debug("manage stop-move notify swallowed", exc_info=True)

    def _arm_residual_stop(
        self,
        plan: ManageTickPlan,
        position: OpenProtectedPosition,
        mark: float,
        lease: OwnerLease,
        now: datetime,
        *,
        graft_stop: Optional[float] = None,
        expected_protection_topology: Optional[
            Tuple[ProtectionExpectationV1, ...]
        ] = None,
    ) -> frozenset[str]:
        # Re-arm the STOP(s) for the REAL residual (42f contract ①: the post-fill open, not the
        # snapshot). A close-position STOP closes whatever is open (F1), so the residual is
        # protected. The runner-TP re-arm is deferred (F8/42i) — the runner runs on the STOP.
        residual = self._current_open_quantity(position)
        # TP1∩BE carve-out (42j-a): when the plan's ReduceDirective carries a breakeven residual stop
        # (BREAKEVEN_EARNED co-fired with the TP1 partial), re-arm the residual at the MORE-protective
        # of {recorded bracket stop, that BE candidate} — so the partial banks AND the runner stop
        # ratchets to breakeven on this SAME tick (no 1-tick protection lag). ``graft_stop`` None keeps
        # the pre-carve-out behavior (the recorded stop only). ``more_protective_stop`` handles a None
        # recorded stop (uses the graft) and picks the side-correct tighter level.
        stop_price = more_protective_stop(
            position.position_side, self._stop_price(position), graft_stop
        )
        if residual <= 0 or stop_price is None:
            return frozenset()
        # The residual re-arm RESTORES the recorded protective stop for the post-reduce open — a
        # restoration, not a new tighten — so it is EXEMPT from the loss-side gate (batch-3 MAJOR-1);
        # the exit lane triggers it normally if the mark has already passed it.
        return self._arm_stop(
            plan.decision.idempotency_key,
            position,
            stop_price,
            residual,
            mark,
            lease,
            now,
            enforce_loss_side=False,
            source_decision_id=getattr(plan.decision, "decision_id", None),
            expected_protection_topology=expected_protection_topology,
        )

    def _funded_stop_parents(self, position: OpenProtectedPosition):
        """EVERY funded parent (ENTRY + each filled ADD) of this position — the DURABLE set (S1-1).

        Read from the effect store (all fill-holding ENTRY+ADD projections), NOT from the position's
        active protective legs: an ADD whose protective stop was orphaned by a fill->arm crash has NO
        active leg, so a legs-derived set would miss it and the blended protection debt would stick
        forever (a REARM could never credit the orphan). Sourcing every funded parent here lets the
        re-arm arm the orphan ADD's residual credit and actually drive the debt to 0. Each parent
        projection carries its own filled quantity; a re-arm arms one stop per parent crediting
        min(remaining, parent_filled) (per-projection ``protected <= filled``). Already ordered by
        client_order_id (the reader's ORDER BY) for a deterministic credit order.
        """
        return list(
            self._effect_store.read_position_funded_orders(
                position.scenario_id,
                position.leg_id,
                position.symbol,
                position.position_side,
            )
        )

    def _expected_residual_protection_topology(
        self,
        plan: ManageTickPlan,
        position: OpenProtectedPosition,
        *,
        as_of: datetime,
    ) -> Optional[Tuple[ProtectionExpectationV1, ...]]:
        """Build the authoritative pre-execution topology from PIT-complete funded parents.

        ``None`` means legacy/unprovable.  It is never reconstructed from protective children and
        never falls back to the current-state funded-parent reader used by the execution lane.
        """

        directive = plan.directive
        if not isinstance(directive, ReduceDirective):
            return None
        residual = directive.supersede.residual_quantity
        if directive.supersede.full_close or residual <= PROTECTION_QUANTITY_TOLERANCE:
            return None
        try:
            traces = self._effect_store.read_execution_traces(as_of=as_of)
            candidates = tuple(
                trace
                for trace in traces
                if trace.position_id == self._position_id(position)
                and trace.action in {OrderAction.ENTRY, OrderAction.ADD}
                and trace.cumulative_filled_quantity > PROTECTION_QUANTITY_TOLERANCE
            )
            if not candidates or any(
                trace.state_clock_quality != "pit_complete"
                or not trace.fill_event_ids
                or trace.projection_status
                not in {ExecutionStatus.FILLED.value, ExecutionStatus.PARTIALLY_FILLED.value}
                for trace in candidates
            ):
                return None
            return plan_protection_topology(
                idempotency_key=plan.decision.idempotency_key,
                residual_quantity=residual,
                funded_parents=tuple(
                    (trace.client_order_id, trace.cumulative_filled_quantity)
                    for trace in candidates
                ),
            )
        except Exception:
            logger.warning(
                "manage protection expectation unavailable (legacy-unverified) position=%s decision=%s",
                self._position_id(position),
                plan.decision.decision_id,
                exc_info=True,
            )
            return None

    def _arm_stop(
        self,
        idempotency_key: str,
        position: OpenProtectedPosition,
        stop_price: Optional[float],
        quantity: float,
        mark: float,
        lease: OwnerLease,
        now: datetime,
        *,
        enforce_loss_side: bool = True,
        source_decision_id: Optional[str] = None,
        expected_protection_topology: Optional[
            Tuple[ProtectionExpectationV1, ...]
        ] = None,
    ) -> frozenset[str]:
        """Re-arm protective STOP(s) totaling ``quantity`` at ``stop_price``, parent-aware.

        Distributes the protection credit across the position's funded parents (ENTRY + each ADD),
        each STOP crediting ``min(remaining, parent_filled)`` against ITS OWN parent projection so
        the per-projection ``protected <= filled`` invariant always holds — the fix for the blended
        re-arm crash (a single stop crediting the whole blend against the entry projection raised).
        An ENTRY-only position re-arms exactly ONE stop crediting the whole quantity (byte-identical
        protection). Returns the set of new STOP client_order_ids (to exclude from the supersede).

        DEFENSE-IN-DEPTH loss-side gate (batch-2 S2, ``enforce_loss_side``): for a NEW TIGHTEN the
        target must sit on the LOSS side of the MARK (a stop crossed to the gain side would fire
        immediately). ``build_tighten_directive`` already validated this against the frame mark, so
        this is a redundant guard against a mis-supplied target reaching the durable-store arm (which
        skips the stale fill-based check). It is SKIPPED for a RECOVERY / restoration re-arm
        (``enforce_loss_side=False`` — batch-3 MAJOR-1): re-arming the recorded current_stop is a
        contractual restoration (intent.py ``_assemble_rearm``, no loss-side check), and if the mark
        has already passed it the next exit tick triggers it through the standard sim — blocking it
        would strand a permanent PROTECTION_DEBT / REARM loop.
        """
        if stop_price is None or quantity <= 0:
            return frozenset()
        if enforce_loss_side:
            # WHICH PRICE THIS PREDICATE MEANS (WS 2차, 2026-09-05). "Would this stop fire the
            # instant it is armed" is a question about the market RIGHT NOW — not about the frame the
            # decision was taken on. ``mark`` is the coherent snapshot's premiumIndex mark, published
            # on a ~45s cadence, so on a 5s tick this guard re-answered a stale question up to nine
            # times per frame. The stream plane's top-of-book mid is <=1s old and is the SAME book
            # ``execute/shadow`` resolves a stop against, so it answers the question actually asked.
            #
            # THE SUBSTITUTION IS CONFINED TO THIS PREDICATE, on purpose (§3-J). This is a pure
            # defense-in-depth liveness check: it feeds no journal clock, no decision digest, no
            # durable measurement and no fill economics. The ELECTED tighten LEVEL is still validated
            # against the frame mark by ``build_tighten_directive`` (08) exactly as before — the
            # judgment stays a pure function of its frame, which is what the 09 lane's point-in-time
            # availability rests on.
            #
            # DIRECTION — it corrects BOTH ways, and both are the guard doing its job. A stop that
            # the stale mark admitted but the live price has already crossed is now blocked (arming
            # it would fire on arrival). A stop the stale mark refused because the price had since
            # moved away is now admitted (that refusal was staleness, not protection). Definitions
            # are named in the log so a post-hoc reader never has to guess which one decided.
            live = self._live_price(position.symbol)
            guard_price = float(live.mid) if live is not None else mark
            guard_basis = live.basis if live is not None else SNAPSHOT_MARK_BASIS
            loss_side = (
                stop_price < guard_price
                if position.position_side is Side.LONG
                else stop_price > guard_price
            )
            if not (math.isfinite(guard_price) and guard_price > 0 and loss_side):
                logger.info(
                    "manage tighten skipped (stop not loss-side of the current price) position=%s "
                    "stop=%s price=%s basis=%s frame_mark=%s",
                    position.entry_client_order_id, stop_price, guard_price, guard_basis, mark,
                )
                return frozenset()
            if guard_basis != SNAPSHOT_MARK_BASIS:
                # §3-O② — the substitution is never silent. One line per ARMED tighten (a rare event,
                # not a per-tick log) stating the definition, its age, and the mark it displaced.
                logger.info(
                    "manage tighten loss-side verified on the live book position=%s stop=%s "
                    "price=%s basis=%s age=%.2fs frame_mark=%s",
                    position.entry_client_order_id, stop_price, guard_price, guard_basis,
                    getattr(live, "age_seconds", float("nan")), mark,
                )
        parents = self._funded_stop_parents(position)
        try:
            current_topology = plan_protection_topology(
                idempotency_key=idempotency_key,
                residual_quantity=quantity,
                funded_parents=tuple(
                    (parent.client_order_id, parent.cumulative_filled_quantity)
                    for parent in parents
                ),
            )
        except ValueError:
            logger.warning(
                "manage protective topology cannot cover residual position=%s decision=%s",
                self._position_id(position),
                source_decision_id,
                exc_info=True,
            )
            return frozenset()
        if expected_protection_topology is not None and not _topology_matches(
            current_topology, expected_protection_topology
        ):
            logger.warning(
                "manage protective topology changed after decision (fail-closed) position=%s decision=%s",
                self._position_id(position),
                source_decision_id,
            )
            return frozenset()
        parent_by_id = {parent.client_order_id: parent for parent in parents}
        if len(parent_by_id) != len(parents) or any(
            item.parent_client_order_id not in parent_by_id for item in current_topology
        ):
            logger.warning(
                "manage protective topology parent set is ambiguous position=%s decision=%s",
                self._position_id(position),
                source_decision_id,
            )
            return frozenset()
        armed: set[str] = set()
        for item in current_topology:
            parent_projection = parent_by_id[item.parent_client_order_id]
            coid = self._arm_one_stop(
                idempotency_key,
                position,
                parent_projection,
                stop_price,
                item.protected_quantity,
                lease,
                now,
                source_decision_id=source_decision_id,
                protective_client_order_id=item.protective_client_order_id,
            )
            if coid is not None:
                armed.add(coid)
        if len(armed) != len(current_topology):
            return frozenset()
        return frozenset(armed)

    def _arm_one_stop(
        self,
        idempotency_key: str,
        position: OpenProtectedPosition,
        parent_projection,
        stop_price: float,
        credit: float,
        lease: OwnerLease,
        now: datetime,
        *,
        source_decision_id: Optional[str] = None,
        protective_client_order_id: Optional[str] = None,
    ) -> Optional[str]:
        """Arm ONE close_position STOP parented to ``parent_projection``, crediting ``credit``."""
        parent_tag = hashlib.sha256(
            parent_projection.client_order_id.encode()
        ).hexdigest()[:12]
        stop_coid = (
            protection_child_id(idempotency_key, parent_projection.client_order_id)
            if protective_client_order_id is None
            else protective_client_order_id
        )
        if self._effect_store.outbox_state(stop_coid) is not None:
            # An outbox row alone does NOT prove the leg is protecting: prepare_management (below) writes
            # the outbox row AND a PREPARED projection together, so a crash BETWEEN prepare and the NEW
            # execution record leaves the leg merely PREPARED — not on the exchange. Branch on the
            # projection state (E — the outbox row is not a proxy for "armed"):
            if self._leg_is_armed(stop_coid):
                # A genuinely LIVE resting stop (NEW / PARTIALLY_FILLED) already protects this parent
                # (crash replay of THIS decision) — idempotent no-op.
                return stop_coid
            if self._leg_is_terminal(stop_coid):
                # The leg under this deterministic coid is already RETIRED (FILLED = fired, or CANCELED
                # / REJECTED / EXPIRED). A same-coid revival is an illegal terminal->NEW transition, so
                # it must NOT fall through to placement (that would raise and crash-skip the tick). This
                # is only reachable on a same-decision replay whose leg was already retired; a real
                # re-arm of the debt uses a FRESH coid via the PROTECTION_DEBT -> REARM path (a
                # version-bumped decision), so DECLINE to credit this parent — the debt then re-fires the
                # rearm on the next tick with a live coid (never a silent "armed" on a dead leg).
                logger.warning(
                    "manage protective leg terminal on re-arm (fresh-coid REARM recovers) "
                    "position=%s coid=%s",
                    self._position_id(position),
                    stop_coid,
                )
                return None
            if self._leg_is_unknown(stop_coid):
                # Slice-9 (S3 fail-closed): an UNKNOWN (unproven-ack) leg must NOT be blind-placed. Its
                # projection already carries ``last_source_sequence`` >= 1 (UNKNOWN is only reached via a
                # recorded execution event), so the placement below (a source_sequence=1 NEW) would
                # violate the monotonic source-sequence contract (execute/lifecycle.py) and crash-skip
                # this position's tick — worse, crediting protection on an ack we never proved live would
                # under-protect the position. DECLINE (defer): boot reconcile's
                # ``terminalize_unknown_orders`` resolves UNKNOWN from projection truth, and the
                # PROTECTION_DEBT -> REARM path re-fires with a FRESH coid next tick (never a silent
                # "armed" on an unproven leg). Producer is currently dormant (0 UNKNOWN rows in the
                # shadow venue), so this is defense-in-depth for a future reconcile producer.
                logger.warning(
                    "manage protective leg UNKNOWN on re-arm (fail-closed; fresh-coid REARM recovers) "
                    "position=%s coid=%s",
                    self._position_id(position),
                    stop_coid,
                )
                return None
            # A merely PREPARED leg (a prepare-crash, source_sequence 0): fall through to COMPLETE the
            # (idempotent) placement so it is re-driven to a real armed NEW stop.
        # D: anchor the approval window to the parent's DURABLE fill instant (not wall-clock ``now``) so
        # the payload_digest is REPRODUCIBLE across resumes. ``_arm_one_stop`` is idempotent by re-drive
        # (a prepare-crash leg is re-completed with the SAME stop_coid); minting a fresh ``now``-based
        # issued_at/expires_at on a LATER reboot would change the digest and make prepare_management
        # raise ApprovalConflict (store demands a digest match). Anchoring to ``last_observed_at`` makes
        # the re-arm a byte-identical replay — the SAME anchor the entry-armed bracket
        # (entry_execution) and the exit reconstruction (exit_execution) already use (§6 all-instances).
        order_base = parent_projection.last_observed_at
        if order_base is None:
            raise RuntimeError("funded stop parent must carry a fill observation time")
        approval = ManagementApproval(
            management_approval_id=f"mnga-protect:{idempotency_key}:{parent_tag}",
            position_ref=PositionRef(
                scenario_id=position.scenario_id,
                leg_id=position.leg_id,
                symbol=position.symbol,
                side=position.position_side,
            ),
            action=OrderAction.PROTECT,
            quantity=None,
            close_position=True,
            stop_price=stop_price,
            take_profit_price=None,
            issued_at=order_base,
            expires_at=order_base + self._protection_expiry,
            source_decision_id=source_decision_id,
        )
        # Build the protective order against THIS parent projection with the credited quantity, so
        # the protection credit lands on the parent (entry_qty on the entry projection, add_qty on an
        # ADD projection) and never exceeds that parent's filled. ``validate_protective_side=False``:
        # a tighten target ABOVE a parent's own fill (a profit-lock, or a blended-breakeven over an
        # average-down ADD's below-entry dip fill) is a VALID protective move — the manage directive
        # assemblers already validated loss-side against the frame MARK (manage.intent), so the stale
        # fill-based re-check in build_protective_order must not reject it (S1: 평단↓ ADD tighten).
        sized_projection = replace(
            parent_projection, cumulative_filled_quantity=credit
        )
        stop_order = build_protective_order(
            approval, sized_projection, client_order_id=stop_coid,
            validate_protective_side=False,
        )
        self._effect_store.prepare_management(stop_order)
        self._record_execution_batch(
            (
                ExecutionEvent(
                    event_id=f"{_MANAGE_PROTECT_MODEL}|{stop_coid}",
                    client_order_id=stop_coid,
                    exchange_order_id=f"shadow-mng:{stop_coid}",
                    status=ExecutionStatus.NEW,
                    cumulative_filled_quantity=0.0,
                    average_fill_price=None,
                    source_sequence=1,
                    observed_at=now,
                ),
            ),
            lease,
        )
        self._effect_store.record_protection(
            protection_ack_event(
                sized_projection, stop_order, source_sequence=2, observed_at=now
            ),
            lease,
        )
        return stop_coid

    def _leg_is_armed(self, client_order_id: str) -> bool:
        """True when a protective leg's projection is a LIVE resting order (NEW / PARTIALLY_FILLED).

        ``prepare_management`` writes both the effect-outbox row AND a PREPARED execution projection, so
        an outbox row alone does not prove the leg reached the shadow venue. Only a LIVE resting order
        genuinely protects the position: PREPARED (a prepare-crash) and UNKNOWN (an unproven ack) are
        not yet live, and a TERMINAL leg (FILLED = already fired, CANCELED / REJECTED / EXPIRED =
        retired) is not protecting either. A missing projection (never prepared) is likewise not armed.
        Scoping "armed" to exactly the live states (rather than "anything but PREPARED") stops a retired
        leg from being mistaken for live protection.
        """
        try:
            projection = self._effect_store.read_projection(client_order_id)
        except KeyError:
            return False
        return projection.status in (
            ExecutionStatus.NEW,
            ExecutionStatus.PARTIALLY_FILLED,
        )

    def _leg_is_unknown(self, client_order_id: str) -> bool:
        """True when a protective leg's projection is in the UNKNOWN (unproven-ack) state.

        UNKNOWN is neither armed (a live resting NEW/PARTIALLY_FILLED) nor terminal, so without this
        explicit classification it would fall through to a blind placement whose source_sequence=1 NEW
        conflicts with the UNKNOWN projection's already-advanced ``last_source_sequence`` (Slice-9 S3).
        A missing projection is not UNKNOWN (never prepared — the caller completes a fresh placement).
        """
        try:
            projection = self._effect_store.read_projection(client_order_id)
        except KeyError:
            return False
        return projection.status is ExecutionStatus.UNKNOWN

    def _leg_is_terminal(self, client_order_id: str) -> bool:
        """True when a protective leg's projection has reached a TERMINAL state.

        Terminal = FILLED / CANCELED / REJECTED / EXPIRED (:pyattr:`ExecutionProjection.terminal`). A
        terminal leg cannot be revived under its own deterministic coid (a terminal->NEW transition is
        illegal), so the re-arm caller declines it rather than driving an illegal placement. A missing
        projection is not terminal (it was never prepared — the caller completes a fresh placement).
        """
        try:
            projection = self._effect_store.read_projection(client_order_id)
        except KeyError:
            return False
        return projection.terminal

    def _position_charter(
        self, position: OpenProtectedPosition
    ) -> Optional[PositionManagementCharter]:
        """Load + VALIDATE the position's durable charter, or ``None`` (the book-fallback state).

        ``None`` covers every legitimate absence — a legacy row, a weapon with no declared thesis, an
        uncomputable birth ATR — and ALSO a document this build refuses: undecodable (a schema this
        reader does not know) or one that parses but breaks an invariant its writer guarantees
        (``manage.charter.validate_charter`` — unsupported version, a threshold outside the band the
        writer clamps to, an increasing giveback ladder, a cap inside the trail's noise buffer).

        REFUSAL DEGRADES, IT NEVER RAISES: this tick then manages the position with the BOOK thresholds
        (the pre-S2 behaviour every legacy row still gets), whereas raising would strand an OPEN position
        with no protective action at all. The refusal is never silent — a distorted charter that quietly
        governed a stop advance / an ADD would be exactly the defect the gate exists to prevent — but it
        is announced ONCE per (position, reason): the decode is deterministic, so re-logging it every
        manage tick would only bury the notice under its own repetition.

        The validator's ATR-noise-floor rule needs the SAME multiple the writer was given, so it is
        taken from this lane's own ``PayoffConfig`` (``min_stop_atr_mult``) — the field the composition
        root feeds into ``CharterBook``, not a second copy of the number.
        """
        charter, reason = load_charter(
            position.charter_json,
            noise_floor_atr_mult=self._payoff_config.min_stop_atr_mult,
        )
        if reason is not None:
            key = (self._position_id(position), reason)
            if key not in self._rejected_charters:
                self._rejected_charters.add(key)
                logger.warning(
                    "refusing management charter for position=%s reason=%s — managing this "
                    "position with the BOOK thresholds",
                    self._position_id(position),
                    reason,
                )
        return charter

    def _signal_flow_census(
        self, frame: ManageFrame, *, regime: Optional[str] = None
    ) -> Optional[SignalFlowCensus]:
        """This position's signal-arrival flow as of this frame, or ``None`` (S7 — 계측 전용).

        A READ (WAL: never waits on the write lock, so it cannot delay the protective lane) of the plane
        the write half below fills. Returns ``None`` — and the decision row then carries no signal keys —
        whenever the flow is not MEASURABLE:

        * the position has no charter, so nothing owns the window (설계 §5.3: "창 w 는 charter 가
          소유한다"). That is the same cohort every other charter consumer falls back to the book for
          (a legacy row / an un-migrated weapon / an uncomputable birth ATR), and it stays visible in the
          journal by construction: the signal keys are absent exactly where ``charter_digest`` is;
        * any store fault — fail-soft like every other observation lane here (an instrument may not abort
          a tick that must protect a live position), and never silent.

        LAG, stated rather than hidden: the write is downstream of execution, so the census a decision
        carries counts arrivals recorded through the PREVIOUS tick (≤ one manage interval, ~5s, against a
        window of 100 minutes at the shortest thesis TF). It therefore never OVER-counts, and it is bounded
        above by the frame watermark either way (no lookahead).
        """
        window_seconds = signal_window_seconds(frame.position.charter)
        if window_seconds is None:
            return None
        try:
            return self._effect_store.signal_flow_census(
                frame.position.position_id,
                as_of=frame.observed_at,
                window_seconds=window_seconds,
                # S8 잔여 봉합: condition the numerator on the SAME regime cell the λ̂ expectation
                # uses — a mixed-regime window no longer counts old-regime arrivals against the
                # current regime's base rate. None (regime unresolvable) keeps the blind read.
                regime=regime,
            )
        except Exception:  # noqa: BLE001 — an instrument never aborts a protective tick
            logger.warning(
                "signal-flow census unavailable for position=%s (frame=%s)",
                frame.position.position_id,
                frame.frame_id,
                exc_info=True,
            )
            return None

    def _signal_flow_excess_read(
        self,
        frame: ManageFrame,
        census: Optional["SignalFlowCensus"],
        regime_value: Optional[str],
    ):
        """The S8 excess judgment inputs: census + the λ̂-implied expectation, both measured (pure
        comparison in ``signal_flow.flow_excess``). ``None`` store / unmeasurable baseline -> the
        excess is None-everywhere and every consumer keeps its pre-S8 shape. Fail-soft like every
        instrument read — never aborts the protective tick.

        Regime axis (2026-07-27 봉합, quant/grok REFUTE 2패스): arrival rows carry the regime the
        candidate was MINTED under (``charter_spec.birth_regime`` — the λ̂ numerator's true twin;
        a recording-tick stamp let the birth-tick backfill retro-label a whole window, quant S2-1)
        and the census conditions on the current tick's regime. Unlabeled rows (legacy/spec-less)
        in the window make the conditioned counts INCOMPLETE — the read ABSTAINS instead of
        treating the shortfall as a measured False (quant S2-2: the silenced OPPOSITE alarm was
        the aggressive direction), until those rows age out of the window. LIVE-ONLY read: both queries
        end at this frame's ``observed_at``; a REPLAY consumer must add an ``available_at``
        knowledge-time policy first (the store's own contract — it deliberately does not have one).
        """
        if census is None or self._scan_disposition_store is None:
            return SignalFlowExcess(same_excess=None, opposite_excess=None)
        if census.unlabeled_count > 0:
            # 결측=판정 없음 (quant REFUTE S2-2): unlabeled legacy rows sit in the window, so the
            # conditioned counts are INCOMPLETE — reading the shortfall as "count didn't exceed"
            # would silence the OPPOSITE side's reversal alarm for up to one signal window (20h at
            # a 1h thesis). Abstain until the unlabeled rows age out.
            return SignalFlowExcess(same_excess=None, opposite_excess=None)
        try:
            position = frame.position
            regime = regime_value
            if not regime:
                return SignalFlowExcess(same_excess=None, opposite_excess=None)
            opposite_side = Side.SHORT if position.side is Side.LONG else Side.LONG
            # DISJOINT baseline (검수 S2): the λ̂ window ends where the arrival window BEGINS — a
            # baseline that includes the window under test is dragged toward the very rate it must
            # judge (a 20h swing window overlapped 83% of a wall-clock 24h baseline; self-diluting,
            # style-dependent power). Now baseline = [window_start − dial, window_start), test =
            # [window_start, as_of] — independent by construction at every thesis timeframe.
            baseline_end = census.window_start
            baseline_start = baseline_end - timedelta(
                hours=self._signal_baseline_window_hours
            )

            def expected_for(side: Side) -> Optional[float]:
                # 자가캐치 (S8): each direction judged against its OWN side's λ̂ — opposite
                # arrivals are the opposite side's engines firing, a different process.
                baseline = self._scan_disposition_store.baseline_arrival_rate(
                    symbol=position.symbol,
                    side=side,
                    regime=regime,
                    window_start=baseline_start,
                    window_end=baseline_end,
                    include_peers=False,
                )
                rate = baseline.rate_per_observation
                if rate is None or rate <= 0.0:
                    # 검수 S1 (3채널 합류, live-확증): a confidently-measured ZERO rate cannot
                    # calibrate a strict-> excess — count 1 would "exceed" no evidence exactly on
                    # the thinnest cells (live probe: 6/20 cells at λ̂=0, all short x trend).
                    return None
                arrivals_window = self._scan_disposition_store.baseline_arrival_rate(
                    symbol=position.symbol,
                    side=side,
                    regime=regime,
                    window_start=census.window_start,
                    window_end=census.as_of,
                    include_peers=False,
                )
                if arrivals_window.observation_count < 1.0:
                    # The store's own whole-observation gate, applied to the EXPOSURE term too
                    # (검수 S1): a regime that just began has ~zero conditioned observations in the
                    # window -> expected = λ̂ × ~0 -> the vacuous excess reopens. A straddling
                    # crumb is not exposure (store docstring), so neither is it here.
                    return None
                return rate * arrivals_window.observation_count

            return flow_excess(
                census,
                expected_same=expected_for(position.side),
                expected_opposite=expected_for(opposite_side),
            )
        except Exception:  # noqa: BLE001 — an instrument never aborts a protective tick
            logger.warning(
                "signal-flow excess unavailable for position=%s (frame=%s)",
                frame.position.position_id,
                frame.frame_id,
                exc_info=True,
            )
            return SignalFlowExcess(same_excess=None, opposite_excess=None)

    def _record_signal_arrivals(
        self, frame: ManageFrame, reads: Sequence[FreshScenarioRead]
    ) -> int:
        """Durably record this frame's signal arrivals (S7 write half). Returns rows created.

        The reads are the SAME ``secondary_reads`` projection the M6 lane elects from — no second
        projection and no second availability clock (§3-J) — and the relation is the M6 classifier's
        verdict, so this lane adds observation, never judgment. Charter-gated and fail-soft exactly like
        the census read above; a position with no charter has no window, hence no plane.
        """
        window_seconds = signal_window_seconds(frame.position.charter)
        if window_seconds is None:
            return 0
        try:
            return self._effect_store.record_signal_arrivals(
                signal_arrivals(
                    frame,
                    reads,
                    correlation_clusters=self._correlation_clusters,
                    window_seconds=window_seconds,
                )
            )
        except Exception:  # noqa: BLE001 — an instrument never aborts a protective tick
            logger.warning(
                "signal-flow arrivals not recorded for position=%s (frame=%s)",
                frame.position.position_id,
                frame.frame_id,
                exc_info=True,
            )
            return 0

    @staticmethod
    def _position_id(position: OpenProtectedPosition) -> str:
        return position_identity(
            position.scenario_id,
            position.leg_id,
            position.symbol,
            position.position_side.value,
        )

    def _current_open_quantity(self, position: OpenProtectedPosition) -> float:
        position_id = self._position_id(position)
        for row in self._effect_store.read_shadow_account().open_positions:
            if row.position_id == position_id:
                return row.quantity
        return 0.0

    # -- boot reconcile (I5: UNKNOWN terminalization + per-position protection re-arm) -----------

    def reconcile_boot_protection(self, now: datetime) -> ReconcileReport:
        """Re-derive the durable protection baseline at boot for a restart with open positions (I5).

        The concrete ``BootProtectionReconcilerPort`` :class:`AppBoot` calls in place of the old I5
        deferral, so a restart carrying open positions is no longer forced to DEGRADED (protective-
        only) forever. Root cause of that stall: ``AppBoot.reconcile`` returned not-ready for ANY
        open position -> ``workers.start(allow_new=False)`` -> ``RuntimeTicks._boot_ready`` stays
        False -> ``health.reconcile_complete``/``market_baseline_ready`` stay False -> ``health.ready``
        is NEVER True -> a ``recovery:`` kill tripped once in the initial protection-debt window can
        never be cleared (``clear_if_reason`` requires ``health.ready``). This method proves the
        baseline instead of asserting it, so a genuinely-protected restart reaches RUNNING.

        Three steps, all off the DURABLE effect store (shadow venue — no exchange re-query):

          1. UNKNOWN-order terminalization — resolve any order stuck in ``UNKNOWN_RECONCILE`` from its
             own projection truth (``terminalize_unknown_orders``); its remaining-unresolved count
             flows into the report (>0 keeps the boot not-ready, fail-closed).
          2. per-position protection re-arm — for every open protected position NOT already complete
             (debt covered AND a valid active close_position STOP — the SAME F6-redefined criterion
             ``_rearm`` uses), re-arm the recorded stop across the position's funded parents via the
             EXACT manage-tick re-arm path (``_arm_stop`` + ``_supersede``, not a second copy), then
             re-derive the durable protection debt. A fully-orphaned position with NO stop source, or
             one with no active protective leg at all, cannot be re-armed here and leaves debt > 0.
          3. snapshot coherence — the shadow venue's coherent "broker snapshot" at boot is the durable
             shadow account (a network scan requires the RUNNING phase + is out of boot scope), so a
             successful, non-raising re-derivation of the account/protection state IS the freshness
             proof; a corrupt/unreadable store raises and boot fails closed upstream.

        Returns a :class:`ReconcileReport` (the app-layer readiness SSOT — ``ready_for_new_entries``
        ANDs all four fields): ``unknown_order_count`` = unresolved UNKNOWN orders,
        ``protection_debt_quantity`` = residual debt AFTER the re-arm sweep, ``baseline_ready`` = the
        reconcile ran to completion, ``state_parity`` = zero debt AND every open position carries a
        valid STOP. Any shortfall -> not-ready -> the runtime starts DEGRADED (거동 보존). The durable
        kill is never touched here (the caller owns the fresh-init clear rule).
        """
        # Step 1 — durable UNKNOWN-order terminalization (dormant in the shadow venue: 0 rows).
        unknown_unresolved = self._effect_store.terminalize_unknown_orders()

        # Step 2 — per-position protection re-arm for any position not already complete.
        positions = self._effect_store.read_open_protective_positions()
        incomplete = [p for p in positions if not self._protection_complete(p)]
        # Step 2b — positions whose STOP must be RECONSTRUCTED from 06's own durable approval
        # (``execution_order_facts.stop_price``, never a fabricated level and never the thesis
        # invalidation — see ``_boot_orphan_stop_sources``) rather than restored from a recorded
        # stop. Two shapes need this, and both would otherwise strand the runtime DEGRADED forever:
        #   * fully-orphaned positions (NO active protective leg at all) — INVISIBLE to
        #     ``read_open_protective_positions`` (its INNER JOIN on protective legs drops them), so the
        #     re-arm loop above could never reach them.
        #   * STOP-missing positions (a live TP leg but NO STOP) — VISIBLE to that reader (they carry a
        #     protective leg), yet ``_boot_rearm`` can only early-return for them (``_stop_price`` is
        #     None, so there is no recorded stop to restore). Generalized from the orphan fix (#13, §3-K:
        #     the class is "an open position with NO stop must be re-armed from its APPROVED geometry,
        #     whether it is fully-orphaned or only STOP-missing") — the SAME lane, no dualization.
        # A position with no readable approval stays unprotected (its full debt keeps boot not-ready =
        # DEGRADED, fail-closed — no arbitrary stop 날조).
        orphans = self._effect_store.read_open_positions_without_protection()
        stop_missing = [p for p in incomplete if self._stop_price(p) is None]
        reconstruct = list(orphans) + stop_missing
        if incomplete or orphans:
            # Acquire the effect-outbox fencing lease ONLY when a re-arm is actually needed (the same
            # aggregate/owner the manage tick uses; the first worker tick re-acquires, bumping the
            # token). Lazy so a fully-protected restart touches no durable ownership row.
            lease = self._lease_store.acquire(
                _EFFECT_OUTBOX_KEY, self._lease_owner_id, now, self._lease_ttl
            )
            for position in incomplete:
                # A STOP-missing position early-returns here (no LIVE stop leg) and is re-armed from its
                # durable coordinate below; a position WITH a live recorded stop is restored here.
                try:
                    self._boot_rearm(position, lease, now)
                except Exception:  # per-position isolation (mirrors run_once): a re-arm store fault
                    # leaves THIS position under-protected (its residual debt keeps the boot
                    # not-ready = DEGRADED, fail-closed) but never aborts the whole reconcile into
                    # FAILED. A read-level fault (corrupt store) below still propagates -> FAILED.
                    logger.warning(
                        "boot protection re-arm failed for position=%s; leaving protective-only "
                        "(fail-closed)",
                        self._position_id(position),
                        exc_info=True,
                    )
            if reconstruct:
                reconstruct_stops = self._boot_orphan_stop_sources(reconstruct)
                for position in reconstruct:
                    stop_price = reconstruct_stops.get(self._position_id(position))
                    if stop_price is None:
                        logger.warning(
                            "boot stop reconstruction skipped position=%s "
                            "reason=no_approved_stop_coordinate; leaving unprotected "
                            "(fail-closed)",
                            self._position_id(position),
                        )
                        continue
                    try:
                        self._boot_arm_stop(position, stop_price, lease, now)
                    except Exception:  # per-position isolation (mirrors above)
                        logger.warning(
                            "boot stop reconstruction failed for position=%s; leaving unprotected "
                            "(fail-closed)",
                            self._position_id(position),
                            exc_info=True,
                        )

        # Step 3 — re-derive the durable truth AFTER the sweep (fresh reads; a store fault raises and
        # boot fails closed). ``total_protection_debt_quantity`` already counts a fully-unprotected
        # open position (credit 0 -> full debt), so debt==0 proves every open position is covered; the
        # explicit valid-STOP check is the "유효 close_position STOP 존재" clause (§3-J: not left implicit).
        debt_after = self._effect_store.total_protection_debt_quantity()
        positions_after = self._effect_store.read_open_protective_positions()
        protected_ids = {self._position_id(p) for p in positions_after}
        open_ids = {
            row.position_id
            for row in self._effect_store.read_shadow_account().open_positions
        }
        every_open_has_valid_stop = open_ids.issubset(protected_ids) and all(
            self._stop_price(p) is not None for p in positions_after
        )
        state_parity = debt_after == 0 and every_open_has_valid_stop
        return ReconcileReport(
            unknown_order_count=unknown_unresolved,
            protection_debt_quantity=debt_after,
            baseline_ready=True,
            state_parity=state_parity,
        )

    def _protection_complete(self, position: OpenProtectedPosition) -> bool:
        """The F6-redefined completeness criterion (reused from ``_rearm``): debt covered AND a STOP.

        ``debt_covered`` = the aggregated ENTRY+ADD protection credit covers the current open (the
        SAME formula ``_rearm`` uses); ``has_valid_stop`` = an active non-terminal close_position STOP
        with a price exists (``_stop_price`` is not None). Both must hold for a position to be skipped
        by the boot re-arm sweep — an orphaned-ADD debt (protected < open) OR a missing STOP re-arms.
        """
        debt_covered = (
            position.protected_quantity + _QTY_TOLERANCE >= position.open_quantity
        )
        has_valid_stop = self._stop_price(position) is not None
        return debt_covered and has_valid_stop

    def _boot_rearm(
        self, position: OpenProtectedPosition, lease: OwnerLease, now: datetime
    ) -> None:
        """Re-arm the recorded protective stop for one incomplete position via the manage-tick path.

        Sources the stop from the position's OWN most-protective active STOP (``_stop_price``) — a
        RESTORATION of recorded protection, never a new tighten — so it is exempt from the loss-side
        gate (``enforce_loss_side=False``; ``mark`` is then unused, ``average_entry_price`` passed as
        a valid placeholder). ``_arm_stop`` arms one close_position STOP per funded parent (ENTRY +
        each filled/orphaned ADD, from ``read_position_funded_orders``) crediting min(remaining,
        parent_filled), driving the blended debt to 0; ``_supersede`` with ``STOP_LEG_ONLY`` then
        cancels the superseded old STOP legs (excluding the just-armed) while PRESERVING the TP leg —
        the IDENTICAL scope + sequence the manage tick's REARM directive uses (``_assemble_rearm``;
        no dualization). A position with NO stop source (fully orphaned) cannot be re-armed and is
        left with debt > 0 (fail-closed: the boot stays not-ready). Crash-idempotent: the boot key is
        stable per (position, version, stop), so a re-boot before promotion re-derives the SAME
        stop_coid -> ``_arm_one_stop`` no-ops (no double-arm).
        """
        stop_price = self._stop_price(position)
        if stop_price is None:
            # No recorded stop to restore (fully orphaned OR a TP-only STOP-missing position) — the
            # reconstruction lane in ``reconcile_boot_protection`` re-arms it from 06's approved stop
            # instead (``_boot_orphan_stop_sources``).
            return
        self._boot_arm_stop(position, stop_price, lease, now)

    def _boot_arm_stop(
        self,
        position: OpenProtectedPosition,
        stop_price: float,
        lease: OwnerLease,
        now: datetime,
    ) -> None:
        """Arm ``stop_price`` across the position's funded parents via the manage-tick re-arm path.

        The shared durable-arm body for BOTH boot re-arm callers: :meth:`_boot_rearm` sources
        ``stop_price`` from the position's OWN LIVE most-protective STOP (a restoration), while the
        reconstruction lane sources it from the position's durable stop history + 06 approvals
        (:meth:`_approved_stop_for` — a fully-orphaned position has no LIVE STOP to restore).
        ``enforce_loss_side=False`` — a RESTORATION of an approved/armed SL, so if the mark already
        passed it the next exit tick triggers it
        through the standard sim rather than stranding the debt. STOP_LEG_ONLY supersede cancels only
        superseded old STOPs and preserves the TP leg (ALL_PROTECTIVE_LEGS would drop the TP); for a
        fully-orphaned position there are no old STOP legs, so the supersede is a no-op.
        """
        # BOOT GAP GUARD (grok REFUTE S1, 2026-08-05 — _rearm 과 동일 클래스의 boot 인스턴스):
        # outage 재기동은 gap 이 실재하는 바로 그 국면이다. 살아있는 구 STOP 이 있고 미소진
        # hole 이 증명되면 boot supersede 를 DEFER — 구 STOP 이 보호+판정자 둘 다 유지하고,
        # exit 레인이 hole 을 소진한 뒤 manage REARM 경로(같은 가드)가 회복한다. 고아(살아있는
        # 구 STOP 0)는 취소할 판정자가 없으므로 즉시 무장(지연 = 무보호 연장이라 역해악).
        if self._has_live_stop_leg(position) and self._protective_eval_gap_exists(
            position, now
        ):
            logger.info(
                "boot re-arm deferred (unconsumed exit-eval gap) position=%s stop=%s",
                self._position_id(position),
                stop_price,
            )
            return
        key = self._boot_rearm_key(position, stop_price)
        rearm_coids = self._arm_stop(
            key,
            position,
            stop_price,
            position.open_quantity,
            position.average_entry_price,  # mark unused (enforce_loss_side=False)
            lease,
            now,
            enforce_loss_side=False,
        )
        if not rearm_coids:
            return
        self._supersede(
            position, SupersedeScope.STOP_LEG_ONLY, key, lease, now, rearm_coids
        )

    def _boot_orphan_stop_sources(
        self, orphans: Sequence[OpenProtectedPosition]
    ) -> dict[str, float]:
        """Map each orphan's ``position_id`` → the APPROVED protective stop to re-arm.

        SOURCE = 06's own durable approval, never the thesis invalidation (2026-08-10). The stop this
        lane restores is the one the RISK ENGINE sized against — ``execution_order_facts.stop_price``,
        read through the same :meth:`read_approved_stop_price` SSOT the entry lane (``entry_execution``)
        and the ADD drift gate already use. Re-deriving it from ``candidate.invalidation.boundary`` was
        wrong on three counts, each independently sufficient:

        * **It is algebraically NARROWER than what 06 approved.** ``risk/engine.py`` sets
          ``stop_fraction = max(policy_stop_fraction, invalidation_fraction)``, so the boundary can
          never sit wider than the approved stop and sits strictly inside it whenever the policy floor
          bound (the majority cohort — 라이브 실측 2026-07-27 n=120 진입에서 71%). Boot then re-armed a
          tighter stop than the one the position was sized for, i.e. it partially restored the sizing
          direction retired on 2026-07-21.
        * **Boot cannot check it against the mark.** ``reconcile_boot_protection`` receives no snapshot
          (there is no mark at boot), and ``_boot_arm_stop`` arms with ``enforce_loss_side=False``. A
          boundary the market already passed during downtime therefore became a resting STOP that the
          first closed bar fills AT THE BAR OPEN (``execute/shadow`` open-through) — a market exit at a
          price worse than the coordinate, on a position 06's geometry would have kept alive.
        * **It is not a resting-stop coordinate by design.** The invalidation boundary is gated by
          ``invalidation_closed_confirmed`` / ``_decisive`` / ``_held`` (2026-07-23~25) precisely so a
          wick never kills the thesis; installing it as a resting SL re-introduces the wick-shakeout
          regression those three fixes closed.

        The blast radius was not limited to the stop: the re-armed price becomes ``current_stop``, which
        ``risk/management`` uses as the ADD sizing denominator — one reboot shrank the SL and inflated
        ADD quantity together. And because every 08 stop move is monotone tightening
        (``enforce_no_retreat``), the narrowed geometry could never be walked back for the rest of the
        position's life (one-way door).

        MOST-PROTECTIVE ACROSS THE POSITION'S OWN DURABLE STOPS. Two coordinate families are read and
        the more protective one wins (LONG max / SHORT min):

        * the LAST stop this position actually armed (``read_last_armed_protective_stop`` — terminal
          PROTECT rows included, since ``execution_order_facts`` is append-only and only the live-leg
          readers hide them). This is what makes the lane no-retreat-honest: 08's tightening survives
          the loss of the leg that carried it.
        * every funded parent's approval (``read_position_funded_orders`` → ``read_approved_stop_price``).
          An ADD is sized against the CURRENT stop, so a later parent already carries a tightened
          geometry; the ENTRY approval is the floor of the family.

        A GAIN-SIDE COORDINATE IS NOT REJECTED. A stop trailed to breakeven-or-better sits on the profit
        side of the blended average BY DESIGN (``risk/management`` calls that a valid winner state), and
        rejecting it here would leave the position with NO stop at all — permanently, because a fully
        orphaned position is invisible to the manage and exit ticks (their readers INNER JOIN on live
        protective legs), so it can never reach the ``no_stop_source`` escalation either. Arming a
        profit-side stop at worst realises a gain; refusing to arm risks the whole position. The
        coordinate is therefore logged, not dropped. Only a non-finite / non-positive value yields no
        coordinate — then the position stays unprotected (fail-closed at the caller).

        This lane no longer depends on the scenario row surviving the reaper at all, and a store fault
        propagates (the read-level fail-closed the caller documents) instead of degrading to a looser
        stop.

        Keyed by ``position_id`` (not ``scenario_id``): a ladder's LEG1/LEG2 share one scenario_id but
        have DIFFERENT entry prices and DIFFERENT approval rows, so each is resolved independently.
        """
        sources: dict[str, float] = {}
        for orphan in orphans:
            approved = self._approved_stop_for(orphan)
            if approved is None:
                continue
            entry = orphan.average_entry_price
            gain_side = (
                approved >= entry
                if orphan.position_side is Side.LONG
                else approved <= entry
            )
            if gain_side:
                logger.info(
                    "boot stop reconstruction arming a profit-side stop position=%s side=%s "
                    "entry=%s stop=%s (trailed past the blended average — armed, not dropped)",
                    self._position_id(orphan),
                    orphan.position_side.value,
                    entry,
                    approved,
                )
            sources[self._position_id(orphan)] = approved
        return sources

    def _approved_stop_for(
        self, position: OpenProtectedPosition
    ) -> Optional[float]:
        """The MOST-PROTECTIVE stop THIS GENERATION of the position durably holds.

        Two families, one selection, and both bounded to this position's own lifetime:

        * ``read_last_armed_protective_stop(not_before=first_fill_at)`` — the last STOP this position
          actually armed (terminal rows included), carrying 08's tightening even after the leg holding
          it was lost. An ADD-driven tighten lands here too, because every re-arm writes its own row.
        * ``read_approved_stop_price(position.entry_client_order_id)`` — the approval THIS position was
          opened on. 06's floor.

        Selecting LONG max / SHORT min is the same fail-safe direction ``_stop_price`` uses across live
        legs, so the result is never looser than what the position demonstrably had.

        GENERATION SAFETY IS THE POINT (2026-08-10 검수). ``execution_order_facts`` has no DELETE path,
        while ``shadow_account_positions.position_id`` is a PRIMARY KEY that a LATER position reusing
        the same (scenario, leg, symbol, side) identity takes over — the store documents this reuse
        itself. So a query keyed on identity alone can hand back a CLOSED generation's stop ladder. That
        used to be masked by the loss-side rejection this lane no longer applies, so both families are
        now bounded instead:

        * the armed family by ``first_fill_at``;
        * the approval family by keying on ``entry_client_order_id`` — the order THIS position object
          was built from — rather than by re-querying funded parents by identity, which has no time
          bound at all. The ADD approvals dropped by that choice were never the sharper source anyway:
          an ADD's approval only echoes the stop current at ITS approval, which the armed family
          already records directly and with a generation bound.

        FAIL-CLOSED WITHOUT A LIFETIME. ``first_fill_at`` is ``None`` on legacy / missing-fact rows —
        precisely the cohort where identity reuse cannot be excluded. Arming an unbounded coordinate
        there would be the worst outcome of this whole lane (a stale generation's profit-side stop fires
        at the next bar open), so no coordinate is produced and the caller stays fail-closed.

        Store faults are NOT swallowed — a read-level failure propagates to the caller's fail-closed
        boot path rather than silently landing on a looser stop.
        """
        if position.first_fill_at is None:
            logger.warning(
                "boot stop reconstruction has no position lifetime (first_fill_at is None) "
                "position=%s; refusing to arm an identity-scoped coordinate (fail-closed)",
                self._position_id(position),
            )
            return None
        candidates: list[float] = []
        last_armed = self._effect_store.read_last_armed_protective_stop(
            position.scenario_id,
            position.leg_id,
            position.symbol,
            position.position_side,
            not_before=position.first_fill_at,
        )
        if last_armed is not None and math.isfinite(last_armed) and last_armed > 0:
            candidates.append(float(last_armed))
        approved = self._effect_store.read_approved_stop_price(
            position.entry_client_order_id
        )
        if approved is not None and math.isfinite(approved) and approved > 0:
            candidates.append(float(approved))
        if not candidates:
            return None
        return (
            max(candidates)
            if position.position_side is Side.LONG
            else min(candidates)
        )

    @staticmethod
    def _boot_rearm_key(position: OpenProtectedPosition, stop_price: float) -> str:
        """A crash-idempotent boot re-arm idempotency key, stable per (position, version, stop).

        Distinct namespace (``boot-rearm:``) from the manage tick's frame-derived key so a boot
        re-arm and a manage re-arm never collide in coid space. ``position_version`` (a durable
        mutation counter advanced by every fill, unchanged by a protective arm) + the stop price make
        a re-boot BEFORE any fill reproduce the SAME key (idempotent no-op), while a genuinely new
        re-arm need (advanced version or moved stop) yields a fresh key — the same granularity the
        manage tick's own idempotency key uses.
        """
        stop_tag = hashlib.sha256(f"{stop_price:.10f}".encode()).hexdigest()[:12]
        return (
            f"boot-rearm:{ManageExecutionPipeline._position_id(position)}"
            f":v{position.position_version}:{stop_tag}"
        )

    # -- 08 ADD lane (42i-g: 06 re-approval -> 07 submit -> shadow fill -> ADD-parented re-arm) ----

    def _record_risk_decision(
        self,
        intent: ManageIntent,
        now: datetime,
        *,
        decision: Optional[RiskDecision] = None,
        no_input_reason: Optional[str] = None,
        trace: Optional[SizingTrace] = None,
        book_received_at: Optional[datetime] = None,
        prepared_record: Optional[RiskDecisionRecord] = None,
        capture_expectation: object = None,
        capture_preopened: bool = False,
    ) -> None:
        """Persist ONE 06 ADD verdict (P2-D0-b §4.3). Fail-soft.

        Three verdicts, one writer: an ``allowed`` / ``deny`` from ``evaluate_management_intent``
        (``decision``), or a ``no_inputs`` with the typed cause (``no_input_reason``) when the lane
        could not even assemble 06's inputs. Before this the whole ADD lane left only ``logger.info``,
        which is why the 2026-07-26 ADD-starvation diagnosis had to count ``no_addable_quantity`` by
        grepping stdout and still could not name the binding cap. A store fault is logged and
        swallowed — an evidence append must never abort a manage tick that is protecting an open
        position.

        ``book_received_at`` is the depth snapshot's receive clock when this verdict consumed one, so
        the row's ``available_at`` is ``max(now, that clock)``. A public book can be RECEIVED after the
        tick's ``now`` (the ADD fill already anchors to that honest time), and stamping the verdict at
        ``now`` alone would persist later knowledge into an earlier instant (codex S0). ``None`` = no
        book was consumed (the pre-depth input gaps), so availability is the judgment clock.
        """
        # The XOR contract is checked BEFORE the sink short-circuit (quant REFUTE S3-3): a mis-called
        # site must fail the same way whether or not a store happens to be wired, otherwise the bug
        # hides in every unwired construction (tests, a degraded boot) and only surfaces in
        # production.
        if (decision is None) == (no_input_reason is None):
            raise ValueError("record exactly one of decision / no_input_reason")
        store = self._risk_decision_store
        if store is None:
            return
        record = prepared_record or self._add_risk_decision_record(
            intent,
            now,
            decision=decision,
            no_input_reason=no_input_reason,
            trace=trace,
            book_received_at=book_received_at,
        )
        try:
            if capture_preopened:
                store.record(
                    record,
                    capture_expectation=capture_expectation,
                    open_capture=False,
                )
            else:
                store.record(record)
        except Exception:  # noqa: BLE001 — an evidence append never aborts a manage tick
            logger.warning(
                "risk-decision capture failed for add intent=%s",
                intent.manage_intent_id,
                exc_info=True,
            )

    @staticmethod
    def _add_risk_decision_record(
        intent: ManageIntent,
        now: datetime,
        *,
        decision: Optional[RiskDecision],
        no_input_reason: Optional[str],
        trace: Optional[SizingTrace],
        book_received_at: Optional[datetime],
    ) -> RiskDecisionRecord:
        approval = None if decision is None else decision.approval
        if decision is None:
            verdict = RiskVerdict.NO_INPUTS
            reasons: Tuple[str, ...] = (str(no_input_reason),)
        elif decision.allowed:
            verdict = RiskVerdict.ALLOWED
            reasons = ()
        else:
            verdict = RiskVerdict.DENY
            reasons = decision.reasons
        return RiskDecisionRecord(
            lane=RiskLane.ADD,
            verdict=verdict,
            symbol=intent.symbol,
            side=intent.side,
            cell_key=intent.cell_key,
            intent_id=intent.manage_intent_id,
            decision_id=intent.decision_id,
            scenario_id=intent.scenario_id,
            evaluated_at=now,
            available_at=now if book_received_at is None else max(now, book_received_at),
            reasons=reasons,
            intent_payload_digest=intent.payload_digest,
            position_id=intent.position_id,
            leg_id=intent.leg_id,
            planned_add_leg_id=intent.planned_add_leg_id,
            approval_id=None if approval is None else approval.approval_id,
            reservation_id=None if approval is None else approval.reservation_id,
            arming_state=None if approval is None else approval.arming_state,
            policy_version=None if approval is None else approval.policy_version,
            sizing_outcome=None if trace is None else trace.outcome,
            sizing_candidates={} if trace is None else trace.candidates,
            bindings=() if trace is None else trace.bindings,
            quantity=None if approval is None else approval.quantity,
            notional=None if approval is None else approval.notional,
            risk_cash=None if approval is None else approval.risk_cash,
            leverage=None if approval is None else approval.leverage,
            initial_margin=None if approval is None else approval.initial_margin,
            # S03: ADD 레인도 판정 좌표의 경제기하를 durable 로 남긴다(거부 행 포함) — ENTRY 와
            # 같은 census 축이라야 "강등된 다이얼이 두 레인에서 각각 무엇을 바꿨나"를 셀 수 있다.
            geometry_json=(
                None
                if decision is None or decision.geometry is None
                else json.dumps(
                    decision.geometry.as_payload(), sort_keys=True, separators=(",", ":")
                )
            ),
        )

    def _execute_add(
        self,
        intent: ManageIntent,
        mark: float,
        lease: OwnerLease,
        now: datetime,
        *,
        allocation_binding: Optional[AllocationBinding] = None,
        requested_quantity_cap: Optional[float] = None,
        campaign_dispatch_ref: Optional[CampaignDispatchRef] = None,
        existing_attempt_only: Optional[str] = None,
    ) -> bool:
        """Execute one assembled ADD intent as a risk increase. Returns True iff a NEW fill grew it.

        Crash-safe by resume off the durable rung-stable outbox (the ADD client_order_id is derived
        from ``manage_intent_id`` = rung + version + band): the 06 re-approval + 07 prepare + claim
        run ONLY on the FRESH (never-prepared) path; a resume drives off the durable projection. The
        08 ADD never bypasses 06 — kill, blended isolated-liquidation buffer, protection-debt, and
        unknown-orders are ALL re-checked inside ``evaluate_management_intent`` (a risk *increase*, so
        — unlike an exit — it IS blocked by kill/debt). An unwired dependency, a 06 deny, a claim
        deny, or a stale/gone position is journaled and returns False, never crashes the tick.
        """
        if self._calibration_store is None or self._portfolio_port is None:
            self._record_risk_decision(
                intent, now, no_input_reason="add_lane_unwired"
            )
            logger.info(
                "manage add deferred position=%s reason=add_lane_unwired",
                intent.position_id,
            )
            return False
        logical_add_coid = f"mng-add:{intent.manage_intent_id}"
        add_coid = self._effect_store.resolve_add_attempt_client_order_id(
            logical_add_coid,
            now,
        )
        outbox = self._effect_store.outbox_state(add_coid)
        if existing_attempt_only is not None and (
                add_coid != existing_attempt_only or outbox is not EffectState.CLAIMED):
            return False
        freshly_claimed = False
        if outbox is None:
            # FRESH: re-read the durable position (so the ADD sees the post-directive stop/qty), run
            # the 06 gate, then prepare + claim (the only place the ADD order is built).
            position = self._fresh_position(intent.position_id)
            if position is None:
                self._record_risk_decision(
                    intent, now, no_input_reason="position_gone"
                )
                logger.info(
                    "manage add deferred position=%s reason=position_gone",
                    intent.position_id,
                )
                return False
            # The capture is allocated HERE (not inside) so this scope can record the approved verdict
            # after the effect is durable — a refusal is recorded by ``_evaluate_add`` itself, where
            # its typed cause is known. An explicit out-parameter, never pipeline state: two ADD
            # evaluations must not be able to read each other's evidence.
            capture = _AddEvaluationCapture()
            decision = self._evaluate_add(
                intent,
                position,
                now,
                attempt_identity=(None if add_coid == logical_add_coid else add_coid),
                capture=capture,
                **({} if allocation_binding is None else {"allocation_binding": allocation_binding}),
            )
            if decision is None or not decision.allowed:
                reasons = "no_inputs" if decision is None else ",".join(decision.reasons)
                logger.info(
                    "manage add denied position=%s planned_add_leg=%s reasons=%s",
                    intent.position_id, intent.planned_add_leg_id, reasons,
                )
                if campaign_dispatch_ref is not None:
                    self._campaign_journal.record_add_disposition(campaign_dispatch_ref,
                        reason="current_add_inputs_unavailable" if decision is None else "risk_refused:" + reasons)
                return False
            now = capture.decision_at or now
            approval = decision.approval
            if requested_quantity_cap is not None and (
                not math.isfinite(requested_quantity_cap) or requested_quantity_cap <= 0
                or approval.quantity > requested_quantity_cap + _QTY_TOLERANCE
            ):
                self._record_risk_decision(
                    intent, now,
                    decision=RiskDecision(False, ("campaign_target_quantity_changed",)),
                    trace=capture.sizing, book_received_at=capture.book_received_at,
                )
                if campaign_dispatch_ref is not None:
                    self._campaign_journal.record_add_disposition(campaign_dispatch_ref,
                        reason="campaign_target_quantity_changed")
                return False
            order = build_add_approved_order(
                approval=approval,
                decision_id=intent.decision_id,
                scenario_id=intent.scenario_id,
                cell_key=intent.cell_key,
                client_order_id=add_coid,
                quantity=approval.quantity,
            )
            risk_record = self._add_risk_decision_record(
                intent,
                now,
                decision=decision,
                no_input_reason=None,
                trace=capture.sizing,
                book_received_at=capture.book_received_at,
            )
            capture_preopened = False
            capture_expectation = None
            if self._risk_decision_store is not None and hasattr(
                self._risk_decision_store, "begin_capture"
            ):
                capture_preopened = True
                try:
                    capture_expectation = self._risk_decision_store.begin_capture(risk_record)
                except Exception:
                    logger.warning(
                        "ADD risk capture expectation failed before effect intent=%s",
                        intent.manage_intent_id,
                        exc_info=True,
                    )
            try:
                self._effect_store.prepare(
                    order,
                    decision.reservation,
                    planned_add_leg_id=intent.planned_add_leg_id,
                    **({} if campaign_dispatch_ref is None else {"campaign_dispatch_ref": campaign_dispatch_ref}),
                    **({} if capture.campaign_capacity is None else
                       _campaign_cost_arguments(decision, self._limits)),
                )
            except ReservationCapExceeded:
                if hasattr(self._effect_store, "record_post_risk_disposition"):
                    try:
                        self._effect_store.record_post_risk_disposition(
                            order, reason="reservation_contention", available_at=now
                        )
                    except Exception:
                        logger.warning("ADD post-risk contention capture failed", exc_info=True)
                raise
            except ApprovalConflict:
                if hasattr(self._effect_store, "record_post_risk_disposition"):
                    try:
                        self._effect_store.record_post_risk_disposition(
                            order, reason="approval_conflict", available_at=now
                        )
                    except Exception:
                        logger.warning("ADD post-risk conflict capture failed", exc_info=True)
                raise
            finally:
                self._record_risk_decision(
                    intent,
                    now,
                    decision=decision,
                    trace=capture.sizing,
                    book_received_at=capture.book_received_at,
                    prepared_record=risk_record,
                    capture_expectation=capture_expectation,
                    capture_preopened=capture_preopened,
                )
            # claim owns the durable kill/version gate (it re-reads the AuthorityVersionStore inside
            # its own transaction); the context kill flag is advisory (the durable read governs).
            now = self._add_knowledge_time(now)
            context = ApprovalContext(
                now=now,
                portfolio_version=order.portfolio_version,
                reservation_version=order.reservation_version,
                bracket_version=order.bracket_version,
                health_version=order.health_version,
                kill_epoch=order.kill_epoch,
                kill_entries=False,
            )
            claim = self._effect_store.claim(order, context, lease)
            if claim.state is not EffectState.CLAIMED:
                logger.info(
                    "manage add claim denied position=%s reason=%s",
                    intent.position_id, claim.reason,
                )
                return False
            outbox = EffectState.CLAIMED
            freshly_claimed = True

        projection = self._effect_store.read_projection(add_coid)
        filled_this_tick = False
        if projection.status is ExecutionStatus.PREPARED:
            if outbox is EffectState.READY:
                return False  # prepared-but-unclaimed crash: order clock unreproducible -> reaper
            if outbox is not EffectState.CLAIMED:
                return False  # DENIED / terminal outbox
            if not freshly_claimed:
                # Genuine crash-resume: a resume fill is a fresh public-book simulation, so re-read
                # the durable authority (정책3: kill blocks every new risk increase) before it.
                if self._effect_store.resume_entry_or_abandon(add_coid, now, lease) is not None:
                    return False
            if not self._fill_add(intent, projection, mark, lease, now):
                return False
            projection = self._effect_store.read_projection(add_coid)
            filled_this_tick = True

        if projection.status in (ExecutionStatus.FILLED, ExecutionStatus.PARTIALLY_FILLED):
            # Re-arm the ADD-parented protective stop (credits add_qty against the ADD projection, so
            # the blended debt returns to 0 = entry_qty + add_qty). Idempotent, so a resume re-drives
            # it as a no-op. Rung consumption needs NO separate mark now: the fill DURABLY stamped
            # ``planned_add_leg_id`` on the ADD order facts (batch-2 S1-2), so ``_planned_add_leg`` /
            # ``_consumed_add_leg_ids`` read the effect store — atomic with the fill, no cross-store
            # race that could let the same rung re-fire (the arm->mark crash-window double-add).
            self._arm_add_protection(intent, add_coid, projection, lease, now)
            if filled_this_tick:
                logger.info(
                    "manage add filled position=%s planned_add_leg=%s qty=%s",
                    intent.position_id, intent.planned_add_leg_id,
                    projection.cumulative_filled_quantity,
                )
            return filled_this_tick
        return False

    def _add_allocation_reason(
        self,
        intent: ManageIntent,
        position: OpenProtectedPosition,
        *,
        fill_price: float,
        filled_quantity: float,
        current_stop: float,
        now: datetime,
    ) -> Optional[str]:
        """ADD 체결의 **실현 자원 재검** — 진입 레인과 같은 솔버 (교정 2차 4).

        진입 레인은 체결 좌표에서 증거금·청산 버퍼를 다시 풀지만(``entry_execution.
        _fill_allocation_reason``) ADD 레인에는 그 축이 없었다. Codex 예: 부모 ``1@100`` · ADD
        ``1@130`` · 스톱 99 · 10 배면 합산 증거금 23 에 스톱 손실 32 이라 스톱에 닿기 전에 증거금이
        먼저 사라진다(허용 레버리지 6 배). 그래도 rung 은 drift 만 기록하고 체결로 진행했다 —
        "수량 불증가 != 금액 위험 불증가"가 ADD 에서도 그대로 성립한다.

        isolated 는 포지션당 레버리지가 하나이므로 ADD 는 부모의 ``entry_leverage`` 를 **상속**
        한다. 그래서 판정 좌표는 블렌드된 진입가·수량이고, 자본은 ENTRY 와 **같은 함수**
        (``risk.sizing.available_margin_at_fill``)로 센다.

        **되더하는 증거금 = 이 부모 포지션만(교정 3차 B).** 필요 증거금은 부모 + 이 ADD 의 블렌드
        인데 가용에는 심볼·방향이 같은 **형제 포지션**의 증거금까지 되더해, 남의 주머니를 이 체결의
        재원으로 셌다(반례: 부모·형제 각 ``1@100·L10`` · 부모에 ADD ``2@100`` · W30 · 가용 10 →
        필요 30 인데 가용도 30 이 되어 통과 · 정직한 판정은 필요 30 + 형제 10 = 40 > 30). 원장의
        포지션 정체는 ``scenario:leg:symbol:side`` 이고 ``intent.position_id`` 가 바로 그 문자열이다.

        **단 venue bracket 축만은 심볼 전체 노출이다(교정 4차 S1).** 브래킷 명목 상한은 포지션이
        아니라 **심볼**에 걸리는 거래소 사실이고 06 도 같은 범위로 예산을 짠다(``resolve_leg_sizing``
        의 ``venue_bracket`` = ``max_notional − 같은 심볼 전체 노출``). 부모 블렌드만 세면 형제 레그의
        노출이 상한에서 사라져 심볼 상한이 포지션별 상한으로 축소된다 — 그래서 이 축은
        ``risk.sizing.active_symbol_exposure`` + 이 체결로 따로 센다.

        **그 집계는 06 과 글자 그대로 같다(교정 5차).** (a) 기준가는 06 과 같은 **mark** 이고 원가
        바닥(``max(blended_notional, …)``)을 두지 않는다 — 원가가 mark 보다 높은 부모에 얹는 ADD
        에서 06 이 승인한 수량을 재검이 거부했다(반례: 부모 ``5@102`` · mark 100 · ADD ``5@100`` ·
        스톱 · 상한 1000 → 06 은 mark 노출 1000 으로 수량 5 를 승인하는데 원가 바닥 1010 으로
        거부). 원가 블렌드는 증거금·청산 축의 좌표이지 거래소 명목 상한의 좌표가 아니다.
        (b) **타 활성 예약도 센다** — 06 이 이미 예산에서 뺀 항이고, 빠뜨리면 상한을 넘는 체결이
        통과한다. 제외하는 것은 이 체결로 종결되는 **자기 예약**(``manage_intent_id``)뿐이다.

        **자기 예약의 잔량(교정 3차 A).** ADD 는 taker 단발이라 working passive row 가 없다 —
        원장은 전량 체결과 partial 을 모두 ``CONSUMED`` 로 종결하므로(``effect_store.
        _transition_reservation_for_projection``) 이 체결 뒤 살아 있는 자기 예약은 없다.

        판독 실패는 통과가 아니라 포기다(같은 이유 — 판독 실패가 자원 게이트의 우회로가 되면 안
        된다). 이 판정이 보는 것은 아직 원장에 없는 시뮬 체결이므로 포기는 되돌리기가 아니다.
        """
        if self._portfolio_port is None:
            logger.warning(
                "manage add fill abandoned: portfolio port absent position=%s",
                intent.position_id,
            )
            return "add_fill_allocation_unreadable"
        try:
            portfolio = self._portfolio_port.current(now)
            bracket = self._bracket_source.current(intent.symbol, now)
        except Exception:  # noqa: BLE001 - 판독 실패는 통과가 아니라 포기다
            logger.warning(
                "manage add fill abandoned: allocation inputs unreadable position=%s symbol=%s",
                intent.position_id, intent.symbol, exc_info=True,
            )
            return "add_fill_allocation_unreadable"
        if not bracket.usable(
            now, version=portfolio.bracket_version, symbol=intent.symbol
        ):
            logger.info(
                "manage add fill abandoned: venue bracket unusable position=%s symbol=%s",
                intent.position_id, intent.symbol,
            )
            return "add_fill_allocation_unreadable"
        inherited_leverage = float(position.entry_leverage)
        if not math.isfinite(inherited_leverage) or inherited_leverage < 1:
            logger.info(
                "manage add fill abandoned: inherited leverage unreadable position=%s leverage=%s",
                intent.position_id, position.entry_leverage,
            )
            return "add_fill_allocation_unreadable"
        blended_quantity = position.open_quantity + filled_quantity
        blended_notional = (
            position.open_quantity * position.average_entry_price
            + filled_quantity * fill_price
        )
        if blended_quantity <= 0 or blended_notional <= 0:
            return None
        blended_entry = blended_notional / blended_quantity
        # venue bracket 축의 범위(교정 4·5차 S1) — 06 과 **글자 그대로 같은 집계**:
        # ``risk.sizing.active_symbol_exposure`` (열린 같은 심볼 포지션 mark + 활성 같은 심볼 예약,
        # 이 체결로 종결되는 자기 예약만 제외) + 이 ADD 체결의 실현 명목.
        symbol_notional = active_symbol_exposure(
            portfolio, symbol=intent.symbol, exclude_intent_id=intent.manage_intent_id
        ) + filled_quantity * fill_price
        posted_margin = blended_notional / inherited_leverage
        available_margin_cash = available_margin_at_fill(
            portfolio,
            position_id=intent.position_id,
            own_intent_id=intent.manage_intent_id,
            # ADD 는 taker 단발이라 이 체결로 예약이 종결된다(docstring "자기 예약의 잔량").
            own_retained_fraction=0.0,
        )
        loss_side_stop = (
            current_stop < blended_entry
            if intent.side is Side.LONG
            else current_stop > blended_entry
        )
        safe_leverage = inherited_leverage
        liquidation_price = None
        if loss_side_stop:
            geometry = risk_geometry(
                entry_price=blended_entry, stop_price=current_stop, side=intent.side
            )
            safe_leverage = isolated_stop_leverage_cap(
                geometry=geometry,
                bracket=bracket,
                max_leverage=self._limits.max_leverage,
                notional_cap=blended_notional,
                available_margin_cash=available_margin_cash,
                liquidation_buffer_fraction=self._limits.liquidation_buffer_fraction,
            )
            liquidation_price = projected_liquidation_price(
                side=intent.side,
                entry_price=blended_entry,
                quantity=blended_quantity,
                margin=posted_margin,
                bracket_mmr=bracket.maintenance_margin_rate,
            )
        logger.info(
            "manage add fill allocation position=%s symbol=%s fill=%s qty=%s blended_entry=%.8g "
            "margin=%.6g available_margin=%.6g leverage=%s safe_leverage=%s liquidation=%s stop=%s "
            "symbol_notional=%.6g",
            intent.position_id, intent.symbol, fill_price, filled_quantity, blended_entry,
            posted_margin, available_margin_cash, inherited_leverage, safe_leverage,
            liquidation_price, current_stop, symbol_notional,
        )
        if loss_side_stop and safe_leverage < inherited_leverage:
            return "add_fill_allocation_unfit"
        if posted_margin > available_margin_cash + _MARGIN_TOLERANCE:
            logger.info(
                "manage add fill abandoned on insufficient margin position=%s required=%.6g "
                "available=%.6g", intent.position_id, posted_margin, available_margin_cash,
            )
            return "add_fill_allocation_unfit"
        if symbol_notional > bracket.max_notional:
            logger.info(
                "manage add fill abandoned on venue notional ceiling position=%s "
                "symbol_notional=%.6g blended_notional=%.6g max=%.6g",
                intent.position_id, symbol_notional, blended_notional, bracket.max_notional,
            )
            return "add_fill_allocation_unfit"
        return None

    def _fresh_position(self, position_id: str) -> Optional[OpenProtectedPosition]:
        """Re-read the durable OpenProtectedPosition for one id (post-directive state for the ADD)."""
        for position in self._effect_store.read_open_protective_positions():
            if self._position_id(position) == position_id:
                return position
        return None

    def _add_knowledge_time(self, lower_bound: datetime) -> datetime:
        instant = self._knowledge_clock()
        if not isinstance(instant, datetime) or instant.tzinfo is None or instant.utcoffset() is None:
            raise ValueError("ADD decision requires an aware knowledge clock")
        return max(lower_bound, instant)

    def _campaign_candidate_for_add(self, intent: ManageIntent, now: datetime) -> Optional[ScenarioCandidate]:
        # Read actual scenario provenance independently of the capacity payload.
        # Existing public join retains a held scenario past its planning expiry.
        matches = [stored.candidate for stored in self._scenario_store.active_scenarios(
            now, include_scenario_ids=frozenset((intent.scenario_id,)))
            if stored.candidate.scenario_id == intent.scenario_id]
        if len(matches) != 1:
            return None
        candidate = matches[0]
        if (candidate.symbol != intent.symbol or candidate.side is not intent.side
                or candidate.created_at > now):
            return None
        return candidate

    def _evaluate_add_inputs(
        self,
        intent: ManageIntent,
        position: OpenProtectedPosition,
        now: datetime,
        *,
        attempt_identity: str | None = None,
        capture: Optional["_AddEvaluationCapture"] = None,
    ) -> _AddRiskInputs | RiskDecision | None:
        """Read the existing physical/economic inputs once without allocating an order."""
        capture = capture or _AddEvaluationCapture()
        current_stop = self._stop_price(position)
        if current_stop is None:
            # Unprotected -> evaluate_management_intent would deny; skip the inputs build.
            self._record_risk_decision(
                intent, now, no_input_reason="position_unprotected"
            )
            return None
        # The portfolio reducer is keyed to the existing coherent mark frame.
        # Keep that snapshot's own as_of/version; a later book advances only the
        # evaluation/capacity cutoff, not the mark's observation timestamp.
        portfolio = self._portfolio_port.current(now)
        try:
            depth = self._book_source.depth(position.symbol, self._depth_limit)
        except Exception:
            logger.debug("manage add depth unavailable for %s", position.symbol)
            self._record_risk_decision(
                intent, now, no_input_reason="depth_unavailable"
            )
            return None
        if not depth.bids or not depth.asks or depth.received_at is None:
            self._record_risk_decision(
                intent,
                now,
                no_input_reason="depth_incomplete",
                book_received_at=depth.received_at,
            )
            return None
        # From here the verdict is informed by THIS book, so its receive clock bounds the row's
        # availability (a book received after ``now`` must not be stamped as known at ``now``).
        capture.book_received_at = depth.received_at
        now = self._add_knowledge_time(max(now, depth.received_at))
        capture.decision_at = now
        best_bid = depth.bids[0].price
        best_ask = depth.asks[0].price
        # Worst-fill within the add band (F2) drives the feasibility risk unit — the same loss-side
        # extreme evaluate_management_intent sizes on, so the R denominator is coherent with 06.
        low, high = intent.add_band
        worst_fill = high if intent.side is Side.LONG else low
        risk_per_unit = abs(worst_fill - current_stop)
        if not math.isfinite(risk_per_unit) or risk_per_unit <= 0:
            self._record_risk_decision(
                intent,
                now,
                no_input_reason="add_band_risk_per_unit_invalid",
                book_received_at=capture.book_received_at,
            )
            return None
        capacity_reader = getattr(self._effect_store, "read_campaign_risk_capacity", None)
        campaign_capacity = (None if capacity_reader is None else capacity_reader(
            scenario_id=intent.scenario_id, symbol=intent.symbol, side=intent.side,
            as_of=now, portfolio_version=portfolio.version, rates=self._limits.cost_rates,
            exclude_client_order_id=attempt_identity or f"mng-add:{intent.manage_intent_id}",
        ))
        if campaign_capacity is not None and type(campaign_capacity) is not CampaignRiskCapacity:
            raise TypeError("campaign reader must return CampaignRiskCapacity or None")
        capture.campaign_capacity = campaign_capacity
        candidate = (None if campaign_capacity is None and self._add_admission is None
                     else self._campaign_candidate_for_add(intent, now))
        campaign_root = None if candidate is None else candidate.thesis_plan.thesis_id
        if campaign_capacity is not None and (
            campaign_capacity.source_scenario_id is not None
            or campaign_capacity.source_thesis_id is not None
        ):
            # A canonical root may span refined scenario/thesis aliases. Prove
            # THIS source and physical parent independently before accepting it.
            # Both absent fields retain the legacy candidate-root comparison.
            if (candidate is None
                    or campaign_capacity.source_scenario_id != candidate.scenario_id
                    or campaign_capacity.source_scenario_id != position.scenario_id
                    or campaign_capacity.source_scenario_id != intent.scenario_id
                    or campaign_capacity.source_thesis_id != candidate.thesis_plan.thesis_id):
                decision = RiskDecision(False, ("campaign_source_mismatch",))
                self._record_risk_decision(
                    intent, now, decision=decision, trace=capture.sizing,
                    book_received_at=capture.book_received_at,
                )
                return decision
            campaign_root = campaign_capacity.thesis_root_id
        feasibility = build_execution_feasibility(
            scenario_id=intent.scenario_id,
            side=intent.side,
            best_bid=best_bid,
            best_ask=best_ask,
            book=depth,
            risk_per_unit=risk_per_unit,
            assumed_notional=portfolio.equity * self._limits.max_symbol_notional_fraction,
            as_of=now,
            expires_at=now + self._feasibility_ttl,
            provenance=("public-depth-live",),
        )
        bracket = self._bracket_source.current(position.symbol, now)
        edge = self._calibration_store.lookup(
            intent.cell_key,
            now,
            scenario_id=intent.scenario_id,
            liquidity_state=feasibility.liquidity_state,
            expires_at=max(
                min(intent.expires_at, feasibility.expires_at),
                now + timedelta(microseconds=1),
            ),
            capacity_notional=feasibility.capacity_notional,
        )
        context = build_open_position_context(
            position_id=self._position_id(position),
            position_version=position.position_version,
            symbol=position.symbol,
            side=position.position_side,
            open_quantity=position.open_quantity,
            entry_price=position.average_entry_price,
            current_stop=current_stop,
            leverage=float(position.entry_leverage),
            consumed_leg_ids=tuple(
                self._effect_store.filled_add_rung_ids(
                    position.scenario_id,
                    position.leg_id,
                    position.symbol,
                    position.position_side,
                )
            ),
            unknown_order_count=self._effect_store.count_unknown_orders_for_position(
                position.scenario_id,
                position.leg_id,
                position.symbol,
                position.position_side,
            ),
        )
        # An ADD is a risk INCREASE, so it is priced by the same hazard sizing policy the entry lane
        # uses (2026-07-26 review): otherwise a scale-in kept FULL size straight through a FOMC release
        # that had already halved every fresh entry.
        #
        # HF-2 item 1 — the axis is applied to the ADD's QUANTITY, not to its limits. Shrinking
        # ``RiskLimits`` is ratio-preserving for an ENTRY, but an ADD nets the EXISTING leg's risk out
        # of the per-trade R budget (``existing_leg_risk_cash`` — "the blended position owns one R"), so
        # a shrunken budget minus the FULL existing risk collapses the increment and a normally-allowed
        # scale-in came back ``no_addable_quantity`` (codex reproduction: qty 6.6667 -> deny). That is a
        # hazard artifact, not a risk judgment.
        #
        # INVARIANT this restores (stated precisely — FIX-D): a hazard never denies an ADD for a
        # BUDGET-COORDINATE reason; it makes the leg SMALLER. It may still deny by shrinking that leg
        # under an ABSOLUTE floor (``below_venue_minimum`` / ``add_below_min_unit``, ADD-1) — a
        # judgment, not an artifact, since below those floors "smaller" no longer exists.
        # The multiplier is handed to 06 (``size_multiplier``) instead of being applied
        # here, because the correction needs TWO coupled terms — the per-trade R budget AND the existing
        # leg risk netted out of it — and only the evaluator owns both. Applying it here (by shrinking
        # limits, or by rewriting ``intent.max_add_quantity``) is exactly what produced the defect and
        # would additionally forge a digest-bearing risk bound outside 08's assembler.
        size_multiplier = self._hazard_size_multiplier(now, symbol=intent.symbol)
        return _AddRiskInputs(
            context=context, edge=edge, feasibility=feasibility, portfolio=portfolio,
            bracket=bracket, campaign_capacity=campaign_capacity, campaign_root=campaign_root,
            candidate=candidate, size_multiplier=size_multiplier, now=now,
        )

    def _evaluate_add(
        self,
        intent: ManageIntent,
        position: OpenProtectedPosition,
        now: datetime,
        *,
        attempt_identity: str | None = None,
        capture: Optional["_AddEvaluationCapture"] = None,
        allocation_binding: Optional[AllocationBinding] = None,
    ) -> Optional[RiskDecision]:
        """Assemble the actual ADD inputs and constrain 06 with its solved allocation."""
        capture = capture or _AddEvaluationCapture()
        inputs = self._evaluate_add_inputs(
            intent, position, now, attempt_identity=attempt_identity, capture=capture,
        )
        if inputs is None or isinstance(inputs, RiskDecision):
            return inputs
        context, edge, feasibility = inputs.context, inputs.edge, inputs.feasibility
        portfolio, bracket, now = inputs.portfolio, inputs.bracket, inputs.now
        campaign_capacity, campaign_root = inputs.campaign_capacity, inputs.campaign_root
        candidate, size_multiplier = inputs.candidate, inputs.size_multiplier
        if allocation_binding is not None and (
            type(allocation_binding) is not AllocationBinding
            or not allocation_binding.recorded or allocation_binding.allocated_r <= 0
        ):
            decision = RiskDecision(False, ("add_admission_withheld",))
            self._record_risk_decision(
                intent, now, decision=decision, trace=capture.sizing,
                book_received_at=capture.book_received_at,
            )
            return decision
        decision = evaluate_management_intent(
            intent,
            context,
            edge,
            feasibility,
            portfolio,
            bracket,
            self._limits,
            now,
            size_multiplier=size_multiplier,
            attempt_identity=attempt_identity,
            sizing_trace=capture.sizing,
            campaign_capacity=campaign_capacity,
            campaign_thesis_root_id=campaign_root,
            # S07 (R4 §2-c) — ADD 레인 판정: **적용한다**. R4 항목 4 는 ADD 를 부모 포지션과 같은
            # 셋업 열에 놓으므로(ADD 를 새 독립 표본으로 세지 않는다), ADD 가 배분이 준 적 없는
            # 용량을 따로 주장할 수 있으면 그 계약이 깨진다. 결속의 실효는 세 가지다:
            #   ① 승인·예약에 allocation version/digest 가 찍혀, 예약 cap 재적용이 그 배분으로
            #      스코프된다(``infra/effect_store.prepare``);
            #   ② 부분 체결 뒤 배분이 교체됐으면 잔여가 자동 승인되지 않는다;
            #   ③ 체결된 ADD 의 리스크는 다음 04 배분에서 incumbent 열로 들어가 같은 심볼의
            #      후속 후보를 상관만큼 줄인다.
            # DX05: the callback below puts this actual ADD through the common
            # joint solver. Its exact returned binding constrains the final
            # risk pass. The global reader remains only for isolated legacy
            # callers without an admission callback or campaign context.
            allocation_binding=(
                allocation_binding
                if allocation_binding is not None or self._add_admission is not None or campaign_capacity is not None
                   or self._allocation_binding_reader is None
                else self._allocation_binding_reader()
            ),
        )
        if (decision.allowed and allocation_binding is None
                and (campaign_capacity is not None or self._add_admission is not None)):
            if self._add_admission is None or candidate is None:
                decision = RiskDecision(False, ("add_admission_unavailable",), geometry=decision.geometry)
            else:
                binding = self._add_admission(
                    intent=intent, position=context, candidate=candidate, edge=edge,
                    feasibility=feasibility, portfolio=portfolio, bracket=bracket,
                    limits=self._limits, campaign_capacity=campaign_capacity, now=now,
                )
                # A withheld verdict also consumed the callback's later knowledge.
                now = self._add_knowledge_time(now)
                capture.decision_at = now
                if binding is not None and type(binding) is not AllocationBinding:
                    raise TypeError("ADD admission must return AllocationBinding or None")
                if (binding is None or not binding.recorded or not math.isfinite(binding.allocated_r)
                        or binding.allocated_r <= 0):
                    decision = RiskDecision(False, ("add_admission_withheld",), geometry=decision.geometry)
                else:
                    # Target publication may acquire a later physical seal. Recheck
                    # the SAME evidence/capacity with this exact solved binding.
                    capture.sizing = SizingTrace()
                    decision = evaluate_management_intent(
                        intent, context, edge, feasibility, portfolio, bracket, self._limits, now,
                        size_multiplier=size_multiplier, attempt_identity=attempt_identity,
                        sizing_trace=capture.sizing, allocation_binding=binding,
                        campaign_capacity=campaign_capacity, campaign_thesis_root_id=campaign_root,
                    )
        if not decision.allowed:
            # A refusal ends this intent's tick work, so recording it here delays nothing.
            self._record_risk_decision(
                intent,
                now,
                decision=decision,
                trace=capture.sizing,
                book_received_at=capture.book_received_at,
            )
        return decision

    def _fill_add(
        self,
        intent: ManageIntent,
        projection,
        mark: float,
        lease: OwnerLease,
        now: datetime,
    ) -> bool:
        """Single-shot X6 shadow taker fill for the ADD (folds into the SAME position row: blend)."""
        add_coid = projection.client_order_id
        depth = self._book_source.depth(intent.symbol, self._depth_limit)
        book = self._shadow_book(intent.symbol, depth)
        # Honest fill clock (no lookahead): accept at the executing book's real receive time and
        # stamp the recorded event's observed_at with that SAME instant — never the tick-start
        # ``now`` (which would backdate a later-received book = PIT/learning lookahead). Mirrors
        # _fill_entry / _fill_reduce.
        accepted_at = book.as_of
        fill = simulate_aggressive_fill(
            side=intent.side,
            requested_quantity=projection.requested_quantity,
            reference_price=mark,
            book=book,
            accepted_at=accepted_at,
            taker_fee_rate=self._taker_fee_rate,
            latency_adverse_move_bps=self._latency_adverse_move_bps,
        )
        # The periodic reservation reaper is not an authorization boundary. Revalidate every
        # fresh/resumed ADD at the executing book's honest receive time before any position,
        # fee, or rung-consumption record can commit.
        reason = self._effect_store.resume_entry_or_abandon(
            add_coid,
            accepted_at,
            lease,
        )
        if reason is not None:
            logger.info(
                "manage add fill denied position=%s reason=%s",
                intent.position_id,
                reason,
            )
            return False
        # A CLAIMED ADD may resume after a crash without re-running 06. Re-read the durable parent
        # for EVERY fresh/resumed fill so a meanwhile-closed/changed position or a stop tightened
        # into the planned band cannot consume the old approval. Manage/exit share the reducer
        # serialization, so this read and the following record are within one ordered app tick.
        current_position = self._fresh_position(intent.position_id)
        current_stop = (
            None if current_position is None else self._stop_price(current_position)
        )
        prefill_reason = None
        if current_position is None:
            prefill_reason = "position_gone_before_add_fill"
        elif current_position.position_version != intent.position_version:
            prefill_reason = "position_version_changed_before_add_fill"
        elif (
            current_position.protected_quantity + _QTY_TOLERANCE
            < current_position.open_quantity
        ):
            prefill_reason = "protection_debt_before_add_fill"
        elif current_stop is None:
            prefill_reason = "protection_missing_before_add_fill"
        elif (
            intent.side is Side.LONG
            and current_stop >= intent.add_band[0]
        ) or (
            intent.side is Side.SHORT
            and current_stop <= intent.add_band[1]
        ):
            prefill_reason = "add_band_crosses_current_stop"
        elif (
            intent.side is Side.LONG
            and fill.average_fill_price <= current_stop
        ) or (
            intent.side is Side.SHORT
            and fill.average_fill_price >= current_stop
        ):
            prefill_reason = "add_fill_crosses_current_stop"
        if prefill_reason is not None:
            reason = self._effect_store.resume_entry_or_abandon(
                add_coid,
                accepted_at,
                lease,
                forced_reason=prefill_reason,
            )
            if reason is None:
                raise RuntimeError("claimed add parent-state deny did not abandon")
            logger.info(
                "manage add fill denied position=%s reason=%s",
                intent.position_id,
                reason,
            )
            return False
        # S03: 실현 좌표에서 진입 레인과 **같은 계약**을 다시 푼다 — 강등된 수수료 하한 배수
        # (0.33) 대신 "이 체결가에서 목표가 왕복 비용을 갚는가"만 남는다. 스톱은 재유도하지
        # 않고 포지션이 무장한 그 스톱을 쓴다(no-retreat 는 08 소유).
        #
        # **목표 없는 ADD 도 재해석·기록한다**(safety/quant REFUTE S2·S3-2): 구 래퍼는
        # ``target_near_edge is not None`` 일 때만 이 블록에 들어와 신호주도 rung 은 체결 시 경제
        # 검사가 **0** 이었다. 다만 거부는 ``net_reward`` 가 정의될 때만이다 — 목표가 없으면 갚아야
        # 할 보상 축이 없고, 좌표 자체의 실패(스톱 관통)는 위 ``add_fill_crosses_current_stop`` 가
        # 이미 잡는다. 목표가 없어도 실현 기하는 로그로 남아 사후 계측이 가능하다.
        realized = solve_economic_geometry(
            side=intent.side,
            entry_reference=fill.average_fill_price,
            band_low=fill.average_fill_price,
            band_high=fill.average_fill_price,
            invalidation_price=current_stop,
            target_near_edge=intent.target_near_edge,
            # 진입측 슬리피지도 진입 지연 λ 도 이미 ``average_fill_price`` 에 실현돼 있다 —
            # 다시 더하면 같은 비용을 두 번 계상한다(교정 2차 2). 남는 것은 청산 다리의
            # 수수료 + 지연뿐이고 ``realized_entry_cost_rates`` 가 정확히 그것만 청구한다.
            execution_cost_tail_r=0.0,
            cost_r_denominator_quote=1.0,
            cost_rates=self._limits.realized_entry_cost_rates,
            armed_stop_override=current_stop,
        )
        # 실현 좌표의 R 은 |체결가 − 현 스톱| 그 자체다. 첫 판은 그 거리를 **자기 자신으로**
        # 나눈 값을 ``unit_risk`` 로 찍어 항상 1 이 나왔다(교정 2차 7) — 관측치가 아니라 상수였다.
        # 실제 drift(승인 예산 대비 배수)는 아래 ``fill_risk_drift`` 가 승인 unit risk 로 잰다.
        logger.debug(
            "manage add realized geometry position=%s fill=%s stop=%s net_reward=%s cost_r=%.4f "
            "unit_risk_quote=%.8g",
            intent.position_id,
            fill.average_fill_price,
            current_stop,
            realized.net_reward_quote,
            realized.cost_r,
            realized.risk_per_unit_quote,
        )
        if realized.net_reward_quote is not None and realized.net_reward_quote <= 0:
            reason = self._effect_store.resume_entry_or_abandon(
                add_coid,
                accepted_at,
                lease,
                forced_reason="add_geometry_invalid_at_fill",
            )
            if reason is None:
                raise RuntimeError("claimed add fill economics deny did not abandon")
            logger.info(
                "manage add fill denied position=%s reason=%s geometry=%s",
                intent.position_id,
                reason,
                ",".join(realized.reasons),
            )
            return False
        if intent.ladder_entry_near_edge is not None:
            economic_reference = (
                min(intent.ladder_entry_near_edge, current_position.average_entry_price)
                if intent.side is Side.LONG
                else max(intent.ladder_entry_near_edge, current_position.average_entry_price)
            )
            # S03: rung 개선분의 하한도 왕복 비용 회수 가능성 하나로 좁힌다(강등된 0.33 배수 대신).
            if add_rung_reward_fraction(
                entry_near_edge=economic_reference,
                add_price=fill.average_fill_price,
                side=intent.side,
            ) <= 0 or abs(economic_reference - fill.average_fill_price) <= (
                self._limits.round_trip_cost_fraction * fill.average_fill_price
            ):
                reason = self._effect_store.resume_entry_or_abandon(
                    add_coid,
                    accepted_at,
                    lease,
                    forced_reason="add_rung_reward_under_fee_floor_at_fill",
                )
                if reason is None:
                    raise RuntimeError("claimed add rung economics deny did not abandon")
                logger.info(
                    "manage add fill denied position=%s reason=%s",
                    intent.position_id,
                    reason,
                )
                return False
        # ADD RISK-DRIFT GUARD (2026-07-28 원장 분해) — the SAME defect class as the entry lane, not an
        # entry-only accident: 06 sizes the rung on its band's WORST fill (``risk/management`` builds
        # ``risk_geometry(entry_price=worst_fill, stop_price=current_stop)``), the fill then executes
        # at the mark against a live book, and ``_arm_add_protection`` re-arms the position stop
        # without recomputing the unit. A rung filled past its own band edge therefore carries more R
        # than the blended budget allowed. Measured in the APPROVAL's coordinates (the durable order
        # row) so entry and ADD share ONE definition of drift; the stop actually armed can only be
        # tighter than the approved one (``enforce_no_retreat``), so this is the conservative side.
        # Placed LAST so the stop-cross / target / rung-economics gates keep their own reasons.
        # ITS OWN REASON CODES, deliberately not the entry lane's (grok F4): the ADD's denominator
        # SHRINKS as the position's stop ratchets tighter (the band-to-stop distance narrows), so the
        # same ceiling bites harder on a late rung than on a fresh entry — i.e. this gate could
        # quietly throttle pyramiding into a winner, which is the opposite of what it exists for.
        # A separate label is the counter that makes that measurable per lane; an absolute floor on
        # the ADD denominator is the follow-up that measurement is supposed to inform.
        approved_stop = self._effect_store.read_approved_stop_price(add_coid)
        budgeted_risk_per_unit = self._effect_store.read_approved_unit_risk(add_coid)
        if approved_stop is None or budgeted_risk_per_unit is None:
            reason = self._effect_store.resume_entry_or_abandon(
                add_coid,
                accepted_at,
                lease,
                forced_reason="add_risk_budget_unreadable_at_fill",
            )
            if reason is None:
                raise RuntimeError("claimed add risk-budget deny did not abandon")
            logger.info(
                "manage add fill denied position=%s reason=%s",
                intent.position_id,
                reason,
            )
            return False
        # S03: 고정 1.8 배 drift 상한은 기준값으로 강등됐다(§15.2). 실현 위험 배수는 관측치로
        # 계속 기록하고(원장·데스크), 체결 포기 판정은 위 경제기하 재해가 소유한다 — 예산의
        # 2 배로 체결됐어도 목표가 그 비용을 갚으면 좋은 rung 이고, 예산 안이어도 못 갚으면
        # 나쁜 rung 이다. 승인 stop/unit risk 는 위에서 이미 fail-closed 로 읽었다.
        drift = fill_risk_drift(
            fill_price=fill.average_fill_price,
            stop_price=approved_stop,
            budgeted_risk_per_unit=budgeted_risk_per_unit,
        )
        logger.debug(
            "manage add fill risk drift position=%s drift=%.3f baseline_cap=%.3f",
            intent.position_id,
            drift,
            self._limits.max_fill_risk_drift,
        )
        # 실현 자원 재검(교정 2차 4) - 경제 조건을 통과했어도 블렌드된 증거금·청산 버퍼가
        # 부모의 isolated 레버리지를 지탱하지 못하면 이 rung 은 존재할 수 없다.
        allocation_reason = self._add_allocation_reason(
            intent,
            current_position,
            fill_price=fill.average_fill_price,
            filled_quantity=fill.filled_quantity,
            current_stop=current_stop,
            # 06 이 읽은 것과 **같은 시계**(tick ``now``)로 포트폴리오·bracket 을 읽는다.
            # 체결 수신시각(``accepted_at``)은 마크 리듀서의 워터마크보다 앞설 수 있어, 같은
            # 입력이 06 에서는 읽히고 여기서는 못 읽히는 시계 이원화가 된다(진입 레인도 tick
            # ``now`` 를 쓴다 — ``entry_execution._fill_time_gate_reason``).
            now=now,
        )
        if allocation_reason is not None:
            reason = self._effect_store.resume_entry_or_abandon(
                add_coid,
                accepted_at,
                lease,
                forced_reason=allocation_reason,
            )
            if reason is None:
                raise RuntimeError("claimed add allocation deny did not abandon")
            logger.info(
                "manage add fill denied position=%s reason=%s",
                intent.position_id,
                reason,
            )
            return False
        complete = fill.unfilled_quantity <= _FILL_COMPLETE_TOLERANCE
        status = ExecutionStatus.FILLED if complete else ExecutionStatus.PARTIALLY_FILLED
        self._record_execution(
            ExecutionEvent(
                event_id=f"{_MANAGE_ADD_FILL_MODEL}|{add_coid}|{status.value}",
                client_order_id=add_coid,
                exchange_order_id=f"shadow-mng-add:{add_coid}",
                status=status,
                cumulative_filled_quantity=fill.filled_quantity,
                average_fill_price=fill.average_fill_price,
                source_sequence=1,
                observed_at=accepted_at,
                    fee_quote=fill.fee_quote,
                    liquidity_role="taker",
                    slippage_bps=fill.slippage_bps,
                    source_frame_id=fill.source_frame_id,
                    book_observed_at=book.as_of,
                    book_available_at=book.as_of,
                    benchmark_price=fill.benchmark_price,
                    book_digest=fill.book_digest,
            ),
            lease,
        )
        return True

    def _arm_add_protection(
        self,
        intent: ManageIntent,
        add_coid: str,
        add_projection,
        lease: OwnerLease,
        now: datetime,
    ) -> None:
        """Arm an ADD-parented close_position STOP crediting the ADD fill quantity.

        The credit is booked against the ADD projection (filled = add_qty), so it satisfies the
        per-projection ``protected <= filled`` invariant AND completes the ENTRY+ADD blended credit
        (entry stop credits entry_qty; this credits add_qty; sum = blended -> debt 0). The stop price
        is the position's CURRENT protective stop — an ADD never retreats the SL (F3 already proved
        the add band clears it), so this re-arm cannot loosen protection. Idempotent (outbox check).

        Crash recovery (batch-2 S1-1 — supersedes the earlier FALSE "re-drives THIS arm" note): if a
        crash lands after the fill but before this arm, this specific add_coid's arm is NOT re-driven
        (a version-bumped re-fire uses a fresh add_coid), so the ADD's protective stop stays unarmed
        = a blended PROTECTION_DEBT. That debt is now RECOVERED by the REARM path, not this method:
        ``_funded_stop_parents`` reads EVERY durable funded ENTRY+ADD projection (including this
        orphaned ADD, which has no active protective leg), and the PROTECTION_DEBT->REARM decision
        arms the orphan's residual credit and drives the debt to 0 (``_rearm`` no-ops only when every
        funded parent is covered at the target). The position was never unprotected meanwhile — the
        entry ``close_position`` stop flattens the whole blend on trigger.
        """
        stop_coid = f"mng-add-protect:{add_coid}"
        if self._effect_store.outbox_state(stop_coid) is not None:
            # STATE-MACHINE PARITY with ``_arm_one_stop`` (T4 투어 2026-08-04, grok·codex 합치):
            # an outbox row alone does NOT prove the leg is protecting — prepare_management writes
            # the row and a PREPARED projection together, so a crash between prepare and the NEW
            # record left this arm permanently PREPARED under the old blanket early-return (the
            # one lane that treated the row as a proxy for "armed"). Branch on projection state:
            if self._leg_is_armed(stop_coid):
                return  # genuinely live resting stop (crash replay) — idempotent no-op
            if self._leg_is_terminal(stop_coid) or self._leg_is_unknown(stop_coid):
                # Same decline contract as ``_arm_one_stop``: never revive a terminal coid and
                # never blind-place over an unproven ack — the PROTECTION_DEBT -> REARM path
                # recovers with a fresh coid next tick.
                logger.warning(
                    "add protective leg %s on re-arm (fresh-coid REARM recovers) coid=%s",
                    "terminal" if self._leg_is_terminal(stop_coid) else "UNKNOWN",
                    stop_coid,
                )
                return
            # merely PREPARED (prepare-crash): fall through and COMPLETE the placement.
        position = self._fresh_position(intent.position_id)
        if position is None:
            return  # position closed between fill and re-arm — nothing to protect
        stop_price = self._stop_price(position)
        add_qty = add_projection.cumulative_filled_quantity
        if stop_price is None or add_qty <= 0:
            return
        approval = ManagementApproval(
            management_approval_id=f"mnga-add-protect:{add_coid}",
            position_ref=PositionRef(
                scenario_id=position.scenario_id,
                leg_id=position.leg_id,
                symbol=position.symbol,
                side=position.position_side,
            ),
            action=OrderAction.PROTECT,
            quantity=None,
            close_position=True,
            stop_price=stop_price,
            take_profit_price=None,
            issued_at=now,
            expires_at=now + self._protection_expiry,
            source_decision_id=intent.decision_id,
        )
        # Build the protective order against the ADD projection (parent = the ADD order, order
        # quantity = add_qty), so read_open_protective_positions attributes this leg to the ADD
        # parent and the debt formula credits add_qty on the ADD projection.
        stop_order = build_protective_order(
            approval, add_projection, client_order_id=stop_coid
        )
        self._effect_store.prepare_management(stop_order)
        self._record_execution_batch(
            (
                ExecutionEvent(
                    event_id=f"{_MANAGE_ADD_PROTECT_MODEL}|{stop_coid}",
                    client_order_id=stop_coid,
                    exchange_order_id=f"shadow-mng-add:{stop_coid}",
                    status=ExecutionStatus.NEW,
                    cumulative_filled_quantity=0.0,
                    average_fill_price=None,
                    source_sequence=1,
                    observed_at=now,
                ),
            ),
            lease,
        )
        self._effect_store.record_protection(
            protection_ack_event(
                add_projection, stop_order, source_sequence=2, observed_at=now
            ),
            lease,
        )

    def _management_context(self, order, now: datetime) -> ApprovalContext:
        # A REDUCE skips the authority/version checks in the store's durable denial (구조확정2
        # carve-out) — only expiry + the residual bound apply — so the version fields are the
        # order's own (advisory) values.
        return ApprovalContext(
            now=now,
            portfolio_version=order.portfolio_version,
            reservation_version=order.reservation_version,
            bracket_version=order.bracket_version,
            health_version=order.health_version,
            kill_epoch=order.kill_epoch,
            kill_entries=False,
        )

    def _shadow_book(self, symbol: str, depth: OrderBookSnapshot) -> ShadowBook:
        if depth.received_at is None:
            raise ValueError("depth snapshot must carry a receive time for a shadow fill")
        return ShadowBook(
            bids=tuple(
                ShadowLevel(price=level.price, quantity=level.quantity)
                for level in depth.bids
            ),
            asks=tuple(
                ShadowLevel(price=level.price, quantity=level.quantity)
                for level in depth.asks
            ),
            source_frame_id=(
                f"manage-depth:{symbol}:{depth.last_update_id}:{depth.received_at.isoformat()}"
            ),
            as_of=depth.received_at,
        )


__all__ = [
    "AddAdmissionPort",
    "AuthorityKillExitSource",
    "DepthSource",
    "KillExitSource",
    "ManageExecutionPipeline",
    "ManageExecutionReport",
    "ManageLeaseStore",
    "SnapshotSource",
    "VenueBracketSource",
]
