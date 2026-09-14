"""Immutable scenario geometry and thesis-plan contracts."""

from __future__ import annotations

import logging
import math
import hashlib
import json
from dataclasses import asdict, dataclass, fields, replace
from datetime import datetime
from enum import Enum
from types import MappingProxyType
from typing import Literal, Mapping, Optional, Tuple

from auto_trade.strategies.models import Side

logger = logging.getLogger(__name__)


def _text(value: str, name: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{name} must be non-empty")
    return normalized


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _finite(value: float, name: str) -> None:
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite")


@dataclass(frozen=True)
class TradeCampaignSpec:
    """A trading thesis lifetime; unrelated to the research holdout campaign."""

    trade_campaign_id: str
    symbol: str
    thesis_root_id: str
    opened_at: datetime
    initial_risk_budget_cash: float
    budget_policy_version: str
    source_state_digest: Optional[str]

    def __post_init__(self) -> None:
        for name in ("trade_campaign_id", "symbol", "thesis_root_id", "budget_policy_version"):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        _aware(self.opened_at, "opened_at")
        if (isinstance(self.initial_risk_budget_cash, bool)
                or not math.isfinite(self.initial_risk_budget_cash)
                or self.initial_risk_budget_cash <= 0):
            raise ValueError("campaign risk budget must be positive finite cash")
        if self.source_state_digest is not None:
            _text(self.source_state_digest, "source_state_digest")


@dataclass(frozen=True)
class InventoryLayerRef:
    trade_campaign_id: str
    layer_id: str
    planned_leg_id: str
    parent_position_id: Optional[str]
    entry_role: str
    evidence_digest: str

    def __post_init__(self) -> None:
        for name in ("trade_campaign_id", "layer_id", "planned_leg_id", "evidence_digest"):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        if self.entry_role not in {"scout", "confirmation", "conviction"}:
            raise ValueError("invalid campaign entry role")
        if self.parent_position_id is not None:
            _text(self.parent_position_id, "parent_position_id")


#: Structural ceiling for a hypothesis log-score. The *policy* bound lives in
#: ``scenario/weights.HypothesisWeightConfig.log_score_limit`` (default 3.0) and must stay strictly
#: inside this contract ceiling — the model refuses anything beyond it so an unbounded accumulator
#: can never be persisted, whatever a future config says.
HYPOTHESIS_LOG_SCORE_LIMIT = 6.0

#: Terminal hypothesis ``status`` values — an update MUST NOT change a hypothesis that carries one.
TERMINAL_HYPOTHESIS_STATUS = frozenset({"invalidated", "expired"})

#: Every ``status`` a hypothesis may carry (U6). ``status`` is the UPDATABILITY + churn axis and is
#: subordinate to ``state``: a terminal ``state`` forces a terminal ``status`` regardless of score
#: or dwell (TTL / structural invalidation beat hysteresis).
HYPOTHESIS_STATUS = frozenset({"candidate", "active", "transition"}) | TERMINAL_HYPOTHESIS_STATUS


@dataclass(frozen=True)
class EvidenceContribution:
    """One recorded piece of NEW information behind a hypothesis log-score (U6).

    The ledger exists so a re-polled identical bucket cannot be counted twice. Identity is
    ``(cluster_id, source_event_id, window_revision)``:

    * ``cluster_id`` — the FROZEN correlation cluster (``scenario/weights.EVIDENCE_CLUSTERS``).
      CVD, taker ratio, absorption and OBI re-express the same trades, so they share one cluster
      and one cluster contributes at most once per window.
    * ``source_event_id`` — the producing stream, WITHOUT its content digest (``trend:15m``), so
      lineage survives a re-hash of the same window.
    * ``window_revision`` — the terminal closed bar of the calculation window actually used. It is
      NOT the raw full-window digest, so widening the fetched history cannot fabricate a
      confirmation (``scenario/weights.evidence_window_revision``).

    ``contribution`` is a signed log-score increment already clamped by the caller; it decays by
    ELAPSED TIME against its own ``half_life_seconds``, never by poll count.
    """

    cluster_id: str
    source_event_id: str
    window_revision: str
    contribution: float
    half_life_seconds: float
    at: datetime

    def __post_init__(self) -> None:
        for name in ("cluster_id", "source_event_id", "window_revision"):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        _finite(self.contribution, "contribution")
        _aware(self.at, "at")
        if (isinstance(self.half_life_seconds, bool) or not math.isfinite(self.half_life_seconds)
                or self.half_life_seconds <= 0):
            raise ValueError("half_life_seconds must be positive finite")

    @property
    def key(self) -> Tuple[str, str, str]:
        return (self.cluster_id, self.source_event_id, self.window_revision)

    @property
    def cluster_window(self) -> Tuple[str, str]:
        """The once-per-window gate key — a second source in the same cluster adds nothing."""
        return (self.cluster_id, self.window_revision)

    def decayed(self, *, at: datetime) -> float:
        """Half-life decay on wall-clock elapsed seconds; composable, so N polls == 1 poll.

        Refuses a clock BEFORE ``at``. The old ``elapsed <= 0`` branch returned the undecayed
        contribution, which is right at the instant of recording and a lookahead at every instant
        before it: a T+1h entry scored its full value at T, and a clock that ran backwards restated
        every score at full strength (astra A4 item 2). Evidence is worth nothing before it exists,
        and the deepest layer is where that is cheapest to guarantee.
        """
        elapsed = (at - self.at).total_seconds()
        if elapsed < 0:
            raise ValueError("evidence cannot be evaluated before it was recorded")
        if elapsed == 0:
            return self.contribution
        return self.contribution * 2.0 ** (-elapsed / self.half_life_seconds)

    def payload(self) -> dict:
        return dict(asdict(self), at=self.at.isoformat())

    @classmethod
    def from_payload(cls, payload: Mapping) -> "EvidenceContribution":
        return cls(**dict(payload, at=datetime.fromisoformat(payload["at"])))


@dataclass(frozen=True)
class EvidenceWindowGate:
    """A record that this (cluster, window) already spoke — the dedup MEMORY, NOT the score ledger.

    The two have different jobs and therefore different horizons, and conflating them is a real
    double-counting bug (astra review item 16): the ledger is capped by LENGTH so the score
    arithmetic stays cheap, and evicting its oldest entry used to erase the only record that a
    cluster had already contributed — so that cluster contributed AGAIN on the next poll, and the
    score then depended on how often we polled.

    This memory is bounded by TIME alone, never by count. The horizon that matters for dedup is
    "how long can this window still be re-delivered", and ``observe/market_view`` answers it: an
    evidence item is live only between ``available_at`` and ``expires_at == last_close + one bar``,
    i.e. for at most ONE bar period past its close. The retained span
    (``ledger_retention_half_lives`` x ``half_life_seconds``) is far longer than one bar for every
    production timeframe, so an entry is only forgotten once its window can no longer arrive.
    Size follows from that same arithmetic — windows remembered per cluster = retention / bar
    period, which is 18 at every production timeframe except 1 h (36) — and that bound is checked,
    not assumed: ``test_hypothesis_weights.test_the_gate_size_follows_from_the_half_lives`` fails
    if a future half-life makes it explode.
    """

    cluster_id: str
    window_revision: str
    half_life_seconds: float
    at: datetime

    def __post_init__(self) -> None:
        for name in ("cluster_id", "window_revision"):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        _aware(self.at, "at")
        if (isinstance(self.half_life_seconds, bool) or not math.isfinite(self.half_life_seconds)
                or self.half_life_seconds <= 0):
            raise ValueError("half_life_seconds must be positive finite")

    @property
    def cluster_window(self) -> Tuple[str, str]:
        return (self.cluster_id, self.window_revision)

    def payload(self) -> dict:
        return dict(asdict(self), at=self.at.isoformat())

    @classmethod
    def from_payload(cls, payload: Mapping) -> "EvidenceWindowGate":
        return cls(**dict(payload, at=datetime.fromisoformat(payload["at"])))


@dataclass(frozen=True)
class ScenarioHypothesis:
    hypothesis_id: str
    episode_key: str
    symbol: str
    kind: str
    side: Side
    horizon: str
    weight: Optional[float]
    state: str
    created_at: datetime
    expires_at: datetime
    invalidation_refs: Tuple[str, ...]
    evidence_refs: Tuple[str, ...]
    source_state_digest: str
    policy_version: str
    strategy_id: str
    opinion_ids: Tuple[str, ...]
    transition_reason: str
    declaration_key: Optional[str] = None
    setup_source_digest: Optional[str] = None
    # ---- U6 bounded log-score state (additive; legacy rows read back as the defaults) ----
    #: Bounded log-SCORE, not the log-odds of a probability: hypotheses overlap, so the set is not
    #: a multi-class simplex and these never normalise to 1. Derived from ``evidence_ledger``.
    log_score: float = 0.0
    #: Decision clock of the last weight update. A later poll of the SAME evidence advances this
    #: without adding a ledger entry — that is how "no new information" stays visible.
    last_update_at: Optional[datetime] = None
    evidence_ledger: Tuple[EvidenceContribution, ...] = ()
    #: Once-per-window dedup memory. NOT the ledger: it carries no score and is bounded by time
    #: only, so capping the ledger's LENGTH can never resurrect a cluster that already spoke
    #: (see :class:`EvidenceWindowGate`). A legacy row reads back empty and is backfilled from its
    #: ledger on the next update, so migration loses no gate.
    evidence_gate: Tuple[EvidenceWindowGate, ...] = ()
    #: Consecutive update cycles spent in the current ``status``, 1 on entry, saturating at the
    #: config cap so a quiet hypothesis stops minting durable revisions.
    dwell_cycles: int = 0
    status: str = "candidate"
    #: DISPLAY ONLY relative share of positive log-score across the live set. Softmax-free and
    #: explicitly NOT a probability — see ``not_probability``.
    evidence_share: Optional[float] = None
    not_probability: bool = True
    #: The set's top hypothesis at this revision (same value on every member). Never terminal.
    top_hypothesis_id: Optional[str] = None
    last_change_reason: Optional[str] = None
    #: Frozen constants version the score was produced under (clusters + half-lives + caps).
    weight_policy_version: Optional[str] = None
    #: Stamped once when the hypothesis reaches a terminal ``status``; never re-opened.
    closed_at: Optional[datetime] = None

    def __post_init__(self) -> None:
        for name in ("hypothesis_id", "episode_key", "symbol", "horizon", "source_state_digest",
                     "policy_version", "strategy_id", "transition_reason"):
            _text(getattr(self, name), name)
        if self.kind not in {"continuation", "countertrend", "reversal", "range"}:
            raise ValueError("unknown hypothesis kind")
        for name in ("declaration_key", "setup_source_digest"):
            if getattr(self, name) is not None:
                _text(getattr(self, name), name)
        if self.state not in {"watching", "active", "triggerable", "completed", "invalid", "expired"}:
            raise ValueError("unknown hypothesis state")
        if not isinstance(self.side, Side):
            raise ValueError("hypothesis side must be Side")
        if self.weight is not None and (not math.isfinite(self.weight) or not 0 <= self.weight <= 1):
            raise ValueError("hypothesis weight must be in [0,1] or unknown")
        _aware(self.created_at, "created_at")
        _aware(self.expires_at, "expires_at")
        if self.expires_at < self.created_at:
            raise ValueError("hypothesis expires before creation")
        for name in ("invalidation_refs", "evidence_refs", "opinion_ids"):
            object.__setattr__(self, name, tuple(sorted(set(getattr(self, name)))))
        if self.status not in HYPOTHESIS_STATUS:
            raise ValueError("unknown hypothesis status")
        if (isinstance(self.log_score, bool) or not math.isfinite(self.log_score)
                or abs(self.log_score) > HYPOTHESIS_LOG_SCORE_LIMIT):
            raise ValueError("hypothesis log_score must be finite within the contract ceiling")
        if isinstance(self.dwell_cycles, bool) or type(self.dwell_cycles) is not int or self.dwell_cycles < 0:
            raise ValueError("dwell_cycles must be a non-negative int")
        if self.evidence_share is not None and (
                not math.isfinite(self.evidence_share) or not 0 <= self.evidence_share <= 1):
            raise ValueError("evidence_share must be in [0,1] or unknown")
        if self.not_probability is not True:
            raise ValueError("hypothesis weights are never probabilities")
        for name in ("top_hypothesis_id", "last_change_reason", "weight_policy_version"):
            if getattr(self, name) is not None:
                _text(getattr(self, name), name)
        for name in ("last_update_at", "closed_at"):
            value = getattr(self, name)
            if value is not None:
                _aware(value, name)
                if value < self.created_at:
                    raise ValueError(f"{name} precedes hypothesis creation")
        object.__setattr__(self, "evidence_ledger", tuple(self.evidence_ledger))
        keys = [entry.key for entry in self.evidence_ledger]
        if len(set(keys)) != len(keys):
            raise ValueError("evidence ledger repeats a source lineage")
        if any(entry.at < self.created_at for entry in self.evidence_ledger):
            raise ValueError("evidence ledger precedes hypothesis creation")
        object.__setattr__(self, "evidence_gate", tuple(self.evidence_gate))
        windows = [entry.cluster_window for entry in self.evidence_gate]
        if len(set(windows)) != len(windows):
            raise ValueError("evidence gate repeats a cluster window")
        if any(entry.at < self.created_at for entry in self.evidence_gate):
            raise ValueError("evidence gate precedes hypothesis creation")

    def future_state(self, moment: datetime) -> Tuple[str, ...]:
        """Durable clocks on this row that sit strictly AFTER ``moment``; empty when it is knowable.

        ONE definition of "not yet knowable", shared by the write boundary
        (``scenario_store.record_hypotheses``) and both consume paths
        (``weights.update_hypothesis_weights`` / ``reduce_terminal_hypotheses``), so a row that
        cannot be written can also never be scored if it reaches the store by another route
        (astra A4 item 2 — the write boundary checked ``created_at`` alone, and a ledger entry
        stamped an hour ahead was then scored at full strength by an earlier clock).
        """
        late = []
        if self.created_at > moment:
            late.append("created_at")
        if self.last_update_at is not None and self.last_update_at > moment:
            late.append("last_update_at")
        if self.closed_at is not None and self.closed_at > moment:
            late.append("closed_at")
        if any(entry.at > moment for entry in self.evidence_ledger):
            late.append("evidence_ledger")
        if any(entry.at > moment for entry in self.evidence_gate):
            late.append("evidence_gate")
        return tuple(late)

    def payload(self) -> dict:
        return dict(asdict(self), side=self.side.value, created_at=self.created_at.isoformat(),
                    expires_at=self.expires_at.isoformat(),
                    evidence_ledger=[entry.payload() for entry in self.evidence_ledger],
                    evidence_gate=[entry.payload() for entry in self.evidence_gate],
                    last_update_at=None if self.last_update_at is None else self.last_update_at.isoformat(),
                    closed_at=None if self.closed_at is None else self.closed_at.isoformat())

    @classmethod
    def from_payload(cls, payload: Mapping, *, strict: bool = False) -> "ScenarioHypothesis":
        """Decode a stored row, tolerating keys a LATER version added (``strict`` refuses them).

        FORWARD compatibility only, and deliberately loud. The failing direction astra A4 item 4
        found — a pre-F4 decoder meeting an ``evidence_gate`` row and raising ``TypeError`` — cannot
        be fixed from here: that decoder is already shipped and immutable, and the contract covering
        it is that bot and Desk deploy from one tree (the optional-key set is pinned by
        ``test_the_optional_stored_keys_are_pinned``). What IS fixable is the next occurrence: an
        additive field landing after this version must degrade THIS reader to a warning rather than
        an exception. Unknown keys are never dropped silently — dropping state without saying so is
        how a store starts lying — and a missing REQUIRED key still raises, because that is data
        loss, not a version skew.

        ``strict=True`` is for the ONE caller that must not tolerate them: the CAS re-digest in
        ``scenario_store``. There, dropping an unknown field means re-digesting a newer writer's row
        WITHOUT the state it stored, and a match would then license overwriting it — so a schema
        downgrade has to stay the loud deployment fault astra A3 made it. Tolerance is safe for
        reads (a reader that shows slightly less), never for a write that could clobber.
        """
        known = {field.name for field in fields(cls)}
        unknown = sorted(set(payload) - known)
        if unknown:
            if strict:
                raise ValueError(
                    "hypothesis set row was written by a newer schema: " + ", ".join(unknown))
            logger.warning(
                "stored hypothesis carries keys this version does not know (%s) — decoding without "
                "them; a newer writer is live against this reader", ", ".join(unknown))
        accepted = {key: value for key, value in payload.items() if key in known}
        clocks = {name: None if accepted.get(name) is None else datetime.fromisoformat(accepted[name])
                  for name in ("last_update_at", "closed_at") if name in accepted}
        return cls(**dict(accepted, side=Side(accepted["side"]),
                          created_at=datetime.fromisoformat(accepted["created_at"]),
                          expires_at=datetime.fromisoformat(accepted["expires_at"]),
                          evidence_ledger=tuple(EvidenceContribution.from_payload(entry)
                                                for entry in accepted.get("evidence_ledger", ())),
                          evidence_gate=tuple(EvidenceWindowGate.from_payload(entry)
                                              for entry in accepted.get("evidence_gate", ())),
                          **clocks))

    @property
    def digest(self) -> str:
        payload = self.payload()
        # New frame/opinion delivery identifiers cannot add a state confirmation.
        payload.pop("opinion_ids")
        payload.pop("transition_reason")
        # Same reason for the U6 fields. What is BELIEVED is the evidence ledger plus the churn
        # state (status / dwell / top) — those stay in the digest, so durable hysteresis survives a
        # restart. What is merely EVALUATED at a clock is ``log_score`` and its display share: both
        # are pure functions of the ledger and ``now``, so between two ticks with no new evidence
        # they move by decay alone. Counting that as a new state would mint a durable revision every
        # scan tick (45 s x every symbol, forever) for a belief that did not change — the same
        # reason ``MarketEvidenceState.digest`` drops ``as_of``. The decision clock and the
        # human-readable churn reason are narration for the same reason.
        for key in ("last_update_at", "last_change_reason", "log_score", "evidence_share"):
            payload.pop(key)
        # The gate enters as a DELTA: only the windows the ledger does not already show.
        #
        # The reasoning that first excluded it wholesale was "a gate addition always co-occurs with
        # a ledger addition, so the ledger already mints the revision" — true until the ledger's
        # length cap drops that very entry while its gate window stays (astra A4 item 5). Then the
        # gate is the ONLY record that the window already spoke, no revision is minted, and a
        # restart re-delivers it as fresh evidence: -0.25 restored against 0.012183 continuous.
        # Hashing the difference mints a revision exactly when the gate carries state the ledger
        # cannot, and stays empty — so a quiet tick still mints nothing — whenever it does not.
        # Identity only (cluster + window): ``_prune_gate`` keeps a window's ORIGINAL ``at``, so
        # re-delivery cannot churn this, and a pre-gate row hashes an empty delta exactly as before.
        # An EMPTY delta drops the key entirely rather than hashing ``[]``, so the normal row —
        # every gate window represented in the ledger — hashes byte-identically to one written
        # before the gate existed. That keeps the CAS fast path (``set_digest == expected``) hitting
        # on deploy instead of pushing every symbol through the re-digest fallback.
        shown = {(entry.cluster_id, entry.window_revision) for entry in self.evidence_ledger}
        delta = sorted([entry.cluster_id, entry.window_revision] for entry in self.evidence_gate
                       if entry.cluster_window not in shown)
        if delta:
            payload["evidence_gate"] = delta
        else:
            payload.pop("evidence_gate")
        return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"),
                                         allow_nan=False).encode()).hexdigest()


