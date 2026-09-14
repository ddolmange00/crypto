"""Observation-only PIT stores for Desk macro releases and verified public posts.

The Desk and the trading runtime share facts, but not storage locks or mutation authority.  This
module therefore owns dedicated SQLite files under ``data/auto_trade_runtime``.  It has no account,
order, signing, broker, or execution tables.  Writers append immutable evidence; readers can apply
an ``as_of`` ceiling so replay and the Desk see only what had been received at that instant.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import time
import urllib.parse
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping


_CONNECT_TIMEOUT_SECONDS = 2.0
_MACRO_SCHEMA = "macro_release.v1"
_PUBLIC_FIGURE_SCHEMA = "public_figure_post.v1"
_VERIFIED_IDENTITIES = frozenset(
    {"DOMAIN_OWNED", "ACCOUNT_CROSS_LINKED", "PLATFORM_VERIFIED_OFFICIAL"}
)
_SOURCE_HEALTH_STATUSES = frozenset(
    {
        "OK",
        "STALE",
        "ERROR",
        "RATE_LIMITED",
        "MISSING_CREDENTIAL",
        "BLOCKED_LICENSE",
        "UNAVAILABLE",
        "UNAVAILABLE_REQUIRES_X_API",
    }
)
_FORBIDDEN_URL_QUERY_KEY = re.compile(
    r"api[_-]?key|secret|token|authorization|account_no|bearer", re.IGNORECASE
)


def _canonical(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _parse_utc(value: Any, name: str) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        raw = value.strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError as exc:
            raise ValueError(f"{name} must be ISO-8601") from exc
    else:
        raise ValueError(f"{name} is required")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return parsed.astimezone(timezone.utc)


def _iso_utc(value: Any, name: str) -> str:
    return _parse_utc(value, name).isoformat()


def _finite(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _numeric_difference(left: Any, right: Any) -> float | None:
    lhs, rhs = _finite(left), _finite(right)
    return None if lhs is None or rhs is None else lhs - rhs


def _sanitized_https_url(value: Any, name: str) -> str:
    """Return a public HTTPS URL with credential-like query parameters removed."""
    raw = str(value or "").strip()
    parsed = urllib.parse.urlsplit(raw)
    if (
        parsed.scheme.lower() != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError(f"{name} must be a public https URL")
    safe_query = urllib.parse.urlencode(
        [
            (key, item)
            for key, item in urllib.parse.parse_qsl(
                parsed.query, keep_blank_values=True
            )
            if not _FORBIDDEN_URL_QUERY_KEY.search(key)
        ],
        doseq=True,
    )
    return urllib.parse.urlunsplit(
        ("https", parsed.netloc, parsed.path, safe_query, "")
    )


class BriefingObservationStore:
    """WAL-backed immutable evidence plus mutable source-health receipts.

    One instance points at one dedicated file.  Production uses separate files for macro releases
    and public posts; sharing the schema implementation keeps their validation and PIT behavior
    identical without coupling either file to the execution store.
    """

    def __init__(
        self, path: str | Path, *, connect_timeout: float = _CONNECT_TIMEOUT_SECONDS
    ) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._connect_timeout = float(connect_timeout)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            str(self.path), timeout=self._connect_timeout, isolation_level=None
        )
        connection.row_factory = sqlite3.Row
        connection.execute(f"PRAGMA busy_timeout={int(self._connect_timeout * 1000)}")
        return connection

    def _initialize(self) -> None:
        with closing(self._connect()) as connection:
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
                CREATE TABLE IF NOT EXISTS macro_release_snapshots (
                    event_id TEXT NOT NULL,
                    captured_at_utc TEXT NOT NULL,
                    source_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    raw_sha256 TEXT NOT NULL,
                    PRIMARY KEY (event_id, captured_at_utc, source_type)
                );
                CREATE INDEX IF NOT EXISTS macro_release_event_time
                    ON macro_release_snapshots(event_id, captured_at_utc DESC);

                CREATE TABLE IF NOT EXISTS public_figure_posts (
                    post_id TEXT PRIMARY KEY,
                    person_id TEXT NOT NULL,
                    published_at_utc TEXT NOT NULL,
                    collected_at_utc TEXT NOT NULL,
                    source_url TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    raw_sha256 TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS public_figure_published
                    ON public_figure_posts(published_at_utc DESC);

                CREATE TABLE IF NOT EXISTS briefing_source_health (
                    source TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    last_attempt_at TEXT NOT NULL,
                    last_success_at TEXT,
                    row_count INTEGER NOT NULL,
                    error_code TEXT,
                    next_retry_at TEXT
                );
                """
            )

    def table_names(self) -> list[str]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            ).fetchall()
        return [str(row["name"]) for row in rows if not str(row["name"]).startswith("sqlite_")]

    def capture_monthly_history(self, payload: Mapping[str, Any]) -> bool:
        """Store a current-vintage monthly reference, never a fabricated release."""
        row = dict(payload)
        if row.get("schema") != "macro_monthly_series.v1":
            raise ValueError("monthly schema must be macro_monthly_series.v1")
        kind = str(row.get("kind") or "")
        if kind not in {"CPI", "CORE_CPI_MOM", "NFP", "UNEMPLOYMENT",
                        "AVERAGE_HOURLY_EARNINGS_MOM", "FED_FUNDS_EFFECTIVE"}:
            raise ValueError("unsupported monthly series")
        received = _iso_utc(row.get("received_at_utc"), "received_at_utc")
        row["received_at_utc"] = received
        row["source_url"] = _sanitized_https_url(row.get("source_url"), "source_url")
        seen = set()
        for point in row.get("points") or []:
            period = str(point.get("period") or "")
            if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", period) or period in seen:
                raise ValueError("invalid or duplicate monthly period")
            seen.add(period)
            for key in ("index_value", "actual", "previous"):
                value = point.get(key)
                if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)):
                    raise ValueError("monthly values must be finite numbers or null")
        if not seen:
            raise ValueError("empty monthly series")
        body = _canonical(row)
        with closing(self._connect()) as connection:
            # Separate optional table: live macro_release.v1 initialization/contract unchanged.
            connection.execute("CREATE TABLE IF NOT EXISTS macro_monthly_history (kind TEXT NOT NULL, received_at_utc TEXT NOT NULL, payload_json TEXT NOT NULL, PRIMARY KEY(kind,received_at_utc))")
            existing = connection.execute("SELECT payload_json FROM macro_monthly_history WHERE kind=? AND received_at_utc=?", (kind, received)).fetchone()
            if existing:
                if existing[0] == body:
                    return False
                raise ValueError("immutable monthly history conflict")
            connection.execute("INSERT INTO macro_monthly_history VALUES (?,?,?)", (kind, received, body))
        return True

    def journal_mode(self) -> str:
        with closing(self._connect()) as connection:
            return str(connection.execute("PRAGMA journal_mode").fetchone()[0])

    def capture_macro(
        self,
        payload: Mapping[str, Any],
        *,
        source_type: str = "NORMALIZED",
        raw_payload: bytes | str | None = None,
    ) -> bool:
        row = dict(payload)
        if row.get("schema") != _MACRO_SCHEMA:
            raise ValueError(f"macro schema must be {_MACRO_SCHEMA}")
        event_id = str(row.get("event_id") or "").strip()
        if not event_id:
            raise ValueError("event_id is required")
        captured = _iso_utc(row.get("received_at_utc"), "received_at_utc")
        row["received_at_utc"] = captured
        release_value = row.get("released_at_utc") or row.get("scheduled_at_utc")
        release = (
            _parse_utc(release_value, "released_at_utc")
            if release_value is not None
            else None
        )
        received = _parse_utc(row.get("received_at_utc"), "received_at_utc")
        if row.get("actual") is not None:
            if row.get("released_at_utc") is None:
                raise ValueError("released_at_utc is required with actual")
            if release is None or received < release:
                raise ValueError("actual cannot be received before release")
        if row.get("scheduled_at_utc") is not None:
            row["scheduled_at_utc"] = _iso_utc(
                row["scheduled_at_utc"], "scheduled_at_utc"
            )
        if row.get("released_at_utc") is not None:
            row["released_at_utc"] = _iso_utc(
                row["released_at_utc"], "released_at_utc"
            )
        for url_field in (
            "source_url",
            "official_schedule_url",
        ):
            if row.get(url_field):
                row[url_field] = _sanitized_https_url(
                    row[url_field], url_field
                )
        consensus_at = row.get("consensus_captured_at_utc")
        if row.get("survey_consensus") is not None:
            if release is None:
                raise ValueError(
                    "released_at_utc or scheduled_at_utc is required with consensus"
                )
            captured_consensus = _parse_utc(
                consensus_at, "consensus_captured_at_utc"
            )
            if captured_consensus >= release:
                raise ValueError("consensus must be captured before release")
            row["consensus_captured_at_utc"] = captured_consensus.isoformat()
        row["surprise"] = _numeric_difference(
            row.get("actual"), row.get("survey_consensus")
        )
        row["revision"] = _numeric_difference(
            row.get("previous_revised"), row.get("previous_initial")
        )
        body = _canonical(row)
        raw_hash = _sha256_text(
            raw_payload.decode("utf-8", errors="replace")
            if isinstance(raw_payload, bytes)
            else (raw_payload if isinstance(raw_payload, str) else body)
        )
        normalized_source_type = str(source_type or "NORMALIZED").strip().upper()
        with closing(self._connect()) as connection:
            existing = connection.execute(
                "SELECT raw_sha256, payload_json FROM macro_release_snapshots "
                "WHERE event_id=? AND captured_at_utc=? AND source_type=?",
                (event_id, captured, normalized_source_type),
            ).fetchone()
            if existing is not None:
                if str(existing["raw_sha256"]) == raw_hash and str(existing["payload_json"]) == body:
                    return False
                raise ValueError("immutable macro snapshot conflict")
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute(
                    "INSERT INTO macro_release_snapshots "
                    "(event_id, captured_at_utc, source_type, payload_json, raw_sha256) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (event_id, captured, normalized_source_type, body, raw_hash),
                )
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
        return True

    def latest_macro(self, *, as_of: datetime | None = None) -> list[dict[str, Any]]:
        ceiling = (as_of or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
        with closing(self._connect()) as connection:
            rows = connection.execute(
                """
                SELECT payload_json FROM macro_release_snapshots AS outer_row
                WHERE captured_at_utc <= ?
                  AND captured_at_utc = (
                    SELECT MAX(inner_row.captured_at_utc)
                    FROM macro_release_snapshots AS inner_row
                    WHERE inner_row.event_id = outer_row.event_id
                      AND inner_row.captured_at_utc <= ?
                  )
                ORDER BY json_extract(payload_json, '$.scheduled_at_utc') DESC,
                         event_id ASC, source_type ASC
                """,
                (ceiling, ceiling),
            ).fetchall()
        return [json.loads(str(row["payload_json"])) for row in rows]

    def capture_public_figure(
        self, payload: Mapping[str, Any], *, raw_payload: bytes | str | None = None
    ) -> bool:
        row = dict(payload)
        if row.get("schema") != _PUBLIC_FIGURE_SCHEMA:
            raise ValueError(f"public figure schema must be {_PUBLIC_FIGURE_SCHEMA}")
        post_id = str(row.get("post_id") or "").strip()
        person_id = str(row.get("person_id") or "").strip()
        if not post_id or not person_id:
            raise ValueError("post_id and person_id are required")
        if str(row.get("verification") or "") not in _VERIFIED_IDENTITIES:
            raise ValueError("public post requires verified identity evidence")
        source_url = _sanitized_https_url(row.get("url"), "public post URL")
        row["url"] = source_url
        excerpt = str(row.get("excerpt") or "").strip()
        if len(excerpt.split()) > 25:
            raise ValueError("public post excerpt must be 25 words or fewer")
        published = _iso_utc(row.get("published_at_utc"), "published_at_utc")
        collected = _iso_utc(row.get("collected_at_utc"), "collected_at_utc")
        if published > collected:
            raise ValueError("published_at_utc cannot be after collected_at_utc")
        row["published_at_utc"] = published
        row["collected_at_utc"] = collected
        row["mapped_symbols"] = sorted(
            {str(value).strip().upper() for value in row.get("mapped_symbols") or [] if str(value).strip()}
        )
        row["mapped_assets"] = sorted(
            {str(value).strip().upper() for value in row.get("mapped_assets") or [] if str(value).strip()}
        )
        body = _canonical(row)
        raw_hash = _sha256_text(
            raw_payload.decode("utf-8", errors="replace")
            if isinstance(raw_payload, bytes)
            else (raw_payload if isinstance(raw_payload, str) else body)
        )
        with closing(self._connect()) as connection:
            existing = connection.execute(
                "SELECT raw_sha256, payload_json FROM public_figure_posts WHERE post_id=?",
                (post_id,),
            ).fetchone()
            if existing is not None:
                if str(existing["raw_sha256"]) == raw_hash and str(existing["payload_json"]) == body:
                    return False
                # A feed poll naturally changes only the local collection timestamp.  That is not
                # a source revision and must not turn an idempotent re-poll into an immutable-row
                # conflict.  Preserve the first-seen timestamp; reject actual source mutations.
                previous = json.loads(str(existing["payload_json"]))
                previous.pop("collected_at_utc", None)
                current = dict(row)
                current.pop("collected_at_utc", None)
                if previous == current:
                    return False
                raise ValueError("immutable public figure post conflict")
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute(
                    "INSERT INTO public_figure_posts "
                    "(post_id, person_id, published_at_utc, collected_at_utc, source_url, "
                    "payload_json, raw_sha256) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (post_id, person_id, published, collected, source_url, body, raw_hash),
                )
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
        return True

    def latest_public_figures(
        self,
        *,
        as_of: datetime | None = None,
        mapped_asset: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        ceiling = (as_of or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT payload_json FROM public_figure_posts "
                "WHERE collected_at_utc <= ? ORDER BY published_at_utc DESC, post_id ASC LIMIT ?",
                (ceiling, max(1, min(int(limit), 500))),
            ).fetchall()
        payloads = [json.loads(str(row["payload_json"])) for row in rows]
        if mapped_asset:
            wanted = str(mapped_asset).strip().upper()
            payloads = [row for row in payloads if wanted in (row.get("mapped_assets") or [])]
        return payloads

    def record_source_health(
        self,
        *,
        source: str,
        status: str,
        last_attempt_at: str,
        last_success_at: str | None,
        row_count: int,
        error_code: str | None,
        next_retry_at: str | None,
    ) -> None:
        normalized_source = str(source or "").strip().upper()
        if not normalized_source:
            raise ValueError("source is required")
        normalized_status = str(status or "").strip().upper()
        if normalized_status not in _SOURCE_HEALTH_STATUSES:
            raise ValueError(f"unsupported source health status: {status}")
        attempt = _iso_utc(last_attempt_at, "last_attempt_at")
        success = _iso_utc(last_success_at, "last_success_at") if last_success_at else None
        retry = _iso_utc(next_retry_at, "next_retry_at") if next_retry_at else None
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute(
                    """
                    INSERT INTO briefing_source_health (
                        source, status, last_attempt_at, last_success_at,
                        row_count, error_code, next_retry_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(source) DO UPDATE SET
                        status=excluded.status,
                        last_attempt_at=excluded.last_attempt_at,
                        last_success_at=COALESCE(
                            excluded.last_success_at,
                            briefing_source_health.last_success_at
                        ),
                        row_count=excluded.row_count,
                        error_code=excluded.error_code,
                        next_retry_at=excluded.next_retry_at
                    """,
                    (
                        normalized_source,
                        normalized_status,
                        attempt,
                        success,
                        max(0, int(row_count)),
                        str(error_code)[:160] if error_code else None,
                        retry,
                    ),
                )
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise

    def source_health(self) -> list[dict[str, Any]]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT source, status, last_attempt_at, last_success_at, row_count, "
                "error_code, next_retry_at FROM briefing_source_health ORDER BY source"
            ).fetchall()
        return [dict(row) for row in rows]


__all__ = ["BriefingObservationStore"]
