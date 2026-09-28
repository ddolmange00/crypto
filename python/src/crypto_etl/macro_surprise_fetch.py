"""Joins ``macro_actual.v1.json`` and ``macro_expectation.v1.json`` by ``(kind, release_at_us)`` and calls
``crypto_etl.macro_surprise`` (module docs there hold the contract). No network: both inputs are already-built
lake artifacts."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from crypto_etl import macro_surprise as surprise


def join_releases(
    actual_rows: list[dict[str, Any]], expectation_events: list[dict[str, Any]]
) -> dict[str, list[tuple[str, int, int | None, int | None]]]:
    """``{kind: [(date_et, release_at_us, actual_e8 | None, implied_mean_e8 | None), ...]}`` ascending by
    ``release_at_us`` (module docs; a side missing its row/measurement reads as ``None``, never 0)."""
    implied_by_key = {
        (row["kind"], row["release_at_us"]): row.get("implied_mean_e8")
        for row in expectation_events
        if row.get("status") == "MEASURED"
    }
    by_kind: dict[str, list[tuple[str, int, int | None, int | None]]] = defaultdict(list)
    for row in actual_rows:
        key = (row["kind"], row["release_at_us"])
        actual_e8 = row["value_e8"] if row.get("status") == "MEASURED" else None
        by_kind[row["kind"]].append((row["date_et"], row["release_at_us"], actual_e8, implied_by_key.get(key)))
    for kind, releases in by_kind.items():
        by_kind[kind] = sorted(releases, key=lambda item: item[1])
    return dict(by_kind)


def collect_surprise(actual_rows: list[dict[str, Any]], expectation_events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every surprise row across all indicator kinds (module docs)."""
    by_kind = join_releases(actual_rows, expectation_events)
    rows: list[dict[str, Any]] = []
    for kind, releases in by_kind.items():
        rows.extend(surprise.compute_kind_series(kind, releases))
    return rows
