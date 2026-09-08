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
from dataclasses import dataclass
from datetime import datetime, timedelta
from types import MappingProxyType
from typing import TYPE_CHECKING, Mapping, Optional, Sequence, Tuple

from auto_trade.app.types import DEFAULT_SCAN_INTERVAL_SECONDS
from auto_trade.entry.execution_policy import entry_region_verdict
from auto_trade.observe.market_view import (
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
)
from auto_trade.risk.heat import project_heat
from auto_trade.risk.models import ReservationState
from auto_trade.scenario.arbiter import OpportunityArbiter
from auto_trade.risk.economic_geometry import (
    DEFAULT_ENTRY_GEOMETRY_POLICY,
    EntryGeometryPolicy,
    planning_stop_distance,
    sizing_coordinate,
    sizing_risk_per_unit,
)
from auto_trade.scenario.feasibility_builder import build_execution_feasibility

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
        if not pending:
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
            heat_budget = self._deduct_outstanding_heat(
                heat_budget, outstanding, portfolio, now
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
        incumbents = self._incumbent_opportunities(portfolio, outstanding)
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
        self, portfolio: "PortfolioRiskSnapshot", outstanding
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
                        # (allocation share x the most 06 could approve), expressed in R.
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
                        risk_unit_fraction=_intent_risk_unit_fraction(_items[0].intent),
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

    def _deduct_outstanding_heat(
        self,
        heat_budget,
        outstanding,
        portfolio: "PortfolioRiskSnapshot",
        now: datetime,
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
