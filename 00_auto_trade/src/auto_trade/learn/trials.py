"""Append-only research campaign, trial, and final-holdout access ledger.

Two implementations share one contract: :class:`InMemoryTrialLedger` for tests/ephemeral use and
:class:`SqliteTrialLedger` (WAL, ``BEGIN IMMEDIATE``) for the durable plane. The holdout-access
guard is the load-bearing invariant — final holdout is ONE-USE per campaign, and that fact must
survive a process restart, which is why the in-memory ledger alone was a defect (2026-07-16 검수
S2, 봉합 2026-08-01).
"""

from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


def _text(value: str, name: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{name} must be non-empty")
    return normalized


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


@dataclass(frozen=True)
class Campaign:
    campaign_id: str
    acceptance_spec_digest: str
    final_holdout_id: str
    registered_at: datetime

    def __post_init__(self) -> None:
        for name in ("campaign_id", "acceptance_spec_digest", "final_holdout_id"):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        _aware(self.registered_at, "registered_at")


@dataclass(frozen=True)
class TrialRecord:
    trial_id: str
    campaign_id: str
    hypothesis: str
    code_digest: str
    data_digest: str
    config_digest: str
    created_at: datetime

    def __post_init__(self) -> None:
        for name in (
            "trial_id",
            "campaign_id",
            "hypothesis",
            "code_digest",
            "data_digest",
            "config_digest",
        ):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        _aware(self.created_at, "created_at")


@dataclass(frozen=True)
class HoldoutAccess:
    campaign_id: str
    holdout_id: str
    requested_at: datetime
    reason: str


class InMemoryTrialLedger:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._campaigns: dict[str, Campaign] = {}
        self._trials: dict[str, TrialRecord] = {}
        self._holdout_access: dict[str, HoldoutAccess] = {}

    def register_campaign(self, campaign: Campaign) -> Campaign:
        with self._lock:
            existing = self._campaigns.get(campaign.campaign_id)
            if existing is not None:
                if existing != campaign:
                    raise RuntimeError("campaign id conflict")
                return existing
            self._campaigns[campaign.campaign_id] = campaign
            return campaign

    def append_trial(self, trial: TrialRecord) -> TrialRecord:
        with self._lock:
            if trial.campaign_id not in self._campaigns:
                raise RuntimeError("trial campaign does not exist")
            existing = self._trials.get(trial.trial_id)
            if existing is not None:
                if existing != trial:
                    raise RuntimeError("trial id conflict")
                return existing
            self._trials[trial.trial_id] = trial
            return trial

    def access_final_holdout(
        self,
        campaign_id: str,
        *,
        requested_at: datetime,
        reason: str,
    ) -> HoldoutAccess:
        _aware(requested_at, "requested_at")
        reason = _text(reason, "reason")
        with self._lock:
            campaign = self._campaigns.get(campaign_id)
            if campaign is None:
                raise RuntimeError("campaign does not exist")
            if campaign_id in self._holdout_access:
                raise RuntimeError("final holdout was already accessed")
            access = HoldoutAccess(
                campaign_id=campaign_id,
                holdout_id=campaign.final_holdout_id,
                requested_at=requested_at,
                reason=reason,
            )
            self._holdout_access[campaign_id] = access
            return access


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


class SqliteTrialLedger:
    """Durable (WAL) trial/campaign/holdout-access ledger — same contract as the in-memory one.

    Append-only: campaigns and trials are idempotent on identical payloads and conflict on
    divergent payloads under the same id. ``access_final_holdout`` is single-use per campaign and
    the use is committed durably, so a restart cannot re-open an already-spent holdout.
    """

    def __init__(self, path: str | Path, *, connect_timeout: float = 1.0) -> None:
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
        # sqlite3 커넥션의 with-__exit__는 커밋만 하고 close하지 않는다 — 명시 close (quant S3-3).
        connection = self._connect()
        try:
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
                CREATE TABLE IF NOT EXISTS trial_campaigns (
                    campaign_id TEXT PRIMARY KEY,
                    acceptance_spec_digest TEXT NOT NULL,
                    final_holdout_id TEXT NOT NULL,
                    registered_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS trial_records (
                    trial_id TEXT PRIMARY KEY,
                    campaign_id TEXT NOT NULL,
                    hypothesis TEXT NOT NULL,
                    code_digest TEXT NOT NULL,
                    data_digest TEXT NOT NULL,
                    config_digest TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS holdout_access (
                    campaign_id TEXT PRIMARY KEY,
                    holdout_id TEXT NOT NULL,
                    requested_at TEXT NOT NULL,
                    reason TEXT NOT NULL
                );
                """
            )
        finally:
            connection.close()

    def register_campaign(self, campaign: Campaign) -> Campaign:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM trial_campaigns WHERE campaign_id = ?",
                (campaign.campaign_id,),
            ).fetchone()
            if row is not None:
                stored = _campaign_from_row(row)
                if stored != campaign:
                    raise RuntimeError("campaign id conflict")
                connection.execute("COMMIT")
                return stored
            connection.execute(
                "INSERT INTO trial_campaigns VALUES (?, ?, ?, ?)",
                (
                    campaign.campaign_id,
                    campaign.acceptance_spec_digest,
                    campaign.final_holdout_id,
                    _iso(campaign.registered_at),
                ),
            )
            connection.execute("COMMIT")
            return campaign
        except Exception:
            # BEGIN IMMEDIATE 자체가 lock 타임아웃으로 실패했을 수 있다(트랜잭션 없음) —
            # best-effort ROLLBACK으로 원인 예외("database is locked")를 덮지 않는다 (quant S2-4).
            try:
                connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            connection.close()

    def append_trial(self, trial: TrialRecord) -> TrialRecord:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            campaign = connection.execute(
                "SELECT campaign_id FROM trial_campaigns WHERE campaign_id = ?",
                (trial.campaign_id,),
            ).fetchone()
            if campaign is None:
                raise RuntimeError("trial campaign does not exist")
            # HOLDOUT SEAL (codex T5 S1, 2026-08-04): final holdout 을 이미 열람한 캠페인에
            # trial 을 더 쌓을 수 있으면 "홀드아웃 1회" 규율이 사후 튜닝으로 무력화된다 —
            # 열람 기록이 있으면 캠페인은 봉인(추가 trial 거부). 같은 트랜잭션 안에서 검사해
            # 열람과의 경합도 직렬화된다.
            spent = connection.execute(
                "SELECT campaign_id FROM holdout_access WHERE campaign_id = ?",
                (trial.campaign_id,),
            ).fetchone()
            if spent is not None:
                raise RuntimeError(
                    "campaign is sealed: final holdout was already accessed — no further trials"
                )
            row = connection.execute(
                "SELECT * FROM trial_records WHERE trial_id = ?",
                (trial.trial_id,),
            ).fetchone()
            if row is not None:
                stored = _trial_from_row(row)
                if stored != trial:
                    raise RuntimeError("trial id conflict")
                connection.execute("COMMIT")
                return stored
            connection.execute(
                "INSERT INTO trial_records VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    trial.trial_id,
                    trial.campaign_id,
                    trial.hypothesis,
                    trial.code_digest,
                    trial.data_digest,
                    trial.config_digest,
                    _iso(trial.created_at),
                ),
            )
            connection.execute("COMMIT")
            return trial
        except Exception:
            # BEGIN IMMEDIATE 자체가 lock 타임아웃으로 실패했을 수 있다(트랜잭션 없음) —
            # best-effort ROLLBACK으로 원인 예외("database is locked")를 덮지 않는다 (quant S2-4).
            try:
                connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            connection.close()

    def access_final_holdout(
        self,
        campaign_id: str,
        *,
        requested_at: datetime,
        reason: str,
    ) -> HoldoutAccess:
        _aware(requested_at, "requested_at")
        reason = _text(reason, "reason")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            campaign = connection.execute(
                "SELECT * FROM trial_campaigns WHERE campaign_id = ?",
                (campaign_id,),
            ).fetchone()
            if campaign is None:
                raise RuntimeError("campaign does not exist")
            spent = connection.execute(
                "SELECT campaign_id FROM holdout_access WHERE campaign_id = ?",
                (campaign_id,),
            ).fetchone()
            if spent is not None:
                raise RuntimeError("final holdout was already accessed")
            access = HoldoutAccess(
                campaign_id=campaign_id,
                holdout_id=campaign["final_holdout_id"],
                requested_at=requested_at,
                reason=reason,
            )
            connection.execute(
                "INSERT INTO holdout_access VALUES (?, ?, ?, ?)",
                (campaign_id, access.holdout_id, _iso(requested_at), reason),
            )
            connection.execute("COMMIT")
            return access
        except Exception:
            # BEGIN IMMEDIATE 자체가 lock 타임아웃으로 실패했을 수 있다(트랜잭션 없음) —
            # best-effort ROLLBACK으로 원인 예외("database is locked")를 덮지 않는다 (quant S2-4).
            try:
                connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            connection.close()


def _campaign_from_row(row: sqlite3.Row) -> Campaign:
    return Campaign(
        campaign_id=row["campaign_id"],
        acceptance_spec_digest=row["acceptance_spec_digest"],
        final_holdout_id=row["final_holdout_id"],
        registered_at=datetime.fromisoformat(row["registered_at"]),
    )


def _trial_from_row(row: sqlite3.Row) -> TrialRecord:
    return TrialRecord(
        trial_id=row["trial_id"],
        campaign_id=row["campaign_id"],
        hypothesis=row["hypothesis"],
        code_digest=row["code_digest"],
        data_digest=row["data_digest"],
        config_digest=row["config_digest"],
        created_at=datetime.fromisoformat(row["created_at"]),
    )

