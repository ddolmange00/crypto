"""Immutable management situations and one-action decision contract."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import datetime
from enum import Enum, IntEnum
from typing import Mapping, Optional, Tuple

from auto_trade.manage.lifecycle import LifecycleState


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
    (트레일 tighten·비선언 partial·ADD)은 집행되지 않고 **기록된다**(:data:`~auto_trade.manage.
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
