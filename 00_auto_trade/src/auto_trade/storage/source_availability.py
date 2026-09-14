"""Durable source revisions, delivery receipts and post-commit visibility.

This observation store has no runtime, network or trading capability. Readers
never initialize a database or seal interrupted writes. Revision ordering is
restricted to the vendor evidence visible at the requested decision cutoff.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterator, Optional, Sequence, Tuple

from auto_trade.market_data.models import (
    SourceAvailability,
    SourceMetricIdentity,
    eligible_for_decision,
)


#: Default retention for the RAW response bytes. The PIT evidence contract (DX01) is carried by
#: ``source_revisions`` (value + metadata + coverage), ``source_receipts`` and the digests; the raw
#: text exists so a reading can be RE-DERIVED from the bytes the adapter saw. Those bytes are also
#: the single largest thing this store writes: 실측 2026-09-13 (라이브 파일 1.65 GB, 2일치)
#: ``source_raw`` = 40,304 rows x avg 18,903 B = ~762 MB, i.e. ~46% of the file, growing ~378 MB/day
#: and bounded by nothing. Seven days keeps every recent capture re-derivable and turns an
#: unbounded producer into a ceiling. Registered as ``observe.source_raw_retention_days``.
DEFAULT_SOURCE_RAW_RETENTION_DAYS = 7.0

#: Rows emptied per TRANSACTION (the pass budget is the caller's ``limit``). The write lock is
#: held for one chunk at a time so a reducer lane's synchronous capture can never queue behind a
#: whole 500-row pass; ~50 x ~13 KB is a few hundred KB of page writes, which is the scale a
#: sub-second lane budget can out-wait.
_RAW_RETENTION_CHUNK_ROWS = 50

#: How long ONE write path may wait for the writer, and whether it may retry.
#:
#: This is a PARAMETER of the write, not a global, because the two callers have opposite deadlines
#: and the same store. HF11's single 5 s + retry global was a regression on the first of them:
#:
#: * **lane** — ``BinanceSourceCatalog.capture_response`` runs SYNCHRONOUSLY inside
#:   ``observe/sources/binance_rest._request`` (:1591-1595), and the reducer lanes hold the same
#:   sink-bound transport (``bootstrap.py:1498/1631/1716/1821`` pass ``book_source=source``), so
#:   every ``book_ticker``/``depth`` GET on entry/exit/manage/kill/opportunity-gate pays this
#:   write inline. The manage cadence is 5.0 s (``app/types.DEFAULT_MANAGE_INTERVAL_SECONDS``)
#:   and already warns at 2.0 s. One capture is 2 appends (BOOK_TICKER) to 6 (PREMIUM_INDEX =
#:   5 metrics + the raw response), each append being TWO transactions, so a per-transaction
#:   budget multiplies by up to 12. The budget is therefore a ceiling on the WHOLE capture
#:   (``WriteDeadline``), it is sub-second, and it does NOT retry: on this path a late receipt is
#:   worth less than a late stop-loss. A write that loses is COUNTED, never silently dropped.
#: * **background** — the scan lane's liquidation-estimate registration (``app/scan.py:2584``,
#:   already off the per-symbol deadline) and the retention pass (``app/scan.py:1244``, explicitly
#:   the non-critical tail). Nothing waits on these, so they keep the sibling observation plane's
#:   5 s + 1 retry (``infra/observation_snapshots._WRITE_BUSY_TIMEOUT_SECONDS``) and can afford to
#:   out-wait a contended fsync rather than lose the evidence.
@dataclass(frozen=True)
class WriteBudget:
    name: str
    seconds: float
    retries: int

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("write budget needs a name")
        if not isinstance(self.seconds, (int, float)) or not math.isfinite(self.seconds) or self.seconds <= 0:
            raise ValueError("write budget seconds must be a positive finite number")
        if isinstance(self.retries, bool) or not isinstance(self.retries, int) or self.retries < 0:
            raise ValueError("write budget retries must be a non-negative count")


#: 0.4 s of WAITING for a whole capture: with the manage tick warning at 2.0 s on a 5.0 s
#: cadence, the sink must be a rounding error on the lane, not a share of it.
#:
#: Honest worst case, since the deadline bounds the waiting and each transaction still keeps the
#: 50 ms connect floor ``_writer`` insists on: 0.4 s (the first transaction draining the whole
#: budget) + 0.05 s x transactions. PREMIUM_INDEX is the worst endpoint at 6 appends = 12
#: transactions, i.e. ~1.0 s — inside the 2.0 s slow-warn. For comparison, on the same path the
#: HF11 global (5 s + 1 retry, per transaction) was ~120 s and the pre-HF11 2 s was ~24 s.
LANE_WRITE_BUDGET = WriteBudget("lane", 0.4, 0)
#: The pre-HF11 sibling figure, kept for the paths that genuinely have the time.
BACKGROUND_WRITE_BUDGET = WriteBudget("background", 5.0, 1)
_WRITE_BUSY_BACKOFF_SECONDS = 0.05

logger = logging.getLogger(__name__)


class SourceWriteQueueTimeout(sqlite3.OperationalError):
    """The IN-PROCESS writer queue, not SQLite, refused this write.

    A subclass of ``OperationalError`` so every existing ``except`` behaves unchanged, and a
    distinct type so the counters can say WHICH lock was the problem: a queue timeout means our
    own writers were busy (fix = shorter transactions / more budget), a database lock means
    another PROCESS held the file (fix = find that process). Reporting them as one number is how
    a self-inflicted queue looks like an external problem.
    """


class WriteDeadline:
    """One monotonic ceiling shared by every write transaction of ONE logical operation.

    Sharing it is the point: a capture that fans out to six appends must not get six budgets.
    """

    __slots__ = ("_budget", "_monotonic", "_expires_at")

    def __init__(self, budget: WriteBudget, *, monotonic: Callable[[], float] = time.monotonic) -> None:
        if not isinstance(budget, WriteBudget):
            raise ValueError("deadline needs a WriteBudget")
        self._budget = budget
        self._monotonic = monotonic
        self._expires_at = monotonic() + budget.seconds

    @property
    def name(self) -> str:
        return self._budget.name

    @property
    def retries(self) -> int:
        return self._budget.retries

    def remaining(self) -> float:
        """Seconds left; never negative, so a spent deadline reads as an immediate refusal."""
        return max(0.0, self._expires_at - self._monotonic())


def _busy_kind(exc: BaseException) -> Optional[str]:
    """``'queue'`` for our own in-process wait, ``'db'`` for SQLite's lock refusal, else None."""

    if isinstance(exc, SourceWriteQueueTimeout):
        return "queue"
    if isinstance(exc, sqlite3.OperationalError) and (
        "locked" in str(exc).lower() or "busy" in str(exc).lower()
    ):
        return "db"
    return None


