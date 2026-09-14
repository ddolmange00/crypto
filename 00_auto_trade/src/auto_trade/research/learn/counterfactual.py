"""Append-only, learning-only counterfactual outcome contract.

This plane never feeds Observe/Strategy/Risk/Execution.  It binds a suppressed or alternative
decision to the exact actual fills and market observations available at a fixed horizon.  Missing
market/economic evidence is an explicit UNEVALUABLE outcome, never a zero-filled return.
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from dataclasses import asdict, dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Optional, Tuple

from auto_trade.storage.capture_receipts import (
    CapturePlane,
    CaptureReceipt,
    CaptureReceiptIntent,
    install_capture_receipt_schema,
    record_capture_receipt,
)
from auto_trade.research.learn.capture_completeness import (
    CaptureCoordinator,
    SqliteCaptureCompletenessManifest,
)


COUNTERFACTUAL_SCHEMA_VERSION = 1


class CounterfactualStatus(str, Enum):
    EVALUABLE = "evaluable"
    UNEVALUABLE = "unevaluable"


class CounterfactualConflict(RuntimeError):
    """One stable counterfactual identity was presented with different evidence/economics."""


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None or not math.isfinite(value.timestamp()):
        raise ValueError(f"{name} must be a finite timezone-aware datetime")


def _text(value: str, name: str) -> str:
    result = str(value).strip()
    if not result:
        raise ValueError(f"{name} must be non-empty")
    return result


def _finite_optional(value: Optional[float], name: str) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, bool) or not math.isfinite(float(value)):
        raise ValueError(f"{name} must be finite when present")
    return float(value)


def _canonical(value: object) -> str:
    def normalize(item: object) -> object:
        if isinstance(item, datetime):
            return item.isoformat()
        if isinstance(item, Enum):
            return item.value
        if isinstance(item, dict):
            return {str(key): normalize(nested) for key, nested in item.items()}
        if isinstance(item, (tuple, list)):
            return [normalize(nested) for nested in item]
        return item

    return json.dumps(
        normalize(value), sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    )


def _digest(value: object) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class CounterfactualOutcomeV1:
    root_kind: str
    root_id: str
    root_digest: str
    candidate_id: str
    policy_version: str
    horizon_seconds: int
    model_version: str
    config_digest: str
    status: CounterfactualStatus
    reason: str
    actual_fill_event_ids: Tuple[str, ...]
    actual_fill_digest: str
    market_source_ids: Tuple[str, ...]
    market_source_digest: str
    evaluated_at: datetime
    available_at: datetime
    written_at: datetime
    horizon_kind: str = "fixed_seconds"
    economics_basis: str = "full_trade"
    code_digest: Optional[str] = None
    gross_pnl_quote: Optional[float] = None
    fee_quote: Optional[float] = None
    funding_quote: Optional[float] = None
    slippage_quote: Optional[float] = None
    net_pnl_quote: Optional[float] = None
    net_r: Optional[float] = None
    supersedes_id: Optional[str] = None
    schema_version: int = COUNTERFACTUAL_SCHEMA_VERSION

    def __post_init__(self) -> None:
        for name in (
            "root_kind",
            "root_id",
            "root_digest",
            "candidate_id",
            "policy_version",
            "model_version",
            "config_digest",
            "actual_fill_digest",
            "market_source_digest",
            "horizon_kind",
            "economics_basis",
        ):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        if not isinstance(self.status, CounterfactualStatus):
            raise ValueError("status must be CounterfactualStatus")
        if isinstance(self.horizon_seconds, bool) or self.horizon_seconds < 0:
            raise ValueError("horizon_seconds must be non-negative")
        if self.horizon_kind == "immediate_root_book":
            if self.horizon_seconds != 0:
                raise ValueError("immediate_root_book must use a zero-second horizon")
        elif self.horizon_seconds <= 0:
            raise ValueError("fixed counterfactual horizons must be positive")
        if self.economics_basis not in {"full_trade", "post_root_incremental"}:
            raise ValueError("unsupported counterfactual economics_basis")
        if self.schema_version != COUNTERFACTUAL_SCHEMA_VERSION:
            raise ValueError("unsupported counterfactual schema_version")
        for name in ("evaluated_at", "available_at", "written_at"):
            _aware(getattr(self, name), name)
        if self.available_at < self.evaluated_at or self.written_at < self.available_at:
            raise ValueError("counterfactual clocks must satisfy evaluated <= available <= written")
        fill_ids = tuple(sorted(_text(value, "actual_fill_event_id") for value in self.actual_fill_event_ids))
        market_ids = tuple(sorted(_text(value, "market_source_id") for value in self.market_source_ids))
        if len(fill_ids) != len(set(fill_ids)) or len(market_ids) != len(set(market_ids)):
            raise ValueError("source ids must be unique")
        object.__setattr__(self, "actual_fill_event_ids", fill_ids)
        object.__setattr__(self, "market_source_ids", market_ids)
        if self.actual_fill_digest != _digest(fill_ids):
            raise ValueError("actual_fill_digest does not bind actual_fill_event_ids")
        if self.market_source_digest != _digest(market_ids):
            raise ValueError("market_source_digest does not bind market_source_ids")
        economics = (
            "gross_pnl_quote",
            "fee_quote",
            "funding_quote",
            "slippage_quote",
            "net_pnl_quote",
            "net_r",
        )
        values = tuple(_finite_optional(getattr(self, name), name) for name in economics)
        for name, value in zip(economics, values):
            object.__setattr__(self, name, value)
        if self.status is CounterfactualStatus.EVALUABLE:
            if (
                self.reason == "exact_public_book_immediate_execution_cost"
                and (not self.code_digest or not self.code_digest.strip())
            ):
                raise ValueError("exact-book counterfactual requires exact code identity")
            if any(value is None for value in values):
                raise ValueError("evaluable counterfactual requires complete economics")
        else:
            if not self.reason.strip():
                raise ValueError("unevaluable counterfactual requires a reason")
            if any(value is not None for value in values):
                raise ValueError("unevaluable counterfactual cannot carry fabricated economics")

    @property
    def counterfactual_id(self) -> str:
        return _digest(
            {
                "schema_version": self.schema_version,
                "root_kind": self.root_kind,
                "root_id": self.root_id,
                "root_digest": self.root_digest,
                "candidate_id": self.candidate_id,
                "policy_version": self.policy_version,
                "horizon_seconds": self.horizon_seconds,
                "horizon_kind": self.horizon_kind,
                "economics_basis": self.economics_basis,
                "model_version": self.model_version,
                "config_digest": self.config_digest,
                "actual_fill_digest": self.actual_fill_digest,
                "market_source_digest": self.market_source_digest,
            }
        )

    @property
    def semantic_digest(self) -> str:
        payload = asdict(self)
        # Knowledge/write clocks are provenance, not the economic proposition.  A retry after the
        # outcome committed but before its caller committed must be an idempotent duplicate; the
        # first durable row retains the earliest clocks.
        payload.pop("evaluated_at")
        payload.pop("available_at")
        payload.pop("written_at")
        return _digest(payload)

    @property
    def payload_json(self) -> str:
        return _canonical(asdict(self))


class SqliteCounterfactualOutcomeStore:
    """Append-only counterfactual outcomes with optional same-transaction capture receipt."""

    def __init__(
        self,
        path: str | Path,
        *,
        connect_timeout: float = 5.0,
        capture_manifest: SqliteCaptureCompletenessManifest | None = None,
        capture_runtime_id: str | None = None,
    ) -> None:
        self._path = str(path)
        self._connect_timeout = float(connect_timeout)
        self._capture_coordinator = (
            None
            if capture_manifest is None
            else CaptureCoordinator(
                capture_manifest,
                runtime_id=capture_runtime_id,
                worker="counterfactual-outcome",
            )
        )
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS counterfactual_outcomes_v1 (
                    counterfactual_id TEXT PRIMARY KEY,
                    root_id TEXT NOT NULL,
                    available_at TEXT NOT NULL,
                    written_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    semantic_digest TEXT NOT NULL
                )
                """
            )
            install_capture_receipt_schema(connection)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self._path, timeout=self._connect_timeout, isolation_level=None
        )
        connection.row_factory = sqlite3.Row
        return connection

    def record(
        self,
        outcome: CounterfactualOutcomeV1,
        *,
        capture_expectation: Optional[CaptureReceiptIntent] = None,
    ) -> bool:
        expectation = capture_expectation
        if expectation is None and self._capture_coordinator is not None:
            opened = self._capture_coordinator.begin(
                tick_id=f"counterfactual:{outcome.available_at.isoformat()}",
                plane=CapturePlane.COUNTERFACTUAL_OUTCOME,
                source_store=self.capture_source_store,
                scope_key=outcome.counterfactual_id,
                expected=1,
                expected_digest=outcome.semantic_digest,
                opened_at=outcome.available_at,
                settle_after=outcome.available_at,
            )
            expectation = opened.receipt_intent
        connection = self._connect()
        receipt = None
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT semantic_digest, available_at, written_at "
                "FROM counterfactual_outcomes_v1 WHERE counterfactual_id = ?",
                (outcome.counterfactual_id,),
            ).fetchone()
            written = existing is None
            duplicate = existing is not None and existing["semantic_digest"] == outcome.semantic_digest
            if existing is not None and not duplicate:
                raise CounterfactualConflict(
                    f"counterfactual divergence for {outcome.counterfactual_id}"
                )
            if written:
                connection.execute(
                    """
                    INSERT INTO counterfactual_outcomes_v1 (
                        counterfactual_id, root_id, available_at, written_at,
                        payload_json, semantic_digest
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        outcome.counterfactual_id,
                        outcome.root_id,
                        outcome.available_at.isoformat(),
                        outcome.written_at.isoformat(),
                        outcome.payload_json,
                        outcome.semantic_digest,
                    ),
                )
            if expectation is not None:
                if expectation.plane is not CapturePlane.COUNTERFACTUAL_OUTCOME:
                    raise ValueError("capture expectation plane must be counterfactual_outcome")
                durable_available_at = (
                    outcome.available_at
                    if existing is None
                    else datetime.fromisoformat(existing["available_at"])
                )
                durable_written_at = (
                    outcome.written_at
                    if existing is None
                    else datetime.fromisoformat(existing["written_at"])
                )
                receipt = CaptureReceipt(
                        attempt_id=expectation.attempt_id,
                        plane=expectation.plane,
                        source_store=expectation.source_store,
                        source_key=outcome.counterfactual_id,
                        source_digest=outcome.semantic_digest,
                        expectation_digest=expectation.expectation_digest,
                        written=int(written),
                        duplicate=int(duplicate),
                        conflict=0,
                        error=0,
                        committed_at=durable_written_at,
                        source_available_at=durable_available_at,
                    )
                record_capture_receipt(connection, receipt)
            connection.execute("COMMIT")
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()
        if receipt is not None and self._capture_coordinator is not None:
            self._capture_coordinator.reconcile(receipt)
        return written

    @property
    def capture_source_store(self) -> str:
        return Path(self._path).name

    def outcomes(self, *, as_of: datetime) -> Tuple[CounterfactualOutcomeV1, ...]:
        _aware(as_of, "as_of")
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT payload_json, semantic_digest FROM counterfactual_outcomes_v1
                WHERE available_at <= ? AND written_at <= ?
                ORDER BY available_at, counterfactual_id
                """,
                (as_of.isoformat(), as_of.isoformat()),
            ).fetchall()
        outcomes = tuple(_outcome_from_json(row["payload_json"]) for row in rows)
        if any(outcome.semantic_digest != row["semantic_digest"] for outcome, row in zip(outcomes, rows)):
            raise CounterfactualConflict("counterfactual payload digest mismatch")
        return outcomes


def _outcome_from_json(payload_json: str) -> CounterfactualOutcomeV1:
    payload = json.loads(payload_json)
    for name in ("evaluated_at", "available_at", "written_at"):
        payload[name] = datetime.fromisoformat(payload[name])
    payload["status"] = CounterfactualStatus(payload["status"])
    payload["actual_fill_event_ids"] = tuple(payload["actual_fill_event_ids"])
    payload["market_source_ids"] = tuple(payload["market_source_ids"])
    return CounterfactualOutcomeV1(**payload)


def source_id_digest(values: Tuple[str, ...]) -> str:
    """Public constructor helper so producers cannot invent a different source-set digest."""
    return _digest(tuple(sorted(values)))


__all__ = [
    "COUNTERFACTUAL_SCHEMA_VERSION",
    "CounterfactualConflict",
    "CounterfactualOutcomeV1",
    "CounterfactualStatus",
    "SqliteCounterfactualOutcomeStore",
    "source_id_digest",
]