@dataclass(frozen=True)
class PriceBand:
    low: float
    high: float
    reference: float

    def __post_init__(self) -> None:
        for name in ("low", "high", "reference"):
            _finite(getattr(self, name), name)
        if self.low <= 0 or not self.low <= self.reference <= self.high:
            raise ValueError("price band must satisfy 0 < low <= reference <= high")


class LegRole(str, Enum):
    LEG1 = "leg1"
    LEG2 = "leg2"
    ADD = "add"


@dataclass(frozen=True)
class TriggerSpec:
    event: str
    confirmation: str
    max_wait_seconds: int
    timeframe: str = "1h"
    not_before: Optional[datetime] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "event", _text(self.event, "trigger event"))
        object.__setattr__(
            self, "confirmation", _text(self.confirmation, "trigger confirmation")
        )
        object.__setattr__(self, "timeframe", _text(self.timeframe, "trigger timeframe"))
        if self.max_wait_seconds <= 0:
            raise ValueError("max_wait_seconds must be positive")
        if self.not_before is not None:
            _aware(self.not_before, "trigger not_before")


class EntryExecutionPreference(str, Enum):
    """무기의 진입 집행 성격 선언 (maker 캠페인 슬라이스 D — 설계 SSOT §④ 소유권 사슬).

    04 는 *의미*만 선언한다 — 실제 maker/taker 판정은 entry tick 의 pure resolver(슬라이스
    E)가 freshest book·스프레드·잔여 TTL 로 해석하고, 06 이 그 resolved plan 의 비용·
    capacity 를 승인하며, 07 은 기계적으로 집행한다(전략 ID 분기 금지 — trigger semantics
    로 일반화).

    * ``AGGRESSIVE_REQUIRED`` — 지연 = 기회 소실(돌파·임펄스 류). 항상 taker. **기본값**
      — 기존 전 무기의 현행 거동과 byte-identical.
    * ``PASSIVE_PREFERRED`` — 논지가 "가격이 이 밴드로 와야 유효"(touch/fade/retest 류).
      post-only maker 우선, 조건 미충족·만료 시 resolver 정책에 따라 폴백.
    * ``ADAPTIVE`` — resolver 가 스프레드·urgency 로 선택.
    """

    AGGRESSIVE_REQUIRED = "aggressive_required"
    PASSIVE_PREFERRED = "passive_preferred"
    ADAPTIVE = "adaptive"


