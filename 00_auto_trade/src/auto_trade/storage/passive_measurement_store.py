"""Durable, replayable ``paper_queue_model`` observations, without trade effects.

Only pending heads advance. Every revision retains its raw inputs and frozen reducer
output; terminal snapshots are never recomputed. Knowledge is sealed in a separate
transaction after the source COMMIT, with the write fence taken before the clock.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import logging
import math
import sqlite3
from contextlib import closing
from dataclasses import dataclass, fields
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Callable

from auto_trade.execution.passive_measurement import (
    PASSIVE_MEASUREMENT_MODEL_VERSION,
    PassiveMeasurementExpectation,
    PassiveMeasurementSpec,
    PassiveMeasurementState,
    advance_passive_measurement,
    passive_measurement_sample,
    start_passive_measurement,
)
from auto_trade.execution.queue_model import PassiveTapeState
from auto_trade.execution.shadow import ShadowBook, ShadowLevel
from auto_trade.execution_costs import PassiveEntrySample
from auto_trade.storage.sqlite_conn import SqliteConnectionPool
from auto_trade.market_data.models import PublicAggregateTrade
from auto_trade.strategies.models import Side

logger = logging.getLogger(__name__)
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_TYPES = (
    PassiveMeasurementSpec, PassiveMeasurementState, PassiveTapeState,
    ShadowBook, ShadowLevel, PassiveEntrySample, PublicAggregateTrade, Side,
)
_TYPE_NAMES = {cls.__name__: cls for cls in _TYPES}


def _utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("measurement clocks must be timezone-aware datetimes")
    return value.astimezone(timezone.utc)


def _micros(value: datetime) -> int:
    delta = _utc(value) - _EPOCH
    return (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds


def _instant(value: int | None) -> datetime | None:
    if value is None:
        return None
    if type(value) is not int:
        raise ValueError("stored clock must be integer UTC microseconds")
    return _EPOCH + timedelta(microseconds=value)


def _encode(value):
    if isinstance(value, datetime):
        return {"datetime": _utc(value).isoformat(timespec="microseconds")}
    if type(value) in _TYPES:
        if isinstance(value, Enum):
            return {"type": type(value).__name__, "value": value.value}
        if type(value) in (PassiveMeasurementSpec, PassiveMeasurementState):
            return {"type": type(value).__name__, "payload": _canonical_payload(value.to_dict())}
        return {"type": type(value).__name__, "fields": {
            field.name: _encode(getattr(value, field.name)) for field in fields(value)
            if not (type(value) is PublicAggregateTrade and field.name == "normal_quantity"
                    and value.normal_quantity is None)
            and not (type(value) is PublicAggregateTrade and field.name == "reception_basis"
                     and value.reception_basis == "request_response")
        }}
    if isinstance(value, tuple):
        return {"tuple": [_encode(item) for item in value]}
    if value is None or type(value) in (str, bool, int):
        return value
    if type(value) is float and math.isfinite(value):
        return value
    raise ValueError(f"unsupported or non-finite measurement value: {type(value).__name__}")


def _decode(value):
    if isinstance(value, dict):
        if set(value) == {"datetime"}:
            return _utc(datetime.fromisoformat(value["datetime"]))
        if set(value) == {"tuple"} and isinstance(value["tuple"], list):
            return tuple(_decode(item) for item in value["tuple"])
        cls = _TYPE_NAMES.get(value.get("type"))
        if cls is not None:
            if cls in (PassiveMeasurementSpec, PassiveMeasurementState):
                if set(value) != {"type", "payload"}:
                    raise ValueError("invalid measurement codec schema")
                return cls.from_dict(_canonical_payload(value["payload"]))
            if issubclass(cls, Enum) and set(value) == {"type", "value"}:
                return cls(value["value"])
            if set(value) == {"type", "fields"} and isinstance(value["fields"], dict):
                expected = {field.name for field in fields(cls)}
                observed = set(value["fields"])
                if observed == expected or (
                    cls is PublicAggregateTrade
                    and expected - {"normal_quantity", "reception_basis"} <= observed <= expected
                ):
                    return cls(**{key: _decode(item) for key, item in value["fields"].items()})
        raise ValueError("invalid measurement serialization schema")
    if value is None or type(value) in (str, bool, int):
        return value
    if type(value) is float and math.isfinite(value):
        return value
    raise ValueError("invalid measurement JSON value")


def _canonical_payload(value, name=None):
    if isinstance(value, dict):
        return {key: _canonical_payload(item, key) for key, item in value.items()}
    if isinstance(value, list):
        return [_canonical_payload(item) for item in value]
    if value is not None and name in {"accepted_at", "deadline", "as_of", "coverage_as_of", "last_event_time"}:
        return _utc(datetime.fromisoformat(value)).isoformat(timespec="microseconds")
    if value is None or type(value) in (str, bool, int):
        return value
    if type(value) is float and math.isfinite(value):
        return value
    raise ValueError("invalid measurement codec value")


def _dumps(value) -> str:
    return json.dumps(_encode(value), allow_nan=False, sort_keys=True, separators=(",", ":"))


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate measurement JSON key")
        result[key] = value
    return result


def _loads(value: str):
    def bad_constant(value):
        raise ValueError(f"non-finite measurement JSON: {value}")

    return _decode(json.loads(value, object_pairs_hook=_unique_object, parse_constant=bad_constant))


def encode_measurement_spec(spec: PassiveMeasurementSpec) -> str:
    """Shared canonical evidence contract for approval enrollment and delivery."""
    if type(spec) is not PassiveMeasurementSpec:
        raise ValueError("spec must be PassiveMeasurementSpec")
    return _dumps(spec)


def decode_measurement_spec(value: str) -> PassiveMeasurementSpec:
    spec = _loads(value)
    if type(spec) is not PassiveMeasurementSpec:
        raise ValueError("stored measurement must be PassiveMeasurementSpec")
    return spec


@dataclass(frozen=True)
class StoredPassiveMeasurement:
    """Revision with the latched first book and the exact raw book input separately."""
    state: PassiveMeasurementState
    version: int
    status: str
    reason: str | None
    aggregates: tuple[PublicAggregateTrade, ...]
    completion_book: ShadowBook | None
    as_of: datetime
    available_at: datetime | None
    written_at: datetime | None
    visible_at: datetime | None
    sample: PassiveEntrySample | None
    code_digest: str
    evaluation_at: datetime | None
    input_completion_book: ShadowBook | None
    coverage_complete: bool


@dataclass(frozen=True)
class PassiveMeasurementCohort:
    """Mature candidates known at one cutoff, including missing cost evidence.

    ``samples`` retains measured evidence for audit. It is not an estimable
    cohort while ``unmeasured_observation_ids`` is nonempty.
    """

    samples: tuple[PassiveEntrySample, ...]
    unmeasured_observation_ids: tuple[str, ...]


class SqlitePassiveMeasurementStore:
    def __init__(
        self, path: str | Path, read_only: bool = False,
        knowledge_clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._path = Path(path).resolve()
        self._read_only = read_only
        self._knowledge_clock = knowledge_clock or (lambda: datetime.now(timezone.utc))
        # Identity of the reducer, its queue/book models, and cost-unit contract.
        # Retained per revision so replay can detect a changed implementation.
        code = hashlib.sha256()
        for cls in (PassiveMeasurementSpec, PassiveTapeState, ShadowBook, PassiveEntrySample):
            source_path = inspect.getsourcefile(cls)
            code.update(cls.__module__.encode("utf-8"))
            code.update(Path(source_path).read_bytes())
        self._code_digest = code.hexdigest()
        self._pool = SqliteConnectionPool(
            self._path.as_uri() + "?mode=ro" if read_only else str(self._path),
            timeout=5.0, uri=read_only, name="passive_measurements",
        )
        if not read_only:
            try:
                self._initialize()
                with closing(self._connect()) as connection:
                    self._seal_visibility(connection)
            except BaseException:
                self.close()
                raise

    def _connect(self) -> sqlite3.Connection:
        return self._pool.connect()

    def close(self) -> None:
        self._pool.close()

    def _writable(self) -> None:
        if self._read_only:
            raise PermissionError("passive measurement store is read-only")

    def _initialize(self) -> None:
        with closing(self._connect()) as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS passive_measurements_v1 (
                    observation_id TEXT PRIMARY KEY,
                    spec_json TEXT NOT NULL,
                    context_key TEXT NOT NULL,
                    model_version TEXT NOT NULL,
                    version INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS passive_measurement_revisions_v1 (
                    observation_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    reason TEXT,
                    state_json TEXT NOT NULL,
                    aggregates_json TEXT NOT NULL,
                    completion_book_json TEXT NOT NULL,
                    first_completion_book_json TEXT NOT NULL,
                    coverage_complete INTEGER NOT NULL,
                    sample_json TEXT,
                    code_digest TEXT NOT NULL,
                    as_of INTEGER NOT NULL,
                    coverage_at INTEGER,
                    evaluation_at INTEGER,
                    available_at INTEGER,
                    written_at INTEGER,
                    visible_at INTEGER,
                    PRIMARY KEY (observation_id, version)
                );
                CREATE INDEX IF NOT EXISTS idx_passive_measurement_context
                    ON passive_measurements_v1 (context_key, observation_id);
            """)
            # Old rows with unknown source/knowledge clocks remain unknown. Only
            # the post-COMMIT seal can be recovered, never source availability.
            columns = {row["name"] for row in connection.execute(
                "PRAGMA table_info(passive_measurement_revisions_v1)"
            )}
            for name in ("coverage_at", "evaluation_at", "available_at", "written_at", "visible_at"):
                if name not in columns:
                    connection.execute(
                        f"ALTER TABLE passive_measurement_revisions_v1 ADD COLUMN {name} INTEGER"
                    )
            connection.execute("""
                CREATE INDEX IF NOT EXISTS idx_passive_measurement_unsealed
                    ON passive_measurement_revisions_v1 (visible_at) WHERE visible_at IS NULL
            """)
            connection.commit()

    def _seal_visibility(self, connection: sqlite3.Connection) -> None:
        if self._read_only:
            return
        if connection.in_transaction:
            raise RuntimeError("visibility sealing requires a committed source transaction")
        # Never take the clock before acquiring this lock: another writer may
        # still be holding an uncommitted source row that our UPDATE will see.
        connection.execute("BEGIN IMMEDIATE")
        try:
            visible_at = _micros(self._knowledge_clock())
            connection.execute("""
                UPDATE passive_measurement_revisions_v1
                SET visible_at = MAX(?, available_at, written_at, as_of)
                WHERE visible_at IS NULL AND typeof(available_at)='integer'
                    AND typeof(written_at)='integer' AND typeof(as_of)='integer'
            """, (visible_at,))
            connection.commit()
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise

    def _seal_after_commit(self, connection: sqlite3.Connection) -> None:
        try:
            self._seal_visibility(connection)
        except Exception:
            # Source/evidence already committed. Report the seal failure without
            # pretending the write failed; unsealed samples remain inaccessible.
            logger.warning("passive measurement committed but visibility remains unsealed", exc_info=True)

    @staticmethod
    def _stored(row: sqlite3.Row) -> StoredPassiveMeasurement:
        def clock(name):
            return _instant(row[name]) if name in row.keys() else None

        state = _loads(row["state_json"])
        aggregates = _loads(row["aggregates_json"])
        book = _loads(row["completion_book_json"])
        first_book = _loads(row["first_completion_book_json"])
        sample = _loads(row["sample_json"]) if row["sample_json"] is not None else None
        if type(state) is not PassiveMeasurementState or type(aggregates) is not tuple:
            raise ValueError("invalid stored measurement state/evidence")
        if any(type(item) is not PublicAggregateTrade for item in aggregates):
            raise ValueError("invalid stored measurement aggregate")
        if book is not None and type(book) is not ShadowBook:
            raise ValueError("invalid stored completion book")
        if first_book is not None and type(first_book) is not ShadowBook:
            raise ValueError("invalid stored first completion book")
        if row["coverage_complete"] not in (0, 1):
            raise ValueError("invalid stored coverage completion flag")
        if sample is not None and type(sample) is not PassiveEntrySample:
            raise ValueError("invalid stored measurement sample")
        return StoredPassiveMeasurement(
            state=state, version=row["version"], status=row["status"], reason=row["reason"],
            aggregates=aggregates, completion_book=first_book, as_of=clock("as_of"),
            available_at=clock("available_at"), written_at=clock("written_at"),
            visible_at=clock("visible_at"), sample=sample,
            code_digest=row["code_digest"],
            evaluation_at=clock("evaluation_at"),
            input_completion_book=book, coverage_complete=bool(row["coverage_complete"]),
        )

    @staticmethod
    def _head(connection: sqlite3.Connection, observation_id: str):
        return connection.execute("""
            SELECT r.* FROM passive_measurements_v1 m
            JOIN passive_measurement_revisions_v1 r
                ON r.observation_id=m.observation_id AND r.version=m.version
            WHERE m.observation_id=?
        """, (observation_id,)).fetchone()

    def read(self, observation_id: str) -> StoredPassiveMeasurement | None:
        with closing(self._connect()) as connection:
            row = self._head(connection, observation_id)
            return None if row is None else self._stored(row)

    def pending(self) -> tuple[StoredPassiveMeasurement, ...]:
        with closing(self._connect()) as connection:
            return tuple(self._stored(row) for row in connection.execute("""
                SELECT r.* FROM passive_measurements_v1 m
                JOIN passive_measurement_revisions_v1 r
                    ON r.observation_id=m.observation_id AND r.version=m.version
                WHERE r.status='pending' ORDER BY m.observation_id
            """))

    def revisions(self, observation_id: str) -> tuple[StoredPassiveMeasurement, ...]:
        """Frozen inputs/outputs in CAS order, including the original spec/book."""
        with closing(self._connect()) as connection:
            return tuple(self._stored(row) for row in connection.execute("""
                SELECT * FROM passive_measurement_revisions_v1
                WHERE observation_id=? ORDER BY version
            """, (observation_id,)))

    @staticmethod
    def _status(state: PassiveMeasurementState) -> tuple[str, str | None]:
        if not state.closed:
            return "pending", state.unevaluable_reason
        if state.unevaluable_reason is not None:
            return "unmeasured", state.unevaluable_reason
        return "completed", state.closed_reason

    def open(self, spec: PassiveMeasurementSpec, available_at: datetime) -> bool:
        self._writable()
        if type(spec) is not PassiveMeasurementSpec:
            raise ValueError("spec must be PassiveMeasurementSpec")
        available_at = _utc(available_at)
        if available_at < spec.accepted_at:
            raise ValueError("available_at cannot precede accepted_at")
        spec_json = encode_measurement_spec(spec)
        spec = decode_measurement_spec(spec_json)
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                existing = connection.execute(
                    "SELECT spec_json FROM passive_measurements_v1 WHERE observation_id=?",
                    (spec.observation_id,),
                ).fetchone()
                if existing is not None:
                    if existing["spec_json"] != spec_json:
                        raise ValueError("observation_id already binds a different immutable spec")
                    connection.rollback()
                    return False
                state = start_passive_measurement(spec)
                status, reason = self._status(state)
                connection.execute("""
                    INSERT INTO passive_measurements_v1
                        (observation_id, spec_json, context_key, model_version, version)
                    VALUES (?, ?, ?, ?, 0)
                """, (spec.observation_id, spec_json, spec.context_key, spec.model_version))
                self._append_revision(
                    connection, observation_id=spec.observation_id, version=0,
                    state=state, status=status, reason=reason, aggregates=(), completion_book=None,
                    sample=None, as_of=spec.accepted_at, available_at=available_at,
                    coverage_at=state.coverage_as_of,
                    evaluation_at=spec.accepted_at if state.closed else None,
                    first_completion_book=None, coverage_complete=False,
                )
                connection.commit()
            except BaseException:
                if connection.in_transaction:
                    connection.rollback()
                raise
            self._seal_after_commit(connection)
            return True

    def advance(
        self, observation_id: str, expected_version: int,
        aggregates: tuple[PublicAggregateTrade, ...], as_of: datetime,
        completion_book: ShadowBook | None = None, *, available_at: datetime,
        evaluation_at: datetime | None = None,
        coverage_complete: bool = True,
    ) -> bool:
        """CAS a pending revision using the pure reducer, committing raw inputs too.

        ``as_of`` is tape coverage; ``evaluation_at`` is the independent evaluation
        clock (defaults to receipt availability). A first postdeadline book can be
        staged ahead of tape coverage and is used once the fixed horizon is
        completely covered. A later book receipt never inflates tape coverage.
        ``available_at`` attests receipt of this whole batch/coverage assertion,
        including books that have only a source timestamp. An aggregate's explicit
        availability, when supplied, is checked as well. Invalid inputs roll back;
        the caller can freeze their gap/error with mark_unmeasured/fail.
        """
        self._writable()
        self._expected_version(expected_version)
        if type(coverage_complete) is not bool:
            raise ValueError("coverage_complete must be bool")
        as_of, available_at = _utc(as_of), _utc(available_at)
        evaluation_at = _utc(evaluation_at) if evaluation_at is not None else available_at
        if not as_of <= evaluation_at <= available_at:
            raise ValueError("clocks must satisfy as_of <= evaluation_at <= available_at")
        aggregates = tuple(aggregates)
        if any(type(item) is not PublicAggregateTrade for item in aggregates):
            raise ValueError("aggregates must contain PublicAggregateTrade values")
        for item in aggregates:
            if item.available_at is not None and not item.event_time <= item.available_at <= available_at:
                raise ValueError("aggregate availability must follow its event and precede batch availability")
        # Validate/freeze raw inputs before reducer evaluation; never discard a
        # non-serializable input just because the reducer did not consume it.
        aggregates = _loads(_dumps(aggregates))
        completion_book = _loads(_dumps(completion_book))
        if completion_book is not None and type(completion_book) is not ShadowBook:
            raise ValueError("completion_book must be ShadowBook")
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = self._head(connection, observation_id)
                if row is None or row["version"] != expected_version or row["status"] != "pending":
                    connection.rollback()
                    return False
                previous = self._stored(row)
                if completion_book is not None and not previous.state.spec.deadline <= completion_book.as_of <= evaluation_at:
                    raise ValueError("completion book must be postdeadline and known at evaluation_at")
                # The first receipt owns residual evaluation, including a thin book.
                # Keep it even if public-tape pagination has not caught up yet.
                first_book = previous.completion_book
                if first_book is not None and completion_book is not None and first_book != completion_book:
                    raise ValueError("first completion book is immutable")
                if first_book is None:
                    first_book = completion_book
                ready_book = (
                    first_book if first_book is not None and coverage_complete
                    and as_of >= previous.state.spec.deadline else None
                )
                state = advance_passive_measurement(
                    previous.state, aggregates, as_of, ready_book,
                    coverage_complete=coverage_complete, evaluation_as_of=evaluation_at,
                )
                status, reason = self._status(state)
                sample = passive_measurement_sample(state)
                if status == "completed" and sample is None:
                    raise ValueError("completed measurement did not produce an evaluable sample")
                source_available = (
                    None if previous.available_at is None
                    else max(available_at, previous.available_at)
                )
                self._append_revision(
                    connection, observation_id=observation_id, version=expected_version + 1,
                    state=state, status=status, reason=reason, aggregates=aggregates,
                    completion_book=completion_book, sample=sample, as_of=as_of,
                    available_at=source_available, coverage_at=state.coverage_as_of,
                    evaluation_at=evaluation_at,
                    first_completion_book=first_book, coverage_complete=coverage_complete,
                )
                connection.execute(
                    "UPDATE passive_measurements_v1 SET version=? WHERE observation_id=? AND version=?",
                    (expected_version + 1, observation_id, expected_version),
                )
                connection.commit()
            except BaseException:
                if connection.in_transaction:
                    connection.rollback()
                raise
            self._seal_after_commit(connection)
            return True

    def samples(self, context_key: str, as_of: datetime) -> tuple[PassiveEntrySample, ...]:
        """Return an entire estimable cohort, never its favorable measured subset."""
        cohort = self.sample_cohort(context_key, as_of)
        return () if cohort.unmeasured_observation_ids else cohort.samples

    def sample_cohort(
        self, context_key: str, as_of: datetime, *,
        expectations: tuple[PassiveMeasurementExpectation, ...] = (),
    ) -> PassiveMeasurementCohort:
        """Mature MODEL evidence and explicit missing members at a knowledge cutoff.

        A context key must encode the caller's conditioning/configuration contract.
        All known candidates whose original deadline has elapsed belong, including
        pending backlog, thin books and failed tape. Selecting only completed rows
        would favor fillable/easy observations. Later revisions cannot erase an
        earlier candidate from a historical query. Unknown birth clocks stay unknown.
        """
        if not isinstance(context_key, str) or not context_key.strip():
            raise ValueError("context_key must be a non-empty string")
        cutoff = _micros(as_of)
        with closing(self._connect()) as connection:
            if not self._read_only:
                self._seal_visibility(connection)
            columns = {row["name"] for row in connection.execute(
                "PRAGMA table_info(passive_measurement_revisions_v1)"
            )}
            if not {"coverage_at", "evaluation_at", "available_at", "written_at", "visible_at"} <= columns:
                if expectations:
                    raise ValueError("measurement revision visibility is unavailable")
                return PassiveMeasurementCohort((), ())
            rows = connection.execute("""
                WITH visible AS (
                    SELECT r.* FROM passive_measurements_v1 m
                    JOIN passive_measurement_revisions_v1 r
                        ON r.observation_id=m.observation_id AND r.version<=m.version
                    WHERE m.context_key=? AND m.model_version=?
                    AND NOT EXISTS (
                        SELECT 1 FROM passive_measurement_revisions_v1 p
                        WHERE p.observation_id=r.observation_id AND p.version<=r.version
                            AND (typeof(p.available_at)!='integer' OR p.available_at>?
                                OR typeof(p.written_at)!='integer' OR p.written_at>?
                                OR typeof(p.visible_at)!='integer' OR p.visible_at>?
                                OR typeof(p.as_of)!='integer' OR p.as_of>?)
                    )
                )
                SELECT r.* FROM visible r
                WHERE NOT EXISTS (
                    SELECT 1 FROM visible newer
                    WHERE newer.observation_id=r.observation_id AND newer.version>r.version
                )
                ORDER BY r.observation_id
            """, (context_key, PASSIVE_MEASUREMENT_MODEL_VERSION,
                  cutoff, cutoff, cutoff, cutoff)).fetchall()
            result = []
            unmeasured = set()
            visible_specs = {
                row["observation_id"]: _loads(row["state_json"]).spec for row in rows
            }
            for expected in expectations:
                if type(expected) is not PassiveMeasurementExpectation:
                    raise ValueError("invalid measurement expectation")
                original = expected.spec
                if original is not None:
                    if original.context_key != context_key or original.observation_id != expected.observation_id:
                        raise ValueError("measurement expectation identity mismatch")
                    if original.deadline > as_of:
                        continue
                actual = visible_specs.get(expected.observation_id)
                approved = (expected.symbol, expected.side, expected.requested_quantity)
                if (
                    actual is None or (original is not None and actual != original)
                    or (any(value is not None for value in approved)
                        and (actual.symbol, actual.side, actual.requested_quantity) != approved)
                ):
                    unmeasured.add(expected.observation_id)
            for row in rows:
                state = _loads(row["state_json"])
                spec = state.spec
                if spec.context_key != context_key or spec.model_version != PASSIVE_MEASUREMENT_MODEL_VERSION:
                    continue
                if _micros(spec.deadline) > cutoff:
                    continue
                valid = (
                    row["status"] == "completed" and row["sample_json"] is not None
                    and type(row["coverage_complete"]) is int and row["coverage_complete"] == 1
                    and type(row["coverage_at"]) is int and row["coverage_at"] <= cutoff
                    and type(row["evaluation_at"]) is int and row["evaluation_at"] <= cutoff
                    and state.closed and state.closed_reason == "horizon_complete"
                    and state.unevaluable_reason is None
                )
                boundaries = [spec.accepted_at, state.coverage_as_of]
                if state.completion_book is not None:
                    boundaries.append(state.completion_book.as_of)
                valid = valid and all(_micros(boundary) <= cutoff for boundary in boundaries)
                if not valid:
                    unmeasured.add(spec.observation_id)
                    continue
                sample = self._stored(row).sample
                if (
                    (sample.filled_quantity > 0 and sample.adverse_selection_bps is None)
                    or (sample.filled_quantity < sample.requested_quantity
                        and sample.realized_wait_loss_bps is None)
                ):
                    unmeasured.add(spec.observation_id)
                    continue
                result.append(sample)
            return PassiveMeasurementCohort(tuple(result), tuple(sorted(unmeasured)))

    def _append_revision(
        self, connection: sqlite3.Connection, *, observation_id: str, version: int,
        state: PassiveMeasurementState, status: str, reason: str | None,
        aggregates: tuple[PublicAggregateTrade, ...], completion_book: ShadowBook | None,
        sample: PassiveEntrySample | None, as_of: datetime, available_at: datetime | None,
        coverage_at: datetime | None, evaluation_at: datetime | None,
        first_completion_book: ShadowBook | None, coverage_complete: bool,
    ) -> None:
        # Source and derived output are inserted together, in the caller's CAS
        # transaction. Dataclass serialization rejects NaN and unknown fields.
        connection.execute("""
            INSERT INTO passive_measurement_revisions_v1 (
                observation_id, version, status, reason, state_json, aggregates_json,
                completion_book_json, first_completion_book_json, coverage_complete,
                sample_json, code_digest, as_of, coverage_at, evaluation_at,
                available_at, written_at, visible_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
        """, (
            observation_id, version, status, reason, _dumps(state), _dumps(aggregates),
            _dumps(completion_book), _dumps(first_completion_book), int(coverage_complete),
            None if sample is None else _dumps(sample),
            self._code_digest,
            _micros(as_of), None if coverage_at is None else _micros(coverage_at),
            None if evaluation_at is None else _micros(evaluation_at),
            None if available_at is None else _micros(available_at),
            _micros(self._knowledge_clock()),
        ))

    @staticmethod
    def _expected_version(expected_version: int) -> None:
        if type(expected_version) is not int or expected_version < 0:
            raise ValueError("expected_version must be a non-negative integer")

    def mark_unmeasured(
        self, observation_id: str, expected_version: int, reason: str, *, available_at: datetime,
    ) -> bool:
        """Freeze incomplete/gapped evidence without inventing fills or a sample."""
        return self._freeze(observation_id, expected_version, reason, available_at, "unmeasured")

    def fail(
        self, observation_id: str, expected_version: int, reason: str, *, available_at: datetime,
    ) -> bool:
        """Freeze an observation error; terminal snapshots cannot be changed."""
        return self._freeze(observation_id, expected_version, reason, available_at, "failed")

    def _freeze(
        self, observation_id: str, expected_version: int, reason: str,
        available_at: datetime, status: str,
    ) -> bool:
        self._writable()
        self._expected_version(expected_version)
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("terminal measurement reason must be explicit and non-empty")
        available_at = _utc(available_at)
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = self._head(connection, observation_id)
                if row is None or row["version"] != expected_version or row["status"] != "pending":
                    connection.rollback()
                    return False
                previous = self._stored(row)
                if available_at < previous.as_of:
                    raise ValueError("available_at cannot precede measurement coverage")
                if previous.available_at is None:
                    source_available = None
                else:
                    source_available = max(available_at, previous.available_at)
                self._append_revision(
                    connection, observation_id=observation_id, version=expected_version + 1,
                    state=previous.state, status=status, reason=reason, aggregates=(),
                    completion_book=None, sample=None, as_of=previous.as_of,
                    available_at=source_available, coverage_at=None, evaluation_at=None,
                    first_completion_book=previous.completion_book,
                    coverage_complete=previous.coverage_complete,
                )
                connection.execute(
                    "UPDATE passive_measurements_v1 SET version=? WHERE observation_id=? AND version=?",
                    (expected_version + 1, observation_id, expected_version),
                )
                connection.commit()
            except BaseException:
                if connection.in_transaction:
                    connection.rollback()
                raise
            self._seal_after_commit(connection)
            return True
