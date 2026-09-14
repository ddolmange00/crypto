"""Watch-tick opportunity arbitration gate — the 04 OpportunityArbiter's production wiring.

04-6 Phase 2 (2026-08-05, codex 설계조사 §4): the watch tick used to CAS+publish EVERY
INTENT verdict immediately — no cross-candidate arbitration, so a same-symbol LONG/SHORT
simultaneous fire, a net-edge-inferior candidate, or a heat-budget overrun only met their
first gate per-intent inside 06. This gate sits BETWEEN the pure leg evaluation and the
CAS/outbox commit: it assembles one :class:`OpportunityCandidate` per pending scenario
through the SAME producers the entry lane uses (no second formula — codex 조사 계약):

  * feasibility = ``scenario.feasibility.build_execution_feasibility`` on the live public
    book (identical parameterization to ``entry_execution._prepare_and_claim``);
  * edge = ``calibration_store.lookup`` (identical call to ``entry_service.prepare``);
  * provisional sizing = 06-owned ``risk.edge_policy.build_risk_budgeted_candidate``
    (the previously write-only assembler — first production consumer);
  * heat = 06-owned ``risk.heat.project_heat`` cash :class:`HeatBudget`.

and hands the batch to ``OpportunityArbiter.decide``. Only SELECTED scenarios proceed to
CAS+READY; everything else is DEFERRED with its leg runtime untouched, so the trigger is
re-evaluated (and re-arbitrated against fresh economics) next tick.

Fail-closed by construction: a candidate whose assembly raises is deferred (never
published), and an arbiter/portfolio fault defers the WHOLE batch — a risk-increasing
publish can never happen on degraded data. 06 remains the final risk gate on the entry
tick; this gate only REDUCES what reaches the outbox, it can never approve past 06.

Canonical ``thesis_key`` (codex 조사: geometry-bound ``thesis_id`` 를 competition key 로
쓰지 않는다) = ``symbol:strategy_id:side`` — the setup identity, so two geometries of one
setup can never be admitted as two independent theses.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from types import MappingProxyType
from typing import TYPE_CHECKING, Mapping, Optional, Sequence, Tuple

from auto_trade.app.types import DEFAULT_SCAN_INTERVAL_SECONDS
from auto_trade.storage.trade_campaign_ledger import campaign_identity as _campaign_identity
from auto_trade.storage.exposure_targets import ExposureReleaseRequest
from auto_trade.storage.visibility_clock import (
    CLOCK_TIEBREAK_TOLERANCE_SECONDS,
    clock_trails_evidence,
)
from auto_trade.entry.execution_policy import entry_region_verdict
from auto_trade.market_data.market_view import (
    SHARED_MARKET_VIEW_HOLDER,
    SIDE_LONG,
    SIDE_SHORT,
    MarketView,
)
from auto_trade.risk.edge_policy import build_risk_budgeted_candidate
from auto_trade.risk.joint_allocation import (
    ALLOCATION_CAPITAL_EXHAUSTED,
    ALLOCATION_NO_HEADROOM,
    ALLOCATION_ZERO_WEIGHT,
    AllocationBinding,
    AllocationOpportunity,
    AllocationResult,
    ConditionalInputs,
    CovarianceWindows,
    JointAllocationPolicy,
    absent_windows,
    binding_for,
    binding_of,
    ExposureAllocationInput,
    build_exposure_targets,
)
from auto_trade.risk.heat import project_heat
from auto_trade.risk.models import ReservationState
from auto_trade.risk.models import OpenPositionContext, ExposureTargetSet, ParentExposureDemand, ExposureReleaseDisposition
from auto_trade.position.models import ManageDecision
from auto_trade.position.intent import ManageIntent
from auto_trade.setup.edge import EdgeEstimate
from auto_trade.setup.feasibility import ExecutionFeasibility
from auto_trade.setup.arbiter import OpportunityArbiter
from auto_trade.risk.economic_geometry import (
    DEFAULT_ENTRY_GEOMETRY_POLICY,
    EntryGeometryPolicy,
    planning_stop_distance,
    sizing_coordinate,
    sizing_risk_per_unit,
)
from auto_trade.setup.feasibility_builder import build_execution_feasibility

if TYPE_CHECKING:
    from auto_trade.entry.models import EntryIntent
    from auto_trade.risk.models import PortfolioRiskSnapshot, RiskLimits

logger = logging.getLogger(__name__)

#: defer reason codes surfaced through WatchTickReport.defer_codes
DEFER_ASSEMBLY_ERROR = "opportunity_assembly_error"
DEFER_ARBITER = "arbiter_deferred"
DEFER_GATE_ERROR = "opportunity_gate_error"
DEFER_OUTBOX_CONFLICT = "outbox_conflict"
#: S07 (R4 §2-c): the correlation-aware joint allocation put NO risk on this candidate — its
#: expected R did not survive its covariance with what the book already holds (and with the rival
#: candidates of this same tick). This REPLACES the two membership codes the retired rules emitted
#: (``market_view:not_selected`` — outside the three-symbol universe — and
#: ``market_view:exposure_budget`` — past a fixed 2R/2R/3R ceiling). The difference is not
#: cosmetic: those said "you are not eligible", this says "the joint optimum prefers other risk
#: right now", which changes the moment the book or the candidate's edge changes.
DEFER_ALLOCATION_ZERO_WEIGHT = ALLOCATION_ZERO_WEIGHT
#: The shared capital was fully consumed by better-placed risk before this candidate was reached.
DEFER_ALLOCATION_CAPITAL = ALLOCATION_CAPITAL_EXHAUSTED
#: The candidate's own constraint set (depth / capacity / provisional sizing) left it no room.
DEFER_ALLOCATION_NO_HEADROOM = ALLOCATION_NO_HEADROOM
#: S07 검수 item 12 (safety F9) — the FAIL-CLOSED allocation faults. Each one leaves the book's
#: STATE unknown on a RISK-INCREASING publish, so the batch is held rather than admitted on the
#: pre-existing gates alone. Held, never consumed: the legs re-compete next tick.
#:
#: An ABSENT covariance is deliberately NOT one of them: not having measured a correlation is a
#: KNOWN unknown, and the solver treats an unmeasured pair as maximally risk-adding, which is the
#: conservative direction (``joint_allocation.solve_allocation``). Deferring on it would convert a
#: warm-up window into "trade nothing" — a different thing from an unreadable book.
#: The incumbent book (positions / reservations / outstanding intents) could not be read, so the
#: allocation would have been solved against an EMPTY book — the permissive direction.
DEFER_ALLOCATION_BOOK = "allocation:book_unreadable"
#: The solve itself raised, or the R unit could not be resolved from equity.
DEFER_ALLOCATION_SOLVER = "allocation:solver_failed"
DEFER_ALLOCATION_UNIT = "allocation:unit_unreadable"
#: Roster defence-in-depth: the intent's weapon no longer holds ENTERING rights (demoted to
#: ``PASSIVE_OBSERVE`` or disabled after the scenario was written). ``scenario/materializer``
#: guards NEW candidates only; a durable scenario that predates the demotion would otherwise keep
#: entering through its READY intents until its TTL. Held, never admitted — the scenario expires
#: on its own clock.
DEFER_STRATEGY_NOT_ENTERING = "strategy:not_entering"

#: Reservation states that still hold risk, mirroring ``risk/heat._ACTIVE_RESERVATIONS`` — one
#: definition of "a live claim" for heat and for the directional budget (a second, drifting copy is
#: exactly how two gates end up disagreeing about what the book is already carrying).
_ACTIVE_RESERVATIONS = frozenset(
    {
        ReservationState.RESERVED,
        ReservationState.PARTIALLY_CONSUMED,
        ReservationState.RELEASE_PENDING,
        ReservationState.UNKNOWN_RECONCILE,
    }
)

#: How stale a published :class:`MarketView` may be before the gate stops selecting on it, measured
#: from the view's ``tick_as_of`` (the scan tick's START). The view is republished at every tick's
#: END, so from the stamp "two missed publications" is two cadences plus the tick's own duration —
#: three cadences. One missed tick is a blip; two mean the producer is down and the "strongest
#: alt" it names may no longer be strongest at all. Expiry does NOT tighten anything — it releases
#: the rule (see ``_resolve_market_view``). Bootstrap derives the live value from the CONFIGURED
#: ``app.scan_interval_seconds``; this constant only serves callers that inject nothing.
DEFAULT_MARKET_VIEW_MAX_AGE = timedelta(seconds=3 * DEFAULT_SCAN_INTERVAL_SECONDS)
#: How far the management decision clock may lead the exposure store's knowledge clock before the
#: allocation is refused as a clock fault. The tick clock adds a +1µs tie-breaker per tick when the
#: injected clock stands still (``ticks._monotonic_now``); anything beyond a millisecond is not
#: bookkeeping but a genuine skew and stays fail-closed.
MANAGEMENT_ALLOCATION_CLOCK_TIEBREAK_TOLERANCE = timedelta(
    seconds=CLOCK_TIEBREAK_TOLERANCE_SECONDS
)


def _intent_risk_unit_fraction(intent: "EntryIntent") -> float:
    """이 다리의 **R 분모를 가격분수로** — ``|사이징 좌표 − 무장 스톱| / 사이징 좌표``.

    S07 검수 R2 (Codex S1). 공동 배분의 공분산은 관측 레인이 준 **분수 가격수익**이고 ``mu_r`` 은
    거래당 R 이라, 둘을 한 ``M`` 에 담기 전에 심볼 수익을 그 다리의 위험단위로 나눠야 한다. 그 자는
    S03 경제기하가 이미 소유한 단일 R 분모(``sizing_risk_per_unit`` / ``sizing_coordinate``)이며,
    여기서 재유도하지 않고 그 함수 둘을 그대로 부른다 — 사본이 갈라지면 06 이 수량을 나누는 자와
    배분이 위험을 재는 자가 달라진다.

    승인 시점 호가(``sizing_reference``)는 넣지 않는다: 이 게이트는 그 호가를 쥐고 있지 않고, 밴드
    손실측 끝 기준은 06 이 호가로 더 불리해지면 R 이 **커지는** 쪽이라 분모를 작게(=위험을 크게)
    잡는 보수적 방향이다. 좌표가 퇴화(비유한·비양수)면 ``0.0`` = "이 열의 분모는 모른다"이고,
    그 심볼은 추정에서 빠져 솔버의 미측정 경로가 선언 단위로 보수적으로 청구한다.
    """
    reference = float(intent.entry_band.reference)
    low = float(intent.entry_band.low)
    high = float(intent.entry_band.high)
    coordinate = sizing_coordinate(
        side=intent.side, entry_reference=reference, band_low=low, band_high=high
    )
    distance = sizing_risk_per_unit(
        side=intent.side,
        entry_reference=reference,
        band_low=low,
        band_high=high,
        armed_stop=float(intent.invalidation.boundary),
    )
    if not math.isfinite(coordinate) or coordinate <= 0.0:
        return 0.0
    if not math.isfinite(distance) or distance <= 0.0:
        return 0.0
    return distance / coordinate


@dataclass(frozen=True)
class PendingEntryIntent:
    """One INTENT verdict held between watch phase-1 (pure eval) and phase-2 (commit)."""

    scenario_id: str
    leg_id: str
    intent: "EntryIntent"

    @property
    def key(self) -> Tuple[str, str]:
        return (self.scenario_id, self.leg_id)


@dataclass(frozen=True)
class AdmissionReport:
    """Which pending intents may CAS+publish, and why the rest are held this tick."""

    admitted: frozenset
    deferred: Mapping[Tuple[str, str], str]
    #: S07 (R4 §2-c): per-admitted-key ``(allocation version, distribution digest, allocated R)``.
    #: The batch solve is a VECTOR, so what a candidate was admitted WITH is a per-candidate fact —
    #: a process-wide "latest allocation" would hand the entry lane a solve that never contained
    #: this candidate (S07 검수, Codex ②). ``watch`` writes it durably in the SAME transaction as
    #: the leg CAS, and the entry lane reads it back to bound the approved size and to re-check a
    #: partial fill. Empty = no allocation context (``AdmitAllGate``, unit scopes).
    allocations: Mapping[Tuple[str, str], AllocationBinding] = MappingProxyType({})


@dataclass(frozen=True)
class ManagementExposureAllocation:
    """One managed request's solved cap and post-publication decision clock."""

    binding: AllocationBinding
    decision_at: datetime