def is_write_contention(exc: BaseException) -> bool:
    """True only for a LOCK refusal — never for a schema/disk ``OperationalError``.

    Callers that degrade gracefully on contention (the capture sink drops one metric and counts
    it) must not swallow ``no such table`` or ``disk I/O error`` the same way: those are broken
    stores, and reporting them as "write contention" would put a wrong reason in the diagnostics
    the next reader trusts.
    """
    return _busy_kind(exc) is not None


@dataclass(frozen=True)
class SourceMetricRead:
    availability: Optional[SourceAvailability]
    value: Any
    status: str
    reason: str
    recorded_value: Any = None  # historical display only; admission still uses value
    #: False when this revision's raw payload was REMOVED by retention. It exists so "no bytes"
    #: never reads as "there were never any bytes": an empty response is a fact about the vendor,
    #: a removed payload is a fact about us. The revision, its receipt and its digests are intact
    #: either way — only re-derivation from the original text is no longer possible.
    raw_retained: bool = True


@dataclass(frozen=True)
class RawPayloadRead:
    """A re-derivation consumer's answer: the bytes, or an explicit refusal reason."""

    payload: Optional[bytes]
    retained: bool
    reason: str


@dataclass(frozen=True)
class RawRetentionResult:
    """What one budgeted removal pass actually did (all zeros = nothing was due)."""

    examined: int
    removed: int
    bytes_removed: int
    cutoff: datetime
    budget_exhausted: bool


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
        # Rate-limit state for maybe_prune_raw (production removes at most once per interval;
        # tests call prune_raw_payloads directly for determinism). Guarded so concurrent scan
        # threads never both trip the interval.
        self._raw_prune_lock = threading.Lock()
        self._last_raw_prune_monotonic: Optional[float] = None
        # ONE in-process writer at a time. SQLite allows exactly one write transaction per
        # database, and three independent paths in this process open one: the catalog's capture
        # sink (``app/source_catalog.BinanceSourceCatalog._append``, serialized only among ITS OWN
        # calls by the catalog's RLock), the scan lane's liquidation-estimate registration
        # (``app/scan._register_liquidation_estimate_series``, which takes no such lock and runs in
        # every per-symbol executor thread), and this store's own ``_seal`` — so an ``append`` needs
        # TWO exclusive transactions and raced its own siblings for both. 실측 2026-09-13: 984 lost
        # writes in 139 bands, the longest 100 s. Taking this lock first converts that race into a
        # queue, which is the whole point: the transactions are microseconds of query work (see
        # ``_WRITE_BUSY_TIMEOUT_SECONDS``), so a queue drains where a race just re-collides. The
        # busy ceiling then only has to cover an out-of-process writer, of which there is none
        # today (the Desk opens this store ``read_only=True``, ``scripts/ops/desk_data.py``).
        self._writer_lock = threading.Lock()
        # Write-contention accounting. ``lost`` counts writes that exhausted the busy budget AND
        # its retry — each one is a delivery receipt that now exists nowhere, so it is COUNTED and
        # reported (``app/scan._log_scan_summary``) rather than only warned about.
        self._contention_lock = threading.Lock()
        self._write_retries = 0
        self._writes_lost_queue = 0
        self._writes_lost_db = 0
        if read_only:
            return  # construction itself never creates a missing directory/database
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._writer() as connection:
            # WAL like the other 16 stores (hot-fix 8, 2026-09-14): in the default rollback journal every
            # reader — Desk read models, the bot's own history reads, the retention discovery — blocks
            # the capture writer's COMMIT and the writer blocks every reader; the live file was the
            # only store still in ``delete`` mode. A one-time conversion; read-only (mode=ro) handles
            # keep working against a WAL file created by this writer.
            connection.execute("PRAGMA journal_mode=WAL")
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
                -- Removal RECEIPT, one row per raw payload retention removed: what, when, why and
                -- how many bytes. The row in ``source_raw`` survives with an EMPTY payload (the
                -- revisions' foreign key still points at it and the digest stays addressable), so
                -- this table is the only thing that can tell a removed payload from a genuinely
                -- empty response. It is never pruned: a removal receipt is smaller than the fact
                -- it records and losing it would re-introduce exactly the ambiguity it removes.
                CREATE TABLE IF NOT EXISTS source_raw_removals (
                    raw_digest TEXT PRIMARY KEY, removed_at TEXT NOT NULL, reason TEXT NOT NULL,
                    byte_length INTEGER NOT NULL, last_visible_at TEXT NOT NULL,
                    FOREIGN KEY (raw_digest) REFERENCES source_raw(raw_digest)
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
    def _writer(self, deadline: Optional[WriteDeadline] = None) -> Iterator[sqlite3.Connection]:
        """One write transaction, serialized in-process and bounded by the caller's deadline.

        Both waits — the in-process queue and SQLite's own busy handler — are drawn from the SAME
        remaining budget, so a capture cannot spend its ceiling twice per transaction, and a
        six-append capture cannot spend it six times.

        The ceiling is scoped by CONSTRUCTION rather than restored on the way out: this handle is
        opened for this transaction and closed with it, and every read goes through
        ``read_only_connection`` (2 s, fail-soft). No reader can inherit it.
        """
        if self._read_only:
            raise ValueError("read-only source store cannot write")
        # Omitted = background, matching ``append``: the only callers without a lane behind them
        # are construction-time migration and direct/maintenance use.
        if deadline is None:
            deadline = WriteDeadline(BACKGROUND_WRITE_BUDGET)
        if not self._writer_lock.acquire(timeout=deadline.remaining()):
            raise SourceWriteQueueTimeout(
                f"source writer queue timeout after {deadline.name} budget"
            )
        try:
            # A deadline spent entirely on the queue leaves SQLite no budget: ask for a floor
            # rather than 0, which python's sqlite3 reads as "do not wait at all" and would turn
            # a 1 ms fsync overlap into a loss.
            connection = sqlite3.connect(self.path, timeout=max(deadline.remaining(), 0.05))
            try:
                connection.row_factory = sqlite3.Row
                connection.execute("PRAGMA foreign_keys=ON")
                with connection:
                    yield connection
            finally:
                connection.close()
        finally:
            self._writer_lock.release()

    def _write_with_retry(self, operation: Callable[[], Any], *, lane: str, deadline: WriteDeadline) -> Any:
        """Run one write, retrying ONLY a lock refusal, and count what was lost and to WHICH lock.

        Everything else (a receipt collision, a revision conflict, a clock regression) is a
        statement about the DATA and is re-raised untouched on the first attempt — retrying those
        would merely repeat the same verdict more slowly.
        """
        attempts = deadline.retries + 1
        spent = 0
        for attempt in range(attempts):
            try:
                result = operation()
            except BaseException as exc:
                kind = _busy_kind(exc)
                if kind is None or attempt == attempts - 1 or deadline.remaining() <= 0.0:
                    if kind is not None:
                        with self._contention_lock:
                            if kind == "queue":
                                self._writes_lost_queue += 1
                            else:
                                self._writes_lost_db += 1
                        logger.warning(
                            "source evidence write LOST to %s contention (budget=%s lane=%s): %s "
                            "— this receipt has no second copy",
                            "the in-process writer queue" if kind == "queue" else "a database lock",
                            deadline.name, lane, type(exc).__name__,
                        )
                    raise
                spent += 1
                time.sleep(min(_WRITE_BUSY_BACKOFF_SECONDS * (attempt + 1), deadline.remaining()))
            else:
                if spent:
                    # Counted only NOW: a "retry" that went on to lose is already reported as a
                    # loss, and counting it twice made the retry number read as a near-miss when
                    # it was a miss.
                    with self._contention_lock:
                        self._write_retries += spent
                return result
        raise AssertionError("unreachable: the retry loop returns or raises")

    def write_contention(self) -> Tuple[int, int, int]:
        """``(retries_that_succeeded, lost_to_queue, lost_to_database)`` since construction."""

        with self._contention_lock:
            return self._write_retries, self._writes_lost_queue, self._writes_lost_db

    def close(self) -> None:
        """Connections are scoped per operation; no open handle is retained."""

    def read_only_connection(self):
        return read_only_source_connection(self.path)

    def append(
        self, availability: SourceAvailability, *, raw_payload: bytes,
        value: Any, coverage_domain: Any,
        deadline: Optional[WriteDeadline] = None,
    ) -> SourceAvailability:
        """Append one delivery and return its sealed availability.

        ``deadline`` is the caller's whole-operation ceiling (see :class:`WriteBudget`). A caller
        that fans one response out to several appends builds ONE deadline and passes it to each,
        so the endpoint's metric count cannot multiply the lane's wait. Omitted = the background
        budget, which is what every non-lane caller and every test wants.
        """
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
        if deadline is None:
            deadline = WriteDeadline(BACKGROUND_WRITE_BUDGET)
        # Retried ONLY on a lock refusal, and from a FRESH copy of the metadata: an attempt
        # that died after inheriting an equivalent revision's expiry must not hand that
        # inheritance to the next one as if it had been the caller's own fact.
        self._write_with_retry(
            lambda: self._append_revision(
                availability, key=key, metadata=dict(metadata), signature=signature,
                semantic_digest=semantic_digest, receipt=receipt, raw_payload=raw_payload,
                value_json=value_json, domain_json=domain_json, deadline=deadline,
            ),
            lane="append",
            deadline=deadline,
        )
        # The first transaction has committed and its connection is closed.
        # A failed clock/seal deliberately leaves an invisible, retryable revision — which
        # ``reseal_unsealed`` later finishes, so "retryable" is now a fact rather than a hope.
        return self._seal(key, not_before=max(availability.received_at, availability.available_at),
                          receipt_id=availability.receipt_id, deadline=deadline)

    def _append_revision(
        self, availability: SourceAvailability, *, key: tuple, metadata: dict, signature: str,
        semantic_digest: str, receipt: str, raw_payload: bytes, value_json: str, domain_json: str,
        deadline: WriteDeadline,
    ) -> None:
        """The revision/receipt transaction of :meth:`append`, as ONE retryable unit.

        Separated from ``append`` only so the busy-budget retry has something to re-run: every
        statement below is either ``INSERT OR IGNORE`` or guarded by a re-read inside the same
        transaction, so re-running an attempt that rolled back reproduces it exactly.
        """
        with self._writer(deadline) as connection:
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
            if raw_payload:
                # A digest whose payload retention already removed is RE-DELIVERED here (the vendor
                # returned byte-identical text again). ``INSERT OR IGNORE`` keeps the emptied row,
                # so without this a fresh capture would be born reading ``raw_retained=False``.
                # Refill it and retire its removal receipt: the bytes are retained again, and
                # claiming otherwise would be exactly the confusion the receipt exists to prevent.
                stored = connection.execute(
                    "SELECT LENGTH(raw_payload) FROM source_raw WHERE raw_digest=?",
                    (availability.raw_digest,),
                ).fetchone()
                if stored is not None and int(stored[0]) == 0:
                    connection.execute("UPDATE source_raw SET raw_payload=? WHERE raw_digest=?",
                                       (raw_payload, availability.raw_digest))
                    connection.execute("DELETE FROM source_raw_removals WHERE raw_digest=?",
                                       (availability.raw_digest,))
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

    def _seal(self, key: tuple[str, str, str], *, not_before: datetime, receipt_id: str,
              deadline: WriteDeadline) -> SourceAvailability:
        """Second (visibility) transaction of an append, under the caller's remaining budget.

        WHY IT IS A SECOND TRANSACTION and not part of the revision's own (HF11b (d)). The seal
        stamps ``available_at`` with the clock read AFTER the revision is durably committed. Fold
        it into the revision transaction and that stamp is taken BEFORE the commit it describes —
        i.e. the store would publish an availability instant at which the row was not yet durable,
        which is exactly the backdating ``_seal_transaction`` refuses three lines later. So the
        split stays, and the residue it can leave (a committed, permanently invisible revision) is
        swept by :meth:`reseal_unsealed` instead. A late seal is PIT-safe by construction: it
        stamps the clock at seal time, which is LATER, and the existing guards still forbid it
        from preceding the revision's own bound or any previously published instant.

        Idempotent by construction — both writes are guarded by a re-read of the seal inside the
        transaction — so a rolled-back attempt can simply be run again on a later clock reading.
        """
        return self._write_with_retry(
            lambda: self._seal_transaction(key, not_before=not_before, receipt_id=receipt_id,
                                           deadline=deadline),
            lane="seal",
            deadline=deadline,
        )

    def _seal_transaction(
        self, key: tuple[str, str, str], *, not_before: datetime, receipt_id: str,
        deadline: WriteDeadline,
    ) -> SourceAvailability:
        with self._writer(deadline) as connection:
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
    def _removals_present(connection) -> bool:
        """True when this database has the removal-receipt table.

        A store never touched by a build carrying retention has no such table, and that is a
        complete answer rather than a missing one: no removals have ever happened there, so every
        raw payload is retained. Checked the same way ``_selections`` checks its projections.
        """
        return bool(connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_raw_removals'"
        ).fetchone())

    @classmethod
    def _raw_retained(cls, connection, fact: SourceAvailability) -> bool:
        if not cls._removals_present(connection):
            return True
        return connection.execute(
            "SELECT 1 FROM source_raw_removals WHERE raw_digest=?", (fact.raw_digest,),
        ).fetchone() is None

    @classmethod
    def _reading(cls, connection, selected, decision_at) -> SourceMetricRead:
        _stamp, _coordinate, row, reason = selected
        if row is None:
            return SourceMetricRead(None, None, "unknown", reason)
        fact = _availability(row["metadata_json"], row["available_at"])
        # Only the selected revision's value is loaded, never all past OHLC/depth
        # windows (or all values of a large ambiguous revision group).
        recorded = json.loads(connection.execute("SELECT value_json FROM source_revisions WHERE rowid=?",
                                                (row["stored_order"],)).fetchone()[0])
        retained = cls._raw_retained(connection, fact)
        status = fact.status_at(decision_at)
        if not eligible_for_decision(fact, decision_at):
            if status != "current":
                return SourceMetricRead(fact, None, status, "expired" if status == "stale" else fact.admissibility_reason, recorded, retained)
            if fact.computation_admissibility != "usable":
                return SourceMetricRead(fact, None, "unknown", fact.admissibility_reason, recorded, retained)
            return SourceMetricRead(fact, None, "missing", "source_time_after_cutoff_or_unissued_model", recorded, retained)
        return SourceMetricRead(fact, recorded, status, fact.admissibility_reason, recorded, retained)

    # -- raw payload: re-derivation access + retention -------------------------------------

    def read_raw_payload(self, raw_digest: str) -> RawPayloadRead:
        """The exact response bytes behind a revision, or an explicit REFUSAL.

        This is the only entry point a re-derivation consumer (replay, a re-verification pass)
        may use, precisely so "the bytes are gone" cannot be mistaken for "the bytes were empty"
        anywhere: an absent payload comes back as ``retained=False`` with the removal reason, and
        an unknown digest comes back as ``raw_digest_unknown``. Neither is an empty ``bytes``.
        """
        if not isinstance(raw_digest, str) or not raw_digest.strip():
            raise ValueError("raw_digest must be a non-empty string")
        with self.read_only_connection() as connection:
            row = connection.execute(
                "SELECT raw_payload FROM source_raw WHERE raw_digest=?", (raw_digest,),
            ).fetchone()
            if row is None:
                return RawPayloadRead(None, False, "raw_digest_unknown")
            if self._removals_present(connection):
                removal = connection.execute(
                    "SELECT removed_at, reason FROM source_raw_removals WHERE raw_digest=?",
                    (raw_digest,),
                ).fetchone()
                if removal is not None:
                    return RawPayloadRead(None, False,
                                          f"raw_payload_removed_by_retention:{removal['reason']}"
                                          f"@{removal['removed_at']}")
            return RawPayloadRead(bytes(row["raw_payload"]), True, "raw_payload_retained")

    def prune_raw_payloads(
        self, *, before: datetime, limit: int, reason: str = "source_raw_retention",
    ) -> RawRetentionResult:
        """Budgeted removal of raw payloads whose LAST visible revision predates ``before``.

        Three properties make this safe to run beside a live capture lane:

        * **Nothing that carries the PIT contract is touched.** ``source_revisions``,
          ``source_receipts``, ``source_visibility`` and ``source_receipt_visibility`` are not
          read for deletion and not written. Only ``source_raw.raw_payload`` is emptied, and the
          ``source_raw`` ROW survives so the revisions' foreign key stays satisfied and the digest
          stays addressable.
        * **Every removal leaves a receipt** in ``source_raw_removals`` (what, when, why, how many
          bytes, and the visibility instant that made it eligible), written in the SAME transaction
          as the emptying, so a crash cannot produce a removed payload with no record of it.
        * **The cutoff is the payload's LAST visible revision**, not its first: a digest reused by
          a later revision (an unchanged response) stays until that later revision ages out.

        ``limit`` is the per-call row budget — this runs on a non-critical lane beside a 4 s tick,
        so it does a bounded amount of work and returns.
        """
        if self._read_only:
            raise ValueError("read-only source store cannot write")
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("limit must be a positive row budget")
        cutoff = _utc(before)
        # Hot-fix 8 (2026-09-14 00:1x live): candidate DISCOVERY runs OUTSIDE the write
        # transaction. The first cut opened ``BEGIN IMMEDIATE`` and then ran the three-way join +
        # GROUP BY over the whole store (77k revisions, 40k payloads, 1.8 GB on disk) while holding
        # the write lock; the five per-symbol capture threads appending their receipts hit
        # ``database is locked`` after their 2 s budget — 19 receipts lost in one pass. In WAL mode
        # a plain read never blocks a writer, so discovery is a read, and the write transaction
        # below is bounded by ``limit`` rows and re-checks each candidate before emptying it.
        with self.read_only_connection() as reader:
            oldest = reader.execute("SELECT MIN(available_at) FROM source_visibility").fetchone()[0]
            if oldest is None or str(oldest) >= cutoff:
                # Nothing can be eligible yet (the store is younger than the window): skip the
                # discovery query entirely rather than pay for it every pass.
                return RawRetentionResult(
                    examined=0, removed=0, bytes_removed=0,
                    cutoff=datetime.fromisoformat(cutoff), budget_exhausted=False,
                )
            candidates = self._discover_raw_candidates(reader, cutoff, limit)
        examined = len(candidates)
        if not candidates:
            return RawRetentionResult(
                examined=0, removed=0, bytes_removed=0,
                cutoff=datetime.fromisoformat(cutoff), budget_exhausted=False,
            )

        def _remove(chunk: list) -> Tuple[int, int]:
            # Counted PER ATTEMPT: a rolled-back attempt emptied nothing, so a retry that reuses
            # the caller's running totals would report removals that never happened.
            removed_rows = freed_bytes = 0
            with self._writer(WriteDeadline(BACKGROUND_WRITE_BUDGET)) as connection:
                connection.execute("BEGIN IMMEDIATE")
                stamp = _utc(self._clock())
                for row in chunk:
                    # Re-check under the write lock: a re-delivered payload may have refilled the
                    # row and retired the receipt, or a newer revision may have reused the digest
                    # since the read above (``append`` may run between discovery and this
                    # transaction).
                    current = connection.execute(
                        """
                        SELECT LENGTH(w.raw_payload) AS byte_length, MAX(v.available_at) AS last_visible_at
                        FROM source_raw w
                        JOIN source_revisions r ON r.raw_digest = w.raw_digest
                        JOIN source_visibility v USING(series_digest, observation_key, revision_id)
                        WHERE w.raw_digest = ?
                          AND w.raw_digest NOT IN (SELECT raw_digest FROM source_raw_removals)
                        GROUP BY w.raw_digest
                        """,
                        (row["raw_digest"],),
                    ).fetchone()
                    if current is None or current["byte_length"] is None or int(current["byte_length"]) <= 0:
                        continue
                    if str(current["last_visible_at"]) >= cutoff:
                        continue
                    connection.execute(
                        "UPDATE source_raw SET raw_payload=? WHERE raw_digest=?",
                        (b"", row["raw_digest"]),
                    )
                    connection.execute(
                        "INSERT INTO source_raw_removals VALUES (?,?,?,?,?)",
                        (row["raw_digest"], stamp, reason, int(current["byte_length"]),
                         str(current["last_visible_at"])),
                    )
                    removed_rows += 1
                    freed_bytes += int(current["byte_length"])
            return removed_rows, freed_bytes

        # CHUNKED (HF11b (c)). The row budget bounds the PASS; this bounds the TRANSACTION. A
        # 500-row transaction holds the in-process writer lock and the database write lock for its
        # whole length, so every capture on a reducer lane queues behind it — the sub-second lane
        # budget would then be spent losing rather than waiting. Each chunk is its own
        # transaction, and the lock is released between chunks, so the worst a lane can wait is
        # ONE chunk. Partial progress is durable and correctly reported: a chunk that fails after
        # earlier chunks committed still returns what those chunks actually removed.
        removed = freed = 0
        try:
            for start in range(0, len(candidates), _RAW_RETENTION_CHUNK_ROWS):
                chunk = candidates[start:start + _RAW_RETENTION_CHUNK_ROWS]
                chunk_removed, chunk_freed = self._write_with_retry(
                    lambda chunk=chunk: _remove(chunk), lane="raw_retention",
                    deadline=WriteDeadline(BACKGROUND_WRITE_BUDGET),
                )
                removed += chunk_removed
                freed += chunk_freed
        except sqlite3.OperationalError:
            # Already counted by ``_write_with_retry``. The committed chunks are real removals and
            # saying otherwise would under-report exactly the number this method exists to report.
            logger.warning(
                "source raw retention stopped early after %d removed (%d bytes); "
                "committed chunks stand", removed, freed,
            )
        return RawRetentionResult(
            examined=examined, removed=removed, bytes_removed=freed,
            cutoff=datetime.fromisoformat(cutoff), budget_exhausted=examined >= limit,
        )

    @staticmethod
    def _discover_raw_candidates(connection: sqlite3.Connection, cutoff: str, limit: int) -> list:
        """Digests whose LAST visible revision predates ``cutoff`` and whose payload is still held.

        A READ (autocommit SELECT on a read-only handle): in WAL mode it never blocks the capture
        writers. Kept as its own method so a test can slow it down and prove that an ``append``
        on another thread still lands while discovery is in flight.
        """
        return connection.execute(
            """
            SELECT r.raw_digest AS raw_digest, MAX(v.available_at) AS last_visible_at,
                   LENGTH(w.raw_payload) AS byte_length
            FROM source_revisions r
            JOIN source_visibility v USING(series_digest, observation_key, revision_id)
            JOIN source_raw w ON w.raw_digest = r.raw_digest
            WHERE r.raw_digest NOT IN (SELECT raw_digest FROM source_raw_removals)
            GROUP BY r.raw_digest
            HAVING MAX(v.available_at) < ? AND LENGTH(w.raw_payload) > 0
            LIMIT ?
            """,
            (cutoff, limit),
        ).fetchall()

    def reseal_unsealed(
        self, *, limit: int = 200, deadline: Optional[WriteDeadline] = None,
    ) -> Tuple[int, int]:
        """Finish the seal of revisions whose visibility transaction never committed.

        HF11b (d). ``append`` commits the revision and its receipt in one transaction and stamps
        visibility in a SECOND one (see :meth:`_seal` for why that split is required by the PIT
        contract). A write lost between the two leaves a committed revision that NO reader can
        ever see — ``source_receipt_visibility.available_at IS NULL`` — and nothing re-delivered
        it: the estimate lane derives ``revision_id`` and ``receipt_id`` from the same
        ``estimate_digest``, so the next tick's estimate is a DIFFERENT row and the orphan is
        permanent. This sweep is what makes "retryable revision" true.

        It cannot move an availability instant earlier: a late seal stamps the clock at SEAL time
        and ``_seal_transaction`` still refuses any stamp preceding the revision's own
        received/available bound or the newest instant already published.

        Returns ``(sealed, remaining_unsealed_examined)``; ``(0, 0)`` when there is nothing to do.
        """
        if self._read_only:
            raise ValueError("read-only source store cannot write")
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("limit must be a positive row budget")
        # Discovery is a READ, outside any write transaction (hot-fix 8's rule). NULL sorts first
        # in SQLite, so ``source_receipt_visibility_clock`` serves this without a table scan.
        with self.read_only_connection() as reader:
            pending = reader.execute(
                """
                SELECT c.receipt_id AS receipt_id, c.not_before AS not_before,
                       r.series_digest AS series_digest, r.observation_key AS observation_key,
                       r.revision_id AS revision_id
                FROM source_receipt_visibility c
                JOIN source_receipts r USING(receipt_id)
                WHERE c.available_at IS NULL
                ORDER BY c.not_before
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        if not pending:
            return 0, 0
        sealed = 0
        for row in pending:
            key = (row["series_digest"], row["observation_key"], row["revision_id"])
            try:
                self._seal(
                    key,
                    not_before=datetime.fromisoformat(row["not_before"]),
                    receipt_id=row["receipt_id"],
                    deadline=deadline or WriteDeadline(BACKGROUND_WRITE_BUDGET),
                )
            except sqlite3.OperationalError:
                # Counted by ``_write_with_retry``; the row stays pending for the next sweep,
                # which is the whole point of the sweep being idempotent.
                break
            except ValueError:
                # A clock/ancestry refusal is a statement about the DATA, not contention. Leave it
                # visible to the next sweep rather than pretending the sweep handled it.
                logger.warning("unsealed revision could not be sealed by the sweep", exc_info=True)
                continue
            sealed += 1
        return sealed, len(pending)

    def maybe_prune_raw(
        self, *, now_monotonic: float, min_interval_seconds: float,
        retention_days: float = DEFAULT_SOURCE_RAW_RETENTION_DAYS, limit: int = 500,
    ) -> Optional[RawRetentionResult]:
        """Rate-limited :meth:`prune_raw_payloads` for the scan lane; ``None`` = not due yet.

        Thread-safe: concurrent scan-executor threads take the lock, so only the first past the
        interval removes and the rest short-circuit. Fail-soft is the caller's job (a retention
        pass must never abort a scan tick).
        """
        if not isinstance(retention_days, (int, float)) or not math.isfinite(retention_days) or retention_days <= 0:
            raise ValueError("retention_days must be a positive finite number of days")
        with self._raw_prune_lock:
            last = self._last_raw_prune_monotonic
            if last is not None and (now_monotonic - last) < min_interval_seconds:
                return None
            self._last_raw_prune_monotonic = now_monotonic
        return self.prune_raw_payloads(
            before=self._clock() - timedelta(days=float(retention_days)), limit=limit,
        )

    def raw_retention_totals(self) -> Tuple[int, int]:
        """``(removals, bytes_removed)`` recorded in this store's removal receipts."""
        with self.read_only_connection() as connection:
            if not self._removals_present(connection):
                return 0, 0
            row = connection.execute(
                "SELECT COUNT(*), COALESCE(SUM(byte_length), 0) FROM source_raw_removals"
            ).fetchone()
        return int(row[0]), int(row[1])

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

    def latest_many(self, identities: Sequence[SourceMetricIdentity], *,
                    decision_at: datetime) -> tuple[SourceMetricRead, ...]:
        """:meth:`latest` for a whole series set on ONE read snapshot, in the given order.

        The catalog reads every series of a symbol together (``app/source_catalog.readings_for``,
        21~23 identities per symbol on the live store) and used to call :meth:`latest` per
        identity — one ``sqlite3.connect`` + ``Path.resolve`` + ``BEGIN`` + ``close`` EACH, which
        on the live 2.5 GB store cost 52~95 ms per symbol against 8~10 ms for the same readings on
        one connection (실측 2026-09-14). Selection itself is untouched: each identity still runs
        the same ``_latest`` with the same ``decision_at`` cutoff.

        It is also STRICTER about time than the per-identity loop it replaces: one ``BEGIN`` means
        every reading in the returned tuple is resolved against ONE durable snapshot, so a
        concurrent append can no longer land between two readings of the same symbol.
        """
        _utc(decision_at)
        identities = tuple(identities)
        if not identities:
            return ()
        with self.read_only_connection() as connection:
            return tuple(self._latest(connection, identity, decision_at) for identity in identities)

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