@dataclass(frozen=True)
class LegSpec:
    leg_id: str
    role: LegRole
    anchor_id: str
    band: PriceBand
    trigger: TriggerSpec
    allocation_frac: float
    on_fail: str
    #: 진입 집행 성격(슬라이스 D) — 기본 = 현행 거동(항상 taker). 무기 상수(프레임 불변)라
    #: setup 지문의 실행 의미 축에 편입된다(geometry digest v4).
    execution_preference: EntryExecutionPreference = (
        EntryExecutionPreference.AGGRESSIVE_REQUIRED
    )

    def __post_init__(self) -> None:
        object.__setattr__(self, "leg_id", _text(self.leg_id, "leg_id"))
        object.__setattr__(self, "anchor_id", _text(self.anchor_id, "anchor_id"))
        object.__setattr__(self, "on_fail", _text(self.on_fail, "on_fail"))
        if not math.isfinite(self.allocation_frac) or not 0 < self.allocation_frac <= 1:
            raise ValueError("allocation_frac must be in (0, 1]")
        if not isinstance(self.execution_preference, EntryExecutionPreference):
            raise ValueError("execution_preference must be an EntryExecutionPreference")


@dataclass(frozen=True)
class InvalidationSpec:
    anchor_id: str
    boundary: float
    observation_rule: str
    noise_buffer: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "anchor_id", _text(self.anchor_id, "anchor_id"))
        object.__setattr__(
            self,
            "observation_rule",
            _text(self.observation_rule, "observation_rule"),
        )
        _finite(self.boundary, "invalidation boundary")
        _finite(self.noise_buffer, "noise_buffer")
        if self.boundary <= 0 or self.noise_buffer < 0:
            raise ValueError("invalidation boundary must be positive and buffer non-negative")


