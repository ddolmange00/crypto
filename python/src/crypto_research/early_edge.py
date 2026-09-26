"""C50-14 early economics report (PLAN I26, plan/scenario_first_v3.md §1-5): the card outcomes of
``crypto-runtime replay --stage scenario`` (map + LSM + ScenarioBook only; campaign and shadow 0).

Input = the replay JSONL: ``crypto.v3.scenario_replay.outcome.v1`` lines (one per card: creation facts, TRIGGERED
time, which of T1_near / E the confirmed 1m bars after TRIGGERED reached first, or TIMEOUT after the card's TTL
bars; OPEN = the data ended inside the horizon; NOT_TRIGGERED) and the ``.summary.v1`` line (window spans).

Per (symbol, sTF, alignment):

- ``n`` = TRIGGERED cards with a decided outcome (T1, E or TIMEOUT; OPEN is left out, never counted as a loss or a win);
- ``p̂`` = T1-first share of ``n`` with the Wilson 95 % interval (z = 1.959963984540054, the two-sided 97.5 % normal
  quantile); E-first share; TIMEOUT share;
- ``W̃`` = median ``net_room_r`` at creation of the ``n`` cards;
- cards per month = cards created / window months (window span from the summary, 30.436875-day months =
  365.2425 / 12, the Gregorian mean).

Continuation condition (pre-registered, C50-14): pool the WITH ∧ PRIMARY cards of every symbol and sTF;
``n ≥ 30 ∧ p̂ ≥ 1 / (1 + W̃) − 0.05`` → PASS; ``n ≥ 30`` and below → FAIL; ``n < 30`` → INSUFFICIENT (D-32 request).
Limits: a necessary-condition screen without fills, runner or cost path — not an M verdict.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

OUTCOME_SCHEMA = "crypto.v3.scenario_replay.outcome.v1"
SUMMARY_SCHEMA = "crypto.v3.scenario_replay.summary.v1"
DECIDED = ("T1", "E", "TIMEOUT")
WILSON_Z = 1.959963984540054
MIN_N = 30  # C50-14 pre-registered
MARGIN = 0.05  # C50-14 pre-registered
MONTH_DAYS = 365.2425 / 12
US_PER_DAY = 86_400_000_000


class EarlyEdgeError(ValueError):
    """The replay file is not a complete run (no summary line) or a line is malformed."""


@dataclass(frozen=True)
class CardOutcome:
    symbol: str
    stf: str
    alignment: str
    rank: str
    net_room_r: float
    outcome: str
    created_at_us: int


@dataclass(frozen=True)
class CellReport:
    symbol: str
    stf: str
    alignment: str
    cards: int
    triggered: int
    n: int
    t1: int
    e: int
    timeout: int
    open: int
    p_hat: float | None
    wilson_low: float | None
    wilson_high: float | None
    e_rate: float | None
    timeout_rate: float | None
    median_net_room_r: float | None
    cards_per_month: float | None


@dataclass(frozen=True)
class Verdict:
    n: int
    t1: int
    p_hat: float | None
    wilson_low: float | None
    wilson_high: float | None
    median_net_room_r: float | None
    threshold: float | None
    verdict: str


def iter_replay(path: Path) -> Iterator[dict[str, Any]]:
    with path.open(encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            try:
                yield json.loads(line)
            except json.JSONDecodeError as error:
                raise EarlyEdgeError(f"line {number}: {error}") from error


def load_replay(lines: Iterable[dict[str, Any]]) -> tuple[list[CardOutcome], dict[str, Any]]:
    """The outcome lines and the summary (last line); a file without a summary is incomplete."""
    outcomes: list[CardOutcome] = []
    summary: dict[str, Any] | None = None
    for line in lines:
        schema = line.get("schema")
        if schema == OUTCOME_SCHEMA:
            outcomes.append(
                CardOutcome(
                    symbol=line["symbol"],
                    stf=line["stf"],
                    alignment=line["alignment"],
                    rank=line["rank"],
                    net_room_r=line["net_room_r_e8"] / 1e8,
                    outcome=line["outcome"],
                    created_at_us=line["created_at_us"],
                )
            )
        elif schema == SUMMARY_SCHEMA:
            summary = line
    if summary is None:
        raise EarlyEdgeError("no summary line: the replay did not finish")
    return outcomes, summary


def wilson(successes: int, n: int, z: float = WILSON_Z) -> tuple[float, float]:
    """Wilson score interval of a binomial share (n > 0)."""
    p = successes / n
    denominator = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denominator
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominator
    return centre - half, centre + half


def window_months(summary: dict[str, Any]) -> dict[str, float]:
    """Months of data per symbol (sum of its windows)."""
    months: dict[str, float] = {}
    for window in summary.get("windows", []):
        span = (window["to_us"] - window["from_us"]) / US_PER_DAY / MONTH_DAYS
        months[window["symbol"]] = months.get(window["symbol"], 0.0) + span
    return months


def _shares(cards: list[CardOutcome]) -> tuple[int, int, int, int, int]:
    counts = {outcome: sum(1 for card in cards if card.outcome == outcome) for outcome in (*DECIDED, "OPEN")}
    n = sum(counts[outcome] for outcome in DECIDED)
    return n, counts["T1"], counts["E"], counts["TIMEOUT"], counts["OPEN"]


def build_cells(outcomes: list[CardOutcome], summary: dict[str, Any]) -> list[CellReport]:
    months = window_months(summary)
    keys = sorted({(card.symbol, card.stf, card.alignment) for card in outcomes})
    cells = []
    for symbol, stf, alignment in keys:
        cards = [c for c in outcomes if (c.symbol, c.stf, c.alignment) == (symbol, stf, alignment)]
        n, t1, e, timeout, open_ = _shares(cards)
        decided = [card for card in cards if card.outcome in DECIDED]
        low, high = wilson(t1, n) if n else (None, None)
        span = months.get(symbol)
        cells.append(
            CellReport(
                symbol=symbol,
                stf=stf,
                alignment=alignment,
                cards=len(cards),
                triggered=sum(1 for card in cards if card.outcome != "NOT_TRIGGERED"),
                n=n,
                t1=t1,
                e=e,
                timeout=timeout,
                open=open_,
                p_hat=t1 / n if n else None,
                wilson_low=low,
                wilson_high=high,
                e_rate=e / n if n else None,
                timeout_rate=timeout / n if n else None,
                median_net_room_r=statistics.median(c.net_room_r for c in decided) if decided else None,
                cards_per_month=len(cards) / span if span else None,
            )
        )
    return cells


def evaluate_continuation(outcomes: list[CardOutcome]) -> Verdict:
    """The pre-registered C50-14 condition over WITH ∧ PRIMARY cards pooled."""
    pool = [card for card in outcomes if card.alignment == "WITH" and card.rank == "PRIMARY"]
    n, t1, _, _, _ = _shares(pool)
    decided = [card for card in pool if card.outcome in DECIDED]
    if n == 0:
        return Verdict(0, 0, None, None, None, None, None, "INSUFFICIENT")
    p_hat = t1 / n
    low, high = wilson(t1, n)
    median = statistics.median(card.net_room_r for card in decided)
    threshold = 1 / (1 + median) - MARGIN if median > -1 else None
    if n < MIN_N:
        verdict = "INSUFFICIENT"
    elif threshold is not None and p_hat >= threshold:
        verdict = "PASS"
    else:
        verdict = "FAIL"
    return Verdict(n, t1, p_hat, low, high, median, threshold, verdict)


def _fmt(value: float | None, digits: int = 3) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def render_markdown(cells: list[CellReport], verdict: Verdict) -> str:
    rows = [
        "| symbol | sTF | alignment | cards | n | T1 p̂ [Wilson 95%] | E | TIMEOUT | OPEN | W̃ | cards/month |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for cell in cells:
        interval = f"{_fmt(cell.p_hat)} [{_fmt(cell.wilson_low)}, {_fmt(cell.wilson_high)}]"
        rows.append(
            f"| {cell.symbol} | {cell.stf} | {cell.alignment} | {cell.cards} | {cell.n} | {interval} | "
            f"{_fmt(cell.e_rate)} | {_fmt(cell.timeout_rate)} | {cell.open} | {_fmt(cell.median_net_room_r)} | "
            f"{_fmt(cell.cards_per_month, 2)} |"
        )
    rows.append("")
    rows.append(
        f"WITH ∧ PRIMARY pooled: n = {verdict.n}, T1 = {verdict.t1}, p̂ = {_fmt(verdict.p_hat)} "
        f"[{_fmt(verdict.wilson_low)}, {_fmt(verdict.wilson_high)}], W̃ = {_fmt(verdict.median_net_room_r)}, "
        f"threshold 1/(1+W̃) − {MARGIN} = {_fmt(verdict.threshold)} → **{verdict.verdict}**"
    )
    return "\n".join(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("replay", type=Path, help="crypto-runtime replay --stage scenario JSONL")
    parser.add_argument("--json", type=Path, help="also write the report as JSON")
    args = parser.parse_args(argv)
    try:
        outcomes, summary = load_replay(iter_replay(args.replay))
    except EarlyEdgeError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    cells = build_cells(outcomes, summary)
    verdict = evaluate_continuation(outcomes)
    print(render_markdown(cells, verdict))
    if args.json:
        report = {
            "manifest_hash": summary.get("manifest_hash"),
            "config_hash": summary.get("config_hash"),
            "cells": [asdict(cell) for cell in cells],
            "continuation": asdict(verdict),
        }
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
