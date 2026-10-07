"""Kalshi-implied pre-release expectation → ``data/lake/macro/macro_expectation.v1.json`` (PLAN I38-f; STRATEGY
§18-0 1 "예상값, 발표 전 저장본만"; 대표님 2026-09-28 승인). Named ``MARKET_IMPLIED`` throughout — distinct from a
survey consensus (§18 ``event_lookup`` still does not exist, §18-0 4 UNMEASURED → ABSTAIN stays the default for a
survey-based reading; this module never claims to be one).

**Ladder events** (CPI · NFP · core PCE): Kalshi lists one binary market per rung, ``…-T<threshold>`` = "actual >
threshold" (probed 2026-09-28: same convention, negative thresholds included, across all three). The rung mid
prices (``(yes_bid + yes_ask) / 2``) form a survival curve ``P(X > threshold)`` that must be non-increasing;
:func:`isotonic_nonincreasing` enforces it (unweighted pool-adjacent-violators, integer division — a documented
loss of at most one part in ``E8`` per pooled block, `# unverified initial`). :func:`implied_moments` turns the
enforced survival curve into a mean and a standard deviation by treating each gap between rungs as one probability
mass at its midpoint and the two open tails as one mass each at one median-rung-gap beyond the first/last threshold
(`# unverified initial`); the three probabilities telescope to exactly ``E8`` so no renormalisation is needed.

**FOMC decisions**: Kalshi's ``KXFEDDECISION`` markets are mutually exclusive rate-decision buckets (``H26`` "hike
> 25 bp" … ``H0`` "no change" … ``C26`` "cut > 25 bp"), not a ladder. :data:`FOMC_BP_TABLE` assigns each a
representative basis-point value (the ">25bp" buckets at the next 25 bp step, `# unverified initial`);
:func:`fomc_implied_moments` renormalises the mid prices to sum to ``E8`` (bid/ask spread can leave them short) and
takes the weighted mean/standard deviation.

**PIT** (``available_at``): the snapshot is the last hourly candle whose ``end_period_ts`` is at or before
``release_at − SNAPSHOT_LEAD`` (module docs; the candle's own end, not the target, is recorded as ``available_at``
— it is never later than the target, and a market that traded infrequently makes it earlier still, never inventing
knowledge). No candle at or before the target → ``UNMEASURED`` (``NO_SNAPSHOT_QUOTE``), never a laundered value.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable

from crypto_contracts.timeutil import HOUR_US
from crypto_etl.macro_daily import parse_e8

SCHEMA = "crypto.v3.macro_expectation.v1"
ARTIFACT_NAME = "macro_expectation.v1.json"
E8 = 100_000_000
#: release - SNAPSHOT_LEAD is the latest instant a snapshot candle may end at. # unverified initial
SNAPSHOT_LEAD = HOUR_US
#: Fewer usable rungs (both quotes present) than this → UNMEASURED THIN_LADDER. # unverified initial
MIN_LADDER_RUNGS = 3
SERIES_TICKER = {"CPI": "KXCPI", "NFP": "KXPAYROLLS", "PCE": "KXPCECORE", "FOMC": "KXFEDDECISION"}
#: FOMC outcome code → representative basis-point change (module docs "FOMC decisions"). Kalshi has spelled the
#: ">25bp" bucket three ways across its history (probed 2026-09-28 over the full 39-event history): ``H26``/``C26``
#: (a literal-looking but coded label, not 26bp), ``H>25``/``C>25`` (explicit) and the older ``TH50``/``TC25``
#: ticker-prefixed forms of a 50bp hike / 25bp cut bucket; ``C24`` (one event) rounds to the -25 step. All of it
#: `# unverified initial`.
FOMC_BP_TABLE = {
    "C26": -50, "C>25": -50, "TC25": -25, "C25": -25, "C24": -25,
    "H0": 0, "H25": 25, "H26": 50, "H>25": 50, "H50": 50, "TH50": 50,
}


#: Kalshi KXPAYROLLS rung thresholds are in jobs (``-T50000`` = 50,000 jobs) while the NFP unit, like the FRED
#: first-release actual, is thousands of jobs: the ladder moments are divided by this.
NFP_THRESHOLD_PER_UNIT = 1000
#: Marks a document whose ``implied_*_e8`` follow the units above (FOMC = bp × E8, NFP = thousands × E8). An older
#: document without it held FOMC in plain bp and NFP in jobs × E8; :func:`upgrade_units` converts one.
UNITS_REV = 2


class ExpectationBuildError(ValueError):
    """A ladder or candlestick shape the contract does not accept."""


@dataclass(frozen=True)
class LadderRung:
    threshold_e8: int
    mid_e8: int  # (yes_bid + yes_ask) / 2, already E8-scaled


def price_e8(text: str | None) -> int | None:
    """Dollar-string price (``"0.9100"``) → integer × E8, ``None`` for a missing quote."""
    return None if text is None else parse_e8(text)


def parse_threshold_e8(ticker: str) -> int:
    """The ``…-T<value>`` suffix of a ladder ticker → integer × E8 (exact decimal parse). A negative rung is
    spelled either ``-T-<value>`` (observed on NFP) or ``-TN<value>`` (observed on CPI/PCE) — probed 2026-09-28,
    both conventions exist across Kalshi's own ladders, so both are read as negative."""
    _, sep, suffix = ticker.rpartition("-T")
    if not sep:
        raise ExpectationBuildError(f"ticker {ticker!r} has no -T<value> suffix")
    if suffix.startswith("N"):
        return -parse_e8(suffix[1:])
    return parse_e8(suffix)


