"""Durable ScenarioStore — scenario persistence + leg-runtime CAS + TTL reaper.

Mirrors the ``effect_store`` durability discipline (``BEGIN IMMEDIATE`` write
transactions, ``rowcount == 1`` compare-and-swap, a TTL reaper) for the
scenario/watch mutation lane (I-3). Two tables:

  * ``scenarios``      — one row per materialized :class:`ScenarioCandidate`
    (frozen contract serialized verbatim + created_at/expires_at/status).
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

import json
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional, Tuple

from auto_trade.entry.lifecycle import LegRuntime, LegState
from auto_trade.scenario.models import (
    AllocationPlan,
    InvalidationSpec,
    LegRole,
    LegSpec,
    PayoffPlan,
    PriceBand,
    ScenarioCandidate,
    TargetSpec,
    ThesisPlan,
    TriggerSpec,
)
from auto_trade.strategy.models import Side


STATUS_ACTIVE = "active"


# ── frozen-contract codec (JSON, deterministic ordering for byte-stable round-trip) ──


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


def _payoff_payload(payoff: PayoffPlan) -> dict:
    return {
        "targets": [_target_payload(target) for target in payoff.targets],
        "runner_policy": payoff.runner_policy,
        "max_holding_seconds": payoff.max_holding_seconds,
    }


def _payoff_from(payload: dict) -> PayoffPlan:
    return PayoffPlan(
        targets=tuple(_target_from(item) for item in payload["targets"]),
        runner_policy=payload["runner_policy"],
        max_holding_seconds=payload["max_holding_seconds"],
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
        "expires_at": candidate.expires_at.isoformat(),
        "legs": [_leg_payload(leg) for leg in candidate.legs],
        "invalidation": _invalidation_payload(candidate.invalidation),
        "payoff": _payoff_payload(candidate.payoff),
        "allocation": _allocation_payload(candidate.allocation),
        "thesis_plan": _thesis_payload(candidate.thesis_plan),
    }


def serialize_candidate(candidate: ScenarioCandidate) -> str:
    """Serialize a candidate to a deterministic JSON string (byte-stable round-trip)."""
    return json.dumps(
        _candidate_payload(candidate), sort_keys=True, separators=(",", ":")
    )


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
        expires_at=datetime.fromisoformat(payload["expires_at"]),
        legs=tuple(_leg_from(item) for item in payload["legs"]),
        invalidation=_invalidation_from(payload["invalidation"]),
        payoff=_payoff_from(payload["payoff"]),
        allocation=_allocation_from(payload["allocation"]),
        thesis_plan=_thesis_from(payload["thesis_plan"]),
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
                """
            )

    def write_candidate(
        self, candidate: ScenarioCandidate, *, status: str = STATUS_ACTIVE
    ) -> bool:
        """Persist a candidate + its legs (each seeded WAITING/revision 0).

        Replay-safety here is INTRA-FRAME ONLY: a scenario_id that already exists is left
        untouched (UNIQUE conflict ignored), so re-processing the *same frame* never resets
        an advanced leg back to WAITING. It is NOT cross-tick dedup — scenario_id embeds
        frame_id, so a persistent setup materializes a fresh scenario_id every scan tick and
        accumulates a distinct row (bounded only by the TTL reaper). Frame-independent setup
        dedup is an I-3c decision (the 06 symbol/cluster cap is the last line of defence),
        not this store's concern. Returns True only when a new scenario was inserted.
        """
        connection = self._connect()
        try:
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("BEGIN IMMEDIATE")
            inserted = connection.execute(
                """
                INSERT OR IGNORE INTO scenarios (
                    scenario_id, candidate_json, created_at, expires_at, status
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    candidate.scenario_id,
                    serialize_candidate(candidate),
                    candidate.created_at.isoformat(),
                    candidate.expires_at.isoformat(),
                    status,
                ),
            ).rowcount
            if inserted == 1:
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
            return inserted == 1
        except Exception:
            connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def active_scenarios(self, now: datetime) -> Tuple[StoredScenario, ...]:
        """Return active scenarios whose ``expires_at`` is still after ``now``."""
        _require_aware(now, "now")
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
                if expires_at <= now:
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
    ) -> bool:
        """Compare-and-swap the leg runtime forward by exactly one revision.

        ``runtime`` is the post-``reduce_leg`` state; the write only lands when the
        stored ``revision`` still equals ``expected_revision`` (the pre-event value).
        A concurrent frame that already advanced the row loses the CAS (rowcount 0 →
        returns False), and re-reads next tick — at-least-once safe, no divergent
        second payload. Enforces the +1 monotonic contract (reduce_leg advances by one).
        """
        if runtime.revision != expected_revision + 1:
            raise ValueError(
                "leg CAS requires a single monotonic revision advance (+1)"
            )
        if runtime.scenario_id != scenario_id or runtime.leg_id != leg_id:
            raise ValueError("runtime identity does not match target leg")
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
            connection.execute("COMMIT")
            return updated == 1
        except Exception:
            connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def reap_expired(self, now: datetime) -> int:
        """Delete scenarios (and their legs) whose TTL has lapsed.

        Row deletion — not a status flip — is what caps the ``seen_event_ids`` growth
        carried inside each leg runtime.
        """
        _require_aware(now, "now")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                "SELECT scenario_id, expires_at FROM scenarios"
            ).fetchall()
            expired = []
            for row in rows:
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
            connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()


__all__ = [
    "SqliteScenarioStore",
    "StoredLeg",
    "StoredScenario",
    "deserialize_candidate",
    "deserialize_runtime",
    "serialize_candidate",
    "serialize_runtime",
]
