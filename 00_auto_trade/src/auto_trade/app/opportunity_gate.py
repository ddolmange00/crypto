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
from typing import TYPE_CHECKING, Mapping, Optional, Sequence, Tuple

from auto_trade.app.types import DEFAULT_SCAN_INTERVAL_SECONDS
from auto_trade.entry.execution_policy import entry_region_verdict
from auto_trade.observe.market_view import (
    DEFAULT_MAX_GROSS_R,
    DEFAULT_MAX_SIDE_R,
    SHARED_MARKET_VIEW_HOLDER,
    SIDE_LONG,
    SIDE_SHORT,
    MarketView,
    SideExposure,
    exposure_budget_breach,
    side_exposure,
)
from auto_trade.risk.edge_policy import build_risk_budgeted_candidate
from auto_trade.risk.heat import project_heat
from auto_trade.risk.models import ReservationState
from auto_trade.scenario.arbiter import OpportunityArbiter
from auto_trade.risk.economic_geometry import (
    DEFAULT_ENTRY_GEOMETRY_POLICY,
    EntryGeometryPolicy,
    planning_stop_distance,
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
#: V-3: the ``(symbol, side)`` is outside this tick's cross-symbol universe (``observe/market_view``).
#: A MEMBERSHIP verdict, never a score — the candidate is not ranked down, it is simply not one of
#: the three symbols the book is trading this tick, and it re-competes the moment the view changes.
DEFER_MARKET_VIEW_NOT_SELECTED = "market_view:not_selected"
#: V-4: admitting this candidate would push the directional R budget past its ceiling.
DEFER_MARKET_VIEW_EXPOSURE = "market_view:exposure_budget"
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
        max_side_r: float = DEFAULT_MAX_SIDE_R,
        max_gross_r: float = DEFAULT_MAX_GROSS_R,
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
        # V-3/V-4 (2026-09-05 대표님 채택 설계). The cross-symbol universe rule: BTC 고정 + 롱/숏
        # 각각 상대강도 1위/최하위 = 세 심볼, plus the per-direction R budget (롱 ≤ 2R, 숏 ≤ 2R,
        # gross ≤ 3R; R = one unit trade's risk fraction, see ``exposure_unit_r_fraction``). Both
        # are PRE-SELECTION membership rules applied before arbitration; neither scales a size (06
        # keeps sole ownership of that) and neither can approve anything 06 would not.
        # ``market_view_reader=None`` disables the rule outright.
        #
        # THE UNIT (safety + quant REFUTE S1, 2026-09-05). ``exposure_unit_r_fraction`` is what one
        # R means as a fraction of equity. ``None`` derives it from ``limits.style_base_r`` (the
        # largest base — so "2R" is never tighter than two full-size trades of any style); a
        # caller whose limits carry no ``style_base_r`` must pass it explicitly. Dividing risk cash
        # by bare equity (the first cut) can never exceed the 6% heat cap, so the 2.0 ceiling was
        # unreachable and the approved guard was inert.
        #
        # The default reader is the process-wide holder the scan lane publishes to
        # (``observe/market_view.SHARED_MARKET_VIEW_HOLDER``) — see that module's note on why the
        # seam is a module default rather than a bootstrap injection today.
        if market_view_reader is not None and not callable(market_view_reader):
            raise ValueError("market_view_reader must be callable or None")
        if market_view_max_age <= timedelta(0):
            raise ValueError("market_view_max_age must be positive")
        for name, value in (("max_side_r", max_side_r), ("max_gross_r", max_gross_r)):
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")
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
        self._max_side_r = float(max_side_r)
        self._max_gross_r = float(max_gross_r)
        self._demoted_strategy_ids = demoted_strategy_ids or frozenset()
        # E-5 로그 래치 — 마지막으로 기록한 outbox 점유 상태(심볼·점유 intent·밀린 시나리오).
        # 관측 전용이라 판정에 닿지 않고, 프로세스 로컬이라 재기동 시 한 줄 더 나올 뿐이다.
        self._logged_outbox_conflicts: frozenset = frozenset()
        # Same latch discipline for the market-view state: the universe changes on the ~45s scan
        # cadence while this gate runs every 5s, so an unlatched line would repeat one fact ~9x.
        self._logged_market_view: Optional[Tuple] = None
        # V-3 membership rejections use the E-5 latch too (2026-09-06 실사고): the only armed leg in
        # the book was ``market_view:not_selected`` on every 5s tick for 3.5h and — because that
        # branch ``continue``s before assembly and the summary line sits behind ``if not
        # candidates`` — produced ZERO log lines. State = the set of held (symbol, side, weapon,
        # scenario); one line when it changes, silence while it holds.
        self._logged_not_selected: frozenset = frozenset()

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

        # V-3/V-4 inputs, resolved ONCE for the whole batch so every candidate of this tick is
        # judged against one universe and one exposure reading (a per-candidate re-read could admit
        # two candidates against the same remaining budget).
        market_view, market_view_reason = self._resolve_market_view(now)
        self._log_market_view(market_view, market_view_reason)
        base_exposure = self._base_side_exposure(portfolio)

        deferred: dict[Tuple[str, str], str] = {}
        candidates = []
        evidence_now = now
        outbox_conflicts: list[Tuple[str, str, str]] = []
        not_selected: list[Tuple[str, str, str, str]] = []  # (symbol, side, weapon, scenario)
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
            # V-3 universe membership. Checked BEFORE assembly: a symbol that is not in this tick's
            # book should not be costing the gate two live public GETs to price.
            if (
                market_view is not None
                and side_value is not None
                and not self._selected(market_view, symbol, side_value)
            ):
                for item in items:
                    deferred[item.key] = DEFER_MARKET_VIEW_NOT_SELECTED
                not_selected.append(
                    (symbol, side_value, str(items[0].intent.strategy_id), scenario_id)
                )
                continue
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
                # V-4 directional budget, charged against the CURRENT book (open positions + active
                # reservations) with this candidate's own provisional R added to its side. Measured
                # against the live portfolio rather than an in-batch running total on purpose: the
                # arbiter's heat lattice already serializes the batch, and double-charging here
                # would defer candidates 06 would approve.
                if base_exposure is not None and side_value is not None:
                    breach = exposure_budget_breach(
                        base_exposure,
                        side_value,
                        # Same unit as ``base_exposure``: R = risk cash / (equity x unit fraction).
                        candidate.provisional_risk_cash
                        / (portfolio.equity * self._exposure_unit_r_fraction),
                        max_side_r=self._max_side_r,
                        max_gross_r=self._max_gross_r,
                    )
                    if breach is not None:
                        for item in items:
                            deferred[item.key] = DEFER_MARKET_VIEW_EXPOSURE
                        logger.info(
                            "opportunity gate: %s %s deferred — directional budget %s "
                            "(book long=%.3fR short=%.3fR)",
                            scenario_id, side_value, breach,
                            base_exposure.long_r, base_exposure.short_r,
                        )
                        continue
                candidates.append(candidate)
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
        # V-3 membership rejections — same latch discipline as the outbox line above (2026-09-06
        # 실사고: the book's ONLY armed leg was held here every 5s tick for 3.5h with zero trace).
        selection_state = frozenset(not_selected)
        if selection_state != self._logged_not_selected:
            self._logged_not_selected = selection_state
            if not_selected and market_view is not None:
                logger.info(
                    "opportunity gate: %d scenario(s) deferred — outside market view[%d] "
                    "universe (long=%s short=%s): %s",
                    len(not_selected),
                    market_view.revision,
                    list(market_view.long_symbols),
                    list(market_view.short_symbols),
                    "; ".join(
                        f"{symbol}/{side} {strategy_id} {scenario_id}"
                        for symbol, side, strategy_id, scenario_id in sorted(not_selected)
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
                candidates, now=evidence_now, heat_budget=heat_budget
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
        return AdmissionReport(admitted=admitted, deferred=deferred)

    def _resolve_market_view(
        self, now: datetime
    ) -> Tuple[Optional[MarketView], str]:
        """This tick's usable universe rule, or ``(None, reason)`` when there is none.

        FAIL-OPEN BY DESIGN, and that direction is deliberate. Every other guard in this gate fails
        CLOSED because it protects against a risk-INCREASING publish on degraded truth. This one is
        the opposite kind of rule: it NARROWS an already-approved opportunity set to the three
        symbols worth trading. Failing it closed would mean "the observation lane blinked, therefore
        trade nothing" — the supply-to-zero regression 대표님 ruled out ("핑계 금지"), and a strictly
        worse outcome than the pre-slice behaviour (which selected nothing and still traded). So an
        absent / stale / inactive view releases the rule and the reason is logged and, on the scan
        side, recorded durably on every observation row. 06 remains the risk gate throughout.

        Staleness is measured on the view's own tick coordinate, so a dead scan lane cannot keep a
        frozen universe alive: past ``market_view_max_age`` the rule simply stops applying.
        """
        if self._market_view_reader is None:
            return None, "unwired"
        try:
            view = self._market_view_reader()
        except Exception as exc:  # noqa: BLE001 — an observation read never blocks admission
            logger.warning(
                "opportunity gate: market view unreadable — selection not applied (%s: %s)",
                type(exc).__name__, exc,
            )
            return None, "read_failed"
        if view is None:
            return None, "not_published"
        if not isinstance(view, MarketView):
            logger.warning(
                "opportunity gate: market view reader returned %s — selection not applied",
                type(view).__name__,
            )
            return None, "wrong_type"
        if not view.selection_active:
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
            () if view is None else view.long_symbols,
            () if view is None else view.short_symbols,
        )
        if state == self._logged_market_view:
            return
        self._logged_market_view = state
        if view is None:
            logger.info(
                "opportunity gate: market view selection NOT applied (%s) — every "
                "(symbol, side) stays admissible", reason,
            )
        else:
            logger.info(
                "opportunity gate: market view[%d] bias=%s long=%s short=%s",
                view.revision, view.btc_bias,
                list(view.long_symbols), list(view.short_symbols),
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

    @staticmethod
    def _selected(view: MarketView, symbol: str, side: str) -> bool:
        """Membership verdict, total: an unreadable side releases the rule for that candidate."""
        try:
            return view.allows(symbol, side)
        except Exception as exc:  # noqa: BLE001 — a rule fault never blocks admission
            logger.warning(
                "opportunity gate: market view could not judge %s/%s — admitting (%s: %s)",
                symbol, side, type(exc).__name__, exc,
            )
            return True

    def _base_side_exposure(
        self, portfolio: "PortfolioRiskSnapshot"
    ) -> Optional[SideExposure]:
        """Per-direction R already committed by the live book, or ``None`` when unreadable.

        Claims = open positions' MARK-based ``risk_cash`` plus ACTIVE reservations' ``risk_cash``,
        the same two populations ``risk/heat.project_heat`` sums (one definition of "live claim").
        A position with no protective stop carries ``risk_cash is None`` and is skipped here — that
        exact condition already makes ``project_heat`` return an unknown budget, which defers the
        whole batch upstream, so skipping it cannot buy anything admission.
        """
        try:
            claims = [
                (position.side.value, position.risk_cash)
                for position in portfolio.positions
                if position.risk_cash is not None
            ]
            claims.extend(
                (reservation.side.value, reservation.risk_cash)
                for reservation in portfolio.reservations
                if reservation.state in _ACTIVE_RESERVATIONS
            )
            return side_exposure(
                claims,
                portfolio.equity,
                unit_risk_fraction=self._exposure_unit_r_fraction,
            )
        except Exception as exc:  # noqa: BLE001 — see _resolve_market_view on fail-open
            logger.warning(
                "opportunity gate: directional exposure unreadable — budget not applied "
                "(%s: %s)", type(exc).__name__, exc,
            )
            return None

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
    "DEFER_MARKET_VIEW_EXPOSURE",
    "DEFER_MARKET_VIEW_NOT_SELECTED",
    "DEFER_OUTBOX_CONFLICT",
    "DEFER_STRATEGY_NOT_ENTERING",
    "PendingEntryIntent",
]
