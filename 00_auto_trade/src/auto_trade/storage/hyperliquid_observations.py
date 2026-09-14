"""Append-only Hyperliquid wallet captures, isolated from execution truth."""

from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable

from auto_trade.market_data.sources.hyperliquid_source import (
    AssetConsensus,
    WalletCandidate,
    WalletState,
)

_CONNECT_TIMEOUT_SECONDS = 1.0


def _epoch(value: datetime, name: str) -> float:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value.timestamp()


@dataclass(frozen=True)
class HyperliquidCaptureReceipt:
    capture_id: str
    wallet_id: str
    ok: bool
    error_code: str | None = None


@dataclass(frozen=True)
class StoredConsensus:
    captured_at: float
    capture_id: str
    cohort_digest: str
    attempted_wallets: int
    successful_wallets: int
    capture_span_seconds: float
    asset: str
    payload: dict


class SqliteHyperliquidObservationStore:
    """Dedicated WAL store for cohort runs, receipts, positions and consensus."""

    def __init__(
        self, path: str | Path, *, connect_timeout: float = _CONNECT_TIMEOUT_SECONDS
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
                CREATE TABLE IF NOT EXISTS hl_capture_runs (
                    capture_id TEXT PRIMARY KEY,
                    captured_at REAL NOT NULL,
                    cohort_digest TEXT NOT NULL,
                    attempted_wallets INTEGER NOT NULL,
                    successful_wallets INTEGER NOT NULL,
                    capture_span_seconds REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS hl_wallet_receipts (
                    capture_id TEXT NOT NULL,
                    wallet_id TEXT NOT NULL,
                    ok INTEGER NOT NULL,
                    error_code TEXT,
                    PRIMARY KEY (capture_id, wallet_id),
                    FOREIGN KEY (capture_id) REFERENCES hl_capture_runs(capture_id)
                );
                CREATE TABLE IF NOT EXISTS hl_cohort_members (
                    capture_id TEXT NOT NULL,
                    wallet_id TEXT NOT NULL,
                    cohorts_json TEXT NOT NULL,
                    metrics_json TEXT NOT NULL,
                    PRIMARY KEY (capture_id, wallet_id),
                    FOREIGN KEY (capture_id) REFERENCES hl_capture_runs(capture_id)
                );
                CREATE TABLE IF NOT EXISTS hl_wallet_accounts (
                    capture_id TEXT NOT NULL,
                    wallet_id TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    address TEXT NOT NULL,
                    account_value REAL,
                    PRIMARY KEY (capture_id, wallet_id),
                    FOREIGN KEY (capture_id) REFERENCES hl_capture_runs(capture_id)
                );
                CREATE TABLE IF NOT EXISTS hl_wallet_positions (
                    capture_id TEXT NOT NULL,
                    wallet_id TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    asset TEXT NOT NULL,
                    dex TEXT NOT NULL,
                    signed_size REAL NOT NULL,
                    mark_price REAL NOT NULL,
                    position_value REAL NOT NULL,
                    entry_price REAL,
                    unrealized_pnl REAL,
                    liquidation_price REAL,
                    leverage REAL,
                    PRIMARY KEY (capture_id, wallet_id, asset, dex),
                    FOREIGN KEY (capture_id) REFERENCES hl_capture_runs(capture_id)
                );
                CREATE TABLE IF NOT EXISTS hl_consensus (
                    capture_id TEXT NOT NULL,
                    asset TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    PRIMARY KEY (capture_id, asset),
                    FOREIGN KEY (capture_id) REFERENCES hl_capture_runs(capture_id)
                );
                """
            )

    def record_capture(
        self,
        *,
        capture_id: str,
        captured_at: datetime,
        cohort_digest: str,
        attempted_wallets: int,
        capture_span_seconds: float,
        receipts: Iterable[HyperliquidCaptureReceipt],
        members: Iterable[WalletCandidate],
        states: Iterable[WalletState],
        consensus: Iterable[AssetConsensus],
    ) -> bool:
        normalized_id = capture_id.strip()
        if not normalized_id:
            raise ValueError("capture_id must be non-empty")
        receipt_rows = tuple(receipts)
        member_rows = tuple(members)
        state_rows = tuple(states)
        consensus_rows = tuple(consensus)
        successful = sum(receipt.ok for receipt in receipt_rows)
        if successful != len(state_rows):
            raise ValueError("successful receipts must match persisted wallet states")
        if attempted_wallets != len(receipt_rows):
            raise ValueError("attempted_wallets must match receipt count")
        if attempted_wallets != len(member_rows):
            raise ValueError("attempted_wallets must match cohort member count")
        if {row.wallet_id for row in receipt_rows} != {
            row.address for row in member_rows
        }:
            raise ValueError("receipt wallets must match cohort members")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO hl_capture_runs (
                    capture_id, captured_at, cohort_digest, attempted_wallets,
                    successful_wallets, capture_span_seconds
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    normalized_id,
                    _epoch(captured_at, "captured_at"),
                    cohort_digest,
                    attempted_wallets,
                    successful,
                    max(0.0, float(capture_span_seconds)),
                ),
            )
            if cursor.rowcount == 0:
                connection.execute("ROLLBACK")
                return False
            connection.executemany(
                "INSERT INTO hl_wallet_receipts VALUES (?, ?, ?, ?)",
                [
                    (normalized_id, row.wallet_id, int(row.ok), row.error_code)
                    for row in receipt_rows
                ],
            )
            member_payloads = []
            for member in member_rows:
                metrics = dict(member.__dict__)
                metrics.pop("leaderboard_alias", None)
                metrics.pop("cohorts", None)
                member_payloads.append(
                    (
                        normalized_id,
                        member.address,
                        json.dumps(member.cohorts, sort_keys=True),
                        json.dumps(metrics, sort_keys=True, allow_nan=False),
                    )
                )
            connection.executemany(
                "INSERT INTO hl_cohort_members VALUES (?, ?, ?, ?)",
                member_payloads,
            )
            for state in state_rows:
                connection.execute(
                    "INSERT INTO hl_wallet_accounts VALUES (?, ?, ?, ?, ?)",
                    (
                        normalized_id,
                        state.wallet_id,
                        state.entity_id,
                        state.address,
                        state.account_value,
                    ),
                )
                connection.executemany(
                    "INSERT INTO hl_wallet_positions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        (
                            normalized_id,
                            position.wallet_id,
                            position.entity_id,
                            position.asset,
                            position.dex,
                            position.signed_size,
                            position.mark_price,
                            position.position_value,
                            position.entry_price,
                            position.unrealized_pnl,
                            position.liquidation_price,
                            position.leverage,
                        )
                        for position in state.positions
                    ],
                )
            connection.executemany(
                "INSERT INTO hl_consensus VALUES (?, ?, ?)",
                [
                    (
                        normalized_id,
                        row.asset,
                        json.dumps(row.__dict__, sort_keys=True, allow_nan=False),
                    )
                    for row in consensus_rows
                ],
            )
            connection.execute("COMMIT")
            return True
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def latest_consensus_as_of(self, as_of: datetime) -> list[StoredConsensus]:
        ceiling = _epoch(as_of, "as_of")
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT r.captured_at, r.capture_id, r.cohort_digest,
                       r.attempted_wallets, r.successful_wallets,
                       r.capture_span_seconds, c.asset, c.payload_json
                FROM hl_capture_runs r
                JOIN hl_consensus c ON c.capture_id = r.capture_id
                WHERE r.captured_at = (
                    SELECT MAX(captured_at) FROM hl_capture_runs WHERE captured_at <= ?
                )
                ORDER BY c.asset
                """,
                (ceiling,),
            ).fetchall()
        return [
            StoredConsensus(
                captured_at=row["captured_at"],
                capture_id=row["capture_id"],
                cohort_digest=row["cohort_digest"],
                attempted_wallets=row["attempted_wallets"],
                successful_wallets=row["successful_wallets"],
                capture_span_seconds=row["capture_span_seconds"],
                asset=row["asset"],
                payload=json.loads(row["payload_json"]),
            )
            for row in rows
        ]


__all__ = [
    "HyperliquidCaptureReceipt",
    "SqliteHyperliquidObservationStore",
    "StoredConsensus",
]
