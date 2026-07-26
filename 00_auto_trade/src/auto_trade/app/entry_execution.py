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
  * ZERO_FILL     — the single-shot market fill was incomplete (thin book; X7 partial
    handling is deferred), so the entry backs out: a terminal zero-fill event releases the
    reservation via the existing transition (RESERVED -> RELEASE_PENDING) and the intent is
    consumed. No shadow position is opened.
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

import math
from dataclasses import dataclass, replace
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
    SqliteEffectStore,
)
from auto_trade.infra.ownership import OwnerLease
from auto_trade.infra.scenario_store import SqliteScenarioStore
from auto_trade.observe.macro_calendar import EventWindow
from auto_trade.observe.news_severity import NewsSeverity
from auto_trade.observe.models import OrderBookSnapshot
from auto_trade.observe.sources.binance_rest import BookTickerQuote
from auto_trade.risk.models import PortfolioRiskSnapshot, RiskLimits
from auto_trade.scenario.feasibility_builder import build_execution_feasibility
from auto_trade.scenario.geometry_primitives.structural_target import (
    StructuralTargetPolicy,
    target_reward_fraction,
)
from auto_trade.strategy.models import Side

_FILL_COMPLETE_TOLERANCE = 1e-9
_FEE_EVENT_MODEL_VERSION = "entry-fill-v1"
_PROTECT_EVENT_MODEL_VERSION = "entry-protect-v1"
_EFFECT_OUTBOX_KEY = "effect-outbox"
# 이벤트 축 (2026-07-22). RELEASE 윈도우에서 명목가 정책을 이만큼 축소한다(= 스톱은 그만큼 확대).
# 값은 ``EventWindow.RELEASE`` 주석에 이미 선언돼 있던 Stage-2 설계치(x0.5)를 그대로 쓴다.
_EVENT_RELEASE_SIZE_MULTIPLIER = 0.5
# 뉴스 hazard 축 (2026-07-22) — 결정론적 분류기(observe/news_severity)의 severity 를 같은
# 사이징 레버로 소비한다. 대표님 요구: 뉴스는 "참고"가 아니라 실제 주문에 영향을 줘야 한다.
# CRITICAL(거래소 해킹·익스플로잇·디페그 등) = 0.5, ELEVATED(규제·구조 이슈) = 0.75.
# 방향은 절대 바꾸지 않고 크기만 줄인다 — 헤드라인에서 방향을 추론하는 것은 자신있는 헛소리를
# 만드는 지름길이고, hazard 는 우리를 작게 만들 뿐 가두지 않는다(청산은 이 레버와 무관).
_NEWS_SIZE_MULTIPLIERS = {
    NewsSeverity.CRITICAL: 0.5,
    NewsSeverity.ELEVATED: 0.75,
}
# 매크로 컨텍스트 신선도 상한 — manage 레인의 macro 소비자와 동일(600s).
_EVENT_CONTEXT_MAX_AGE_SECONDS = 600.0

# 변동성 레벨 축 (2026-07-22) — 세 번째 hazard 축. 이벤트(예정된 위험)·뉴스(돌발 위험)에 이어
# "지금 변동성이 자기 이력 대비 어디쯤인가"를 사이징에 반영한다. VIXY 변동률이 이미 risk_score 에
# 들어가지만 그것은 '오늘 얼마나 움직였나'이고, 이 축은 '레짐 자체가 얼마나 험한가'라 다른 정보다.
#
# 임계가 없다: 분위수를 연속 배수로 매핑한다. 중앙값 이하는 전혀 건드리지 않고, 상위로 갈수록만
# 축소한다(축소 전용 — 사이즈를 키우면 뒤집힌 사이징에서 스톱이 좁아져 2026-07-21 휩쏘 실패모드로
# 회귀하므로, POST_VOL x1.3 을 비활성으로 둔 것과 같은 이유다).
#     분위수 0.5(중앙값) -> x1.00   변화 없음
#     분위수 0.75        -> x0.75
#     분위수 1.0(역대최고) -> x0.50   뉴스 CRITICAL 과 같은 최대 축소
# 최대 축소폭을 뉴스 CRITICAL(0.5)과 맞춘 것은 새 상수를 만들지 않기 위해서다 — 자기 이력 최고치의
# 변동성은 CRITICAL 급 위험으로 취급한다는 뜻이고, 두 축의 최악 케이스가 같은 크기를 갖는다.
_VOLATILITY_REGIME_SYMBOL = "^VIX"
_VOLATILITY_MAX_REDUCTION = 0.5


def _volatility_regime_multiplier(context) -> float:
    """Size multiplier from the volatility LEVEL's own-history percentile (1.0 = no effect).

    Returns 1.0 whenever there is NO READING — no store, too little history (the percentile is
    inert until ~a month of observations), a dead feed, or a context that predates this axis. An
    absent reading is never treated as a measured neutral, and the axis simply does not participate.

    Only ``^VIX`` drives this. The 10-year yield is collected and ranked too, but the SIGN of a high
    yield for crypto is genuinely contested (growth repricing vs risk-off), and this codebase's rule
    is that a contested direction stays out of the order path until measured — so it is recorded and
    displayed, not sized on.
    """
    regime = None
    getter = getattr(context, "level_regime", None)
    if callable(getter):
        regime = getter(_VOLATILITY_REGIME_SYMBOL)
    if regime is None:
        return 1.0
    percentile = getattr(regime, "percentile", None)
    if not isinstance(percentile, (int, float)) or not math.isfinite(percentile):
        return 1.0
    above_median = max(0.0, float(percentile) - 0.5)
    return 1.0 - above_median * 2.0 * _VOLATILITY_MAX_REDUCTION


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


