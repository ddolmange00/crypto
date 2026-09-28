"""Surprise ``z`` → ``data/lake/macro/macro_surprise.v1.json`` (PLAN I38-f; STRATEGY §18-0 2 "서프라이즈 표준화":
``z = (actual - consensus) / σ_surprise``, σ = the past (actual − consensus) standard deviation of the *same*
indicator, "consensus" here = the Kalshi-implied ``MARKET_IMPLIED`` reading of ``crypto_etl.macro_expectation``,
never a survey — §18 still has no ``event_lookup``). Pure (``crypto_etl.macro_surprise_fetch`` only joins the two
artifacts and calls here).

**σ**: computed from strictly prior events of the same indicator kind, in release order (module docs "과거"); fewer
than :data:`MIN_SIGMA_SAMPLE` prior events, a zero σ, or a missing actual/implied on the event itself →
``UNMEASURED`` (§18-0 4 "조회표에 없는 칸… ABSTAIN(신규 위험 증가 금지)"), never a laundered 0 or NEUTRAL (I13).

**Sign** (§18-0 2, instructions 2026-09-28): CPI · core PCE hotter than implied (``z > 0``) is risk-negative
(``SUPPORTS_SHORT``); colder is risk-positive (``SUPPORTS_LONG``). NFP is always ``MIXED`` (§18-2 "국면 스위치 필수" —
this module has no regime input, so it never resolves a stance). FOMC more hawkish than implied (actual bp change
higher than the implied mean, ``z > 0``) is risk-negative (``SUPPORTS_SHORT``); more dovish is ``SUPPORTS_LONG``.
``z == 0`` is ``NEUTRAL`` (a measured tie, not UNMEASURED)."""

from __future__ import annotations

import math
from typing import Any

E8 = 100_000_000
SCHEMA = "crypto.v3.macro_surprise.v1"
ARTIFACT_NAME = "macro_surprise.v1.json"
#: Minimum strictly-prior events of one kind before σ is measured (module docs). # unverified initial
MIN_SIGMA_SAMPLE = 6


def stdev_e8(diffs_e8: list[int]) -> int:
    """Population standard deviation of E8-scaled values, itself E8-scaled (``sqrt`` of an E8²-scaled variance)."""
    n = len(diffs_e8)
    mean = sum(diffs_e8) // n
    variance = sum((d - mean) ** 2 for d in diffs_e8) // n
    return math.isqrt(variance)


def sign_convention(kind: str, z_e8: int) -> str:
    """``SUPPORTS_LONG`` / ``SUPPORTS_SHORT`` / ``NEUTRAL`` / ``MIXED`` of a measured ``z`` (module docs)."""
    if kind == "NFP":
        return "MIXED"
    if kind not in ("CPI", "PCE", "FOMC"):
        raise ValueError(f"unknown indicator kind {kind!r}")
    if z_e8 > 0:
        return "SUPPORTS_SHORT"
    if z_e8 < 0:
        return "SUPPORTS_LONG"
    return "NEUTRAL"


def build_surprise_row(
    kind: str, date_et: str, release_at_us: int, actual_e8: int | None, implied_mean_e8: int | None,
    prior_diffs_e8: list[int],
) -> dict[str, Any]:
    """One release's surprise record; ``prior_diffs_e8`` = strictly earlier ``(actual - implied)`` of the same
    kind, in release order (module docs)."""
    base = {"kind": kind, "date_et": date_et, "release_at_us": release_at_us, "available_at_us": release_at_us}
    if actual_e8 is None or implied_mean_e8 is None:
        return {**base, "status": "UNMEASURED", "reason": "NO_ACTUAL_OR_IMPLIED", "sample_n": len(prior_diffs_e8)}
    if len(prior_diffs_e8) < MIN_SIGMA_SAMPLE:
        return {**base, "status": "UNMEASURED", "reason": "INSUFFICIENT_SIGMA_SAMPLE", "sample_n": len(prior_diffs_e8)}
    sigma_e8 = stdev_e8(prior_diffs_e8)
    if sigma_e8 == 0:
        return {**base, "status": "UNMEASURED", "reason": "ZERO_SIGMA", "sample_n": len(prior_diffs_e8)}
    diff_e8 = actual_e8 - implied_mean_e8
    z_e8 = diff_e8 * E8 // sigma_e8
    return {
        **base, "status": "MEASURED", "reason": None, "sample_n": len(prior_diffs_e8),
        "actual_e8": actual_e8, "implied_mean_e8": implied_mean_e8, "diff_e8": diff_e8,
        "sigma_e8": sigma_e8, "z_e8": z_e8, "direction": sign_convention(kind, z_e8),
    }


def compute_kind_series(kind: str, releases: list[tuple[str, int, int | None, int | None]]) -> list[dict[str, Any]]:
    """Surprise rows of one indicator kind; ``releases`` = ``(date_et, release_at_us, actual_e8, implied_mean_e8)``
    ascending by ``release_at_us`` (caller's contract)."""
    prior_diffs: list[int] = []
    rows = []
    for date_et, release_at_us, actual_e8, implied_mean_e8 in releases:
        row = build_surprise_row(kind, date_et, release_at_us, actual_e8, implied_mean_e8, list(prior_diffs))
        rows.append(row)
        if actual_e8 is not None and implied_mean_e8 is not None:
            prior_diffs.append(actual_e8 - implied_mean_e8)
    return rows


def build_surprise_document(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The artifact document (rows sorted by release instant, then kind)."""
    return {
        "schema": SCHEMA,
        "rules": {
            "z": "(actual - MARKET_IMPLIED) / sigma; sigma = population stdev of strictly prior same-kind diffs",
            "min_sigma_sample": MIN_SIGMA_SAMPLE,
            "sign": "CPI/PCE/FOMC z>0 = SUPPORTS_SHORT, z<0 = SUPPORTS_LONG; NFP always MIXED",
        },
        "rows": sorted(rows, key=lambda row: (row["release_at_us"], row["kind"])),
    }
