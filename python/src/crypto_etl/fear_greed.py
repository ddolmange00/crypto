"""Alternative.me Fear & Greed Index normalized for point-in-time use (no network)."""

from __future__ import annotations

import datetime as dt
from typing import Any

SCHEMA = "crypto.v3.fear_greed.v1"
ATTRIBUTION = "Crypto Fear & Greed Index — alternative.me"
PUBLISH_LAG_S = 15 * 60  # unverified initial: endpoint gives daily value/update countdown, not an auditable publish time.
DAY_S = 24 * 60 * 60


def build_rows(raw_rows: list[dict[str, Any]], *, observed_at_us: int) -> list[dict[str, Any]]:
    """Normalize valid values; discard future timestamps and record the conservative publication lag."""
    rows_by_day: dict[str, dict[str, Any]] = {}
    for raw in raw_rows:
        try:
            timestamp_s = int(raw["timestamp"])
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"invalid Fear & Greed timestamp in row {raw!r}") from None
        at_us = timestamp_s * 1_000_000
        if at_us > observed_at_us:
            continue
        available_at_us = at_us + PUBLISH_LAG_S * 1_000_000
        if timestamp_s % DAY_S:
            raise ValueError(f"Fear & Greed timestamp is not UTC midnight: {timestamp_s}")
        classification = raw.get("value_classification")
        try:
            value = int(raw["value"])
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"invalid Fear & Greed value in row {raw!r}") from None
        if not 0 <= value <= 100 or not isinstance(classification, str) or not classification.strip():
            raise ValueError(f"invalid Fear & Greed value/classification in row {raw!r}")
        day = dt.datetime.fromtimestamp(timestamp_s, dt.timezone.utc).date().isoformat()
        rows_by_day[day] = {
            "day": day,
            "at_us": at_us,
            "value": value,
            "classification": classification,
            "available_at_us": available_at_us,
            "first_seen_us": observed_at_us,
        }
    return [rows_by_day[key] for key in sorted(rows_by_day)]


def merge_document(existing: dict[str, Any] | None, incoming_rows: list[dict[str, Any]]) -> tuple[dict[str, Any], int, int]:
    """Append rows by day, retaining stored values and first-seen times; return (doc, new, revised)."""
    if existing is not None and existing.get("schema") != SCHEMA:
        raise ValueError(f"fear & greed document schema {existing.get('schema')!r}")
    existing_rows = [] if existing is None else existing.get("rows", [])
    by_day = {row["day"]: row for row in existing_rows}
    new_count = 0
    revised_count = 0
    for row in incoming_rows:
        stored = by_day.get(row["day"])
        if stored is None:
            by_day[row["day"]] = row
            new_count += 1
        elif any(stored.get(field) != row.get(field) for field in ("at_us", "value", "classification", "available_at_us")):
            revised_count += 1
    document = {"schema": SCHEMA, "attribution": ATTRIBUTION, "rows": [by_day[day] for day in sorted(by_day)]}
    return document, new_count, revised_count