@dataclass(frozen=True)
class TargetSpec:
    target_id: str
    anchor_id: str
    band: PriceBand
    exit_frac: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "target_id", _text(self.target_id, "target_id"))
        object.__setattr__(self, "anchor_id", _text(self.anchor_id, "anchor_id"))
        if not math.isfinite(self.exit_frac) or not 0 < self.exit_frac <= 1:
            raise ValueError("exit_frac must be in (0, 1]")


class ThesisKind(str, Enum):
    """What the ENTRY thesis is — hence what "signal decay" (the exit trigger) means for it.

    대표님 2026-07-22: 청산은 가격 목표가 아니라 **신호 상태**로 한다. 그 신호가 무엇인지가 셋업마다
    다르므로, 각 시나리오가 자기 종류를 선언하고 단일 관리 경로가 종류별로 소진을 측정한다.

    * ``MOMENTUM``       — 돌파/임펄스. 소진 = 모멘텀 정체. 첫 정체에 크게 확정(돌파 단타의 정석).
    * ``MEAN_REVERSION`` — 페이드/역추세. 소진 = 공정가(평균) 도달 / 모멘텀 반전. 접근하며 확정.
    * ``CONTINUATION``   — 추세 눌림 지속. 소진 = 구조 이탈 / 큰 상승 후 exhaustion. 되돌림 관용.
    """

    MOMENTUM = "momentum"
    MEAN_REVERSION = "mean_reversion"
    CONTINUATION = "continuation"


