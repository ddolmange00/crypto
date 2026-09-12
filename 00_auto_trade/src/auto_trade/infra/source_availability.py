"""Durable source revisions, delivery receipts and post-commit visibility.

This observation store has no runtime, network or trading capability. Readers
never initialize a database or seal interrupted writes. Revision ordering is
restricted to the vendor evidence visible at the requested decision cutoff.
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

from auto_trade.observe.models import (
    SourceAvailability,
    SourceMetricIdentity,
    eligible_for_decision,
)


@dataclass(frozen=True)
class SourceMetricRead:
    availability: Optional[SourceAvailability]
    value: Any
    status: str
    reason: str
    recorded_value: Any = None  # historical display only; admission still uses value


def _utc(value: datetime) -> str:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("source clock must be a timezone-aware datetime")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _json(value: Any) -> str:
    # json.dumps accepts integer keys and tuples, which can silently change a
    # caller's definition. Only actual JSON values belong in the digest contract.
    def validate(item: Any) -> None:
        if item is None or type(item) in (str, bool, int):
            return
        if type(item) is float and math.isfinite(item):
            return
        if type(item) is list:
            for child in item:
                validate(child)
            return
        if type(item) is dict and all(type(key) is str for key in item):
            for child in item.values():
                validate(child)
            return
        raise ValueError("source value/domain must be finite JSON with string keys")

    validate(value)
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _metadata(availability: SourceAvailability) -> dict:
    result = asdict(availability)
    for name, value in result.items():
        if isinstance(value, datetime):
            result[name] = _utc(value)
    return result


def _revision_signature(metadata: dict, value: Any, coverage_domain: Any) -> str:
    # Delivery provenance and the revision's first knowledge/expiry are not new
    # market information. Ordering proof, population, time windows and coverage ARE.
    semantic = {key: item for key, item in metadata.items() if key not in {
        "received_at", "available_at", "receipt_id", "expires_at", "raw_digest", "revision_id",
    }}
    return _json({"metadata": semantic, "value": value, "coverage_domain": coverage_domain})


def source_revision_id(availability: SourceAvailability, *, value: Any, coverage_domain: Any) -> str:
    """Content identity of a point's meaning, never vendor revision ordering.

    The revision_id placeholder on availability is deliberately ignored. All
    delivered raw hashes remain bound to their own immutable receipt metadata.
    """
    return hashlib.sha256(_revision_signature(_metadata(availability), value, coverage_domain).encode()).hexdigest()


_TIME_FIELDS = (
    "measurement_start", "measurement_end", "model_issued_at",
    "forecast_target_start", "forecast_target_end", "computed_at", "published_at",
    "received_at", "available_at", "expires_at",
)


def _availability(serialized: str, available_at: str) -> SourceAvailability:
    values = json.loads(serialized)
    values["identity"] = SourceMetricIdentity(**values["identity"])
    values["available_at"] = available_at
    for name in _TIME_FIELDS:
        if values[name] is not None:
            values[name] = datetime.fromisoformat(values[name])
    return SourceAvailability(**values)


@contextmanager
def read_only_source_connection(path: str | Path) -> Iterator[sqlite3.Connection]:
    """One read-only snapshot, also usable by history/catalog projections.

    A missing path raises instead of creating an empty database. Exit closes the
    connection; SQL mutation remains prohibited even inside a caller transaction.
    """
    connection = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=2.0)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        yield connection
    finally:
        connection.close()


class SourceAvailabilityStore:
    def __init__(
        self, path: str | Path, *, clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
        read_only: bool = False,
    ) -> None:
        self.path = Path(path)
        self._clock = clock
        self._read_only = read_only
        if read_only:
            return  # construction itself never creates a missing directory/database
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._writer() as connection:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS source_series (
                    series_digest TEXT PRIMARY KEY, identity_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS source_raw (
                    raw_digest TEXT PRIMARY KEY, raw_payload BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS source_revisions (
                    series_digest TEXT NOT NULL, observation_key TEXT NOT NULL,
                    revision_id TEXT NOT NULL, metadata_json TEXT NOT NULL,
                    revision_signature TEXT NOT NULL, raw_digest TEXT NOT NULL,
                    value_json TEXT NOT NULL, coverage_domain_json TEXT NOT NULL,
                    PRIMARY KEY (series_digest, observation_key, revision_id),
                    FOREIGN KEY (series_digest) REFERENCES source_series(series_digest),
                    FOREIGN KEY (raw_digest) REFERENCES source_raw(raw_digest)
                );
                CREATE TABLE IF NOT EXISTS source_receipts (
                    receipt_id TEXT PRIMARY KEY, series_digest TEXT NOT NULL,
                    observation_key TEXT NOT NULL, revision_id TEXT NOT NULL,
                    receipt_json TEXT NOT NULL,
                    FOREIGN KEY (series_digest, observation_key, revision_id)
                    REFERENCES source_revisions(series_digest, observation_key, revision_id)
                );
                CREATE TABLE IF NOT EXISTS source_visibility (
                    series_digest TEXT NOT NULL, observation_key TEXT NOT NULL,
                    revision_id TEXT NOT NULL, available_at TEXT NOT NULL,
                    PRIMARY KEY (series_digest, observation_key, revision_id),
                    FOREIGN KEY (series_digest, observation_key, revision_id)
                    REFERENCES source_revisions(series_digest, observation_key, revision_id)
                );
                CREATE TABLE IF NOT EXISTS source_receipt_visibility (
                    receipt_id TEXT PRIMARY KEY, not_before TEXT NOT NULL, available_at TEXT,
                    FOREIGN KEY (receipt_id) REFERENCES source_receipts(receipt_id)
                );
            """)
            # Additive projections; old evidence and visibility are never rewritten.
            # A read-only constructor performs neither migration nor backfill.
            connection.execute("BEGIN IMMEDIATE")
            columns = {row[1] for row in connection.execute("PRAGMA table_info(source_revisions)")}
            needs_projection = not {"observation_time", "semantic_digest"} <= columns
            for name in ("observation_time", "semantic_digest"):
                if name not in columns:
                    connection.execute(f"ALTER TABLE source_revisions ADD COLUMN {name} TEXT")
            connection.create_function("source_semantic_digest", 3, lambda m, v, d: hashlib.sha256(
                _revision_signature(json.loads(m), json.loads(v), json.loads(d)).encode()).hexdigest())
            if needs_projection:
                connection.execute("""UPDATE source_revisions SET semantic_digest=
                    source_semantic_digest(metadata_json,value_json,coverage_domain_json)
                    WHERE semantic_digest IS NULL""")
                connection.execute("""UPDATE source_revisions SET observation_time=COALESCE(
                    CASE WHEN json_extract(metadata_json,'$.evidence_kind')='model'
                         THEN json_extract(metadata_json,'$.model_issued_at') END,
                    json_extract(metadata_json,'$.measurement_end'),json_extract(metadata_json,'$.measurement_start'),
                    json_extract(metadata_json,'$.published_at'),json_extract(metadata_json,'$.computed_at'),
                    json_extract(metadata_json,'$.received_at')) WHERE observation_time IS NULL""")
            connection.execute("CREATE INDEX IF NOT EXISTS source_observation_time ON "
                               "source_revisions(series_digest,observation_time DESC,observation_key)")
            connection.execute("CREATE INDEX IF NOT EXISTS source_visible_coordinate ON "
                               "source_visibility(series_digest,observation_key,available_at)")
            connection.execute("CREATE INDEX IF NOT EXISTS source_equivalent_revision ON "
                               "source_revisions(series_digest,observation_key,semantic_digest)")
            connection.execute("CREATE INDEX IF NOT EXISTS source_visibility_clock ON source_visibility(available_at)")
            connection.execute("CREATE INDEX IF NOT EXISTS source_receipt_visibility_clock ON source_receipt_visibility(available_at)")

    @contextmanager
    def _writer(self) -> Iterator[sqlite3.Connection]:
        if self._read_only:
            raise ValueError("read-only source store cannot write")
        connection = sqlite3.connect(self.path, timeout=2.0)
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys=ON")
            with connection:
                yield connection
        finally:
            connection.close()

    def close(self) -> None:
        """Connections are scoped per operation; no open handle is retained."""

    def read_only_connection(self):
        return read_only_source_connection(self.path)

    def append(
        self, availability: SourceAvailability, *, raw_payload: bytes,
        value: Any, coverage_domain: Any,
    ) -> SourceAvailability:
        if not isinstance(availability, SourceAvailability):
            raise ValueError("availability must be SourceAvailability")
        if type(raw_payload) is not bytes:
            raise ValueError("raw_payload must be bytes")
        if hashlib.sha256(raw_payload).hexdigest() != availability.raw_digest:
            raise ValueError("raw_digest mismatch")
        value_json, domain_json = _json(value), _json(coverage_domain)
        if hashlib.sha256(domain_json.encode("utf-8")).hexdigest() != availability.coverage_domain_digest:
            raise ValueError("coverage_domain_digest mismatch")
        metadata = _metadata(availability)
        signature = _revision_signature(metadata, value, coverage_domain)
        semantic_digest = hashlib.sha256(signature.encode()).hexdigest()
        receipt = _json({key: item for key, item in metadata.items() if key != "available_at"})
        key = (availability.identity.digest, availability.observation_key, availability.revision_id)
        with self._writer() as connection:
            connection.execute("BEGIN IMMEDIATE")
            prior_receipt = connection.execute(
                "SELECT * FROM source_receipts WHERE receipt_id=?", (availability.receipt_id,),
            ).fetchone()
            if prior_receipt is not None and (
                tuple(prior_receipt[name] for name in ("series_digest", "observation_key", "revision_id")) != key
                or prior_receipt["receipt_json"] != receipt
            ):
                raise ValueError("receipt_id collision")
            prior = connection.execute(
                "SELECT * FROM source_revisions WHERE series_digest=? AND observation_key=? AND revision_id=?", key,
            ).fetchone()
            if prior is not None and _revision_signature(
                json.loads(prior["metadata_json"]), json.loads(prior["value_json"]),
                json.loads(prior["coverage_domain_json"]),
            ) != signature:
                raise ValueError("revision_id value/metadata collision")
            connection.execute("INSERT OR IGNORE INTO source_series VALUES (?,?)",
                               (key[0], _json(asdict(availability.identity))))
            connection.execute("INSERT OR IGNORE INTO source_raw VALUES (?,?)",
                               (availability.raw_digest, raw_payload))
            if prior is None:
                first_equivalent = connection.execute("SELECT metadata_json FROM source_revisions "
                    "WHERE series_digest=? AND observation_key=? AND semantic_digest=? ORDER BY rowid LIMIT 1",
                    (key[0], key[1], semantic_digest)).fetchone()
                if first_equivalent is not None:
                    # Includes an interrupted first capture under a legacy ID.
                    # A new receipt cannot turn that original expiry into a fresh fact.
                    original = json.loads(first_equivalent["metadata_json"])
                    metadata["expires_at"] = original["expires_at"]
                    # Inheriting expiry also inherits its original knowledge bound;
                    # an unsealed future receipt cannot refresh an earlier cutoff.
                    # The exact incoming receipt above retains its own timestamps.
                    metadata["available_at"] = max(metadata["available_at"],
                                                    original["received_at"], original["available_at"])
                connection.execute("INSERT INTO source_revisions "
                    "(series_digest,observation_key,revision_id,metadata_json,revision_signature,raw_digest,"
                    "value_json,coverage_domain_json,observation_time,semantic_digest) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (*key, _json(metadata), signature, availability.raw_digest, value_json, domain_json,
                     _utc(self._observation_time(availability)), semantic_digest))
            if prior_receipt is None:
                connection.execute("INSERT INTO source_receipts VALUES (?,?,?,?,?)",
                                   (availability.receipt_id, *key, receipt))
            connection.execute("INSERT OR IGNORE INTO source_receipt_visibility VALUES (?,?,NULL)",
                (availability.receipt_id, _utc(max(availability.received_at, availability.available_at))))
        # The first transaction has committed and its connection is closed.
        # A failed clock/seal deliberately leaves an invisible, retryable revision.
        return self._seal(key, not_before=max(availability.received_at, availability.available_at),
                          receipt_id=availability.receipt_id)

    def _seal(self, key: tuple[str, str, str], *, not_before: datetime, receipt_id: str) -> SourceAvailability:
        with self._writer() as connection:
            connection.execute("BEGIN IMMEDIATE")
            revision = connection.execute(
                "SELECT metadata_json,semantic_digest FROM source_revisions WHERE series_digest=? AND observation_key=? AND revision_id=?", key,
            ).fetchone()
            seal = connection.execute(
                "SELECT available_at FROM source_visibility WHERE series_digest=? AND observation_key=? AND revision_id=?", key,
            ).fetchone()
            receipt_seal = connection.execute("SELECT not_before,available_at FROM source_receipt_visibility WHERE receipt_id=?",
                                              (receipt_id,)).fetchone()
            if seal is None or receipt_seal["available_at"] is None:
                now = self._clock()
                stamp = _utc(now)
                metadata = json.loads(revision["metadata_json"])
                original_bound = max(datetime.fromisoformat(metadata[name])
                                     for name in ("received_at", "available_at"))
                previous = connection.execute("SELECT MAX(stamp) FROM (SELECT MAX(available_at) AS stamp FROM source_visibility "
                                              "UNION ALL SELECT MAX(available_at) AS stamp FROM source_receipt_visibility)").fetchone()[0]
                bound = max(not_before, original_bound, datetime.fromisoformat(receipt_seal["not_before"]))
                if now < bound or (previous is not None and stamp < previous):
                    raise ValueError("visibility clock would backdate availability")
                if seal is None:
                    connection.execute("INSERT INTO source_visibility VALUES (?,?,?,?)", (*key, stamp))
                if receipt_seal["available_at"] is None:
                    connection.execute("UPDATE source_receipt_visibility SET available_at=? WHERE receipt_id=?",
                                       (stamp, receipt_id))
            else:
                stamp = seal["available_at"]
            # Older content-hash IDs can coexist after an additive upgrade. They
            # remain provenance aliases; choose the first visible equivalent fact.
            canonical = connection.execute("""SELECT r.metadata_json,v.available_at
                FROM source_revisions r JOIN source_visibility v USING(series_digest,observation_key,revision_id)
                WHERE r.series_digest=? AND r.observation_key=? AND r.semantic_digest=? AND v.available_at<=?
                ORDER BY v.available_at,v.rowid LIMIT 1""", (key[0], key[1], revision["semantic_digest"], stamp)).fetchone()
            result = _availability(canonical["metadata_json"], canonical["available_at"])
        return result

    @staticmethod
    def _select_revision(rows) -> tuple[Optional[int], str]:
        facts = [_availability(row["metadata_json"], row["available_at"]) for row in rows]
        signatures = [row["semantic_digest"] or hashlib.sha256(_revision_signature(
            json.loads(row["metadata_json"]), json.loads(row["legacy_value_json"]),
            json.loads(row["legacy_domain_json"])).encode()).hexdigest() for row in rows]
        aliases = {fact.revision_id: signature for fact, signature in zip(facts, signatures)}
        # Equivalence is not an ordering assertion. Retain every visible vendor
        # alias, so later explicit proofs can address any alias without laundering
        # invisible proof into an earlier cutoff.
        ancestors = {signature: set() for signature in signatures}
        ordered = {}
        for fact, signature in zip(facts, signatures):
            if fact.supersedes_revision_id in aliases:
                ancestors[signature].add(aliases[fact.supersedes_revision_id])
            if fact.revision_order is not None:
                ordered.setdefault(fact.revision_order, set()).add(signature)
        # Adjacent numeric ranks imply the same transitive order as all pairs.
        # Unordered raw aliases do not incur a quadratic comparison loop.
        previous_rank = set()
        for rank in sorted(ordered):
            for signature in ordered[rank]:
                ancestors[signature].update(previous_rank)
            previous_rank = ordered[rank]
        changed = True
        while changed:
            changed = False
            for parents in ancestors.values():
                expanded = set().union(*(ancestors[parent] for parent in tuple(parents))) if parents else set()
                if not expanded.issubset(parents):
                    parents.update(expanded)
                    changed = True
        if any(revision in parents for revision, parents in ancestors.items()):
            return None, "contradictory_revision_order"
        dominated = set().union(*ancestors.values())
        maximal = set(signatures) - dominated
        if len(maximal) != 1:
            return None, "incomparable_maximal_revisions"
        candidates = [i for i, signature in enumerate(signatures) if signature in maximal]
        # Merely choose a provenance representative for identical semantics;
        # Seal insertion order breaks a clock tie; a previously interrupted raw
        # insert must not replace the first visible receipt. This is NEVER used
        # to order different market revisions.
        return min(candidates, key=lambda i: (rows[i]["available_at"], rows[i]["visibility_order"])), ""

    @staticmethod
    def _reading(connection, selected, decision_at) -> SourceMetricRead:
        _stamp, _coordinate, row, reason = selected
        if row is None:
            return SourceMetricRead(None, None, "unknown", reason)
        fact = _availability(row["metadata_json"], row["available_at"])
        # Only the selected revision's value is loaded, never all past OHLC/depth
        # windows (or all values of a large ambiguous revision group).
        recorded = json.loads(connection.execute("SELECT value_json FROM source_revisions WHERE rowid=?",
                                                (row["stored_order"],)).fetchone()[0])
        status = fact.status_at(decision_at)
        if not eligible_for_decision(fact, decision_at):
            if status != "current":
                return SourceMetricRead(fact, None, status, "expired" if status == "stale" else fact.admissibility_reason, recorded)
            if fact.computation_admissibility != "usable":
                return SourceMetricRead(fact, None, "unknown", fact.admissibility_reason, recorded)
            return SourceMetricRead(fact, None, "missing", "source_time_after_cutoff_or_unissued_model", recorded)
        return SourceMetricRead(fact, recorded, status, fact.admissibility_reason, recorded)

    @staticmethod
    def _observation_time(fact: SourceAvailability) -> datetime:
        return ((fact.model_issued_at if fact.evidence_kind == "model" else None)
                or fact.measurement_end or fact.measurement_start
                or fact.published_at or fact.computed_at or fact.received_at)

    def _selections(self, connection, identity, decision_at, limit):
        columns = {row[1] for row in connection.execute("PRAGMA table_info(source_revisions)")}
        projected = {"observation_time", "semantic_digest"} <= columns
        # An untouched old database can still be read without performing migration.
        observation_time = "r.observation_time" if projected else """COALESCE(
            CASE WHEN json_extract(r.metadata_json,'$.evidence_kind')='model'
                 THEN json_extract(r.metadata_json,'$.model_issued_at') END,
            json_extract(r.metadata_json,'$.measurement_end'),json_extract(r.metadata_json,'$.measurement_start'),
            json_extract(r.metadata_json,'$.published_at'),json_extract(r.metadata_json,'$.computed_at'),
            json_extract(r.metadata_json,'$.received_at'))"""
        cutoff = _utc(decision_at)
        cursor = connection.execute(f"""SELECT r.observation_key,{observation_time} AS upper_time
            FROM source_revisions r JOIN source_visibility v USING(series_digest,observation_key,revision_id)
            WHERE r.series_digest=? AND v.available_at<=? ORDER BY {observation_time} DESC""",
            (identity.digest, cutoff))
        seen, selected = set(), []
        projection = ("r.semantic_digest,NULL AS legacy_value_json,NULL AS legacy_domain_json" if projected else
                      "NULL AS semantic_digest,r.value_json AS legacy_value_json,r.coverage_domain_json AS legacy_domain_json")
        try:
            for candidate in cursor:
                # A selected revision can move its observation time BACKWARDS.
                # The maximum visible time is only a search upper bound; keep
                # inspecting groups until none can beat/tie the retained cutoff.
                if limit is not None and len(selected) >= limit:
                    threshold = sorted(item[0] for item in selected)[-limit]
                    if candidate["upper_time"] < threshold:
                        break
                coordinate = candidate["observation_key"]
                if coordinate in seen:
                    continue
                seen.add(coordinate)
                rows = connection.execute(f"""SELECT r.rowid AS stored_order,v.rowid AS visibility_order,r.metadata_json,
                    v.available_at,{projection} FROM source_revisions r JOIN source_visibility v
                    USING(series_digest,observation_key,revision_id)
                    WHERE r.series_digest=? AND r.observation_key=? AND v.available_at<=?""",
                    (identity.digest, coordinate, cutoff)).fetchall()
                index, reason = self._select_revision(rows)
                chosen = None if index is None else rows[index]
                stamp = (candidate["upper_time"] if chosen is None else
                         _utc(self._observation_time(_availability(chosen["metadata_json"], chosen["available_at"]))))
                selected.append((stamp, coordinate, chosen, reason))
                if limit is not None and len(selected) > limit:
                    threshold = sorted(item[0] for item in selected)[-limit]
                    # Keep boundary ties so latest() can report ambiguity.
                    selected = [item for item in selected if item[0] >= threshold]
        finally:
            cursor.close()
        return sorted(selected, key=lambda item: (item[0], item[1]))

    def history(self, identity: SourceMetricIdentity, *, decision_at: datetime,
                limit: Optional[int] = None) -> tuple[SourceMetricRead, ...]:
        """Chronological observations; limit selects newest GROUPS, not revision rows.

        Every revision in each chosen coordinate participates in resolution. Equal
        observation-time boundary groups use coordinate order only for pagination;
        latest() instead reports such a tie as unknown. None preserves full history.
        """
        _utc(decision_at)
        if limit is not None and (type(limit) is not int or limit <= 0):
            raise ValueError("history limit must be a positive observation-group count")
        with self.read_only_connection() as connection:
            selected = self._selections(connection, identity, decision_at, limit)
            if limit is not None:
                selected = selected[-limit:]
            return tuple(self._reading(connection, item, decision_at) for item in selected)

    def _latest(self, connection, identity, decision_at):
        selected = self._selections(connection, identity, decision_at, 1)
        if not selected:
            return SourceMetricRead(None, None, "missing", "no_visible_observation")
        latest_time = selected[-1][0]
        latest = [item for item in selected if item[0] == latest_time]
        if len(latest) != 1:
            return SourceMetricRead(None, None, "unknown", "incomparable_observation_coordinates")
        return self._reading(connection, latest[0], decision_at)

    def latest(self, identity: SourceMetricIdentity, *, decision_at: datetime) -> SourceMetricRead:
        _utc(decision_at)
        with self.read_only_connection() as connection:
            return self._latest(connection, identity, decision_at)

    def catalog(self, *, decision_at: datetime, asset: Optional[str] = None,
                metric: Optional[str] = None) -> tuple[SourceMetricRead, ...]:
        """Latest reading per visible series, optionally filtered by exact identity."""
        cutoff = _utc(decision_at)
        for value in (asset, metric):
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValueError("catalog filters must be nonempty identity strings")
        with self.read_only_connection() as connection:
            identities = connection.execute("""
                SELECT s.identity_json FROM source_series s
                WHERE (? IS NULL OR json_extract(s.identity_json,'$.asset')=?)
                  AND (? IS NULL OR json_extract(s.identity_json,'$.metric')=?)
                  AND EXISTS (SELECT 1 FROM source_visibility v WHERE v.series_digest=s.series_digest AND v.available_at<=?)
                ORDER BY s.series_digest
            """, (asset, asset, metric, metric, cutoff)).fetchall()
            return tuple(self._latest(connection, SourceMetricIdentity(**json.loads(row["identity_json"])), decision_at)
                         for row in identities)
