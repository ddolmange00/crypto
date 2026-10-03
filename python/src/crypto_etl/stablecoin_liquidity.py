"""DefiLlama stablecoin supply history normalized for point-in-time use (no network)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN
from typing import Any

SCHEMA = "crypto.v3.stablecoin_supply.v1"
PUBLISH_LAG_S = 6 * 60 * 60  # unverified initial: source's exact finalization time is unpublished; defer one day + 6h.
DAY_S = 24 * 60 * 60
E8 = 100_000_000


def _e8_decimal(value: Any) -> int:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError(f"invalid USD amount {value!r}") from None
    if not amount.is_finite():
        raise ValueError(f"invalid USD amount {value!r}")
    return int((amount * E8).quantize(Decimal("1"), rounding=ROUND_HALF_EVEN))


def build_rows(raw_rows: list[dict[str, Any]], *, observed_at_us: int) -> list[dict[str, Any]]:
    """Normalize finalized DefiLlama rows; missing USD observations are omitted, never zero-filled."""
    today_start_s = (observed_at_us // 1_000_000 // DAY_S) * DAY_S
    rows_by_day: dict[str, dict[str, Any]] = {}
    for raw in raw_rows:
        try:
            timestamp_s = int(raw["date"])
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"invalid DefiLlama date in row {raw!r}") from None
        if timestamp_s % DAY_S:
            raise ValueError(f"DefiLlama date is not UTC midnight: {timestamp_s}")
        if timestamp_s >= today_start_s:
            continue
        circulating = raw.get("totalCirculatingUSD")
        if not isinstance(circulating, dict) or "peggedUSD" not in circulating:
            continue
        at_us = timestamp_s * 1_000_000
        day = dt.datetime.fromtimestamp(timestamp_s, dt.timezone.utc).date().isoformat()
        rows_by_day[day] = {
            "day": day,
            "at_us": at_us,
            "total_circulating_usd_e8": _e8_decimal(circulating["peggedUSD"]),
            "available_at_us": at_us + (DAY_S + PUBLISH_LAG_S) * 1_000_000,
            "first_seen_us": observed_at_us,
        }
    return [rows_by_day[key] for key in sorted(rows_by_day)]


def merge_document(existing: dict[str, Any] | None, incoming_rows: list[dict[str, Any]]) -> tuple[dict[str, Any], int, int]:
    """Append rows by day, retaining stored values and first-seen times; return (doc, new, revised)."""
    if existing is not None and existing.get("schema") != SCHEMA:
        raise ValueError(f"stablecoin supply document schema {existing.get('schema')!r}")
    existing_rows = [] if existing is None else existing.get("rows", [])
    by_day = {row["day"]: row for row in existing_rows}
    new_count = 0
    revised_count = 0
    for row in incoming_rows:
        stored = by_day.get(row["day"])
        if stored is None:
            by_day[row["day"]] = row
            new_count += 1
        elif any(stored.get(field) != row.get(field) for field in ("at_us", "total_circulating_usd_e8", "available_at_us")):
            revised_count += 1
    document = {
        "schema": SCHEMA,
        "source": "DefiLlama stablecoins API",
        "rows": [by_day[day] for day in sorted(by_day)],
    }
    return document, new_count, revised_count