class ExitStyle(str, Enum):
    """청산 성격 — 같은 신호 하락에 얼마나 민감하게/공격적으로 스케일아웃하는가.

    전략 고정이 아니라 진입 시 맥락(HTF 정렬·변동성)으로 결정된다: 같은 전략이 SCALP 로도 SWING 으로도.

    * ``SCALP`` — 첫 약화에 크게·빨리. 되돌림 관용 0(단타엔 되돌림 = 신호 죽음). 시간예산 짧음.
    * ``SWING`` — 되돌림 관용(HEALTHY_PULLBACK = 홀드). 구조 깨짐/실증 소진에서만. 인내.
    """

    SCALP = "scalp"
    SWING = "swing"


def determine_exit_style(*, htf_trend_aligned: bool, volatility_shock: bool) -> ExitStyle:
    """Decide the exit STYLE from the entry's market context — NOT fixed per strategy (S5).

    대표님 2026-07-22 §2: "단타로 들어갈 때, 스윙으로 들어갈 때, 같은 전략이여도 다르다." style 은 전략에
    박히지 않고 진입 맥락으로 정해진다 — A5 가 HTF 정렬이면 SWING, 정렬 없이 버스트만 타면 SCALP.

    * ``SWING`` — a higher-timeframe trend BACKS the entry (aligned with the side) AND volatility is
      not shocked: ride it patiently, tolerate pullbacks (the tolerant ``swing_gamma`` ratchet).
    * ``SCALP`` — anything else (a burst without trend backing, chop, or a volatility shock): take it
      fast, bank on the first weakening (the aggressive ``scalp_gamma`` ratchet).

    Inputs are booleans the scenario materializer (S6) derives — ``htf_trend_aligned`` from the weapon's
    manifest style (a swing/day weapon fires only when a higher-TF trend backs its entry, so it IS
    HTF-aligned; a scalp weapon rides a burst/fade), ``volatility_shock`` from the VOL_SHOCK overlay.
    (The earlier regime-based derivation over-scaled patient swings — the directionless regime read
    "transition" most of the time and mislabeled every swing SCALP, 2026-07-22 라이브.) Keeping them
    booleans keeps this decision pure and observe-independent.
    """
    if htf_trend_aligned and not volatility_shock:
        return ExitStyle.SWING
    return ExitStyle.SCALP


