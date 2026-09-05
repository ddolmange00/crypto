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
from auto_trade.app.execution_capture import ExecutionCapture
from auto_trade.app.types import PhaseStopwatch
from auto_trade.app.ports import PortfolioSnapshotPort
from auto_trade.entry.execution_policy import (
    DEFAULT_PASSIVE_MAX_WAIT_SECONDS,
    DEFAULT_PASSIVE_MIN_SPREAD_BPS,
    EntryExecutionPlan,
    EntryExecutionRoute,
    entry_region_verdict,
    resolve_entry_execution,
)
from auto_trade.entry.lifecycle import EntryEventType, LegState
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
from auto_trade.execute.queue_model import open_passive_state
from auto_trade.execute.shadow import (
    ShadowBook,
    ShadowLevel,
    simulate_aggressive_fill,
)
from auto_trade.infra.effect_store import (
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
from auto_trade.infra.ownership import OwnerLease
from auto_trade.learn.capture_completeness import SqliteCaptureCompletenessManifest
from auto_trade.learn.excursion_stats import coefficient_evidence
from auto_trade.infra.scenario_store import SqliteScenarioStore
from auto_trade.manage.charter import (
    CharterBook,
    charter_digest,
    resolve_management_charter,
    serialize_charter,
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
        lease_owner_id: str,
        taker_fee_rate: float,
        latency_adverse_move_bps: float,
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
        if charter_book is not None and not isinstance(charter_book, CharterBook):
            raise TypeError("charter_book must be a CharterBook or None")
        self._charter_book = charter_book
        self._management_coefficient_source = management_coefficient_source
        self._lease_owner_id = lease_owner_id.strip()
        self._taker_fee_rate = taker_fee_rate
        self._latency_adverse_move_bps = latency_adverse_move_bps
        self._passive_max_wait_seconds = passive_max_wait_seconds
        self._passive_min_spread_bps = passive_min_spread_bps
        self._maker_fee_rate = maker_fee_rate
        self._passive_cancellation_credit_ratio = passive_cancellation_credit_ratio
        self._band_drift_max_holds = band_drift_max_holds
        # intent_id -> 연속 보류 횟수(BAND_DRIFTED + BUDGET_HELD 공유 — B6 F-3). PROCESS-LOCAL 이고
        # durable 하지 않다: 재기동이 이 카운터를 0 으로 되돌리면 보류가 한 바퀴 더 돌 뿐이고
        # (기존 거동 방향), 반대로 durable 로 만들면 스토어 스키마와 재시도 의미론을 함께 사야
        # 한다. 매 tick READY 집합으로 prune 하므로 은퇴한 intent 의 키는 남지 않는다.
        self._hold_streaks: dict[str, int] = {}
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
    ) -> None:
        """Close READY intent + owning leg through the scenario-store atomic boundary.

        Every caller has already proven cumulative fill == 0. Filled/partial outcomes deliberately
        use ``mark_consumed`` instead because the durable position, not a zero-exposure terminal
        leg, owns their remaining lifecycle.
        """
        self._scenario_store.resolve_intent(
            intent.intent_id,
            event_kind=event_kind,
            occurred_at=occurred_at,
        )

    @staticmethod
    def _refusal_outcome(
        *,
        event_kind: EntryEventType | None = None,
        reason: str | None = None,
    ) -> EntryExecutionOutcome:
        """Keep operator counters aligned with the durable zero-exposure cause."""
        if (
            event_kind is EntryEventType.RISK_DENIED
            or reason in ("entry_boundary_breached_unconfirmed", "intent_risk_denied")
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

        # POST-INTENT INVALIDATION (05 plan open contract): once the market has crossed the loss
        # boundary, a still-unfilled intent is no longer authorized to create exposure. This check
        # runs before fresh prepare and before crash-resume; passive NEW/PARTIAL rows keep their
        # dedicated cancel/partial-settlement path below. A filled projection is never rewritten.
        refusal = self._intent_refusal(intent)
        if refusal is not None:
            refusal_reason, refusal_event = refusal
            if outbox is None:
                self._scenario_store.resolve_intent(
                    intent.intent_id,
                    event_kind=refusal_event,
                    occurred_at=now,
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
                            occurred_at=now,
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
                # DENIED / terminal outbox with an unfilled projection: retire the intent.
                self._resolve_zero_exposure_intent(intent, now)
                return EntryExecutionOutcome.CLAIM_DENIED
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
                    self._resolve_zero_exposure_intent(intent, now)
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
                refusal = self._intent_refusal(intent)
                self._resolve_zero_exposure_intent(
                    intent,
                    now,
                    event_kind=(
                        refusal[1] if refusal is not None else EntryEventType.RISK_DENIED
                    ),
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

        # Terminal non-fill (only a pre-existing REJECTED zero-fill projection from an
        # older tick replays here — the live fill path no longer produces one). Retire it.
        self._resolve_zero_exposure_intent(
            intent, now, event_kind=EntryEventType.EXPIRED
        )
        return EntryExecutionOutcome.ZERO_FILL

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
        # risk_per_unit>0 guard BEFORE the feasibility producer: the stop distance is the R
        # denominator (spread/impact are normalized by it). A degenerate intent
        # (reference == boundary) would raise deep inside the producer with an opaque
        # message — fail closed here instead (not consumed -> reaped at expiry).
        risk_per_unit = abs(intent.entry_band.reference - intent.invalidation.boundary)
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
        # 재현: quote 103.9/104.1, mid 104.0 → 통과 → entry_risk_drift_exceeded_at_fill, 포지션
        # 0). 근단은 mid 그대로다 — 영역 안에서 교차해 나오는 테이커는 정당하게 반스프레드를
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
        region = entry_region_verdict(
            side=intent.side,
            entry_band=intent.entry_band,
            stop_price=stop_price,
            risk_per_unit=risk_per_unit,
            max_fill_risk_drift=self._limits.max_fill_risk_drift,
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
        # maker E — 05 resolver: 04 선언(execution_preference)을 freshest quote·잔여 TTL 로
        # 집행 계획으로 해석한다(pure, 전략 ID 무관). AGGRESSIVE_REQUIRED(로스터 전체 기본)
        # 는 무조건 TAKER 라 이 호출은 기존 경로에 어떤 분기도 더하지 않는다.
        # DOC-LOCK (§3-J latent coupling, S2): resolver 의 join 클램프는 "mid in band" 를
        # 전제로 밴드를 벗어나지 않는 post-only 가격을 만든다 — 그 보장은 이제 위 게이트의
        # inside-band 영역에서만 성립하고, reclaim 확정 intent 에서는 성립하지 않는다. 현재
        # 로스터 전 무기가 AGGRESSIVE_REQUIRED 라 passive 경로 자체가 도달 불가능하므로
        # 라이브 무해하나, passive 를 켜기 전에 resolver 의 클램프를 reclaim 영역에 맞춰
        # 재유도해야 한다(그 전에 켜면 밴드 밖 post-only join 이 생긴다).
        plan = resolve_entry_execution(
            preference=intent.execution_preference,
            side=intent.side,
            entry_band=intent.entry_band,
            bid_price=float(quote.bid_price),
            ask_price=float(quote.ask_price),
            now=now,
            intent_expires_at=intent.expires_at,
            min_spread_bps=self._passive_min_spread_bps,
            max_wait_seconds=self._passive_max_wait_seconds,
        )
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
            execution_plan=plan,
            # E-4: 06 이 사이징할 좌표 = 지금 이 순간 우리가 실제로 지불할 호가. 위 영역
            # 게이트가 이미 검증한 바로 그 quote 에서 나오므로 새 I/O 도 새 시계도 없다.
            # ``None``(호가 퇴화)이면 06 은 E-1 밴드 far-edge 로 폴백한다 — 새 거부 클래스를
            # 만들지 않고 종전 좌표를 쓰는 것이므로 조용한 완화가 아니다(그 좌표 자체가
            # 보수적 하한이고, 06 안에서 max/min 단조 결합된다).
            sizing_reference=_adverse_top_of_book(quote, intent.side),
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
            refusal = self._intent_refusal(intent)
            self._resolve_zero_exposure_intent(
                intent,
                now,
                event_kind=(
                    refusal[1] if refusal is not None else EntryEventType.RISK_DENIED
                ),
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

    def _fill_time_gate_reason(
        self,
        intent: EntryIntent,
        client_order_id: str,
        *,
        average_price: float,
        book: ShadowBook,
    ) -> Optional[str]:
        """fill-time 경제/기하 재검증 4종 — 거부 사유 토큰 또는 None (판정 SSOT).

        X6 단발 fill 과 passive taker fallback(maker E)이 같은 판정을 공유한다 — 두 사본이
        갈라지면 fallback 이 X6 이 거부할 체결을 통과시키는 이원화가 된다. 순서·사유 토큰·
        로그는 종전 인라인 구현 그대로다(관측 가능 거동 불변):

        1. 타깃 fee-floor — ``target_reward_under_fee_floor_at_fill``
        2. 승인 stop/unit-risk 판독 불가(fail closed) — ``entry_risk_budget_unreadable_at_fill``
        3. wrong-side fill(승인 stop 관통 — drift 비율은 V-형이라 표현 불가, 별도 사유 선행)
           — ``entry_fill_crosses_approved_stop``
        4. 집행 호가 영역 fence(집행 book mid 가 트리거 선언 영역 밖 — mark-inside-band 는
           entry band, closed-reclaim 은 승인 stop~drift 천장) — ``entry_band_departed_at_fill``
        5. fill risk drift 상한(리사이즈 금지 — 06 미승인 수량 위조 방지)
           — ``entry_risk_drift_exceeded_at_fill``

        두 durable 사실(승인 stop·unit risk)은 ``_place_protection`` 이 무장하는 바로 그
        행에서 읽는다 — 판정 기하와 보호 기하가 갈라질 수 없다(2026-07-28 원장 분해).
        """
        if intent.payoff.targets:
            target = intent.payoff.targets[0].band
            target_near_edge = target.low if intent.side is Side.LONG else target.high
            policy = StructuralTargetPolicy(
                round_trip_fee_fraction=self._limits.round_trip_fee_fraction,
                max_cost_to_reward=self._limits.max_entry_cost_r,
            )
            if target_reward_fraction(
                entry_price=average_price,
                target_near_edge=target_near_edge,
                side=intent.side,
            ) < policy.min_target_reward_fraction:
                return "target_reward_under_fee_floor_at_fill"
        approved_stop = self._effect_store.read_approved_stop_price(client_order_id)
        budgeted_risk_per_unit = self._effect_store.read_approved_unit_risk(client_order_id)
        if approved_stop is None or budgeted_risk_per_unit is None:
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
        # 집행 호가 band fence — 허용 영역은 pre-claim 게이트(``_prepare_and_claim``)와 **같은
        # 트리거 선언**에서 나온다. 두 지점이 서로 다른 영역을 쓰면 pre-claim 이 통과시킨 진입을
        # 이 게이트가 terminal 로 버려(보류 아님·소비됨) reclaim 계열 확정이 그대로 죽는다.
        # reclaim 영역의 두 끝은 바로 위·아래 형제 재검이 realized fill 에 이미 집행하는 것과
        # 동일하다(아래 = ``entry_fill_crosses_approved_stop``, 위 = ``max_fill_risk_drift``) —
        # 여기서는 그 영역을 집행 book mid 에 적용할 뿐 새 상수는 없다. 기준 기하는 durable
        # 승인값(보호주문이 무장하는 바로 그 stop·unit risk)이고 pre-claim 은 intent 의
        # invalidation 기하를 쓴다 — 06 이 stop 을 넓히면 두 영역도 같이 넓어지므로 정의는
        # 하나이고, 각 지점은 그 시점에 존재하는 최상위 권위를 쓴다(06 은 pre-claim 시점엔
        # 아직 판정하지 않았다).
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
            risk_per_unit=budgeted_risk_per_unit,
            max_fill_risk_drift=self._limits.max_fill_risk_drift,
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
        drift = fill_risk_drift(
            fill_price=average_price,
            stop_price=approved_stop,
            budgeted_risk_per_unit=budgeted_risk_per_unit,
        )
        if drift > self._limits.max_fill_risk_drift:
            logger.info(
                "entry fill abandoned on risk drift intent=%s symbol=%s drift=%.3f cap=%.3f "
                "fill=%s stop=%s budgeted_risk_per_unit=%s",
                intent.intent_id, intent.symbol, drift,
                self._limits.max_fill_risk_drift, average_price,
                approved_stop, budgeted_risk_per_unit,
            )
            return "entry_risk_drift_exceeded_at_fill"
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
            refusal = self._intent_refusal(intent)
            self._resolve_zero_exposure_intent(
                intent,
                accepted_at,
                event_kind=(
                    refusal[1] if refusal is not None else EntryEventType.RISK_DENIED
                ),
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
        if row.working:
            # C. 라이브 재검증(authority·reservation) + 무효화 mark-감시. 기록 거부가
            # 있었다면 그 사유 자체가 판정이다.
            reason = refused_reason or row.cancel_reason
            if reason is None:
                reason = self._effect_store.reverify_working_entry(
                    client_order_id, now
                )
            if reason is None:
                refusal = self._intent_refusal(intent)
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

    def _intent_refusal(
        self, intent: EntryIntent
    ) -> Optional[Tuple[str, EntryEventType]]:
        """Return durable setup terminal truth or a conservative intrabar order refusal.

        A watcher-published CLOSED-bar INVALIDATED/EXPIRED fact is durable authority even if the
        later quote reclaims. A raw book-mid boundary breach still cancels zero/unfilled exposure,
        but it is not allowed to forge the strategy's structural INVALIDATED label; it resolves as
        RISK_DENIED so causal journals and learning keep closed-bar truth distinct from a quote
        flicker. Quote observation failure stays fail-soft; durable lifecycle read failure raises
        and the per-intent isolation leaves the entry unfilled for retry.
        """
        stored_leg = self._scenario_store.read_leg(intent.scenario_id, intent.leg_id)
        if stored_leg is not None:
            if stored_leg.runtime.state is LegState.INVALIDATED:
                return "intent_invalidated", EntryEventType.INVALIDATED
            if stored_leg.runtime.state is LegState.EXPIRED:
                return "intent_expired", EntryEventType.EXPIRED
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
        event_kind = (
            EntryEventType.INVALIDATED
            if "invalidat" in reason
            else EntryEventType.EXPIRED
            if "expir" in reason
            else EntryEventType.RISK_DENIED
        )
        self._resolve_zero_exposure_intent(intent, now, event_kind=event_kind)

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
            self._abandon_zero_fill_passive(
                intent,
                projection,
                row,
                lease,
                now,
                reason=refused_reason or f"passive_{reason}",
            )
            return (
                EntryExecutionOutcome.ZERO_FILL
                if reason == "expired" and refused_reason is None
                else EntryExecutionOutcome.CLAIM_DENIED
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
        drift — ``_fill_time_gate_reason`` 공유 SSOT). 하나라도 거부면 None(호출자가 방면/
        정산). 1회 제한은 구조로 강제된다 — fallback 기록 후 projection 누적이 tape 누적을
        앞서므로 재진입 조건(cum == tape)이 다시는 참이 되지 않는다."""
        client_order_id = projection.client_order_id
        if now > intent.expires_at:
            return None
        if self._effect_store.reverify_working_entry(client_order_id, now) is not None:
            return None
        if self._intent_refusal(intent) is not None:
            return None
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
            intent, client_order_id, average_price=fill.average_fill_price, book=book
        )
        if gate_reason is not None:
            logger.info(
                "passive fallback refused (%s) %s %s — residual released",
                gate_reason, intent.symbol, client_order_id,
            )
            return None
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
