"""Immutable management situations and one-action decision contract."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass
from datetime import datetime
from enum import Enum, IntEnum
from typing import Mapping, Optional, Tuple

from auto_trade.position.lifecycle import LifecycleState
from auto_trade.risk.models import (
    ExposureCoordinates, ParentExposureTarget, PendingExposureOrder, ParentExposureDemand, VenueBracket,
    _exposure_amount, _exposure_text, _exposure_version,
)
from auto_trade.strategies.models import Side


class Situation(str, Enum):
    LIQUIDATION_IMMINENT = "liquidation_imminent"
    EXCHANGE_DEGRADED_WITH_POSITION = "exchange_degraded_with_position"
    PROTECTION_DEBT = "protection_debt"
    KILL_EXIT_REQUIRED = "kill_exit_required"
    STRUCTURAL_INVALIDATION = "structural_invalidation"
    THESIS_DISQUALIFIER_FIRED = "thesis_disqualifier_fired"
    SCENARIO_EXPIRED = "scenario_expired"
    ADVERSE_LIQUIDITY_SHIFT = "adverse_liquidity_shift"
    REVERSAL_EVIDENCE = "reversal_evidence"
    # S3 전담팀 (2026-07-27): DEMOTED to a P4 HOLD judgment-zone observation (was P3 PARTIAL_EXIT —
    # the "어디 닿으면 딱" archetype). The legacy exit_policy=None coordinate touch now only OPENS
    # judgment, like TARGET_ZONE_REACHED; actual reduction is decided by the signal/structure exits.
    TP1_REACHED = "tp1_reached"
    # S4 (2026-07-22): a WINNER whose declared signal (ExitPolicy.thesis_kind) has decayed enough to
    # scale out — the signal-driven partial that REPLACES the legacy TP1 price-target partial for
    # ExitPolicy scenarios (청산 = 가격 목표 도달이 아니라 신호가 죽어서). P3_PROFIT_PROTECT band /
    # PARTIAL_EXIT action; the two never both drive a scenario because the frame suppresses
    # take_profit_1 when an exit_policy is present (single path).
    SIGNAL_DECAY = "signal_decay"
    # S3b (2026-07-25 대표님 goal): a WINNER whose move was REJECTED at its opposing profit barrier —
    # a short's nearest major support held (close back above after piercing it) / a long's resistance
    # held. The move STALLED at structure (a 4h-trend-reversal-in-the-making); bank the profit AT the
    # barrier instead of riding back to the invalidation. Same P3_PROFIT_PROTECT / PARTIAL_EXIT band as
    # SIGNAL_DECAY — a structure take-profit, symmetric long/short. S3 (2026-07-27): the bank is
    # approach-character conditional — a panic thesis-direction H1 approach (the study's 82%/69%
    # break cell) suppresses the immediate bank (manage/barrier_facts._panic_break_suppresses_bank).
    PROFIT_BARRIER_REJECTION = "profit_barrier_rejection"
    BREAKEVEN_EARNED = "breakeven_earned"
    EXHAUSTION_GIVEBACK = "exhaustion_giveback"
    TIME_BUDGET_EXHAUSTED = "time_budget_exhausted"
    TREND_ALIVE = "trend_alive"
    HEALTHY_PULLBACK = "healthy_pullback"
    EVENT_WINDOW_APPROACHING = "event_window_approaching"
    REGIME_TRANSITION = "regime_transition"
    PLANNED_LADDER_READY = "planned_ladder_ready"
    PYRAMID_PROOF_READY = "pyramid_proof_ready"
    SECONDARY_SIGNAL_SUPPORTS = "secondary_signal_supports"
    NO_MATERIAL_CHANGE = "no_material_change"
    # 42j-b (MF6 CANCEL_RESTING axis): a planned add rung is invalidated while the
    # thesis is compromised (Goal §3 #22 — the 21-lattice is a floor, MF6 extends it).
    SCALE_IN_INVALIDATED = "scale_in_invalidated"
    # B4 macro consumption (대표님 2026-07-20 "지수/뉴스가 유리하고 수익권이면 좀 더 홀드"): a
    # winning position (favorable_r>0) whose side is aligned with a favorable US-macro read
    # (risk_score sign). A SOFT P4-HOLD observability fact — its real effect is the
    # ManageHoldContext trail-and-hold seam, never a hard action. Never P0-P2 (soft-only lock).
    MACRO_FAVORABLE_HOLD = "macro_favorable_hold"
    # Strategy-declared coordinates are JUDGMENT STARTS, never direct order commands. These P4
    # observations let the existing P3/P4/P5 lattice choose hold / partial / add from the full
    # signal context while P0/P1 hard safety facts remain unoverrideable.
    TARGET_ZONE_REACHED = "target_zone_reached"
    INVALIDATION_ZONE_APPROACHED = "invalidation_zone_approached"


class ManageMode(str, Enum):
    """WHICH management authority governs a tick (Replay Lab 채점 seam — 라이브는 항상 LATTICE).

    ``LATTICE`` — 08 동적 격자 그대로. 라이브 런타임의 유일한 값이며, 이 열거가 존재하기 전과
    바이트 동일한 거동이다(모든 기본값).

    ``PLAYBOOK_ONLY`` — 포지션을 지배하는 것은 **시나리오가 선언한 좌표**(보호 SL·도면 TP·
    무효화)와 **선언 매뉴얼**(``manage/playbook.ManagementPlaybook``)뿐이다. 격자의 재량 액션
    (트레일 tighten·비선언 partial·ADD)은 집행되지 않고 **기록된다**(:data:`~auto_trade.position.
    priority.is_manual_only_suppressed` 이 분류를 소유). 대표님 확정
    (``01_flow_V3/11_replay/Goal.md`` §1-B "동적 관리 폐기 — 관리는 매뉴얼(사전 선언)이 전부")을
    백테스트 채점에서 실제로 성립시키는 모드이며, 안전 불변식(kill 청산 레인·보호 재무장·
    청산 임박·거래소 degraded)은 이 모드에서도 억제 대상이 아니다.
    """

    LATTICE = "lattice"
    PLAYBOOK_ONLY = "playbook_only"


class ManageAction(str, Enum):
    """Atomic management actions, ranked by :data:`ACTION_RISK_ORDER`.

    ``CANCEL_RESTING`` is produced (42j-b) by the ``SCALE_IN_INVALIDATED`` situation:
    an unconsumed planned add rung whose thesis was invalidated this tick. Because that
    trigger ALWAYS co-fires a higher-ranked exit (STRUCTURAL / DISQUALIFIER / EXPIRED /
    REVERSAL), CANCEL_RESTING is never the *main* elected action — the resolver elects the
    exit and CANCEL_RESTING rides a **companion lane** (:func:`service._assemble_cancel_resting_directive`)
    that retires the planned rung durably (a scenario-store leg CAS to INVALIDATED — NOT a
    physical order cancel; the 08 lane has no resting physical order). On a full-flatten tick
    the scenario reap retires the rung, so the companion does not fire (no double processing).
    """

    FULL_EXIT = "full_exit"
    EXIT_ONLY = "exit_only"
    PROTECT_OR_EXIT = "protect_or_exit"
    REARM_PROTECTION = "rearm_protection"
    PARTIAL_EXIT = "partial_exit"
    CANCEL_RESTING = "cancel_resting"
    TIGHTEN_STOP = "tighten_stop"
    HOLD = "hold"
    ADD_PARTIAL = "add_partial"


class DownstreamRoute(str, Enum):
    """Where a decision's effect must be routed after 08 produces it (Goal.md §8).

    ``NONE`` — HOLD/DEFER, no order effect (journal only).
    ``RISK_INCREASE`` — an ADD that must obtain a fresh 06 RiskApproval before 07.
    ``RISK_REDUCE`` — an exit / protection re-arm that takes the 07 protective lane;
    the kill gate never blocks it (구조확정 2 carve-out).
    """

    NONE = "none"
    RISK_INCREASE = "risk_increase"
    RISK_REDUCE = "risk_reduce"


class Priority(IntEnum):
    P0_SAFETY = 0
    P1_HARD_INVALIDATION = 1
    P2_FORCED_REDUCE = 2
    P3_PROFIT_PROTECT = 3
    P4_HOLD = 4
    P5_PLANNED_ADD = 5


@dataclass(frozen=True)
class SituationFact:
    situation: Situation
    observed_at: datetime
    evidence_refs: Tuple[str, ...]

    def __post_init__(self) -> None:
        if self.observed_at.tzinfo is None or self.observed_at.utcoffset() is None:
            raise ValueError("observed_at must be timezone-aware")
        refs = tuple(value.strip() for value in self.evidence_refs if value.strip())
        if not refs or len(refs) != len(self.evidence_refs) or len(set(refs)) != len(refs):
            raise ValueError("evidence refs must be non-empty and unique")
        object.__setattr__(self, "evidence_refs", refs)


# Deterministic-resolver policy version stamped onto every ManageDecision. Mirrors the
# execute-layer naming convention (``mgmt:risk-reducing:v1`` in execute/models.py). The LLM
# ``model_version`` is a *separate* provenance handled by the M7 proposal-routing seam and is
# never folded into this field (Goal.md §8 "policy/model versions" collapses to policy here).
# v2 (Slice-9): the DEGRADED∩KILL selection rule changed — the ``manual_kill_overrides_degraded``
# carve-out now fires ONLY for an operator MANUAL-origin flatten (a metric-origin flatten yields to
# EXCHANGE_DEGRADED). Under the default flatten allowlist ({``manual:``}) the elected action is
# unchanged, but the resolver's DEGRADED-vs-KILL policy differs for a metric-origin flatten, so the
# stamped provenance version advances (v1 -> v2).
# v3 (S4 전담팀, 2026-07-27): ADVERSE_LIQUIDITY_SHIFT / REVERSAL_EVIDENCE gained a double-gated
# TIGHTEN alternate (conviction AND proven-winner), and the mitigation floor was extended across
# bands to suppressed unconditional P3 partial demands. Elected actions genuinely differ from v2
# on those ticks, so the 09 attribution can split pre/post-S4 cohorts on this stamp.
# v4 (M1-2, 2026-09-03): the declared target coordinate gained a real action — TARGET_ZONE_REACHED
# P4/HOLD -> P3/PARTIAL_EXIT with a TIGHTEN_STOP conviction alternate, plus membership in the
# spent-partial election release. It is the TP ladder's first rung, which had been unreachable since
# every weapon started declaring an ExitPolicy (that suppresses ``take_profit_1``, so TP1_REACHED
# fired zero times live). Elected actions genuinely differ from v3 on every tick a position sits in
# its declared target band, so 09 attribution and the replay report can split pre/post cohorts on
# this stamp instead of mixing them. (INVALIDATION_ZONE_APPROACHED was evaluated in the same slice
# and deliberately left a P4 observation — see the 판정 note in ``priority._POLICY``.)
# v5 (M-C, 2026-09-05): the per-position giveback cap may now be a CELL-MEASURED shrinkage estimate
# (``learn/excursion_stats`` q75 realized give-back / book cap, weighted ``n_eff/(n_eff+k)`` with a
# MEASURED k) instead of the single book constant. Every consumer of the cap — the lifecycle
# TREND_ALIVE/EXHAUSTION split, the pyramid retrace band, the add cushion — therefore elects
# genuinely different actions on a cell that has closed samples. The stamp advances at the BUILD
# boundary rather than per position on purpose: 09 attribution must not pool a book-fixed cohort with
# a cell-measured one, and a position born before the estimate existed still ran a build whose cap
# COULD move. (A runtime with no coefficient source resolves identical charters to v4 — the version
# splits the cohort, it does not claim every decision changed.)
MANAGE_POLICY_VERSION = "manage:resolve:v5"


@dataclass(frozen=True)
class ProposedGeometry:
    """Declarative geometry the resolver proposes for a decision — never an order itself.

    Every field is optional: a HOLD-class decision carries all ``None``. When present a
    price (``stop_price`` / ``take_profit_price``) must be finite and positive, an
    ``exit_fraction`` must lie strictly inside ``(0, 1)``, and ``add_band`` must be an
    ordered ``(low, high)`` pair of finite positive prices. The 42f/42g/42h assemblers turn
    these numbers into typed approvals/intents; this record only validates the shape so a
    malformed geometry fails at the decision boundary rather than deep in the execute layer.
    """

    stop_price: Optional[float] = None
    take_profit_price: Optional[float] = None
    exit_fraction: Optional[float] = None
    add_band: Optional[Tuple[float, float]] = None

    def __post_init__(self) -> None:
        for name in ("stop_price", "take_profit_price"):
            value = getattr(self, name)
            if value is not None and (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value <= 0
            ):
                raise ValueError(f"{name} must be finite and positive")
        if self.exit_fraction is not None:
            if (
                isinstance(self.exit_fraction, bool)
                or not isinstance(self.exit_fraction, (int, float))
                or not math.isfinite(self.exit_fraction)
                or not 0 < self.exit_fraction < 1
            ):
                raise ValueError("exit_fraction must be in (0, 1)")
        if self.add_band is not None:
            band = self.add_band
            if not isinstance(band, tuple) or len(band) != 2:
                raise ValueError("add_band must be a (low, high) tuple")
            for value in band:
                if (
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or not math.isfinite(value)
                    or value <= 0
                ):
                    raise ValueError("add_band bounds must be finite and positive")
            if not band[0] < band[1]:
                raise ValueError("add_band low must be below high")


def proposed_geometry_digest(geometry: Optional[ProposedGeometry]) -> str:
    """Canonical digest of a proposed geometry (``"∅"`` for ``None``).

    Folded into ``idempotency_key`` so a decision whose *numbers* changed (a different exit
    fraction, a moved stop, a new add band) yields a distinct idempotency key even though its
    logical ``decision_id`` is invariant (Goal §2 identity). Without this, 07's ledger would
    dedup two economically different management effects onto one key.
    """
    if geometry is None:
        return "∅"
    payload = {
        "stop_price": geometry.stop_price,
        "take_profit_price": geometry.take_profit_price,
        "exit_fraction": geometry.exit_fraction,
        "add_band": list(geometry.add_band) if geometry.add_band is not None else None,
    }
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True)
class ManageDecision:
    decision_id: str
    position_id: str
    frame_id: str
    position_version: int
    situation: Situation
    action: ManageAction
    priority: Priority
    evidence_refs: Tuple[str, ...]
    suppressed_situations: Tuple[Situation, ...]
    # MF5 downstream-routing fields. Optional defaults keep decisions constructed without them
    # valid (backward compatibility), but the sole producer (resolve_manage_action) always
    # fills all six so a live decision is never routed on a default.
    required_downstream_route: DownstreamRoute = DownstreamRoute.NONE
    proposed_geometry: Optional[ProposedGeometry] = None
    idempotency_key: str = ""
    policy_version: str = ""
    lifecycle_before: Optional[LifecycleState] = None
    lifecycle_after: Optional[LifecycleState] = None
    # DX06 pure proposal. Runtime must consume exact physical cancellation IDs
    # through the existing effect route, not the planned-rung retirement seam.
    campaign_plan: Optional[CampaignActionPlan] = None


class TradeCampaignState(str, Enum):
    FLAT = "flat"
    SCOUT = "scout"
    BUILDING = "building"
    FULL = "full"
    HARVESTING = "harvesting"
    REDUCING = "reducing"
    HEDGED = "hedged"
    INVALIDATED = "invalidated"
    EMERGENCY_EXIT = "emergency_exit"


@dataclass(frozen=True, kw_only=True)
class CampaignAddOriginRef:
    """An unresolved journal election's original cap and lifetime, never a new grant.

    The journal reader proves this exact PK against the full original intent and
    actual fill/rung state. The pure controller cannot establish that provenance.
    """

    campaign_id: str
    revision: int
    decision_id: str
    quantity_cap: float
    expires_at: datetime

    def __post_init__(self) -> None:
        for name in ("campaign_id", "decision_id"):
            value = getattr(self, name)
            if value != _exposure_text(value, name):
                raise ValueError("ADD origin requires exact journal identity")
        if type(self.revision) is not int or self.revision < 1:
            raise ValueError("ADD origin revision must be a positive integer")
        quantity = _exposure_amount(self.quantity_cap, "quantity_cap")
        if quantity <= 0:
            raise ValueError("ADD origin cap must be positive")
        object.__setattr__(self, "quantity_cap", quantity)
        if (not isinstance(self.expires_at, datetime) or self.expires_at.tzinfo is None
                or self.expires_at.utcoffset() is None):
            raise ValueError("ADD origin expiry must be timezone-aware")


@dataclass(frozen=True, kw_only=True)
class CampaignActionPlan:
    """Exact effect proposal, never an approval or a cancellation acknowledgement."""

    trade_campaign_id: str
    campaign_revision: int
    target_decision_revision: int
    target_binding_digest: str
    reason: str
    requested_quantity: Optional[float] = None
    planned_add_leg_id: Optional[str] = None
    cancel_requests: Tuple[Tuple[str, str], ...] = ()
    rebalance_bracket_digest: Optional[str] = None
    rebalance_bracket_version: Optional[str] = None
    add_origin: Optional[CampaignAddOriginRef] = None

    def __post_init__(self) -> None:
        for name in ("trade_campaign_id", "target_binding_digest", "reason"):
            object.__setattr__(self, name, _exposure_text(getattr(self, name), name))
        for name in ("campaign_revision", "target_decision_revision"):
            _exposure_version(getattr(self, name), name)
        object.__setattr__(self, "requested_quantity", _exposure_amount(
            self.requested_quantity, "requested_quantity", optional=True))
        if self.planned_add_leg_id is not None:
            object.__setattr__(self, "planned_add_leg_id", _exposure_text(self.planned_add_leg_id, "planned_add_leg_id"))
        raw_requests = tuple(self.cancel_requests)
        if any(not isinstance(pair, (tuple, list)) for pair in raw_requests):
            raise ValueError("cancel requests require structured order/request pairs")
        requests = tuple(tuple(pair) for pair in raw_requests)
        if any(len(pair) != 2 for pair in requests):
            raise ValueError("cancel requests require exact order/request IDs")
        for pair in requests:
            for value in pair:
                _exposure_text(value, "cancel identity")
        if len({pair[0] for pair in requests}) != len(requests):
            raise ValueError("duplicate cancellation order")
        if requests and (self.requested_quantity is not None or self.planned_add_leg_id is not None):
            raise ValueError("cancellation and quantity proposals are separate actions")
        object.__setattr__(self, "cancel_requests", tuple(sorted(requests)))
        if (self.rebalance_bracket_digest is None) != (self.rebalance_bracket_version is None):
            raise ValueError("rebalance bracket digest and version must be paired")
        for name in ("rebalance_bracket_digest", "rebalance_bracket_version"):
            if getattr(self, name) is not None:
                object.__setattr__(self, name, _exposure_text(getattr(self, name), name))
        if self.add_origin is not None:
            origin = self.add_origin
            if type(origin) is not CampaignAddOriginRef:
                raise ValueError("ADD origin must be a typed journal reference")
            if origin.campaign_id != self.trade_campaign_id or origin.revision >= self.campaign_revision:
                raise ValueError("ADD origin must precede this campaign decision")
            if (self.planned_add_leg_id is None or self.requested_quantity is None
                    or self.requested_quantity > origin.quantity_cap):
                raise ValueError("ADD resume requires its original rung and bounded quantity")


@dataclass(frozen=True, kw_only=True)
class TradeCampaignParent:
    """One physical parent, including all executable I/R cancel-pending residuals.

    None quantity/pending means unknown; () pending is an observed empty book.
    The producer must supply complete physical remaining quantities, not layer
    quantities duplicated once per strategy or planning leg.
    """

    position_id: str
    position_version: int
    side: Side
    layer_ids: Tuple[str, ...]
    remaining_quantity: Optional[float]
    pending_orders: Optional[Tuple[PendingExposureOrder, ...]]
    facts: Tuple[SituationFact, ...] = ()
    planned_add_leg_id: Optional[str] = None
    add_band: Optional[Tuple[float, float]] = None
    consumed_add_leg_ids: Tuple[str, ...] = ()
    lifecycle: Optional[LifecycleState] = None
    desired_demand: Optional[ParentExposureDemand] = None
    desired_decision: Optional[ManageDecision] = None
    add_origin: Optional[CampaignAddOriginRef] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "position_id", _exposure_text(self.position_id, "position_id"))
        _exposure_version(self.position_version, "position_version")
        if not isinstance(self.side, Side):
            raise ValueError("campaign parent requires Side")
        object.__setattr__(self, "remaining_quantity", _exposure_amount(
            self.remaining_quantity, "remaining_quantity", optional=True))
        for name in ("layer_ids", "consumed_add_leg_ids"):
            values = tuple(_exposure_text(value, name) for value in getattr(self, name))
            if len(set(values)) != len(values):
                raise ValueError(f"duplicate {name}")
            object.__setattr__(self, name, tuple(sorted(values)))
        if self.pending_orders is not None:
            orders = tuple(self.pending_orders)
            if any(type(order) is not PendingExposureOrder for order in orders):
                raise ValueError("campaign pending requires PendingExposureOrder")
            if len({order.order_id for order in orders}) != len(orders):
                raise ValueError("duplicate pending order")
            object.__setattr__(self, "pending_orders", tuple(sorted(orders, key=lambda item: item.order_id)))
        facts = tuple(self.facts)
        if any(type(fact) is not SituationFact for fact in facts):
            raise ValueError("campaign facts require SituationFact")
        object.__setattr__(self, "facts", tuple(sorted(facts, key=lambda item: (item.situation.value, item.observed_at, item.evidence_refs))))
        if self.planned_add_leg_id is not None:
            object.__setattr__(self, "planned_add_leg_id", _exposure_text(self.planned_add_leg_id, "planned_add_leg_id"))
        ProposedGeometry(add_band=self.add_band)
        if self.lifecycle is not None and not isinstance(self.lifecycle, LifecycleState):
            raise ValueError("parent lifecycle must be LifecycleState")
        if self.add_origin is not None and type(self.add_origin) is not CampaignAddOriginRef:
            raise ValueError("parent ADD origin must be a typed journal reference")
        if (self.desired_demand is None) != (self.desired_decision is None):
            raise ValueError("campaign desired demand and original decision must be paired")
        if self.desired_demand is not None:
            demand, decision = self.desired_demand, self.desired_decision
            if type(demand) is not ParentExposureDemand or type(decision) is not ManageDecision:
                raise ValueError("campaign desired source must be typed")
            if (demand.parent_position_id, demand.side) != (self.position_id, self.side):
                raise ValueError("campaign desired source belongs to another parent")
            if demand.source_position_version > self.position_version:
                raise ValueError("campaign desired source position version is from the future")
            if (decision.position_id, decision.position_version, decision.decision_id, decision.policy_version) != (
                    demand.parent_position_id, demand.source_position_version,
                    demand.source_decision_id, demand.source_policy_version):
                raise ValueError("campaign desired decision coordinates differ")
            if decision.priority <= Priority.P1_HARD_INVALIDATION or decision.action not in (
                    ManageAction.PARTIAL_EXIT, ManageAction.FULL_EXIT, ManageAction.EXIT_ONLY):
                raise ValueError("campaign desired source must be an ordinary elected reduction")
            if decision.required_downstream_route is not DownstreamRoute.RISK_REDUCE:
                raise ValueError("campaign desired reduction requires its existing risk route")


@dataclass(frozen=True, kw_only=True)
class TradeCampaignView(ExposureCoordinates):
    """Immutable campaign/decision-revision input; runtime owns physical seals.

    parent_targets is the complete DX05 campaign vector, including unfilled
    planned-leg targets. Only actual physical parents produce management
    actions; the existing entry producer owns FLAT -> first entry.
    """

    trade_campaign_id: str
    state: TradeCampaignState
    revision: int
    evidence_digest: str
    parents: Tuple[TradeCampaignParent, ...]
    parent_targets: Tuple[ParentExposureTarget, ...]
    parents_complete: bool
    invalidation: Optional[bool] = None
    initial_budget_cash: Optional[float] = None
    remaining_budget_cash: Optional[float] = None
    active_stop_risk_cash: Optional[float] = None
    pending_risk_cash: Optional[float] = None
    remaining_cost_tail_cash: Optional[float] = None
    margin_available_cash: Optional[float] = None
    net_cash: Optional[float] = None
    last_evidence_digest: Optional[str] = None
    last_target_digest: Optional[str] = None
    rebalance_floor_notional_usdt: float = 0.0
    rebalance_bracket: Optional[VenueBracket] = None

    def __post_init__(self) -> None:
        super().__post_init__()
        for name in ("trade_campaign_id", "evidence_digest"):
            object.__setattr__(self, name, _exposure_text(getattr(self, name), name))
        for name in ("last_evidence_digest", "last_target_digest"):
            if getattr(self, name) is not None:
                object.__setattr__(self, name, _exposure_text(getattr(self, name), name))
        _exposure_version(self.revision, "revision")
        if not isinstance(self.state, TradeCampaignState):
            raise ValueError("state must be TradeCampaignState")
        if type(self.parents_complete) is not bool or (
                self.invalidation is not None and type(self.invalidation) is not bool):
            raise ValueError("coverage/invalidation must be explicit booleans")
        for name in ("initial_budget_cash", "remaining_budget_cash", "active_stop_risk_cash",
                     "pending_risk_cash", "remaining_cost_tail_cash", "margin_available_cash"):
            object.__setattr__(self, name, _exposure_amount(getattr(self, name), name, optional=True))
        if self.net_cash is not None and (type(self.net_cash) not in (int, float) or not math.isfinite(self.net_cash)):
            raise ValueError("net_cash must be finite or unknown")
        object.__setattr__(self, "rebalance_floor_notional_usdt", _exposure_amount(
            self.rebalance_floor_notional_usdt, "rebalance_floor_notional_usdt"))
        if self.rebalance_bracket is not None and type(self.rebalance_bracket) is not VenueBracket:
            raise ValueError("rebalance bracket must be a VenueBracket or unknown")
        parents, targets = tuple(self.parents), tuple(self.parent_targets)
        if any(type(parent) is not TradeCampaignParent for parent in parents):
            raise ValueError("parents require TradeCampaignParent")
        if any(type(target) is not ParentExposureTarget for target in targets):
            raise ValueError("parent targets require ParentExposureTarget")
        for values in (
            [parent.position_id for parent in parents],
            [layer for parent in parents for layer in parent.layer_ids],
            [order.order_id for parent in parents for order in parent.pending_orders or ()],
            [target.parent_key for target in targets],
        ):
            if len(set(values)) != len(values):
                raise ValueError("campaign physical parent/layer/order/target ownership is duplicated")
        if any(fact.observed_at > self.as_of for parent in parents for fact in parent.facts):
            raise ValueError("campaign fact is from the future")
        if any(parent.add_origin is not None and (
                parent.add_origin.campaign_id != self.trade_campaign_id or parent.add_origin.revision >= self.revision)
                for parent in parents):
            raise ValueError("parent ADD origin must precede this campaign revision")
        if any(parent.remaining_quantity is not None and not math.isfinite(
                parent.remaining_quantity * self.valuation_price) for parent in parents):
            raise ValueError("campaign parent notional overflow")
        object.__setattr__(self, "parents", tuple(sorted(parents, key=lambda item: item.position_id)))
        object.__setattr__(self, "parent_targets", tuple(sorted(targets, key=lambda item: item.parent_key)))

    def _notional(self, side: Side, *, target: bool) -> Optional[float]:
        if not target and not self.parents_complete:
            return None
        values = ([item.target_notional_usdt for item in self.parent_targets if item.side is side]
                  if target else [None if item.remaining_quantity is None else item.remaining_quantity * self.valuation_price
                                  for item in self.parents if item.side is side])
        return None if any(value is None for value in values) else math.fsum(values)

    @property
    def current_long_notional_usdt(self) -> Optional[float]:
        return self._notional(Side.LONG, target=False)

    @property
    def current_short_notional_usdt(self) -> Optional[float]:
        return self._notional(Side.SHORT, target=False)

    @property
    def target_long_notional_usdt(self) -> Optional[float]:
        return self._notional(Side.LONG, target=True)

    @property
    def target_short_notional_usdt(self) -> Optional[float]:
        return self._notional(Side.SHORT, target=True)


def campaign_rebalance_bracket_digest(bracket: VenueBracket) -> str:
    """Bind the original typed filters and their unchanged source validity times."""
    if type(bracket) is not VenueBracket:
        raise ValueError("rebalance bracket digest requires VenueBracket")
    payload = asdict(bracket)
    for name in ("as_of", "expires_at"):
        payload[name] = payload[name].isoformat()
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


# Same-priority tie-break order (Goal 2 lattice: strongest risk reduction first).
# Single source of truth — imported by both priority.py (fact ranking) and
# llm.py (proposal-relaxation clamp) so the two never drift.
ACTION_RISK_ORDER = {
    ManageAction.FULL_EXIT: 0,
    ManageAction.EXIT_ONLY: 1,
    ManageAction.PROTECT_OR_EXIT: 2,
    ManageAction.PARTIAL_EXIT: 3,
    ManageAction.CANCEL_RESTING: 4,
    ManageAction.REARM_PROTECTION: 5,
    ManageAction.TIGHTEN_STOP: 6,
    ManageAction.HOLD: 7,
    ManageAction.ADD_PARTIAL: 8,
}


# Exhaustive action -> downstream route table. Every ManageAction has exactly one route so an
# assembler can never misroute; only ADD increases risk (06 reapproval), HOLD is a no-op, and
# every exit / protection-move reduces risk (07 protective lane). ``PROTECT_OR_EXIT`` and
# ``CANCEL_RESTING`` are risk-reducing seams consumed by later slices (42g-42j).
ACTION_ROUTE: Mapping[ManageAction, DownstreamRoute] = {
    ManageAction.FULL_EXIT: DownstreamRoute.RISK_REDUCE,
    ManageAction.EXIT_ONLY: DownstreamRoute.RISK_REDUCE,
    ManageAction.PROTECT_OR_EXIT: DownstreamRoute.RISK_REDUCE,
    ManageAction.REARM_PROTECTION: DownstreamRoute.RISK_REDUCE,
    ManageAction.PARTIAL_EXIT: DownstreamRoute.RISK_REDUCE,
    ManageAction.CANCEL_RESTING: DownstreamRoute.RISK_REDUCE,
    ManageAction.TIGHTEN_STOP: DownstreamRoute.RISK_REDUCE,
    ManageAction.HOLD: DownstreamRoute.NONE,
    ManageAction.ADD_PARTIAL: DownstreamRoute.RISK_INCREASE,
}

def _validate_route_totality(mapping: Mapping[ManageAction, DownstreamRoute]) -> None:
    """Fail-fast integrity guard for the route table (run at import).

    Mirrors priority.py's ``_validate_policy`` discipline: a newly declared action without a
    route would otherwise be silently misrouted at assembly. Raises ``ValueError`` (not a bare
    ``assert`` that ``python -O`` strips) so the guard is real in every runtime and directly
    unit-testable with a mutated mapping.
    """
    missing = set(ManageAction) - set(mapping)
    extra = set(mapping) - set(ManageAction)
    if missing or extra:
        raise ValueError(
            f"ACTION_ROUTE must map every ManageAction exactly "
            f"(missing={sorted(getattr(a, 'value', a) for a in missing)}, "
            f"extra={sorted(getattr(a, 'value', a) for a in extra)})"
        )


_validate_route_totality(ACTION_ROUTE)


__all__ = [
    "CampaignActionPlan", "CampaignAddOriginRef", "TradeCampaignParent", "TradeCampaignState", "TradeCampaignView",
    "ACTION_RISK_ORDER",
    "ACTION_ROUTE",
    "DownstreamRoute",
    "MANAGE_POLICY_VERSION",
    "ManageAction",
    "ManageDecision",
    "ManageMode",
    "Priority",
    "ProposedGeometry",
    "Situation",
    "SituationFact",
    "proposed_geometry_digest",
]