@dataclass(frozen=True)
class ExitPolicy:
    """신호 기반 청산 선언 — 미리 정한 TP 가격을 **대체**한다 (대표님 2026-07-22).

    시나리오는 "이 셋업의 청산 신호가 무엇인가"(``thesis_kind``)와 "얼마나 민감하게 나올까"
    (``style``)를 선언하고, 가까운 구조선은 *주문*이 아니라 *맥락*(``structural_ceiling``)으로만 둔다.
    관리 로직은 단일이되 이 선언으로 파라미터화된다 — 전략별로 관리를 박지 않는다.

    ``structural_ceiling`` 은 ``None`` 가능(순수 신호 청산). 있으면 러너(마지막 물량)가 참고만 한다.
    ``runner_fraction`` = 신호가 살아있는 동안 끝까지 들고 갈 비율(스케일아웃 후 남기는 몫).
    """

    thesis_kind: ThesisKind
    style: ExitStyle
    runner_fraction: float
    structural_ceiling: Optional[PriceBand] = None
    #: An EXTERNAL EVENT instant after which this thesis no longer exists — not a lifetime timer.
    #:
    #: 대표님 2026-07-22 "수명을 없애" removed the CHURN clocks: a still-valid position must not be
    #: flushed because a bar count elapsed. That doctrine is about the position's OWN age. It does
    #: NOT cover a scheduled outside event that ENDS the premise: an option expiry settles and the
    #: max-pain pin it created stops existing at that instant, whatever price is doing. Suppressing
    #: that line would leave a position held on a thesis that has already died.
    #:
    #: ``None`` for every weapon whose premise has no external clock (all 18 pre-existing ones), so
    #: the churn suppression is unchanged for them. When set, the manage lane uses it as the
    #: TIME_BUDGET deadline VERBATIM — an absolute instant, NOT ``first_fill_at + budget``, and with
    #: no grace: the pin's force is gone at settlement, so a late fill gets less time, not more.
    external_deadline_at: Optional[datetime] = None

    def __post_init__(self) -> None:
        if not isinstance(self.thesis_kind, ThesisKind):
            raise ValueError("thesis_kind must be a ThesisKind")
        if not isinstance(self.style, ExitStyle):
            raise ValueError("style must be an ExitStyle")
        if not math.isfinite(self.runner_fraction) or not 0 <= self.runner_fraction <= 1:
            raise ValueError("runner_fraction must be in [0, 1]")
        if self.structural_ceiling is not None and not isinstance(
            self.structural_ceiling, PriceBand
        ):
            raise ValueError("structural_ceiling must be a PriceBand or None")
        if self.external_deadline_at is not None:
            _aware(self.external_deadline_at, "external_deadline_at")


SecondEntryPolicy = Literal["NONE", "PULLBACK_ADD", "PYRAMID_ADD", "BOTH"]