@dataclass(frozen=True)
class ManagementAllocationRequest:
    """Original risk/evidence contracts for one physical parent's normal ADD."""
    intent: ManageIntent
    position: OpenPositionContext
    edge: EdgeEstimate
    feasibility: ExecutionFeasibility
    requested_quantity_cap: Optional[float] = None

    def __post_init__(self):
        for name, cls in (("intent", ManageIntent), ("position", OpenPositionContext),
                          ("edge", EdgeEstimate), ("feasibility", ExecutionFeasibility)):
            if not isinstance(getattr(self, name), cls):
                raise ValueError(f"management request {name} must be {cls.__name__}")
        if self.requested_quantity_cap is not None and (
                type(self.requested_quantity_cap) not in (int, float)
                or not math.isfinite(self.requested_quantity_cap) or self.requested_quantity_cap <= 0):
            raise ValueError("management request quantity cap must be positive and finite")


@dataclass(frozen=True)
class ManagementTargetRequest:
    """Original elected/capped absolute goal, not a fabricated ADD candidate."""
    position: OpenPositionContext
    demand: ParentExposureDemand
    decision: ManageDecision

    def __post_init__(self):
        from auto_trade.storage.exposure_targets import ExposureDemandSource
        if type(self.position) is not OpenPositionContext:
            raise ValueError("target request requires OpenPositionContext")
        ExposureDemandSource(self.demand, self.decision)
        if (self.demand.parent_position_id, self.demand.symbol, self.demand.side) != (
                self.position.position_id, self.position.symbol, self.position.side):
            raise ValueError("target request physical parent differs")


@dataclass(frozen=True)
class ManagementExposureBatch:
    """Each request owns its cap; all share one published target revision."""
    bindings: Mapping[str, AllocationBinding]
    targets: Optional[ExposureTargetSet]
    decision_at: datetime
    deferred: Mapping[str, str]
    demand_sources: Mapping = field(default_factory=lambda: MappingProxyType({}))
    source_states: Mapping = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self):
        object.__setattr__(self, "bindings", MappingProxyType(dict(self.bindings)))
        object.__setattr__(self, "deferred", MappingProxyType(dict(self.deferred)))
        object.__setattr__(self, "demand_sources", MappingProxyType(dict(self.demand_sources)))
        object.__setattr__(self, "source_states", MappingProxyType(dict(self.source_states)))


class AdmitAllGate:
    """No-arbitration gate — admits every pending intent.

    NOT a production default (there is none: the gate argument is required, so a wiring
    that forgets arbitration fails loudly instead of silently skipping it). This exists
    for unit scopes that exercise watch MECHANICS (CAS, cooloff, reverse-snapshot) where
    arbitration is out of scope, and it states that choice explicitly at the call site.
    """

    def admit(
        self, pending: Sequence[PendingEntryIntent], *, now: datetime
    ) -> AdmissionReport:
        del now
        return AdmissionReport(
            admitted=frozenset(item.key for item in pending), deferred={}
        )


