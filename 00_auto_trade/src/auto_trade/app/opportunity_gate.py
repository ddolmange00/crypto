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

from auto_trade.risk.edge_policy import build_risk_budgeted_candidate
from auto_trade.risk.heat import project_heat
from auto_trade.scenario.arbiter import OpportunityArbiter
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
        # hazard-scaled limits(codex S2): entry tick 은 이벤트·뉴스·변동성 hazard 로 축소된
        # limits 로 사이징한다 — 게이트가 정적 limits 로 청구하면 hazard 구간에서 실제의
        # 최대 2배 heat 를 청구해 정상 후보를 굶긴다. None = 정적 limits(단위 스코프).
        self._limits_resolver = limits_resolver
        self._arbiter = arbiter or OpportunityArbiter()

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
        try:
            outstanding_symbols = {
                intent.symbol for intent in self._ready_intent_reader()
            }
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

        deferred: dict[Tuple[str, str], str] = {}
        candidates = []
        evidence_now = now
        for scenario_id, items in by_scenario.items():
            if items[0].intent.symbol in outstanding_symbols:
                for item in items:
                    deferred[item.key] = DEFER_OUTBOX_CONFLICT
                continue
            try:
                candidate, candidate_as_of = self._build_candidate(
                    items[0].intent, portfolio, now
                )
                candidates.append(candidate)
                if candidate_as_of > evidence_now:
                    evidence_now = candidate_as_of
            except Exception as exc:  # noqa: BLE001 — per-candidate isolation, fail-closed
                logger.warning(
                    "opportunity gate: candidate assembly failed for %s — deferred "
                    "(%s: %s)", scenario_id, type(exc).__name__, exc,
                )
                for item in items:
                    deferred[item.key] = DEFER_ASSEMBLY_ERROR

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

    def _build_candidate(
        self, intent: "EntryIntent", portfolio: "PortfolioRiskSnapshot", now: datetime
    ):
        """Assemble one candidate; returns ``(candidate, as_of)`` where ``as_of`` is the
        PIT-honest evidence clock (``max(now, depth receive time)`` — codex S0)."""
        # Identical guard + producer parameterization to entry_execution._prepare_and_claim
        # (the SSOT for feasibility assembly) — a drift between the two lanes would let the
        # arbiter rank on economics the entry tick then re-prices differently.
        risk_per_unit = abs(intent.entry_band.reference - intent.invalidation.boundary)
        if not math.isfinite(risk_per_unit) or risk_per_unit <= 0:
            raise ValueError("intent risk_per_unit must be finite and positive")
        # The SAME hazard-scaled limits the entry tick sizes with (codex S2): a static-limits
        # claim would over-charge heat by up to 2x in a hazard window and starve candidates
        # 06 would in fact allow.
        limits = (
            self._limits
            if self._limits_resolver is None
            else self._limits_resolver(now, symbol=intent.symbol)
        )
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
            # The FIRING leg's allocation (codex S1): 06 sizes this leg at
            # allocation_frac x style risk — a full-risk claim here would defer candidates
            # 06 would approve (LEG2 doubly so: LEG1's risk is already in portfolio heat).
            allocation_frac=intent.allocation_frac,
        )
        return candidate, as_of


__all__ = [
    "AdmissionReport",
    "AdmitAllGate",
    "ArbiterOpportunityGate",
    "DEFER_ARBITER",
    "DEFER_ASSEMBLY_ERROR",
    "DEFER_GATE_ERROR",
    "DEFER_OUTBOX_CONFLICT",
    "PendingEntryIntent",
]