@dataclass(frozen=True)
class ManagementCharterSpec:
    """04's DECLARATION half of a position's management charter (S1, 설계 §4.3).

    A charter is "the management book's thresholds expressed in the units of the position that was
    actually born" (``manage/charter.py``). Two layers own the two halves, and this is the first:

    * **04 declares** — the ratios/orderings that follow from the weapon's own thesis (this record),
      plus the ONE birth observation that only exists on the materialization frame and can never be
      recovered later: the thesis-timeframe ATR. The level book and the coherent snapshot live HERE
      and nowhere downstream (``entry/`` holds no level book; the fill lane holds no candles), so an
      observation not captured here is lost.
    * **the entry fill resolves** — ``kappa``/``rho``/``phi`` and every threshold, from this spec
      plus the geometry the fill produced (average fill price, approved per-unit risk).

    ``thesis_atr`` is point-in-time by construction: ``SymbolSnapshot.candles`` is already truncated
    to the coherent watermark, so the ATR is computed over closed bars only. It is the ATR of the
    scenario's own invalidation/entry timeframe — not a global 3m — because that is the horizon the
    thesis is judged on.

    Absent (``None`` on the candidate) for any scenario whose weapon declares no ``thesis_kind``, or
    whose ATR / timeframe is not computable: the position then has no charter, exactly like every
    pre-slice row.
    """

    thesis_kind: ThesisKind
    exit_style: ExitStyle
    # h_raw(thesis_kind) — the giveback-tolerance ORDERING that follows from what the thesis is: a
    # fade hands back nothing (its giveback IS the thesis failing), a continuation is meant to
    # tolerate pullbacks. The code already grades tolerance by thesis for the signal-health band
    # (MR 0.25 < CONT 0.45 < MOM 0.6) but NOT for the giveback cap, which is the dualization this
    # removes. ⚠️ The SIGNS of the two axes are opposite (MR wants the LOWEST health band and the
    # SMALLEST giveback tolerance), so these values are derived from the thesis meaning, not copied
    # from the health band. Unverified forward-reweight prior — only the ordering is principled, and
    # it is applied as a shrinkage estimate (``manage/charter.resolve_management_charter``), so with
    # no closed-sample source it collapses to the global book value.
    kind_giveback_mult: float
    # The unit budget the two ADD families SHARE (pyramid + secondary), not one each: both count the
    # same physical thing ("another unit on this position"), and counting it twice is how one live
    # position took 15 adds. Anti-martingale relative sizes, non-increasing.
    add_units: int
    add_size_ratios: Tuple[float, ...]
    thesis_timeframe: str
    thesis_atr: float
    atr_period: int
    birth_regime: str
    max_holding_seconds: int

    second_entry: SecondEntryPolicy = "NONE"
    breakeven_min_r: float = 1.0  # unverified initial
    tp1_target: Optional[TargetSpec] = None
    runner_policy: str = "structure_trail"

    def __post_init__(self) -> None:
        if not isinstance(self.thesis_kind, ThesisKind):
            raise ValueError("thesis_kind must be a ThesisKind")
        if not isinstance(self.exit_style, ExitStyle):
            raise ValueError("exit_style must be an ExitStyle")
        if self.second_entry not in {"NONE", "PULLBACK_ADD", "PYRAMID_ADD", "BOTH"}:
            raise ValueError("invalid second_entry declaration")
        if (
            isinstance(self.breakeven_min_r, bool)
            or not isinstance(self.breakeven_min_r, (int, float))
            or not math.isfinite(self.breakeven_min_r)
            or self.breakeven_min_r <= 0
        ):
            raise ValueError("breakeven_min_r must be finite and positive")
        if self.tp1_target is not None and not isinstance(self.tp1_target, TargetSpec):
            raise ValueError("tp1_target must be a TargetSpec or None")
        object.__setattr__(self, "runner_policy", _text(self.runner_policy, "runner_policy"))
        for name in ("kind_giveback_mult", "thesis_atr"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{name} must be a real number")
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")
        for name in ("add_units", "atr_period", "max_holding_seconds"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{name} must be an integer")
        if self.add_units < 0:
            raise ValueError("add_units must be non-negative")
        if self.atr_period < 2:
            raise ValueError("atr_period must be at least two")
        if self.max_holding_seconds <= 0:
            raise ValueError("max_holding_seconds must be positive")
        ratios = tuple(float(item) for item in self.add_size_ratios)
        if len(ratios) != self.add_units:
            raise ValueError("add_size_ratios must match add_units")
        if any(not math.isfinite(item) or item <= 0 for item in ratios):
            raise ValueError("add_size_ratios must be finite and positive")
        if any(later > earlier for earlier, later in zip(ratios, ratios[1:])):
            raise ValueError("add_size_ratios must be non-increasing (anti-martingale)")
        object.__setattr__(self, "add_size_ratios", ratios)
        object.__setattr__(
            self, "thesis_timeframe", _text(self.thesis_timeframe, "thesis_timeframe")
        )
        object.__setattr__(self, "birth_regime", _text(self.birth_regime, "birth_regime"))


@dataclass(frozen=True)
class PayoffPlan:
    """Exit plan. ``targets`` are OPTIONAL as of 2026-07-22 (대표님 "시나리오에서 tp를 없애라").

    A scenario may now declare an ``exit_policy`` (signal-driven) and NO price targets. When both a
    target list and an ``exit_policy`` are absent the plan is a pure time-bounded hold; the manager's
    hard-safety lines (invalidation / kill / liquidation buffer) still bound it. A target list, when
    present, keeps its old meaning (structural ceilings the manager may still bank at) — this slice
    does not remove targets, it stops REQUIRING them, so every existing scenario is byte-identical.
    """

    targets: Tuple[TargetSpec, ...]
    runner_policy: str
    max_holding_seconds: int
    exit_policy: Optional[ExitPolicy] = None

    def __post_init__(self) -> None:
        targets = tuple(self.targets)
        ids = [target.target_id for target in targets]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate target_id")
        if sum(target.exit_frac for target in targets) > 1.0 + 1e-12:
            raise ValueError("target exit fractions exceed 1")
        if self.exit_policy is not None and not isinstance(self.exit_policy, ExitPolicy):
            raise ValueError("exit_policy must be an ExitPolicy or None")
        object.__setattr__(self, "targets", targets)
        object.__setattr__(self, "runner_policy", _text(self.runner_policy, "runner_policy"))
        if self.max_holding_seconds <= 0:
            raise ValueError("max_holding_seconds must be positive")


@dataclass(frozen=True)
class AllocationPlan:
    leg_fractions: Mapping[LegRole, float]
    add_reserve_frac: float
    reason: str

    def __post_init__(self) -> None:
        fractions = dict(self.leg_fractions)
        if not fractions:
            raise ValueError("allocation requires leg fractions")
        for role, value in fractions.items():
            if not isinstance(role, LegRole):
                raise ValueError("allocation keys must be LegRole")
            if not math.isfinite(value) or not 0 < value <= 1:
                raise ValueError("leg allocation fraction must be in (0, 1]")
        if not math.isfinite(self.add_reserve_frac) or self.add_reserve_frac < 0:
            raise ValueError("add_reserve_frac must be finite and non-negative")
        if sum(fractions.values()) + self.add_reserve_frac > 1.0 + 1e-12:
            raise ValueError("allocation fractions exceed one trade budget")
        object.__setattr__(self, "leg_fractions", MappingProxyType(fractions))
        object.__setattr__(self, "reason", _text(self.reason, "allocation reason"))


@dataclass(frozen=True)
class ThesisPlan:
    thesis_id: str
    claim: str
    evidence_refs: Tuple[str, ...]
    disqualifiers: Tuple[str, ...]
    eligibility_conditions: Tuple[str, ...]
    geometry_refs: Tuple[str, ...]
    expected_path: str
    invalidation_ref: str

    def __post_init__(self) -> None:
        for name in ("thesis_id", "claim", "expected_path", "invalidation_ref"):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        for name in (
            "evidence_refs",
            "disqualifiers",
            "eligibility_conditions",
            "geometry_refs",
        ):
            values = tuple(_text(value, name) for value in getattr(self, name))
            if not values:
                raise ValueError(f"{name} must be non-empty")
            object.__setattr__(self, name, values)


@dataclass(frozen=True)
class ScenarioCandidate:
    scenario_id: str
    input_digest: str
    strategy_id: str
    blueprint_id: str
    blueprint_version: int
    opinion_id: str
    frame_id: str
    symbol: str
    side: Side
    style: str
    created_at: datetime
    # ``None`` = THIS SETUP DOES NOT DIE OF OLD AGE (대표님 2026-07-22: "수명을 없애 ...
    # 그러고 무효화되면 없애").
    #
    # A setup is killed by PRICE breaking its premise (``invalidation``), not by a clock. The
    # previous design gave every scenario a detection-derived TTL (a 'swing' strategy got 75
    # minutes), and the live counters showed what that did: ``scenario_expired`` fired 5444 times
    # against 14 ``structural_invalidation`` — the timer out-killed the actual thesis test 388:1,
    # so the invalidation logic never got to do its job. Positions were flushed by
    # ``scenario_expired -> partial_exit`` and every planned 2nd leg died with its scenario
    # (ADD 0 / leg2 0 across 10 entries).
    #
    # This is DELIBERATELY distinct from ``feasibility.expires_at`` / ``edge.expires_at``, which
    # stay time-bounded: those bound the freshness of a CALCULATION (you may not size an order off
    # a five-minute-old book), not the life of a THESIS. Conflating the two is what produced the
    # timer in the first place.
    expires_at: Optional[datetime]
    legs: Tuple[LegSpec, ...]
    invalidation: InvalidationSpec
    payoff: PayoffPlan
    allocation: AllocationPlan
    thesis_plan: ThesisPlan
    # Point-in-time market overlays that were ACTIVE on the frame this scenario was born from,
    # as ``MarketOverlay`` values, sorted (deterministic serialization). This is an OBSERVE fact
    # about the frame, not a blueprint emission — the materializer stamps it after the blueprint
    # has produced the candidate, which is why it carries a default and no blueprint sets it.
    #
    # It exists so the learning ledger can answer "what is net-R for weapon X while VOL_SHOCK was
    # on?" — the question that used to be unanswerable because VOL_SHOCK blocked the very
    # scenarios that would have supplied the sample (observe/models.OBSERVE_ONLY_OVERLAYS). An
    # empty tuple means "no overlay was active", NOT "unknown": every materialized candidate is
    # stamped, including the empty case.
    market_overlays: Tuple[str, ...] = ()
    # The 04-declared management charter spec (S1). Like ``market_overlays`` and ``exit_policy`` it is
    # stamped by the materializer AFTER the blueprint's emission/geometry assertions and after the
    # authoritative ``input_digest`` has been bound. Birth observations remain materializer-owned;
    # the blueprint second-entry declaration is bound below when that spec arrives. ``None`` = no charter is resolvable for
    # positions born from this scenario (an un-migrated weapon, or an uncomputable birth ATR).
    charter_spec: Optional[ManagementCharterSpec] = None
    # Closed setup evidence, independent of geometry, receipt clocks and scores.
    # None cannot prove a fresh episode after a completed trading campaign.
    closed_setup_source_digest: Optional[str] = None
    closed_setup_at: Optional[datetime] = None
    # Blueprint declaration precedes birth ATR resolution. Carry it through the materializer's
    # dataclass replacements, then bind it to the charter below; None preserves legacy candidates.
    second_entry: Optional[SecondEntryPolicy] = None

    def __post_init__(self) -> None:
        for name in (
            "scenario_id",
            "input_digest",
            "strategy_id",
            "blueprint_id",
            "opinion_id",
            "frame_id",
            "style",
        ):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        object.__setattr__(self, "symbol", _text(self.symbol, "symbol").upper())
        if self.closed_setup_source_digest is not None:
            _text(self.closed_setup_source_digest, "closed_setup_source_digest")
        if self.closed_setup_at is not None:
            _aware(self.closed_setup_at, "closed_setup_at")
            if self.closed_setup_source_digest is None or self.closed_setup_at > self.created_at:
                raise ValueError("closed setup clock requires a causal source digest")
        if self.blueprint_version <= 0:
            raise ValueError("blueprint_version must be positive")
        _aware(self.created_at, "created_at")
        if self.expires_at is not None:
            _aware(self.expires_at, "expires_at")
            if self.expires_at <= self.created_at:
                raise ValueError("expires_at must be after created_at")
        legs = tuple(self.legs)
        if not legs:
            raise ValueError("scenario requires at least one leg")
        leg_ids = [leg.leg_id for leg in legs]
        leg_roles = [leg.role for leg in legs]
        if len(set(leg_ids)) != len(leg_ids) or len(set(leg_roles)) != len(leg_roles):
            raise ValueError("duplicate leg id or role")
        if set(self.allocation.leg_fractions) != set(leg_roles):
            raise ValueError("allocation roles must match scenario legs")
        for leg in legs:
            if abs(self.allocation.leg_fractions[leg.role] - leg.allocation_frac) > 1e-12:
                raise ValueError("leg and allocation fractions differ")
        object.__setattr__(self, "legs", legs)
        overlays = tuple(
            sorted(_text(value, "market overlay") for value in self.market_overlays)
        )
        if len(set(overlays)) != len(overlays):
            raise ValueError("duplicate market overlay")
        object.__setattr__(self, "market_overlays", overlays)
        if self.second_entry is not None and self.second_entry not in {
            "NONE", "PULLBACK_ADD", "PYRAMID_ADD", "BOTH"
        }:
            raise ValueError("invalid second_entry declaration")
        if self.charter_spec is not None and not isinstance(
            self.charter_spec, ManagementCharterSpec
        ):
            raise ValueError("charter_spec must be a ManagementCharterSpec or None")
        if self.charter_spec is not None:
            # Keep the actual entry payoff in the declaration passed to the birth resolver.
            object.__setattr__(self, "charter_spec", replace(
                self.charter_spec,
                second_entry=(self.charter_spec.second_entry
                              if self.second_entry is None else self.second_entry),
                tp1_target=self.payoff.targets[0] if self.payoff.targets else None,
                runner_policy=self.payoff.runner_policy,
            ))


__all__ = [
    "AllocationPlan",
    "InvalidationSpec",
    "LegRole",
    "LegSpec",
    "ExitPolicy",
    "ExitStyle",
    "ManagementCharterSpec",
    "SecondEntryPolicy",
    "determine_exit_style",
    "PayoffPlan",
    "PriceBand",
    "ScenarioCandidate",
    "TargetSpec",
    "ThesisKind",
    "ThesisPlan",
    "TriggerSpec",
]
