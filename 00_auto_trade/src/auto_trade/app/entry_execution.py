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
  * BUDGET_HELD   — the ONE 06 deny reason that is a TIMING fact rather than a verdict on the
    setup (``size_below_economic_floor``: the caps left this leg a crumb of its intended risk
    THIS tick). The deny is recorded exactly as any other, but the intent is NOT consumed —
    consuming it would retire the leg (``LegState.RISK_DENIED`` is terminal), which is what
    makes the floor a setup loss instead of the delay 06 documents it as. Bounded by the same
    consecutive-hold cap as BAND_DRIFTED (shared streak counter), so it can never wait forever.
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

import hashlib
import json
import logging
import math
import time
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Callable, Optional, Protocol, Tuple

from auto_trade.app.entry_service import (
    EntryPreparationAction,
    EntryPreparationService,
    _client_order_id,
)
from auto_trade.app.execution_capture import ExecutionCapture
from auto_trade.app.types import PhaseStopwatch
from auto_trade.app.ports import PortfolioSnapshotPort
from auto_trade.entry.execution_policy import (
    DEFAULT_PASSIVE_MAX_WAIT_SECONDS,
    DEFAULT_PASSIVE_MIN_SPREAD_BPS,
    EntryExecutionCostInputs,
    EntryExecutionPlan,
    EntryExecutionRoute,
    entry_region_verdict,
    resolve_entry_execution,
)
from auto_trade.execution_costs import (
    PassiveFillStatistics,
)
from auto_trade.entry.lifecycle import EntryEventType, LegState
from auto_trade.entry.models import EntryIntent, target_near_edge
from auto_trade.entry.premise import (
    is_premise_refusal,
    observable_conditions,
    premise_refusal,
    premise_refusal_within,
    unwrap_reason,
)
from auto_trade.structure.book import build_level_book
from auto_trade.structure.config import LevelConfig
from auto_trade.setup.geometry_primitives.structural_target import (
    StructuralTargetPolicy,
)
from auto_trade.execution.approval import ApprovalContext
from auto_trade.execution.lifecycle import (
    ExecutionEvent,
    ExecutionProjection,
    ExecutionStatus,
)
from auto_trade.execution.models import (
    ApprovedOrder,
    ManagementApproval,
    OrderAction,
    PositionRef,
    build_protective_order,
)
from auto_trade.execution.protection import plan_protection, protection_ack_event
from auto_trade.execution.queue_model import open_passive_state
from auto_trade.execution.passive_measurement import (
    PASSIVE_MEASUREMENT_MODEL_VERSION,
    PassiveMeasurementSpec,
)
from auto_trade.execution.shadow import (
    ShadowBook,
    ShadowLevel,
    simulate_aggressive_fill,
)
from auto_trade.storage.effect_store import (
    EntrySetupTerminalConflict,
    EffectState,
    KillReTripConflict,
    PassiveConflictResolutionAction,
    PassiveOrderRow,
    PositionMarker,
    ReleasedReservationConflict,
    SqliteEffectStore,
    position_identity,
)
from auto_trade.storage.ownership import OwnerLease
from auto_trade.storage.passive_measurement_store import SqlitePassiveMeasurementStore
from auto_trade.research.learn.effective_n import passive_fill_statistics
from auto_trade.research.learn.capture_completeness import SqliteCaptureCompletenessManifest
from auto_trade.research.learn.excursion_stats import coefficient_evidence
from auto_trade.storage.scenario_store import (
    EntryDeclarationInvalid,
    EntryPremiseContext,
    SqliteScenarioStore,
)
from auto_trade.position.charter import (
    CharterBook,
    charter_digest,
    resolve_management_charter,
    serialize_charter,
)
from auto_trade.market_data.event_window import (
    EVENT_WINDOW_MAX_AGE_SECONDS,
    EventWindowFact,
)
from auto_trade.market_data.models import OrderBookSnapshot, Timeframe
from auto_trade.market_data.sources.binance_rest import BookTickerQuote
from auto_trade.risk.hazard_sizing_policy import (
    apply_size_multiplier,
    event_size_multiplier,
    hazard_size_multiplier,
)
from auto_trade.risk.liquidation import (
    isolated_stop_leverage_cap,
    projected_liquidation_price,
)
from auto_trade.risk.models import PortfolioRiskSnapshot, RiskLimits
from auto_trade.risk.joint_allocation import AllocationBinding
from auto_trade.risk.sizing import active_symbol_exposure, available_margin_at_fill
from auto_trade.risk.units import fill_risk_drift, risk_geometry
from auto_trade.risk.economic_geometry import (
    DEFAULT_ENTRY_GEOMETRY_POLICY,
    EntryGeometryPolicy,
    GeometryVerdict,
    planning_stop_distance,
    sizing_risk_per_unit,
    solve_economic_geometry,
)
from auto_trade.setup.feasibility_builder import build_execution_feasibility
from auto_trade.setup.models import EntryExecutionPreference, LegRole
from auto_trade.strategies.models import Side

logger = logging.getLogger(__name__)

_FILL_COMPLETE_TOLERANCE = 1e-9
#: 증거금 비교의 부동소수 여유(quote). 명목가/레버리지 나눗셈 오차만 흡수한다 — 정책 여유가
#: 아니므로 자원 판정을 실질적으로 넓히지 않는다.
_MARGIN_TOLERANCE = 1e-9
_FEE_EVENT_MODEL_VERSION = "entry-fill-v1"
_PROTECT_EVENT_MODEL_VERSION = "entry-protect-v1"
# maker E: passive(resting) 진입 lane 의 이벤트 축 — X6 의 3필드 스킴("entry-fill-v1|coid|
# status")은 반복 partial 에서 같은 id·다른 digest 로 충돌한다(깨지는 계약 6). passive 는
# source_sequence 를 id 에 편입한 4필드 스킴을 쓴다(durable seq 에서 결정론 재구성 —
# crash-replay converge). taker X6 스킴은 그대로 둔다(기본 경로 byte-identical).
_PASSIVE_EVENT_MODEL_VERSION = "entry-passive-v1"
_EFFECT_OUTBOX_KEY = "effect-outbox"
# 매크로 컨텍스트 신선도 상한 — manage 레인의 macro 소비자와 동일(600s). 이벤트 축의 상한과 같은
# 상수를 공유한다(observe/event_window SSOT): 두 축이 서로 다른 "현재"를 쓰면 같은 tick 에서 한 축은
# 유효하고 다른 축은 무효인 조합이 조용히 생긴다.
_EVENT_CONTEXT_MAX_AGE_SECONDS = EVENT_WINDOW_MAX_AGE_SECONDS


def _adverse_top_of_book(quote, side: Side) -> Optional[float]:
    """The price a taker on ``side`` would ACTUALLY pay right now — 06 의 E-4 사이징 좌표.

    LONG lifts the ask, SHORT hits the bid. Returns ``None`` for a degenerate quote
    (non-finite / non-positive / crossed), where 06 falls back to its own E-1 band far-edge
    coordinate — the conservative lower bound it would have used anyway, never a relaxation.
    The latency projection is deliberately NOT applied here (see the ``sizing_reference`` note
    in ``risk/engine``): leaving that few-bps residual outside the budget is what keeps
    ``fill_risk_drift`` a live measurement instead of a constant 1.0.
    """
    try:
        bid = float(quote.bid_price)
        ask = float(quote.ask_price)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(bid) or not math.isfinite(ask) or bid <= 0 or ask <= bid:
        return None
    return ask if side is Side.LONG else bid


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


#: E-2 (2026-09-03 라이브 부검) — BAND_DRIFTED 를 연속 몇 틱까지 보류할지. entry tick 은
#: 5s 주기이므로 3 = 약 15초: 밴드가 그만큼 비어 있으면 트리거 관측이 이미 낡았다고 보고
#: intent 를 은퇴시켜 심볼을 놓아준다(그 전에는 intent TTL 15분 = 180 틱까지 점유했다).
#: 3 은 "한 번의 호가 흔들림은 보류, 지속된 이탈은 은퇴"의 최소 구간이다 — 1 이면 보류
#: 계약(07-28) 자체가 사라지고, 크면 다시 심볼 기아로 돌아간다. 다이얼 =
#: ``entry.band_drift_max_holds``.
DEFAULT_BAND_DRIFT_MAX_HOLDS: int = 3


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
    # BAND_DRIFTED (2026-08-04, SYSTEM_AUDIT 05-4/07-4 채택) — the live top-of-book's AGGRESSIVE
    # price (the side we would actually pay) sits OUTSIDE the intent's entry band at execution
    # time. The watcher confirmed inside the band seconds ago, but the watch->entry gap is real
    # and a taker fill walks the live book wherever it is — the 07-28 incident filled ABOVE its
    # own band top with nothing in the way. RETRYABLE, NOT consumed: price may come back while the
    # leg is alive; if it does not, invalidation/TTL owns the death (the same "delay, never skip"
    # stance as the watcher's cooloff).
    BAND_DRIFTED = "band_drifted"
    # BAND_DRIFT_EXPIRED (E-2, 2026-09-03 라이브 부검) — BAND_DRIFTED 가 연속으로
    # ``band_drift_max_holds`` 회 쌓인 intent 의 종착. 보류는 "지연하되 건너뛰지 않는다"
    # 계약이지 무한 대기가 아니다: 밴드가 그만큼 오래 비어 있으면 그 트리거 관측은 이미
    # 낡았고, 그동안 이 intent 는 04 기회 게이트에서 자기 심볼을 TTL(15분) 내내 점유해
    # 다른 시나리오를 전부 defer 시킨다. 실측(2026-09-03 v3_runtime.log 시각인장 구간
    # 587 hold-tick): streak 7 개가 전부였고 개별 streak 177·174·169·55 틱 = intent TTL
    # 을 통째로 채웠다. 3-틱 상한이면 그 점유 틱의 96.8% 가 사라진다.
    # ⚠️ 창(window)이 다른 두 숫자다(quant REFUTE S2-2 화해): 여기의 **587** 은 시각인장이
    # 붙은 구간만 센 것이고, ``app/opportunity_gate`` 주석의 **1,176** 은 같은 날 감사 시점의
    # **로그 전체**를 센 것이다. 서로 모순이 아니라 부분집합 관계이며, 어느 쪽도 "고친 뒤"의
    # 값이 아니다(효과는 상한 배선 후 재측정 대상).
    # CONSUMED — 그리고 이 소비는 **이 레그의 종료**다(quant REFUTE S2-2 문구 정직화, 2026-09-03):
    # ``LegState.EXPIRED`` 는 터미널이라(``entry/lifecycle.py`` 의 terminal 집합) watcher 의
    # ARMED->트리거 경로로 "되돌아가지" 않는다. 실제 트레이드오프는 이것이다 — **약 15초(3틱)
    # 동안 mid 가 선언 영역 밖이면 이 레그는 종료되고, 셋업은 04 가 다음 스캔에서 다시
    # materialize 해야 살아난다**(그 재-materialize 가 "신호를 잃지 않는다"의 근거이며,
    # 그때는 새 관측·새 좌표로 새 intent 가 발급된다). 그 대가로 심볼이 즉시 풀린다.
    BAND_DRIFT_EXPIRED = "band_drift_expired"
    # BUDGET_HELD (B6 F-3, 2026-09-03) — 06 이 ``size_below_economic_floor`` **단독**으로 거부한
    # 틱. 이 사유는 셋업 판정이 아니라 **그 틱의 예산 상태**(캡들이 남긴 부스러기로는 경제적
    # 사이즈가 안 나옴)라 06 스스로 "retryable 여부는 진입 레인 계약"이라고 명시한다
    # (``risk/models.RiskLimits.min_size_fraction_of_intent``). 종전 RISK_DENIED 경로로 받으면
    # ``_resolve_zero_exposure_intent`` 가 레그를 ``LegState.RISK_DENIED`` 터미널로 닫아 "재시도"
    # 전제가 거짓이 된다. RETRYABLE, NOT consumed — 대신 BAND_DRIFTED 와 **같은 streak 카운터**를
    # 써서 무한 보류를 막는다. 다른 사유가 하나라도 섞이면 종전대로 RISK_DENIED(소비).
    BUDGET_HELD = "budget_held"
    # BUDGET_HELD 가 연속 상한에 닿았을 때의 종착. band-drift 은퇴와 **분리된 라벨**이다:
    # 두 보류는 원인이 다르고(시장 위치 vs 예산 고갈) 그 비율이 각 다이얼의 유일한 증거라,
    # 한 통에 합치면 센서스가 오염된다(§3-N③).
    BUDGET_HELD_EXPIRED = "budget_held_expired"
    # RESTING (maker E) — a passive maker entry is durably accepted (NEW / partial working) and
    # keeps observing the tape. NOT consumed: the intent is the drive's only recovery material
    # (band/invalidation/payoff coordinates) and is preserved from the reaper by the
    # working-passive preserve-set until the order reaches a terminal disposition.
    RESTING = "resting"


_CONSUMING_OUTCOMES = frozenset(
    {
        EntryExecutionOutcome.RISK_DENIED,
        EntryExecutionOutcome.CLAIM_DENIED,
        EntryExecutionOutcome.FILLED,
        EntryExecutionOutcome.PARTIALLY_FILLED,
        EntryExecutionOutcome.ZERO_FILL,
        EntryExecutionOutcome.BAND_DRIFT_EXPIRED,
        EntryExecutionOutcome.BUDGET_HELD_EXPIRED,
    }
)

#: B6 F-3: the RETRYABLE hold outcomes and the terminal each retires to. ONE streak counter serves
#: both (a leg that alternates "band drifted" / "budget crumb" is still a leg that has not entered),
#: and the cap is the single ``entry.band_drift_max_holds`` dial — its name predates this second
#: hold class; the number it bounds is "consecutive ticks this intent held without entering".
_HOLD_OUTCOME_EXPIRY = {
    EntryExecutionOutcome.BAND_DRIFTED: EntryExecutionOutcome.BAND_DRIFT_EXPIRED,
    EntryExecutionOutcome.BUDGET_HELD: EntryExecutionOutcome.BUDGET_HELD_EXPIRED,
}

#: 06's economic size-floor deny (``risk/sizing._traced(... "size_below_economic_floor")``). Held,
#: not consumed, when it is the ONLY reason — see :class:`EntryExecutionOutcome.BUDGET_HELD`.
_ECONOMIC_FLOOR_DENY_REASON = "size_below_economic_floor"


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
    # 05-4/07-4 밴드 재확인 가드 카운터 — additive default 0(기존 생성자·테스트 무영향).
    band_drifted: int = 0
    # E-2: 연속 보류 상한에 걸려 EXPIRED 로 은퇴한 intent 수(소비됨) — additive default 0.
    band_drift_expired: int = 0
    # B6 F-3: 06 의 경제적 사이즈 바닥 단독 거부로 **보류**된 intent 수(비소비) — additive default 0.
    budget_held: int = 0
    # B6 F-3: 그 보류가 연속 상한에 닿아 EXPIRED 로 은퇴한 수(소비됨) — band-drift 은퇴와 분리.
    budget_held_expired: int = 0
    # maker E: 이번 tick 종료 시점에 resting(NEW/partial working) 상태로 남은 passive 진입 수
    # — additive default 0(기존 생성자·테스트 무영향).
    resting: int = 0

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


#: Cancellation reasons whose decision rests on a DURABLE guard read rather than on the tick's
#: own market observation, so the tape cutoff must follow the execution knowledge clock instead of
#: the tick start. Premise refusals join them through :func:`is_premise_refusal` (astra A7b S0).
_DECLARATION_CANCEL_REASONS = frozenset(
    {
        "intent_semantic_stale",
        "entry_declaration_unsealed",
        "entry_declaration_clock_stale",
        "entry_declaration_invalid",
    }
)


#: EXPLICIT classification table (astra A7c): bare reason -> durable leg terminal. Every
#: reason this lane produces for a zero-exposure terminal is listed, so classification does
#: not depend on which letters a string happens to contain. ``passive_<venue terminal>`` and
#: ``canceled:<reason>`` composites are decomposed by ``entry/premise.unwrap_reason`` before
#: the lookup, which is why the venue terminals appear here in their BARE form.
_REASON_EVENT_KINDS = {
    "intent_invalidated": EntryEventType.INVALIDATED,
    "intent_expired": EntryEventType.EXPIRED,
    "expired": EntryEventType.EXPIRED,
    "entry_boundary_breached_unconfirmed": EntryEventType.RISK_DENIED,
    "intent_risk_denied": EntryEventType.RISK_DENIED,
    "intent_semantic_stale": EntryEventType.RISK_DENIED,
    "entry_declaration_unsealed": EntryEventType.RISK_DENIED,
    "entry_declaration_clock_stale": EntryEventType.RISK_DENIED,
    "entry_declaration_invalid": EntryEventType.RISK_DENIED,
    "kill_entries": EntryEventType.RISK_DENIED,
    "reservation_released": EntryEventType.RISK_DENIED,
    "reservation_expired": EntryEventType.RISK_DENIED,
    "reservation_expiry_missing": EntryEventType.RISK_DENIED,
    # The fill-time gates (astra A7d §5 enumerated the reachable producers). All are RISK denials:
    # 06's ceiling, the approved geometry, or the declared band refusing the fill in front of us.
    "entry_fill_reallocation_required": EntryEventType.RISK_DENIED,
    "entry_fill_allocation_unreadable": EntryEventType.RISK_DENIED,
    "entry_fill_allocation_unfit": EntryEventType.RISK_DENIED,
    "entry_fill_crosses_approved_stop": EntryEventType.RISK_DENIED,
    "entry_risk_budget_unreadable_at_fill": EntryEventType.RISK_DENIED,
    "entry_geometry_invalid_at_fill": EntryEventType.RISK_DENIED,
    "entry_band_departed_at_fill": EntryEventType.RISK_DENIED,
    "entry_authority_advanced": EntryEventType.RISK_DENIED,
    "kill_epoch_changed": EntryEventType.RISK_DENIED,
    "intent_rejected": EntryEventType.RISK_DENIED,
    "intent_cancelled": EntryEventType.RISK_DENIED,
    # Maker-lane terminals, in their BARE form (``passive_`` is stripped before the lookup).
    "initial_cost_benchmark_unavailable": EntryEventType.RISK_DENIED,
    "wait_loss_exceeded_budget": EntryEventType.RISK_DENIED,
    "requested": EntryEventType.RISK_DENIED,
    "unknown": EntryEventType.RISK_DENIED,
}

#: Reason FAMILIES whose tail is free text and therefore cannot be enumerated (astra A7d §5): the
#: campaign ledger's refusals, the exposure re-check (which interpolates a sentence, and for
#: ``exposure recheck: <exception>`` an arbitrary exception message), and the recovered-fill
#: rejection. Every one of them is a PERMISSION denial, so the family is classified rather than
#: each member. This is not cosmetic: an exception text containing the word "expired" would
#: otherwise reach the substring fallback and be journalled as a structural EXPIRY.
_REASON_EVENT_PREFIXES = (
    ("campaign_", EntryEventType.RISK_DENIED),
    ("exposure ", EntryEventType.RISK_DENIED),
    ("exposure_", EntryEventType.RISK_DENIED),
    ("recovered_fill_rejected:", EntryEventType.RISK_DENIED),
)