class ArbiterOpportunityGate:
    """Production gate: assemble candidates via the entry lane's own producers, then
    let :class:`OpportunityArbiter` pick the batch that survives portfolio physics."""

    def __init__(
        self,
        *,
        book_source,
        portfolio_port,
        calibration_store,
        limits: "RiskLimits",
        depth_limit: int,
        feasibility_ttl: timedelta,
        ready_intent_reader,
        limits_resolver=None,
        arbiter: Optional[OpportunityArbiter] = None,
        market_view_reader=SHARED_MARKET_VIEW_HOLDER.latest,
        market_view_max_age: timedelta = DEFAULT_MARKET_VIEW_MAX_AGE,
        exposure_unit_r_fraction: Optional[float] = None,
        allocation_policy: Optional[JointAllocationPolicy] = None,
        covariance_source=None,
        allocation_binding_publisher=None,
        exposure_targets_store=None,
        campaign_identity=_campaign_identity,
        exposure_policy_version=None,
        demoted_strategy_ids: Optional[frozenset] = None,
        # S03: reclaim 진입 허용영역 스팬(등록 다이얼 ``entry.reclaim_region_span_mult``). 이
        # 게이트의 심볼 점유 판정은 진입 tick 의 pre-claim 게이트와 **같은 영역**을 재야 한다 —
        # 갈라지면 04 가 아직 채우려는 심볼을 풀어준다. composition root 가 같은 객체를 준다.
        geometry_policy: EntryGeometryPolicy = DEFAULT_ENTRY_GEOMETRY_POLICY,
    ) -> None:
        if depth_limit < 1:
            raise ValueError("depth_limit must be positive")
        if feasibility_ttl <= timedelta(0):
            raise ValueError("feasibility_ttl must be positive")
        if not callable(ready_intent_reader):
            # 교차 틱 이중발행 가드(codex S1): 앞선 틱이 outbox 에 남긴 READY intent 를
            # 못 보는 게이트는 같은 심볼의 상충 후보를 또 발행한다 — 필수 port.
            raise ValueError("ready_intent_reader must be callable")
        self._book_source = book_source
        self._portfolio_port = portfolio_port
        self._calibration_store = calibration_store
        self._limits = limits
        self._depth_limit = depth_limit
        self._feasibility_ttl = feasibility_ttl
        self._ready_intent_reader = ready_intent_reader
        self._geometry_policy = geometry_policy
        if exposure_targets_store is not None and (not callable(campaign_identity) or not exposure_policy_version):
            raise ValueError("exposure publication requires campaign identity and policy version")
        self._exposure_targets_store = exposure_targets_store
        self._campaign_identity = campaign_identity
        self._exposure_policy_version = exposure_policy_version
        # hazard-scaled limits(codex S2): entry tick 은 이벤트·뉴스·변동성 hazard 로 축소된
        # limits 로 사이징한다 — 게이트가 정적 limits 로 청구하면 hazard 구간에서 실제의
        # 최대 2배 heat 를 청구해 정상 후보를 굶긴다. None = 정적 limits(단위 스코프).
        self._limits_resolver = limits_resolver
        self._arbiter = arbiter or OpportunityArbiter()
        # S07 (R4 §2-c). The two PRE-SELECTION MEMBERSHIP rules that used to sit here — the
        # three-symbol universe and the fixed 2R/2R/3R directional budget — are replaced by ONE
        # correlation-aware joint allocation (``risk/joint_allocation``): every pending candidate is
        # priced, placed in a vector beside the risk the book already carries (open positions,
        # active reservations, outstanding READY intents), and given a continuous R weight by
        # ``max mu^T r - 1/2 r^T M r`` over the capital / depth constraint set. A candidate that
        # receives zero weight is deferred with an ``allocation:*`` code; it is never "ineligible".
        #
        # The market view is still read, but only as a CONDITIONAL-DISTRIBUTION input: bias and
        # relative-strength rank tilt the candidate's mu (``conditional_mu_adjustment``), they no
        # longer decide membership. ``market_view_reader=None`` drops the tilt, not the allocation.
        #
        # THE UNIT (safety + quant REFUTE S1, 2026-09-05). ``exposure_unit_r_fraction`` is what one
        # R means as a fraction of equity. ``None`` derives it from ``limits.style_base_r`` (the
        # largest base — so "2R" is never tighter than two full-size trades of any style); a
        # caller whose limits carry no ``style_base_r`` must pass it explicitly. Dividing risk cash
        # by bare equity (the first cut) can never exceed the 6% heat cap, so the 2.0 ceiling was
        # unreachable and the approved guard was inert.
        #
        # ``covariance_source`` is the per-tick Sigma_hat producer (a callable taking the decision
        # instant and returning a ``CovarianceWindows`` — both regimes, reconciled by the allocation
        # against the book's own leg signs). ``None`` = no measured covariance, which is DECLARED
        # rather than assumed: every consumer sees ``absent:unwired`` in the estimate's source, and
        # the solver charges every unmeasured pair as maximally risk-adding (the conservative
        # direction) instead of assuming independence.
        #
        # The default reader is the process-wide holder the scan lane publishes to
        # (``observe/market_view.SHARED_MARKET_VIEW_HOLDER``) — see that module's note on why the
        # seam is a module default rather than a bootstrap injection today.
        if market_view_reader is not None and not callable(market_view_reader):
            raise ValueError("market_view_reader must be callable or None")
        if market_view_max_age <= timedelta(0):
            raise ValueError("market_view_max_age must be positive")
        if covariance_source is not None and not callable(covariance_source):
            raise ValueError("covariance_source must be callable or None")
        # Duck-typed on purpose: the replay A/B axis substitutes a DIFFERENT policy object (the
        # legacy-membership baseline), and requiring one concrete class would make the comparison
        # impossible to express without a flag inside the judgment. The contract is the two members
        # used below, and a policy missing either fails loudly here rather than at admission time.
        if allocation_policy is not None and not (
            callable(getattr(allocation_policy, "allocate", None))
            and hasattr(allocation_policy, "conditional_tilt_r")
        ):
            raise ValueError(
                "allocation_policy must expose allocate(...) and conditional_tilt_r"
            )
        if exposure_unit_r_fraction is None:
            style_base_r = getattr(limits, "style_base_r", None)
            if not style_base_r:
                raise ValueError(
                    "exposure_unit_r_fraction is required when limits carry no style_base_r"
                )
            exposure_unit_r_fraction = max(float(v) for v in style_base_r.values())
        if not math.isfinite(exposure_unit_r_fraction) or exposure_unit_r_fraction <= 0:
            raise ValueError("exposure_unit_r_fraction must be finite and positive")
        # A DENY-list of weapons the arsenal knows but that hold no entering rights (PASSIVE /
        # disabled), not an allow-list of entering ones: an id the arsenal has never heard of is
        # not the failure class this guards (the arsenal is the only scenario producer), and an
        # allow-list would fail CLOSED the moment a harness pins a fixture arsenal different from
        # the runtime's — the "cannot see, therefore trade nothing" regression this gate forbids.
        if demoted_strategy_ids is not None and not isinstance(
            demoted_strategy_ids, frozenset
        ):
            raise ValueError("demoted_strategy_ids must be a frozenset or None")
        self._market_view_reader = market_view_reader
        self._market_view_max_age = market_view_max_age
        self._exposure_unit_r_fraction = float(exposure_unit_r_fraction)
        self._allocation_policy = allocation_policy or JointAllocationPolicy()
        self._covariance_source = covariance_source
        # R4 §2-c binds the approval to the allocation it was granted under. Per-candidate stamps
        # travel durably with the intent (``AdmissionReport.allocations``); this publisher carries
        # the BATCH identity to the lanes that have no candidate column — the management / ADD lane,
        # and the fill-time "has the allocation been replaced?" comparison. INJECTED, never a module
        # global: a replay run must not publish into another run's seam (S07 검수, Codex ② /
        # safety F8). ``None`` = nothing is published (unit scopes).
        if allocation_binding_publisher is not None and not callable(
            allocation_binding_publisher
        ):
            raise ValueError("allocation_binding_publisher must be callable or None")
        self._allocation_binding_publisher = allocation_binding_publisher
        self._demoted_strategy_ids = demoted_strategy_ids or frozenset()
        # E-5 로그 래치 — 마지막으로 기록한 outbox 점유 상태(심볼·점유 intent·밀린 시나리오).
        # 관측 전용이라 판정에 닿지 않고, 프로세스 로컬이라 재기동 시 한 줄 더 나올 뿐이다.
        self._logged_outbox_conflicts: frozenset = frozenset()
        # Same latch discipline for the market-view state: the universe changes on the ~45s scan
        # cadence while this gate runs every 5s, so an unlatched line would repeat one fact ~9x.
        self._logged_market_view: Optional[Tuple] = None
        # Allocation refusals use the E-5 latch too (2026-09-06 실사고, inherited): the retired
        # membership rule held the book's only armed leg on every 5s tick for 3.5h and produced ZERO
        # log lines, because its branch ``continue``d before assembly while the summary line sat
        # behind ``if not candidates``. State = the set of refused (symbol, side, weapon, scenario,
        # code); one line when it changes, silence while it holds.
        self._logged_allocation_refusals: frozenset = frozenset()

    def admit(
        self, pending: Sequence[PendingEntryIntent], *, now: datetime
    ) -> AdmissionReport:
        if not pending and self._exposure_targets_store is None:
            return AdmissionReport(admitted=frozenset(), deferred={})
        try:
            portfolio = self._portfolio_port.current(now)
            heat_budget = project_heat(portfolio, self._limits)
        except Exception as exc:  # noqa: BLE001 — degraded portfolio truth: publish 0
            logger.warning(
                "opportunity gate: portfolio/heat unavailable — deferring all %d pending "
                "intent(s) fail-closed (%s: %s)",
                len(pending), type(exc).__name__, exc,
            )
            return AdmissionReport(
                admitted=frozenset(),
                deferred={item.key: DEFER_GATE_ERROR for item in pending},
            )

        # Cross-tick double-issue guard (codex S1): a READY intent an earlier tick left in
        # the outbox is NOT yet a position/reservation, so the portfolio truth above cannot
        # see it — a same-symbol candidate admitted now could put a conflicting (or
        # duplicate) order in flight. One in-flight order per symbol: defer any candidate
        # whose symbol already has an outstanding READY intent; the leg re-fires next tick
        # once the entry lane consumed (or the reaper retired) the outstanding one.
        # OCCUPANCY IS CONDITIONAL ON THE INTENT STILL BEING LIVE (E-2, 2026-09-03 부검).
        # The 2026-08-05 policy (grok S2) charged a BAND_DRIFTED intent full occupancy for its
        # whole TTL on the reasoning that "the band-waiting intent IS the symbol's active
        # opportunity". Live that reasoning inverted: 1,176 band-drift holds (the WHOLE audit-time
        # log for 2026-09-03; the 587 quoted in ``app/entry_execution`` is the timestamped SLICE of
        # that same day — a subset, not a competing measurement) sat on their
        # symbols for up to 15 minutes each while the market was demonstrably NOT where the
        # trigger declared it had to be, and 98 watch ticks published ``0/N admitted`` behind
        # them. An intent whose own declared region no longer contains the live mid is not the
        # symbol's active opportunity — it is a stale observation waiting to be retired (the
        # entry lane now retires it, ``entry.band_drift_max_holds``), so it stops blocking
        # rivals here. An intent still INSIDE its region keeps the full 08-05 protection: one
        # in-flight order per symbol, no second order racing onto the same book.
        # Fail-closed by construction — an unreadable book/limits leaves the symbol occupied —
        # and 06's own ``symbol_position_exists`` dedup is the backstop if a rival is admitted
        # while the drifted intent's market returns in the same tick.
        #
        # Cross-SYMBOL heat (grok S2): those same outstanding READY intents also claim no
        # heat in the portfolio truth, so a second symbol's candidate could be admitted
        # against budget the in-flight order is about to use. Deduct a conservative upper
        # bound (allocation x equity x max_trade_risk_fraction — the most 06 could approve)
        # from the batch's heat budget; over-deduction only defers marginal candidates
        # until the outbox drains (fail-closed direction, bounded by the same TTL).
        try:
            outstanding = tuple(self._ready_intent_reader())
            # B6 F-6: the occupancy verdict is only ever READ for a symbol some pending candidate
            # wants (``symbol in outstanding_symbols`` below), and each verdict costs a live
            # ``book_ticker`` GET — so an outstanding intent on a symbol nobody is competing for was
            # buying a network round trip per watch tick to answer a question no one asked. Filter to
            # the contested symbols; the answer for every other symbol is unused by construction.
            # (Heat is deducted for ALL outstanding intents below — that path is untouched.)
            contested_symbols = {item.intent.symbol for item in pending}
            occupancy: dict[str, str] = {}
            for intent in outstanding:
                if intent.symbol not in contested_symbols:
                    continue
                if self._occupies_symbol(intent, now):
                    occupancy.setdefault(
                        intent.symbol, getattr(intent, "intent_id", "?")
                    )
            outstanding_symbols = set(occupancy)
            # Heat is deducted for EVERY outstanding intent, drifted or not: a drifted intent
            # can still fill the moment its band is reached, so its budget claim stands even
            # when it has stopped blocking a rival's symbol.
            heat_budget, incumbents = self._ready_claim(
                portfolio, outstanding, now, heat_budget=heat_budget
            )
        except Exception as exc:  # noqa: BLE001 — outbox truth unavailable: publish 0
            logger.warning(
                "opportunity gate: READY outbox unreadable — deferring all %d pending "
                "intent(s) fail-closed (%s: %s)",
                len(pending), type(exc).__name__, exc,
            )
            return AdmissionReport(
                admitted=frozenset(),
                deferred={item.key: DEFER_GATE_ERROR for item in pending},
            )

        # Candidate unit = scenario (its legs are one trade plan sharing one geometry/edge);
        # the first pending leg's intent prices it — every leg carries the same scenario
        # coordinates (band differs per leg, but feasibility risk_per_unit is priced off the
        # firing leg, which is exactly what the entry tick would do first).
        by_scenario: dict[str, list[PendingEntryIntent]] = {}
        for item in pending:
            by_scenario.setdefault(item.scenario_id, []).append(item)

        # S07 allocation inputs, resolved ONCE for the whole batch so every candidate of this tick
        # is judged against one distribution and one book reading (a per-candidate re-read could
        # allocate two candidates against the same remaining capital).
        market_view, market_view_reason = self._resolve_market_view(now)
        self._log_market_view(market_view, market_view_reason)
        windows = self._resolve_covariance(now)
        if incumbents is None:
            # FAIL-CLOSED (S07 검수 item 12): an unreadable book would be allocated as an EMPTY
            # one, which deletes every correlation discount the live positions should impose.
            return AdmissionReport(
                admitted=frozenset(),
                deferred={item.key: DEFER_ALLOCATION_BOOK for item in pending},
            )

        deferred: dict[Tuple[str, str], str] = {}
        candidates = []
        # scenario_id -> (candidate, side, symbol, strategy_id, items)
        priced: dict = {}
        evidence_now = now
        outbox_conflicts: list[Tuple[str, str, str]] = []
        for scenario_id, items in by_scenario.items():
            symbol = items[0].intent.symbol
            if symbol in outstanding_symbols:
                for item in items:
                    deferred[item.key] = DEFER_OUTBOX_CONFLICT
                outbox_conflicts.append((symbol, occupancy[symbol], scenario_id))
                continue
            # Roster defence-in-depth (see DEFER_STRATEGY_NOT_ENTERING). Checked first: a demoted
            # weapon's leftover scenario must not even be priced.
            if (
                self._demoted_strategy_ids
                and items[0].intent.strategy_id in self._demoted_strategy_ids
            ):
                for item in items:
                    deferred[item.key] = DEFER_STRATEGY_NOT_ENTERING
                continue
            side_value = self._intent_side(items[0].intent)
            # S07: EVERY surviving candidate is priced. The retired universe rule skipped assembly
            # for non-selected symbols to save two public GETs — but an unpriced candidate cannot
            # enter an allocation vector at all, and "cheap to refuse" was exactly the property
            # that let a membership rule delete the book's only live opportunity unseen.
            try:
                # The scenario's heat claim = the SUM of its pending legs' allocations
                # (grok S2): pricing only items[0]'s share while admitting every leg would
                # under-claim a same-tick LEG1+LEG2 fire and over-admit a rival scenario.
                allocation_frac = min(
                    1.0, sum(item.intent.allocation_frac for item in items)
                )
                candidate, candidate_as_of = self._build_candidate(
                    items[0].intent, portfolio, now, allocation_frac=allocation_frac
                )
                if candidate_as_of > evidence_now:
                    # The depth GET happened regardless of the verdict below, so its receive clock
                    # is real evidence time and must not be discarded by a later defer.
                    evidence_now = candidate_as_of
                # ``strategy_id`` is LOG-ONLY here, so it is read totally: raising inside this
                # fail-closed block would let a missing observability attribute delete a live,
                # fully-priced candidate — an assembly guard turning into a supply outage.
                priced[scenario_id] = (
                    candidate,
                    side_value,
                    symbol,
                    str(getattr(items[0].intent, "strategy_id", "?")),
                    items,
                )
            except Exception as exc:  # noqa: BLE001 — per-candidate isolation, fail-closed
                logger.warning(
                    "opportunity gate: candidate assembly failed for %s — deferred "
                    "(%s: %s)", scenario_id, type(exc).__name__, exc,
                )
                for item in items:
                    deferred[item.key] = DEFER_ASSEMBLY_ERROR

        # E-5 (2026-09-03 관측 갭 봉합): outbox 점유 기각은 **조립 전**에 일어나므로, 후보가
        # 전부 그렇게 걸린 틱은 아래 조기 반환으로 빠져나가 요약 로그 라인에 닿지 못했다 —
        # 라이브에서 그 기각은 로그가 0줄이었고, 심볼이 왜 굶는지 사후에 알 방법이 없었다.
        # 상태(어느 심볼을 어느 intent 가 잡아 어느 시나리오를 밀었나)가 **바뀔 때만** 1줄:
        # 진입 틱 5s x TTL 15분이면 같은 사실을 180번 찍게 되므로 래치를 둔다.
        conflict_state = frozenset(outbox_conflicts)
        if conflict_state != self._logged_outbox_conflicts:
            self._logged_outbox_conflicts = conflict_state
            if outbox_conflicts:
                logger.info(
                    "opportunity gate: %d scenario(s) deferred — symbol held by an "
                    "outstanding READY intent: %s",
                    len(outbox_conflicts),
                    "; ".join(
                        f"{symbol} held by {intent_id} -> {scenario_id} waits"
                        for symbol, intent_id, scenario_id in sorted(outbox_conflicts)
                    ),
                )
        # ── S07: the joint allocation (R4 §2-c) ─────────────────────────────────────────────
        # ONE solve for the whole batch: the priced candidates compete against EACH OTHER and
        # against the risk the book already carries, through the covariance rather than through a
        # membership table. Candidates that receive a weight go on to the arbiter; the rest are
        # deferred with the allocator's own verdict code.
        allocation = self._allocate(
            priced,
            incumbents=incumbents,
            windows=windows,
            portfolio=portfolio,
            heat_budget=heat_budget,
            market_view=market_view,
        )
        if isinstance(allocation, str):
            # FAIL-CLOSED (S07 검수 item 12): the priced candidates are HELD, not admitted on the
            # pre-existing gates alone. They re-compete next tick against a readable solve.
            for item in pending:
                deferred.setdefault(item.key, allocation)
            return AdmissionReport(admitted=frozenset(), deferred=deferred)
        if allocation.allocation_version and self._allocation_binding_publisher is not None:
            try:
                # The BATCH identity (allocated_r = the shared capital this solve left UNSPENT) is
                # what the management / ADD lane binds to: an ADD is not a column of this vector, so
                # the only quantity this solve produced for it is the residual capital. Per-candidate
                # stamps below carry that candidate's own solved R instead.
                self._allocation_binding_publisher(binding_of(allocation))
            except Exception as exc:  # noqa: BLE001 — a publication fault never blocks admission
                logger.warning(
                    "opportunity gate: allocation binding not published — approvals of this tick "
                    "will carry no binding (%s: %s)", type(exc).__name__, exc,
                )
        refusals: list[Tuple[str, str, str, str, str]] = []
        stamps: dict = {}
        for scenario_id, (candidate, side_value, symbol, strategy_id, items) in priced.items():
            refusal = allocation.refusals.get(scenario_id)
            if refusal is not None:
                for item in items:
                    deferred[item.key] = refusal
                refusals.append(
                    (symbol, side_value or "?", strategy_id, scenario_id, refusal)
                )
                continue
            # R4 §2-c "quantity vector": the R this scenario was admitted WITH, split across its
            # pending legs in proportion to the share each leg claims — 06 sizes each leg at
            # ``allocation_frac x style risk``, so a leg must not inherit the whole scenario's R.
            stamp = binding_for(allocation, scenario_id)
            claims = [max(0.0, float(item.intent.allocation_frac)) for item in items]
            total_claim = sum(claims)
            for item, claim in zip(items, claims):
                stamps[item.key] = AllocationBinding(
                    allocation_version=stamp.allocation_version,
                    distribution_digest=stamp.distribution_digest,
                    allocated_r=(
                        stamp.allocated_r
                        if total_claim <= 0
                        else stamp.allocated_r * claim / total_claim
                    ),
                )
            candidates.append(candidate)

        # Allocation refusals — same latch discipline as the outbox line above (2026-09-06 실사고:
        # the book's ONLY armed leg was held by the RETIRED membership rule here every 5s tick for
        # 3.5h with zero trace, because that branch continued before assembly while the summary
        # line sat behind ``if not candidates``).
        refusal_state = frozenset(refusals)
        if refusal_state != self._logged_allocation_refusals:
            self._logged_allocation_refusals = refusal_state
            if refusals:
                logger.info(
                    "opportunity gate: %d scenario(s) deferred by joint allocation "
                    "(capital=%.3fR allocated=%.3fR sigma=%s samples=%d shrink=%.3f): %s",
                    len(refusals),
                    allocation.capital_r,
                    allocation.allocated_r,
                    allocation.covariance.source,
                    allocation.covariance.sample_count,
                    allocation.covariance.shrinkage,
                    "; ".join(
                        f"{symbol}/{side} {strategy_id} {scenario_id} -> {code}"
                        for symbol, side, strategy_id, scenario_id, code in sorted(refusals)
                    ),
                )
        if not candidates:
            if self._exposure_targets_store is not None:
                try:
                    self._publish_exposure_targets(allocation, priced, portfolio, outstanding, evidence_now, set())
                except Exception as exc:
                    logger.warning("opportunity gate: incumbent targets unavailable (%s: %s)", type(exc).__name__, exc)
            return AdmissionReport(admitted=frozenset(), deferred=deferred)

        try:
            # PIT-honest decision clock (codex S0): a live GET can be RECEIVED after this
            # tick's ``now`` — stamping such a book ``as_of=now`` would launder later
            # evidence into an earlier decision instant. The decision clock is therefore
            # the LATEST evidence receive time across the batch (>= now), the same
            # ``max(now, book_received_at)`` doctrine the 06 risk-decision record uses.
            decision = self._arbiter.decide(
                candidates,
                now=evidence_now,
                heat_budget=heat_budget,
            )
        except Exception as exc:  # noqa: BLE001 — arbiter fault: publish 0
            logger.warning(
                "opportunity gate: arbiter fault — deferring the whole batch "
                "fail-closed (%s: %s)", type(exc).__name__, exc,
            )
            return AdmissionReport(
                admitted=frozenset(),
                deferred={item.key: DEFER_GATE_ERROR for item in pending},
            )

        selected = set(decision.selected_scenario_ids)
        admitted = frozenset(
            item.key for item in pending if item.scenario_id in selected
        )
        for item in pending:
            if item.scenario_id not in selected and item.key not in deferred:
                deferred[item.key] = DEFER_ARBITER
        if self._exposure_targets_store is not None:
            try:
                self._publish_exposure_targets(allocation, priced, portfolio, outstanding, evidence_now, selected)
            except Exception as exc:  # publication is required in the production assembly
                logger.warning("opportunity gate: exposure target publication failed (%s: %s)", type(exc).__name__, exc)
                return AdmissionReport(admitted=frozenset(), deferred={
                    item.key: "exposure:publication_failed" for item in pending})
        if deferred:
            logger.info(
                "opportunity gate: %d/%d scenario(s) admitted (%s) — %d intent(s) held "
                "for next tick", len(selected), len(by_scenario), decision.reason,
                len(deferred),
            )
        return AdmissionReport(
            admitted=admitted,
            deferred=deferred,
            allocations=MappingProxyType(
                {key: stamp for key, stamp in stamps.items() if key in admitted}
            ),
        )

    def allocate_management_intent(self, intent, position, edge, feasibility, portfolio, *, now):
        """Compatibility surface: the single request uses exactly the plural solve."""
        from auto_trade.execution.approval import ApprovalConflict
        result = self.allocate_management_intents(
            (ManagementAllocationRequest(intent, position, edge, feasibility),), portfolio, now=now)
        binding = result.bindings[intent.manage_intent_id]
        if binding.allocated_r <= 0:
            raise ApprovalConflict("management request received no joint allocation")
        return ManagementExposureAllocation(binding, result.decision_at)

    def allocate_management_intents(
        self, requests: Sequence[ManagementAllocationRequest], portfolio: "PortfolioRiskSnapshot", *, now: datetime,
        target_requests: Sequence[ManagementTargetRequest] = (),
        release_requests: Sequence[ExposureReleaseRequest] = (),
    ) -> ManagementExposureBatch:
        """One joint solve and durable target revision for all normal ADD proposals.

        Bindings are keyed by manage_intent_id, including zero caps for withheld
        requests. The caller must run 06 again with each exact supplied binding.
        Empty fresh requests carry sealed absolute goals. Only a parent with no
        desired source defaults to Q+I. Expired source goals produce T=None.
        """
        from auto_trade.execution.approval import ApprovalConflict
        try:
            return self._allocate_management_intents(tuple(requests), portfolio, now=now,
                target_requests=tuple(target_requests), release_requests=tuple(release_requests))
        except (ValueError, TypeError, KeyError, IndexError, StopIteration) as exc:
            raise ApprovalConflict("management exposure allocation: " + str(exc)) from exc

    @staticmethod
    def _validate_management_request(request, portfolio, now):
        from auto_trade.execution.approval import ApprovalConflict
        from auto_trade.storage.effect_store import position_identity
        from auto_trade.risk.management import expected_manage_intent_payload_digest
        from auto_trade.strategies.models import Side

        intent, position, edge, feasibility = request.intent, request.position, request.edge, request.feasibility
        physical = position_identity(intent.scenario_id, intent.leg_id, intent.symbol, intent.side.value)
        if (intent.position_id, intent.position_version, intent.symbol, intent.side) != (
                position.position_id, position.position_version, position.symbol, position.side) or physical != intent.position_id:
            raise ApprovalConflict("management allocation parent/side/version mismatch")
        if intent.payload_digest != expected_manage_intent_payload_digest(intent):
            raise ApprovalConflict("management allocation intent payload digest mismatch")
        if any(at > now for at in (portfolio.as_of, intent.created_at, edge.calibrated_at, feasibility.as_of)):
            raise ApprovalConflict("management allocation evidence is from the future")
        if now >= min(intent.expires_at, edge.expires_at, feasibility.expires_at):
            raise ApprovalConflict("management allocation evidence expired")
        if (edge.scenario_id, edge.side, edge.cell_key, feasibility.scenario_id) != (
                intent.scenario_id, intent.side, intent.cell_key, intent.scenario_id):
            raise ApprovalConflict("management allocation edge/feasibility identity mismatch")
        current = [p for p in portfolio.positions if p.position_id == intent.position_id]
        if len(current) != 1 or (current[0].position_version, current[0].symbol, current[0].side,
                current[0].quantity, current[0].entry_price, current[0].stop_price, float(current[0].leverage)) != (
                position.position_version, position.symbol, position.side, position.open_quantity,
                position.entry_price, position.current_stop, float(position.leverage)):
            raise ApprovalConflict("management target context differs from portfolio geometry")
        low, high = intent.add_band
        worst = high if intent.side is Side.LONG else low
        if position.current_stop is None:
            raise ApprovalConflict("management allocation parent is unprotected")
        if (intent.side is Side.LONG and position.current_stop >= low) or (
                intent.side is Side.SHORT and position.current_stop <= high):
            raise ApprovalConflict("management allocation add band crosses stop")
        distance = abs(worst - position.current_stop)
        if not math.isfinite(distance) or distance <= 0 or not math.isfinite(worst) or worst <= 0:
            raise ApprovalConflict("management allocation risk geometry is unavailable")
        return worst, distance

    def _allocate_management_intents(self, requests, portfolio, *, now, target_requests=(), release_requests=()):
        from auto_trade.execution.approval import ApprovalConflict
        from auto_trade.storage.exposure_targets import ExposureDemandSource

        if self._exposure_targets_store is None:
            raise ApprovalConflict("management exposure producer is not configured")
        if now.tzinfo is None or now.utcoffset() is None:
            raise ApprovalConflict("management allocation clock must be timezone-aware")
        actual = self._exposure_targets_store.clock()
        if now - actual > MANAGEMENT_ALLOCATION_CLOCK_TIEBREAK_TOLERANCE:
            # A decision clock materially ahead of the store's knowledge clock is a real clock
            # fault (e.g. a backwards host-clock step) — fail closed for this tick.
            raise ApprovalConflict("management allocation decision clock is ahead of actual clock")
        # Floor at the decision coordinate: the tick clock carries a +1µs monotonic tie-breaker
        # (``ticks._monotonic_now``) when the injected clock has not advanced, so the store clock
        # sampled here can trail it by microseconds. Every durable write below is stamped at the
        # later of the two — never before the decision it records (same floor idiom as the
        # receipt/visibility seals in ``infra/scenario_store`` and ``infra/effect_store``).
        now = max(now, actual)
        by_key, parents, geometry = {}, set(), {}
        for request in requests:
            if not isinstance(request, ManagementAllocationRequest):
                raise ValueError("requests must contain ManagementAllocationRequest")
            key = request.intent.manage_intent_id
            if key in by_key or request.position.position_id in parents:
                raise ApprovalConflict("duplicate management request/parent key")
            geometry[key] = self._validate_management_request(request, portfolio, now)
            by_key[key] = request
            parents.add(request.position.position_id)
        demand_sources, demand_keys = [], set()
        for request in target_requests:
            if type(request) is not ManagementTargetRequest:
                raise ValueError("target_requests must contain ManagementTargetRequest")
            d, position = request.demand, request.position
            if position.position_id in parents or d.request_id in demand_keys:
                raise ApprovalConflict("duplicate/conflicting management target request or parent")
            parents.add(position.position_id)
            demand_keys.add(d.request_id)
            physical = [p for p in portfolio.positions if p.position_id == position.position_id]
            if len(physical) != 1 or (physical[0].symbol, physical[0].side, physical[0].position_version,
                    physical[0].quantity, physical[0].entry_price, physical[0].stop_price, float(physical[0].leverage)) != (
                    position.symbol, position.side, position.position_version, position.open_quantity,
                    position.entry_price, position.current_stop, float(position.leverage)):
                raise ApprovalConflict("management target context differs from portfolio geometry")
            if d.available_at > now or portfolio.as_of > now:
                raise ApprovalConflict("management target evidence is from the future")
            demand_sources.append(ExposureDemandSource(d, request.decision))
        release_parents = set()
        for request in release_requests:
            if type(request) is not ExposureReleaseRequest:
                raise ValueError("release_requests must contain ExposureReleaseRequest")
            release = request.release
            normal = by_key.get(release.increase_intent_id)
            if (normal is None or request.increase_intent != normal.intent or
                    release.parent_position_id != normal.position.position_id):
                raise ApprovalConflict("release requires its exact original normal management request")
            if release.parent_position_id in release_parents:
                raise ApprovalConflict("duplicate release source owner")
            release_parents.add(release.parent_position_id)
        outstanding = tuple(self._ready_intent_reader())
        heat, incumbents = self._ready_claim(
            portfolio, outstanding, now,
            heat_budget=project_heat(portfolio, self._limits),
        )
        if incumbents is None:
            raise ApprovalConflict(DEFER_ALLOCATION_BOOK)
        priced, management_requests, risk_units = {}, {}, {}
        for key, request in sorted(by_key.items()):
            intent, position = request.intent, request.position
            worst, distance = geometry[key]
            cluster = dict(portfolio.correlation_clusters).get(intent.symbol, f"unregistered:{intent.symbol}")
            candidate = build_risk_budgeted_candidate(scenario_id=intent.scenario_id, symbol=intent.symbol,
                side=intent.side, thesis_key=f"position:{intent.symbol}:{intent.side.value}",
                correlation_cluster=cluster, liquidity_pool=intent.symbol, capacity_claim_fraction=1.0,
                edge=request.edge, feasibility=request.feasibility, equity=portfolio.equity, limits=self._limits,
                risk_per_unit_quote=distance)
            candidate = replace(candidate, selection_key=key)
            if intent.max_add_quantity is not None:
                candidate = replace(candidate, provisional_risk_cash=min(
                    candidate.provisional_risk_cash, intent.max_add_quantity * distance))
            if request.requested_quantity_cap is not None:
                candidate = replace(candidate, provisional_risk_cash=min(
                    candidate.provisional_risk_cash, request.requested_quantity_cap * distance))
            priced[key] = (candidate, intent.side.value, intent.symbol, intent.cell_key.strategy_id, ())
            management_requests[key] = (intent, position)
            risk_units[key] = distance / worst
        basis, prices = self._capture_exposure_basis(priced, portfolio, outstanding, now,
                                                     management_requests=management_requests, demand_sources=demand_sources,
                                                     release_sources=release_requests)
        as_of = basis.as_of
        for request in by_key.values():
            self._validate_management_request(request, portfolio, as_of)
        market_view, _ = self._resolve_market_view(as_of)
        if market_view is not None and market_view.tick_as_of > as_of:
            raise ApprovalConflict("management allocation market view is from the future")
        windows = self._resolve_covariance(as_of)
        if any(w.window_end is not None and w.window_end > as_of for w in (windows.normal, windows.stress)):
            raise ApprovalConflict("management allocation covariance is from the future")
        allocation = self._allocate(priced, incumbents=incumbents, windows=windows,
            portfolio=portfolio, heat_budget=heat, market_view=market_view,
            risk_unit_fractions=risk_units)
        if isinstance(allocation, str):
            raise ApprovalConflict(allocation)
        candidates = tuple(value[0] for key, value in priced.items() if allocation.weight_for(key) > 0)
        decision = self._arbiter.decide(candidates, now=as_of, heat_budget=heat)
        selected = set(decision.selected_keys)
        targets = self._publish_exposure_targets(allocation, priced, portfolio, outstanding, as_of, selected,
            management_requests=management_requests, prepared_basis=basis, valuation_prices=prices)
        decision_at = self._exposure_targets_store.clock()
        # Same sub-tick tie-break as the guard at the head of this solve: ``as_of`` carries the
        # tick's +1us monotonic tie-breaker, so this later sample legitimately trails it by
        # microseconds on a stepped clock. Floor the decision coordinate at the evidence it
        # decides on (never earlier); only a trail past the tolerance is a real clock fault.
        if decision_at < as_of:
            if decision_at.tzinfo is None or clock_trails_evidence(
                    decision_at.timestamp(), as_of.timestamp()):
                raise ApprovalConflict("management target is not visible at the actual decision clock")
            decision_at = as_of
        if targets is not None and self._exposure_targets_store.latest(decision_at=decision_at) != targets:
            raise ApprovalConflict("management target is not visible at the actual decision clock")
        if any(decision_at >= min(r.intent.expires_at, r.edge.expires_at, r.feasibility.expires_at) for r in by_key.values()):
            raise ApprovalConflict("management allocation evidence expired before decision")
        import json
        # ``basis.document`` decodes each immutable payload once per snapshot (see
        # ``ExposureBookSnapshot.document``); this comprehension used to re-decode the whole
        # desired-source payload once for the keys and once more inside every ``demand_source_for``.
        effective_sources = {parent: basis.demand_source_for(parent) for parent in basis.document("desired_sources_json")}
        if any(s.demand.status_at(as_of) == "active" and s.demand.status_at(decision_at) != "active"
               for s in effective_sources.values()):
            raise ApprovalConflict("desired source expired before allocation became visible")
        weights = {key: allocation.weight_for(key) if key in selected else 0.0 for key in by_key}
        restricted = replace(allocation, weights=MappingProxyType(weights), allocated_r=math.fsum(weights.values()))
        deferred = {key: (allocation.refusals.get(key, DEFER_ALLOCATION_ZERO_WEIGHT) if allocation.weight_for(key) <= 0
                          else f"{DEFER_ARBITER}:{decision.reason}") for key, weight in weights.items() if weight <= 0}
        if self._allocation_binding_publisher is not None:
            self._allocation_binding_publisher(binding_of(allocation))
        from auto_trade.storage.exposure_targets import read_only_exposure_connection, read_exposure_source_states
        with read_only_exposure_connection(self._exposure_targets_store.path) as connection:
            source_states = read_exposure_source_states(connection, decision_at=decision_at)
        return ManagementExposureBatch({key: binding_for(restricted, key) for key in by_key}, targets, decision_at, deferred,
                                        effective_sources, source_states)

    def _capture_exposure_basis(self, priced, portfolio, outstanding, as_of, *, management_requests=None, demand_sources=(), release_sources=()):
        """Capture one consistent physical book/root basis at post-GET knowledge time."""
        import json
        from auto_trade.storage.effect_store import position_identity

        # A prior publisher may have committed its immutable target/source and
        # crashed before publication. Recover that receipt before taking a new
        # basis; never reuse its old book or invent a new source lifetime.
        self._exposure_targets_store.recover_latest()
        # All preceding market I/O is knowledge acquired at an actual local
        # clock. Exchange event_time is not a local receipt for that knowledge.
        as_of = max(as_of, self._exposure_targets_store.clock())
        campaign_requests = [(item.intent.scenario_id, item.intent.symbol, item.intent.side)
                             for value in priced.values() for item in value[4]]
        campaign_requests.extend((intent.scenario_id, intent.symbol, intent.side)
                                 for intent, _position in (management_requests or {}).values())
        # Management supplies the complete physical portfolio. Its positions and
        # active reservations enumerate every owner symbol, so collect valuation
        # receipts first and then capture exactly one book/root snapshot. Capture
        # verifies that this supplied portfolio still equals the durable book.
        basis = (None if management_requests is not None else
                 self._exposure_targets_store.capture_book(portfolio, as_of=as_of, campaign_requests=campaign_requests,
                                                          demand_sources=demand_sources, release_sources=release_sources))
        owners = {} if basis is None else {o["parent_position_id"] or o["planned_leg_id"]: o for o in basis.document("owners_json")}
        symbols = {value[2] for value in priced.values()} | {o["symbol"] for o in owners.values()}
        if basis is None:
            symbols |= {p.symbol for p in portfolio.positions}
            symbols |= {r.symbol for r in portfolio.reservations if r.state in _ACTIVE_RESERVATIONS}
        prices = {p.symbol: p.mark_price for p in portfolio.positions}
        for symbol in sorted(symbols):
            quote = self._book_source.book_ticker(symbol)
            # Same shared valuation for both sides and every parent of a symbol.
            # BookTickerQuote has event_time but no local received_at. Sample
            # AFTER GET even when a test/provider also supplies a receipt field.
            as_of = max(as_of, self._exposure_targets_store.clock(), getattr(quote, "received_at", as_of))
            price = (float(quote.bid_price) + float(quote.ask_price)) / 2.0
            if not math.isfinite(price) or price <= 0:
                raise ValueError("exposure valuation is unavailable")
            prices[symbol] = price
        if basis is None:
            as_of = max(as_of, self._exposure_targets_store.clock())
            basis = self._exposure_targets_store.capture_book(portfolio, as_of=as_of, campaign_requests=campaign_requests,
                                                             demand_sources=demand_sources, release_sources=release_sources)
        elif as_of != basis.as_of:
            refreshed = self._exposure_targets_store.capture_book(portfolio, as_of=as_of, campaign_requests=campaign_requests,
                                                                 demand_sources=demand_sources, release_sources=release_sources)
            if (refreshed.book_json, refreshed.owners_json, refreshed.campaign_identities_json) != (
                    basis.book_json, basis.owners_json, basis.campaign_identities_json):
                raise ValueError("exposure book changed while valuing targets")
            basis = refreshed
        owners = {o["parent_position_id"] or o["planned_leg_id"]: o for o in basis.document("owners_json")}
        # A READY intent has no executed/reserved quantity yet. Never turn its
        # provisional heat claim into fabricated pending base quantity.
        for intent in outstanding:
            identity = position_identity(intent.scenario_id, intent.leg_id, intent.symbol, intent.side.value)
            if identity not in owners:
                raise ValueError("outstanding READY intent lacks measured pending quantity")
        return basis, prices

    def _publish_exposure_targets(self, allocation, priced, portfolio, outstanding, as_of, selected,
                                  *, management_requests=None, prepared_basis=None, valuation_prices=None):
        """Project existing solved R onto exact owners; no new score or sizing solve."""
        import hashlib
        import json
        from auto_trade.risk.engine import _source_digest
        from auto_trade.storage.effect_store import position_identity
        from auto_trade.strategies.models import Side

        if prepared_basis is None:
            if valuation_prices is not None:
                raise ValueError("valuation prices require their captured exposure basis")
            basis, prices = self._capture_exposure_basis(priced, portfolio, outstanding, as_of,
                                                        management_requests=management_requests)
        else:
            if valuation_prices is None or prepared_basis.as_of != as_of:
                raise ValueError("prepared exposure basis/valuation clock mismatch")
            basis, prices = prepared_basis, valuation_prices
        as_of = basis.as_of
        owners = {o["parent_position_id"] or o["planned_leg_id"]: o for o in basis.document("owners_json")}
        rows, weights, intent_bindings, source_inputs = [], {}, {}, {}
        selected_releases = []
        covered = set()
        risk_unit_cash = portfolio.equity * self._exposure_unit_r_fraction
        for scenario_id, (candidate, _side, symbol, _strategy, items) in sorted(priced.items()):
            if management_requests is not None and scenario_id in management_requests:
                intent, position = management_requests[scenario_id]
                key, identity = intent.manage_intent_id, intent.position_id
                state = basis.source_state_for(identity)
                release_request = basis.release_request_for(identity)
                release, disposition = None, None
                if state is not None:
                    # Withheld/zero columns confer no increase authority. Keep
                    # this owner's original demand in the incumbent rows below.
                    if scenario_id not in selected or allocation.weight_for(scenario_id) <= 0:
                        continue
                    if state.disposition is ExposureReleaseDisposition.CONSUMED:
                        release, disposition = state.release, state.disposition
                    elif release_request is not None:
                        release, disposition = release_request.release, ExposureReleaseDisposition.CONDITIONAL
                        selected_releases.append(release.request_id)
                    else:
                        raise ValueError("management increase requires explicit desired-source supersession")
                owner = owners.get(identity)
                if owner is None or (owner["parent_position_id"], owner["position_version"], owner["symbol"], owner["side"],
                        owner["filled_quantity"]) != (identity, position.position_version, intent.symbol, intent.side.value, position.open_quantity):
                    raise ValueError("management target has no exact current physical parent")
                canonical = basis.campaign_identity_for(intent.scenario_id, symbol=intent.symbol, side=intent.side)
                if canonical is not None and canonical.campaign_id != owner["campaign_id"]:
                    raise ValueError("management parent differs from canonical campaign")
                current = next(p for p in portfolio.positions if p.position_id == identity)
                if (current.entry_price, current.stop_price, float(current.leverage)) != (
                        position.entry_price, position.current_stop, float(position.leverage)):
                    raise ValueError("management target context differs from portfolio geometry")
                if release_request is None and any(o["action"] == "reduce" and position_identity(o["scenario_id"], o["leg_id"],
                        o["symbol"], o["position_side"]) == identity for o in basis.document("book_json")["orders"]):
                    raise ValueError("management increase waits for pending reduction/cancel confirmation")
                if as_of >= min(intent.expires_at, candidate.feasibility.expires_at, candidate.edge.expires_at):
                    raise ValueError("management target evidence expired during publication")
                worst = intent.add_band[1] if intent.side is Side.LONG else intent.add_band[0]
                distance = abs(worst - position.current_stop)
                weights[key] = allocation.weight_for(scenario_id) if scenario_id in selected else 0.0
                rows.append(ExposureAllocationInput(allocation_key=key, **{**owner, "side": intent.side},
                    as_of=as_of, portfolio_version=portfolio.version, reservation_version=basis.reservation_version,
                    valuation_price=prices[symbol], risk_per_quantity_cash=distance,
                    requested_increase_quantity=candidate.provisional_risk_cash / distance,
                    desired_exposure=None if state is None else state.retained_source.demand,
                    desired_release=release, release_disposition=disposition))
                intent_bindings[key] = list(rows[-1].parent_key)
                geometry = {"action": "add", "position_id": identity, "position_version": position.position_version,
                    "scenario_id": intent.scenario_id, "planned_add_leg_id": intent.planned_add_leg_id,
                    "add_band": intent.add_band, "current_stop": position.current_stop,
                    "open_quantity": position.open_quantity, "entry_price": position.entry_price, "leverage": position.leverage,
                    "intent_created_at": intent.created_at.isoformat(), "intent_expires_at": intent.expires_at.isoformat(),
                    "edge_calibrated_at": candidate.edge.calibrated_at.isoformat(), "edge_expires_at": candidate.edge.expires_at.isoformat(),
                    "feasibility_as_of": candidate.feasibility.as_of.isoformat(),
                    "feasibility_expires_at": candidate.feasibility.expires_at.isoformat(),
                    "feasibility_r_denominator_quote": candidate.feasibility.r_denominator_quote,
                    "edge_digest": _source_digest(candidate.edge), "feasibility_digest": _source_digest(candidate.feasibility)}
                geometry_digest = hashlib.sha256(json.dumps(geometry, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
                source_inputs.setdefault(symbol, []).append((key, intent.payload_digest, geometry_digest,
                    distance, candidate.provisional_risk_cash, 1.0, weights[key], geometry))
                covered.add(identity)
                continue
            claims = [float(item.intent.allocation_frac) for item in items]
            total = math.fsum(claims)
            if total <= 0:
                raise ValueError("candidate legs have no declared allocation share")
            for item, share in zip(items, claims):
                intent = item.intent
                identity = position_identity(scenario_id, item.leg_id, symbol, intent.side.value)
                if basis.demand_source_for(identity) is not None:
                    if scenario_id not in selected or allocation.weight_for(scenario_id) * share <= 0:
                        continue
                    raise ValueError("entry increase cannot replace a retained reduction demand")
                canonical = basis.campaign_identity_for(intent.scenario_id, symbol=intent.symbol, side=intent.side)
                if canonical is not None and canonical.source_thesis_id != intent.thesis_id:
                    raise ValueError("candidate declaration changed since intent production")
                campaign = (self._campaign_identity(intent.thesis_id, scenario_id) if canonical is None
                            else canonical.campaign_id)
                owner = owners.get(identity, dict(campaign_id=campaign, symbol=symbol, side=intent.side.value,
                    parent_position_id=None, planned_leg_id=identity, position_version=None,
                    filled_quantity=0.0, pending_increase_quantity=0.0))
                if owner["campaign_id"] != campaign:
                    raise ValueError("candidate belongs to another campaign")
                # Existing candidate geometry producer, the same denominator used
                # for its conservative execution-cost conversion; no mark-risk substitution.
                distance = sizing_risk_per_unit(side=intent.side, entry_reference=intent.entry_band.reference,
                    band_low=intent.entry_band.low, band_high=intent.entry_band.high,
                    armed_stop=intent.invalidation.boundary)
                if not math.isfinite(distance) or distance <= 0:
                    distance = None
                key = intent.intent_id
                if key in weights:
                    raise ValueError("duplicate allocation leg identity")
                # Post-arbiter withholding only; retain original allocation identity.
                weights[key] = (allocation.weight_for(scenario_id) * share / total if scenario_id in selected else 0.0)
                request = None if distance is None else candidate.provisional_risk_cash * share / total / distance
                rows.append(ExposureAllocationInput(allocation_key=key, **{**owner, "side": Side(owner["side"])},
                    as_of=as_of, portfolio_version=portfolio.version, reservation_version=basis.reservation_version,
                    valuation_price=prices[symbol], risk_per_quantity_cash=distance, requested_increase_quantity=request))
                intent_bindings[intent.intent_id] = list(rows[-1].parent_key)
                source_inputs.setdefault(symbol, []).append((intent.intent_id, intent.payload_digest, intent.scenario_digest,
                    distance, candidate.provisional_risk_cash, share, weights[key]))
                covered.add(identity)
        for identity, owner in owners.items():
            if identity in covered:
                continue
            if owner["campaign_id"] is None:
                # Legacy (pre-ledger) parent: inventory only — its filled quantity already lives in the
                # portfolio positions the risk engine prices; it gets no campaign target row
                # (``ExposureAllocationInput`` requires a campaign id by contract).
                continue
            source = basis.demand_source_for(identity)
            state = basis.source_state_for(identity)
            disposition = None if state is None or state.release is None else state.disposition
            if disposition is ExposureReleaseDisposition.CONDITIONAL:
                disposition = ExposureReleaseDisposition.UNKNOWN  # no new selected column in this publication
            rows.append(ExposureAllocationInput(allocation_key=None, **{**owner, "side": Side(owner["side"])},
                as_of=as_of, portfolio_version=portfolio.version, reservation_version=basis.reservation_version,
                valuation_price=prices[owner["symbol"]], risk_per_quantity_cash=None, requested_increase_quantity=0.0,
                desired_exposure=None if source is None else source.demand,
                desired_release=None if state is None else state.release, release_disposition=disposition))
        if not rows:
            return
        # A projection/restriction of the original solve, never a new allocation.
        projected = replace(allocation, weights=MappingProxyType(weights), allocated_r=math.fsum(weights.values()))
        # One decode of each payload for the WHOLE digest map: this comprehension runs per symbol
        # and re-decoded all five payloads (``book_json`` is the largest) once per symbol.
        book_document = basis.document("book_json")
        desired_document = basis.document("desired_sources_json")
        identity_document = basis.document("campaign_identities_json")
        release_source_document = basis.document("release_sources_json")
        release_state_document = basis.document("release_states_json")
        sources = {symbol: hashlib.sha256(json.dumps({"book": book_document,
            "desired_sources": {parent: record for parent, record in desired_document.items()
                                if record["source"]["demand"]["symbol"] == symbol},
            "campaign_identities": [r for r in identity_document if r["symbol"] == symbol],
            "release_sources": release_source_document,
            "release_states": release_state_document,
            "price": prices[symbol], "candidates": source_inputs.get(symbol, [])}, sort_keys=True,
            separators=(",", ":"), allow_nan=False).encode()).hexdigest() for symbol in {r.symbol for r in rows}}
        targets = build_exposure_targets(projected, rows, as_of=as_of, portfolio_version=portfolio.version,
            reservation_version=basis.reservation_version, decision_revision=basis.decision_revision,
            equity_cash=portfolio.equity, risk_unit_cash=risk_unit_cash, source_state_digests=sources,
            policy_version=self._exposure_policy_version)
        self._exposure_targets_store.publish(targets, basis=basis, allocation_version=allocation.allocation_version,
            distribution_digest=allocation.distribution_digest, intent_bindings=intent_bindings,
            allocation_evidence={"risk_unit_cash": risk_unit_cash, "source_inputs": source_inputs,
                "original_weights_r": dict(allocation.weights), "projected_weights_r": weights,
                "portfolio_as_of": portfolio.as_of}, selected_releases=selected_releases)
        return targets

    def _resolve_market_view(
        self, now: datetime
    ) -> Tuple[Optional[MarketView], str]:
        """This tick's usable CONDITIONAL READINGS, or ``(None, reason)`` when there are none.

        S07: the returned view no longer decides membership — it supplies ``btc_bias`` and
        ``rs_rank`` to :func:`conditional_mu_adjustment`, which tilts a candidate's expected R
        inside the joint allocation. ``None`` therefore means "no tilt", not "no filtering".

        FAIL-OPEN BY DESIGN, and that direction is deliberate. Every other guard in this gate fails
        CLOSED because it protects against a risk-INCREASING publish on degraded truth. This one is
        the opposite kind of input: it can only move an already-priced candidate's expectation.
        Failing it closed would mean "the observation lane blinked, therefore trade nothing" — the
        supply-to-zero regression 대표님 ruled out ("핑계 금지"). So an absent / stale / inactive view
        drops the tilt, and the reason is logged and, on the scan side, recorded durably on every
        observation row. 06 remains the risk gate throughout.

        Staleness is measured on the view's own tick coordinate, so a dead scan lane cannot keep a
        frozen reading alive: past ``market_view_max_age`` the tilt simply stops applying.
        """
        if self._market_view_reader is None:
            return None, "unwired"
        try:
            view = self._market_view_reader()
        except Exception as exc:  # noqa: BLE001 — an observation read never blocks admission
            logger.warning(
                "opportunity gate: market view unreadable — no conditional tilt (%s: %s)",
                type(exc).__name__, exc,
            )
            return None, "read_failed"
        if view is None:
            return None, "not_published"
        if not isinstance(view, MarketView):
            logger.warning(
                "opportunity gate: market view reader returned %s — no conditional tilt",
                type(view).__name__,
            )
            return None, "wrong_type"
        if not view.inputs_active:
            return None, f"inactive:{','.join(view.reasons) or 'unknown'}"
        age = now - view.tick_as_of
        if age > self._market_view_max_age:
            return None, f"stale:{age.total_seconds():.0f}s"
        return view, "active"

    def _log_market_view(
        self, view: Optional[MarketView], reason: str
    ) -> None:
        """One INFO line per market-view STATE change (latched — the gate runs 9x per scan tick)."""
        state = (
            reason,
            None if view is None else view.revision,
            None if view is None else view.btc_bias,
            ()
            if view is None
            else tuple(sorted(view.rs_rank.items(), key=lambda item: (item[1], item[0]))),
        )
        if state == self._logged_market_view:
            return
        self._logged_market_view = state
        if view is None:
            logger.info(
                "opportunity gate: no conditional market-view tilt (%s) — candidates are "
                "allocated on their measured edge alone", reason,
            )
        else:
            logger.info(
                "opportunity gate: market view[%d] bias=%s ranks=%s",
                view.revision, view.btc_bias,
                dict(sorted(view.rs_rank.items(), key=lambda item: item[1])),
            )

    @staticmethod
    def _intent_side(intent) -> Optional[str]:
        """The intent's side as ``"long"`` / ``"short"``, or ``None`` when it cannot be read.

        Total on purpose. Both V-3 and V-4 are NARROWING rules, so a side this gate cannot read
        must release them (the candidate still faces the arbiter, 06, and every pre-existing
        guard) rather than defer an opportunity on a reflection failure. ``None`` here is also
        what keeps unit scopes that stub the intent with a minimal stand-in unaffected.
        """
        side = getattr(intent, "side", None)
        value = getattr(side, "value", side)
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in (SIDE_LONG, SIDE_SHORT):
                return normalized
        logger.debug(
            "opportunity gate: unreadable intent side %r — market view rules released", side
        )
        return None

    def _resolve_covariance(self, now: datetime) -> CovarianceWindows:
        """This tick's two Sigma_hat windows, or a DECLARED absence (§3-O②: never silent).

        Returns BOTH windows rather than a reconciled estimate: "which window is worse" is only
        answerable against the leg SIGNS of the book being solved, which this method does not know
        (S07 검수, Codex ⑤ — see ``joint_allocation.conservative_covariance``). :meth:`_allocate`
        rescales the pair into R units and reconciles it.

        An unwired / failing / mistyped estimator degrades to the independent problem and the
        absence carries its reason to the log, the report and the durable ledger. That direction is
        deliberate: the allocation NARROWS a candidate set, so a blind estimator must release the
        narrowing rather than starve the entry lane ("핑계 금지"). The FAIL-CLOSED half of S07 검수
        item 12 lives elsewhere: an absent covariance is handled CONSERVATIVELY by the solver
        (an unmeasured pair is maximally risk-adding), and an incumbent-book read that fails defers
        instead of pretending the book is empty.
        """
        if self._covariance_source is None:
            return absent_windows("unwired")
        try:
            windows = self._covariance_source(now)
        except Exception as exc:  # noqa: BLE001 — an evidence read never blocks admission
            logger.warning(
                "opportunity gate: covariance unreadable — allocating independently (%s: %s)",
                type(exc).__name__, exc,
            )
            return absent_windows("read_failed")
        if windows is None:
            return absent_windows("not_produced")
        if not isinstance(windows, CovarianceWindows):
            logger.warning(
                "opportunity gate: covariance source returned %s — allocating independently",
                type(windows).__name__,
            )
            return absent_windows("wrong_type")
        return windows

    def _incumbent_opportunities(
        self,
        portfolio: "PortfolioRiskSnapshot",
        outstanding,
        *,
        already_visible: frozenset = frozenset(),
    ) -> Optional[Tuple[AllocationOpportunity, ...]]:
        """The risk the book ALREADY carries, as fixed columns of the allocation vector.

        R4's constraint set ``A_t`` is explicit that the free allocation is solved GIVEN existing
        positions, unfilled orders and reserved capital — that is precisely what makes a candidate
        correlated with the current book worth less than the same candidate on an empty book. Three
        populations, the same three the heat budget and the retired directional reading counted:

          * open positions (mark-based ``risk_cash``; a position with no protective stop carries
            ``None`` and is skipped — that condition already makes ``project_heat`` unknown, which
            defers the whole batch upstream, so skipping it here cannot buy anything admission);
          * ACTIVE reservations (``_ACTIVE_RESERVATIONS``, mirroring ``risk/heat``);
          * outstanding READY intents, which are NOT yet positions or reservations and so are
            invisible to the portfolio truth — the same blind spot ``_deduct_outstanding_heat``
            covers for heat, covered here for correlation.

        UNREADABLE INPUT RETURNS ``None`` = FAIL-CLOSED (S07 검수, safety F9). The first cut swallowed
        the fault and allocated against an EMPTY book, which is the one direction that actually
        matters: an empty incumbent vector removes every correlation discount the live book should
        impose, so a fault in reading the book became a licence to stack five correlated legs — the
        2026-09-04 failure, re-entered through the error path. The caller defers the batch instead;
        the candidates re-compete next tick on a readable book.
        """
        unit_cash = portfolio.equity * self._exposure_unit_r_fraction
        if not math.isfinite(unit_cash) or unit_cash <= 0:
            return None
        incumbents: list = []
        try:
            for position in portfolio.positions:
                if position.risk_cash is None:
                    continue
                key = f"position:{position.symbol}:{position.side.value}"
                incumbents.append(
                    AllocationOpportunity(
                        key=key,
                        symbol=position.symbol,
                        side=position.side.value,
                        mu_r=0.0,
                        max_r=0.0,
                        setup_id=key,
                        fixed_r=max(0.0, float(position.risk_cash) / unit_cash),
                        # 이 열의 R 분모 = **그 포지션의 armed stop 거리**(마크 기준 분수) — 후보가
                        # 없는 심볼도 배분이 위험을 R 로 잴 수 있어야 한다(S07 검수 R2).
                        risk_unit_fraction=(
                            0.0
                            if position.stop_price is None
                            or not math.isfinite(float(position.mark_price))
                            or float(position.mark_price) <= 0.0
                            else abs(
                                float(position.mark_price) - float(position.stop_price)
                            )
                            / float(position.mark_price)
                        ),
                    )
                )
            for reservation in portfolio.reservations:
                if reservation.state not in _ACTIVE_RESERVATIONS:
                    continue
                key = f"reservation:{reservation.symbol}:{reservation.side.value}"
                incumbents.append(
                    AllocationOpportunity(
                        key=key,
                        symbol=reservation.symbol,
                        side=reservation.side.value,
                        mu_r=0.0,
                        max_r=0.0,
                        setup_id=key,
                        fixed_r=max(0.0, float(reservation.risk_cash) / unit_cash),
                        # 예약 행이 이미 싣고 있는 같은 자: 위험현금/명목가 = |진입−스톱|/진입.
                        risk_unit_fraction=(
                            0.0
                            if not math.isfinite(float(reservation.notional))
                            or float(reservation.notional) <= 0.0
                            else max(
                                0.0,
                                float(reservation.risk_cash)
                                / float(reservation.notional),
                            )
                        ),
                    )
                )
            for intent in outstanding:
                side_value = self._intent_side(intent)
                if side_value is None:
                    continue
                # Same rule as the heat deduction: an intent whose reservation exists is already
                # carried by the ``position:`` and ``reservation:`` columns above (astra A7b S1).
                if (getattr(intent, "intent_id", None) or "") in already_visible:
                    continue
                key = f"intent:{intent.symbol}:{side_value}"
                incumbents.append(
                    AllocationOpportunity(
                        key=key,
                        symbol=intent.symbol,
                        side=side_value,
                        mu_r=0.0,
                        max_r=0.0,
                        setup_id=key,
                        # Same upper-bound claim ``_deduct_outstanding_heat`` charges for heat
                        # (allocation share x the most 06 could approve), expressed in R. Only
                        # intents with NO active reservation reach this line at all.
                        fixed_r=max(
                            0.0,
                            float(intent.allocation_frac)
                            * self._limits.max_trade_risk_fraction
                            / self._exposure_unit_r_fraction,
                        ),
                        # 아직 포지션도 예약도 아니지만 도면은 있다 — 후보와 **같은 자**로 잰다.
                        risk_unit_fraction=_intent_risk_unit_fraction(intent),
                    )
                )
        except Exception as exc:  # noqa: BLE001 — see the docstring on why this fails CLOSED
            logger.warning(
                "opportunity gate: incumbent risk unreadable — the batch is deferred rather "
                "than allocated against an empty book (%s: %s)", type(exc).__name__, exc,
            )
            return None
        # Fold duplicates: two positions of one (symbol, side) are ONE incumbent column, and the
        # allocator refuses duplicate keys by contract.
        folded: dict = {}
        for item in incumbents:
            existing = folded.get(item.key)
            folded[item.key] = (
                item if existing is None
                else AllocationOpportunity(
                    key=item.key, symbol=item.symbol, side=item.side, mu_r=0.0, max_r=0.0,
                    setup_id=item.setup_id, fixed_r=existing.fixed_r + item.fixed_r,
                    # 두 행이 한 열로 접히면 **더 좁은** 스톱을 남긴다(같은 tape 에서 R 분산이
                    # 더 큰 쪽 = 보수적). 한쪽이 미지(0.0)면 아는 쪽을 쓴다.
                    risk_unit_fraction=min(
                        (
                            value
                            for value in (
                                existing.risk_unit_fraction,
                                item.risk_unit_fraction,
                            )
                            if value > 0.0
                        ),
                        default=0.0,
                    ),
                )
            )
        return tuple(folded[key] for key in sorted(folded))

    def _allocate(
        self,
        priced: Mapping[str, Tuple],
        *,
        incumbents: Sequence[AllocationOpportunity],
        windows: CovarianceWindows,
        portfolio: "PortfolioRiskSnapshot",
        heat_budget,
        market_view: Optional[MarketView],
        risk_unit_fractions: Optional[Mapping[str, float]] = None,
    ):
        """Solve this tick's joint allocation over candidates + incumbents (R4 §2-c).

        Returns an :class:`AllocationResult`, or a DEFER REASON string when the solve cannot be
        made on trustworthy evidence (S07 검수 item 12 — see the fail-closed note below).

        Units: everything is R = risk cash / (equity x ``exposure_unit_r_fraction``) — the same unit
        the retired directional budget counted in, so the capital ceiling and the incumbent book are
        directly comparable.

        ``mu`` = the candidate's measured net edge LCB after execution cost, which is the SAME
        number the arbiter ranks on (``scenario/arbiter._rank``) so 04's ordering and 06's
        allocation cannot read two different expectations of one candidate, plus the bias/RS
        conditional tilt. ``max_r`` = the candidate's own provisional claim, which already folds
        depth and capacity through ``build_risk_budgeted_candidate``. ``capital_r`` = the batch's
        remaining portfolio heat — the shared capital the candidates actually compete for.

        THE COVARIANCE IS PUT IN THE SAME COORDINATES AS ``mu`` FIRST (S07 검수, Codex ③). The
        observation lane measures FRACTIONAL PRICE returns over one cadence; ``mu`` is R per trade.
        ``to_unit_risk_scale`` divides each symbol out by its own risk unit — which at the trade's
        own horizon is its own dispersion, so the result is the correlation structure on the
        declared unit diagonal — and only then are the two windows compared on the book's own leg
        signs (``CovarianceWindows.reconcile``).

        FAIL-CLOSED (S07 검수 item 12 / safety F9). Two FAULTS used to release the narrowing and
        admit the batch on the pre-existing gates alone. Each is now a DEFER with its own code,
        because each leaves the book's STATE unknown on a RISK-INCREASING publish:

          * ``allocation:book_unreadable`` — the incumbent book could not be read (see
            :meth:`_incumbent_opportunities`).
          * ``allocation:solver_failed`` — the solve raised.
        """
        unit_cash = portfolio.equity * self._exposure_unit_r_fraction
        if not math.isfinite(unit_cash) or unit_cash <= 0:
            return DEFER_ALLOCATION_UNIT
        try:
            opportunities = list(incumbents)
            for scenario_id, (candidate, side_value, symbol, _strategy, _items) in priced.items():
                cost_tail_r = (
                    candidate.feasibility.conservative_cost_tail_r
                    if candidate.risk_per_unit_quote is None
                    else candidate.feasibility.cost_tail_r_for(candidate.risk_per_unit_quote)
                )
                mu_r = float(candidate.edge.net_lcb_after_execution_cost(cost_tail_r))
                opportunities.append(
                    AllocationOpportunity(
                        key=scenario_id,
                        symbol=symbol,
                        side=side_value or SIDE_LONG,
                        mu_r=mu_r,
                        max_r=max(0.0, candidate.provisional_risk_cash / unit_cash),
                        # R4 §2-c item 4: the setup identity, so two geometries / two legs of ONE
                        # thesis can never claim independent capacity. ``thesis_key`` is already the
                        # canonical setup id this gate competes on (``symbol:strategy:side``).
                        setup_id=candidate.thesis_key,
                        # An UNGRADUATED cell has no measured edge, so its LCB is negative because
                        # nothing was measured — not because a loss was observed. Marking it keeps
                        # the allocator from reading "unknown" as "loses" and deleting every
                        # unmeasured setup (R4 §15.4; the arbiter likewise exempts ungraduated
                        # candidates from ``economically_selectable``). Its size is then R4 §2-d's
                        # EVSI exploration budget, solved AFTER the measured columns.
                        explore=not candidate.edge.graduated,
                        # S07 검수 R2 (Codex S1): 이 후보의 R 분모(가격분수). 공분산을 R 좌표로
                        # 옮기는 자이며, 06 이 수량을 나누는 자와 **같은 함수**에서 나온다.
                        risk_unit_fraction=(risk_unit_fractions[scenario_id] if risk_unit_fractions is not None
                                            and scenario_id in risk_unit_fractions
                                            else _intent_risk_unit_fraction(_items[0].intent)),
                    )
                )
            # THE R DENOMINATOR PER SYMBOL (S07 검수 R2, Codex S1): the covariance arrives in PRICE
            # coordinates and each column carries the stop distance that converts it. Two columns of
            # one symbol keep the SMALLER denominator — a tighter stop is more R of variance per
            # unit of tape, which is the conservative reading. A symbol no column can price is
            # simply absent from the map and gets dropped from the estimate, so the solver charges
            # it at the declared unit instead of at an invented denominator.
            risk_units: dict = {}
            for item in opportunities:
                if item.risk_unit_fraction <= 0.0:
                    continue
                previous = risk_units.get(item.symbol)
                risk_units[item.symbol] = (
                    item.risk_unit_fraction
                    if previous is None
                    else min(previous, item.risk_unit_fraction)
                )
            covariance = windows.in_unit_risk_scale(risk_units).reconcile(
                {item.symbol: item.sign for item in opportunities}
            )
            capital_r = max(0.0, float(heat_budget.portfolio_remaining_cash) / unit_cash)
            # The POLICY owns what to do with the cross-symbol readings — the live one tilts ``mu``
            # by them, the replay baseline treats them as a membership table. Handing over the
            # readings rather than a pre-applied tilt is what makes the A/B a clean substitution.
            conditional = (
                ConditionalInputs()
                if market_view is None
                else ConditionalInputs(
                    anchor_symbol=market_view.anchor_symbol,
                    btc_bias=market_view.btc_bias,
                    rs_rank=market_view.rs_rank,
                    active=True,
                )
            )
            return self._allocation_policy.allocate(
                opportunities,
                covariance,
                capital_r=capital_r,
                # R counts trades, the objective counts WEALTH — one R is this fraction of equity
                # (``joint_allocation.solve_allocation``). Same number the capital ceiling and the
                # incumbent book above are expressed in, so nothing here reads two units.
                wealth_unit_r=self._exposure_unit_r_fraction,
                conditional=conditional,
            )
        except Exception as exc:  # noqa: BLE001 — fail-CLOSED (see the docstring)
            logger.warning(
                "opportunity gate: joint allocation failed — the batch is deferred "
                "(%s: %s)", type(exc).__name__, exc,
            )
            return DEFER_ALLOCATION_SOLVER

    def _occupies_symbol(self, intent: "EntryIntent", now: datetime) -> bool:
        """Does this outstanding READY intent still hold its symbol against rival candidates?

        The predicate is the entry lane's OWN region test (``entry.execution_policy.
        entry_region_verdict``) — one definition, three enforcement points (entry pre-claim,
        fill-time band fence, this occupancy read). A second copy here would let the gate
        release a symbol the entry tick is still about to fill.

        The gate reads the region on the MID only (no latency projection): the entry lane
        projects the crossing price to make its own gate strictly the more conservative of the
        two, and reusing that projection here would RELEASE symbols the entry lane would still
        admit. Mid-only is the permissive side of the same boundary, which for an occupancy
        read is the fail-safe direction.

        Fail-CLOSED on anything unreadable (missing coordinates, book fault, degenerate risk
        unit): unknown means still occupied, exactly as before this method existed.
        """
        try:
            quote = self._book_source.book_ticker(intent.symbol)
            mid_price = (float(quote.bid_price) + float(quote.ask_price)) / 2.0
            stop_price = float(intent.invalidation.boundary)
            limits = (
                self._limits
                if self._limits_resolver is None
                else self._limits_resolver(now, symbol=intent.symbol)
            )
            # 진입 레인과 **같은 자**로 영역을 잰다(S03 단일 R 분모: |사이징 좌표 − 무장 스톱|) —
            # 사본이 갈라지면 이 게이트가 진입 tick 이 아직 채우려는 심볼을 풀어준다. 이 게이트는
            # 승인 시점 호가를 쥐고 있지 않으므로 밴드 손실측 끝(E-1 좌표)까지만 반영한다 — 진입
            # tick 은 거기서 호가를 더 얹으므로 이 판정이 **더 좁고**, 좁은 쪽은 심볼을 계속
            # 점유하는 보수적 방향이다.
            risk_per_unit = sizing_risk_per_unit(
                side=intent.side,
                entry_reference=float(intent.entry_band.reference),
                band_low=float(intent.entry_band.low),
                band_high=float(intent.entry_band.high),
                armed_stop=stop_price,
            )
            if not math.isfinite(mid_price) or not math.isfinite(risk_per_unit):
                return True
            if risk_per_unit <= 0:
                return True
            return entry_region_verdict(
                side=intent.side,
                entry_band=intent.entry_band,
                stop_price=stop_price,
                risk_per_unit=risk_per_unit,
                region_span_mult=self._geometry_policy.reclaim_region_span_mult,
                confirmed_beyond_band=intent.trigger_evidence.confirmed_beyond_band,
                mid_price=mid_price,
            ).acceptable
        except Exception as exc:  # noqa: BLE001 — unreadable occupancy: keep the symbol held
            logger.debug(
                "opportunity gate: occupancy unreadable for %s — holding the symbol (%s: %s)",
                getattr(intent, "symbol", "?"), type(exc).__name__, exc,
            )
            return True

    @staticmethod
    def _intents_with_active_reservations(
        portfolio: "PortfolioRiskSnapshot",
    ) -> frozenset:
        """Intent ids that are ALREADY VISIBLE to portfolio truth (astra A7 / A7b S1).

        THE DOUBLE COUNT THIS REMOVES. ``read_ready_intents`` selects on ``state = READY``, and an
        intent stays READY while its maker order is working or partially filled — by which time
        ``prepare`` has already turned its claim into a durable reservation. From that moment the
        intent is not an invisible claim at all: whatever FILLED is open risk on the position and
        whatever REMAINS is the reservation, and ``project_heat`` plus the ``position:`` /
        ``reservation:`` incumbent columns already carry both.

        MEMBERSHIP, NOT SUBTRACTION — the correction U3b got wrong. Subtracting the reservation
        from the claim still charged the FILLED part a second time, because a PARTIALLY_CONSUMED
        reservation's ``risk_cash`` is only the REMAINDER. The reviewer's case: equity 10,000,
        BTC open risk 100 (the filled part), the same intent reservation 100 (the remainder),
        provisional claim 200, cluster cap 400. Correct = charge nothing; pre-U3 charged 200
        (200/0); U3b charged ``200 - 100`` = 100 (300/100); required 400/200.

        An intent cannot acquire a SECOND reservation — ``_client_order_id(intent)`` is the
        idempotency key and the taker fallback deliberately reserves 0 — so "has a reservation"
        means its whole future risk is already bounded by rows portfolio truth can see. That is
        an exact statement, not merely a conservative one.

        ``RiskReservation.intent_id`` is the existing identity linking the two populations; no new
        key is invented. Present-tense only: a released/consumed reservation is not active, so its
        intent (if somehow still READY) is charged in full again, which is the conservative side.
        """
        return frozenset(
            key
            for reservation in portfolio.reservations
            if reservation.state in _ACTIVE_RESERVATIONS
            for key in (getattr(reservation, "intent_id", None),)
            if key
        )

    def _ready_claim(
        self,
        portfolio: "PortfolioRiskSnapshot",
        outstanding,
        now: datetime,
        *,
        heat_budget,
    ):
        """The ONE place an outstanding READY intent's UNRESERVED claim is charged (U3).

        Returns ``(heat budget after the claim, incumbent columns)``. Both allocation lanes —
        the entry batch (:meth:`admit`) and the management/ADD batch
        (:meth:`_allocate_management_intents`) — go through exactly this function, because the
        two used to disagree about what a READY intent claims:

        ================  =========================  =========================
        input             entry lane (pre-U3)        management lane (pre-U3)
        ================  =========================  =========================
        incumbent column  charged (correlation)      charged (correlation)
        heat budget       charged (upper bound)      **NOT charged**
        arbiter budget    the charged budget         **the uncharged budget**
        ================  =========================  =========================

        A READY intent is neither a position nor a reservation, so the portfolio truth cannot
        see it at all. Charging it on one lane and not the other means a live 100 of remaining
        heat with an unreserved READY claim of 80 was correctly read as 20 by an entry
        candidate and as 100 by a management ADD in the SAME tick — the ADD could be allocated
        (and its arbiter could admit it) against budget the in-flight entry is about to use
        (A1 finding 10, 2026-09-13). Nothing about the CLAIM changed here: the deduction is
        still the same conservative upper bound (``allocation_frac x equity x
        max_trade_risk_fraction``, so 06 can only approve less); it is now simply impossible for
        one lane to skip it.

        THE TWO COLUMNS DO NOT READ ONE LIMIT SET, and that is pre-existing (quant REFUTE F-5,
        2026-09-13): the heat deduction resolves per-symbol HAZARD-SCALED limits
        (``_limits_resolver``, see ``_deduct_outstanding_heat``) while the incumbent R column
        uses the static ``self._limits``, so inside a hazard window the same intent is charged
        slightly differently on the two axes. Both directions only ever shrink what a candidate
        may take, and unifying them would move live sizing — so it stays a RECORDED divergence
        here rather than an unstated claim of identity.

        HARD SAFETY LINES ARE UNTOUCHED. This only ever SHRINKS a budget, so no cap is relaxed:
        the reservation cap re-application stays the pre-S07 unscoped MIN, the risk engine's
        min-combine is unchanged, and the arbiter's heat stays standalone (S07 decisions).
        """
        visible = self._intents_with_active_reservations(portfolio)
        return (
            self._deduct_outstanding_heat(
                heat_budget, outstanding, portfolio, now, already_visible=visible
            ),
            self._incumbent_opportunities(portfolio, outstanding, already_visible=visible),
        )

    def _deduct_outstanding_heat(
        self,
        heat_budget,
        outstanding,
        portfolio: "PortfolioRiskSnapshot",
        now: datetime,
        *,
        already_visible: frozenset = frozenset(),
    ):
        """Charge outstanding READY intents against the batch's heat budget (grok S2).

        Upper-bound claim per intent = ``allocation_frac x equity x max_trade_risk_fraction``
        under the SAME hazard-scaled limits candidates price with. Conservative by design:
        06 can only approve less, so a deduction error defers (never over-admits)."""
        if not outstanding or heat_budget.unknown_reason is not None:
            return heat_budget
        clusters = dict(portfolio.correlation_clusters)
        portfolio_deduction = 0.0
        cluster_deduction: dict[str, float] = {}
        for intent in outstanding:
            # ALREADY VISIBLE = NOT AN INVISIBLE CLAIM (astra A7b S1). Once this intent holds an
            # active reservation its filled part is open risk on the position and its remainder
            # is the reservation — ``project_heat`` subtracted both, so any charge here is a
            # SECOND bill for the same risk. See ``_intents_with_active_reservations``.
            if (getattr(intent, "intent_id", None) or "") in already_visible:
                continue
            limits = (
                self._limits
                if self._limits_resolver is None
                else self._limits_resolver(now, symbol=intent.symbol)
            )
            claim = (
                float(intent.allocation_frac)
                * portfolio.equity
                * limits.max_trade_risk_fraction
            )
            if claim <= 0.0:
                continue
            portfolio_deduction += claim
            cluster = clusters.get(intent.symbol)
            if cluster is not None:
                cluster_deduction[cluster] = cluster_deduction.get(cluster, 0.0) + claim
        from auto_trade.risk.heat import HeatBudget

        return HeatBudget(
            portfolio_remaining_cash=max(
                0.0, heat_budget.portfolio_remaining_cash - portfolio_deduction
            ),
            cluster_remaining_cash={
                cluster: max(0.0, remaining - cluster_deduction.get(cluster, 0.0))
                for cluster, remaining in heat_budget.cluster_remaining_cash.items()
            },
            unknown_reason=None,
        )

    def _build_candidate(
        self,
        intent: "EntryIntent",
        portfolio: "PortfolioRiskSnapshot",
        now: datetime,
        *,
        allocation_frac: Optional[float] = None,
    ):
        """Assemble one candidate; returns ``(candidate, as_of)`` where ``as_of`` is the
        PIT-honest evidence clock (``max(now, depth receive time)`` — codex S0).

        ``allocation_frac`` overrides the firing leg's own share when the scenario has
        SEVERAL pending legs this tick (their summed claim — grok S2); ``None`` = the
        intent's own share."""
        # Identical guard + producer parameterization to entry_execution._prepare_and_claim
        # (the SSOT for feasibility assembly) — a drift between the two lanes would let the
        # arbiter rank on economics the entry tick then re-prices differently. S03: 그 SSOT 는
        # 이제 스톱 후보 거리(구조 무효화 ∨ 왕복 수수료 하한)이며, arbiter 가 랭킹에 쓰는
        # ``net_lcb_after_execution_cost`` 도 그 분모의 tail 을 읽는다 — 04 는 논지 R 단위로
        # 랭킹하고 06 은 무장 R 단위로 판정하던 이원화의 봉합.
        # The SAME hazard-scaled limits the entry tick sizes with (codex S2): a static-limits
        # claim would over-charge heat by up to 2x in a hazard window and starve candidates
        # 06 would in fact allow.
        limits = (
            self._limits
            if self._limits_resolver is None
            else self._limits_resolver(now, symbol=intent.symbol)
        )
        risk_per_unit = planning_stop_distance(
            entry_reference=intent.entry_band.reference,
            invalidation_price=intent.invalidation.boundary,
        )
        if not math.isfinite(risk_per_unit) or risk_per_unit <= 0:
            raise ValueError("intent risk_per_unit must be finite and positive")
        quote = self._book_source.book_ticker(intent.symbol)
        depth = self._book_source.depth(intent.symbol, self._depth_limit)
        # PIT-honest stamp (codex S0): the depth GET can complete AFTER ``now`` — its
        # receive clock, not the tick clock, is when this evidence existed. The decision
        # clock (admit()) is then >= every candidate's as_of, so nothing is laundered.
        as_of = max(now, getattr(depth, "received_at", now))
        assumed = portfolio.equity * limits.max_symbol_notional_fraction
        feasibility = build_execution_feasibility(
            scenario_id=intent.scenario_id,
            side=intent.side,
            best_bid=quote.bid_price,
            best_ask=quote.ask_price,
            book=depth,
            risk_per_unit=risk_per_unit,
            assumed_notional=assumed,
            as_of=as_of,
            expires_at=as_of + self._feasibility_ttl,
            provenance=("public-depth-live",),
        )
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
        # Unregistered symbol → a cluster key that is NOT in the heat budget's registered
        # map → the arbiter defers it (cluster_remaining None) — fail-closed without a
        # second registry read.
        cluster = dict(portfolio.correlation_clusters).get(
            intent.symbol, f"unregistered:{intent.symbol}"
        )
        # capacity_claim_fraction is structurally 1.0 here (capacity_notional is already
        # min(assumed, participation-capped visible book)), which reduces the pool axis to
        # "one winner per symbol per tick" — DELIBERATE and documented (codex S2 노트):
        # post-dedup, a second same-symbol candidate would meet the 06 duplicate/position
        # gate anyway; claiming the whole per-symbol pool mirrors that downstream reality
        # instead of inventing an unmeasured partial-claim formula.
        capacity = feasibility.capacity_notional
        claim_fraction = (
            1.0 if capacity <= 0 or not math.isfinite(capacity)
            else min(1.0, assumed / capacity)
        )
        candidate = build_risk_budgeted_candidate(
            scenario_id=intent.scenario_id,
            symbol=intent.symbol,
            side=intent.side,
            # Canonical setup identity — NOT the geometry-bound thesis_id (module note).
            thesis_key=f"{intent.symbol}:{intent.strategy_id}:{intent.side.value}",
            correlation_cluster=cluster,
            liquidity_pool=intent.symbol,  # one public book per symbol = one pool
            capacity_claim_fraction=claim_fraction,
            edge=edge,
            feasibility=feasibility,
            equity=portfolio.equity,
            limits=limits,
            # The pending legs' allocation share (codex S1 + grok S2): 06 sizes each leg
            # at allocation_frac x style risk — a full-risk claim here would defer
            # candidates 06 would approve (LEG2 doubly so: LEG1's risk is already in
            # portfolio heat), while an items[0]-only claim would under-charge a same-tick
            # multi-leg fire.
            allocation_frac=(
                intent.allocation_frac if allocation_frac is None else allocation_frac
            ),
            # S03: arbiter 가 비용을 06 과 **같은 자**로 환산해 랭킹하도록 그 자를 실어 보낸다
            # (승인 시점 호가는 여기서 알 수 없으므로 밴드 손실측 끝 기준 — 06 이 호가로 더
            # 불리해지면 R 이 커져 비용 배수는 내려가므로, 이 값은 보수적인 쪽이다).
            risk_per_unit_quote=sizing_risk_per_unit(
                side=intent.side,
                entry_reference=intent.entry_band.reference,
                band_low=intent.entry_band.low,
                band_high=intent.entry_band.high,
                armed_stop=intent.invalidation.boundary,
            ),
        )
        return candidate, as_of


__all__ = [
    "AdmissionReport",
    "ManagementExposureAllocation",
    "ManagementAllocationRequest",
    "ManagementExposureBatch",
    "AdmitAllGate",
    "ArbiterOpportunityGate",
    "DEFAULT_MARKET_VIEW_MAX_AGE",
    "DEFER_ARBITER",
    "DEFER_ASSEMBLY_ERROR",
    "DEFER_GATE_ERROR",
    "DEFER_ALLOCATION_BOOK",
    "DEFER_ALLOCATION_CAPITAL",
    "DEFER_ALLOCATION_NO_HEADROOM",
    "DEFER_ALLOCATION_SOLVER",
    "DEFER_ALLOCATION_UNIT",
    "DEFER_ALLOCATION_ZERO_WEIGHT",
    "DEFER_OUTBOX_CONFLICT",
    "DEFER_STRATEGY_NOT_ENTERING",
    "PendingEntryIntent",
]
