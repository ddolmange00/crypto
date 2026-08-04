"""Durable ScenarioStore — scenario persistence + leg-runtime CAS + TTL reaper.

Mirrors the ``effect_store`` durability discipline (``BEGIN IMMEDIATE`` write
transactions, ``rowcount == 1`` compare-and-swap, a TTL reaper) for the
scenario/watch mutation lane (I-3). Two tables:

  * ``scenarios``      — one row per materialized :class:`ScenarioCandidate`
    (frozen contract serialized verbatim + created_at/expires_at/status).

    NOTE on the ``expires_at`` COLUMN (2026-07-22). A scenario whose ``expires_at`` is ``None``
    does not die of old age — only invalidation kills it (see ``ScenarioCandidate.expires_at``).
    The column is NOT NULL and is used ONLY as a reap/active-filter INDEX ("after which instant may
    this row be swept"), so a no-expiry setup stores ``_NO_CLOCK_EXPIRY_SENTINEL`` there: far enough
    out that the clock never sweeps it, which is exactly the intended semantics. ``candidate_json``
    remains the single source of truth for the setup's own expiry — the column is derived from it,
    never consulted for a trading judgment.
  * ``scenario_legs``  — one row per leg, ``(scenario_id, leg_id)`` UNIQUE, carrying
    the serialized :class:`LegRuntime` and a ``revision`` column used for the
    monotonic +1 CAS (``reduce_leg`` advances the runtime revision by exactly one,
    entry/lifecycle.py:143). A concurrent frame that lost the CAS re-reads next tick
    (at-least-once safe) rather than forcing a second, divergent payload.

The reaper *deletes* expired rows (scenario + its legs). Deletion — not a status
flip — is what caps the otherwise unbounded ``seen_event_ids`` set carried inside
each leg runtime: once a scenario's TTL lapses its legs leave the table entirely.

Boundary (I-3b): this store persists and advances scenario/leg state only. It does
not call ``prepare``/06 risk/07 execution — emitting an ``EntryIntent`` is where the
watch tick stops (:mod:`auto_trade.app.watch`); the order lane is I-3c.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional, Tuple

from auto_trade.entry.lifecycle import LegRuntime, LegState
from auto_trade.entry.models import EntryIntent, TriggerEvidence
from auto_trade.scenario.edge import CellKey
from auto_trade.scenario.models import (
    ExitPolicy,
    ExitStyle,
    AllocationPlan,
    InvalidationSpec,
    LegRole,
    LegSpec,
    ManagementCharterSpec,
    PayoffPlan,
    ThesisKind,
    PriceBand,
    ScenarioCandidate,
    TargetSpec,
    ThesisPlan,
    TriggerSpec,
)
from auto_trade.strategy.models import Side


STATUS_ACTIVE = "active"
INTENT_READY = "ready"
INTENT_CONSUMED = "consumed"


# ── frozen-contract codec (JSON, deterministic ordering for byte-stable round-trip) ──


# Reap-index sentinel for a setup that does NOT die of old age (``ScenarioCandidate.expires_at is
# None``). The ``scenarios.expires_at`` column is NOT NULL and is consulted ONLY by the
# active-filter / sweep queries, so "never swept by the clock" is expressed as an instant the clock
# does not reach. It is storage plumbing, NOT a trading horizon: no judgment path reads it, and the
# candidate's own ``expires_at`` (None) stays the source of truth.
_NO_CLOCK_EXPIRY_SENTINEL = datetime(9999, 12, 31, tzinfo=timezone.utc)


# ── Layer-0 dead-scenario reaper (state-based, complements the clock reaper) ──
#
# The clock reaper (``reap_expired``) sweeps rows whose ``expires_at <= now``. It CANNOT touch
# a no-clock-expiry setup: single_leg scenarios store ``_NO_CLOCK_EXPIRY_SENTINEL`` (year 9999),
# so ``expires_at`` is never ``<= now`` and the clock never sweeps them. Meanwhile a leg that has
# done its job — emitted its intent (``INTENT_EMITTED``), expired, or invalidated — freezes in a
# non-watchable state (the watcher NOOPs it forever, watcher.py:116) while the ``scenarios`` row
# stays ``status='active'`` indefinitely. Nothing deletes those rows, so they accumulate without
# bound (26k live-measured, all sentinel/active). This reaper is the STATE-based sweep they need.
#
# ``_WATCHABLE_LEG_STATE_VALUES`` — the leg states the WATCH lane still acts on (it can still arm a
# NEW entry from them). Deliberately EXCLUDES ``INTENT_EMITTED``: a leg past ARMED never re-arms, so
# an intent-emitted scenario is reapable ONCE its intent's fate is resolved (guarded separately by
# the READY-intent and open-position checks in ``reap_dead_scenarios``), not kept alive forever by
# a frozen leg state. Stored as string VALUES to compare directly against the serialized runtime.
_WATCHABLE_LEG_STATE_VALUES = frozenset(
    {LegState.WAITING.value, LegState.APPROACHING.value, LegState.ARMED.value}
)
# An ADD-role rung sits WAITING until the 08 manage lane fires it and is only reachable while the
# parent position is open (protected). A WAITING ADD on an otherwise-dead scenario must therefore
# NOT count as watchable, or a scenario whose entry legs are all terminal would never be reaped.
_ADD_ROLE_VALUE = LegRole.ADD.value
# Freshness backstop: never reap a scenario whose last leg activity is within this window. Its value
# outlives the 15-minute intent TTL (``entry/idempotency._INTENT_FRESHNESS``) with margin.
#
# ⚠️ SAFETY DEPENDS ON THE FILL REGIME, NOT ON THIS MAGNITUDE (§3-J latent coupling). Today a
# scenario's order fate resolves at most ~15 min after its INTENT_EMITTED activity because entry
# fills are SINGLE-SHOT SYNCHRONOUS shadow fills and a resume fill past the reservation window is
# forbidden (``app/entry_execution`` / ``effect_store`` "a late fill is forbidden") — so by the time
# grace lapses either a position exists (protected by A) or none ever will. The (A)+(C) checks are
# the real invariant; this grace is only a coarse backstop over that same window.
#
# ⚠️ FUTURE ADAPTER: ``_LATE_FILL_STATES`` / ``PROTECTIVE_RECONCILE_REQUIRED`` (entry/lifecycle.py)
# are unwired scaffolding for a real-venue RESTING-ORDER adapter. If such an adapter can fill a
# resting order MORE than ``grace`` after the intent's activity (its intent row reaped at 15 min, no
# position yet), a late fill could then open a position whose scenario this reaper already deleted →
# an unprotected stranded position. When that adapter lands, protect must key on non-terminal
# order/reservation liveness (not just a READY intent + this grace) — do NOT rely on enlarging grace.
_DEAD_SCENARIO_REAP_GRACE_SECONDS = 1800.0


def _band_payload(band: PriceBand) -> dict:
    return {"low": band.low, "high": band.high, "reference": band.reference}


def _band_from(payload: dict) -> PriceBand:
    return PriceBand(low=payload["low"], high=payload["high"], reference=payload["reference"])


def _trigger_payload(trigger: TriggerSpec) -> dict:
    return {
        "event": trigger.event,
        "confirmation": trigger.confirmation,
        "max_wait_seconds": trigger.max_wait_seconds,
        "timeframe": trigger.timeframe,
        "not_before": (
            None if trigger.not_before is None else trigger.not_before.isoformat()
        ),
    }


def _trigger_from(payload: dict) -> TriggerSpec:
    not_before = payload["not_before"]
    return TriggerSpec(
        event=payload["event"],
        confirmation=payload["confirmation"],
        max_wait_seconds=payload["max_wait_seconds"],
        timeframe=payload["timeframe"],
        not_before=None if not_before is None else datetime.fromisoformat(not_before),
    )


def _leg_payload(leg: LegSpec) -> dict:
    return {
        "leg_id": leg.leg_id,
        "role": leg.role.value,
        "anchor_id": leg.anchor_id,
        "band": _band_payload(leg.band),
        "trigger": _trigger_payload(leg.trigger),
        "allocation_frac": leg.allocation_frac,
        "on_fail": leg.on_fail,
    }


def _leg_from(payload: dict) -> LegSpec:
    return LegSpec(
        leg_id=payload["leg_id"],
        role=LegRole(payload["role"]),
        anchor_id=payload["anchor_id"],
        band=_band_from(payload["band"]),
        trigger=_trigger_from(payload["trigger"]),
        allocation_frac=payload["allocation_frac"],
        on_fail=payload["on_fail"],
    )


def _invalidation_payload(invalidation: InvalidationSpec) -> dict:
    return {
        "anchor_id": invalidation.anchor_id,
        "boundary": invalidation.boundary,
        "observation_rule": invalidation.observation_rule,
        "noise_buffer": invalidation.noise_buffer,
    }


def _invalidation_from(payload: dict) -> InvalidationSpec:
    return InvalidationSpec(
        anchor_id=payload["anchor_id"],
        boundary=payload["boundary"],
        observation_rule=payload["observation_rule"],
        noise_buffer=payload["noise_buffer"],
    )


def _target_payload(target: TargetSpec) -> dict:
    return {
        "target_id": target.target_id,
        "anchor_id": target.anchor_id,
        "band": _band_payload(target.band),
        "exit_frac": target.exit_frac,
    }


def _target_from(payload: dict) -> TargetSpec:
    return TargetSpec(
        target_id=payload["target_id"],
        anchor_id=payload["anchor_id"],
        band=_band_from(payload["band"]),
        exit_frac=payload["exit_frac"],
    )


def _exit_policy_payload(policy) -> Optional[dict]:
    if policy is None:
        return None
    return {
        "thesis_kind": policy.thesis_kind.value,
        "style": policy.style.value,
        "runner_fraction": policy.runner_fraction,
        "structural_ceiling": (
            None
            if policy.structural_ceiling is None
            else _band_payload(policy.structural_ceiling)
        ),
        # The weapon's external event clock. It MUST survive the round trip: the manage lane reads
        # the REHYDRATED candidate, so a deadline dropped here would leave the enforcement a paper
        # tiger that only ever works in-process.
        "external_deadline_at": (
            None
            if policy.external_deadline_at is None
            else policy.external_deadline_at.isoformat()
        ),
    }


def _exit_policy_from(payload) -> Optional[ExitPolicy]:
    if payload is None:
        return None
    ceiling = payload.get("structural_ceiling")
    # 구 payload 에는 키가 없다 → None(외부 시계 없음, 기존 거동).
    deadline = payload.get("external_deadline_at")
    return ExitPolicy(
        thesis_kind=ThesisKind(payload["thesis_kind"]),
        style=ExitStyle(payload["style"]),
        runner_fraction=payload["runner_fraction"],
        structural_ceiling=None if ceiling is None else _band_from(ceiling),
        external_deadline_at=None if deadline is None else datetime.fromisoformat(deadline),
    )


def _payoff_payload(payoff: PayoffPlan) -> dict:
    return {
        "targets": [_target_payload(target) for target in payoff.targets],
        "runner_policy": payoff.runner_policy,
        "max_holding_seconds": payoff.max_holding_seconds,
        "exit_policy": _exit_policy_payload(payoff.exit_policy),
    }


def _payoff_from(payload: dict) -> PayoffPlan:
    return PayoffPlan(
        targets=tuple(_target_from(item) for item in payload["targets"]),
        runner_policy=payload["runner_policy"],
        max_holding_seconds=payload["max_holding_seconds"],
        # 구 payload 에는 키가 없다 → None(신호 정책 없음, 기존 거동).
        exit_policy=_exit_policy_from(payload.get("exit_policy")),
    )


def _allocation_payload(allocation: AllocationPlan) -> dict:
    return {
        "leg_fractions": {
            role.value: frac for role, frac in allocation.leg_fractions.items()
        },
        "add_reserve_frac": allocation.add_reserve_frac,
        "reason": allocation.reason,
    }


def _allocation_from(payload: dict) -> AllocationPlan:
    return AllocationPlan(
        leg_fractions={
            LegRole(role): frac for role, frac in payload["leg_fractions"].items()
        },
        add_reserve_frac=payload["add_reserve_frac"],
        reason=payload["reason"],
    )


def _thesis_payload(thesis: ThesisPlan) -> dict:
    return {
        "thesis_id": thesis.thesis_id,
        "claim": thesis.claim,
        "evidence_refs": list(thesis.evidence_refs),
        "disqualifiers": list(thesis.disqualifiers),
        "eligibility_conditions": list(thesis.eligibility_conditions),
        "geometry_refs": list(thesis.geometry_refs),
        "expected_path": thesis.expected_path,
        "invalidation_ref": thesis.invalidation_ref,
    }


def _thesis_from(payload: dict) -> ThesisPlan:
    return ThesisPlan(
        thesis_id=payload["thesis_id"],
        claim=payload["claim"],
        evidence_refs=tuple(payload["evidence_refs"]),
        disqualifiers=tuple(payload["disqualifiers"]),
        eligibility_conditions=tuple(payload["eligibility_conditions"]),
        geometry_refs=tuple(payload["geometry_refs"]),
        expected_path=payload["expected_path"],
        invalidation_ref=payload["invalidation_ref"],
    )


def _charter_spec_payload(spec: Optional[ManagementCharterSpec]) -> Optional[dict]:
    if spec is None:
        return None
    return {
        "thesis_kind": spec.thesis_kind.value,
        "exit_style": spec.exit_style.value,
        "kind_giveback_mult": spec.kind_giveback_mult,
        "add_units": spec.add_units,
        "add_size_ratios": list(spec.add_size_ratios),
        "thesis_timeframe": spec.thesis_timeframe,
        "thesis_atr": spec.thesis_atr,
        "atr_period": spec.atr_period,
        "birth_regime": spec.birth_regime,
        "max_holding_seconds": spec.max_holding_seconds,
    }


def _charter_spec_from(payload) -> Optional[ManagementCharterSpec]:
    if payload is None:
        return None
    return ManagementCharterSpec(
        thesis_kind=ThesisKind(payload["thesis_kind"]),
        exit_style=ExitStyle(payload["exit_style"]),
        kind_giveback_mult=payload["kind_giveback_mult"],
        add_units=payload["add_units"],
        add_size_ratios=tuple(payload["add_size_ratios"]),
        thesis_timeframe=payload["thesis_timeframe"],
        thesis_atr=payload["thesis_atr"],
        atr_period=payload["atr_period"],
        birth_regime=payload["birth_regime"],
        max_holding_seconds=payload["max_holding_seconds"],
    )


def _candidate_payload(candidate: ScenarioCandidate) -> dict:
    return {
        "scenario_id": candidate.scenario_id,
        "input_digest": candidate.input_digest,
        "strategy_id": candidate.strategy_id,
        "blueprint_id": candidate.blueprint_id,
        "blueprint_version": candidate.blueprint_version,
        "opinion_id": candidate.opinion_id,
        "frame_id": candidate.frame_id,
        "symbol": candidate.symbol,
        "side": candidate.side.value,
        "style": candidate.style,
        "created_at": candidate.created_at.isoformat(),
        "expires_at": (
            None if candidate.expires_at is None else candidate.expires_at.isoformat()
        ),
        "legs": [_leg_payload(leg) for leg in candidate.legs],
        "invalidation": _invalidation_payload(candidate.invalidation),
        "payoff": _payoff_payload(candidate.payoff),
        "allocation": _allocation_payload(candidate.allocation),
        "thesis_plan": _thesis_payload(candidate.thesis_plan),
        "market_overlays": list(candidate.market_overlays),
        "charter_spec": _charter_spec_payload(candidate.charter_spec),
    }


def serialize_candidate(candidate: ScenarioCandidate) -> str:
    """Serialize a candidate to a deterministic JSON string (byte-stable round-trip)."""
    return json.dumps(
        _candidate_payload(candidate), sort_keys=True, separators=(",", ":")
    )


# ── setup dedup (04-6 봉합, 2026-08-05 — codex 설계조사 전이 규칙) ────────────────────────
#: ``write_candidate`` 의 typed 결과. bool 이 아니라 문자열인 이유: "저장 안 됨"에 서로 다른
#: 세 가지 사실(동일 재생 no-op / 진행 보존 skip / 교체)이 있고, 계측·테스트가 구분해야 한다.
WRITE_INSERTED = "inserted"
WRITE_REPLAY_NOOP = "replay_noop"
WRITE_SUPERSEDED = "superseded_waiting"
WRITE_SKIPPED_PROGRESS = "skipped_progress"


def geometry_digest_from_payload(payload: dict) -> str:
    """후보의 BOUND 기하 지문 — setup 안에서 "같은 트레이드인가"의 판정 키.

    materializer 의 bound_geometry(scenario_id 편입분)와 같은 좌표 집합(side·전 레그
    밴드/배분·무효화 boundary·전 타깃 밴드/비율)을 canonical JSON 으로 접는다. scenario_id
    자체는 blueprint digest(프레임 가변 입력)를 물려받아 프레임마다 달라지므로, 프레임 무관
    "기하 동일성"은 이 지문이 소유한다.
    """
    doc = {
        "side": payload["side"],
        "legs": [
            {
                "role": leg["role"],
                "band": leg["band"],
                "allocation_frac": leg["allocation_frac"],
            }
            for leg in payload["legs"]
        ],
        "invalidation_boundary": payload["invalidation"]["boundary"],
        "targets": [
            {"band": target["band"], "exit_frac": target["exit_frac"]}
            for target in payload["payoff"]["targets"]
        ],
    }
    return hashlib.sha256(
        json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def deserialize_candidate(encoded: str) -> ScenarioCandidate:
    payload = json.loads(encoded)
    return ScenarioCandidate(
        scenario_id=payload["scenario_id"],
        input_digest=payload["input_digest"],
        strategy_id=payload["strategy_id"],
        blueprint_id=payload["blueprint_id"],
        blueprint_version=payload["blueprint_version"],
        opinion_id=payload["opinion_id"],
        frame_id=payload["frame_id"],
        symbol=payload["symbol"],
        side=Side(payload["side"]),
        style=payload["style"],
        created_at=datetime.fromisoformat(payload["created_at"]),
        expires_at=(
            None
            if payload.get("expires_at") is None
            else datetime.fromisoformat(payload["expires_at"])
        ),
        legs=tuple(_leg_from(item) for item in payload["legs"]),
        invalidation=_invalidation_from(payload["invalidation"]),
        payoff=_payoff_from(payload["payoff"]),
        allocation=_allocation_from(payload["allocation"]),
        thesis_plan=_thesis_from(payload["thesis_plan"]),
        # ``.get`` (not ``[]``): rows written before the field existed are legitimately absent,
        # and an already-persisted scenario must stay readable across the upgrade. Those rows
        # decode to the empty tuple — indistinguishable from "no overlay was active", which is
        # the honest reading, since the pre-upgrade gate DEFERRED every overlay-active frame:
        # a stored pre-upgrade scenario provably had no gating overlay on.
        market_overlays=tuple(payload.get("market_overlays", ())),
        # ``.get`` for the same reason as ``market_overlays``: a scenario row written before the
        # charter existed is legitimately absent and must stay readable. Absent -> no charter, which
        # is exactly the legacy state (no threshold depends on it).
        charter_spec=_charter_spec_from(payload.get("charter_spec")),
    )


def serialize_runtime(runtime: LegRuntime) -> str:
    """Serialize a leg runtime; ``seen_event_ids`` is sorted so re-serialize is stable."""
    payload = {
        "scenario_id": runtime.scenario_id,
        "leg_id": runtime.leg_id,
        "state": runtime.state.value,
        "revision": runtime.revision,
        "last_occurred_at": runtime.last_occurred_at.isoformat(),
        "seen_event_ids": sorted(runtime.seen_event_ids),
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def deserialize_runtime(encoded: str) -> LegRuntime:
    payload = json.loads(encoded)
    return LegRuntime(
        scenario_id=payload["scenario_id"],
        leg_id=payload["leg_id"],
        state=LegState(payload["state"]),
        revision=payload["revision"],
        last_occurred_at=datetime.fromisoformat(payload["last_occurred_at"]),
        seen_event_ids=frozenset(payload["seen_event_ids"]),
    )


# ── EntryIntent codec (durable intent outbox — byte-stable round-trip) ──


def _cell_key_payload(cell_key: CellKey) -> dict:
    return {
        "strategy_id": cell_key.strategy_id,
        "regime": cell_key.regime,
        "side": cell_key.side.value,
        "style": cell_key.style,
    }


def _cell_key_from(payload: dict) -> CellKey:
    return CellKey(
        strategy_id=payload["strategy_id"],
        regime=payload["regime"],
        side=Side(payload["side"]),
        style=payload["style"],
    )


def _trigger_evidence_payload(evidence: TriggerEvidence) -> dict:
    return {
        "frame_id": evidence.frame_id,
        "observed_at": evidence.observed_at.isoformat(),
        "evidence_refs": list(evidence.evidence_refs),
        "facts": dict(evidence.facts),
    }


def _trigger_evidence_from(payload: dict) -> TriggerEvidence:
    return TriggerEvidence(
        frame_id=payload["frame_id"],
        observed_at=datetime.fromisoformat(payload["observed_at"]),
        evidence_refs=tuple(payload["evidence_refs"]),
        facts=payload["facts"],
    )


def _intent_payload(intent: EntryIntent) -> dict:
    return {
        "intent_id": intent.intent_id,
        "payload_digest": intent.payload_digest,
        "decision_id": intent.decision_id,
        "scenario_id": intent.scenario_id,
        "scenario_digest": intent.scenario_digest,
        "thesis_id": intent.thesis_id,
        "strategy_id": intent.strategy_id,
        "blueprint_id": intent.blueprint_id,
        "blueprint_version": intent.blueprint_version,
        "scenario_frame_id": intent.scenario_frame_id,
        "frame_id": intent.frame_id,
        "symbol": intent.symbol,
        "side": intent.side.value,
        "style": intent.style,
        "cell_key": _cell_key_payload(intent.cell_key),
        "leg_id": intent.leg_id,
        "leg_role": intent.leg_role.value,
        "entry_band": _band_payload(intent.entry_band),
        "trigger_evidence": _trigger_evidence_payload(intent.trigger_evidence),
        "allocation_frac": intent.allocation_frac,
        "reservation_group_id": intent.reservation_group_id,
        "invalidation": _invalidation_payload(intent.invalidation),
        "payoff": _payoff_payload(intent.payoff),
        "created_at": intent.created_at.isoformat(),
        "expires_at": intent.expires_at.isoformat(),
    }


def serialize_intent(intent: EntryIntent) -> str:
    """Serialize an EntryIntent to deterministic JSON (byte-stable round-trip)."""
    return json.dumps(_intent_payload(intent), sort_keys=True, separators=(",", ":"))


def deserialize_intent(encoded: str) -> EntryIntent:
    payload = json.loads(encoded)
    return EntryIntent(
        intent_id=payload["intent_id"],
        payload_digest=payload["payload_digest"],
        decision_id=payload["decision_id"],
        scenario_id=payload["scenario_id"],
        scenario_digest=payload["scenario_digest"],
        thesis_id=payload["thesis_id"],
        strategy_id=payload["strategy_id"],
        blueprint_id=payload["blueprint_id"],
        blueprint_version=payload["blueprint_version"],
        scenario_frame_id=payload["scenario_frame_id"],
        frame_id=payload["frame_id"],
        symbol=payload["symbol"],
        side=Side(payload["side"]),
        style=payload["style"],
        cell_key=_cell_key_from(payload["cell_key"]),
        leg_id=payload["leg_id"],
        leg_role=LegRole(payload["leg_role"]),
        entry_band=_band_from(payload["entry_band"]),
        trigger_evidence=_trigger_evidence_from(payload["trigger_evidence"]),
        allocation_frac=payload["allocation_frac"],
        reservation_group_id=payload["reservation_group_id"],
        invalidation=_invalidation_from(payload["invalidation"]),
        payoff=_payoff_from(payload["payoff"]),
        created_at=datetime.fromisoformat(payload["created_at"]),
        expires_at=datetime.fromisoformat(payload["expires_at"]),
    )


# ── read-model rows ──


@dataclass(frozen=True)
class StoredLeg:
    leg_id: str
    runtime: LegRuntime
    revision: int


@dataclass(frozen=True)
class StoredScenario:
    candidate: ScenarioCandidate
    legs: Tuple[StoredLeg, ...]


def _require_aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _stored_leg_from_row(leg_id: str, runtime_json: str, revision: int) -> StoredLeg:
    """Build a StoredLeg, asserting the revision column agrees with the serialized runtime.

    The ``revision`` column and ``runtime.revision`` are written together under one CAS, so
    a mismatch means the row was corrupted or partially written out-of-band. Raising on read
    surfaces that break early instead of returning a leg whose stale column would jam every
    future CAS (a silently stuck leg).
    """
    runtime = deserialize_runtime(runtime_json)
    if runtime.revision != revision:
        raise ValueError(
            f"leg revision mismatch: column={revision} runtime={runtime.revision} "
            f"(scenario={runtime.scenario_id} leg={leg_id})"
        )
    return StoredLeg(leg_id=leg_id, runtime=runtime, revision=revision)


class SqliteScenarioStore:
    """Durable scenario/leg state with monotonic +1 revision CAS and a TTL reaper."""

    def __init__(self, path: str | Path) -> None:
        self._path = str(path)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._path, timeout=10, isolation_level=None)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            for attempt in range(3):
                try:
                    connection.execute("PRAGMA journal_mode=WAL")
                    break
                except sqlite3.OperationalError:
                    if attempt == 2:
                        raise
                    time.sleep(0.05 * (attempt + 1))
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS scenarios (
                    scenario_id TEXT PRIMARY KEY,
                    candidate_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    status TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS scenario_legs (
                    scenario_id TEXT NOT NULL,
                    leg_id TEXT NOT NULL,
                    runtime_json TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    UNIQUE (scenario_id, leg_id),
                    FOREIGN KEY (scenario_id) REFERENCES scenarios(scenario_id)
                );
                CREATE TABLE IF NOT EXISTS intents (
                    intent_id TEXT PRIMARY KEY,
                    intent_json TEXT NOT NULL,
                    state TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                -- Reap-path index: ``reap_expired`` filters ``WHERE expires_at <= now`` every
                -- watch tick. Without this, that filter is a full table scan; with the unbounded
                -- accumulation of no-clock-expiry (sentinel) scenarios the scan grew large enough
                -- to hold the write lock past ``timeout`` and starve concurrent ``write_candidate``.
                CREATE INDEX IF NOT EXISTS idx_scenarios_expires_at
                    ON scenarios(expires_at);
                """
            )
            self._migrate_setup_columns(connection)

    @staticmethod
    def _migrate_setup_columns(connection: sqlite3.Connection) -> None:
        """Additive setup-dedup columns + 1회성 백필 (04-6, 2026-08-05).

        setup key(symbol·strategy_id·side)와 geometry_digest 는 종전엔 candidate_json 안에만
        있었다 — dedup 조회가 매 쓰기마다 전 row json 파싱이 되지 않도록 컬럼으로 승격하고
        색인한다. 레거시 row(컬럼 NULL)는 json 에서 1회 백필 — 백필 없이는 12k 급 기존
        backlog 가 setup 조회에 안 걸려 영영 정리되지 않는다.
        """
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(scenarios)").fetchall()
        }
        for column in ("symbol", "strategy_id", "side", "geometry_digest"):
            if column not in columns:
                connection.execute(f"ALTER TABLE scenarios ADD COLUMN {column} TEXT")
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_scenarios_setup "
            "ON scenarios(symbol, strategy_id, side, status)"
        )
        rows = connection.execute(
            "SELECT scenario_id, candidate_json FROM scenarios WHERE symbol IS NULL"
        ).fetchall()
        for row in rows:
            try:
                payload = json.loads(row[1])
                connection.execute(
                    "UPDATE scenarios SET symbol = ?, strategy_id = ?, side = ?, "
                    "geometry_digest = ? WHERE scenario_id = ?",
                    (
                        payload["symbol"],
                        payload["strategy_id"],
                        payload["side"],
                        geometry_digest_from_payload(payload),
                        row[0],
                    ),
                )
            except (json.JSONDecodeError, KeyError, TypeError):
                # 손상 row 는 백필 불가 — setup 조회에 안 걸리고 TTL reaper 소관으로 남는다.
                continue
        connection.commit()

    def write_candidate(
        self, candidate: ScenarioCandidate, *, status: str = STATUS_ACTIVE
    ) -> str:
        """Persist a candidate with SETUP-LEVEL dedup (04-6 봉합, 2026-08-05). Typed 결과 반환.

        전이 규칙 (codex 설계조사 — 원자 BEGIN IMMEDIATE 한 트랜잭션):

        * 동일 ``scenario_id`` 실재 → :data:`WRITE_REPLAY_NOOP` (같은 프레임 재생 — advanced leg
          를 절대 초기화하지 않는 기존 계약 유지).
        * 같은 setup(symbol×strategy_id×side)의 ACTIVE 형제 중 **전 레그 WAITING/rev0(pristine)**
          이고 geometry_digest 동일한 row 실재 → 그 row 유지 + 나머지 pristine 형제 정리 후
          :data:`WRITE_REPLAY_NOOP` — created_at 을 갱신하지 않으므로 트리거 대기창은 재시작되지
          않는다(정책 불변).
        * 진행 레그(WAITING 아님 또는 rev>0)를 가진 형제 실재 → 진행 보존, pristine 형제만
          보수적으로 정리, 신규는 :data:`WRITE_SKIPPED_PROGRESS`. 레그 상태 가드가 open
          position(레그 INTENT_EMITTED 경유)과 READY intent(같은 CAS 원자 계약)를 포섭한다.
        * 그 외: pristine 형제 전부 물리 삭제 + 신규 삽입 —
          :data:`WRITE_SUPERSEDED`(형제 있었음) / :data:`WRITE_INSERTED`(신규).

        soft SUPERSEDED status 는 두지 않는다 — 현행 reaper 는 ACTIVE 만 읽어 soft row 가 다시
        영구 누적된다(같은 조사). 삭제되는 것은 pristine(무 intent·무 effect)뿐이라 손실 0.
        """
        payload_text = serialize_candidate(candidate)
        payload = json.loads(payload_text)
        digest = geometry_digest_from_payload(payload)
        connection = self._connect()
        try:
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("BEGIN IMMEDIATE")
            exists = connection.execute(
                "SELECT 1 FROM scenarios WHERE scenario_id = ?",
                (candidate.scenario_id,),
            ).fetchone()
            if exists is not None:
                connection.execute("COMMIT")
                return WRITE_REPLAY_NOOP

            siblings = connection.execute(
                """
                SELECT scenario_id, geometry_digest, created_at FROM scenarios
                WHERE symbol = ? AND strategy_id = ? AND side = ? AND status = ?
                ORDER BY created_at DESC
                """,
                (
                    candidate.symbol,
                    candidate.strategy_id,
                    candidate.side.value,
                    STATUS_ACTIVE,
                ),
            ).fetchall()
            progressed = False
            same_geometry_kept: Optional[str] = None
            prune: list[str] = []
            for sibling in siblings:
                leg_rows = connection.execute(
                    "SELECT runtime_json, revision FROM scenario_legs WHERE scenario_id = ?",
                    (sibling["scenario_id"],),
                ).fetchall()
                pristine = bool(leg_rows) and all(
                    int(leg["revision"]) == 0
                    and deserialize_runtime(leg["runtime_json"]).state is LegState.WAITING
                    for leg in leg_rows
                )
                if not pristine:
                    progressed = True
                    continue
                if (
                    sibling["geometry_digest"] == digest
                    and same_geometry_kept is None
                ):
                    same_geometry_kept = sibling["scenario_id"]  # 최신(DESC 첫) 하나만 유지
                    continue
                prune.append(sibling["scenario_id"])

            for stale_id in prune:
                connection.execute(
                    "DELETE FROM scenario_legs WHERE scenario_id = ?", (stale_id,)
                )
                connection.execute(
                    "DELETE FROM scenarios WHERE scenario_id = ?", (stale_id,)
                )

            if same_geometry_kept is not None:
                connection.execute("COMMIT")
                return WRITE_REPLAY_NOOP
            if progressed:
                connection.execute("COMMIT")
                return WRITE_SKIPPED_PROGRESS

            connection.execute(
                """
                INSERT INTO scenarios (
                    scenario_id, candidate_json, created_at, expires_at, status,
                    symbol, strategy_id, side, geometry_digest
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    candidate.scenario_id,
                    payload_text,
                    candidate.created_at.isoformat(),
                    (
                        _NO_CLOCK_EXPIRY_SENTINEL.isoformat()  # already UTC
                        if candidate.expires_at is None
                        # Normalize to UTC so the ``expires_at`` COLUMN is always a ``+00:00``
                        # isoformat (reap-path lexical order contract — 기존 주석 유지).
                        else candidate.expires_at.astimezone(timezone.utc).isoformat()
                    ),
                    status,
                    candidate.symbol,
                    candidate.strategy_id,
                    candidate.side.value,
                    digest,
                ),
            )
            for leg in candidate.legs:
                runtime = LegRuntime(
                    scenario_id=candidate.scenario_id,
                    leg_id=leg.leg_id,
                    state=LegState.WAITING,
                    revision=0,
                    last_occurred_at=candidate.created_at,
                    seen_event_ids=frozenset(),
                )
                connection.execute(
                    """
                    INSERT INTO scenario_legs (
                        scenario_id, leg_id, runtime_json, revision
                    ) VALUES (?, ?, ?, ?)
                    """,
                    (
                        candidate.scenario_id,
                        leg.leg_id,
                        serialize_runtime(runtime),
                        0,
                    ),
                )
            connection.execute("COMMIT")
            return WRITE_SUPERSEDED if prune else WRITE_INSERTED
        except Exception:
            # Only roll back a transaction that actually began. When ``BEGIN IMMEDIATE`` itself
            # failed (SQLITE_BUSY — another writer held the lock past ``timeout``), no transaction
            # is active, and an unconditional ROLLBACK raises "cannot rollback - no transaction is
            # active", masking the real "database is locked" cause the caller needs to see.
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def active_scenarios(
        self,
        now: datetime,
        *,
        include_scenario_ids: "frozenset[str] | None" = None,
    ) -> Tuple[StoredScenario, ...]:
        """Return active-status scenarios whose ``expires_at`` is still after ``now``, PLUS any
        active-status scenario whose id is in ``include_scenario_ids`` even after it expired.

        ``include_scenario_ids`` is the manage/exit join's expiry carve-out. A scenario held by a
        live shadow position is protected from the TTL reaper (``reap_expired``'s
        ``protected_scenario_ids``), so its row survives past expiry — but the plain expiry filter
        here would still drop it, and then the manage lane could no longer read the live position's
        SL/TP/invalidation/thesis spec (a join gap: reap protects the row, this join hides it). Pass
        the SAME open-position set the reaper protects (``effect_store.open_position_scenario_ids()``)
        so the two lanes stay on ONE SSOT — everything the reaper preserves this join can still
        surface, no divergent second source. Default ``None`` keeps the pure expiry semantics (the
        watch lane's call is unchanged and its ``active_scenarios`` count stays a pure non-expired
        count).
        """
        _require_aware(now, "now")
        include = include_scenario_ids or frozenset()
        with self._connect() as connection:
            scenario_rows = connection.execute(
                """
                SELECT scenario_id, candidate_json, expires_at
                FROM scenarios
                WHERE status = ?
                ORDER BY scenario_id
                """,
                (STATUS_ACTIVE,),
            ).fetchall()
            active: list[StoredScenario] = []
            for srow in scenario_rows:
                expires_at = datetime.fromisoformat(srow["expires_at"])
                _require_aware(expires_at, "stored expires_at")
                if expires_at <= now and srow["scenario_id"] not in include:
                    continue
                leg_rows = connection.execute(
                    """
                    SELECT leg_id, runtime_json, revision
                    FROM scenario_legs
                    WHERE scenario_id = ?
                    ORDER BY leg_id
                    """,
                    (srow["scenario_id"],),
                ).fetchall()
                legs = tuple(
                    _stored_leg_from_row(
                        lrow["leg_id"], lrow["runtime_json"], int(lrow["revision"])
                    )
                    for lrow in leg_rows
                )
                active.append(
                    StoredScenario(
                        candidate=deserialize_candidate(srow["candidate_json"]),
                        legs=legs,
                    )
                )
        return tuple(active)

    def read_charter_spec(self, scenario_id: str) -> Optional[ManagementCharterSpec]:
        """The 04-declared charter spec of a stored scenario, or ``None`` (S1).

        The entry fill lane needs it to resolve the position's charter, and it deliberately runs off
        DURABLE state only (never the in-memory order / a market read), so this is a primary-key read
        like :meth:`read_scenario_available_at` — one index hit per entry fill, not per tick.

        ``None`` for every reason that is not an error: the scenario was reaped, the row predates the
        charter, or the weapon declared no thesis. The position then opens with no charter, which is
        the same state as every legacy position — so a missing spec is never an entry failure.
        """
        scenario_id = scenario_id.strip()
        if not scenario_id:
            return None
        with self._connect() as connection:
            row = connection.execute(
                "SELECT candidate_json FROM scenarios WHERE scenario_id = ?",
                (scenario_id,),
            ).fetchone()
        if row is None:
            return None
        return _charter_spec_from(json.loads(row["candidate_json"]).get("charter_spec"))

    def read_leg(self, scenario_id: str, leg_id: str) -> Optional[StoredLeg]:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT leg_id, runtime_json, revision
                FROM scenario_legs
                WHERE scenario_id = ? AND leg_id = ?
                """,
                (scenario_id, leg_id),
            ).fetchone()
        if row is None:
            return None
        return _stored_leg_from_row(
            row["leg_id"], row["runtime_json"], int(row["revision"])
        )

    def apply_leg_event(
        self,
        scenario_id: str,
        leg_id: str,
        runtime: LegRuntime,
        *,
        expected_revision: int,
        intent: Optional[EntryIntent] = None,
    ) -> bool:
        """Compare-and-swap the leg runtime forward by exactly one revision.

        ``runtime`` is the post-``reduce_leg`` state; the write only lands when the
        stored ``revision`` still equals ``expected_revision`` (the pre-event value).
        A concurrent frame that already advanced the row loses the CAS (rowcount 0 →
        returns False), and re-reads next tick — at-least-once safe, no divergent
        second payload. Enforces the +1 monotonic contract (reduce_leg advances by one).

        Durable intent handoff (I-3c): when ``intent`` is supplied (an INTENT_EMITTED
        transition), it is written to the ``intents`` outbox READY **inside the same
        transaction as the CAS** — so a landed CAS atomically persists the intent, and a
        lost CAS writes nothing (the crash between CAS-commit and consumption that
        watch.py flagged can no longer drop an emitted intent). ``INSERT OR IGNORE`` on
        the ``intent_id`` PK keeps the write idempotent under at-least-once replay: a
        conflicting row is tolerated **only when its payload_digest matches** the emitting
        intent. A same-``intent_id`` row carrying a *different* payload_digest is a
        crash-replay divergence (the outbox already holds a different payload for this
        logical key), so the write raises and the transaction rolls back — including the
        CAS — restoring the "a landed CAS means *this* payload was recorded" contract.
        """
        if runtime.revision != expected_revision + 1:
            raise ValueError(
                "leg CAS requires a single monotonic revision advance (+1)"
            )
        if runtime.scenario_id != scenario_id or runtime.leg_id != leg_id:
            raise ValueError("runtime identity does not match target leg")
        if intent is not None and (
            intent.scenario_id != scenario_id or intent.leg_id != leg_id
        ):
            raise ValueError("intent does not belong to the advancing leg")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            updated = connection.execute(
                """
                UPDATE scenario_legs
                SET runtime_json = ?, revision = ?
                WHERE scenario_id = ? AND leg_id = ? AND revision = ?
                """,
                (
                    serialize_runtime(runtime),
                    runtime.revision,
                    scenario_id,
                    leg_id,
                    expected_revision,
                ),
            ).rowcount
            if updated == 1 and intent is not None:
                inserted = connection.execute(
                    """
                    INSERT OR IGNORE INTO intents (
                        intent_id, intent_json, state, created_at
                    ) VALUES (?, ?, ?, ?)
                    """,
                    (
                        intent.intent_id,
                        serialize_intent(intent),
                        INTENT_READY,
                        intent.created_at.isoformat(),
                    ),
                ).rowcount
                if inserted == 0:
                    existing_row = connection.execute(
                        "SELECT intent_json FROM intents WHERE intent_id = ?",
                        (intent.intent_id,),
                    ).fetchone()
                    existing_digest = deserialize_intent(
                        existing_row["intent_json"]
                    ).payload_digest
                    if existing_digest != intent.payload_digest:
                        raise ValueError(
                            "intent outbox payload digest conflict for intent_id="
                            f"{intent.intent_id}: stored={existing_digest} "
                            f"emitting={intent.payload_digest}"
                        )
            connection.execute("COMMIT")
            return updated == 1
        except Exception:
            # Only roll back a transaction that actually began. When ``BEGIN IMMEDIATE`` itself
            # failed (SQLITE_BUSY — another writer held the lock past ``timeout``), no transaction
            # is active, and an unconditional ROLLBACK raises "cannot rollback - no transaction is
            # active", masking the real "database is locked" cause the caller needs to see.
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def read_ready_intents(self) -> Tuple[EntryIntent, ...]:
        """Return the durable outbox intents still awaiting consumption (READY).

        Ordered by ``created_at`` then ``intent_id`` so the order lane consumes emitted
        intents in a stable, oldest-first sequence.
        """
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT intent_json
                FROM intents
                WHERE state = ?
                ORDER BY created_at, intent_id
                """,
                (INTENT_READY,),
            ).fetchall()
        return tuple(deserialize_intent(row["intent_json"]) for row in rows)

    def mark_consumed(self, intent_id: str) -> bool:
        """Compare-and-swap one outbox intent READY → CONSUMED.

        Returns True only when a READY row transitioned (exactly-once consumption); a
        second call, or a missing/already-consumed intent, returns False.
        """
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            updated = connection.execute(
                """
                UPDATE intents
                SET state = ?
                WHERE intent_id = ? AND state = ?
                """,
                (INTENT_CONSUMED, intent_id, INTENT_READY),
            ).rowcount
            connection.execute("COMMIT")
            return updated == 1
        except Exception:
            # Only roll back a transaction that actually began. When ``BEGIN IMMEDIATE`` itself
            # failed (SQLITE_BUSY — another writer held the lock past ``timeout``), no transaction
            # is active, and an unconditional ROLLBACK raises "cannot rollback - no transaction is
            # active", masking the real "database is locked" cause the caller needs to see.
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def reap_intents(
        self,
        now: datetime,
        *,
        protected_intent_ids: "frozenset[str] | None" = None,
    ) -> int:
        """Delete outbox intents that are done or stale, capping the intents table.

        Mirrors ``reap_expired`` / ``reap_expired_reservations`` (BEGIN IMMEDIATE, row
        deletion). Two disjoint reap classes:

          * CONSUMED — the order lane finished with this intent (``mark_consumed`` CAS
            landed); the row is history and can be pruned.
          * READY but past its ``expires_at`` — an intent the order lane never consumed
            (persistently risk-denied, structurally un-tradeable, or simply outlived its
            window). It can no longer arm a fresh entry (06 denies a stale intent), so the
            durable row is pruned rather than left to accumulate. Expiry lives inside the
            serialized intent (there is no expiry column), so a READY row is deserialized to
            read ``expires_at``; a CONSUMED row is pruned without deserializing.

        ``protected_intent_ids`` are READY intents whose entry already FILLED but whose stop
        protection is not yet credited (a crash in the fill->protection window). They are the
        only recovery material for a later ``_place_protection``, so an expiry-passing one is
        PRESERVED rather than pruned — otherwise the reaper would strand an unprotected
        shadow position forever. A CONSUMED protected intent is still prunable (its lane
        finished); the guard covers the READY class only.

        This is the frame-independent bound the I-3c judgment ("intent 증폭 ... TTL 상한")
        assigned to the durable outbox — deletion, not a status flip, is what caps growth.
        """
        _require_aware(now, "now")
        protected = protected_intent_ids or frozenset()
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                "SELECT intent_id, intent_json, state FROM intents"
            ).fetchall()
            doomed = []
            for row in rows:
                if row["state"] == INTENT_CONSUMED:
                    doomed.append(row["intent_id"])
                    continue
                if row["state"] == INTENT_READY:
                    if row["intent_id"] in protected:
                        # A filled-but-unprotected entry: keep it so a later tick can place
                        # the deferred stop (an unprotected shadow position must never be
                        # stranded by the TTL reaper).
                        continue
                    expires_at = deserialize_intent(row["intent_json"]).expires_at
                    _require_aware(expires_at, "stored intent expires_at")
                    if expires_at <= now:
                        doomed.append(row["intent_id"])
            for intent_id in doomed:
                connection.execute(
                    "DELETE FROM intents WHERE intent_id = ?", (intent_id,)
                )
            connection.execute("COMMIT")
            return len(doomed)
        except Exception:
            # Only roll back a transaction that actually began. When ``BEGIN IMMEDIATE`` itself
            # failed (SQLITE_BUSY — another writer held the lock past ``timeout``), no transaction
            # is active, and an unconditional ROLLBACK raises "cannot rollback - no transaction is
            # active", masking the real "database is locked" cause the caller needs to see.
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def reap_expired(
        self,
        now: datetime,
        *,
        protected_scenario_ids: Optional[frozenset[str]] = None,
    ) -> int:
        """Delete scenarios (and their legs) whose TTL has lapsed.

        Row deletion — not a status flip — is what caps the ``seen_event_ids`` growth
        carried inside each leg runtime. ``protected_scenario_ids`` is never reaped even when
        expired: a scenario with a live shadow position must survive so the exit/manage lanes
        can still read its SL/TP/invalidation spec (its deletion would strand the open
        position's protective reconstruction and management).
        """
        _require_aware(now, "now")
        protected = protected_scenario_ids or frozenset()
        # Normalize to UTC so both sides of the lexical filter share the ``+00:00`` offset that
        # ``write_candidate`` stores (see the invariant locked there).
        now_iso = now.astimezone(timezone.utc).isoformat()
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            # Only rows already past their stored expiry are reap candidates. Filtering in SQL
            # (index-backed via ``idx_scenarios_expires_at``) — instead of fetching EVERY row
            # and parsing its timestamp in Python — keeps the BEGIN IMMEDIATE write-lock hold
            # proportional to what is actually deleted, not to the whole (unbounded) table. This
            # is the fix for the live starvation: a no-clock-expiry setup stores
            # ``_NO_CLOCK_EXPIRY_SENTINEL`` (year 9999), and those accumulate without bound
            # (nothing reaps them), so the pre-filter's old full scan grew to tens of thousands
            # of rows and held the lock ~1s uncontended (far longer under scan-thread GIL load),
            # timing out every concurrent ``write_candidate``. Both sides are UTC ``+00:00``
            # isoformat (enforced at the write boundary), so ISO-8601 lexical order == chronological
            # order and the SQL ``<=`` set EQUALS the true expired set (the sentinel's 9999 is never
            # ``<= now`` → correctly excluded); the Python re-check below stays the AUTHORITY on the
            # exact per-row decision, so a microsecond-boundary row merely reaps one tick later —
            # reaping is cleanup, never time-critical, and never reaps early.
            rows = connection.execute(
                "SELECT scenario_id, expires_at FROM scenarios WHERE expires_at <= ?",
                (now_iso,),
            ).fetchall()
            expired = []
            for row in rows:
                if row["scenario_id"] in protected:
                    continue
                expires_at = datetime.fromisoformat(row["expires_at"])
                _require_aware(expires_at, "stored expires_at")
                if expires_at <= now:
                    expired.append(row["scenario_id"])
            for scenario_id in expired:
                connection.execute(
                    "DELETE FROM scenario_legs WHERE scenario_id = ?", (scenario_id,)
                )
                connection.execute(
                    "DELETE FROM scenarios WHERE scenario_id = ?", (scenario_id,)
                )
            connection.execute("COMMIT")
            return len(expired)
        except Exception:
            # Guard the ROLLBACK: when ``BEGIN IMMEDIATE`` itself failed (SQLITE_BUSY — the write
            # lock was held past ``timeout`` by another writer), NO transaction is active, and an
            # unconditional ROLLBACK raises "cannot rollback - no transaction is active", MASKING
            # the real "database is locked" cause. Only roll back a transaction that actually began.
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def reap_dead_scenarios(
        self,
        now: datetime,
        *,
        protected_scenario_ids: Optional[frozenset[str]] = None,
        grace_seconds: float = _DEAD_SCENARIO_REAP_GRACE_SECONDS,
        batch_size: int = 500,
        max_delete: Optional[int] = None,
    ) -> int:
        """Delete scenarios that can no longer produce a NEW entry and hold no live position.

        The Layer-0 sweep for the no-clock-expiry accumulation ``reap_expired`` cannot reach (see
        the module note): a state-based reaper, not a clock one. A scenario is KEPT — never reaped —
        when ANY of these hold, and reaped only when NONE do:

          (A) **Protected** — ``scenario_id in protected_scenario_ids``. A live shadow position's
              scenario supplies its SL/TP/invalidation/thesis to the 08 manage lane and the boot
              orphan-stop reconstruction (manage_execution.py:901,3128); deleting it strands that
              position on a mark-only bracket. Pass the SAME set the clock reaper protects
              (``effect_store.open_position_scenario_ids()``) so both lanes share one SSOT.
          (B) **Watchable** — a non-ADD leg is in ``_WATCHABLE_LEG_STATE_VALUES`` ({WAITING,
              APPROACHING, ARMED}); the watch lane can still arm a fresh entry from it. ADD rungs are
              excluded (they sit WAITING until the manage lane fires them and only matter under an
              open position, already covered by (A)).
          (C) **Order in flight** — a READY intent in the outbox references this ``scenario_id``. It
              can still FILL and open a position. The order lane marks an intent CONSUMED only AFTER
              the position row exists (entry_execution → record_execution → open_position_scenario_ids
              → mark_consumed), so at every instant of order processing EITHER a READY intent (C) OR
              an open position (A) covers the scenario — there is no strand window. Leg state alone is
              NOT a reliable resolution signal (the leg freezes at INTENT_EMITTED; its true fate lives
              in the intents/effect stores), which is exactly why this checks the intent, not the leg.
          (D) **Fresh** — the scenario's last activity (max of ``created_at`` and every leg's
              ``last_occurred_at``) is within ``grace_seconds``; the late-fill backstop above.

        The doomed set is computed on a READ connection (no write lock held during the O(table) scan
        — the very hold that starved ``write_candidate`` before the db-lock fix), then deleted in
        bounded batches under short ``BEGIN IMMEDIATE`` transactions, so the write-lock hold is
        proportional to what is deleted, never to the whole (initially unbounded) table.

        ``max_delete`` caps deletions PER CALL (the doomed set is still computed in full, but at most
        this many rows are removed). It bounds worst-case write-lock contention when a large backlog
        exists (e.g. the one-time 26k accumulation on first run): the reaper then drains the backlog
        over several maintenance ticks instead of one long lock-holding burst. It is NOT a silent
        truncation — the caller compares the returned count to the cap and logs a still-draining
        backlog. Steady-state reaps a handful of rows per cycle, well under any cap. ``None`` = no cap
        (the one-time prune script uses this, run with the bot stopped so contention is a non-issue).

        TOCTOU-safe by construction: a doomed scenario has no watchable leg (so the watch lane cannot
        advance/arm it), no READY intent (so no order can fill it into a position), and is past grace
        — it is inert between the lock-free read and the batched delete, so no re-check is needed. A
        scenario that opens a position mid-pass necessarily had a READY intent (C) and was therefore
        never doomed. Deletion — not a status flip — is what caps growth, mirroring ``reap_expired``.
        """
        _require_aware(now, "now")
        if batch_size < 1:
            raise ValueError("batch_size must be positive")
        if max_delete is not None and max_delete < 0:
            raise ValueError("max_delete must be non-negative or None")
        protected = protected_scenario_ids or frozenset()
        fresh_after = now - timedelta(seconds=grace_seconds)

        # ── compute the doomed set on a READ connection (no write lock) ──
        # Per-row isolation (mirrors the watch tick's per-leg fail-closed): a single malformed
        # candidate/runtime row, or a naive-tz timestamp, must NOT abort the whole pass and let the
        # table silently regrow. On any parse fault the affected scenario is KEPT (never reaped) —
        # fail-safe, exactly like the (A)–(D) keep conditions.
        read_conn = self._connect()
        try:
            ready_scenario_ids = {
                json.loads(row["intent_json"])["scenario_id"]
                for row in read_conn.execute(
                    "SELECT intent_json FROM intents WHERE state = ?", (INTENT_READY,)
                ).fetchall()
            }
            scenario_rows = read_conn.execute(
                "SELECT scenario_id, candidate_json, created_at FROM scenarios WHERE status = ?",
                (STATUS_ACTIVE,),
            ).fetchall()
            # leg_id → role and scenario birth, per active scenario (roles decide ADD exclusion).
            roles_by_scenario: dict[str, dict[str, str]] = {}
            activity_by_scenario: dict[str, datetime] = {}
            unreadable: set[str] = set()  # scenarios whose row/leg failed to parse → force KEEP
            for srow in scenario_rows:
                scenario_id = srow["scenario_id"]
                try:
                    payload = json.loads(srow["candidate_json"])
                    roles = {leg["leg_id"]: leg["role"] for leg in payload.get("legs", ())}
                    created = datetime.fromisoformat(srow["created_at"])
                    # Assert aware INSIDE the try: a naive-but-parseable timestamp would otherwise
                    # slip through here and raise at the ``<= fresh_after`` compare below (outside any
                    # guard), aborting the whole pass. Caught here → the scenario is kept (fail-safe).
                    _require_aware(created, "created_at")
                except (ValueError, TypeError, KeyError):
                    unreadable.add(scenario_id)  # corrupt/naive row — keep it (never reap)
                    continue
                roles_by_scenario[scenario_id] = roles
                activity_by_scenario[scenario_id] = created
            watchable_scenarios: set[str] = set()
            for lrow in read_conn.execute(
                "SELECT scenario_id, leg_id, runtime_json FROM scenario_legs"
            ).fetchall():
                scenario_id = lrow["scenario_id"]
                roles = roles_by_scenario.get(scenario_id)
                if roles is None:
                    continue  # leg of a non-active / already-gone / unreadable scenario — ignore
                try:
                    runtime = json.loads(lrow["runtime_json"])
                    occurred = datetime.fromisoformat(runtime["last_occurred_at"])
                    _require_aware(occurred, "last_occurred_at")  # naive → keep (see above)
                    state = runtime["state"]
                except (ValueError, TypeError, KeyError):
                    # A leg we cannot read might be the one keeping the scenario alive — force KEEP.
                    unreadable.add(scenario_id)
                    continue
                if occurred > activity_by_scenario[scenario_id]:
                    activity_by_scenario[scenario_id] = occurred
                if (
                    roles.get(lrow["leg_id"]) != _ADD_ROLE_VALUE
                    and state in _WATCHABLE_LEG_STATE_VALUES
                ):
                    watchable_scenarios.add(scenario_id)

            doomed = [
                scenario_id
                for scenario_id in roles_by_scenario
                if scenario_id not in protected
                and scenario_id not in watchable_scenarios
                and scenario_id not in ready_scenario_ids
                and scenario_id not in unreadable
                and activity_by_scenario[scenario_id] <= fresh_after
            ]
        finally:
            read_conn.close()

        # Cap deletions per call (a large backlog drains over several ticks, bounding lock
        # contention). ``roles_by_scenario`` iterates in the SELECT's rowid order (oldest-inserted
        # first), so the cap reaps the oldest dead rows first.
        if max_delete is not None and len(doomed) > max_delete:
            doomed = doomed[:max_delete]

        if not doomed:
            return 0

        # ── delete the doomed set in bounded batches (short write-lock holds) ──
        connection = self._connect()
        try:
            deleted = 0
            for start in range(0, len(doomed), batch_size):
                chunk = doomed[start : start + batch_size]
                placeholders = ",".join("?" * len(chunk))
                connection.execute("BEGIN IMMEDIATE")
                connection.execute(
                    f"DELETE FROM scenario_legs WHERE scenario_id IN ({placeholders})",
                    chunk,
                )
                removed = connection.execute(
                    f"DELETE FROM scenarios WHERE scenario_id IN ({placeholders})",
                    chunk,
                ).rowcount
                connection.execute("COMMIT")
                # Count rows ACTUALLY removed, not chunk length: the watch-lane clock reaper shares
                # this protect-set SSOT and may have deleted a genuinely-dead row first, so an
                # already-gone id must not inflate the count (which the caller compares to the cap).
                deleted += removed if removed >= 0 else 0
            return deleted
        except Exception:
            # Same ROLLBACK guard the other mutators use: a failed ``BEGIN IMMEDIATE`` (SQLITE_BUSY)
            # leaves no active transaction, so an unconditional ROLLBACK would mask the real cause.
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()


__all__ = [
    "INTENT_CONSUMED",
    "INTENT_READY",
    "SqliteScenarioStore",
    "StoredLeg",
    "StoredScenario",
    "deserialize_candidate",
    "deserialize_intent",
    "deserialize_runtime",
    "serialize_candidate",
    "serialize_intent",
    "serialize_runtime",
]