def refusal_event_kind(reason: Optional[str]) -> EntryEventType:
    """The zero-exposure terminal a refusal reason maps to — ONE classifier for every lane.

    Placed at module scope, keyed on the reason's own KIND, because the pending lane used to
    decide this with ``"invalidat" in reason`` / ``"expir" in reason``. That substring test is
    fine for the two legacy causes it was written for and wrong for anything that merely
    contains those letters: ``premise_invalidated:persistent:regime:trend->range`` matched it,
    so a premise cancellation was journalled as a STRUCTURAL closed-bar INVALIDATED while the
    fresh lane recorded the identical cause as RISK_DENIED (astra A7 S1, reproduced end to end).

    A premise refusal is a PERMISSION denial, not a structural fact — the same class as the
    declaration withdrawal and the unconfirmed-boundary breach — so it maps to RISK_DENIED.
    The WRAPPED form counts too (astra A7b S1): a crash between the cancel commit and the
    scenario resolve replays the verdict as ``passive_canceled:premise_invalidated:...``.

    ORDER, and why (astra A7c rejected the earlier "typed mapping" claim because the substring
    branches were still doing the work):
      1. the declared wrappers are stripped (``entry/premise.unwrap_reason``);
      2. a premise verdict is recognised by PREFIX;
      3. every other reason this lane produces is looked up in :data:`_REASON_EVENT_KINDS`;
      4. free-text FAMILIES (campaign / exposure / recovered-fill) match by prefix;
      5. only an UNLISTED reason falls through to the legacy substring rule.

    Step 5 is kept on purpose rather than deleted. The table is this lane's reasons; a reason
    minted elsewhere (or by a future branch) would otherwise silently become RISK_DENIED, and
    an unrelated cause that legitimately contains "invalidat"/"expir" must keep the class it
    has had all along. Steps 2-4 mean the fallback can no longer reach a premise verdict, any reason
    this lane produces, or any campaign/exposure family text — which is the whole defect.
    """
    if reason is None:
        return EntryEventType.RISK_DENIED
    bare = unwrap_reason(reason) or reason
    if is_premise_refusal(bare):
        return EntryEventType.RISK_DENIED
    known = _REASON_EVENT_KINDS.get(bare)
    if known is not None:
        return known
    for prefix, kind in _REASON_EVENT_PREFIXES:
        if bare.startswith(prefix):
            return kind
    if "invalidat" in bare:
        return EntryEventType.INVALIDATED
    if "expir" in bare:
        return EntryEventType.EXPIRED
    return EntryEventType.RISK_DENIED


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
        # U3e: the level-book recipe the SCAN lane used, so the structure premise axis measures
        # the same book the materializer would. ``None`` = the axis is UNOBSERVED and this lane
        # behaves exactly as it did before (no structure refusal can be produced).
        level_config: Optional[LevelConfig] = None,
        structural_target_policy: Optional[StructuralTargetPolicy] = None,
        # S1 charter book: the 08 constants a position's charter normalizes, supplied by the
        # composition root (the one place that already owns ``ManageConfigs``). ``None`` = no charter
        # is resolved at all, which is the legacy state and byte-identical behaviour — the degenerate
        # arm of the identity check, not a dormant flag.
        charter_book: Optional[CharterBook] = None,
        # M-C 유동 관리 계수 소스 (``learn/excursion_stats.SqlitePositionExcursionStore``). READ-ONLY
        # 소비: ``coefficient_for(...)`` 하나만 호출하고 이 레인은 학습 DB 에 아무것도 쓰지 않는다.
        # ``None`` = 계수 없음 = ``kind_sample_count`` 0 = book 값 그대로(슬라이스 이전과
        # byte-identical). 미배선 상태이지 dormant 토글이 아니다.
        management_coefficient_source=None,
        # S07 (R4 §2-c): reader for the CURRENT published joint allocation, used only to detect
        # that a partial fill's allocation has been REPLACED. INJECTED, never a module global — a
        # replay run must not compare against the allocation another run published (S07 검수,
        # Codex ② / safety F8). ``None`` = no current allocation is knowable, and the re-check then
        # treats an approved binding as replaced (fail-closed: the residual re-competes).
        allocation_binding_reader=None,
        lease_owner_id: str,
        taker_fee_rate: float,
        latency_adverse_move_bps: float,
        # S03: reclaim 진입 허용영역의 원단 스팬을 소유한 기하 정책(등록 다이얼
        # ``entry.reclaim_region_span_mult``). 이 파이프라인의 pre-claim 게이트·체결 fence·06 이
        # **같은 객체**를 읽어야 세 지점이 같은 영역을 잰다 — 구 코드는 강등 예정이던
        # ``RiskLimits.max_fill_risk_drift`` 를 빌려 써서 다이얼 강등이 영역을 조용히 바꿨다.
        geometry_policy: EntryGeometryPolicy = DEFAULT_ENTRY_GEOMETRY_POLICY,
        # maker E resolver 다이얼 2종 — 기본값은 resolver consumer(entry/execution_policy)가
        # 소유. 로스터 전 무기가 AGGRESSIVE_REQUIRED 기본이라 이 값들은 PASSIVE 선언 무기가
        # 생기기 전까지 어떤 판정에도 닿지 않는다(byte-identical).
        passive_max_wait_seconds: float = DEFAULT_PASSIVE_MAX_WAIT_SECONDS,
        passive_min_spread_bps: float = DEFAULT_PASSIVE_MIN_SPREAD_BPS,
        # maker E: passive delta fill 의 수수료율. 미명시 시 store 폴백이 taker 요율로 조용히
        # 과금하므로(app/fees — silent fee 왜곡) passive lane 은 fee_quote 를 항상 명시 계산
        # 한다. 기본값은 fees.py 의 문서화된 VIP0 maker 요율(consumer-side default 규약) —
        # bootstrap 은 config-resolve 값으로 덮는다.
        maker_fee_rate: float = 0.0002,
        # S12: 총비용 비교의 maker 항(체결확률·역선택·대기손실)을 **원장에서** 읽어 오는
        # 소스. ``(symbol, now) -> PassiveFillStatistics | None`` 이고 ``None`` 은 표본
        # 미달(=미측정)이라 그 tick 의 판정은 taker 다. 주입식인 이유는 resolver 를 순수하게
        # 유지하기 위해서다 — 이 파이프라인이 I/O 를 하고 resolver 는 값만 받는다.
        # ``None`` 소스 = 비교 입력 없음 = 현행 taker(=로스터 기본값과 byte-identical).
        passive_statistics_source: Optional[
            Callable[[str, datetime], Optional[PassiveFillStatistics]]
        ] = None,
        passive_measurement_store: Optional[SqlitePassiveMeasurementStore] = None,
        knowledge_clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
        # X7 취소크레딧 비율(open_passive_state 입력) — 0.0 = 보수 기본(앞선 큐 전량 실존
        # 가정). 다이얼 = execution.passive_cancellation_credit_ratio.
        passive_cancellation_credit_ratio: float = 0.0,
        # E-2 다이얼 — BAND_DRIFTED 연속 보류 상한. 기본값은 consumer(이 모듈)가 소유하고
        # ``entry.band_drift_max_holds`` 로 덮는다(composition root 가 주입).
        band_drift_max_holds: int = DEFAULT_BAND_DRIFT_MAX_HOLDS,
        depth_limit: int = 100,
        lease_ttl: timedelta = timedelta(seconds=60),
        feasibility_ttl: timedelta = timedelta(seconds=30),
        protection_expiry: timedelta = timedelta(minutes=5),
        capture_manifest: Optional[SqliteCaptureCompletenessManifest] = None,
    ) -> None:
        self._allocation_binding_reader = allocation_binding_reader
        if not lease_owner_id.strip():
            raise ValueError("lease_owner_id must be non-empty")
        # Execution economics are venue/config truths, not this module's to invent — they
        # are required injections (the caller sources them from config), never defaulted.
        if not math.isfinite(taker_fee_rate) or not 0 <= taker_fee_rate < 1:
            raise ValueError("taker_fee_rate must be in [0, 1)")
        if not math.isfinite(latency_adverse_move_bps) or latency_adverse_move_bps < 0:
            raise ValueError("latency_adverse_move_bps must be finite and non-negative")
        if not math.isfinite(passive_max_wait_seconds) or passive_max_wait_seconds <= 0:
            raise ValueError("passive_max_wait_seconds must be finite and positive")
        if not math.isfinite(passive_min_spread_bps) or passive_min_spread_bps < 0:
            raise ValueError("passive_min_spread_bps must be finite and non-negative")
        if not math.isfinite(maker_fee_rate) or not 0 <= maker_fee_rate < 1:
            raise ValueError("maker_fee_rate must be in [0, 1)")
        if (
            not math.isfinite(passive_cancellation_credit_ratio)
            or not 0 <= passive_cancellation_credit_ratio < 1
        ):
            raise ValueError("passive_cancellation_credit_ratio must be in [0, 1)")
        if depth_limit < 1:
            raise ValueError("depth_limit must be positive")
        # 1 이 하한이다: 0 은 "밴드 밖이면 즉시 포기"라 보류 계약 자체를 없애고, 음수/비정수는
        # 조용히 무한 보류로 되돌아간다 — 둘 다 fail-closed 로 거부한다(다이얼 무발동 금지).
        if (
            isinstance(band_drift_max_holds, bool)
            or not isinstance(band_drift_max_holds, int)
            or band_drift_max_holds < 1
        ):
            # ``True`` is an ``int`` subclass equal to 1 — a JSON/YAML boolean dial would silently
            # become "one hold then retire" (nemotron REFUTE S2); reject it like the other dials do.
            raise ValueError("band_drift_max_holds must be an int >= 1")
        for name, value in (
            ("lease_ttl", lease_ttl),
            ("feasibility_ttl", feasibility_ttl),
            ("protection_expiry", protection_expiry),
        ):
            if value.total_seconds() <= 0:
                raise ValueError(f"{name} must be positive")
        self._scenario_store = scenario_store
        self._effect_store = effect_store
        self._execution_capture = ExecutionCapture(
            capture_manifest,
            source_path=(effect_store.capture_source_path if capture_manifest is not None else ""),
            source_store=(effect_store.capture_source_store if capture_manifest is not None else ""),
            worker="entry-execution",
            filled_quantity_reader=lambda client_order_id: effect_store.read_projection(
                client_order_id
            ).cumulative_filled_quantity,
            fill_event_exists_reader=effect_store.has_shadow_fill_event,
        )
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
        self._level_config = level_config
        self._structural_target_policy = structural_target_policy
        if charter_book is not None and not isinstance(charter_book, CharterBook):
            raise TypeError("charter_book must be a CharterBook or None")
        self._charter_book = charter_book
        self._management_coefficient_source = management_coefficient_source
        self._lease_owner_id = lease_owner_id.strip()
        self._geometry_policy = geometry_policy
        self._taker_fee_rate = taker_fee_rate
        self._latency_adverse_move_bps = latency_adverse_move_bps
        self._passive_max_wait_seconds = passive_max_wait_seconds
        self._passive_min_spread_bps = passive_min_spread_bps
        self._maker_fee_rate = maker_fee_rate
        self._passive_statistics_source = passive_statistics_source
        self._passive_measurement_store = passive_measurement_store
        self._knowledge_clock = knowledge_clock
        self._passive_cancellation_credit_ratio = passive_cancellation_credit_ratio
        self._band_drift_max_holds = band_drift_max_holds
        # intent_id -> 연속 보류 횟수(BAND_DRIFTED + BUDGET_HELD 공유 — B6 F-3). PROCESS-LOCAL 이고
        # durable 하지 않다: 재기동이 이 카운터를 0 으로 되돌리면 보류가 한 바퀴 더 돌 뿐이고
        # (기존 거동 방향), 반대로 durable 로 만들면 스토어 스키마와 재시도 의미론을 함께 사야
        # 한다. 매 tick READY 집합으로 prune 하므로 은퇴한 intent 의 키는 남지 않는다.
        self._hold_streaks: dict[str, int] = {}
        # intent_id -> the last decision clock at which ALL THREE premises were re-verified
        # (astra A7 ⑥). A CACHE OF THE DURABLE COLUMN, not an independent truth (astra A7c S0):
        # it is seeded from ``scenario_store.read_premise_revalidation`` on the first touch of
        # each intent in this process and thereafter never allowed to fall below it.
        self._premise_revalidated: dict[str, datetime] = {}
        # intent ids whose durable refresh this process has already reconciled with the cache.
        # Bounds the read to once per intent per process on the hot path; the CANCEL path reads
        # durably every time regardless, because that is where the floor becomes a tape cutoff.
        self._premise_durable_seen: set[str] = set()
        # This tick's pending durable refreshes, flushed in ONE transaction at the end of the
        # tick (astra A7d §7). Cleared by the flush, so a crash mid-tick simply loses a refresh
        # — which costs nothing: the cache/durable floor only ever moves forward.
        self._premise_refresh_pending: dict[str, datetime] = {}
        # intent_id -> the durable floor a retreat was already reported against, so a retreat
        # that persists over many ticks is logged ONCE rather than every 5 seconds.
        self._premise_retreat_logged: dict[str, datetime] = {}
        self._depth_limit = depth_limit
        self._lease_ttl = lease_ttl
        self._feasibility_ttl = feasibility_ttl
        self._protection_expiry = protection_expiry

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
            self._execution_capture.fail(capture, stage="entry_execution_source_write_failed")
            raise
        self._execution_capture.reconcile(capture)
        return result

    def run_once(self, now: datetime) -> EntryExecutionReport:
        # 결함 B 는 manage 만의 병이 아니다 — entry 본체도 라이브에서 2.70s·4.09s 로 실측됐고
        # (2026-09-03 slow-op WARN), 네 레인은 같은 단일 reducer 스레드를 공유한다. 한 레인만
        # 계측하면 원인이 다른 레인일 때 이 로그는 아무 숫자도 내지 않는다(§3-K · quant REFUTE
        # S2-3). ``finally`` 소유 = 예외로 끝난 틱도 내역을 남긴다(S1-1).
        phases = PhaseStopwatch("entry", logger)
        try:
            return self._run_once(now, phases)
        finally:
            phases.log_if_slow()

    def _run_once(
        self, now: datetime, phases: PhaseStopwatch
    ) -> EntryExecutionReport:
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
        # maker E: fill 0 인 resting maker 는 protection debt 가 없어 원 보존집합에 안 걸린다
        # — intent 는 drive 의 유일한 복구 재료이므로 미정산 passive effect의
        # intent도 reservation 잔여가 정산될 때까지 보존한다.
        # Discover terminal recovery convergence before the scenario reaper can remove its
        # CONSUMED intent. The store also accepts an already-reaped intent only when every
        # durable economic projection below proves convergence, so deployments that crashed
        # in the old reap-before-discovery ordering can heal on their next tick.
        phases.mark("recovery_scan")
        recovery_finalizations = (
            self._effect_store.passive_recoveries_ready_to_finalize()
        )
        protected_intent_ids = (
            self._effect_store.intent_ids_with_protection_debt()
            | self._effect_store.intent_ids_with_unsettled_passive()
            # A denial whose reason never reached the leg is UNFINISHED WORK, not a stale
            # intent (astra A7d S1): the reaper would otherwise re-label a premise cancellation
            # as an EXPIRY whenever the crash outlived the intent's TTL. Held for exactly one
            # tick — the drive path below records the durable disposition and retires it.
            | self._effect_store.intent_ids_with_unfinished_denial()
        )
        phases.mark("intent_reap")
        reaped = self._scenario_store.reap_intents(
            now, protected_intent_ids=protected_intent_ids
        )
        self._effect_store.reap_expired_reservations(now)
        phases.mark("ready_read")
        intents = self._scenario_store.read_ready_intents()
        # 이번 tick 의 READY 집합 밖 키는 은퇴/체결된 intent 의 잔재다 — streak 상태가
        # 프로세스 수명 동안 누적되지 않도록 여기서 잘라낸다.
        live_intent_ids = {intent.intent_id for intent in intents}
        for stale_id in tuple(self._hold_streaks):
            if stale_id not in live_intent_ids:
                del self._hold_streaks[stale_id]
        for stale_id in tuple(self._premise_revalidated):
            if stale_id not in live_intent_ids:
                del self._premise_revalidated[stale_id]
        for stale_id in tuple(self._premise_retreat_logged):
            if stale_id not in live_intent_ids:
                del self._premise_retreat_logged[stale_id]
        self._premise_durable_seen &= live_intent_ids
        if not intents and not recovery_finalizations:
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
        phases.mark("lease_acquire")
        phases.note_units(len(intents))
        lease = self._lease_store.acquire(
            _EFFECT_OUTBOX_KEY, self._lease_owner_id, now, self._lease_ttl
        )

        tally = {outcome: 0 for outcome in EntryExecutionOutcome}
        errors: list[Tuple[str, str]] = []
        # A terminal recovery can crash after its normal lifecycle settlement consumed the
        # intent but before the resolution outcome was finalized. Such a command is no longer
        # reachable through ``read_ready_intents``; finish it from durable convergence facts
        # under the same fence before processing new intents.
        phases.mark("recovery_finalize")
        for command_id in recovery_finalizations:
            try:
                self._effect_store.finalize_passive_conflict_recovery(
                    command_id, lease=lease, now=now
                )
            except Exception as exc:  # isolated like one intent; block remains fail-closed
                errors.append(
                    (f"passive-resolution:{command_id}", f"{type(exc).__name__}: {exc}")
                )
        for intent in intents:
            try:
                phases.mark("portfolio_read")
                portfolio = self._portfolio_port.current(now)
                phases.mark("process_intent")
                outcome = self._process_intent(intent, portfolio, lease, now)
                outcome = self._settle_hold_streak(intent, outcome, now)
                tally[outcome] += 1
            except Exception as exc:  # per-intent isolation — never abort the tick
                errors.append((intent.intent_id, f"{type(exc).__name__}: {exc}"))

        # ONE writer lock for every premise refresh this tick decided (astra A7d §7).
        self._flush_premise_refreshes()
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
            band_drifted=tally[EntryExecutionOutcome.BAND_DRIFTED],
            band_drift_expired=tally[EntryExecutionOutcome.BAND_DRIFT_EXPIRED],
            budget_held=tally[EntryExecutionOutcome.BUDGET_HELD],
            budget_held_expired=tally[EntryExecutionOutcome.BUDGET_HELD_EXPIRED],
            resting=tally[EntryExecutionOutcome.RESTING],
        )

    def _settle_hold_streak(
        self,
        intent: EntryIntent,
        outcome: EntryExecutionOutcome,
        now: datetime,
    ) -> EntryExecutionOutcome:
        """연속 보류(:data:`_HOLD_OUTCOME_EXPIRY`)를 세고, 상한에 닿으면 EXPIRED 로 은퇴시킨다.

        STREAK 이지 누적이 아니다 — 보류가 아닌 결과가 하나라도 나오면(체결·거부·resting)
        카운터는 0 으로 돌아간다. 두 보류 클래스(BAND_DRIFTED = 시장이 선언 영역 밖 · BUDGET_HELD
        = 예산이 경제적 사이즈에 못 미침)는 **하나의 카운터**를 공유한다: 둘을 번갈아 맞는 intent
        도 결국 "들어가지 못한 채 심볼을 잡고 있는" 같은 상태이므로, 카운터를 나누면 교대 보류가
        상한을 영원히 피해 간다. 은퇴 라벨만 원인별로 갈라 센서스를 보존한다.

        은퇴는 ``_resolve_zero_exposure_intent`` 의 기존 EXPIRED 경로를 그대로 쓴다(leg 상태기계의
        ``LegState.EXPIRED`` 재사용, 새 상태 없음): 이 시점의 누적 체결은 정의상 0 이고(두 보류 다
        claim 이전이다) 예약도 아직 없다.
        """
        expiry = _HOLD_OUTCOME_EXPIRY.get(outcome)
        if expiry is None:
            self._hold_streaks.pop(intent.intent_id, None)
            return outcome
        holds = self._hold_streaks.get(intent.intent_id, 0) + 1
        if holds < self._band_drift_max_holds:
            self._hold_streaks[intent.intent_id] = holds
            return outcome
        self._hold_streaks.pop(intent.intent_id, None)
        logger.info(
            "entry intent retired after %d consecutive holds (last=%s) intent=%s symbol=%s "
            "side=%s — the symbol is released for other scenarios (%s)",
            holds, outcome.value, intent.intent_id, intent.symbol, intent.side.value,
            expiry.value,
        )
        self._resolve_zero_exposure_intent(
            intent, now, event_kind=EntryEventType.EXPIRED
        )
        return expiry

    def _resolve_zero_exposure_intent(
        self,
        intent: EntryIntent,
        occurred_at: datetime,
        *,
        event_kind: EntryEventType = EntryEventType.RISK_DENIED,
        reason: Optional[str] = None,
    ) -> None:
        """Close READY intent + owning leg through the scenario-store atomic boundary.

        Every caller has already proven cumulative fill == 0. Filled/partial outcomes deliberately
        use ``mark_consumed`` instead because the durable position, not a zero-exposure terminal
        leg, owns their remaining lifecycle.

        ``reason`` rides the leg's PERMANENT runtime receipt (U3): a cancellation whose cause
        lives only in a rotating log is not a durable disposition, and the leg terminal alone
        cannot say WHICH premise axis broke.
        """
        self._scenario_store.resolve_intent(
            intent.intent_id,
            event_kind=event_kind,
            occurred_at=occurred_at,
            reason=reason,
        )

    @staticmethod
    def _refusal_outcome(
        *,
        event_kind: EntryEventType | None = None,
        reason: str | None = None,
    ) -> EntryExecutionOutcome:
        """The operator counter, DERIVED from the durable classification (astra A7c S2).

        The counters used to be decided independently of the leg terminal, so the same event
        was reported two different ways: a fallback premise refusal wrote leg ``RISK_DENIED``
        and reported ``risk_denied=0, claim_denied=1``, and ``clock:validated_through_in_future``
        became ``CLAIM_DENIED`` whenever only the reason was passed. An operator reading the
        tick report and an analyst reading the leg receipts must not see different worlds.

        SCOPED TO PREMISE VERDICTS, DELIBERATELY. The two counters are not synonyms of the leg
        terminal: ``claim_denied`` has always meant "a durable effect CLAIM was denied or
        abandoned" (kill during the claim window, a declaration withdrawal, a wait-loss
        refusal — all of which also write leg ``RISK_DENIED``) and nine existing tests lock
        that meaning. Deriving EVERY counter from the leg terminal would silently redefine a
        live operator surface far beyond the defect that was reported, so the derivation is
        applied to the class that was actually inconsistent: a premise verdict is a RISK
        denial on every path that can produce it, including the ones that reach here with the
        reason alone. Every pre-existing mapping is byte-identical."""
        if event_kind is None and reason is None:
            return EntryExecutionOutcome.CLAIM_DENIED
        if (
            event_kind is EntryEventType.RISK_DENIED
            or reason in ("entry_boundary_breached_unconfirmed", "intent_risk_denied")
            or premise_refusal_within(reason) is not None
        ):
            return EntryExecutionOutcome.RISK_DENIED
        return EntryExecutionOutcome.CLAIM_DENIED

    def _process_intent(
        self,
        intent: EntryIntent,
        portfolio: PortfolioRiskSnapshot,
        lease: OwnerLease,
        now: datetime,
    ) -> EntryExecutionOutcome:
        client_order_id = _client_order_id(intent)
        outbox = self._effect_store.outbox_state(client_order_id)

        # Durable acceptance is already an obligation, including the accept->NEW crash gap.
        # Reconcile and protect its tape before reading permission for any unfilled residual.
        if outbox is EffectState.CLAIMED:
            accepted = self._effect_store.read_passive_order(client_order_id)
            if accepted is not None:
                accepted_projection = self._effect_store.read_projection(client_order_id)
                if accepted_projection.status is ExecutionStatus.PREPARED:
                    return self._resume_passive_claim(intent, client_order_id, lease, now)
                if accepted_projection.status in (
                    ExecutionStatus.NEW, ExecutionStatus.PARTIALLY_FILLED, ExecutionStatus.FILLED
                ):
                    return self._drive_passive_entry(
                        intent, accepted_projection, accepted, lease, now
                    )

        # POST-INTENT INVALIDATION (05 plan open contract): once the market has crossed the loss
        # boundary, a still-unfilled intent is no longer authorized to create exposure. This check
        # runs before fresh prepare and before crash-resume; passive NEW/PARTIAL rows keep their
        # dedicated cancel/partial-settlement path below. A filled projection is never rewritten.
        refusal = self._intent_refusal(intent, now)
        if refusal is not None:
            refusal_reason, refusal_event = refusal
            # ALL PATHS, NOT JUST THE MAKER CANCEL (astra A7b S0). A premise verdict is recorded
            # at the clock it was DECIDED on, never at the tick start — the same floor the maker
            # cancel latches as its tape cutoff, applied here so the fresh and crash-resume lanes
            # cannot disagree with it about when this entry was refused.
            refusal_at = (
                self._premise_receipt_clock(intent, now)
                if is_premise_refusal(refusal_reason) else now
            )
            if outbox is None:
                # The fresh path has no durable effect row to stamp the cause on, so the reason
                # would have been LOST here before U3 (the leg only recorded THAT it was denied).
                # It now rides the leg's permanent runtime receipt.
                self._scenario_store.resolve_intent(
                    intent.intent_id,
                    event_kind=refusal_event,
                    occurred_at=refusal_at,
                    reason=refusal_reason,
                )
                return self._refusal_outcome(event_kind=refusal_event)
            if outbox in (EffectState.READY, EffectState.CLAIMED):
                projection = self._effect_store.read_projection(client_order_id)
                if (
                    projection.status is ExecutionStatus.PREPARED
                    and projection.cumulative_filled_quantity == 0.0
                ):
                    denied = self._effect_store.resume_entry_or_abandon(
                        client_order_id,
                        now,
                        lease,
                        forced_reason=refusal_reason,
                    )
                    if denied is not None:
                        self._scenario_store.resolve_intent(
                            intent.intent_id,
                            event_kind=refusal_event,
                            occurred_at=refusal_at,
                            reason=refusal_reason,
                        )
                        return self._refusal_outcome(event_kind=refusal_event)

        freshly_claimed = False
        if outbox is None:
            # FRESH: no durable effect for this intent yet. Size (06), prepare (05->06), and
            # claim (07) here — the only place the order is rebuilt, and its digest matches
            # because it was prepared this same tick. ``plan`` is the resolver's resolved
            # execution plan (maker E) — the claim-success seam consumes it to accept a
            # passive resting order in the same tick.
            outcome, plan = self._prepare_and_claim(intent, portfolio, lease, now)
            if outcome is not None:
                return outcome
            outbox = EffectState.CLAIMED
            freshly_claimed = True
            if (
                plan is not None
                and plan.route is EntryExecutionRoute.PASSIVE_THEN_TAKER
            ):
                # maker E: claim 성공 직후가 accept 지점이다(설계 §③ — 05 watch 가 아니라
                # entry tick 의 claim 성공 seam). taker 경로는 아래 기존 흐름 그대로.
                return self._accept_passive_entry(
                    intent, client_order_id, plan, lease, now
                )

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
                # DENIED / terminal outbox with an unfilled projection: retire the intent WITH
                # the durable cause. U3d routed only the terminal-non-fill branch through the
                # recovery, so a PREPARED projection (the refusal happened before any order was
                # accepted) still recovered as ``reasons=[]`` / ``claim_denied`` even though the
                # outbox held the exact premise verdict (astra A7d S1).
                return self._recover_durable_disposition(
                    intent, client_order_id, outbox, now,
                    default_outcome=EntryExecutionOutcome.CLAIM_DENIED,
                )
            if not freshly_claimed:
                # maker E: crash-resume 의 경로 분기 SSOT = durable order_kind. LIMIT 승인은
                # X6 재시뮬 대상이 아니다(post-only limit 경제를 market 으로 채우면 06 이
                # 승인한 집행 의미가 아니다) — passive 재개 경로가 소유한다.
                if (
                    self._effect_store.read_approved_order_kind(client_order_id)
                    == "limit"
                ):
                    return self._resume_passive_claim(
                        intent, client_order_id, lease, now
                    )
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
                    # The durable gate already named the cause (kill_entries /
                    # reservation_released / ...) and it was being discarded one line later.
                    # Same event kind as before — only the leg receipt gains the WHY.
                    self._resolve_zero_exposure_intent(
                        intent,
                        now,
                        event_kind=refusal_event_kind(abandon_reason),
                        reason=abandon_reason,
                    )
                    return EntryExecutionOutcome.CLAIM_DENIED
            # The single-shot X6 fill always takes at least the visible touch (it raises
            # on an empty book), so it opens a real position — FILLED (full) or
            # PARTIALLY_FILLED (a thinner execution book than the decision book). Neither
            # is censored as a zero-fill.
            try:
                filled_projection = self._fill_entry(intent, projection, lease, now)
                if filled_projection is None:
                    self._resolve_zero_exposure_intent(intent, now)
                    return EntryExecutionOutcome.CLAIM_DENIED
                projection = filled_projection
            except (KillReTripConflict, EntrySetupTerminalConflict) as conflict:
                # A kill tripped in the claim->fill window fail-closed the fill transaction
                # (record_execution rolled back: no position, outbox still CLAIMED,
                # reservation still RESERVED). Recover in THIS tick rather than leaving the
                # orphan for the next resume (a ≤5s TTL window where the released cap is not
                # yet reclaimed): resume_entry_or_abandon re-reads the same durable authority,
                # denies the CLAIMED outbox and releases the reservation in one transaction.
                # It is idempotent with the next-tick resume path (guarded CLAIMED->DENIED /
                # RESERVED->RELEASED CAS), so this same-tick call and any later resume converge.
                forced_reason = (
                    conflict.reason
                    if isinstance(conflict, EntrySetupTerminalConflict)
                    else None
                )
                abandon_reason = self._effect_store.resume_entry_or_abandon(
                    client_order_id, now, lease, forced_reason=forced_reason
                )
                if abandon_reason is None:
                    # The kill that aborted the fill no longer denies the entry: leave the
                    # intent unconsumed and re-raise so the next tick retries (never consume
                    # an entry whose CLAIMED outbox is still live).
                    raise
                refusal = self._intent_refusal(intent, now)
                self._resolve_zero_exposure_intent(
                    intent,
                    now,
                    event_kind=(
                        refusal[1] if refusal is not None else EntryEventType.RISK_DENIED
                    ),
                    reason=(refusal[0] if refusal is not None else forced_reason),
                )
                return self._refusal_outcome(
                    event_kind=(refusal[1] if refusal is not None else None),
                    reason=forced_reason,
                )

        # maker E: working/settled passive 진입은 전용 drive 가 소유한다 — durable passive
        # row 의 존재가 경로 사실이다(X6 단발 partial/fill 은 row 가 없어 아래 기존 분기).
        if projection.status in (
            ExecutionStatus.NEW,
            ExecutionStatus.PARTIALLY_FILLED,
            ExecutionStatus.FILLED,
        ):
            passive_row = self._effect_store.read_passive_order(client_order_id)
            if passive_row is not None:
                return self._drive_passive_entry(
                    intent, projection, passive_row, lease, now
                )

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

        # Terminal non-fill: a pre-existing REJECTED zero-fill projection from an older tick, or
        # a maker entry whose effect was already abandoned when the process died before the
        # scenario resolve. Retire it — WITH the durable cause when one exists.
        #
        # THE CAUSE WAS BEING THROWN AWAY HERE (astra A7b S1 row 4, then A7c S1). The crash
        # boundary between ``abandon_working_passive_entry`` (committed) and
        # ``_resolve_zero_exposure_intent`` (not yet) replays into this branch, and a flat
        # EXPIRED with no reason is a WORSE record than the one the uninterrupted path writes:
        # the leg reports that the intent simply ran out of time, when a premise had actually
        # cancelled it.
        #
        # TWO DURABLE SOURCES, AND THE LANE'S OWN COMES FIRST. The passive row carries the
        # VENUE's terminal reason, which for the maker-cancel path IS the lane's verdict
        # (``canceled:premise_invalidated:...``) but for the EXPIRY path is merely ``expired``.
        # A premise-refused TAKER FALLBACK dies on that second shape: the order really did
        # expire, and the reason the lane refused to fall back lives in ``effect_outbox.reason``
        # instead — written by the very abandon that committed before the crash. U3c read only
        # the passive row, so that combination recovered as ``EXPIRED`` / ``passive_expired``
        # (astra A7c S1, reproduced). The outbox reason is therefore preferred when the effect
        # is DENIED, and the venue terminal is the fallback.
        return self._recover_durable_disposition(
            intent, client_order_id, outbox, now,
            default_outcome=EntryExecutionOutcome.ZERO_FILL,
            default_event_kind=EntryEventType.EXPIRED,
        )

    def _recover_durable_disposition(
        self,
        intent: EntryIntent,
        client_order_id: str,
        outbox: Optional[EffectState],
        now: datetime,
        *,
        default_outcome: EntryExecutionOutcome,
        default_event_kind: EntryEventType = EntryEventType.RISK_DENIED,
    ) -> EntryExecutionOutcome:
        """Retire a zero-exposure intent with the cause the DURABLE rows already hold.

        ONE recovery for every crash boundary (astra A7d S1). A refusal is written durably in
        two places and a crash can land between either of them and the scenario resolve:

          * ``effect_outbox.reason`` — the LANE's own verdict, written by the same transaction
            that denied the effect (``resume_entry_or_abandon`` on a PREPARED projection,
            ``abandon_working_passive_entry`` on a working maker);
          * the passive row's ``terminal_reason`` — the VENUE's fact (``expired``, or
            ``canceled:<the lane's reason>`` when the lane asked for the cancel).

        The lane's own verdict wins when the effect is DENIED, because the venue reason for the
        fallback path is merely ``expired`` and would re-label a premise cancellation as an
        expiry. With neither present the caller's default terminal stands, unchanged.
        """
        terminal_row = self._effect_store.read_passive_order(client_order_id)
        terminal_reason = None if terminal_row is None else terminal_row.terminal_reason
        denied_reason = (
            self._effect_store.read_outbox_reason(client_order_id)
            if outbox is EffectState.DENIED else None
        )
        if not denied_reason and not terminal_reason:
            self._resolve_zero_exposure_intent(
                intent, now, event_kind=default_event_kind
            )
            return default_outcome
        disposition = self._terminal_disposition_reason(
            denied_reason, terminal_reason or "unknown"
        )
        premised = is_premise_refusal(disposition)
        self._resolve_zero_exposure_intent(
            intent,
            self._premise_receipt_clock(intent, now) if premised else now,
            event_kind=refusal_event_kind(disposition),
            reason=disposition,
        )
        # The counter mirrors the durable classification for the class that was wrong (astra
        # A7c S2): a recovered PREMISE cancellation is a RISK_DENIED, never an unexplained zero
        # fill or claim denial. Every other recovered terminal keeps the counter it had.
        return self._refusal_outcome(reason=disposition) if premised else default_outcome

    def _prepare_and_claim(
        self,
        intent: EntryIntent,
        portfolio: PortfolioRiskSnapshot,
        lease: OwnerLease,
        now: datetime,
    ) -> Tuple[Optional[EntryExecutionOutcome], Optional[EntryExecutionPlan]]:
        """Fresh-effect path: prepare + claim.

        Returns ``(terminal outcome, None)``, or ``(None, resolved plan)`` when the claim
        succeeded and the tick should continue to the fill/accept step (maker E: the plan
        tells the caller whether this claim opened a taker fill or a passive resting order).
        """
        # R 분모 = 이 거래의 **스톱 후보 거리**(S03) = |진입 기준가 − 구조 무효화∧노이즈 완충|.
        # 비용은 이 거리를 넓히지 않는다(스톱은 논지 기하 소유 — 감당 못 할 비용은 더 먼 스톱이
        # 아니라 하지 말아야 할 거래다). 이 값을 feasibility 의
        # ``r_denominator_quote`` 로 실어 보내므로 생산자와 소비자가 같은 자를 쓴다 — 구 코드는
        # 논지 R 로 정규화해 놓고 06 이 무장 R 로 역정규화해 비용을 부풀렸다(불일치 (b)).
        # 퇴화 intent(reference == boundary 이고 수수료 0)는 여기서 fail closed 한다.
        risk_per_unit = planning_stop_distance(
            entry_reference=intent.entry_band.reference,
            invalidation_price=intent.invalidation.boundary,
        )
        if not math.isfinite(risk_per_unit) or risk_per_unit <= 0:
            raise ValueError("intent risk_per_unit must be finite and positive")

        quote = self._book_source.book_ticker(intent.symbol)
        # BAND RE-CHECK AT EXECUTION TIME (05-4/07-4): the MARKET must still be where the
        # TRIGGER said it had to be, measured on the freshest location we have here — the book
        # mid. WHICH region that is comes from the trigger's own declaration
        # (``TriggerEvidence.confirmed_beyond_band``), not from one hard-coded predicate:
        #
        #   * mark-inside-band triggers confirm ONLY while the mark is inside the band, so the
        #     acceptable region IS the band — the original predicate, verbatim.
        #   * closed-reclaim triggers (``entry/trigger.py`` ``_closed_reclaim_after_boundary``)
        #     confirm ONLY when the closed bar's close is strictly OUTSIDE the band on the
        #     confirmed side (LONG close > band.high / SHORT close < band.low). For those,
        #     "confirmed" and "mid inside band" are mutually exclusive BY CONSTRUCTION — so the
        #     old comment's claim that this predicate "mirrors the trigger's mark-inside-band"
        #     was false for them, and every confirmation they produced was held here as
        #     BAND_DRIFTED forever. That was the lane's own blocker, not a market condition.
        #
        # A reclaim's acceptable region is therefore the band EXTENDED outward on the confirmed
        # side — a strict SUPERSET of the band, never a translation of it (적대검수 S1, 2026-08-11):
        #
        #   * NEAR edge = the band itself. Anchoring it on the stop admitted the whole
        #     (stop, band.low) zone — price that broke out and then fell back BELOW the band it
        #     was supposed to have reclaimed. That thesis is FALSIFIED, not merely cheap, and the
        #     measured cost proves it is not a bargain: band [99,101] / stop 95 / mid 95.05 filled
        #     at 95.16 for a realized ``entry_cost_r`` of 0.597 against the 0.33 policy cap.
        #     (E-4 since 2026-09-03: 06 now DOES see this book — the adverse top-of-book is handed
        #     to it as ``sizing_reference`` below, so such a location is priced instead of merely
        #     admitted. The location QUESTION still belongs to this predicate: sizing is not a
        #     substitute for refusing a falsified thesis.)
        #   * FAR edge = the band top, or the ``max_fill_risk_drift`` ceiling if that is further.
        #     The ``max`` matters: the ceiling is derived from the THESIS invalidation while the
        #     band is anchor geometry, so for a tight boundary (headroom = W·(1.8u − 0.6), negative
        #     for u < 1/3) the ceiling can land INSIDE the band and exclude the entire declared
        #     beyond-band area — re-creating the very blocker this change exists to remove.
        #
        # The ceiling is the SAME ``max_fill_risk_drift`` the fill gate enforces, so no new "how
        # far past the band is too far" constant is invented — the risk budget already answers it.
        #
        # 영역 판정 자체는 ``entry/execution_policy.entry_region_verdict`` 한 곳이 소유한다
        # (fill-time band fence·04 기회 게이트의 점유 판정과 같은 정의 — 사본이 갈라지면 한
        # 지점이 통과시킨 진입을 다른 지점이 terminal 로 버린다).
        #
        # 원단은 테이커가 **실제로 지불할** 가격으로 잰다(mid 아님). fill 관문은 실현 체결가를
        # 재는데, 여기서 mid 를 쓰면 천장에 정확히 걸친 mid 가 통과한 뒤 하류에서 거부되고, 그
        # 거부는 보류가 아니라 **소비**라 재시도 가능한 hold 가 비가역 포기로 바뀐다(적대검수 S2,
        # 재현: quote 103.9/104.1, mid 104.0 → 통과 → 하류 거부, 포지션 0 — 그 하류 사유는 당시의
        # ``entry_risk_drift_exceeded_at_fill`` 이었고 S03 에서 경제·자원 재검으로 교체됐지만,
        # "여기서 통과시키고 하류가 소비한다"는 실패 형태는 그대로다). 근단은 mid 그대로다 — 영역 안에서 교차해 나오는 테이커는 정당하게 반스프레드를
        # 내며, 거기서 보류하면 모든 edge 트리거가 굶는다(07-28 계약).
        mid_price = (float(quote.bid_price) + float(quote.ask_price)) / 2.0
        stop_price = intent.invalidation.boundary
        crossing_price = float(
            quote.ask_price if intent.side is Side.LONG else quote.bid_price
        ) * (
            1.0 + self._latency_adverse_move_bps / 10_000.0
            if intent.side is Side.LONG
            else 1.0 - self._latency_adverse_move_bps / 10_000.0
        )
        # 영역 스팬의 R = |밴드 손실측 끝 − 무장 스톱| (S03 단일 자, quant REFUTE S3-3). 세 판정
        # 지점(여기 pre-claim · 06 의 maker resting 검사 · 아래 체결 fence)이 이 **한 함수**를
        # 부른다 — 구 코드는 여기만 ``|reference − 무효화|`` 로 재고 나머지는 승인 좌표로 재서
        # 같은 트리거의 영역이 지점마다 달랐다.
        #
        # 현재 호가(``sizing_reference``)는 **일부러 넣지 않는다**: 영역은 "시장이 아직 트리거가
        # 말한 자리에 있는가"라는 위치 질문이라, 현재 위치가 허용 폭을 넓히면 쫓아간 만큼 더
        # 쫓아갈 수 있게 되는 자기참조가 된다(사이징 좌표는 그 호가를 계속 쓴다 — 거기서는 예산을
        # 보수화하는 방향이라 옳다).
        region_risk_per_unit = sizing_risk_per_unit(
            side=intent.side,
            entry_reference=intent.entry_band.reference,
            band_low=intent.entry_band.low,
            band_high=intent.entry_band.high,
            armed_stop=stop_price,
        )
        if not math.isfinite(region_risk_per_unit) or region_risk_per_unit <= 0:
            # 밴드 손실측 끝이 이미 스톱에 닿았다 — 06 도 이 좌표를 거부한다. 영역 계산은 R 로
            # 나누므로 여기서 스톱 후보 거리로 폴백해 판정 자체는 계속 낸다(보류 = 비소비).
            region_risk_per_unit = risk_per_unit
        region = entry_region_verdict(
            side=intent.side,
            entry_band=intent.entry_band,
            stop_price=stop_price,
            risk_per_unit=region_risk_per_unit,
            region_span_mult=self._geometry_policy.reclaim_region_span_mult,
            confirmed_beyond_band=intent.trigger_evidence.confirmed_beyond_band,
            mid_price=mid_price,
            crossing_price=crossing_price,
        )
        if not region.acceptable:
            logger.info(
                "entry held: %s %s book mid %.8g outside the %s region [%.8g, %.8g] — "
                "retrying next tick (band_drifted)",
                intent.symbol, intent.side.value, mid_price, region.label,
                region.low, region.high,
            )
            return EntryExecutionOutcome.BAND_DRIFTED, None
        # maker E — 05 resolver: 04 선언(execution_preference)을 freshest quote·잔여 TTL·
        # **총비용 비교**로 집행 계획으로 해석한다(pure, 전략 ID 무관). AGGRESSIVE_REQUIRED
        # 는 무조건 TAKER 라 그 선언을 유지한 무기(돌파·closed-reclaim 계열)의 경로는
        # 종전과 byte-identical 이다.
        # DOC-LOCK (§3-J latent coupling, S2) 해소: resolver 의 join 클램프가 전제하던 "mid in
        # band" 는 S03 에서 호출자 주입 ``region`` 으로 교체됐고, S12 가 mark-inside-band 무기
        # 9종을 ADAPTIVE 로 켰다 — 즉 passive 경로는 이제 **도달 가능**하다. 그 경로가 안전한
        # 이유는 클램프가 밴드가 아니라 이 트리거가 선언한 유효 영역을 쓰기 때문이고, 06 이
        # 같은 영역으로 resting 가격을 재검하기 때문이다(``risk/engine`` resting_region).
        # Sizing (06) reads the book at decision time; the fill (X6) re-reads it at
        # execution time (``_fill_entry``). Keeping the two snapshots distinct is both
        # realistic (the book moves between decide and execute) and what makes an
        # incomplete single-shot fill reachable — the capacity gate caps the order at a
        # fraction of the decision book, so a same-snapshot fill could never be partial.
        feasibility_depth = self._book_source.depth(intent.symbol, self._depth_limit)
        # The risk decision consumes the received book and current durable campaign
        # ledger. Its cutoff follows those observations, not the earlier tick start.
        decision_clock = self._knowledge_clock()
        if decision_clock.tzinfo is None or decision_clock.utcoffset() is None:
            raise ValueError("entry decision requires an aware knowledge clock")
        now = max(now, feasibility_depth.received_at, decision_clock)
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

        # S07 (R4 §2-c): **이 후보를 입장시킨 그 배분**을 intent 의 durable 스탬프에서 읽는다
        # (프로세스 전역 "최신 배분"이 아니다 — S07 검수 Codex ②). 판독 실패·스탬프 부재는 상한
        # 해제가 아니라 **보류**다(S07 검수 R2): 소비 없이 다음 틱에 다시 경쟁한다.
        allocation_binding, allocation_defer = self._allocation_stamp(intent)
        if allocation_defer is not None:
            return EntryExecutionOutcome.DEFERRED, None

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
            execution_plan_resolver=lambda quantity: self._sized_execution_plan(
                intent, feasibility_depth, quantity, region, now
            ),
            passive_measurement_spec_factory=lambda order, plan: self._passive_measurement_spec(
                intent, order, plan, feasibility_depth, now
            ),
            # E-4: 06 이 사이징할 좌표 = 지금 이 순간 우리가 실제로 지불할 호가. 위 영역
            # 게이트가 이미 검증한 바로 그 quote 에서 나오므로 새 I/O 도 새 시계도 없다.
            # ``None``(호가 퇴화)이면 06 은 E-1 밴드 far-edge 로 폴백한다 — 새 거부 클래스를
            # 만들지 않고 종전 좌표를 쓰는 것이므로 조용한 완화가 아니다(그 좌표 자체가
            # 보수적 하한이고, 06 안에서 max/min 단조 결합된다).
            sizing_reference=_adverse_top_of_book(quote, intent.side),
            # 세 영역 판정 지점(pre-claim · 06 resting · 체결 fence)이 한 정책을 읽는다.
            geometry_policy=self._geometry_policy,
            # ``allocated_r`` 은 06 의 min-combine 에 상한으로 들어가고, 정체 두 문자열은 승인·
            # 주문에 찍혀 체결 재검의 비교 기준이 된다(위에서 읽어 온 그 스탬프 — 없으면 이미
            # 보류했으므로 여기 도달하는 것은 항상 결속된 후보다).
            allocation_binding=allocation_binding,
        )
        if result.action is EntryPreparationAction.RISK_DENIED:
            # B6 F-3: ONE deny reason is a tick-local BUDGET fact, not a verdict on the setup —
            # ``size_below_economic_floor`` (06 explicitly delegates its retry semantics to this
            # lane: ``risk/models.RiskLimits.min_size_fraction_of_intent``). Consuming it here
            # would close the leg terminally (``LegState.RISK_DENIED``), turning 06's documented
            # DELAY into a setup loss. Held instead — and ONLY when it is the sole reason: mixed
            # with any other deny the leg genuinely failed the gate, so the legacy path stands.
            # The deny row itself was already recorded by ``prepare`` either way (telemetry intact).
            if tuple(result.decision.reasons) == (_ECONOMIC_FLOOR_DENY_REASON,):
                logger.info(
                    "entry held: %s %s sized below the economic floor this tick — the intent is "
                    "kept for the next tick (budget_held, streak-capped)",
                    intent.symbol, intent.side.value,
                )
                return EntryExecutionOutcome.BUDGET_HELD, None
            self._resolve_zero_exposure_intent(intent, now)
            return EntryExecutionOutcome.RISK_DENIED, None

        order = result.order
        if order is None:
            raise RuntimeError("prepared decision must carry an approved order")
        plan = result.execution_plan
        if plan is None:
            raise RuntimeError("prepared decision must carry its sized execution plan")

        # Capture the same approved candidate before branching on maker/taker. This
        # separate MODEL plane never records economic fills or authorizes execution.
        if result.action is EntryPreparationAction.PREPARED:
            self._open_passive_measurement(result.passive_measurement_spec)

        # claim owns the durable kill/version gate (it re-reads the AuthorityVersionStore
        # inside its own transaction). The context versions are advisory only; a DENIED
        # outcome means the reservation was released in the same transaction.
        context = ApprovalContext(
            now=max(now, self._knowledge_clock()),
            portfolio_version=order.portfolio_version,
            reservation_version=order.reservation_version,
            bracket_version=order.bracket_version,
            health_version=order.health_version,
            kill_epoch=order.kill_epoch,
            kill_entries=portfolio.kill_entries,
        )
        claim = self._effect_store.claim(order, context, lease)
        if claim.state is not EffectState.CLAIMED:
            refusal = self._intent_refusal(intent, now)
            self._resolve_zero_exposure_intent(
                intent,
                now,
                event_kind=(
                    refusal[1] if refusal is not None else EntryEventType.RISK_DENIED
                ),
                reason=(refusal[0] if refusal is not None else claim.reason),
            )
            return (
                self._refusal_outcome(
                    event_kind=(refusal[1] if refusal is not None else None),
                    reason=claim.reason,
                ),
                None,
            )
        return None, plan

    def _fill_entry(
        self,
        intent: EntryIntent,
        projection: ExecutionProjection,
        lease: OwnerLease,
        now: datetime,
    ) -> Optional[ExecutionProjection]:
        # All fill inputs are time-independent and reconstructable from the intent + the
        # stored projection (``requested_quantity`` == the sized order quantity), so the fill is
        # driven WITHOUT the stale-clock order — the crux of the crash-retry idempotency.
        # The slippage BENCHMARK stays ``entry_band.reference``: it answers "how far from the
        # declared entry did this actually fill", an observation axis. It is deliberately NOT the
        # approval's ``approved_entry_price``, which since E-1 is the band's worst-fill edge — the
        # RISK denominator (``fill_risk_drift``), a different question with a different anchor.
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
        gate_reason = self._fill_time_gate_reason(
            intent,
            client_order_id,
            average_price=fill.average_fill_price,
            filled_quantity=fill.filled_quantity,
            requested_quantity=projection.requested_quantity,
            now=now,
            book=book,
        )
        if gate_reason is not None:
            reason = self._effect_store.resume_entry_or_abandon(
                client_order_id,
                accepted_at,
                lease,
                forced_reason=gate_reason,
            )
            if reason is None:
                raise RuntimeError("claimed entry fill-time deny did not abandon")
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
        return self._record_execution(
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
                slippage_bps=fill.slippage_bps,
                source_frame_id=fill.source_frame_id,
                book_observed_at=book.as_of,
                book_available_at=book.as_of,
                benchmark_price=fill.benchmark_price,
                book_digest=fill.book_digest,
                # E-6: 이 체결을 만든 북의 top-of-book — ``slippage_bps``(밴드 reference 대비
                # 시장 변위)에서 실행 슬리피지를 분리하는 두 번째 좌표.
                book_best_bid=fill.book_best_bid,
                book_best_ask=fill.book_best_ask,
                available_at=accepted_at,
            ),
            lease,
            position_markers=markers,
        )

    def _allocation_stamp(
        self, intent: EntryIntent
    ) -> Tuple[Optional[AllocationBinding], Optional[str]]:
        """The allocation THIS candidate was admitted under, from its own durable outbox row.

        Returns ``(binding, None)``, or ``(None, defer reason)`` when this intent may not be sized
        at all this tick.

        S07 검수 (Codex ②). The first cut read a process-wide ``latest()`` here, which is a
        different allocation from the one that admitted this candidate whenever the gate has ticked
        since (it ticks every 5s) — and on a fresh boot it is the allocation of some other
        candidate entirely. The stamp is written in the same transaction as the leg CAS
        (``scenario_store.apply_leg_event``), so it is exactly the solve this leg was admitted by.

        BOTH ABSENCES NOW DEFER (S07 검수 R2, Codex S1 반례 — 승인 수량 불증가). The second cut
        returned ``None`` for both a read FAULT and a MISSING stamp, and 06 reads ``None`` as "no
        allocation ceiling": one failed read therefore doubled a live approval (실측 반례, this
        fixture: notional 757.5 -> 1515.0). An evidence read that failed is not evidence that the
        candidate is unbounded, and a row with NO stamp is a candidate that no joint solve ever
        admitted — every READY outbox row the 04 gate publishes carries its solve's identity in the
        SAME transaction as the leg CAS. Letting either through uncapped is a path AROUND the joint
        allocation, so both hold the intent (non-consuming) and re-compete next tick:

          * ``allocation_stamp_unreadable`` — the durable read raised;
          * ``allocation_binding_missing`` — the row carries no allocation identity.
        """
        try:
            stamp = self._scenario_store.read_allocation_stamp(intent.intent_id)
        except Exception:  # noqa: BLE001 — fail-CLOSED: a fault never lifts the ceiling
            logger.warning(
                "entry deferred: allocation stamp unreadable intent=%s — the intent is held "
                "rather than sized without its allocation ceiling",
                intent.intent_id, exc_info=True,
            )
            return None, "allocation_stamp_unreadable"
        if stamp is None:
            logger.info(
                "entry deferred: no allocation binding on intent=%s symbol=%s — a candidate the "
                "joint allocation never admitted is not sized without a ceiling",
                intent.intent_id, intent.symbol,
            )
            return None, "allocation_binding_missing"
        return (
            AllocationBinding(
                allocation_version=stamp[0],
                distribution_digest=stamp[1],
                allocated_r=stamp[2],
            ),
            None,
        )

    def _reallocation_reason(
        self,
        intent: EntryIntent,
        client_order_id: str,
        *,
        filled_quantity: float,
        requested_quantity: float,
    ) -> Optional[str]:
        """R4 §2-c: a PARTIAL fill may not ride the allocation the FULL order was approved under.

        THE HAZARD R4 NAMES. "상관을 반영한 배분에서는 한쪽 수량만 줄이는 것이 항상 위험 감소가
        아닙니다. 헤지의 한쪽만 체결되거나 취소되면 공동 위험이 커질 수 있습니다." A joint
        allocation solves a VECTOR: each leg's size is only correct given the others. Fill one leg
        at half size, or fill one side of an offsetting pair while the other cancels, and the book
        that exists is not the book the allocator approved — and it can be RISKIER than either the
        full vector or none of it. R4's answer is that the approval binds
        ``(portfolio version, allocation version, distribution digest, quantity vector,
        partial-fill conditions)`` and that "최종 전량 체결 상태뿐 아니라 가능한 부분체결·취소·
        fallback 상태를 검증합니다".

        THE PREDICATE, and why it is exactly this narrow:

          * a fill under the SAME allocation is still inside that solve (the allocator's own
            constraint set already bounds the leg from above, and a smaller same-direction fill is
            covered by it) — never refused;
          * a fill whose allocation has since been REPLACED is the R4 case: the residual is not
            authorized by a solve that no longer describes the book, so it is abandoned and the leg
            re-competes on the next tick through a fresh allocation.

        THERE IS NO "COMPLETE ORDER" EXEMPTION (S07 검수 R2, Codex S1 반례). The check is ARMED only
        by the top-up caller, whose order is by construction ALREADY PARTIALLY FILLED — so the one
        state the exemption could ever describe is "the residual happens to finish the order", which
        is not the same fact as "this vector was filled as solved". The second cut summed the prior
        fill and this one (0.4 + 0.6 = 1.0 of 1.0) and read that as a full fill, which skipped the
        binding lookup entirely: a residual under a REPLACED allocation went through unexamined,
        the exact case R4 names ("한쪽 수량만 체결"). Every armed call now compares, and the
        quantities are carried only so the log tells which shape was refused.

        THE ORDER'S OWN QUANTITIES, NOT THE ATTEMPT'S (S07 검수, Codex ②). The caller passes the
        ORDER's cumulative fill and ORIGINAL requested quantity rather than this attempt's, so the
        log and the census describe the order this residual belongs to.

        An order with NO recorded binding (management paths, legacy rows, or a tick whose allocation
        could not be published) is NOT refused: "unrecorded" is not "stale", and turning an absent
        record into an abandonment would convert a bookkeeping gap into a supply outage. It is logged
        so the gap is visible rather than silent (§3-O②).
        """
        if filled_quantity <= 0 or requested_quantity <= 0:
            return None
        try:
            approved = self._effect_store.read_allocation_binding(client_order_id)
        except Exception:  # noqa: BLE001 — an evidence read never abandons a real fill
            logger.warning(
                "entry fill: allocation binding unreadable intent=%s — partial fill not re-checked",
                intent.intent_id, exc_info=True,
            )
            return None
        if approved is None:
            logger.info(
                "entry fill: residual with no recorded allocation binding intent=%s symbol=%s "
                "filled=%s/%s — not re-checked",
                intent.intent_id, intent.symbol, filled_quantity, requested_quantity,
            )
            return None
        current = (
            None
            if self._allocation_binding_reader is None
            else self._allocation_binding_reader()
        )
        if current is not None and (
            current.allocation_version,
            current.distribution_digest,
        ) == approved:
            return None
        logger.info(
            "entry fill abandoned on stale allocation intent=%s symbol=%s filled=%s/%s "
            "approved_allocation=%s current_allocation=%s — the residual must be re-allocated",
            intent.intent_id, intent.symbol, filled_quantity, requested_quantity,
            approved[0][:12],
            "none" if current is None else current.allocation_version[:12],
        )
        return "entry_fill_reallocation_required"

    def _fill_allocation_reason(
        self,
        intent: EntryIntent,
        *,
        average_price: float,
        filled_quantity: float,
        approved_stop: float,
        approved_leverage: float,
        budgeted_risk_per_unit: float,
        drift: float,
        now: datetime,
    ) -> Optional[str]:
        """실현 좌표에서 증거금·청산 버퍼를 다시 푼다 — 06 과 **같은 솔버** (S03, Codex ③).

        06 은 승인 시점 좌표로 ``isolated_stop_leverage_cap`` 을 풀어 레버리지를 정했다. 체결은
        그 좌표에서 벗어나 일어나므로 **같은 함수를 실현 좌표로 다시 푼다**: 실제 체결가 ·
        실제 체결 수량 · 지금 열려 있는 같은 방향 포지션(합산) · 최신 venue bracket · 승인
        레버리지. 결과가 승인 레버리지를 더 이상 지탱하지 못하면(= 스톱에 닿기 전에 유지증거금
        + 버퍼가 깨진다) 이 체결은 포기한다 — 목표가 비용을 갚는다는 사실이 자원 적합성을
        증명하지는 않는다는 것이 그 지적의 내용이다.

        합산이 필요한 이유: isolated 포지션은 레버리지가 하나이고, 이 레그가 기존 같은 방향
        포지션에 얹히면 청산가는 **블렌드된** 진입가에서 다시 계산된다. 레그 하나만 보면 그
        상호작용이 사라진다.

        **블렌드 범위 = 원장의 포지션 정체(교정 3차 B).** 합산하는 것은 **같은 포지션**
        (``scenario:leg:symbol:side`` — ``infra/effect_store.position_identity``)뿐이다. 심볼·방향만
        같은 별도 LEG 는 자기 레버리지·자기 증거금을 가진 **다른 포지션**이므로, 그것을 이 승인의
        레버리지로 다시 계산하면 없는 재원이 생긴다(반례: 기존 LEG1 ``1@100·L1`` + 신규 LEG2
        ``1@100·L10`` · W105 · 가용 5 → 실제 필요는 100 + 10 = 110 > 105 인데 합산 L10 으로는
        20 ≤ 105 로 통과했다). 같은 정체의 포지션이 열려 있는 경우(부분체결 뒤 잔여 taker)는
        여전히 블렌드된다 — isolated 는 포지션당 레버리지가 하나이고 청산가는 블렌드 진입가에서
        다시 계산되기 때문이다.

        **단 venue bracket 축만은 심볼 전체 노출이다(교정 4차 S1).** 브래킷 명목 상한은 포지션이
        아니라 **심볼**에 걸리는 거래소 사실이고 06 도 같은 범위로 예산을 짠다(``resolve_leg_sizing``
        의 ``venue_bracket`` = ``max_notional − 같은 심볼 전체 노출``). 포지션 정체로 좁힌 합산을 이
        축에까지 쓰면 심볼 상한이 포지션별 상한으로 축소된다(반례: 기존 별도 LEG ``5@100`` + 이
        체결 ``5@101`` · 상한 1000 → 실제 1005 > 1000 인데 505 만 보고 통과). 그래서 정체 범위의
        블렌드(증거금·청산)와 심볼 범위의 노출을 **따로** 센다.

        **그 심볼 노출은 06 과 글자 그대로 같은 집계다(교정 5차).** ``risk.sizing.
        active_symbol_exposure`` 하나로 센다 — (a) 기준가는 06 과 같은 **mark** 이고 원가 바닥
        (``max(blended_notional, …)``)을 두지 않는다: 원가가 mark 보다 높은 포지션에 얹는 체결에서
        06 이 승인한 수량을 재검이 거부했다(반례: 부모 ``5@102`` · mark 100 · 이 체결 ``5@100`` ·
        상한 1000 → 06 노출 1000 승인, 원가 바닥 1010 으로 거부). 원가 블렌드는 증거금·청산 축의
        좌표이지 거래소 명목 상한의 좌표가 아니다. (b) **타 활성 예약도 센다** — 06 이 예산에서
        이미 뺀 항이다(반례: 타 활성 예약 500 + 06 승인 ``4.95@102`` = 1004.9 > 1000 인데 예약을
        빼먹은 재검은 통과시켰고, 후속 maker 체결은 이 재검을 거치지 않으므로 사전 06 검사만으로
        그 비대칭을 정당화할 수 없다). 제외하는 것은 **이 체결로 종결되는 자기 예약**뿐이다(그
        명목은 지금 세는 실현 명목으로 바뀐다 — 두 번 세면 자기 자신과 충돌한다).

        **자본 검사(교정 2차 4).** 첫 판은 필요 증거금(``blended_notional / approved_leverage``)을
        그대로 ``available_margin_cash`` 로 넘겨 "필요한 만큼 있다"는 항진명제를 검사했고, 가용
        100 · 필요 100.5 인 체결이 통과했다(Codex probe). 예약 중복 계상을 피하려던 것이 이유였지만
        ``available_balance`` 는 **열린 포지션 증거금만** 차감하고 예약은 별도로 관리되므로
        (``risk/portfolio_reducer``), 예약을 이유로 자본 검사를 생략할 근거가 되지 않는다. 그래서
        가용 증거금을 ``risk.sizing.available_margin_at_fill`` 로 다시 센다 — 이중 계상 없이.

        **자기 예약의 잔량(교정 3차 A).** 이 레인의 두 호출자(X6 단발 · passive 잔여 taker
        fallback)는 **둘 다 이 체결로 예약을 종결**시킨다: X6 은 잔여를 반복하지 않고
        (``_fill_entry``), fallback 은 1 회 한정이며 부분 체결이면 곧바로
        ``settle_passive_residual`` 한다. 원장도 같은 판정을 한다 — working passive row 가 없는
        partial 과 전량 체결은 ``CONSUMED``(잔량 0)이고, ``residual_* = 전액 × 미체결 비율`` 은
        **row 가 남은** passive 에만 쓰인다(``effect_store._transition_reservation_for_projection``).
        그래서 유지 비율은 ``0.0`` 이다. 체결 **금액**을 예약에서 빼던 첫 판은 그 수명주기와 어긋나
        전량 체결(승인 10@100·L10 → 10@99·가용 99.5)과 X6 단발(5@100·가용 60)을 모두 거부했다.

        판독 실패는 **fail-closed** 다(교정 2차 4): 같은 체결이 정상 bracket 에서는
        ``entry_fill_allocation_unfit`` 인데 조회 예외에서는 통과하면, 판독 실패가 자원 게이트를
        여는 우회로가 된다. 확정 체결 보존은 **이미 원장에 있는 체결**의 이야기이고 이 판정이 보는
        것은 아직 기록되지 않은 잔량이므로, 그것을 포기하는 것은 되돌리기가 아니다.
        """
        try:
            portfolio = self._portfolio_port.current(now)
            bracket = self._bracket_port.current(intent.symbol, now)
        except Exception:  # noqa: BLE001 — 판독 실패는 통과가 아니라 포기다
            logger.warning(
                "entry fill abandoned: allocation inputs unreadable intent=%s symbol=%s",
                intent.intent_id, intent.symbol, exc_info=True,
            )
            return "entry_fill_allocation_unreadable"
        if not bracket.usable(now, version=portfolio.bracket_version, symbol=intent.symbol):
            logger.info(
                "entry fill abandoned: venue bracket unusable intent=%s symbol=%s",
                intent.intent_id, intent.symbol,
            )
            return "entry_fill_allocation_unreadable"
        # ENTRY 주문의 포지션 side 는 주문 side 그 자체다(원장 ``_position_side``) — 이 체결이
        # 여는(또는 키우는) 바로 그 포지션의 정체다.
        position_id = position_identity(
            intent.scenario_id, intent.leg_id, intent.symbol, intent.side.value
        )
        same_position = [
            position
            for position in portfolio.positions
            if position.position_id == position_id
        ]
        blended_quantity = filled_quantity + sum(
            position.quantity for position in same_position
        )
        blended_notional = filled_quantity * average_price + sum(
            position.quantity * position.entry_price for position in same_position
        )
        if blended_quantity <= 0 or blended_notional <= 0:
            return None
        blended_entry = blended_notional / blended_quantity
        # venue bracket 축의 범위(교정 4·5차 S1) — 06 과 **글자 그대로 같은 집계**:
        # ``risk.sizing.active_symbol_exposure`` (열린 같은 심볼 포지션 mark + 활성 같은 심볼 예약,
        # 이 체결로 종결되는 자기 예약만 제외) + 이 체결의 실현 명목.
        symbol_notional = active_symbol_exposure(
            portfolio, symbol=intent.symbol, exclude_intent_id=intent.intent_id
        ) + filled_quantity * average_price
        approved_risk_cash = filled_quantity * budgeted_risk_per_unit
        realized_risk_cash = filled_quantity * abs(average_price - approved_stop)
        posted_margin = blended_notional / approved_leverage
        available_margin_cash = available_margin_at_fill(
            portfolio,
            position_id=position_id,
            own_intent_id=intent.intent_id,
            # 이 레인의 두 호출자는 이 체결로 예약을 종결시킨다(docstring "자기 예약의 잔량").
            own_retained_fraction=0.0,
        )
        loss_side_stop = (
            approved_stop < blended_entry
            if intent.side is Side.LONG
            else approved_stop > blended_entry
        )
        liquidation_price = None
        safe_leverage = approved_leverage
        if loss_side_stop:
            geometry = risk_geometry(
                entry_price=blended_entry, stop_price=approved_stop, side=intent.side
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
            "entry fill allocation intent=%s symbol=%s fill=%s qty=%s blended_entry=%.8g "
            "approved_risk=%.6g realized_risk=%.6g drift=%.3f margin=%.6g available_margin=%.6g "
            "leverage=%s safe_leverage=%s liquidation=%s stop=%s symbol_notional=%.6g",
            intent.intent_id, intent.symbol, average_price, filled_quantity, blended_entry,
            approved_risk_cash, realized_risk_cash, drift, posted_margin, available_margin_cash,
            approved_leverage, safe_leverage, liquidation_price, approved_stop, symbol_notional,
        )
        # 자본 검사 — 필요 증거금이 실제 가용 증거금을 넘으면 이 체결은 존재할 수 없다. 위
        # 버퍼 솔버는 명목가만 잘라내므로(캡이 작아지면 버퍼는 오히려 쉬워진다) 자본 부족을
        # 잡지 못한다 — 별도 부등식이 필요한 이유다.
        if posted_margin > available_margin_cash + _MARGIN_TOLERANCE:
            logger.info(
                "entry fill abandoned on insufficient margin intent=%s symbol=%s "
                "required=%.6g available=%.6g blended_notional=%.6g leverage=%s",
                intent.intent_id, intent.symbol, posted_margin, available_margin_cash,
                blended_notional, approved_leverage,
            )
            return "entry_fill_allocation_unfit"
        # 스톱이 블렌드 진입가의 이익 쪽에 있으면(부모가 이미 이겨 스톱이 진입 위로 올라간 경우)
        # 스톱에 닿아도 손실이 없다 — 청산 버퍼 축이 참여할 다리 자체가 없으므로 통과시킨다.
        if loss_side_stop and safe_leverage < approved_leverage:
            logger.info(
                "entry fill abandoned on realized allocation intent=%s symbol=%s "
                "approved_leverage=%s safe_leverage=%s blended_entry=%.8g stop=%s margin=%.6g",
                intent.intent_id, intent.symbol, approved_leverage, safe_leverage,
                blended_entry, approved_stop, posted_margin,
            )
            return "entry_fill_allocation_unfit"
        if symbol_notional > bracket.max_notional:
            # venue 리스크 브래킷의 명목 상한은 거래소 사실이고 **심볼 단위**다 — 06 도 같은 상한을
            # 같은 범위(심볼 전체 노출 차감)로 min-combine 후보에 쓴다. 실현 좌표에서 넘으면 이
            # 체결은 그 브래킷 아래에서 존재할 수 없다.
            logger.info(
                "entry fill abandoned on venue notional ceiling intent=%s symbol=%s "
                "symbol_notional=%.6g blended_notional=%.6g max=%.6g",
                intent.intent_id, intent.symbol, symbol_notional, blended_notional,
                bracket.max_notional,
            )
            return "entry_fill_allocation_unfit"
        return None

    def _fill_time_gate_reason(
        self,
        intent: EntryIntent,
        client_order_id: str,
        *,
        average_price: float,
        filled_quantity: float,
        requested_quantity: float,
        now: datetime,
        book: ShadowBook,
        # S07 (R4 §2-c): the ORDER's cumulative fill and its ORIGINAL requested quantity, supplied
        # ONLY by a TOP-UP attempt (the passive->taker fallback filling the residual of an
        # already-partially-filled order). Their presence is what arms the joint-allocation
        # re-check; every other check below judges the units being added right now.
        #
        # WHY THE SINGLE-SHOT PATH IS NOT ARMED (S07 검수, quant #11). ``allocation_version`` is
        # re-solved on every 5s gate tick, so "the allocation changed since approval" is true for
        # almost every fill. On the X6 single-shot path a refusal here does not release a residual —
        # it ABANDONS THE WHOLE FILL, and that path never tops the order up afterwards, so the leg
        # is simply lost. Applying it there would discard nearly every thin-book partial for a
        # re-check that authorizes nothing. R4's requirement is about the AUTHORIZATION OF A
        # RESIDUAL ("잔여를 옛 배분으로 자동 승인하지 않는다"), and the only path that actually
        # grants one is the top-up. That is the path this guards.
        order_filled_quantity: Optional[float] = None,
        order_requested_quantity: Optional[float] = None,
    ) -> Optional[str]:
        """fill-time 경제/자원 재검증 6종 — 거부 사유 토큰 또는 None (판정 SSOT).

        X6 단발 fill 과 passive taker fallback(maker E)이 같은 판정을 공유한다 — 두 사본이
        갈라지면 fallback 이 X6 이 거부할 체결을 통과시키는 이원화가 된다. 순서·사유 토큰·
        로그는 종전 인라인 구현 그대로다(관측 가능 거동 불변):

        1. 승인 stop/unit-risk/레버리지 판독 불가(fail closed)
           — ``entry_risk_budget_unreadable_at_fill``
        2. wrong-side fill(승인 stop 관통 — drift 비율은 V-형이라 표현 불가, 별도 사유 선행)
           — ``entry_fill_crosses_approved_stop``
        3. **실현 좌표의 경제기하 재해**(S03) — 실제 체결가·승인 stop·목표로 같은 계약
           (``solve_economic_geometry``)을 다시 풀어 왕복 비용을 갚지 못하면 포기
           — ``entry_geometry_invalid_at_fill``
        4. **실현 좌표의 배분 적합성**(S03, Codex REFUTE ③ + R2 항목 4) — 실제 체결가·**실제
           체결 수량**·최신 포지션(합산)·venue bracket 으로 증거금/청산 버퍼를 06 과 **같은 솔버**
           (``risk.liquidation.isolated_stop_leverage_cap``)로 다시 풀고, 필요 증거금이 **실제
           가용 증거금**(타 예약 차감·자기 예약은 체결분으로 치환)을 넘는지 따로 검사한다
           — ``entry_fill_allocation_unfit``. 입력 판독 실패는 통과가 아니라 포기다
           — ``entry_fill_allocation_unreadable``
        5. **공동 배분 재검**(S07, R4 §2-c) — **잔여 top-up** 시도인데 그 사이 공동 배분이
           교체됐다면, 그 잔여는 더 이상 그 배분이 승인한 것이 아니다(헤지 한쪽만 체결 = 위험
           감소가 아님). 잔여가 주문을 **완결시켜도** 대조한다(S07 검수 R2) — 같은 배분·배분
           기록 없음·단발 체결만 통과 — ``entry_fill_reallocation_required``
        6. 집행 호가 영역 fence(집행 book mid 가 트리거 선언 영역 밖 — mark-inside-band 는
           entry band, closed-reclaim 은 승인 stop~영역 스팬 천장) — ``entry_band_departed_at_fill``

        3 의 비용은 **청산 다리 것만** 청구한다 — 진입 슬리피지도 진입 지연 λ 도 이미 체결가에
        실현돼 있어 다시 물리면 이중 계상이다(교정 2차 2).

        3·4 는 옛 두 게이트(``target_reward_under_fee_floor_at_fill`` 수수료 하한 ·
        ``entry_risk_drift_exceeded_at_fill`` 고정 1.8 배 drift 상한)를 대체한다. 두 다이얼은
        S03 에서 기준값으로 강등됐고(DESIGN_V2_REBUILD §15.2), 그 자리를 **경제 조건 + 자원
        조건**이 대신한다: 예산의 2 배로 체결됐어도 목표가 그 비용을 갚고 청산 버퍼가 남으면
        좋은 거래이고, 예산 안에서 체결됐어도 목표가 비용에 먹혔거나 버퍼가 깨지면 나쁜 거래다.
        **"수량 불증가 ≠ 금액 위험 불증가"**(Codex): 06 이 승인한 수량이 그대로여도 불리하게
        체결되면 명목가·증거금·스톱 폭이 전부 커지므로 그 자원 조건은 실현 좌표에서 다시 풀어야
        한다 — 4 가 그 자리이며, 사라진 고정 1.8 배 상한을 **실제 자원 제약**이 대신한다.
        drift 비율 자체는 관측치로 계속 기록된다(``fill_risk_drift`` — 원장·데스크).

        durable 승인 사실(stop·unit risk·leverage)은 ``_place_protection`` 이 무장하는 바로 그
        행에서 읽는다 — 판정 기하와 보호 기하가 갈라질 수 없다(2026-07-28 원장 분해). 재해는
        승인이 남긴 그 레코드를 읽는 것이지 정책 스톱을 다시 유도하는 것이 아니다.

        **확정 체결은 보존한다:** 이 판정은 아직 원장에 없는 시뮬 체결에만 적용되고(거부 =
        기록 없이 포기) 이미 durable 로 확정된 체결분(maker 부분체결 등)은 되돌리지 않는다 —
        fallback 경로는 **잔여 taker 분** 가격·수량으로만 이 게이트를 통과시킨다.
        """
        approved_stop = self._effect_store.read_approved_stop_price(client_order_id)
        budgeted_risk_per_unit = self._effect_store.read_approved_unit_risk(client_order_id)
        # S03: 실현 좌표의 증거금/청산 적합성은 이 승인이 실제로 건 레버리지에서만 의미가 있다
        # (isolated = 포지션당 레버리지 1개). durable fact row 에서 읽으므로 crash-resume 후에도
        # 같은 값이고, 없으면 위 두 값과 같은 이유로 fail closed 한다.
        approved_leverage = self._effect_store.read_approved_leverage(client_order_id)
        if (
            approved_stop is None
            or budgeted_risk_per_unit is None
            or approved_leverage is None
        ):
            # Unmeasurable, so fail closed — without those facts the fill transaction itself
            # refuses a risk increase and ``_place_protection`` would raise AFTER the fill,
            # stranding a filled unprotected position on an unconsumed intent.
            return "entry_risk_budget_unreadable_at_fill"
        crossed_stop = (
            average_price <= approved_stop
            if intent.side is Side.LONG
            else average_price >= approved_stop
        )
        if crossed_stop:
            logger.info(
                "entry fill abandoned on a wrong-side fill intent=%s symbol=%s side=%s "
                "fill=%s approved_stop=%s",
                intent.intent_id, intent.symbol, intent.side.value,
                average_price, approved_stop,
            )
            return "entry_fill_crosses_approved_stop"
        # 실현 좌표에서 같은 계약을 다시 푼다. 좌표는 **승인이 남긴 durable 사실**(무장 stop)과
        # 실제 체결가다. 집행 tail 은 **0** 이다 — 진입측 슬리피지는 이미 ``average_price`` 에
        # 실현돼 있으므로 여기서 다시 더하면 같은 비용을 두 번 계상한다(비용 1 회 계상 계약).
        # 남는 비용은 청산까지의 왕복 집행 비용(수수료 + 양 다리 지연)이고 그것은 아래
        # ``round_trip_cost_fraction`` 이 그대로 청구한다.
        realized = solve_economic_geometry(
            side=intent.side,
            entry_reference=average_price,
            band_low=average_price,
            band_high=average_price,
            invalidation_price=approved_stop,
            target_near_edge=target_near_edge(intent),
            # 진입측 슬리피지는 **이미 실현**됐다(``average_price`` 안에 있다) — tail 을 다시
            # 더하면 같은 비용을 두 번 계상한다. 아직 발생하지 않은 청산 다리의 비용(수수료 +
            # 지연)만 ``realized_entry_cost_rates`` 가 청구하므로 "실현분은 가격에, 미실현분은
            # 비용에"라는 분리가 유지된다(Codex REFUTE 2·R2 항목 2).
            execution_cost_tail_r=0.0,
            cost_r_denominator_quote=1.0,
            # 진입 지연 λ 도 같은 이유로 이미 체결가 안에 있다 — 왕복 요율을 통째로 물리면
            # 그 λ 를 두 번 청구해, 실제로는 이기는 체결을 거부한다(반례: LONG e_f 100.01 ·
            # T 100.125 → 이중 청구 -0.005081 거부 vs 정직한 현금손익 +0.004925006).
            cost_rates=self._limits.realized_entry_cost_rates,
            armed_stop_override=approved_stop,
        )
        drift = fill_risk_drift(
            fill_price=average_price,
            stop_price=approved_stop,
            budgeted_risk_per_unit=budgeted_risk_per_unit,
        )
        if realized.verdict is GeometryVerdict.INVALID:
            logger.info(
                "entry fill abandoned on realized geometry intent=%s symbol=%s reasons=%s "
                "fill=%s stop=%s budgeted_risk_per_unit=%s drift=%.3f",
                intent.intent_id, intent.symbol, ",".join(realized.reasons),
                average_price, approved_stop, budgeted_risk_per_unit, drift,
            )
            return "entry_geometry_invalid_at_fill"
        allocation_reason = self._fill_allocation_reason(
            intent,
            average_price=average_price,
            filled_quantity=filled_quantity,
            approved_stop=approved_stop,
            approved_leverage=approved_leverage,
            budgeted_risk_per_unit=budgeted_risk_per_unit,
            drift=drift,
            now=now,
        )
        if allocation_reason is not None:
            return allocation_reason
        # S07 (R4 §2-c): TOPPING UP a partially filled order under a REPLACED joint allocation is
        # not authorized by it. Armed only when the caller states the ORDER-level fill state (see
        # the parameter note on why the single-shot path is deliberately not armed).
        if order_filled_quantity is not None and order_requested_quantity is not None:
            reallocation_reason = self._reallocation_reason(
                intent,
                client_order_id,
                filled_quantity=order_filled_quantity,
                requested_quantity=order_requested_quantity,
            )
            if reallocation_reason is not None:
                return reallocation_reason
        # 집행 호가 band fence — 허용 영역은 pre-claim 게이트(``_prepare_and_claim``)와 **같은
        # 트리거 선언**에서 나온다. 두 지점이 서로 다른 영역을 쓰면 pre-claim 이 통과시킨 진입을
        # 이 게이트가 terminal 로 버려(보류 아님·소비됨) reclaim 계열 확정이 그대로 죽는다.
        # reclaim 영역의 두 끝은 바로 위·아래 형제 재검이 realized fill 에 이미 집행하는 것과
        # 동일하다(아래 = ``entry_fill_crosses_approved_stop``, 위 = ``reclaim_region_span_mult``) —
        # 여기서는 그 영역을 집행 book mid 에 적용할 뿐 새 상수는 없다.
        #
        # 두 지점이 같은 영역을 쓴다는 근거(S03 개정, quant REFUTE S3-3): 스톱은 **양쪽 모두**
        # 도면의 구조 무효화 경계다 — 06 은 더 이상 정책 스톱을 발명하지 않으므로(``risk/engine``:
        # 위험 비율이 스톱을 정하던 구조는 §15.4 로 폐지) 여기서 읽는 durable 승인 stop 과
        # pre-claim 이 읽는 intent 의 invalidation 은 **같은 가격**이다. 자(R)도 같은 함수
        # (``sizing_risk_per_unit`` — 선언 기하만으로 결정)에서 나온다. 옛 논거("06 이 stop 을
        # 넓히면 두 영역도 같이 넓어진다")는 그 발명이 사라지면서 근거 자체가 없어졌고, 승인
        # unit risk(호가 반영)를 자로 쓰면 오히려 두 영역이 갈라진다.
        # 영역 모양은 pre-claim 과 동일하다: **밴드를 확정 방향으로 넓힌 상위집합**이지 stop 기준
        # 평행이동이 아니다. 근단을 stop 에 두면 (stop, band.low) — 되돌파가 **반증된** 구간 — 이
        # 통째로 허용된다(적대검수 S1). 원단에 ``max`` 를 쓰는 이유도 같다: 천장은 논지 무효화선에서
        # 나오고 밴드는 앵커 기하라, 얇은 경계에서는 천장이 밴드 안으로 들어와 선언된 영역을 통째로
        # 배제해 버린다.
        exec_mid = (book.bids[0].price + book.asks[0].price) / 2.0
        region = entry_region_verdict(
            side=intent.side,
            entry_band=intent.entry_band,
            stop_price=approved_stop,
            # pre-claim 과 **같은 자**(선언 기하만으로 정해지는 |밴드 손실측 끝 − 무장 스톱|).
            # durable 승인 unit risk 를 쓰면 승인 시점 호가가 영역을 넓혀, pre-claim 이 보류한
            # 위치를 체결 fence 가 통과시키는 반대 방향의 이원화가 된다(quant REFUTE S3-3).
            risk_per_unit=sizing_risk_per_unit(
                side=intent.side,
                entry_reference=intent.entry_band.reference,
                band_low=intent.entry_band.low,
                band_high=intent.entry_band.high,
                armed_stop=approved_stop,
            ),
            region_span_mult=self._geometry_policy.reclaim_region_span_mult,
            confirmed_beyond_band=intent.trigger_evidence.confirmed_beyond_band,
            mid_price=exec_mid,
        )
        if not region.acceptable:
            logger.info(
                "entry fill abandoned: %s %s executing-book mid %.8g outside the %s region "
                "[%.8g, %.8g] (band_departed_at_fill)",
                intent.symbol, intent.side.value, exec_mid, region.label,
                region.low, region.high,
            )
            return "entry_band_departed_at_fill"
        return None

    # -- maker E: passive(resting) 진입 lane -------------------------------------------------
    # 설계 SSOT = 01_flow_V3/07_execute/MAKER_WIRING_DESIGN.md §③⑤. 수명주기:
    #   claim 성공 → _accept_passive_entry (durable 큐 상태 + NEW, 수렴형 2-txn)
    #   → collector 가 tape 를 전진 → _drive_passive_entry 가 매 tick:
    #     delta 기록(누적→delta 변환·maker fee 명시) → 동결/재검증/무효화 → interim 보호
    #     (STOP generation) → terminal(fill/expire/cancel) 정산 → 만료 시 taker fallback
    #     (같은 logical plan — 새 client id·새 reservation 금지).
    # 모든 판정 재료는 durable(passive row·projection·order facts)이라 crash-retry 는 어느
    # 지점에서든 같은 상태로 수렴한다.

    @staticmethod
    def _passive_fill_event_id(
        client_order_id: str,
        status: ExecutionStatus,
        source_sequence: int,
        cursor: object,
    ) -> str:
        # seq 와 tape cursor 를 함께 편입 — "기록 전 크래시 후 tape 만 전진" 재시도가 같은
        # seq 에 다른 누적치를 실어도 id 가 갈라져 digest 충돌이 없다(미커밋 id 는 잔존하지
        # 않으므로 안전). fallback 은 cursor 대신 'fb' 토큰.
        return "|".join(
            (
                _PASSIVE_EVENT_MODEL_VERSION,
                client_order_id,
                status.value,
                str(source_sequence),
                f"a{cursor}",
            )
        )

    def _record_passive_new(
        self, client_order_id: str, accepted_at: datetime, lease: OwnerLease
    ) -> None:
        """NEW(working, fill 0) 기록 — accepted_at 이 durable 이라 crash-replay byte-identical."""
        self._record_execution(
            ExecutionEvent(
                event_id=self._event_id(
                    _PASSIVE_EVENT_MODEL_VERSION, client_order_id, ExecutionStatus.NEW
                ),
                client_order_id=client_order_id,
                exchange_order_id=self._exchange_order_id(client_order_id),
                status=ExecutionStatus.NEW,
                cumulative_filled_quantity=0.0,
                average_fill_price=None,
                source_sequence=1,
                observed_at=accepted_at,
            ),
            lease,
        )

    def _accept_passive_entry(
        self,
        intent: EntryIntent,
        client_order_id: str,
        plan: EntryExecutionPlan,
        lease: OwnerLease,
        now: datetime,
    ) -> EntryExecutionOutcome:
        """claim 성공 직후 resting maker 안착 — accept(큐 상태)와 NEW 를 수렴형 순서로.

        원자 트랜잭션이 아니라 **결정론 수렴**이 계약이다: ①accept_passive_order(멱등,
        divergent 거부) ②NEW 기록(id/digest 가 durable accepted_at 에서 재구성) — 어느
        사이에서 죽어도 ``_resume_passive_claim`` 이 같은 상태로 재도달한다. accept 가
        durable 화되기 **전** 크래시만이 복구 불가(acceptance book 소실)라 fail-closed
        방면된다."""
        depth = self._book_source.depth(intent.symbol, self._depth_limit)
        book = self._shadow_book(intent.symbol, depth)
        accepted_at = book.as_of
        try:
            state = open_passive_state(
                side=intent.side,
                limit_price=plan.limit_price,
                book=book,
                cancellation_credit_ratio=self._passive_cancellation_credit_ratio,
            )
        except ValueError:
            # resolver 는 결정 시점 quote 로 비교차를 보장했지만 accept book 은 그 뒤의 독립
            # read 다 — 그 사이 이동으로 limit 이 교차하면 post-only 는 안착 자체가 불가.
            # claim 이 이미 durable 이므로 hold 가 아니라 fail-closed 방면이 정직하다(재시도
            # 는 다음 qualifying closed bar 가 새 intent 로 mint).
            logger.info(
                "passive accept refused: %s %s limit %.8g crossed the accept book — "
                "releasing the claim (passive_limit_crossed_at_accept)",
                intent.symbol, intent.side.value, plan.limit_price,
            )
            reason = self._effect_store.resume_entry_or_abandon(
                client_order_id,
                accepted_at,
                lease,
                forced_reason="passive_limit_crossed_at_accept",
            )
            if reason is None:
                raise RuntimeError("passive accept crossing deny did not abandon")
            self._resolve_zero_exposure_intent(intent, accepted_at)
            return EntryExecutionOutcome.CLAIM_DENIED
        projection = self._effect_store.read_projection(client_order_id)
        deadline = accepted_at + timedelta(seconds=plan.max_wait_seconds)
        try:
            self._effect_store.accept_passive_order(
                client_order_id=client_order_id,
                symbol=intent.symbol,
                side=intent.side,
                requested_quantity=projection.requested_quantity,
                limit_price=plan.limit_price,
                accepted_at=accepted_at,
                deadline=deadline,
                book_frame_id=book.source_frame_id,
                state=state,
                wait_loss_budget_quote=(
                    None if plan.comparison is None else plan.comparison.wait_loss_budget_quote
                ),
            )
        except EntrySetupTerminalConflict as conflict:
            reason = self._effect_store.resume_entry_or_abandon(
                client_order_id,
                accepted_at,
                lease,
                forced_reason=conflict.reason,
            )
            if reason is None:
                raise RuntimeError("terminal passive accept deny did not abandon")
            refusal = self._intent_refusal(intent, accepted_at)
            self._resolve_zero_exposure_intent(
                intent,
                accepted_at,
                event_kind=(
                    refusal[1] if refusal is not None else EntryEventType.RISK_DENIED
                ),
                reason=(refusal[0] if refusal is not None else reason),
            )
            return self._refusal_outcome(reason=reason)
        self._record_passive_new(client_order_id, accepted_at, lease)
        logger.info(
            "passive maker accepted %s %s limit=%.8g qty=%.10g queue_ahead=%.10g "
            "deadline=%s (%s)",
            intent.symbol, intent.side.value, plan.limit_price,
            projection.requested_quantity, state.effective_queue_remaining,
            deadline.isoformat(), ",".join(plan.reasons),
        )
        return EntryExecutionOutcome.RESTING

    def _resume_passive_claim(
        self,
        intent: EntryIntent,
        client_order_id: str,
        lease: OwnerLease,
        now: datetime,
    ) -> EntryExecutionOutcome:
        """PREPARED 로 남은 LIMIT claim 의 crash-resume — accept 유무가 durable 분기다."""
        row = self._effect_store.read_passive_order(client_order_id)
        if row is None:
            # claim 은 durable 인데 acceptance(큐 상태)가 기록되기 전 크래시 — 그때의
            # 호가는 사라졌고 지금 book 으로 대체하면 "언제부터 쉬었나"가 조작된다(큐
            # 위치 위조). fail-closed 방면이 정직하다(자본 격리 해제·기회는 재도출).
            reason = self._effect_store.resume_entry_or_abandon(
                client_order_id, now, lease, forced_reason="passive_accept_lost"
            )
            if reason is None:
                raise RuntimeError("passive accept-lost deny did not abandon")
            self._resolve_zero_exposure_intent(intent, now)
            return EntryExecutionOutcome.CLAIM_DENIED
        self._record_passive_new(client_order_id, row.accepted_at, lease)
        projection = self._effect_store.read_projection(client_order_id)
        return self._drive_passive_entry(intent, projection, row, lease, now)

    def _drive_passive_entry(
        self,
        intent: EntryIntent,
        projection: ExecutionProjection,
        row: PassiveOrderRow,
        lease: OwnerLease,
        now: datetime,
    ) -> EntryExecutionOutcome:
        client_order_id = projection.client_order_id
        resolution = self._effect_store.pending_passive_conflict_resolution(
            client_order_id
        )
        recovery_command_id: str | None = None
        recovery_proof = None
        # A RECOVER command is not permission to clear the conflict. The collector first
        # attaches a contiguous public-tape proof; this entry lane applies that proof under
        # the same effect-outbox fence used by every economic mutation, then re-reads truth.
        if (
            row.coverage_state != "ok"
            and resolution is not None
            and resolution.action is PassiveConflictResolutionAction.RECOVER
        ):
            proof = self._effect_store.passive_recovery_proof(resolution.command_id)
            if proof is not None:
                recovery_proof = proof
                recovery_command_id = resolution.command_id
                if row.coverage_state == resolution.expected_coverage_state:
                    self._effect_store.apply_passive_conflict_recovery(
                        resolution.command_id,
                        state=proof.state,
                        coverage_as_of=proof.coverage_as_of,
                        lease=lease,
                        proof_digest=proof.proof_digest,
                        proven_through_aggregate_id=proof.proven_through_aggregate_id,
                        applied_at=now,
                        terminal_reason=proof.terminal_reason,
                    )
                elif row.coverage_state != f"recovering:{resolution.command_id}":
                    raise RuntimeError("passive recovery state diverged from its command")
                refreshed_row = self._effect_store.read_passive_order(client_order_id)
                if refreshed_row is None:
                    raise RuntimeError("recovered passive row disappeared")
                row = refreshed_row
                projection = self._effect_store.read_projection(client_order_id)
        # A. tape 가 관측한 체결을 먼저 기록한다 — 사실이 판정에 앞선다. claim 이후 kill 이
        # 전진했거나(authority 가드) reservation 이 이미 방면됐다면(released-cap 가드) fill
        # 트랜잭션이 기록을 거부한다: 그 체결들은 더 이상 승인된 리스크 증가가 아니라 우리
        # 것이 아니다(정책 3 — 기록된 것까지가 포지션 진실). 거부 자체가 취소 판정이 된다
        # (아래 C) — 여기서 삼키지 않으면 매 tick 같은 예외로 도는 무한 재시도가 된다.
        refused_reason: Optional[str] = None
        delta = row.state.filled_quantity - projection.cumulative_filled_quantity
        if delta > _FILL_COMPLETE_TOLERANCE:
            try:
                projection = self._record_passive_delta(intent, projection, row, lease, now)
            except KillReTripConflict:
                # Covers both an actively tripped kill and trip->clear: the monotonic
                # claim-time epoch proves entry authority advanced in either case.
                refused_reason = "entry_authority_advanced"
            except ReleasedReservationConflict:
                refused_reason = "reservation_released"
        # A committed partial fill is already position truth. Protect it before ANY branch can
        # freeze or cancel the unknowable residual; waiting for the next tick creates a real
        # unprotected interval when invalidation and a tape delta arrive together.
        if projection.status is ExecutionStatus.PARTIALLY_FILLED:
            self._arm_interim_passive_protection(intent, projection, lease, now)
            projection = self._effect_store.read_projection(client_order_id)
        # B. coverage conflict 동결: 전진도 취소도 추정하지 않는다(UNKNOWN_DATA — 설계 §②).
        # 신규 same-symbol risk-increase 는 claim 게이트가 이미 차단 중이고, 해소는 운영
        # 판단이다(침묵 복구 금지).
        if row.coverage_state != "ok":
            # UNKNOWN tape freezes only the unknowable residual. A delta already committed
            # above is durable position truth and must receive its risk-reducing STOP even
            # when the remaining tape cannot be advanced. Otherwise the fail-closed branch
            # itself strands an open, manage-invisible position without protection.
            if projection.status is ExecutionStatus.PARTIALLY_FILLED:
                self._arm_interim_passive_protection(intent, projection, lease, now)
                projection = self._effect_store.read_projection(client_order_id)
            elif projection.status is ExecutionStatus.FILLED:
                self._place_protection(intent, projection, lease, now)
                projection = self._effect_store.read_projection(client_order_id)
            resolution = self._effect_store.pending_passive_conflict_resolution(
                client_order_id
            )
            if recovery_command_id is not None:
                if recovery_proof is None:
                    raise RuntimeError("passive recovery lost its stored proof")
                if refused_reason is not None:
                    if refused_reason == "entry_authority_advanced":
                        # A resting maker fill can be published after the kill epoch advances
                        # even though its market event preceded the instant we requested cancel.
                        # Latch that instant, keep the recovery material, and retry: once tape
                        # coverage reaches the cutoff, _record_passive_delta uses the narrow
                        # cutoff-proof path instead of misclassifying historical fact as a new
                        # post-kill entry. Never seal it as rejected on this first observation.
                        if row.cancel_requested_at is None:
                            self._effect_store.cancel_passive_order(
                                client_order_id,
                                reason=refused_reason,
                                expected_version=row.version,
                                requested_at=now,
                            )
                        return EntryExecutionOutcome.RESTING
                    # The raw tape proof remains immutable, but policy 3 can reject its
                    # economic attribution when entry authority advanced after claim (or an
                    # old deployment already released the cap). Persist that distinction as
                    # a terminal disposition; otherwise tape>projection can never converge
                    # and the same-symbol block becomes permanent.
                    disposition_reason = (
                        f"recovered_fill_rejected:{refused_reason}"
                    )
                    if row.working:
                        if not self._effect_store.cancel_passive_order(
                            client_order_id,
                            reason=disposition_reason,
                            expected_version=row.version,
                            requested_at=now,
                        ):
                            return EntryExecutionOutcome.RESTING
                        refreshed = self._effect_store.read_passive_order(client_order_id)
                        if refreshed is None:
                            raise RuntimeError("rejected recovery passive row disappeared")
                        row = refreshed
                    terminal_outcome = self._settle_terminal_passive(
                        intent,
                        projection,
                        row,
                        lease,
                        now,
                        refused_reason=disposition_reason,
                    )
                    self._effect_store.finalize_passive_conflict_recovery(
                        recovery_command_id, lease=lease, now=now
                    )
                    return terminal_outcome
                if recovery_proof.terminal_reason is not None:
                    self._effect_store.mark_passive_recovery_terminal(
                        recovery_command_id, lease=lease, now=now
                    )
                    terminal_row = self._effect_store.read_passive_order(client_order_id)
                    if terminal_row is None:
                        raise RuntimeError("terminal passive recovery row disappeared")
                    terminal_outcome = self._settle_terminal_passive(
                        intent,
                        projection,
                        terminal_row,
                        lease,
                        now,
                        refused_reason=refused_reason,
                    )
                    self._effect_store.finalize_passive_conflict_recovery(
                        recovery_command_id, lease=lease, now=now
                    )
                    return terminal_outcome
                self._effect_store.finalize_passive_conflict_recovery(
                    recovery_command_id, lease=lease, now=now
                )
                refreshed_row = self._effect_store.read_passive_order(client_order_id)
                if refreshed_row is None:
                    raise RuntimeError("finalized passive recovery row disappeared")
                row = refreshed_row
                if row.coverage_state != "ok":
                    return EntryExecutionOutcome.RESTING
            if (
                row.coverage_state != "ok"
                and
                resolution is not None
                and resolution.action is PassiveConflictResolutionAction.ABANDON
            ):
                cancel_event = None
                if projection.cumulative_filled_quantity == 0.0:
                    cancel_event = ExecutionEvent(
                        event_id=self._passive_fill_event_id(
                            client_order_id,
                            ExecutionStatus.CANCELED,
                            projection.last_source_sequence + 1,
                            row.state.last_aggregate_id,
                        ),
                        client_order_id=client_order_id,
                        exchange_order_id=self._exchange_order_id(client_order_id),
                        status=ExecutionStatus.CANCELED,
                        cumulative_filled_quantity=0.0,
                        average_fill_price=None,
                        source_sequence=projection.last_source_sequence + 1,
                        observed_at=now,
                    )
                self._effect_store.apply_passive_conflict_abandon(
                    resolution.command_id,
                    lease=lease,
                    now=now,
                    cancel_event=cancel_event,
                )
                return (
                    EntryExecutionOutcome.CLAIM_DENIED
                    if projection.cumulative_filled_quantity == 0.0
                    else (
                        EntryExecutionOutcome.FILLED
                        if projection.status is ExecutionStatus.FILLED
                        else EntryExecutionOutcome.PARTIALLY_FILLED
                    )
                )
            if row.coverage_state != "ok":
                logger.error(
                    "passive maker frozen on tape conflict %s %s (%s) — no advance, no cancel; "
                    "operator resolution required",
                    row.symbol, client_order_id, row.coverage_state,
                )
                return EntryExecutionOutcome.RESTING
        try:
            declaration_reason = self._scenario_store.read_entry_declaration_denial(
                intent.scenario_id, decision_as_of=now
            )
        except EntryDeclarationInvalid:
            # Corruption forbids new risk but must not strand an accepted maker obligation.
            # Facts and STOP protection above are complete before this explicit cancellation.
            logger.error("invalid entry declaration for accepted order %s", client_order_id, exc_info=True)
            declaration_reason = "entry_declaration_invalid"
        refused_reason = refused_reason or declaration_reason
        if row.working:
            # C. 라이브 재검증(authority·reservation) + 무효화 mark-감시. 기록 거부가
            # 있었다면 그 사유 자체가 판정이다.
            reason = refused_reason or row.cancel_reason
            if reason is None:
                reason = self._effect_store.reverify_working_entry(
                    client_order_id, now
                )
            if reason is None:
                refusal = self._intent_refusal(intent, now)
                reason = None if refusal is None else refusal[0]
            if reason is not None:
                return self._cancel_working_passive(
                    intent, projection, row, lease, now, reason=reason
                )
            # D. 계속 resting — partial 이면 interim 보호(STOP generation)만 최신화.
            if projection.status is ExecutionStatus.PARTIALLY_FILLED:
                self._arm_interim_passive_protection(intent, projection, lease, now)
            return EntryExecutionOutcome.RESTING
        return self._settle_terminal_passive(
            intent, projection, row, lease, now, refused_reason=refused_reason
        )

    def _record_passive_delta(
        self,
        intent: EntryIntent,
        projection: ExecutionProjection,
        row: PassiveOrderRow,
        lease: OwnerLease,
        available_at: datetime,
    ) -> ExecutionProjection:
        """durable 누적(tape) → delta 이벤트 변환 — maker fee 명시(폴백 taker 과금 차단)."""
        client_order_id = projection.client_order_id
        cumulative = row.state.filled_quantity
        complete = (
            projection.requested_quantity - cumulative <= _FILL_COMPLETE_TOLERANCE
        )
        status = (
            ExecutionStatus.FILLED if complete else ExecutionStatus.PARTIALLY_FILLED
        )
        sequence = projection.last_source_sequence + 1
        observed_at = row.state.last_event_time
        if observed_at is None:
            raise RuntimeError("filled passive tape state must carry an event time")
        if row.cancel_requested_at is not None:
            # The durable tape may advance its cursor beyond the cancellation instant solely to
            # prove completeness. Its fill quantity is cutoff-bounded by the collector, so stamp
            # this economic delta no later than that exact boundary.
            observed_at = min(observed_at, row.cancel_requested_at)
        delta = cumulative - projection.cumulative_filled_quantity
        # fee_quote 는 이 이벤트 delta 의 수수료다(누적 금지 — lifecycle 계약). passive
        # 체결은 전량 limit 가격이므로 누적 평균가도 limit 그 자체다.
        fee_quote = delta * row.limit_price * self._maker_fee_rate
        markers = (
            ()
            if intent.leg_role is LegRole.ADD
            else self._charter_markers(intent, projection, row.limit_price)
        )
        return self._record_execution(
            ExecutionEvent(
                event_id=self._passive_fill_event_id(
                    client_order_id, status, sequence, row.state.last_aggregate_id
                ),
                client_order_id=client_order_id,
                exchange_order_id=self._exchange_order_id(client_order_id),
                status=status,
                cumulative_filled_quantity=cumulative,
                average_fill_price=row.limit_price,
                source_sequence=sequence,
                observed_at=observed_at,
                available_at=max(available_at, observed_at),
                fee_quote=fee_quote,
                liquidity_role="maker",
            ),
            lease,
            position_markers=markers,
            passive_cancel_cutoff_at=row.cancel_requested_at,
        )

    def _premise_refusal(self, intent: EntryIntent, now: datetime) -> Optional[str]:
        """U3 — re-check the intent's three premises against the CURRENT observation.

        THE STAGE BINDING, stated precisely (safety REFUTE S2-4, 2026-09-13 — the first draft
        over-claimed here). ``_intent_refusal`` is the entry lane's single refusal seam and it is
        called from six places; three of them are GATES that can stop the lane, three are
        failure-branch calls that only LABEL an outcome already decided:

          * intent + reservation + submit (GATE) — ``_process_intent`` head. It runs before the
            CLAIMED crash-resume fill, and, on the fresh path, immediately before
            ``_prepare_and_claim`` creates the reservation and claims the order **in the same
            tick**. So the premise is verified at the head of the tick that reserves and submits;
            it is NOT re-read again between prepare and claim (those are sub-second apart and
            read the same two sources, so a second read buys no information and costs a store
            round trip per intent);
          * pending (GATE) — ``_drive_passive_entry`` on every tick a maker order is still
            working, and ``_attempt_taker_fallback`` before the fallback;
          * label-only — the three post-conflict calls (``EntrySetupTerminalConflict`` /
            ``KillReTripConflict`` recovery, and the non-CLAIMED claim result) supply the
            terminal event kind for a decision already taken elsewhere.

        One call site here therefore covers every GATE, and no stage can be forgotten later by
        adding a branch that skips a bespoke premise call.

        SOURCES, and why each is the honest one:
          * the stored candidate + leg spec (``read_entry_premise_context``) — the declaration
            the intent rode, re-read from the durable row rather than from the intent itself;
          * the coherent snapshot registry (``current(now)``) — the SAME PIT-bounded mark/regime
            view the watcher and the portfolio reducer read, so the entry lane cannot judge the
            live premise against a frame from the decision clock's future or a stale one.

        UNOBSERVED IS NOT BREACHED: a missing snapshot source, a missing symbol frame or an
        unreadable scenario row yields ``None`` (proceed). ``entry/premise`` documents why, and
        every fail-closed guard in this lane (kill authority, 06, the invalidation boundary, the
        duplicate guard) is untouched by that choice.
        """
        if intent.premise is None:
            return None
        try:
            context = self._scenario_store.read_entry_premise_context(
                intent.scenario_id, intent.leg_id
            )
        except Exception as exc:  # noqa: BLE001 — an unreadable declaration is UNOBSERVED
            # SURFACED, not swallowed (astra A7 ⑦): a debug-only line meant the one fault that
            # silently disables this guard was invisible at the default level.
            logger.warning(
                "entry premise declaration unreadable intent=%s — the birth/trigger axes are "
                "treated as UNOBSERVED for this tick (%s: %s)",
                intent.intent_id, type(exc).__name__, exc, exc_info=True,
            )
            context = EntryPremiseContext(None, None, None, True, None)
        conditions, unobserved = None, context.validation_unobserved_reason
        observed_snapshot = None
        if self._snapshot_source is None:
            # NOT a successful re-validation (astra A7b S2): a lane composed without a snapshot
            # registry never LOOKED at the persistent axis, and U3b still stamped the refresh.
            unobserved = unobserved or "no_snapshot_source"
        else:
            try:
                snapshot = self._snapshot_source.current(now).get(intent.symbol)
            except Exception as exc:  # noqa: BLE001 — same contract as the other axis
                logger.warning(
                    "entry premise observation unreadable intent=%s — the persistent axis is "
                    "treated as UNOBSERVED for this tick (%s: %s)",
                    intent.intent_id, type(exc).__name__, exc, exc_info=True,
                )
                snapshot, unobserved = None, "observation_read_failed"
            else:
                # PIT GATE (astra A7 S0). The registry bounds the BAR watermark and the frame age,
                # not the frame's knowledge clock — a snapshot captured AFTER ``now`` can come back
                # and its regime would then cancel an entry decided before that frame could have
                # been seen. Bound both clocks here, where the decision instant is known.
                conditions, why = observable_conditions(snapshot, decision_at=now)
                if why is None:
                    observed_snapshot = snapshot
                if why is not None:
                    unobserved = unobserved or why
                    logger.info(
                        "entry premise observation not usable at the decision clock intent=%s "
                        "symbol=%s now=%s (%s) — persistent axis UNOBSERVED",
                        intent.intent_id, intent.symbol, now.isoformat(), why,
                    )
        # PIT GATE ON THE PROOF'S OWN KNOWLEDGE CLOCK (astra A7b S0, reproduced). The digest says
        # WHICH question the closed-bar proof answered; ``available_at`` says WHEN we could know
        # it. A writer may legitimately CAS a new contract whose availability lies ahead of this
        # decision instant (``apply_leg_validation`` only forbids availability RETREATING), and
        # U3b compared the digest anyway — cancelling a live intent for a "declaration change"
        # that had not yet happened as far as this lane could see. Unobserved, never breached.
        contract_digest = context.validation_contract_digest
        available_at = context.validation_available_at
        if (
            contract_digest is not None
            and isinstance(available_at, datetime)
            and available_at > now
        ):
            unobserved = unobserved or (
                f"validation_available_after_decision:{available_at.isoformat()}"
            )
            contract_digest = None
            logger.info(
                "entry premise validation contract is not yet knowable intent=%s available_at=%s "
                "now=%s — trigger axis UNOBSERVED",
                intent.intent_id, available_at.isoformat(), now.isoformat(),
            )
        # U3e STRUCTURE AXIS. Built from the SAME PIT-bounded frame the persistent axis just
        # accepted, so the book's ``watermark`` is that frame's ``coherent_watermark`` and no
        # second observation source is introduced. A build failure is UNOBSERVED, never a breach.
        level_book = None
        if observed_snapshot is not None and self._level_config is not None:
            try:
                level_book = build_level_book(observed_snapshot, self._level_config)
            except Exception as exc:  # noqa: BLE001 — an unbuildable book is UNOBSERVED
                logger.warning(
                    "entry premise level book unbuildable intent=%s symbol=%s (%s: %s) — the "
                    "structure axis is UNOBSERVED for this tick",
                    intent.intent_id, intent.symbol, type(exc).__name__, exc,
                )
                level_book = None
        # CLOCK RETREAT, REPORTED ON ITS OWN (astra A7d ⑥). U3d only printed the four clocks as
        # part of a refusal line, so a decision clock that had fallen BEHIND our own durable
        # proof — the condition the floor silently protects against — left no trace at all
        # unless some other axis happened to break. It is an OBSERVATION, never a refusal: the
        # clock axis judges the birth proof only (see the refusal log below for why).
        retreat_floor = self._premise_floor(intent.intent_id, reread_durable=False)
        if retreat_floor is not None and retreat_floor > now and (
            self._premise_retreat_logged.get(intent.intent_id) != retreat_floor
        ):
            self._premise_retreat_logged[intent.intent_id] = retreat_floor
            logger.warning(
                "entry premise decision clock is BEHIND its durable proof intent=%s symbol=%s "
                "durable_refresh=%s decided_at=%s birth_proof=%s — the cancellation floor holds "
                "at the durable instant; no entry is refused on this",
                intent.intent_id, intent.symbol, retreat_floor.isoformat(), now.isoformat(),
                intent.premise.validated_through.isoformat(),
            )
        reason = premise_refusal(
            intent.premise,
            candidate=context.candidate,
            conditions=conditions,
            leg=context.leg,
            validation_contract_digest=contract_digest,
            decision_at=now,
            level_book=level_book,
            target_policy=self._structural_target_policy,
        )
        if reason is None and unobserved is None and conditions is not None and (
            context.candidate is not None and context.leg is not None
        ) and (self._level_config is None or level_book is not None):
            # REFRESH, and ONLY after every axis was actually read against a live source (astra
            # A7 ⑥ + A7b S2). U3b refreshed whenever nothing came back UNOBSERVED, which was also
            # true when there was no source to read at all — so "re-validated at t" could mean
            # "we looked at nothing at t". The instant is both kept in memory (the floor for this
            # tick's durable stamps) and written to the intent's own durable column, so a restart
            # does not silently rewind the proof to its publication time.
            floor = self._premise_floor(intent.intent_id, reread_durable=False)
            # MONOTONIC (astra A7c S0): a decision clock BEHIND a proof we already hold is a
            # clock retreat, and a retreat must not lower the floor a later cancellation is
            # stamped against. The cache keeps the maximum; the durable row is only touched
            # when the instant genuinely advances, so a same-instant or retreating tick takes
            # NO write lock at all (astra A7c S2).
            self._premise_revalidated[intent.intent_id] = (
                now if floor is None else max(floor, now)
            )
            if floor is None or now > floor:
                # QUEUED, not written here (astra A7d §7): the tick flushes every advance in one
                # transaction so N READY intents cost one writer lock, not N.
                self._premise_refresh_pending[intent.intent_id] = now
        if reason is not None:
            # FOUR CLOCKS, ALWAYS TOGETHER (astra A7c ⑥). A clock-fault refusal is only
            # diagnosable if an operator can see WHICH clock disagreed with which:
            #   * ``birth_proof``      — the intent row's immutable ``validated_through``;
            #   * ``durable_refresh``  — the LATEST re-verification we persisted for it;
            #   * ``decided_at``       — the tick this verdict was reached on;
            #   * ``knowledge_at``     — the execution clock the receipt will be floored to.
            #
            # WHICH ONE THE CLOCK AXIS JUDGES, stated because the two are not equivalent: the
            # refusal compares the BIRTH PROOF only. An intent row claiming verification at an
            # instant that has not happened is self-contradictory and cancelling it costs one
            # setup. A durable refresh ahead of the decision clock means the HOST clock
            # retreated, which is true of every live intent at once — refusing on it would turn
            # one clock step into a book-wide supply outage, the exact failure this project has
            # already paid for twice (E-5). The retreat is handled where it does damage instead:
            # ``_premise_floor`` keeps the cancellation cutoff at the durable maximum so no
            # already-executed fill is censored, and this line makes the retreat visible.
            durable_refresh = self._premise_floor(intent.intent_id, reread_durable=True)
            knowledge_at = self._knowledge_clock()
            logger.info(
                "entry premise no longer holds intent=%s symbol=%s reason=%s birth_proof=%s "
                "durable_refresh=%s decided_at=%s knowledge_at=%s",
                intent.intent_id, intent.symbol, reason,
                intent.premise.validated_through.isoformat(),
                "none" if durable_refresh is None else durable_refresh.isoformat(),
                now.isoformat(),
                knowledge_at.isoformat() if isinstance(knowledge_at, datetime) else "unreadable",
            )
        return reason

    def _flush_premise_refreshes(self) -> None:
        """Commit this tick's premise refreshes in one transaction, and measure it.

        Instrumented because the reviewer's objection was about CONTENTION, not correctness: a
        latency line and an explicit failure line are what make "one lock per tick" checkable
        in the live log instead of asserted here. A failure is never permission — the in-memory
        floor still holds for this process and the next tick re-queues the advance.
        """
        pending, self._premise_refresh_pending = self._premise_refresh_pending, {}
        if not pending:
            return
        started = time.perf_counter()
        try:
            advanced = self._scenario_store.record_premise_revalidations(pending)
        except Exception as exc:  # noqa: BLE001 — evidence, never permission
            logger.warning(
                "entry premise refresh batch failed intents=%d elapsed_ms=%.1f (%s: %s) — the "
                "in-memory floors still hold and the next tick retries",
                len(pending), (time.perf_counter() - started) * 1000.0,
                type(exc).__name__, exc,
            )
            return
        logger.debug(
            "entry premise refresh batch intents=%d advanced=%d elapsed_ms=%.1f",
            len(pending), advanced, (time.perf_counter() - started) * 1000.0,
        )

    def _premise_floor(
        self, intent_id: str, *, reread_durable: bool
    ) -> Optional[datetime]:
        """The last instant this intent's premises are KNOWN to have held.

        THE S0 THIS CLOSES (astra A7c, reproduced with a real store and a real registry). U3c
        consulted the durable column only when the process-local cache was EMPTY, so a
        backwards host-clock step across a restart produced this:

          * ``T+60s`` verified -> durable = ``T+60s``;
          * clock steps back, process restarts (the cache is gone, and ``RuntimeTicks.
            _monotonic_now`` only protects WITHIN one process);
          * ``T+55s`` verified -> the SQL refuses the retreat, but the CACHE was overwritten
            with 55;
          * ``T+56s`` regime flip -> the cache is non-empty, so durable 60 is never read and
            the cancel cutoff is latched at 56 — censoring a ``T+58s`` fill that had already
            happened (0 filled against 0.4 with the durable floor).

        The floor is therefore ``max(cache, durable)`` and the cache is written back with that
        maximum, so it can never REGRESS below a durable fact once this process has seen it.

        ``reread_durable`` is a cost dial, not a correctness one: the cancel path passes True
        (a handful of reads, and that floor becomes a tape cutoff), the per-tick refresh path
        passes False and reads durably once per intent per process.
        """
        cached = self._premise_revalidated.get(intent_id)
        if not reread_durable and intent_id in self._premise_durable_seen:
            return cached
        try:
            stored = self._scenario_store.read_premise_revalidation(intent_id)
        except Exception as exc:  # noqa: BLE001 — an unreadable floor is simply no new floor
            logger.warning(
                "entry premise revalidation unreadable intent=%s (%s: %s) — the cached floor "
                "is used alone this tick",
                intent_id, type(exc).__name__, exc,
            )
            return cached
        self._premise_durable_seen.add(intent_id)
        if stored is None:
            return cached
        floor = stored if cached is None else max(cached, stored)
        self._premise_revalidated[intent_id] = floor
        return floor

    def _premise_receipt_clock(self, intent: EntryIntent, now: datetime) -> datetime:
        """The knowledge clock a premise disposition may be stamped with (astra A7 / A7b S0).

        A cancellation may never be recorded EARLIER than the evidence it rests on, so the stamp
        is floored at every instant that evidence is known to have existed. Same floor idiom the
        scenario/effect receipts use for their own seals.

        THE EXECUTION KNOWLEDGE CLOCK IS PART OF THAT FLOOR. U3b floored only on the intent's own
        proof instants and left the tick clock to win, so the reviewer's maker construction
        (tick ``t``, an observable RANGE frame at ``t``, an execution knowledge clock of
        ``t+10s``) recorded ``cancel_requested_at = t`` — TEN SECONDS BEFORE the lane decided
        anything. That is not merely a cosmetic timestamp: ``effect_store.cancel_passive_order``
        latches it as the tape CUTOFF, so a fill that really happened inside that window would be
        censored by a cancellation that had not been decided yet. A cancellation is permission to
        stop, never a retroactive rewrite of the tape — the same sentence the declaration branch
        of ``_cancel_working_passive`` already states for its own reasons.
        """
        # ALWAYS the max of cache and durable here (astra A7c S0): this floor becomes the
        # cancellation's tape cutoff, so it may not be one instant later than the evidence.
        floor = self._premise_floor(intent.intent_id, reread_durable=True)
        if intent.premise is not None and intent.premise.validated_through <= now:
            floor = max(floor, intent.premise.validated_through) if floor else (
                intent.premise.validated_through
            )
        knowledge_now = self._knowledge_clock()
        if not isinstance(knowledge_now, datetime) or knowledge_now.tzinfo is None or (
            knowledge_now.utcoffset() is None
        ):
            raise ValueError("premise cancellation requires an aware knowledge clock")
        floor = knowledge_now if floor is None else max(floor, knowledge_now)
        return max(now, floor)

    def _intent_refusal(
        self, intent: EntryIntent, now: datetime
    ) -> Optional[Tuple[str, EntryEventType]]:
        """Return durable setup terminal truth or a conservative intrabar order refusal.

        A watcher-published CLOSED-bar INVALIDATED/EXPIRED fact is durable authority even if the
        later quote reclaims. A raw book-mid boundary breach still cancels zero/unfilled exposure,
        but it is not allowed to forge the strategy's structural INVALIDATED label; it resolves as
        RISK_DENIED so causal journals and learning keep closed-bar truth distinct from a quote
        flicker. Quote observation failure stays fail-soft; durable lifecycle read failure raises
        and the per-intent isolation leaves the entry unfilled for retry.
        """
        declaration_reason = self._scenario_store.read_entry_declaration_denial(
            intent.scenario_id, decision_as_of=now
        )
        if declaration_reason is not None:
            return declaration_reason, EntryEventType.RISK_DENIED
        stored_leg = self._scenario_store.read_leg(intent.scenario_id, intent.leg_id)
        if stored_leg is not None:
            if stored_leg.runtime.state is LegState.INVALIDATED:
                return "intent_invalidated", EntryEventType.INVALIDATED
            if stored_leg.runtime.state is LegState.EXPIRED:
                return "intent_expired", EntryEventType.EXPIRED
        # U3, AFTER the durable terminal read (safety REFUTE S2-7, 2026-09-13). A premise breach
        # resolves as RISK_DENIED, and ``reduce_leg`` has no INVALIDATED/EXPIRED -> RISK_DENIED
        # transition — so checking it FIRST made an already-invalidated leg with a live READY
        # intent raise ``illegal leg transition`` inside ``resolve_intent`` every tick, leaving
        # the intent unconsumed forever. Closed-bar structural truth also outranks this axis by
        # the same rule the docstring above states for the quote-flicker case: a durable
        # INVALIDATED fact must keep its own label in the causal journal.
        premise_reason = self._premise_refusal(intent, now)
        if premise_reason is not None:
            return premise_reason, EntryEventType.RISK_DENIED
        try:
            quote = self._book_source.book_ticker(intent.symbol)
        except Exception:  # noqa: BLE001 — 관측 실패는 무효화 판정이 아니다
            logger.debug("passive invalidation quote read failed", exc_info=True)
            return None
        mid = (float(quote.bid_price) + float(quote.ask_price)) / 2.0
        boundary = intent.invalidation.boundary
        if intent.side is Side.LONG and mid < boundary:
            return (
                "entry_boundary_breached_unconfirmed",
                EntryEventType.RISK_DENIED,
            )
        if intent.side is Side.SHORT and mid > boundary:
            return (
                "entry_boundary_breached_unconfirmed",
                EntryEventType.RISK_DENIED,
            )
        return None

    def _cancel_working_passive(
        self,
        intent: EntryIntent,
        projection: ExecutionProjection,
        row: PassiveOrderRow,
        lease: OwnerLease,
        now: datetime,
        *,
        reason: str,
    ) -> EntryExecutionOutcome:
        """working maker 의 명시 취소 — zero-fill 은 전체 방면, partial 은 잔여만 정산.

        cancel/fill race 보수 계약: 이 시점까지 durable 로 기록된 체결은 전부 유효하다
        (drive A 단계가 tape 를 먼저 반영) — 취소가 그것을 되돌리지 않는다."""
        client_order_id = projection.client_order_id
        if is_premise_refusal(reason):
            # SAME RULE, SAME REASON (astra A7b S0). A premise breach is permission to stop, not a
            # retroactive tape cutoff — U3b left premise reasons on the tick clock, which latched
            # ``cancel_requested_at`` BEFORE the lane had the knowledge it cancelled on. The
            # premise clock also carries this intent's proof floors, so it is used whole.
            now = self._premise_receipt_clock(intent, now)
        elif reason in _DECLARATION_CANCEL_REASONS:
            # A declaration is permission to request cancellation, not a retroactive tape cutoff.
            # Re-read the execution clock after the durable guard and retain any earlier latch.
            requested_now = self._knowledge_clock()
            if not isinstance(requested_now, datetime) or requested_now.tzinfo is None or requested_now.utcoffset() is None:
                raise ValueError("declaration cancellation requires an aware knowledge clock")
            now = max(now, requested_now)
        if not self._effect_store.cancel_passive_order(
            client_order_id,
            reason=reason,
            expected_version=row.version,
            requested_at=now,
        ):
            # First call latches cancel_requested_at; collector remains working until its
            # durable tape coverage reaches that instant. CAS races also retry from truth.
            return EntryExecutionOutcome.RESTING
        logger.info(
            "passive maker canceled %s %s (%s) filled=%.10g/%.10g",
            row.symbol, client_order_id, reason,
            projection.cumulative_filled_quantity, projection.requested_quantity,
        )
        if projection.cumulative_filled_quantity == 0.0:
            self._abandon_zero_fill_passive(
                intent, projection, row, lease, now, reason=reason
            )
            return self._refusal_outcome(reason=reason)
        self._arm_interim_passive_protection(intent, projection, lease, now)
        self._effect_store.settle_passive_residual(client_order_id)
        self._scenario_store.mark_consumed(intent.intent_id)
        return EntryExecutionOutcome.PARTIALLY_FILLED

    def _abandon_zero_fill_passive(
        self,
        intent: EntryIntent,
        projection: ExecutionProjection,
        row: PassiveOrderRow,
        lease: OwnerLease,
        now: datetime,
        *,
        reason: str,
    ) -> None:
        cancel_event = ExecutionEvent(
            event_id=self._passive_fill_event_id(
                projection.client_order_id,
                ExecutionStatus.CANCELED,
                projection.last_source_sequence + 1,
                row.state.last_aggregate_id,
            ),
            client_order_id=projection.client_order_id,
            exchange_order_id=self._exchange_order_id(projection.client_order_id),
            status=ExecutionStatus.CANCELED,
            cumulative_filled_quantity=0.0,
            average_fill_price=None,
            source_sequence=projection.last_source_sequence + 1,
            observed_at=now,
        )
        self._effect_store.abandon_working_passive_entry(
            cancel_event, now, lease, reason=reason
        )
        # EXPLICIT MAPPING, not a substring search (astra A7 S1, reproduced). The pending lane
        # classified its terminal by ``"invalidat" in reason`` — and ``premise_invalidated:...``
        # contains that substring, so a premise cancellation was journalled as a STRUCTURAL
        # closed-bar INVALIDATED (the fresh lane records the same cause as RISK_DENIED), and the
        # reason was not passed on at all, so ``read_leg_disposition_reasons`` came back empty.
        # One classifier now owns the mapping for every lane, keyed on the refusal's own kind.
        self._resolve_zero_exposure_intent(
            intent,
            self._premise_receipt_clock(intent, now),
            event_kind=refusal_event_kind(reason),
            reason=reason,
        )

    def _settle_terminal_passive(
        self,
        intent: EntryIntent,
        projection: ExecutionProjection,
        row: PassiveOrderRow,
        lease: OwnerLease,
        now: datetime,
        *,
        refused_reason: Optional[str],
    ) -> EntryExecutionOutcome:
        """collector/취소가 terminal 로 닫은 passive row 의 정산 — 소비자 종결점."""
        client_order_id = projection.client_order_id
        reason = row.terminal_reason or "unknown"
        if projection.status is ExecutionStatus.FILLED:
            # 최종 체결 — full 보호(STOP+TP, X6 기계 그대로) 후 interim 세대 STOP 은퇴.
            self._place_protection(intent, projection, lease, now)
            refreshed = self._effect_store.read_projection(client_order_id)
            self._retire_stale_passive_protections(
                refreshed, lease, now, keep=f"protect:{client_order_id}"
            )
            self._scenario_store.mark_consumed(intent.intent_id)
            return EntryExecutionOutcome.FILLED
        if reason == "filled" and refused_reason is None:
            # tape 는 filled 인데 delta 기록이 이번 tick 에 못 붙었다(일시 store 오류 등) —
            # 소비하지 않고 재시도(수렴 재료는 전부 durable).
            raise RuntimeError(
                "terminal filled passive row without a recorded final fill"
            )
        if projection.cumulative_filled_quantity == 0.0:
            if reason == "expired" and refused_reason is None:
                outcome = self._attempt_taker_fallback(
                    intent, projection, row, lease, now
                )
                if outcome is not None:
                    return outcome
            disposition = self._terminal_disposition_reason(refused_reason, reason)
            self._abandon_zero_fill_passive(
                intent, projection, row, lease, now, reason=disposition,
            )
            # A genuine unfilled expiry stays ZERO_FILL; a PREMISE refusal reports the class
            # its durable receipt was written with (astra A7c S2) — a fallback premise refusal
            # used to write leg RISK_DENIED and report ``claim_denied``. Non-premise refusals
            # keep the claim-lifecycle counter they have always had.
            return (
                EntryExecutionOutcome.ZERO_FILL
                if reason == "expired" and refused_reason is None
                else self._refusal_outcome(reason=disposition)
            )
        # partial terminal — 잔여 fallback(만료·1회 한정) 또는 잔여 정산.
        if (
            reason == "expired"
            and refused_reason is None
            and abs(projection.cumulative_filled_quantity - row.state.filled_quantity)
            <= _FILL_COMPLETE_TOLERANCE
        ):
            outcome = self._attempt_taker_fallback(intent, projection, row, lease, now)
            if outcome is not None:
                return outcome
        self._arm_interim_passive_protection(intent, projection, lease, now)
        self._effect_store.settle_passive_residual(
            client_order_id,
            reason=refused_reason,
        )
        self._scenario_store.mark_consumed(intent.intent_id)
        return EntryExecutionOutcome.PARTIALLY_FILLED

    @staticmethod
    def _terminal_disposition_reason(
        refused_reason: Optional[str], terminal_reason: str
    ) -> str:
        """The durable cause a zero-fill terminal is recorded under (astra A7b S1).

        ``refused_reason`` is this tick's own refusal; otherwise the durable passive row's
        terminal reason is composed into the lane's ``passive_<...>`` vocabulary. When either
        WRAPS a premise verdict — which is exactly what a crash between the cancel commit and the
        scenario resolve replays, as ``passive_canceled:premise_invalidated:...`` — the verdict
        itself is recorded, so the crash path and the uninterrupted path leave BYTE-IDENTICAL
        dispositions and learning cannot tell them apart.
        """
        composed = refused_reason or f"passive_{terminal_reason}"
        return premise_refusal_within(composed) or composed

    def _sized_execution_plan(
        self, intent: EntryIntent, depth: OrderBookSnapshot, quantity: float, region, now: datetime,
    ) -> EntryExecutionPlan:
        """Price the route on the same sized candidate and book used by MODEL capture."""
        book = self._shadow_book(intent.symbol, depth)
        touch = book.asks[0].price if intent.side is Side.LONG else book.bids[0].price
        raw_fill = simulate_aggressive_fill(
            side=intent.side, requested_quantity=quantity, reference_price=touch,
            book=book, accepted_at=book.as_of, taker_fee_rate=0,
            latency_adverse_move_bps=0,
        )
        impact = (
            abs(raw_fill.average_fill_price - touch)
            if raw_fill.filled_quantity == quantity and raw_fill.unfilled_quantity == 0
            else None
        )
        cost_inputs = self._entry_cost_inputs(intent, impact, now)
        plan = resolve_entry_execution(
            preference=intent.execution_preference,
            side=intent.side,
            entry_band=intent.entry_band,
            bid_price=book.bids[0].price,
            ask_price=book.asks[0].price,
            now=now,
            intent_expires_at=intent.expires_at,
            min_spread_bps=self._passive_min_spread_bps,
            max_wait_seconds=self._passive_max_wait_seconds,
            # S03: post-only join 을 **이 트리거가 선언한 유효 영역**으로 클램프한다(위에서 이미
            # 통과 판정을 받은 그 영역 객체 그대로). 구 resolver 는 밴드로 클램프했고 그것은
            # reclaim 확정 intent 에서 거짓인 "mid in band" 가정이었다(DOC-LOCK).
            region=region,
            # Use the exact proposed order quantity, not the feasibility capacity proxy.
            cost_inputs=cost_inputs,
        )
        if self._passive_measurement_store is not None and plan.passive_candidate is not None:
            context_key = self._passive_measurement_context(intent)
            sample_count = (
                0 if cost_inputs is None or cost_inputs.statistics is None
                else cost_inputs.statistics.sample_count
            )
            plan = replace(plan, reasons=plan.reasons + (
                f"passive_cost_model=MODEL:{PASSIVE_MEASUREMENT_MODEL_VERSION}",
                f"passive_cost_samples={sample_count}",
                "passive_cost_context=" + (
                    "unmeasured" if context_key is None
                    else hashlib.sha256(context_key.encode("utf-8")).hexdigest()
                ),
            ))
        return plan

    def _entry_cost_inputs(
        self,
        intent: EntryIntent,
        taker_impact_quote: Optional[float],
        now: datetime,
    ) -> Optional[EntryExecutionCostInputs]:
        """총비용 비교의 측정 입력 조립 — I/O 는 여기, 판정은 순수 resolver (S12).

        ``AGGRESSIVE_REQUIRED`` 선언에는 아무것도 조립하지 않는다: resolver 의 첫 분기가
        무조건 taker 라 비교가 소비되지 않고, 원장 조회를 그만큼 아낀다(로스터 10/19).

        ``taker_impact_quote`` 는 호출자가 잰다(``None`` = 미측정). 통계 소스가 없거나 예외를
        내면 **미측정**으로 낸다(조용한 폴백 아님 — 미측정은 taker 로 귀결된다).
        """
        if intent.execution_preference is EntryExecutionPreference.AGGRESSIVE_REQUIRED:
            return None
        statistics: Optional[PassiveFillStatistics] = None
        unmeasured_reason = None
        if self._passive_measurement_store is not None:
            try:
                context = self._passive_measurement_context(intent)
                if context is not None:
                    expectations = self._effect_store.passive_measurement_expectations(context, now)
                    cohort = self._passive_measurement_store.sample_cohort(
                        context, now, expectations=expectations,
                    )
                    if cohort.unmeasured_observation_ids:
                        unmeasured_reason = (
                            "passive_measurement_cohort_incomplete="
                            + str(len(cohort.unmeasured_observation_ids))
                        )
                    else:
                        statistics = passive_fill_statistics(cohort.samples)
                else:
                    unmeasured_reason = "passive_measurement_trigger_context_missing"
            except Exception:
                unmeasured_reason = "passive_measurement_source_unavailable"
                logger.warning("passive MODEL cost sample unavailable for %s", intent.symbol, exc_info=True)
        elif self._passive_statistics_source is not None:
            try:
                statistics = self._passive_statistics_source(intent.symbol, now)
            except Exception:  # noqa: BLE001 — 추정 실패는 미측정이지 진입 실패가 아니다
                logger.warning(
                    "passive fill statistics unavailable for %s — cost comparison stays "
                    "unmeasured (taker)",
                    intent.symbol,
                    exc_info=True,
                )
                statistics = None
        return EntryExecutionCostInputs(
            rates=self._limits.cost_rates,
            maker_fee_leg_fraction=self._maker_fee_rate,
            taker_impact_quote=taker_impact_quote,
            statistics=statistics,
            unmeasured_reason=unmeasured_reason,
        )

    def _passive_measurement_context(self, intent: EntryIntent) -> Optional[str]:
        """Exact model/policy conditioning; legacy intents never guess their trigger."""
        facts = intent.trigger_evidence.facts
        trigger = tuple(facts.get(name) for name in (
            "trigger_event", "trigger_confirmation", "trigger_timeframe"
        ))
        if not all(isinstance(value, str) and value.strip() for value in trigger):
            return None
        return json.dumps({
            "model": PASSIVE_MEASUREMENT_MODEL_VERSION,
            "symbol": intent.symbol, "side": intent.side.value,
            "trigger": trigger, "beyond_band": intent.trigger_evidence.confirmed_beyond_band,
            "horizon_seconds": self._passive_max_wait_seconds,
            "taker_fee_rate": self._taker_fee_rate, "maker_fee_rate": self._maker_fee_rate,
            "latency_bps": self._latency_adverse_move_bps,
            "cancellation_credit_ratio": self._passive_cancellation_credit_ratio,
            "minimum_spread_bps": self._passive_min_spread_bps,
        }, sort_keys=True, separators=(",", ":"), allow_nan=False)

    def _passive_measurement_spec(
        self, intent: EntryIntent, order: ApprovedOrder, plan: Optional[EntryExecutionPlan],
        depth: OrderBookSnapshot, now: datetime,
    ) -> Optional[PassiveMeasurementSpec]:
        candidate = None if plan is None else plan.passive_candidate
        if self._passive_measurement_store is None or candidate is None:
            return None
        context = self._passive_measurement_context(intent)
        if context is None:
            # Legacy intents cannot participate in any conditioned cost cohort.
            # Their resolver already records an explicit missing-context reason;
            # do not invent a trigger or interrupt their economic obligations.
            logger.warning("passive measurement trigger context unavailable: %s", order.client_order_id)
            return None
        book = self._shadow_book(intent.symbol, depth)
        observed_at = self._knowledge_clock()
        if observed_at.tzinfo is None or observed_at.utcoffset() is None:
            raise ValueError("measurement knowledge clock must be timezone-aware")
        accepted_at = max(now, book.as_of, observed_at)
        return PassiveMeasurementSpec(
            observation_id=order.client_order_id,
            symbol=intent.symbol, side=intent.side,
            requested_quantity=order.quantity, limit_price=candidate.limit_price,
            accepted_at=accepted_at,
            deadline=accepted_at + timedelta(seconds=candidate.max_wait_seconds),
            decision_book=book, context_key=context,
            taker_fee_rate=self._taker_fee_rate, maker_fee_rate=self._maker_fee_rate,
            latency_adverse_move_bps=self._latency_adverse_move_bps,
            cancellation_credit_ratio=self._passive_cancellation_credit_ratio,
        )

    def _open_passive_measurement(self, spec: Optional[PassiveMeasurementSpec]) -> None:
        store = self._passive_measurement_store
        if store is None or spec is None:
            return
        try:
            store.open(spec, available_at=spec.accepted_at)
        except Exception:
            # The independent approval ledger already preserves this candidate.
            # Delivery failure cannot erase it from the future cost denominator.
            logger.warning("passive measurement birth unavailable: %s", spec.observation_id, exc_info=True)

    def _passive_wait_loss_reason(
        self,
        intent: EntryIntent,
        row: PassiveOrderRow,
        taker_price: float,
    ) -> Optional[str]:
        """원래 수락된 quote 예산과 실제 불리 가격 거리를 **같은 통화 단위**로 비교한다.

        예산은 comparator 의 결정 시점 mid 로 변환한 숫자를 acceptance row 에 저장한 값이다.
        예산을 현재 통계로 넓히지 않고 rounded census 문자열도 읽지 않는다. MODEL 배선에서는
        원래 결정 호가의 X6 taker 가격·수수료를 고정 기준으로 추가 비용만 잰다. legacy 주입
        경로만 limit 기준 상한 대용치를 유지한다.

        None(legacy/미측정/p=1)은 기존대로 이 예산 검사만 생략한다. 나머지 폴백 허가·위험·
        체결 게이트는 그대로 적용한다. 0 은 실제 유한 예산이며 양의 불리 이동을 허용하지 않는다.
        """
        budget = row.wait_loss_budget_quote
        if budget is None:
            return None
        if self._passive_measurement_store is not None:
            try:
                original = self._passive_measurement_store.read(row.client_order_id)
            except Exception:
                logger.warning("passive initial cost benchmark unavailable: %s", row.client_order_id, exc_info=True)
                return "passive_initial_cost_benchmark_unavailable"
            if original is None or original.state.initial_taker_price is None:
                return "passive_initial_cost_benchmark_unavailable"
            # Immutable decision-book benchmark, including original X6 latency.
            # Current fallback price already includes its X6 latency too. Compare
            # only additional price/fee cost; the original spread is not paid twice.
            initial_price = original.state.initial_taker_price
            initial_fee = original.state.spec.taker_fee_rate
            price_delta = taker_price - initial_price
            realized_drift = (
                price_delta if intent.side is Side.LONG else -price_delta
            ) + self._taker_fee_rate * taker_price - initial_fee * initial_price
        else:
            # Explicit compatibility for legacy records without a MODEL benchmark.
            realized_drift = (
                taker_price - row.limit_price
                if intent.side is Side.LONG
                else row.limit_price - taker_price
            )
        if not math.isfinite(realized_drift):
            return "passive_initial_cost_benchmark_unavailable"
        if max(0.0, realized_drift) <= budget:
            return None
        logger.info(
            "passive wait loss %.10g quote exceeded acceptance budget %.10g quote (%s)",
            realized_drift, budget, row.client_order_id,
        )
        return "passive_wait_loss_exceeded_budget"

    def _attempt_taker_fallback(
        self,
        intent: EntryIntent,
        projection: ExecutionProjection,
        row: PassiveOrderRow,
        lease: OwnerLease,
        now: datetime,
    ) -> Optional[EntryExecutionOutcome]:
        """PASSIVE_THEN_TAKER 의 잔여 taker 채움 — 같은 logical plan(새 id·새 reservation 0).

        fresh 재검증 게이트 전수(설계 §③ Taker fallback): intent 미만료 → 라이브 authority/
        reservation → 무효화 미발화 → X6 fill-time 게이트 4종(fee floor·stop 관통·band·
        drift — ``_fill_time_gate_reason`` 공유 SSOT) → **S12 수락 예산 비교**
        (``_passive_wait_loss_reason``). 체결/비용 거절은 정확한 사유로 기존 terminal 정산을
        호출한다. 그 앞 허가가 없으면 None(호출자가 방면/정산). 1회 제한은 구조로 강제된다 —
        fallback 기록 후 projection 누적이 tape 누적을
        앞서므로 재진입 조건(cum == tape)이 다시는 참이 되지 않는다."""
        client_order_id = projection.client_order_id
        if now > intent.expires_at:
            return None
        if self._effect_store.reverify_working_entry(client_order_id, now) is not None:
            return None
        fallback_refusal = self._intent_refusal(intent, now)
        if fallback_refusal is not None:
            logger.info(
                "taker fallback declined intent=%s symbol=%s reason=%s",
                intent.intent_id, intent.symbol, fallback_refusal[0],
            )
            # The DECISION (decline the fallback) was always right; the REASON used to be dropped
            # on the floor. U3b only LOGGED it and still returned ``None``, so the caller settled
            # the expired maker under the generic ``passive_expired`` / EXPIRED terminal and the
            # leg's durable receipt never learned that a PREMISE cancelled this entry (astra A7b
            # S1, reproduced with a real store). It now settles through the very same seam the
            # fill-time gate refusal already uses: ``refused_reason`` both records the cause and
            # disables fallback re-entry, so this cannot recurse.
            return self._settle_terminal_passive(
                intent, projection, row, lease, now,
                refused_reason=fallback_refusal[0],
            )
        residual = (
            projection.requested_quantity - projection.cumulative_filled_quantity
        )
        if residual <= _FILL_COMPLETE_TOLERANCE:
            return None
        depth = self._book_source.depth(intent.symbol, self._depth_limit)
        book = self._shadow_book(intent.symbol, depth)
        accepted_at = book.as_of
        fill = simulate_aggressive_fill(
            side=intent.side,
            requested_quantity=residual,
            reference_price=intent.entry_band.reference,
            book=book,
            accepted_at=accepted_at,
            taker_fee_rate=self._taker_fee_rate,
            latency_adverse_move_bps=self._latency_adverse_move_bps,
        )
        # 게이트는 taker 체결분 자체의 가격으로 판정한다(새로 얹는 리스크의 경제) — 기록은
        # 아래에서 blended 누적 평균으로 남긴다(설계 "weighted average 정확").
        gate_reason = self._fill_time_gate_reason(
            intent,
            client_order_id,
            average_price=fill.average_fill_price,
            # 게이트는 **이번에 얹는** taker 분만 판정한다 — 이미 확정된 maker 체결분은 durable
            # 사실이라 되돌릴 수 없고, 합산 노출은 아래 자원 축이 포지션 스냅샷으로 따로 본다.
            filled_quantity=fill.filled_quantity,
            # 이 다리가 요청한 양은 **잔여**다 — 경제·자원 축은 지금 얹는 taker 분만 판정한다.
            requested_quantity=residual,
            now=now,
            book=book,
            # 공동 배분 재검만은 **주문 전체**로 잰다: 잔여를 전량 채워도 그 주문은 부분체결이고,
            # 옛 배분으로 그 잔여를 자동 승인하지 않는 것이 R4 의 요구다(S07 검수, Codex ②).
            # 이 두 수는 재검을 **무장**시키고 로그에 어느 모양이었는지 남길 뿐이며, 완결
            # 여부가 면제 사유가 되지는 않는다(S07 검수 R2).
            order_filled_quantity=(
                projection.cumulative_filled_quantity + fill.filled_quantity
            ),
            order_requested_quantity=projection.requested_quantity,
        )
        if gate_reason is None:
            gate_reason = self._passive_wait_loss_reason(
                intent, row, fill.average_fill_price
            )
        if gate_reason is not None:
            logger.info(
                "passive fallback refused (%s) %s %s — residual released",
                gate_reason, intent.symbol, client_order_id,
            )
            # A concrete refusal must not fall through to the generic passive_expired reason.
            # refused_reason disables fallback re-entry in this existing settlement path.
            return self._settle_terminal_passive(
                intent, projection, row, lease, now, refused_reason=gate_reason
            )
        maker_quantity = projection.cumulative_filled_quantity
        cumulative = maker_quantity + fill.filled_quantity
        maker_average = projection.average_fill_price
        blended_average = (
            fill.average_fill_price
            if maker_quantity <= 0.0 or maker_average is None
            else (
                maker_quantity * maker_average
                + fill.filled_quantity * fill.average_fill_price
            )
            / cumulative
        )
        complete = (
            projection.requested_quantity - cumulative <= _FILL_COMPLETE_TOLERANCE
        )
        status = (
            ExecutionStatus.FILLED if complete else ExecutionStatus.PARTIALLY_FILLED
        )
        sequence = projection.last_source_sequence + 1
        markers = (
            ()
            if intent.leg_role is LegRole.ADD or maker_quantity > 0.0
            else self._charter_markers(intent, projection, fill.average_fill_price)
        )
        try:
            updated = self._record_execution(
                ExecutionEvent(
                    event_id=self._passive_fill_event_id(
                        client_order_id, status, sequence, "fb"
                    ),
                    client_order_id=client_order_id,
                    exchange_order_id=self._exchange_order_id(client_order_id),
                    status=status,
                    cumulative_filled_quantity=cumulative,
                    average_fill_price=blended_average,
                    source_sequence=sequence,
                    observed_at=accepted_at,
                    # delta 수수료: X6 시뮬이 잔여 수량만 채웠으므로 fee_quote 가 곧 delta.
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
                position_markers=markers,
            )
        except KillReTripConflict:
            return None
        except EntrySetupTerminalConflict as conflict:
            # The passive acceptance is historical truth, but this fallback is a NEW taker
            # risk increase. If watcher terminalizes the setup after the stale pre-check and
            # before this transaction, keep only the already-recorded maker quantity.
            if projection.cumulative_filled_quantity == 0.0:
                self._abandon_zero_fill_passive(
                    intent,
                    projection,
                    row,
                    lease,
                    now,
                    reason=conflict.reason,
                )
                return self._refusal_outcome(reason=conflict.reason)
            self._arm_interim_passive_protection(intent, projection, lease, now)
            self._effect_store.settle_passive_residual(
                client_order_id, reason=conflict.reason
            )
            self._scenario_store.mark_consumed(intent.intent_id)
            return EntryExecutionOutcome.PARTIALLY_FILLED
        logger.info(
            "passive fallback filled %s %s taker=%.10g blended_avg=%.8g status=%s",
            intent.symbol, client_order_id, fill.filled_quantity,
            blended_average, status.value,
        )
        self._place_protection(intent, updated, lease, now)
        refreshed = self._effect_store.read_projection(client_order_id)
        self._retire_stale_passive_protections(
            refreshed, lease, now, keep=f"protect:{client_order_id}"
        )
        # The tape row is already terminal and fallback is deliberately one-shot. If the
        # aggressive book supplies only part of the residual, no producer remains that can
        # consume the rest; close its reservation/outbox lifecycle before consuming intent.
        if updated.status is ExecutionStatus.PARTIALLY_FILLED:
            self._effect_store.settle_passive_residual(client_order_id)
        self._scenario_store.mark_consumed(intent.intent_id)
        return (
            EntryExecutionOutcome.FILLED
            if updated.status is ExecutionStatus.FILLED
            else EntryExecutionOutcome.PARTIALLY_FILLED
        )

    def _arm_interim_passive_protection(
        self,
        intent: EntryIntent,
        projection: ExecutionProjection,
        lease: OwnerLease,
        now: datetime,
    ) -> None:
        """partial 누적분의 즉시 보호 — STOP generation(설계 §③ 보호주문 시점).

        고정 ID ``protect:<coid>`` 는 반복 partial 에서 same-key/different-payload 충돌이라
        (깨지는 계약 5) 세대 ID ``protect:<coid>:g<seq>`` 를 쓴다(seq = 마지막 fill 이벤트의
        durable source_sequence — 재시도 결정론). 순서 = 신주 arm→credit→구주 은퇴: 교체
        창에도 무방비 구간이 없다. TP 는 여기서 arm 하지 않는다 — passive 의 TP 정책은
        "최종 FILLED 후만"(interim TP 는 잔여 체결마다 수량이 낡는다)."""
        client_order_id = projection.client_order_id
        if not self._effect_store.has_open_shadow_position(client_order_id):
            return
        if (
            projection.cumulative_filled_quantity
            <= projection.protected_quantity
        ):
            return
        approved_stop = self._effect_store.read_approved_stop_price(client_order_id)
        if approved_stop is None:
            raise RuntimeError(
                "partially filled passive entry has no durable approved stop"
            )
        order_base = projection.last_observed_at
        if order_base is None:
            raise RuntimeError("filled projection must carry an observation time")
        generation = projection.last_source_sequence
        protect_id = f"protect:{client_order_id}:g{generation}"
        stop_approval = self._protective_approval(
            intent,
            order_base,
            management_approval_id=f"mgmt-protect:{client_order_id}:g{generation}",
            stop_price=approved_stop,
            take_profit_price=None,
        )
        stop_order = plan_protection(
            projection, stop_approval, client_order_id=protect_id
        )
        if stop_order is None:
            return
        self._arm_protective_order(stop_order, lease, now)
        self._effect_store.record_protection(
            protection_ack_event(
                projection,
                stop_order,
                source_sequence=2,
                observed_at=self._protection_event_time(protect_id, now),
            ),
            lease,
        )
        refreshed = self._effect_store.read_projection(client_order_id)
        self._retire_stale_passive_protections(refreshed, lease, now, keep=protect_id)

    def _retire_stale_passive_protections(
        self,
        projection: ExecutionProjection,
        lease: OwnerLease,
        now: datetime,
        *,
        keep: str,
    ) -> None:
        """교체된 세대 STOP 의 은퇴 — 신주가 이미 live 라 무방비 창이 없다.

        protective coid 의 CANCELED 기록이 같은 트랜잭션에서 LOST 크레딧 은퇴를 자동
        동반한다(``_automatic_protection_retirement``). TP(``take-profit:*``)는 대상 아님."""
        client_order_id = projection.client_order_id
        generation_prefix = f"protect:{client_order_id}:g"
        final_id = f"protect:{client_order_id}"
        for protective_id, _quantity in projection.active_protection_quantities:
            if protective_id == keep:
                continue
            if protective_id != final_id and not protective_id.startswith(
                generation_prefix
            ):
                continue
            self._record_execution(
                ExecutionEvent(
                    event_id=self._event_id(
                        _PROTECT_EVENT_MODEL_VERSION,
                        protective_id,
                        ExecutionStatus.CANCELED,
                    ),
                    client_order_id=protective_id,
                    exchange_order_id=self._exchange_order_id(protective_id),
                    status=ExecutionStatus.CANCELED,
                    cumulative_filled_quantity=0.0,
                    average_fill_price=None,
                    source_sequence=2,
                    observed_at=now,
                ),
                lease,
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
            measured_mult, sample_count, credibility_k = self._management_coefficients(
                intent, book
            )
            charter = resolve_management_charter(
                spec,
                book,
                entry_price=average_fill_price,
                stop_distance=unit_risk,
                invalidation_boundary=intent.invalidation.boundary,
                kind_sample_count=sample_count,
                kind_credibility_k=credibility_k,
                measured_giveback_mult=measured_mult,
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

    def _management_coefficients(
        self, intent: EntryIntent, book: CharterBook
    ) -> Tuple[Optional[float], int, Optional[float]]:
        """This position's cell-measured giveback coefficient, or the degenerate ``(None, 0, None)``.

        M-C: the ONE place the learning plane's measured management coefficient reaches a birth
        charter. Returns ``(h_raw, n, k)`` for ``h = 1 + (h_raw − 1)·n/(n+k)``; ``(None, 0, None)``
        is the ordinary absence — no source wired, no coefficient for this cell yet, a cell whose
        realized give-back is not a usable ratio, or a ledger that cannot yet MEASURE ``k`` — and it
        makes the charter byte-identical to a pre-M-C one, so the fallback and the wired path are one
        code path (the same degenerate-arm discipline the ``effective_*`` resolvers rest on).

        POINT-IN-TIME: the read is bounded by ``intent.created_at``, the intent's own durable clock —
        NOT this tick's wall time. That is both the no-lookahead bound (a decision may only see
        knowledge published before it was formed) and what keeps a crash-retry's marker
        byte-identical, exactly as the marker instant above already is.

        ``n`` is ``floor(normalized_n_eff)``: the credibility-adjusted count (correlation-cluster and
        autocorrelation collapsed, ``learn/effective_n``) of exactly the κ-normalized rows the
        quantile was taken over — never the whole-cell ``n_eff`` (2026-09-06 REFUTE S1-2) — floored
        so the rounding can only ever REDUCE the weight the evidence gets. ``k`` is the measured
        give-back credibility floored at ``GIVEBACK_K_FLOOR_UNTIL_PROMOTION`` (REFUTE S1-1: a k
        measured on give-back can collapse to ~0.1; the floor keeps the pre-correction weight until
        대표님 promotes the coefficient).

        Fail-soft and READ-ONLY: any fault degrades to the degenerate arm. A coefficient is a
        refinement of a threshold, never a precondition for protecting a filled position.
        """
        source = self._management_coefficient_source
        if source is None:
            return None, 0, None
        try:
            cell = intent.cell_key
            coefficient = source.coefficient_for(
                strategy_id=cell.strategy_id,
                regime=cell.regime,
                side=cell.side.value,
                style=cell.style,
                as_of=intent.created_at,
            )
            # ONE evidence seam (learn/excursion_stats.coefficient_evidence): h_raw from the
            # κ-normalized quantile, n from the SAME normalized cohort's n_eff, k = max(measured,
            # promotion floor). None = no estimate / k unmeasurable / no normalized cohort — keep the
            # book value (the degenerate arm).
            evidence = coefficient_evidence(coefficient, book.giveback_cap_r)
            if evidence is None:
                return None, 0, None
            return evidence
        except Exception:  # noqa: BLE001 — a coefficient read must never disturb a filled entry
            logger.warning(
                "management coefficient read failed intent=%s (book value kept)",
                intent.intent_id,
                exc_info=True,
            )
            return None, 0, None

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

    def scaled_limits(self, now: datetime, *, symbol: Optional[str] = None) -> RiskLimits:
        """Public port for the hazard-scaled limits (04-6 Phase 2 opportunity gate).

        The watch-tick arbitration gate must claim heat with the SAME hazard-scaled policy
        this pipeline sizes with — two lanes on two limit sets would let the gate defer
        candidates 06 would approve (codex REFUTE S2, 2026-08-05). Delegation only; the
        scaling SSOT stays ``_event_scaled_limits``.
        """
        return self._event_scaled_limits(now, symbol=symbol)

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
        self._record_execution(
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
            source_frame_id=(
                f"depth:{symbol}:{depth.last_update_id}:{depth.received_at.isoformat()}"
            ),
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
