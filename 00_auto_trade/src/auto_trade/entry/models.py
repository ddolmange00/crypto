"""Immutable entry-layer contracts without sizing or execution authority."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import math
from types import MappingProxyType
from typing import Mapping, Optional, Tuple

from auto_trade.scenario.models import (
    EntryExecutionPreference,
    InvalidationSpec,
    LegRole,
    PayoffPlan,
    PriceBand,
    SecondEntryPolicy,
)
from auto_trade.scenario.edge import CellKey
from auto_trade.strategy.models import Side


def _text(value: str, name: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{name} must be non-empty")
    return normalized


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


@dataclass(frozen=True)
class ValidationCursor:
    """Contiguous closed-bar proof, separate from a leg's lifecycle revision.

    The digest binds the predicate and its immutable inputs. A different digest
    cannot reuse this proof. Availability is a knowledge clock, never bar time.
    """

    contract_digest: str
    timeframe: str
    evaluated_through: datetime
    available_at: datetime

    def __post_init__(self) -> None:
        for name in ("contract_digest", "timeframe"):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        _aware(self.evaluated_through, "evaluated_through")
        _aware(self.available_at, "available_at")
        if self.available_at < self.evaluated_through:
            raise ValueError("validation availability cannot precede evaluated bars")


#: Every premise refusal this project emits starts with this prefix, so one grep finds them
#: all and a consumer can split the axis/detail off without knowing the axis list.
PREMISE_REFUSAL_PREFIX = "premise_invalidated:"


@dataclass(frozen=True)
class PremiseSet:
    """The three premises an entry rode, bound to ONE instant and ONE revision (U3).

    Produced once by ``entry/watcher.watch_leg`` at intent emission and re-checked at every
    later stage of the order lane (intent -> reservation -> submit -> pending) by
    ``entry/premise.premise_refusal``. The axis semantics, the "unobserved is not breached"
    contract and the reason codes all live in :mod:`auto_trade.entry.premise`; this is only
    the immutable carrier.

    ``validated_through`` is a KNOWLEDGE clock (the watcher's decision instant), never bar
    time — the same discipline :class:`ValidationCursor` states for its own availability.

    ``primary_regime`` / ``gating_overlays`` are carried ALONGSIDE ``persistent_digest``
    rather than being re-derivable from it, because the persistent axis is asymmetric: an
    overlay that switched OFF is not a breach, so the comparison needs the SET, not just its
    fingerprint. The digest stays as the compact recorded revision of the pair.
    """

    birth_digest: str
    persistent_digest: str
    trigger_digest: str
    validated_through: datetime
    semantic_revision: str
    primary_regime: str
    gating_overlays: frozenset
    #: The trigger's own ``confirmed_beyond_band`` claim. It is a RE-DERIVATION INPUT, not a
    #: discriminator: ``entry/premise.trigger_breach`` feeds this stored value back into the
    #: digest so the axis can be recomputed from the STORED leg spec alone (the trigger snapshot
    #: is long gone by execution time), which means it contributes zero discrimination by
    #: construction (quant REFUTE F-7a, 2026-09-13 — said plainly rather than left to look like a
    #: compared field). Feeding the LIVE confirmation here instead would cancel every
    #: closed-reclaim entry, so the asymmetry is deliberate.
    confirmed_beyond_band_claim: bool = False
    #: The closed-bar validation CONTRACT the trigger rode, carried BESIDE ``trigger_digest``
    #: rather than inside it (astra A7 S2). Hashing it in made the whole axis un-evaluable when
    #: the stored ``validation_json`` could not be read: the re-derivation then compared a
    #: different document and reported a STORAGE fault as a declaration change. Kept separate, it
    #: is compared only when it is actually observable. ``None`` = the trigger rode no closed-bar
    #: proof (the pre-U3 default, and every leg whose evaluator declares no validation contract).
    validation_contract: Optional[str] = None

    def __post_init__(self) -> None:
        if self.validation_contract is not None:
            object.__setattr__(
                self, "validation_contract", _text(self.validation_contract, "validation_contract")
            )
        for name in (
            "birth_digest",
            "persistent_digest",
            "trigger_digest",
            "semantic_revision",
            "primary_regime",
        ):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        _aware(self.validated_through, "validated_through")
        # ``.value`` FIRST, then the text check (quant REFUTE F-7b, 2026-09-13). ``MarketOverlay``
        # is a ``str`` Enum, so a bare ``str(member)`` yields ``"MarketOverlay.VOL_SHOCK"`` — a
        # label that can never equal the ``"vol_shock"`` the comparison re-derives, which would
        # make every re-check report a breach. Production goes through
        # ``entry/premise.gating_overlay_values`` (already ``.value``), so this normalizes the
        # direct-construction path instead of leaving it as a trap.
        overlays = frozenset(
            _text(getattr(value, "value", value), "gating_overlay")
            for value in self.gating_overlays
        )
        object.__setattr__(self, "gating_overlays", overlays)
        if not isinstance(self.confirmed_beyond_band_claim, bool):
            raise ValueError("confirmed_beyond_band_claim must be a bool")


@dataclass(frozen=True)
class TriggerEvidence:
    frame_id: str
    observed_at: datetime
    evidence_refs: Tuple[str, ...]
    facts: Mapping[str, object] = field(default_factory=dict)
    #: 05 트리거가 선언한 확정 위치(`entry/trigger.py` `TriggerAssessment.confirmed_beyond_band`
    #: 를 그대로 운반) — 진입 레인의 집행시점 영역 재확인이 소비하는 계약. True = 확정이
    #: "밴드 바깥(확정 방향)"을 의미하는 closed-reclaim 계열. 기본 False = 보수적 inside-band
    #: 계약이라, 이 필드가 없던 시절에 저장된 durable intent 행도 종전 거동으로 복원된다.
    confirmed_beyond_band: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "frame_id", _text(self.frame_id, "frame_id"))
        _aware(self.observed_at, "observed_at")
        refs = tuple(_text(value, "evidence_ref") for value in self.evidence_refs)
        if not refs or len(set(refs)) != len(refs):
            raise ValueError("evidence_refs must be non-empty and unique")
        if any(not str(key).strip() for key in self.facts):
            raise ValueError("trigger fact keys must be non-empty")
        # 진입 허용 영역을 고르는 술어라 truthy 값(1·"true"·None)을 bool 로 관대하게 해석하지
        # 않는다 — 잘못 실린 값이 조용히 넓은 영역을 여는 대신 fail-closed 로 터진다.
        if not isinstance(self.confirmed_beyond_band, bool):
            raise ValueError("confirmed_beyond_band must be a bool")
        object.__setattr__(self, "evidence_refs", refs)
        object.__setattr__(self, "facts", MappingProxyType(dict(self.facts)))


@dataclass(frozen=True)
class PlannedAddRef:
    """Declared sibling allocation and price, not permission to execute an ADD."""

    band: PriceBand
    allocation_frac: float
    policy: SecondEntryPolicy

    def __post_init__(self) -> None:
        if not isinstance(self.band, PriceBand):
            raise ValueError("planned ADD band must be a PriceBand")
        if (isinstance(self.allocation_frac, bool)
                or not isinstance(self.allocation_frac, (int, float))
                or not math.isfinite(self.allocation_frac)
                or not 0 < self.allocation_frac <= 1):
            raise ValueError("planned ADD allocation_frac must be in (0, 1]")
        if self.policy not in {"PULLBACK_ADD", "PYRAMID_ADD", "BOTH"}:
            raise ValueError("planned ADD requires a second_entry policy")


@dataclass(frozen=True)
class EntryIntent:
    intent_id: str
    payload_digest: str
    decision_id: str
    scenario_id: str
    scenario_digest: str
    thesis_id: str
    strategy_id: str
    blueprint_id: str
    blueprint_version: int
    scenario_frame_id: str
    frame_id: str
    symbol: str
    side: Side
    style: str
    cell_key: CellKey
    leg_id: str
    leg_role: LegRole
    entry_band: PriceBand
    trigger_evidence: TriggerEvidence
    allocation_frac: float
    reservation_group_id: str
    invalidation: InvalidationSpec
    payoff: PayoffPlan
    created_at: datetime
    expires_at: datetime
    #: 04 무기 선언의 집행 성격 관통(maker 캠페인 슬라이스 D) — entry tick resolver(슬라이스
    #: E)가 maker/taker 를 해석하는 입력. 기본 = 현행 taker 거동(구 저장 intent 호환).
    execution_preference: EntryExecutionPreference = (
        EntryExecutionPreference.AGGRESSIVE_REQUIRED
    )
    #: U3 premise binding — the three premises this intent rode, captured at the trigger
    #: instant so every later stage of the order lane can re-check them against the live
    #: observation (:mod:`auto_trade.entry.premise`). ``None`` = a durable intent row written
    #: before U3: it carries no premise, so the order lane keeps its pre-U3 behaviour for it
    #: exactly (an upgrade boundary must not retire live intents).
    #:
    #: DELIBERATELY OUTSIDE ``payload_digest`` (``entry/idempotency``): the digest is the
    #: ORDER's immutable identity, and folding a market OBSERVATION into it would fork the
    #: idempotency key on every regime flicker — the same failure mode the setup-dedup
    #: fingerprint documents when it excludes frame-variable coordinates. The premise is
    #: bound to the intent by being carried on it and persisted in the same outbox row
    #: (one CAS with the leg event), not by changing the order's identity.
    premise: Optional["PremiseSet"] = None
    planned_add: Optional[PlannedAddRef] = None

    def __post_init__(self) -> None:
        if self.planned_add is not None:
            if not isinstance(self.planned_add, PlannedAddRef) or self.leg_role is not LegRole.LEG1:
                raise ValueError("planned_add requires a LEG1 intent and PlannedAddRef")
            if self.allocation_frac + self.planned_add.allocation_frac > 1.0 + 1e-12:
                raise ValueError("planned entry allocations exceed 1")
        if self.premise is not None and not isinstance(self.premise, PremiseSet):
            raise ValueError("premise must be a PremiseSet")
        for name in (
            "intent_id",
            "payload_digest",
            "decision_id",
            "scenario_id",
            "scenario_digest",
            "thesis_id",
            "strategy_id",
            "blueprint_id",
            "scenario_frame_id",
            "frame_id",
            "style",
            "leg_id",
            "reservation_group_id",
        ):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        object.__setattr__(self, "symbol", _text(self.symbol, "symbol").upper())
        if self.blueprint_version <= 0:
            raise ValueError("blueprint_version must be positive")
        if not isinstance(self.cell_key, CellKey):
            raise ValueError("cell_key must be a CellKey")
        if (
            self.cell_key.strategy_id != self.strategy_id
            or self.cell_key.side is not self.side
            or self.cell_key.style != self.style
        ):
            raise ValueError("entry intent and CellKey identity mismatch")
        if not 0 < self.allocation_frac <= 1:
            raise ValueError("allocation_frac must be in (0, 1]")
        if self.frame_id != self.trigger_evidence.frame_id:
            raise ValueError("intent frame must match trigger evidence frame")
        _aware(self.created_at, "created_at")
        _aware(self.expires_at, "expires_at")
        if self.expires_at <= self.created_at:
            raise ValueError("intent must expire after creation")


def target_near_edge(intent: EntryIntent) -> Optional[float]:
    """TP1 밴드의 **가까운 쪽 끝**(LONG=low·SHORT=high). 목표 없는 신호청산 도면은 ``None``.

    밴드 안 아무 가격에서나 체결될 수 있으므로 중심(mid)으로 재면 하한 안쪽에서 체결되는 목표를
    통과시키게 된다 — ``scenario.geometry_primitives.structural_target.target_clears_cost`` 와
    같은 규칙이다. 06 승인과 07 체결 재검이 이 한 함수를 공유해야 두 지점이 다른 목표를 재는
    이원화가 생기지 않는다(S03).
    """
    if not intent.payoff.targets:
        return None
    band = intent.payoff.targets[0].band
    return band.low if intent.side is Side.LONG else band.high


__all__ = [
    "PREMISE_REFUSAL_PREFIX",
    "EntryIntent",
    "PlannedAddRef",
    "PremiseSet",
    "TriggerEvidence",
    "ValidationCursor",
    "target_near_edge",
]