def isotonic_nonincreasing(values: list[int]) -> list[int]:
    """Unweighted pool-adjacent-violators projection of ``values`` onto the nearest non-increasing sequence
    (module docs); integer block means via floor division."""
    blocks: list[list[int]] = []  # [sum, count]
    for value in values:
        block = [value, 1]
        while blocks and blocks[-1][0] * block[1] < block[0] * blocks[-1][1]:
            prior = blocks.pop()
            block = [prior[0] + block[0], prior[1] + block[1]]
        blocks.append(block)
    out: list[int] = []
    for total, count in blocks:
        out.extend([total // count] * count)
    return out


def implied_moments(thresholds_e8: list[int], survival_e8: list[int]) -> tuple[int, int]:
    """``(mean_e8, stdev_e8)`` of the ladder distribution (module docs); ``thresholds_e8`` strictly ascending,
    ``survival_e8`` non-increasing and in ``[0, E8]``, both the same length ≥ 2 (caller's contract)."""
    if len(thresholds_e8) < 2 or len(thresholds_e8) != len(survival_e8):
        raise ExpectationBuildError("implied_moments needs >= 2 aligned rungs")
    gaps = sorted(thresholds_e8[i + 1] - thresholds_e8[i] for i in range(len(thresholds_e8) - 1))
    if any(gap <= 0 for gap in gaps):
        raise ExpectationBuildError("thresholds_e8 must be strictly ascending")
    tail = gaps[len(gaps) // 2]
    points = (
        [thresholds_e8[0] - tail]
        + [(thresholds_e8[i] + thresholds_e8[i + 1]) // 2 for i in range(len(thresholds_e8) - 1)]
        + [thresholds_e8[-1] + tail]
    )
    probs = (
        [E8 - survival_e8[0]]
        + [survival_e8[i] - survival_e8[i + 1] for i in range(len(survival_e8) - 1)]
        + [survival_e8[-1]]
    )
    if any(p < 0 for p in probs):
        raise ExpectationBuildError("survival_e8 must be non-increasing")
    mean = sum(p * x for p, x in zip(probs, points)) // E8
    variance = sum(p * (x - mean) ** 2 for p, x in zip(probs, points)) // E8
    return mean, math.isqrt(max(variance, 0))


def fomc_implied_moments(mids_e8: dict[str, int]) -> tuple[int, int] | None:
    """Weighted mean/standard deviation over :data:`FOMC_BP_TABLE` (module docs); mids renormalised to sum to
    ``E8``. ``None`` if no listed code has a usable mid or the mids sum to 0."""
    rows = [(FOMC_BP_TABLE[code], mid) for code, mid in mids_e8.items() if code in FOMC_BP_TABLE and mid is not None]
    total = sum(mid for _, mid in rows)
    if not rows or total <= 0:
        return None
    mean = sum(bp * E8 * mid for bp, mid in rows) // total
    variance = sum(mid * (bp * E8 - mean) ** 2 for bp, mid in rows) // total
    return mean, math.isqrt(max(variance, 0))


def select_snapshot_candle(candles: list[dict[str, Any]], release_at_us: int) -> dict[str, Any] | None:
    """The candle with the latest ``end_period_ts`` at or before ``release_at_us - SNAPSHOT_LEAD``; ``None``
    without one (module docs "PIT")."""
    cutoff_s = (release_at_us - SNAPSHOT_LEAD) // 1_000_000
    eligible = [c for c in candles if c["end_period_ts"] <= cutoff_s]
    return max(eligible, key=lambda c: c["end_period_ts"]) if eligible else None


def candle_mid_e8(candle: dict[str, Any]) -> int | None:
    """``(yes_bid + yes_ask) / 2`` of one candlestick's close (either field-naming variant, module docs)."""
    bid_block, ask_block = candle.get("yes_bid", {}), candle.get("yes_ask", {})
    bid = price_e8(bid_block.get("close") if "close" in bid_block else bid_block.get("close_dollars"))
    ask = price_e8(ask_block.get("close") if "close" in ask_block else ask_block.get("close_dollars"))
    if bid is None or ask is None:
        return None
    return (bid + ask) // 2


#: A snapshot fetcher: ``(series_ticker, ticker, target_release_at_us) -> [candlestick dict, ...]``.
CandleFetcher = Callable[[str, str, int], list[dict[str, Any]]]


def build_ladder_rungs(
    kind: str, series_ticker: str, ticker_thresholds: dict[str, int], release_at_us: int, fetch_candles: CandleFetcher
) -> tuple[list[LadderRung], int]:
    """One snapshot mid per rung ticker (module docs); ``(rungs with a usable mid, latest candle end read)``."""
    rungs: list[LadderRung] = []
    latest_available_at = 0
    for ticker, threshold_e8 in ticker_thresholds.items():
        candles = fetch_candles(series_ticker, ticker, release_at_us)
        candle = select_snapshot_candle(candles, release_at_us)
        if candle is None:
            continue
        mid = candle_mid_e8(candle)
        if mid is None:
            continue
        rungs.append(LadderRung(threshold_e8, mid))
        latest_available_at = max(latest_available_at, candle["end_period_ts"] * 1_000_000)
    rungs.sort(key=lambda r: r.threshold_e8)
    return rungs, latest_available_at


def build_ladder_document(
    kind: str, event_ticker: str, reference: str, release_at_us: int, rungs: list[LadderRung], available_at_us: int
) -> dict[str, Any]:
    """One event's record (module docs); ``UNMEASURED`` with :data:`MIN_LADDER_RUNGS` unmet."""
    base = {
        "kind": kind, "kalshi_event_ticker": event_ticker, "reference": reference,
        "release_at_us": release_at_us, "unit": "PERCENT_E8" if kind != "NFP" else "THOUSANDS_JOBS_E8",
    }
    if len(rungs) < MIN_LADDER_RUNGS:
        return {**base, "status": "UNMEASURED", "exclusion_reason": "THIN_LADDER", "rungs_used": len(rungs)}
    survival = isotonic_nonincreasing([r.mid_e8 for r in rungs])
    mean, stdev = implied_moments([r.threshold_e8 for r in rungs], survival)
    if kind == "NFP":
        mean, stdev = mean // NFP_THRESHOLD_PER_UNIT, stdev // NFP_THRESHOLD_PER_UNIT
    return {
        **base, "status": "MEASURED", "exclusion_reason": None, "rungs_used": len(rungs), "units_rev": UNITS_REV,
        "available_at_us": available_at_us, "implied_mean_e8": mean, "implied_stdev_e8": stdev,
    }


def build_fomc_document(
    event_ticker: str, reference: str, release_at_us: int, mids_e8: dict[str, int], available_at_us: int
) -> dict[str, Any]:
    """One FOMC event's record from its outcome mids (module docs)."""
    base = {
        "kind": "FOMC", "kalshi_event_ticker": event_ticker, "reference": reference,
        "release_at_us": release_at_us, "unit": "BASIS_POINTS",
    }
    moments = fomc_implied_moments(mids_e8)
    if moments is None:
        return {**base, "status": "UNMEASURED", "exclusion_reason": "THIN_LADDER", "rungs_used": len(mids_e8)}
    mean, stdev = moments
    return {
        **base, "status": "MEASURED", "exclusion_reason": None, "rungs_used": len(mids_e8), "units_rev": UNITS_REV,
        "available_at_us": available_at_us, "implied_mean_e8": mean, "implied_stdev_e8": stdev,
    }


def upgrade_units(event: dict[str, Any]) -> dict[str, Any]:
    """A MEASURED event from before :data:`UNITS_REV` in the current units (FOMC bp → bp × E8, NFP jobs × E8 →
    thousands × E8); other kinds and current events are returned unchanged."""
    if event.get("units_rev") == UNITS_REV or event.get("status") != "MEASURED":
        return event
    scale = {"FOMC": (E8, 1), "NFP": (1, NFP_THRESHOLD_PER_UNIT)}.get(event["kind"], (1, 1))
    return {**event, "units_rev": UNITS_REV,
            **{k: event[k] * scale[0] // scale[1] for k in ("implied_mean_e8", "implied_stdev_e8") if event.get(k) is not None}}


def build_expectation_document(events: list[dict[str, Any]], excluded: list[dict[str, Any]]) -> dict[str, Any]:
    """The artifact document (events sorted by release instant, then kind)."""
    rows = sorted(events, key=lambda row: (row["release_at_us"], row["kind"]))
    return {"schema": SCHEMA, "rules": {
        "snapshot": "last hourly candle ending <= release_at - 1h (module docs SNAPSHOT_LEAD)",
        "min_ladder_rungs": MIN_LADDER_RUNGS, "fomc_bp_table": FOMC_BP_TABLE,
    }, "excluded": excluded, "events": rows}
