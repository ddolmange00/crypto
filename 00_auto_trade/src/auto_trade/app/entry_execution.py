"""Entry execution tick — the durable 05->06->07 order lane (I-3c-2 orchestrator).

One tick drains the durable intent outbox and drives each READY intent through the
already-built order-lane parts (assembly only — this module invents no risk, sizing, or
fill economics of its own):

    read_ready_intents            (04 durable outbox — crash-safe seam, watch.py writes it)
      -> build feasibility        (06 bootstrap producer from public book_ticker + depth)
      -> EntryPreparationService  (05->06 prepare: risk gate + reservation + effect record)
      -> claim (OwnerLease)       (07 durable kill/version re-read owns the gate)
      -> simulate_aggressive_fill (X6 shadow taker fill against the public depth snapshot)
      -> record_execution         (fee-carrying entry-fill-v1 ExecutionEvent)
      -> arm stop + TP bracket     (07 protective placement — a STOP (invalidation) and an OCO
                                    TAKE-PROFIT (payoff target) leg, each armed as prepare+NEW,
                                    then the stop protection debt credited LAST; sequential
                                    effect-store transactions, not one atomic write; made
                                    crash-safe by idempotent digest-keyed resume, see
                                    _place_protection. The TP leg makes a WINNING exit
                                    recordable — closing the loss-only calibration bias.)
      -> mark_consumed             (04 outbox CAS — exactly-once terminal disposition)

Safety invariants (non-negotiable):
  * No real orders / no signing. Every fill is a deterministic public-book shadow
    simulation; every book read is a public unauthenticated GET. Nothing here can place an
    order on a real venue.
  * The kill gate is owned by ``claim``'s durable authority re-read (effect_store.claim
    reads the AuthorityVersionStore inside its own transaction) — this module never
    inspects or bypasses it; it only reacts to the CLAIMED / DENIED outcome.
  * Per-intent isolation (fail-closed, mirrors scan/watch): one intent's exception is
    recorded and skipped; the intent is NOT consumed, so it is retried next tick.
  * Durable-state-first resume (crash idempotency): the rebuilt order's payload_digest
    embeds ``approved_at`` (this tick's clock), so an order rebuilt at a later ``now`` no
    longer matches a stored effect and cannot be re-prepared or re-claimed. Therefore prepare
    + claim run ONLY for a fresh (never-prepared) effect; once an effect is durable, the tick
    resumes from the intent + stored projection alone (every fill/protection input —
    client_order_id, side, sized quantity, entry reference, stop — is time-independent and
    reconstructable), so a crash between any two commits re-drives to the same durable state.
    The fill is re-simulated only while the projection is still PREPARED; a committed FILLED
    projection is reused verbatim and never re-filled.

Consume policy (each is a terminal disposition of the intent for this attempt):
  * RISK_DENIED   — the deny is durably recorded by ``prepare`` (binding telemetry, 09
    lane) and no reservation/effect exists; the intent is consumed. A still-live setup
    re-materializes as a fresh scenario/intent on the next scan, so no signal is lost and
    the outbox does not accumulate re-deny noise.
  * CLAIM_DENIED  — a durable authority re-read denied the entry. On the FRESH path this is
    ``claim`` (kill / version drift), which releases the reservation in its own transaction.
    On a genuine crash-RESUME it is ``resume_entry_or_abandon`` (kill tripped during downtime,
    or the reservation was reaped once its window lapsed = a late fill is forbidden), which
    denies the CLAIMED outbox and releases the reservation. Either way the intent is consumed
    (the DENIED outbox row can never advance; retry is pointless).
  * FILLED        — the full shadow fill was recorded and protection placed; consumed.
  * ZERO_FILL     — the aggressive simulator raises on an EMPTY book, so a literal zero
    fill is unreachable from it; this outcome now names the fill-time re-check abandons
    (risk facts unreadable / wrong-side / band departed / drift exceeded / fee floor). A
    genuinely INCOMPLETE single-shot fill is recorded as PARTIALLY_FILLED — a REAL position
    with protection for the executed units (the capacity gate caps the order off the
    decision book, so a moved execution book can under-fill; deleting that fill would
    starve calibration). (독스트링 드리프트 정정, grok T4 S3 2026-08-04.)
  * DEFERRED      — a crash landed between the prepare and claim commits, leaving a
    prepared-but-unclaimed effect whose order clock cannot be reproduced to re-claim; NOT
    consumed. The unclaimed READY reservation is released by ``reap_expired_reservations``
    and the intent is pruned by ``reap_intents`` at expiry — fail-closed, no double, no leak.
  * exception     — NOT consumed; retried next tick.

The venue bracket has no live producer yet (the research assigns it to a dedicated "venue
bracket adapter"); it is injected as ``bracket_port`` so the concrete adapter stays a
separate slice — this module fabricates no bracket values.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from typing import Optional, Protocol, Tuple

from auto_trade.app.entry_service import (
    EntryPreparationAction,
    EntryPreparationService,
    _client_order_id,
)
from auto_trade.app.ports import PortfolioSnapshotPort
from auto_trade.entry.models import EntryIntent
from auto_trade.execute.approval import ApprovalContext
from auto_trade.execute.lifecycle import (
    ExecutionEvent,
    ExecutionProjection,
    ExecutionStatus,
)
from auto_trade.execute.models import (
    ApprovedOrder,
    ManagementApproval,
    OrderAction,
    PositionRef,
    build_protective_order,
)
from auto_trade.execute.protection import plan_protection, protection_ack_event
from auto_trade.execute.shadow import (
    ShadowBook,
    ShadowLevel,
    simulate_aggressive_fill,
)
from auto_trade.infra.effect_store import (
    EffectState,
    KillReTripConflict,
    PositionMarker,
    SqliteEffectStore,
    position_identity,
)
from auto_trade.infra.ownership import OwnerLease
from auto_trade.infra.scenario_store import SqliteScenarioStore
from auto_trade.manage.charter import (
    CharterBook,
    charter_digest,
    resolve_management_charter,
    serialize_charter,
)
from auto_trade.manage.reverse import (
    ReverseGateVerdict,
    ReverseProposalPort,
    begin_consume_reverse_proposal,
    finalize_consume_reverse_proposal,
    resolve_opposite_entry_gate,
    revert_consume_reverse_proposal,
    revalidate_reverse_proposal,
)
from auto_trade.observe.event_window import (
    EVENT_WINDOW_MAX_AGE_SECONDS,
    EventWindowFact,
)
from auto_trade.observe.models import OrderBookSnapshot, Timeframe
from auto_trade.observe.sources.binance_rest import BookTickerQuote
from auto_trade.risk.hazard_sizing_policy import (
    apply_size_multiplier,
    event_size_multiplier,
    hazard_size_multiplier,
)
from auto_trade.risk.models import PortfolioRiskSnapshot, RiskLimits
from auto_trade.risk.units import fill_risk_drift
from auto_trade.scenario.feasibility_builder import build_execution_feasibility
from auto_trade.scenario.geometry_primitives.structural_target import (
    StructuralTargetPolicy,
    target_reward_fraction,
)
from auto_trade.scenario.models import LegRole
from auto_trade.strategy.models import Side

logger = logging.getLogger(__name__)

_FILL_COMPLETE_TOLERANCE = 1e-9
_FEE_EVENT_MODEL_VERSION = "entry-fill-v1"
_PROTECT_EVENT_MODEL_VERSION = "entry-protect-v1"
_EFFECT_OUTBOX_KEY = "effect-outbox"
# 매크로 컨텍스트 신선도 상한 — manage 레인의 macro 소비자와 동일(600s). 이벤트 축의 상한과 같은
# 상수를 공유한다(observe/event_window SSOT): 두 축이 서로 다른 "현재"를 쓰면 같은 tick 에서 한 축은
# 유효하고 다른 축은 무효인 조합이 조용히 생긴다.
_EVENT_CONTEXT_MAX_AGE_SECONDS = EVENT_WINDOW_MAX_AGE_SECONDS


class DepthBookSource(Protocol):
    """Public unauthenticated top-of-book + depth reads (BinancePublicRestSource)."""

    def book_ticker(self, symbol: str) -> BookTickerQuote: ...

    def depth(self, symbol: str, limit: int) -> OrderBookSnapshot: ...


class VenueBracketPort(Protocol):
    """Per-symbol venue leverage/maintenance bracket (adapter is a separate slice)."""

    def current(self, symbol: str, now: datetime) -> object: ...


class OwnerLeaseStore(Protocol):
    def acquire(
        self,
        aggregate_key: str,
        owner_id: str,
        now: datetime,
        ttl: timedelta,
    ) -> OwnerLease: ...


class EntryExecutionOutcome(str, Enum):
    RISK_DENIED = "risk_denied"
    CLAIM_DENIED = "claim_denied"
    FILLED = "filled"
    # A single-shot X6 market entry that took only part of its size off the visible
    # book: the executed units + fee are recorded honestly (PARTIALLY_FILLED) and a
    # real partial position is opened + protected — not censored as a zero-fill.
    PARTIALLY_FILLED = "partially_filled"
    ZERO_FILL = "zero_fill"
    # Prepared-but-never-claimed after a crash: cannot be re-claimed (the order clock is
    # unreproducible), left for the reservation/intent reapers. NOT consumed.
    DEFERRED = "deferred"
    # P2-M6 ⑥ — a REVERSE gate verdict. Both get their OWN outcome rather than being folded into
    # ``risk_denied`` / ``deferred``: the whole P2-D0 capture contract exists so a denominator is
    # attributable, and hiding a reverse refusal inside an existing bucket would make "why did the
    # reverse not happen" unanswerable from the tick report (§3-N).
    #
    # REVERSE_RETIRED — a governing proposal has not proven its flat (or has not been revalidated by
    # a post-terminal scenario), so this opposite intent was built from PRE-EXIT evidence. Permanently
    # retired (consumed) per contract 4: it must be replaced by a fresh post-terminal scenario.
    REVERSE_RETIRED = "reverse_retired"
    # REVERSE_BLOCKED — governed and revalidated, but a claim-time re-read failed (kill re-trip, the
    # position re-appeared, a stale scenario, expiry). RETRYABLE, so NOT consumed — the next tick
    # re-evaluates. Distinct from DEFERRED, whose meaning is the crash-window unclaimed prepare.
    REVERSE_BLOCKED = "reverse_blocked"
    # BAND_DRIFTED (2026-08-04, SYSTEM_AUDIT 05-4/07-4 채택) — the live top-of-book's AGGRESSIVE
    # price (the side we would actually pay) sits OUTSIDE the intent's entry band at execution
    # time. The watcher confirmed inside the band seconds ago, but the watch->entry gap is real
    # and a taker fill walks the live book wherever it is — the 07-28 incident filled ABOVE its
    # own band top with nothing in the way. RETRYABLE, NOT consumed: price may come back while the
    # leg is alive; if it does not, invalidation/TTL owns the death (the same "delay, never skip"
    # stance as the watcher's cooloff).
    BAND_DRIFTED = "band_drifted"


_CONSUMING_OUTCOMES = frozenset(
    {
        EntryExecutionOutcome.RISK_DENIED,
        EntryExecutionOutcome.CLAIM_DENIED,
        EntryExecutionOutcome.FILLED,
        EntryExecutionOutcome.PARTIALLY_FILLED,
        EntryExecutionOutcome.ZERO_FILL,
        EntryExecutionOutcome.REVERSE_RETIRED,
    }
)


@dataclass(frozen=True)
class EntryExecutionReport:
    """Structured result of one entry execution tick (all counts non-negative)."""

    ready: int
    reaped: int
    filled: int
    partially_filled: int
    risk_denied: int
    claim_denied: int
    zero_fill: int
    deferred: int
    consumed: int
    intent_errors: Tuple[Tuple[str, str], ...] = ()
    # P2-M6 ⑥ reverse-gate counters. Default 0 so every existing constructor/test stays valid, and
    # both stay 0 for the whole pre-⑤ period (no proposal exists -> every intent PASSes).
    reverse_retired: int = 0
    reverse_blocked: int = 0
    # 05-4/07-4 밴드 재확인 가드 카운터 — additive default 0(기존 생성자·테스트 무영향).
    band_drifted: int = 0

    def __post_init__(self) -> None:
        for name in (
            "ready",
            "reaped",
            "filled",
            "partially_filled",
            "risk_denied",
            "claim_denied",
            "zero_fill",
            "deferred",
            "consumed",
            "reverse_retired",
            "reverse_blocked",
        ):
            if getattr(self, name) < 0:
                raise ValueError("entry execution tick counts must be non-negative")


class EntryExecutionPipeline:
    """Concrete entry execution tick — assembles the order lane from injected parts."""

    def __init__(
        self,
        *,
        scenario_store: SqliteScenarioStore,
        effect_store: SqliteEffectStore,
        entry_service: EntryPreparationService,
        book_source: DepthBookSource,
        portfolio_port: PortfolioSnapshotPort,
        bracket_port: VenueBracketPort,
        lease_store: OwnerLeaseStore,
        limits: RiskLimits,
        market_context_holder=None,
        # S1b RANGE-VOL AXIS — the coherent snapshot registry (``app/snapshot_registry``), read
        # PIT-bounded (``current(now)``) for the intent symbol's own ``RangeVolFacts.gk_pct``.
        # OPTIONAL and ``None`` by default: with no source the axis returns 1.0 (absent reading =
        # axis does not participate), byte-identical to the pre-S1b lane.
        snapshot_source=None,
        # P2-M6 ⑥ — the durable reverse plane (``infra.reverse_store.SqliteReverseProposalStore``).
        # OPTIONAL and ``None`` by default: with no port every intent PASSes the gate, which is the
        # same verdict an empty store returns, so an unwired deployment is byte-identical to pre-M6.
        # The gate is monotone-tightening (a proposal can only ADD a requirement), so this default is
        # safe rather than merely convenient.
        reverse_proposal_port: Optional[ReverseProposalPort] = None,
        # S1 charter book: the 08 constants a position's charter normalizes, supplied by the
        # composition root (the one place that already owns ``ManageConfigs``). ``None`` = no charter
        # is resolved at all, which is the legacy state and byte-identical behaviour — the degenerate
        # arm of the identity check, not a dormant flag.
        charter_book: Optional[CharterBook] = None,
        lease_owner_id: str,
        taker_fee_rate: float,
        latency_adverse_move_bps: float,
        depth_limit: int = 100,
        lease_ttl: timedelta = timedelta(seconds=60),
        feasibility_ttl: timedelta = timedelta(seconds=30),
        protection_expiry: timedelta = timedelta(minutes=5),
    ) -> None:
        if not lease_owner_id.strip():
            raise ValueError("lease_owner_id must be non-empty")
        # Execution economics are venue/config truths, not this module's to invent — they
        # are required injections (the caller sources them from config), never defaulted.
        if not math.isfinite(taker_fee_rate) or not 0 <= taker_fee_rate < 1:
            raise ValueError("taker_fee_rate must be in [0, 1)")
        if not math.isfinite(latency_adverse_move_bps) or latency_adverse_move_bps < 0:
            raise ValueError("latency_adverse_move_bps must be finite and non-negative")
        if depth_limit < 1:
            raise ValueError("depth_limit must be positive")
        for name, value in (
            ("lease_ttl", lease_ttl),
            ("feasibility_ttl", feasibility_ttl),
            ("protection_expiry", protection_expiry),
        ):
            if value.total_seconds() <= 0:
                raise ValueError(f"{name} must be positive")
        self._scenario_store = scenario_store
        self._effect_store = effect_store
        self._entry_service = entry_service
        self._book_source = book_source
        self._portfolio_port = portfolio_port
        self._bracket_port = bracket_port
        self._lease_store = lease_store
        self._limits = limits
        # EVENT AXIS (2026-07-22 — 프로젝트 목적서의 "이벤트 기반" 절반을 판정에 연결).
        # 매크로 워커가 publish 하는 최신 MarketContext 홀더. None(워커 미가동/키 없음)이면
        # 이벤트 배율이 항상 1.0 이라 기존 거동과 byte-identical.
        self._market_context_holder = market_context_holder
        self._snapshot_source = snapshot_source
        self._reverse_proposal_port = reverse_proposal_port
        if charter_book is not None and not isinstance(charter_book, CharterBook):
            raise TypeError("charter_book must be a CharterBook or None")
        self._charter_book = charter_book
        self._lease_owner_id = lease_owner_id.strip()
        self._taker_fee_rate = taker_fee_rate
        self._latency_adverse_move_bps = latency_adverse_move_bps
        self._depth_limit = depth_limit
        self._lease_ttl = lease_ttl
        self._feasibility_ttl = feasibility_ttl
        self._protection_expiry = protection_expiry

    def run_once(self, now: datetime) -> EntryExecutionReport:
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")

        # Prune done/stale outbox rows first (the frame-independent TTL bound), then release
        # any reservation whose entry can no longer fill (a DEFERRED unclaimed prepare, or a
        # CLAIMED-but-unfilled orphan whose intent already expired) — the documented
        # reservation reaper the tick had never actually driven. Then read what is still
        # awaiting the order lane.
        # A filled-but-unprotected entry (crash in the fill->protection window) keeps its
        # intent past TTL so this or a later tick can place the deferred stop — pruning it
        # would strand an unprotected shadow position. Compute that preserve-set before the
        # reaper runs.
        protected_intent_ids = self._effect_store.intent_ids_with_protection_debt()
        reaped = self._scenario_store.reap_intents(
            now, protected_intent_ids=protected_intent_ids
        )
        self._effect_store.reap_expired_reservations(now)
        intents = self._scenario_store.read_ready_intents()
        if not intents:
            return EntryExecutionReport(
                ready=0,
                reaped=reaped,
                filled=0,
                partially_filled=0,
                risk_denied=0,
                claim_denied=0,
                zero_fill=0,
                deferred=0,
                consumed=0,
            )

        # One lease (one fencing token) for every effect mutation this tick performs. The
        # portfolio snapshot is re-read PER intent, not once for the tick: preparing one
        # intent creates a durable reservation (and a fill an open position), and the next
        # same-symbol LEG1 must see it — a stale tick-wide snapshot would let two independent
        # entries stack on one symbol (both passing the duplicate-position gate). Each re-read
        # uses ``now`` (== the reaper/lease instant), so as_of == now clears the risk engine's
        # ``portfolio_snapshot_from_future`` guard and keeps the checkpoint watermark
        # nondecreasing.
        lease = self._lease_store.acquire(
            _EFFECT_OUTBOX_KEY, self._lease_owner_id, now, self._lease_ttl
        )

        tally = {outcome: 0 for outcome in EntryExecutionOutcome}
        errors: list[Tuple[str, str]] = []
        for intent in intents:
            try:
                portfolio = self._portfolio_port.current(now)
                outcome = self._process_intent(intent, portfolio, lease, now)
                tally[outcome] += 1
            except Exception as exc:  # per-intent isolation — never abort the tick
                errors.append((intent.intent_id, f"{type(exc).__name__}: {exc}"))

        return EntryExecutionReport(
            ready=len(intents),
            reaped=reaped,
            filled=tally[EntryExecutionOutcome.FILLED],
            partially_filled=tally[EntryExecutionOutcome.PARTIALLY_FILLED],
            risk_denied=tally[EntryExecutionOutcome.RISK_DENIED],
            claim_denied=tally[EntryExecutionOutcome.CLAIM_DENIED],
            zero_fill=tally[EntryExecutionOutcome.ZERO_FILL],
            deferred=tally[EntryExecutionOutcome.DEFERRED],
            consumed=sum(tally[outcome] for outcome in _CONSUMING_OUTCOMES),
            intent_errors=tuple(errors),
            reverse_retired=tally[EntryExecutionOutcome.REVERSE_RETIRED],
            reverse_blocked=tally[EntryExecutionOutcome.REVERSE_BLOCKED],
            band_drifted=tally[EntryExecutionOutcome.BAND_DRIFTED],
        )

    def _process_intent(
        self,
        intent: EntryIntent,
        portfolio: PortfolioRiskSnapshot,
        lease: OwnerLease,
        now: datetime,
    ) -> EntryExecutionOutcome:
        client_order_id = _client_order_id(intent)
        outbox = self._effect_store.outbox_state(client_order_id)

        freshly_claimed = False
        if outbox is None:
            # P2-M6 ⑥ REVERSE GATE — consulted on the FRESH path ONLY, and deliberately so: once a
            # durable effect exists the position may already be open, and refusing then would strand a
            # claimed effect (the same reason 06's duplicate-position gate is fresh-path only). The
            # gate can therefore only ever prevent an opposite entry from being CREATED.
            reverse_outcome, consuming = self._reverse_gate(intent, portfolio, now)
            if reverse_outcome is not None:
                return reverse_outcome
            # FRESH: no durable effect for this intent yet. Size (06), prepare (05->06), and
            # claim (07) here — the only place the order is rebuilt, and its digest matches
            # because it was prepared this same tick.
            outcome = self._prepare_and_claim(intent, portfolio, lease, now)
            if outcome is not None:
                # The entry never became durable (risk deny / claim deny), so PHASE 2 restores the
                # permission instead of burning it — a transient 06/07 refusal must not cost the reverse.
                self._settle_reverse_consume(consuming, durable=False, now=now)
                return outcome
            # The effect is durably CLAIMED — the permission is now genuinely spent.
            self._settle_reverse_consume(consuming, durable=True, now=now)
            outbox = EffectState.CLAIMED
            freshly_claimed = True

        # From here the tick drives off the intent + the durable projection only — never the
        # possibly-stale-clock order — so a crash-retry at a later ``now`` resumes
        # idempotently (the rebuilt order's payload_digest embeds ``approved_at`` and would
        # no longer match the stored effect, so re-prepare / re-claim is never attempted for
        # an already-durable effect).
        projection = self._effect_store.read_projection(client_order_id)

        if projection.status is ExecutionStatus.PREPARED:
            if outbox is EffectState.READY:
                # Prepared but never claimed (a crash landed between the prepare and claim
                # commits). The order's approved-at clock cannot be reproduced to re-claim,
                # so leave the intent unconsumed: reap_expired_reservations releases the
                # unclaimed READY reservation and reap_intents prunes the intent at expiry —
                # fail-closed, no double fill, no leaked cap.
                return EntryExecutionOutcome.DEFERRED
            if outbox is not EffectState.CLAIMED:
                # DENIED / terminal outbox with an unfilled projection: retire the intent.
                self._scenario_store.mark_consumed(intent.intent_id)
                return EntryExecutionOutcome.CLAIM_DENIED
            if not freshly_claimed:
                # Genuine crash-resume (CLAIMED on a prior tick): a resume fill is a fresh
                # public-book simulation, not an in-flight order, so re-check the durable
                # authority before it — 정책3 (kill blocks every new entry, no exception)
                # outranks 구조확정2's risk-reduction carve-out (protection/exit only). This
                # also abandons a CLAIMED entry whose reservation the reaper released once its
                # window lapsed (a late fill is forbidden). A same-tick fresh claim already
                # verified authority in ``claim``, so it skips this re-read.
                abandon_reason = self._effect_store.resume_entry_or_abandon(
                    client_order_id, now, lease
                )
                if abandon_reason is not None:
                    self._scenario_store.mark_consumed(intent.intent_id)
                    return EntryExecutionOutcome.CLAIM_DENIED
            # The single-shot X6 fill always takes at least the visible touch (it raises
            # on an empty book), so it opens a real position — FILLED (full) or
            # PARTIALLY_FILLED (a thinner execution book than the decision book). Neither
            # is censored as a zero-fill.
            try:
                filled_projection = self._fill_entry(intent, projection, lease, now)
                if filled_projection is None:
                    self._scenario_store.mark_consumed(intent.intent_id)
                    return EntryExecutionOutcome.CLAIM_DENIED
                projection = filled_projection
            except KillReTripConflict:
                # A kill tripped in the claim->fill window fail-closed the fill transaction
                # (record_execution rolled back: no position, outbox still CLAIMED,
                # reservation still RESERVED). Recover in THIS tick rather than leaving the
                # orphan for the next resume (a ≤5s TTL window where the released cap is not
                # yet reclaimed): resume_entry_or_abandon re-reads the same durable authority,
                # denies the CLAIMED outbox and releases the reservation in one transaction.
                # It is idempotent with the next-tick resume path (guarded CLAIMED->DENIED /
                # RESERVED->RELEASED CAS), so this same-tick call and any later resume converge.
                abandon_reason = self._effect_store.resume_entry_or_abandon(
                    client_order_id, now, lease
                )
                if abandon_reason is None:
                    # The kill that aborted the fill no longer denies the entry: leave the
                    # intent unconsumed and re-raise so the next tick retries (never consume
                    # an entry whose CLAIMED outbox is still live).
                    raise
                self._scenario_store.mark_consumed(intent.intent_id)
                return EntryExecutionOutcome.CLAIM_DENIED

        if projection.status in (
            ExecutionStatus.FILLED,
            ExecutionStatus.PARTIALLY_FILLED,
        ):
            self._place_protection(intent, projection, lease, now)
            self._scenario_store.mark_consumed(intent.intent_id)
            return (
                EntryExecutionOutcome.FILLED
                if projection.status is ExecutionStatus.FILLED
                else EntryExecutionOutcome.PARTIALLY_FILLED
            )

        # Terminal non-fill (only a pre-existing REJECTED zero-fill projection from an
        # older tick replays here — the live fill path no longer produces one). Retire it.
        self._scenario_store.mark_consumed(intent.intent_id)
        return EntryExecutionOutcome.ZERO_FILL

    def _reverse_gate(
        self,
        intent: EntryIntent,
        portfolio: PortfolioRiskSnapshot,
        now: datetime,
    ) -> "tuple[Optional[EntryExecutionOutcome], Optional[object]]":
        """Refuse / retire an opposite entry, else proceed — returning any CONSUMING permission held.

        ``None`` (proceed) is returned whenever nothing governs the intent — no port injected, or no
        active proposal for this symbol on this side. That is the pre-M6 byte-identical path.

        The three claim-time re-reads come from THIS intent's freshly re-read portfolio snapshot
        (``run_once`` re-reads per intent, so it already reflects a position opened by an earlier
        intent in the same tick):

        * ``kill_epoch`` — a re-trip since the proposal was stamped closes the gate;
        * ``symbol_position_open`` — the flat the proposal proved no longer holds;
        * ``scenario_available_at`` = the SCENARIO's availability instant, read from the scenario
          store by ``intent.scenario_id`` (:meth:`SqliteScenarioStore.read_scenario_available_at`).
          It is deliberately NOT ``intent.created_at``: contract 4 requires a post-terminal
          **scenario**, and a PRE-EXIT scenario can mint a brand-new intent whose own clock would sail
          past the terminal test it has no right to pass (the hole this fix closes). An unresolvable
          clock (the scenario was reaped) is treated as freshness-UNPROVABLE and RETIRED, never fresh.

        On ``CONSUME`` the proposal is consumed BEFORE the prepare/claim, not after the fill. That
        ordering is the conservative one: burning a permission on an entry that 06 then denies costs a
        reverse opportunity (⑤ can propose again), whereas consuming after the fill leaves a
        claim->fill window in which a second opposite intent would still read ``REVALIDATED`` and pass
        — a DOUBLE reverse. A lost CAS race (another writer consumed it first) is treated as
        not-permitted for the same reason.
        """
        port = self._reverse_proposal_port
        if port is None:
            return None, None
        proposals = port.read_active_reverse_proposals(intent.symbol)
        if not proposals:
            return None, None
        # TWO DISTINCT FAILURE MODES, deliberately NOT conflated (#5):
        #   (a) the row is provably ABSENT -> ``None`` -> passed THROUGH to the resolver, which retires
        #       the intent. This is PERMANENT: a reaped scenario never comes back, so a BLOCK would
        #       re-refuse the same intent every tick until the proposal expired.
        #   (b) the read FAILED (database is locked / IO / a corrupt stored instant) -> raises here.
        #       That is TRANSIENT (or at least not provably permanent), and retiring on it would
        #       permanently destroy a LEGITIMATE reverse over a momentary lock. So it is caught and
        #       converted to a typed BLOCK: retryable, intent NOT consumed.
        # When the two cannot be told apart the conservative choice is BLOCK, because its cost is
        # bounded by the proposal's TTL while a wrong RETIRE is irreversible (lead 판정).
        try:
            scenario_available_at = self._scenario_store.read_scenario_available_at(
                intent.scenario_id
            )
        except Exception as exc:
            logger.warning(
                "reverse gate could not read the scenario clock (blocking, will retry) "
                "intent=%s scenario=%s: %s: %s",
                intent.intent_id,
                intent.scenario_id,
                type(exc).__name__,
                exc,
            )
            return EntryExecutionOutcome.REVERSE_BLOCKED, None
        decision = resolve_opposite_entry_gate(
            symbol=intent.symbol,
            side=intent.side,
            proposals=proposals,
            now=now,
            kill_epoch=portfolio.kill_epoch,
            symbol_position_open=any(
                position.symbol == intent.symbol for position in portfolio.positions
            ),
            scenario_available_at=scenario_available_at,
        )
        if decision.verdict is ReverseGateVerdict.PASS:
            return None, None
        if decision.verdict is ReverseGateVerdict.RETIRE:
            logger.info(
                "reverse gate retired a pre-exit opposite intent intent=%s symbol=%s side=%s "
                "proposal=%s reason=%s",
                intent.intent_id,
                intent.symbol,
                intent.side.value,
                decision.proposal.proposal_id,
                decision.reason,
            )
            self._scenario_store.mark_consumed(intent.intent_id)
            return EntryExecutionOutcome.REVERSE_RETIRED, None
        if decision.verdict is ReverseGateVerdict.BLOCK:
            logger.info(
                "reverse gate blocked an opposite intent intent=%s symbol=%s proposal=%s reason=%s",
                intent.intent_id,
                intent.symbol,
                decision.proposal.proposal_id,
                decision.reason,
            )
            return EntryExecutionOutcome.REVERSE_BLOCKED, None
        proposal = decision.proposal
        if decision.verdict is ReverseGateVerdict.REVALIDATE:
            # S1-1: the flat is proven AND this candidate's scenario is post-terminal, so advance
            # EXIT_TERMINAL -> REVALIDATED here. This is the ONLY production producer of that
            # transition; without it the chain dead-ended at EXIT_TERMINAL and the lane could only
            # ever block the opposite side. The proposal is then consumed below in the same tick, so
            # the reverse takes exactly one permission.
            revalidated = revalidate_reverse_proposal(
                proposal,
                expected_version=proposal.version,
                scenario_id=intent.scenario_id,
                scenario_available_at=scenario_available_at,
                kill_epoch=portfolio.kill_epoch,
                at=now,
            )
            if not revalidated.accepted or not port.apply_reverse_transition(revalidated):
                logger.info(
                    "reverse gate could not revalidate its proposal intent=%s proposal=%s reason=%s",
                    intent.intent_id,
                    proposal.proposal_id,
                    revalidated.reason if not revalidated.accepted else "cas_lost",
                )
                return EntryExecutionOutcome.REVERSE_BLOCKED, None
            proposal = revalidated.proposal
        # CONSUME, PHASE 1 of 2 (3순위). ``CONSUMING`` is claimed BEFORE the prepare/claim so a second
        # opposite intent in the same tick is blocked (no double reverse), but it is NOT terminal — so a
        # risk/claim denial cannot leave a spent permission with no entry behind it (which would empty
        # the active set and let the NEXT pre-exit intent pass with no proof at all). Phase 2
        # (``finalize``) runs only once the entry effect is durable; a failure reverts to REVALIDATED.
        transition = begin_consume_reverse_proposal(
            proposal,
            expected_version=proposal.version,
            intent_id=intent.intent_id,
            kill_epoch=portfolio.kill_epoch,
            symbol_position_open=any(
                position.symbol == intent.symbol for position in portfolio.positions
            ),
            at=now,
        )
        if not transition.accepted or not port.apply_reverse_transition(transition):
            logger.info(
                "reverse gate could not claim its permission intent=%s proposal=%s reason=%s",
                intent.intent_id,
                proposal.proposal_id,
                transition.reason if not transition.accepted else "cas_lost",
            )
            return EntryExecutionOutcome.REVERSE_BLOCKED, None
        logger.info(
            "reverse gate permitted an opposite entry intent=%s symbol=%s side=%s proposal=%s",
            intent.intent_id,
            intent.symbol,
            intent.side.value,
            proposal.proposal_id,
        )
        return None, transition.proposal

    def _settle_reverse_consume(self, proposal, *, durable: bool, now: datetime) -> None:
        """CONSUME PHASE 2 (3순위): finalize on a durable entry effect, else restore the permission."""
        port = self._reverse_proposal_port
        if port is None or proposal is None:
            return
        transition = (
            finalize_consume_reverse_proposal(
                proposal, expected_version=proposal.version, at=now
            )
            if durable
            else revert_consume_reverse_proposal(
                proposal, expected_version=proposal.version, at=now
            )
        )
        if not transition.accepted or not port.apply_reverse_transition(transition):
            logger.warning(
                "reverse permission could not be settled (durable=%s) proposal=%s reason=%s",
                durable,
                proposal.proposal_id,
                transition.reason if not transition.accepted else "cas_lost",
            )

    def _prepare_and_claim(
        self,
        intent: EntryIntent,
        portfolio: PortfolioRiskSnapshot,
        lease: OwnerLease,
        now: datetime,
    ) -> Optional[EntryExecutionOutcome]:
        """Fresh-effect path: prepare + claim. Returns a terminal outcome, or None to fill."""
        # risk_per_unit>0 guard BEFORE the feasibility producer: the stop distance is the R
        # denominator (spread/impact are normalized by it). A degenerate intent
        # (reference == boundary) would raise deep inside the producer with an opaque
        # message — fail closed here instead (not consumed -> reaped at expiry).
        risk_per_unit = abs(intent.entry_band.reference - intent.invalidation.boundary)
        if not math.isfinite(risk_per_unit) or risk_per_unit <= 0:
            raise ValueError("intent risk_per_unit must be finite and positive")

        quote = self._book_source.book_ticker(intent.symbol)
        # BAND RE-CHECK AT EXECUTION TIME (05-4/07-4): the MARKET must still be inside the
        # entry band the strategy priced. The predicate mirrors the trigger's
        # mark-inside-band but on the freshest location we have here — the book mid. The
        # far touch is deliberately NOT the operand: a taker crossing the spread from
        # inside the zone legitimately pays one half-spread outside it (holding that
        # starves every top-edge trigger), while a market that has LEFT the zone
        # (07-28 incident: fill above its own band top, then price kept running) is held
        # and retried next tick, never chased. Runaway economics past the mid stay capped
        # by the fill risk-drift ceiling downstream.
        mid_price = (float(quote.bid_price) + float(quote.ask_price)) / 2.0
        if not intent.entry_band.low <= mid_price <= intent.entry_band.high:
            logger.info(
                "entry held: %s %s book mid %.8g outside band [%.8g, %.8g] — retrying "
                "next tick (band_drifted)",
                intent.symbol, intent.side.value, mid_price,
                intent.entry_band.low, intent.entry_band.high,
            )
            return EntryExecutionOutcome.BAND_DRIFTED
        # Sizing (06) reads the book at decision time; the fill (X6) re-reads it at
        # execution time (``_fill_entry``). Keeping the two snapshots distinct is both
        # realistic (the book moves between decide and execute) and what makes an
        # incomplete single-shot fill reachable — the capacity gate caps the order at a
        # fraction of the decision book, so a same-snapshot fill could never be partial.
        feasibility_depth = self._book_source.depth(intent.symbol, self._depth_limit)
        # DOC-LOCK (§3-J latent coupling, S3): as_of=now is the DECISION clock, not the book's
        # receive time. This is a deliberate tension with the fill path's usable(now) contract,
        # which rejects a book stamped received>now — but feasibility feeds ONLY the risk
        # gate / sizing (06), never the persisted learning ledger, so a now-stamp here cannot
        # launder a lookahead feature into calibration. If a feasibility snapshot is ever
        # promoted to a durable learning feature, it MUST be redesigned to carry the honest
        # receive-time stamp first (as _shadow_book already does), or it forks the lookahead SSOT.
        feasibility = build_execution_feasibility(
            scenario_id=intent.scenario_id,
            side=intent.side,
            best_bid=quote.bid_price,
            best_ask=quote.ask_price,
            book=feasibility_depth,
            risk_per_unit=risk_per_unit,
            assumed_notional=portfolio.equity * self._limits.max_symbol_notional_fraction,
            as_of=now,
            expires_at=now + self._feasibility_ttl,
            provenance=("public-depth-live",),
        )
        bracket = self._bracket_port.current(intent.symbol, now)

        result = self._entry_service.prepare(
            intent=intent,
            feasibility=feasibility,
            portfolio=portfolio,
            bracket=bracket,
            limits=self._event_scaled_limits(now, symbol=intent.symbol),
            now=now,
            # PIT availability bound for the durable 06 verdict (codex S0): the decision book can be
            # RECEIVED after this tick's ``now`` (the DOC-LOCK above notes the feasibility carries the
            # decision clock, not the receive clock), and a verdict informed by a later book must not
            # be stamped as available earlier. The judgment itself is untouched — this clock only
            # labels the evidence row.
            book_received_at=feasibility_depth.received_at,
        )
        if result.action is EntryPreparationAction.RISK_DENIED:
            self._scenario_store.mark_consumed(intent.intent_id)
            return EntryExecutionOutcome.RISK_DENIED

        order = result.order
        if order is None:
            raise RuntimeError("prepared decision must carry an approved order")

        # claim owns the durable kill/version gate (it re-reads the AuthorityVersionStore
        # inside its own transaction). The context versions are advisory only; a DENIED
        # outcome means the reservation was released in the same transaction.
        context = ApprovalContext(
            now=now,
            portfolio_version=order.portfolio_version,
            reservation_version=order.reservation_version,
            bracket_version=order.bracket_version,
            health_version=order.health_version,
            kill_epoch=order.kill_epoch,
            kill_entries=portfolio.kill_entries,
        )
        claim = self._effect_store.claim(order, context, lease)
        if claim.state is not EffectState.CLAIMED:
            self._scenario_store.mark_consumed(intent.intent_id)
            return EntryExecutionOutcome.CLAIM_DENIED
        return None

    def _fill_entry(
        self,
        intent: EntryIntent,
        projection: ExecutionProjection,
        lease: OwnerLease,
        now: datetime,
    ) -> Optional[ExecutionProjection]:
        # All fill inputs are time-independent and reconstructable from the intent + the
        # stored projection (approved_entry_price == entry_band.reference, requested_quantity
        # == the sized order quantity), so the fill is driven WITHOUT the stale-clock order —
        # the crux of the crash-retry idempotency.
        client_order_id = projection.client_order_id
        depth = self._book_source.depth(intent.symbol, self._depth_limit)
        book = self._shadow_book(intent.symbol, depth)
        # Honest timestamp (no laundering): the order is accepted at the instant the
        # executing book was actually received (its real transport receive clock), so
        # ``as_of == accepted_at`` is a true coincidence — never a book re-labelled to this
        # tick's ``now``. A depth that arrived AFTER ``now`` records that later instant, and
        # the shadow lookahead guard (``as_of > accepted_at``) stays live for a genuine
        # future book.
        accepted_at = book.as_of
        fill = simulate_aggressive_fill(
            side=intent.side,
            requested_quantity=projection.requested_quantity,
            reference_price=intent.entry_band.reference,
            book=book,
            accepted_at=accepted_at,
            taker_fee_rate=self._taker_fee_rate,
            latency_adverse_move_bps=self._latency_adverse_move_bps,
        )
        # Every risk-increasing fill — fresh and resumed alike — revalidates the durable
        # reservation against the executing book's honest receive time. A periodic reaper is
        # maintenance, not fill authorization; an expired-but-still-RESERVED row must not fill.
        reason = self._effect_store.resume_entry_or_abandon(
            client_order_id,
            accepted_at,
            lease,
        )
        if reason is not None:
            return None
        if intent.payoff.targets:
            target = intent.payoff.targets[0].band
            target_near_edge = target.low if intent.side is Side.LONG else target.high
            policy = StructuralTargetPolicy(
                round_trip_fee_fraction=self._limits.round_trip_fee_fraction,
                max_cost_to_reward=self._limits.max_entry_cost_r,
            )
            if target_reward_fraction(
                entry_price=fill.average_fill_price,
                target_near_edge=target_near_edge,
                side=intent.side,
            ) < policy.min_target_reward_fraction:
                reason = self._effect_store.resume_entry_or_abandon(
                    client_order_id,
                    accepted_at,
                    lease,
                    forced_reason="target_reward_under_fee_floor_at_fill",
                )
                if reason is None:
                    raise RuntimeError("claimed entry fill economics deny did not abandon")
                return None
        # ENTRY RISK GUARDS AT FILL TIME (2026-07-28 원장 분해) — two checks over ONE pair of durable
        # approval facts. 06 sized this order against the APPROVED geometry and ``_place_protection``
        # arms the stop at the SAME approved price, but the fill lands wherever the confirming bar
        # took it — a ``close_reclaims_anchor``/confirmation trigger is adverse BY CONSTRUCTION.
        # Nothing recomputes the quantity, so the position's real loss at the armed stop is
        # ``fill_risk_drift`` times the R the engine budgeted: the ledger's five worst stop-outs
        # booked -1.30R..-1.85R with 0.00R of stop 관통, entirely from this.
        # Both facts are read from the durable order row — the SAME row ``_place_protection`` arms
        # from and 06 wrote atomically with the approval — so this can never judge the fill against a
        # geometry the position will not actually be protected by.
        # The pair is placed LAST among the fill-time re-checks so the more specific economic causes
        # (reservation liveness, target fee floor) keep owning their own denial reasons.
        approved_stop = self._effect_store.read_approved_stop_price(client_order_id)
        budgeted_risk_per_unit = self._effect_store.read_approved_unit_risk(client_order_id)
        if approved_stop is None or budgeted_risk_per_unit is None:
            # Unmeasurable, so fail closed. This is NOT a silent fallback to "allow": without those
            # facts the fill transaction itself refuses a risk increase ("initial strategy risk facts
            # are unavailable") and ``_place_protection`` raises AFTER the fill — which would leave a
            # filled, unprotected position on an unconsumed intent (a permanent retry loop).
            # Abandoning here makes that state terminal and diagnosable instead.
            reason = self._effect_store.resume_entry_or_abandon(
                client_order_id,
                accepted_at,
                lease,
                forced_reason="entry_risk_budget_unreadable_at_fill",
            )
            if reason is None:
                raise RuntimeError("claimed entry risk-budget deny did not abandon")
            return None
        # WRONG-SIDE FILL (P3, the ADD lane's ``add_fill_crosses_current_stop`` symmetry). Checked
        # BEFORE the drift ratio because it is the more specific cause and the ratio CANNOT express
        # it: ``fill_risk_drift`` is a magnitude, so it is V-shaped around the stop — a fill that
        # punched THROUGH the approved stop measures a SMALL ratio and would sail through a ceiling
        # meant to catch excess risk. A shallow crossing is the realistic shape (an observation gap
        # or a gap-reopen moving the book past the stop between the decision read and the execution
        # read), and the position it opens is born already stopped out: the protective arm would
        # place a self-firing level, and the reducer classifies it ``forced_unprotected`` (the
        # 2026-07-21 recovery family). Refuse it as its own cause instead.
        crossed_stop = (
            fill.average_fill_price <= approved_stop
            if intent.side is Side.LONG
            else fill.average_fill_price >= approved_stop
        )
        if crossed_stop:
            reason = self._effect_store.resume_entry_or_abandon(
                client_order_id,
                accepted_at,
                lease,
                forced_reason="entry_fill_crosses_approved_stop",
            )
            if reason is None:
                raise RuntimeError("claimed entry wrong-side fill deny did not abandon")
            logger.info(
                "entry fill abandoned on a wrong-side fill intent=%s symbol=%s side=%s "
                "fill=%s approved_stop=%s",
                intent.intent_id,
                intent.symbol,
                intent.side.value,
                fill.average_fill_price,
                approved_stop,
            )
            return None
        # BAND FENCE AT THE EXECUTING BOOK (codex T4 S1, 2026-08-04): the decision-time mid check
        # (``_prepare_and_claim``'s BAND_DRIFTED hold) covers only the FRESH path and only the
        # decision book — a CLAIMED+PREPARED crash-resume re-enters here without it, and the
        # execution depth is a separate later read the drift ratio alone cannot police (a fill
        # above the zone with a far stop measures a small drift and sails through). Same predicate,
        # same operand discipline as the decision check: the market's location (executing book mid)
        # must still be inside the zone the strategy priced. Post-claim, the refusal is terminal
        # (abandon) like its sibling fill-time re-checks — the leg's next qualifying closed bar
        # mints the retry, not this claimed order.
        exec_mid = (book.bids[0].price + book.asks[0].price) / 2.0
        if not intent.entry_band.low <= exec_mid <= intent.entry_band.high:
            reason = self._effect_store.resume_entry_or_abandon(
                client_order_id,
                accepted_at,
                lease,
                forced_reason="entry_band_departed_at_fill",
            )
            if reason is None:
                raise RuntimeError("claimed entry band-departure deny did not abandon")
            logger.info(
                "entry fill abandoned: %s %s executing-book mid %.8g outside band [%.8g, %.8g] "
                "(band_departed_at_fill)",
                intent.symbol,
                intent.side.value,
                exec_mid,
                intent.entry_band.low,
                intent.entry_band.high,
            )
            return None
        drift = fill_risk_drift(
            fill_price=fill.average_fill_price,
            stop_price=approved_stop,
            budgeted_risk_per_unit=budgeted_risk_per_unit,
        )
        if drift > self._limits.max_fill_risk_drift:
            # Refuse, never resize: a fill-time quantity would forge a size 06 never approved, and
            # every cap in the min-combine was evaluated against the approved one.
            # RECOVERY, stated precisely (quant 선결 2 — the earlier "re-materializes on the next
            # scan" was wrong): the intent is CONSUMED by the caller on this path
            # (``scenario_store.mark_consumed`` CAS READY->CONSUMED), and the leg's trigger is a
            # CLOSED-BAR confirmation on its declared timeframe (``entry/trigger`` keys the evidence
            # on ``candle.close_time``). So the SAME bar cannot mint another attempt — the earliest
            # retry is a NEW qualifying closed bar on that leg's timeframe (minutes, not the next
            # scan tick). Refusing here costs that wait, which is the trade this ceiling is making.
            reason = self._effect_store.resume_entry_or_abandon(
                client_order_id,
                accepted_at,
                lease,
                forced_reason="entry_risk_drift_exceeded_at_fill",
            )
            if reason is None:
                raise RuntimeError("claimed entry risk drift deny did not abandon")
            logger.info(
                "entry fill abandoned on risk drift intent=%s symbol=%s drift=%.3f cap=%.3f "
                "fill=%s stop=%s budgeted_risk_per_unit=%s",
                intent.intent_id,
                intent.symbol,
                drift,
                self._limits.max_fill_risk_drift,
                fill.average_fill_price,
                approved_stop,
                budgeted_risk_per_unit,
            )
            return None
        # simulate_aggressive_fill never returns a zero fill (it raises on an empty book),
        # so any residual is a genuine PARTIAL. Record the executed units + their taker fee
        # honestly — a REJECTED zero-fill would delete a real fill (and its fee) from the
        # shadow ledger, starving the calibration loop. Single-shot X6: the remainder is not
        # repeated (X7 repetition is deferred); the partial position is opened and protected.
        complete = fill.unfilled_quantity <= _FILL_COMPLETE_TOLERANCE
        status = (
            ExecutionStatus.FILLED if complete else ExecutionStatus.PARTIALLY_FILLED
        )
        # S1: resolve this position's management charter from the geometry it is opening with, and
        # commit it in the SAME transaction as the fill (so a fill can never exist without its
        # charter). ADD orders are excluded: an ADD joins an EXISTING position whose charter was
        # already frozen at its birth fill, and the marker's first-write-wins would ignore a second
        # write anyway — resolving one here would only spend a read.
        markers = (
            ()
            if intent.leg_role is LegRole.ADD
            else self._charter_markers(intent, projection, fill.average_fill_price)
        )
        return self._effect_store.record_execution(
            ExecutionEvent(
                event_id=self._event_id(
                    _FEE_EVENT_MODEL_VERSION,
                    client_order_id,
                    status,
                ),
                client_order_id=client_order_id,
                exchange_order_id=self._exchange_order_id(client_order_id),
                status=status,
                cumulative_filled_quantity=fill.filled_quantity,
                average_fill_price=fill.average_fill_price,
                source_sequence=1,
                observed_at=accepted_at,
                # fee_quote is the taker fee for THIS event's fill delta (the filled units,
                # full or partial); the shadow ledger sums it, so this single event carries
                # the whole fee for the executed quantity.
                fee_quote=fill.fee_quote,
                liquidity_role="taker",
            ),
            lease,
            position_markers=markers,
        )

    def _charter_markers(
        self,
        intent: EntryIntent,
        projection: ExecutionProjection,
        average_fill_price: Optional[float],
    ) -> Tuple[PositionMarker, ...]:
        """The durable charter markers for the position this ENTRY fill opens (S1), or ``()``.

        Every input is durable or already in hand, so this stays inside the lane's "resume from
        durable state alone" contract: the 04 declaration comes from the scenario row, the per-unit
        risk from the immutable order fact 06 wrote with the approval, the price from the fill being
        recorded, and the invalidation boundary from the intent itself.

        Empty (no charter) whenever any of those is unavailable or the geometry cannot be normalized —
        a legacy/uncharted position is a supported state, never an entry failure. Fully fail-soft: a
        charter is CENSUS in this slice, so no fault here may abort a fill that risk already approved.
        """
        book = self._charter_book
        if book is None or average_fill_price is None:
            return ()
        try:
            spec = self._scenario_store.read_charter_spec(intent.scenario_id)
            if spec is None:
                return ()
            unit_risk = self._effect_store.read_approved_unit_risk(
                projection.client_order_id
            )
            if unit_risk is None:
                return ()
            charter = resolve_management_charter(
                spec,
                book,
                entry_price=average_fill_price,
                stop_distance=unit_risk,
                invalidation_boundary=intent.invalidation.boundary,
            )
            if charter is None:
                return ()
            document = serialize_charter(charter)
            digest = charter_digest(charter)
        except Exception:  # noqa: BLE001 — census must never block an approved entry fill
            logger.warning(
                "management charter resolution failed intent=%s scenario=%s",
                intent.intent_id,
                intent.scenario_id,
                exc_info=True,
            )
            return ()
        # An ENTRY order's position side IS the order side (the store's own
        # ``_position_side``), so this is the position the fill opens.
        position_id = position_identity(
            intent.scenario_id, intent.leg_id, intent.symbol, intent.side.value
        )
        # The marker instant is the intent's own (durable, replay-stable) clock, NOT this tick's
        # ``now``: a crash-retry must re-present a byte-identical marker. It is documentation for the
        # crash window anyway — a TEXT marker stores its ``text``, not its timestamp.
        at = intent.created_at
        return (
            PositionMarker(position_id, "charter", at, text=document),
            PositionMarker(position_id, "charter_digest", at, text=digest),
        )

    def _range_vol_pct(self, symbol: str, now: datetime) -> Optional[float]:
        """The symbol's own realized range-vol percentile (``RangeVolFacts.gk_pct``) at ``now``.

        Read from the coherent snapshot registry's PIT-bounded view (``current(now)`` — never a
        frame from the decision clock's future, and never one older than the mark-freshness bound),
        on the H1 horizon the range-vol organ's percentile window is calibrated to (the same H1
        fixed-length contract the conditions wiring documents). Fail-soft to ``None`` on every
        absence/fault — an unreadable axis must never block an entry, and ``None`` means the axis
        does not participate (1.0), never a measured neutral.
        """
        source = self._snapshot_source
        if source is None:
            return None
        try:
            snapshot = source.current(now).get(symbol)
            if snapshot is None:
                return None
            facts = snapshot.range_vol_facts.get(Timeframe.H1)
            return None if facts is None else facts.gk_pct
        except Exception:  # noqa: BLE001 — a hazard read must never block the entry lane
            logger.debug("range vol read failed", exc_info=True)
            return None

    def _event_scaled_limits(self, now: datetime, *, symbol: Optional[str] = None) -> RiskLimits:
        """Scale the entry's SIZE POLICY by the four hazard axes (이벤트/뉴스/변동성/레인지 축).

        HOW IT IS APPLIED. The composed multiplier goes through
        ``risk/event_window_policy.apply_size_multiplier``, which scales the notional target AND the
        risk side together so the gate-inspected ratio ``risk_fraction / target_notional_fraction``
        is invariant. Scaling the notional alone (the 2026-07-22 form) doubled that ratio and could
        push it out of 06's legal ``(0, 1)`` band — turning this SIZE dial into a
        ``notional_policy_unusable`` DENY on perfectly ordinary configurations. A hazard axis may
        shrink the order; it may never refuse it.

        POLICY OWNERSHIP (P2-O6, 2026-07-26): the event multiplier itself is NOT decided here — it is
        ``event_size_multiplier`` applied to the versioned ``EventWindowFact`` this lane reads from
        the holder. Same value (RELEASE ×0.5, POST_VOL deliberately 1.0), but one axis with one
        provenance instead of an ad-hoc ``context.events.window`` peek that only worked when a
        CREDENTIALED macro collector happened to be publishing (it never was on a keyless deploy —
        the defense was dead).

        FOUR INDEPENDENT AXES: scheduled hazard (event window), unscheduled hazard (news severity),
        the ^VIX volatility regime, and the symbol's own realized range-vol percentile (S1b).
        INDEPENDENCE IS LITERAL (2026-08-04 codex+grok 교차 REFUTE): the range-vol axis reads the
        snapshot registry, not the macro holder — a missing/dead macro holder must not silence it
        (the pre-fix early-return did exactly that, the §3-N holder-coupling class again).
        Composition + per-axis fault isolation live in the policy module
        (``hazard_size_multiplier``) so the manage ADD lane consumes the identical policy — a second
        copy is how "scale-in kept full size through a FOMC release" happens. This method owns only
        the three READS (event window · macro context · range-vol percentile), each isolated so a fault in one lane cannot silence the other.

        Fail-soft everywhere: any fault leaves that axis at 1.0 — a hazard read must never be able to
        block entries by throwing.
        """
        holder = self._market_context_holder
        fact = self._event_window_fact(now) if holder is not None else None
        context: Optional[object] = None
        if holder is None:
            return apply_size_multiplier(
                self._limits,
                hazard_size_multiplier(
                    range_vol_pct=None if symbol is None else self._range_vol_pct(symbol, now),
                ),
            )
        try:
            # ``latest_within`` applies the staleness bound itself (manage-lane parity): a numeric
            # frame older than the macro cadence is not evidence about *now*. This read serves the
            # NEWS and VOLATILITY axes only — the event axis has its own slot and clock.
            context = holder.latest_within(now, _EVENT_CONTEXT_MAX_AGE_SECONDS)
        except Exception:  # noqa: BLE001 — a numeric-lane fault takes down neither hazard axis
            logger.debug("macro context read failed", exc_info=True)
        multiplier = hazard_size_multiplier(
            event_window=fact,
            macro_context=context,
            # S1b: the intent symbol's OWN realized range-vol percentile (None when no symbol was
            # threaded — the holder-less early return above keeps the un-wired lane byte-identical).
            range_vol_pct=None if symbol is None else self._range_vol_pct(symbol, now),
        )
        return apply_size_multiplier(self._limits, multiplier)

    def _event_window_fact(self, now: datetime) -> Optional[EventWindowFact]:
        """The versioned EVENT_WINDOW reading for this entry decision (single provenance axis).

        Logged when it actually changes the order so the applied multiplier, the reading's revision
        and its status are recoverable after the fact — the sizing decision must not be a silent one.
        Fail-soft: a holder fault or a holder without the event API (an older stand-in) returns None,
        which the policy treats as "axis absent" = no effect.
        """
        holder = self._market_context_holder
        reader = getattr(holder, "latest_event_window", None)
        if not callable(reader):
            return None
        try:
            fact = reader(now, _EVENT_CONTEXT_MAX_AGE_SECONDS)
        except Exception:  # noqa: BLE001 — never deny an entry over an observation read
            logger.debug("event window read failed", exc_info=True)
            return None
        if isinstance(fact, EventWindowFact) and fact.active:
            applied = event_size_multiplier(fact)
            if applied != 1.0:
                logger.info(
                    "entry event-window sizing: label=%s revision=%s digest=%s "
                    "baseline_notional=%.4f applied_multiplier=%.3f",
                    fact.label,
                    fact.revision,
                    fact.schedule_digest or "none",
                    self._limits.target_notional_fraction,
                    applied,
                )
        return fact

    def _place_protection(
        self,
        intent: EntryIntent,
        entry_projection: ExecutionProjection,
        lease: OwnerLease,
        now: datetime,
    ) -> None:
        # Closed-position skip (crash-resume safety): if the exit lane already closed this
        # position during downtime — a crash landed between the fill and the protection
        # commit, and while down the exit tick's STOP fired and settled the position (its
        # shadow_account_positions row deleted) — there is nothing left to protect. Re-arming
        # would record a NEW leg over a now-terminal protective projection (an error that
        # would strand this intent unconsumed = a permanent retry loop) and arm a phantom TP against a
        # nonexistent position. Return so the caller consumes the intent cleanly; the ledger
        # already carries the settled close.
        if not self._effect_store.has_open_shadow_position(
            entry_projection.client_order_id
        ):
            return
        # Idempotent skip: on a crash replay the entry stop is already credited (the stop-ack
        # below is this method's SINGLE, FINAL idempotency barrier — it is credited only after
        # BOTH bracket legs are armed), so there is no protection debt to (re)place.
        if entry_projection.cumulative_filled_quantity <= entry_projection.protected_quantity:
            return
        # The protective ORDER's approval clock is the durable entry-fill instant (stable
        # once the fill commits, before any protection txn), so its payload_digest is
        # reproducible across every resume — prepare_management always replays as a no-op,
        # even from the prepare->activate crash window.
        order_base = entry_projection.last_observed_at
        if order_base is None:
            raise RuntimeError("filled entry projection must carry an observation time")
        client_order_id = entry_projection.client_order_id
        protect_client_order_id = f"protect:{client_order_id}"

        # STOP leg (mandatory protection) — armed FIRST so the position is never unprotected.
        # The protective stop is the stop the RISK ENGINE APPROVED, read back from this order's own
        # durable fact row. It is NOT the intent's invalidation any more (2026-07-21, sizing
        # direction inverted): the engine now derives the stop from the size policy
        # (``risk_fraction / target_notional_fraction``) and sizes the position against THAT, so
        # arming the (tighter) thesis invalidation instead would stop the position out far earlier
        # than the risk budget it was sized for — losing well under 1R per stop-out while dying to
        # the ordinary noise the wider stop exists to survive. The invalidation stays on the intent
        # and still governs THESIS death in 08 manage; it is simply not the mechanical stop.
        # Durable (not the in-memory order) so this stays crash-resume safe, and single-sourced so
        # the armed stop can never drift from the approved geometry.
        approved_stop = self._effect_store.read_approved_stop_price(client_order_id)
        if approved_stop is None:
            raise RuntimeError(
                "filled entry order has no durable approved stop to arm protection from"
            )
        stop_approval = self._protective_approval(
            intent,
            order_base,
            management_approval_id=f"mgmt-protect:{client_order_id}",
            stop_price=approved_stop,
            take_profit_price=None,
        )
        stop_order = plan_protection(
            entry_projection,
            stop_approval,
            client_order_id=protect_client_order_id,
        )
        if stop_order is None:
            return
        self._arm_protective_order(stop_order, lease, now)

        # TAKE-PROFIT leg (bias-fix upside) — a full-close protective TP at the scenario's
        # primary payoff target, so a WINNING exit is recorded (net_r>0), not only losing
        # stop-outs. That closes the loss-only calibration-sample bias: with a stop as the
        # only protective order the ledger could only ever settle a position at a loss, so the
        # cell statistics learned a systematically negative net-R. The TP is placed only when
        # the target is strictly on the GAIN side of the ACTUAL fill (a fill that slipped past
        # the target has no protective TP to place — the stop still protects; wrong-side is not
        # patched here, §3-J). Partial exits + runner (08 manage, slice 41b) are deferred — this
        # is a single closePosition target (the OCO sibling of the stop). The target level is
        # OWNED upstream (scenario payoff); this module only reads targets[0].
        # S6 "TP 제거": a signal-driven scenario (``exit_policy`` declared) OWNS its exits via the
        # SIGNAL_DECAY ratchet (08 manage) — do NOT place a fixed price-target take-profit order (the
        # OCO sibling that would close at ``targets[0]``). The stop still protects the position (armed
        # below, independent of this block); the signal path banks. An un-migrated scenario (no
        # exit_policy) keeps the price-target TP exactly as before. ``targets`` guarded for the
        # (defensive) empty-targets case S1 permits.
        if intent.payoff.exit_policy is None and intent.payoff.targets:
            fill_price = entry_projection.average_fill_price
            if fill_price is None:
                raise RuntimeError("filled entry projection must carry an average price")
            target_price = intent.payoff.targets[0].band.reference
            tp_on_gain_side = (
                target_price > fill_price
                if intent.side is Side.LONG
                else target_price < fill_price
            )
            if tp_on_gain_side:
                take_profit_approval = self._protective_approval(
                    intent,
                    order_base,
                    management_approval_id=f"mgmt-take-profit:{client_order_id}",
                    stop_price=None,
                    take_profit_price=target_price,
                )
                take_profit_order = build_protective_order(
                    take_profit_approval,
                    entry_projection,
                    client_order_id=f"take-profit:{client_order_id}",
                )
                self._arm_protective_order(take_profit_order, lease, now)

        # Credit the stop's protection debt LAST — the single idempotency barrier that fires
        # only after BOTH bracket legs are armed, so a resume re-drives every prior txn as a
        # byte-identical no-op and re-arms any missing leg before the debt clears (a crash
        # anywhere in the bracket leaves debt>0, so the reaper keeps the intent and the next
        # tick re-enters here). Together with the entry fill this is the crash-safe-by-resume
        # entry lane; the ledger event time is recovered from the durable projection on a
        # resume so the re-recorded acknowledgement stays byte-identical.
        self._effect_store.record_protection(
            protection_ack_event(
                entry_projection,
                stop_order,
                source_sequence=2,
                observed_at=self._protection_event_time(protect_client_order_id, now),
            ),
            lease,
        )

    def _protective_approval(
        self,
        intent: EntryIntent,
        order_base: datetime,
        *,
        management_approval_id: str,
        stop_price: Optional[float],
        take_profit_price: Optional[float],
    ) -> ManagementApproval:
        return ManagementApproval(
            management_approval_id=management_approval_id,
            position_ref=PositionRef(
                scenario_id=intent.scenario_id,
                leg_id=intent.leg_id,
                symbol=intent.symbol,
                side=intent.side,
            ),
            action=OrderAction.PROTECT,
            quantity=None,
            close_position=True,
            stop_price=stop_price,
            take_profit_price=take_profit_price,
            # DOC-LOCK (§3-J latent coupling, S3): the approval window is anchored to the
            # durable fill instant (order_base == entry_projection.last_observed_at) for a
            # reproducible payload_digest across resumes. On a late resume this places a
            # protective approval whose expires_at is already in the past. Currently HARMLESS:
            # ManagementApproval only checks expires_at > issued_at, and the shadow fill sim
            # never consults expires_at. But a future venue-bracket adapter that rejects a
            # past-expiry approval would silently drop the leg and reopen the unprotected-
            # position hole this lane closes — such an adapter MUST tolerate a past window for
            # protective re-arms, or clamp the clock on a late resume (never the fill path).
            issued_at=order_base,
            expires_at=order_base + self._protection_expiry,
        )

    def _arm_protective_order(
        self,
        protective_order: ApprovedOrder,
        lease: OwnerLease,
        now: datetime,
    ) -> None:
        # Arming one protective leg = two sequential effect-store transactions (prepare, then
        # NEW activation), not one atomic write. It is crash-safe by resume, not by atomicity:
        # every event id is digest-keyed; the protective order clock is the stable fill instant
        # and the NEW ledger event time is stamped at ``now`` on a fresh placement, then
        # recovered from the durable projection once the NEW leg commits (never backdated to
        # the fill), so a crash between the two transactions replays the prepare as a
        # byte-identical no-op and re-drives to the same durable state.
        protect_client_order_id = protective_order.client_order_id
        event_observed_at = self._protection_event_time(protect_client_order_id, now)
        self._effect_store.prepare_management(protective_order)
        self._effect_store.record_execution(
            ExecutionEvent(
                event_id=self._event_id(
                    _PROTECT_EVENT_MODEL_VERSION,
                    protect_client_order_id,
                    ExecutionStatus.NEW,
                ),
                client_order_id=protect_client_order_id,
                exchange_order_id=self._exchange_order_id(protect_client_order_id),
                status=ExecutionStatus.NEW,
                cumulative_filled_quantity=0.0,
                average_fill_price=None,
                source_sequence=1,
                observed_at=event_observed_at,
            ),
            lease,
        )

    def _protection_event_time(
        self, protect_client_order_id: str, now: datetime
    ) -> datetime:
        # Fresh placement stamps the protection ledger at ``now`` (no backdating). A resume
        # that lands after the NEW activation already committed reuses that durable instant
        # (the protect projection's last_observed_at) so the re-recorded NEW event and the
        # acknowledgement stay byte-identical — idempotent without backdating to the fill.
        try:
            protect_projection = self._effect_store.read_projection(
                protect_client_order_id
            )
        except KeyError:
            return now
        if protect_projection.last_observed_at is None:
            return now
        return protect_projection.last_observed_at

    def _shadow_book(
        self,
        symbol: str,
        depth: OrderBookSnapshot,
    ) -> ShadowBook:
        # The book's ``as_of`` is its REAL transport receive instant (``received_at``),
        # never a re-labelled tick clock: a depth that arrived after this tick's ``now``
        # honestly records that later instant, so the shadow lookahead guard
        # (``as_of > accepted_at``) is anchored to truth rather than laundered around. A
        # public GET depth always carries a receive time; a ``None`` here would be a
        # non-fill (WS-view) producer wired into the fill path by mistake — fail closed.
        # A degenerate one-sided book fails ShadowBook construction (propagates -> not
        # consumed -> retried).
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
            source_frame_id=f"depth:{symbol}",
            as_of=depth.received_at,
        )

    @staticmethod
    def _event_id(
        model_version: str,
        client_order_id: str,
        status: ExecutionStatus,
    ) -> str:
        # Fee-carrying id axis (model_version | client_order_id | status), distinct from the
        # feeless protective-trigger scheme so the two never collide in event_id space
        # (record_execution's digest-collision contract).
        return "|".join((model_version, client_order_id, status.value))

    @staticmethod
    def _exchange_order_id(client_order_id: str) -> str:
        return f"shadow-x:{client_order_id}"


__all__ = [
    "DepthBookSource",
    "EntryExecutionOutcome",
    "EntryExecutionPipeline",
    "EntryExecutionReport",
    "OwnerLeaseStore",
    "VenueBracketPort",
]
