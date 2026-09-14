"""Durable, append-only graduation-proposal plane (record-only) — the approval queue's read source.

대표님 요구: "큼직한 변경은 대시보드 관리 페이지에 띄워주고 거기서 승인 버튼 누르면 적용." This is the
FIRST half — the record-only producer. The calibration store's read-only proof runner
(:meth:`~auto_trade.research.learn.calibration.SqliteCalibrationStore.evaluate_graduation_candidates`) computes,
for every cell, the walk-forward monotonicity proof + statistical gates and predicts EXACTLY the
graduation transition the state machine WOULD commit. This store persists those predictions durably as
:class:`~auto_trade.research.learn.calibration.GraduationCandidate` rows so a dashboard approval queue can read
them. NOTHING here applies a transition — the calibration store is never written by this plane, so the
live entry/sizing edge stays byte-identical (still ungraduated → bootstrap).

RECORD-ONLY RED LINE (the safety invariant of this slice). This plane is WRITTEN ONLY by the record-only
proof lane and read by NOTHING on any decision path (an AST arch test forbids the decision plane — and
the applying path — from importing it). A proposal is a proposal, never an applied change: the actual
promotion (writing ``calibration_transitions``) is a SEPARATE, approval-gated follow-up slice.

Storage discipline mirrors the exit-review / decision-journal / event-ledger planes: WAL, ``BEGIN
IMMEDIATE`` writes, append-only rows keyed on the deterministic proof identity (cell + data/code/config
digests + proposed state), idempotent re-record, conflict-on-divergent-payload. A cell re-evaluated at
a later cut with the SAME observation set (same ``data_digest``) is an idempotent no-op — the store only
grows a new row when the cell's data (or the code/config) actually changed, so a fast lane cannot flood
it. ``as_of`` (the proof cut instant) and ``recorded_at`` are provenance, deliberately EXCLUDED from the
idempotency payload so the same proof re-run a tick later does not spuriously conflict.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Optional, Tuple

from auto_trade.research.learn.calibration import GraduationCandidate
from auto_trade.strategies.models import Side

logger = logging.getLogger(__name__)

# Subordinate-plane connect timeout (mirrors exit_review / decision_journal): the proposal write is
# never on a trading tick's critical path, so it fails soft in ~1s under any residual contention.
_CONNECT_TIMEOUT_SECONDS = 1.0


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


#: Proof CONTENT that is deliberately NOT part of the proposal's identity (astra A5 #8).
#: These describe the same proof more fully; they do not make it a different proof. Keying on them
#: meant a store written before they existed held the identical proof under a different hash, so
#: the next tick inserted a SECOND row for one cell — and the queue reader, which orders by
#: ``recorded_at``, then let that re-recorded old proposal hide a newer one.
_NON_IDENTITY_FIELDS = ("grain", "episode_count")


def _identity_payload(candidate: GraduationCandidate) -> dict:
    """The proof IDENTITY — cell, contract digests, gates, proposed state, evidence.

    Two proposals with the same identity ARE the same proposal, whatever else is recorded beside
    it. This is exactly the payload the pre-grain code hashed, which is what lets a store written
    by that code be recognised instead of duplicated.
    """
    payload = json.loads(_payload_json(candidate))
    for field in _NON_IDENTITY_FIELDS:
        payload.pop(field, None)
    return payload


def _identity_json(candidate: GraduationCandidate) -> str:
    return json.dumps(
        _identity_payload(candidate),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )


def _stored_identity_json(encoded: str) -> str:
    """The identity portion of an ALREADY-STORED payload, old or new shape."""
    payload = json.loads(encoded)
    for field in _NON_IDENTITY_FIELDS:
        payload.pop(field, None)
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    )


def _payload_json(candidate: GraduationCandidate) -> str:
    """Canonical JSON of everything the proposal STORES (identity + recorded proof content).

    ``as_of`` and ``recorded_at`` are provenance (WHEN the proof ran), NOT proof content, so they are
    excluded — the same deterministic proof (same cell + data/code/config + monotonicity + proposed
    state) re-run at a later cut is an idempotent no-op, not a false conflict.

    The IDENTITY (and therefore the key and the conflict comparison) is the subset this returns
    minus :data:`_NON_IDENTITY_FIELDS` — see :func:`_identity_json`.
    """
    payload = {
        "strategy_id": candidate.strategy_id,
        "regime": candidate.regime,
        "side": candidate.side.value,
        "style": candidate.style,
        "current_state": candidate.current_state,
        "proposed_state": candidate.proposed_state,
        "eligible": candidate.eligible,
        "monotonicity_verified": candidate.monotonicity_verified,
        "proof_cut_is_current": candidate.proof_cut_is_current,
        "n_eff": candidate.n_eff,
        "observation_count": candidate.observation_count,
        "raw_net_r": candidate.raw_net_r,
        "shrunk_net_r": candidate.shrunk_net_r,
        "shrunk_lcb": candidate.shrunk_lcb,
        "mean_cost_r": candidate.mean_cost_r,
        "band": candidate.band,
        "data_digest": candidate.data_digest,
        "code_digest": candidate.code_digest,
        "config_digest": candidate.config_digest,
        "proof_version": candidate.proof_version,
        "gate_failures": list(candidate.gate_failures),
        "evidence_digest": candidate.evidence_digest,
        # U2-1 #2: WHICH unit the statistics sample and how many episodes were folded — proof
        # content an approver must see (a ``position``/``mixed`` cell is not split-invariant).
        "grain": candidate.grain,
        "episode_count": candidate.episode_count,
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


class GraduationProposalConflict(RuntimeError):
    """A different proposal payload was presented under an existing proposal key (should never happen).

    The key is a hash of the payload, so a genuine hash collision is astronomically unlikely; this
    guard fails closed rather than silently overwrite an already-recorded, immutable proposal.
    """


class SqliteGraduationProposalStore:
    """Durable (WAL) append-only graduation proposals + the record-only batch recorder."""

    def __init__(
        self,
        path: str | Path,
        *,
        connect_timeout: float = _CONNECT_TIMEOUT_SECONDS,
    ) -> None:
        self._path = str(path)
        self._connect_timeout = float(connect_timeout)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self._path, timeout=self._connect_timeout, isolation_level=None
        )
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
                CREATE TABLE IF NOT EXISTS graduation_proposals (
                    proposal_key TEXT PRIMARY KEY,
                    strategy_id TEXT NOT NULL,
                    regime TEXT NOT NULL,
                    side TEXT NOT NULL,
                    style TEXT NOT NULL,
                    current_state TEXT NOT NULL,
                    proposed_state TEXT NOT NULL,
                    eligible INTEGER NOT NULL,
                    as_of TEXT NOT NULL,
                    recorded_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                """
            )

    # -- write (record-only) -------------------------------------------------

    def record(self, candidate: GraduationCandidate, *, now: datetime) -> bool:
        """Append one proposal (append-only, idempotent on the proof identity).

        Returns ``True`` when a NEW proposal row was written, ``False`` on an idempotent no-op (the
        SAME proof identity already stored). Raises :class:`GraduationProposalConflict` when a
        DIFFERENT payload is presented under an existing key (defensive — a hash collision).
        """
        _aware(candidate.as_of, "as_of")
        _aware(now, "recorded_at")
        encoded = _payload_json(candidate)
        identity = _identity_json(candidate)
        key = hashlib.sha256(identity.encode()).hexdigest()
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT payload_json FROM graduation_proposals WHERE proposal_key = ?",
                (key,),
            ).fetchone()
            if existing is not None:
                # Compare IDENTITIES, not raw payloads: a stored row may predate the recorded
                # proof-content fields, and gaining them is not a divergent proposal.
                if _stored_identity_json(existing["payload_json"]) != identity:
                    raise GraduationProposalConflict(
                        f"proposal key {key} already recorded with a different payload"
                    )
                connection.execute("COMMIT")
                return False
            connection.execute(
                """
                INSERT INTO graduation_proposals (
                    proposal_key, strategy_id, regime, side, style,
                    current_state, proposed_state, eligible, as_of, recorded_at, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    key,
                    candidate.strategy_id,
                    candidate.regime,
                    candidate.side.value,
                    candidate.style,
                    candidate.current_state,
                    candidate.proposed_state,
                    int(candidate.eligible),
                    _iso(candidate.as_of),
                    _iso(now),
                    encoded,
                ),
            )
            connection.execute("COMMIT")
            return True
        except Exception:
            connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def record_candidates(
        self, candidates: Iterable[GraduationCandidate], *, now: datetime
    ) -> int:
        """Record a batch of proposals fail-soft; return the number of NEW rows written.

        Each candidate is isolated: a bad row is logged and skipped, never aborting the batch (mirrors
        the exit-review batch reviewer). A genuine conflict is surfaced (defensive).
        """
        _aware(now, "now")
        written = 0
        for candidate in candidates:
            try:
                if self.record(candidate, now=now):
                    written += 1
            except GraduationProposalConflict:
                raise
            except Exception:  # noqa: BLE001 — one bad proposal must not abort the batch
                logger.debug(
                    "graduation-proposal skipped for %s/%s/%s/%s (fail-soft)",
                    candidate.strategy_id,
                    candidate.regime,
                    candidate.side,
                    candidate.style,
                    exc_info=True,
                )
        return written

    # -- read (dashboard approval queue) -------------------------------------

    def proposals(
        self,
        *,
        config_digest: str,
        code_digest: str,
        limit: Optional[int] = None,
    ) -> Tuple[GraduationCandidate, ...]:
        """Stored proposals judged under the CURRENT contract, most-recently-recorded first.

        This table is append-only and immutable, so it keeps proposals produced under dials that no
        longer exist — a cell judged eligible under an old sample floor stays on disk verbatim after
        the calibration contract is re-theorised. Returning those would put a candidate in front of
        대표님 for approval whose verdict the live math no longer supports, so both digests are
        REQUIRED arguments (no default that silently means "any"): callers pass
        ``SqliteCalibrationStore.config_digest`` / ``.code_digest``, and rows from any other contract
        are filtered out rather than silently re-labelled. Filtering happens before ``limit`` so a
        page is never padded with superseded rows.
        """
        if not config_digest.strip() or not code_digest.strip():
            raise ValueError("config_digest and code_digest must be non-empty")
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT payload_json, as_of FROM graduation_proposals "
                "ORDER BY recorded_at DESC, rowid DESC"
            ).fetchall()
        current = tuple(
            row
            for row in rows
            if _row_contract(row) == (config_digest, code_digest)
        )
        if limit is not None:
            current = current[: max(int(limit), 0)]
        return tuple(_candidate_from_row(row) for row in current)


def _row_contract(row: sqlite3.Row) -> tuple[str, str]:
    """The (config, code) digests the stored proposal was judged under."""
    payload = json.loads(row["payload_json"])
    return payload["config_digest"], payload["code_digest"]


def _candidate_from_row(row: sqlite3.Row) -> GraduationCandidate:
    payload = json.loads(row["payload_json"])
    return GraduationCandidate(
        strategy_id=payload["strategy_id"],
        regime=payload["regime"],
        side=Side(payload["side"]),
        style=payload["style"],
        as_of=datetime.fromisoformat(row["as_of"]),
        current_state=payload["current_state"],
        proposed_state=payload["proposed_state"],
        eligible=bool(payload["eligible"]),
        monotonicity_verified=bool(payload["monotonicity_verified"]),
        proof_cut_is_current=bool(payload["proof_cut_is_current"]),
        n_eff=float(payload["n_eff"]),
        observation_count=int(payload["observation_count"]),
        raw_net_r=float(payload["raw_net_r"]),
        shrunk_net_r=float(payload["shrunk_net_r"]),
        shrunk_lcb=float(payload["shrunk_lcb"]),
        mean_cost_r=float(payload["mean_cost_r"]),
        band=payload["band"],
        data_digest=payload["data_digest"],
        code_digest=payload["code_digest"],
        config_digest=payload["config_digest"],
        proof_version=payload["proof_version"],
        gate_failures=tuple(payload["gate_failures"]),
        evidence_digest=payload["evidence_digest"],
        # Proposals recorded before the grain label existed read back as the honest default.
        grain=str(payload.get("grain", "unrecorded")),
        episode_count=int(payload.get("episode_count", 0)),
    )


__all__ = [
    "GraduationProposalConflict",
    "SqliteGraduationProposalStore",
]