_CONSUMING_OUTCOMES = frozenset(
    {
        EntryExecutionOutcome.RISK_DENIED,
        EntryExecutionOutcome.CLAIM_DENIED,
        EntryExecutionOutcome.FILLED,
        EntryExecutionOutcome.PARTIALLY_FILLED,
        EntryExecutionOutcome.ZERO_FILL,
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
            # FRESH: no durable effect for this intent yet. Size (06), prepare (05->06), and
            # claim (07) here — the only place the order is rebuilt, and its digest matches
            # because it was prepared this same tick.
            outcome = self._prepare_and_claim(intent, portfolio, lease, now)
            if outcome is not None:
                return outcome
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
            limits=self._event_scaled_limits(now),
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
        # simulate_aggressive_fill never returns a zero fill (it raises on an empty book),
        # so any residual is a genuine PARTIAL. Record the executed units + their taker fee
        # honestly — a REJECTED zero-fill would delete a real fill (and its fee) from the
        # shadow ledger, starving the calibration loop. Single-shot X6: the remainder is not
        # repeated (X7 repetition is deferred); the partial position is opened and protected.
        complete = fill.unfilled_quantity <= _FILL_COMPLETE_TOLERANCE
        status = (
            ExecutionStatus.FILLED if complete else ExecutionStatus.PARTIALLY_FILLED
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
        )

    def _event_scaled_limits(self, now: datetime) -> RiskLimits:
        """Scale the entry's SIZE POLICY by the macro-event window (이벤트 축 배선, 2026-07-22).

        WHY THIS LEVER. Under the inverted sizing (RiskLimits.target_notional_fraction) the stop is
        ``risk_fraction / target_notional_fraction`` and ``quantity = risk_cash / stop_distance``.
        Scaling ``risk_fraction`` would therefore shrink the STOP and leave the position size
        unchanged — the opposite of the intent. Scaling ``target_notional_fraction`` is the correct
        lever: x0.5 halves the notional AND doubles the stop width, which is exactly what a
        high-volatility release window calls for.

        POLICY (already declared in ``observe/macro_calendar.EventWindow``, previously unwired):
          * RELEASE (D-3h..D+1h) -> x0.5. Never a BLOCK — the doctrine is "발표 당일에만 발동,
            차단이 아니라 CAUTIOUS + 사이즈 축소", so the setup still trades, just smaller and wider.
          * POST_VOL (D+1h..D+7h) -> the enum documents x1.3, deliberately NOT activated here.
            Raising size is a different risk class from lowering it, and under this sizing it would
            also TIGHTEN the stop (x1/1.3) — precisely the whipsaw failure mode fixed on 2026-07-21
            (0.35x-ATR stops, 6% win rate). It stays 1.0 until live evidence justifies it.
          * NONE / no context / stale context -> 1.0 (byte-identical to the pre-event behaviour).

        Fail-soft: any holder/parse fault returns the unscaled limits — an event read must never be
        able to block entries by throwing.
        """
        if self._market_context_holder is None:
            return self._limits
        try:
            # ``latest_within`` applies the staleness bound itself (manage-lane parity): a context
            # older than the macro cadence is not evidence about *now*.
            context = self._market_context_holder.latest_within(
                now, _EVENT_CONTEXT_MAX_AGE_SECONDS
            )
            if context is None:
                return self._limits
            # Two INDEPENDENT hazard axes share one lever. The macro-event axis is scheduled hazard
            # (we know FOMC is at 14:00); the news axis is unscheduled hazard (an exchange just got
            # drained). They can co-occur, and when they do the tape is worse than either alone, so
            # the multipliers COMPOUND rather than one overriding the other. Both only ever shrink.
            multiplier = 1.0
            if context.events.window is EventWindow.RELEASE:
                multiplier *= _EVENT_RELEASE_SIZE_MULTIPLIER
            # Read defensively: the two axes must stay INDEPENDENT. Reading the news field directly
            # would let a context that predates the news lane (or any news-side fault) raise inside
            # the shared try and silently disable the EVENT scaling as collateral damage — one axis
            # must never be able to switch the other off. Absent field = NONE = no news effect.
            severity = getattr(context, "news_severity", NewsSeverity.NONE)
            multiplier *= _NEWS_SIZE_MULTIPLIERS.get(severity, 1.0)
            multiplier *= _volatility_regime_multiplier(context)
            if multiplier >= 1.0:
                return self._limits
            scaled = self._limits.target_notional_fraction * multiplier
            if not math.isfinite(scaled) or scaled <= 0:
                return self._limits
            return replace(self._limits, target_notional_fraction=scaled)
        except Exception:  # noqa: BLE001 — an event read must never deny an otherwise-valid entry
            return self._limits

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
