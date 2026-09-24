"""C30-04 independent oracle parity (PLAN I23): ``crypto-runtime bars dump`` D1 · W1 · MO1 against Binance native klines,
and the ``map dump --members`` period levels against DuckDB SQL over the lake 1m.

**Bars** (series = symbol × tf): a derived bar pairs with the oracle bar of the same ``open_time_us``. Checked per pair:
the anchor (D1 00:00 UTC · W1 Monday 00:00 UTC · MO1 the 1st 00:00 UTC, stdlib calendar, independent of the kernel
time charter), ``close_time_us`` = next period open, OHLC exact on the e8 grid, volume exact (i128 e8). Oracle =
native ``1d`` / ``1w`` / ``1mo`` rows (``native``); a W1 · MO1 bar the native files lack is compared with the roll-up
of the native 1d rows of its period when every day is present and final (``rollup``, counted apart). Classes:

- ``oracle_inconsistent`` (W1 · MO1): the native bar differs from the roll-up of Binance's own 1d bars while the
  derived bar equals that roll-up (measured 2026-09-25: BTC W1 2023-08-14 and MO1 2023-08 volume) — listed, not a
  mismatch.
- ``mismatch`` = pairs with any field difference + anchor errors + ``derived_missing`` (a final oracle bar inside the
  dump span, lock-free, without a derived line).
- ``gapped`` · ``provisional``: derived GAPPED / PROVISIONAL bars — not compared (minutes incomplete or interval
  still open by definition).
- ``oracle_missing``: FINALIZED derived bar without a final oracle bar (unverified, listed).
- ``oracle_provisional`` · ``oracle_conflict``: oracle rows published before the bar closed / two different rows of
  one bar in the cache; excluded from comparison.
- ``locked``: periods touching a FINAL_LOCK window of the symbol are never compared; a derived bar there is also
  ``derived_in_lock`` (the kernel reader should have refused it).

**Period levels**: each distinct PERIOD_HIGH · PERIOD_LOW · PERIOD_CLOSE member (source, tf, formed_at) of the map
dump lines. Its [formed_at, available_at) must be one UTC day / Monday week / calendar month; the anchor is compared
with ``max(high_e8)`` / ``min(low_e8)`` / the last ``close_e8`` of the lake 1m rows of that period (DuckDB over the
read-only catalog VIEW, which already drops FINAL_LOCK rows; every period touching a lock is also removed in SQL
before any aggregate, so no value of a locked cell is computed here). A period whose lake rows are incomplete or carry
a revision > 0 is ``unverified``; a member whose period touches a lock is ``member_in_lock``; one key with two anchors
is a mismatch.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from crypto_etl.lake_locks import subtract_windows
from crypto_etl.sources.binance_oracle import OracleBar
from crypto_research.dumps import DumpBar, MapMember

TF_STREAMS = {"D1": "oracle_1d", "W1": "oracle_1w", "MO1": "oracle_1mo"}
PERIOD_SOURCES = {"PERIOD_HIGH": "HIGH", "PERIOD_LOW": "LOW", "PERIOD_CLOSE": "CENTER"}
CATALOG_VIEW = "binance_um_bars_1m"
EXAMPLE_LIMIT = 20  # unverified initial: examples kept per series in the report
MINUTE_US = 60_000_000
DAY_US = 86_400_000_000
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_FIELDS = ("close_time_us", "open_e8", "high_e8", "low_e8", "close_e8", "volume_e8")
_SQL_KEY = {
    "D1": f"(epoch_us(open_time) // {DAY_US}) * {DAY_US}",
    "W1": f"((epoch_us(open_time) // {DAY_US}) - ((epoch_us(open_time) // {DAY_US}) + 3) % 7) * {DAY_US}",  # Monday
    "MO1": "epoch_us(date_trunc('month', timezone('UTC', open_time)))",
}

Locks = Sequence[tuple[int, int | None]]


# ---------------------------------------------------------------- stdlib UTC calendar (independent of the kernel)


def _utc(value_us: int) -> datetime:
    return _EPOCH + timedelta(microseconds=value_us)


def _us(moment: datetime) -> int:
    return (moment - _EPOCH) // timedelta(microseconds=1)


def format_utc(value_us: int) -> str:
    return _utc(value_us).strftime("%Y-%m-%dT%H:%MZ")


def compute_period_open(tf: str, value_us: int) -> int:
    """Open of the D1 / W1 (Monday) / MO1 (1st) period that contains ``value_us`` (UTC)."""
    day = _utc(value_us).replace(hour=0, minute=0, second=0, microsecond=0)
    if tf == "D1":
        return _us(day)
    if tf == "W1":
        return _us(day - timedelta(days=day.weekday()))
    if tf == "MO1":
        return _us(day.replace(day=1))
    raise ValueError(f"{tf} is not D1, W1 or MO1")


def compute_period_close(tf: str, open_us: int) -> int:
    """Exclusive end of the period opening at ``open_us`` (= the next period open)."""
    if tf == "MO1":
        start = _utc(open_us)
        return _us((start.replace(day=28) + timedelta(days=4)).replace(day=1))
    return open_us + (7 * DAY_US if tf == "W1" else DAY_US)


def is_lock_touched(start_us: int, end_us: int, locks: Locks) -> bool:
    return subtract_windows(start_us, end_us, locks) != [(start_us, end_us)]


# ---------------------------------------------------------------- bars


@dataclass
class SeriesResult:
    """Counts of one (symbol, tf) bar series (module docs) and the first examples of each non-match."""

    symbol: str
    tf: str
    counts: dict[str, int] = field(default_factory=dict)
    examples: list[dict[str, Any]] = field(default_factory=list)

    def record(self, name: str, example: dict[str, Any] | None = None) -> None:
        self.counts[name] = self.counts.get(name, 0) + 1
        if example is not None and len(self.examples) < EXAMPLE_LIMIT:
            self.examples.append({"class": name, **example})

    @property
    def mismatch(self) -> int:
        return sum(self.counts.get(name, 0) for name in ("mismatch_native", "mismatch_rollup", "anchor_error", "derived_missing"))


def build_oracle_index(bars: Iterable[OracleBar]) -> tuple[dict[int, OracleBar], dict[str, int]]:
    """Final, unambiguous oracle bars by open time, and the provisional / conflicting bar counts."""
    rows: dict[int, list[OracleBar]] = {}
    for bar in bars:
        rows.setdefault(bar.open_time_us, []).append(bar)
    usable, counts = {}, {"oracle_provisional": 0, "oracle_conflict": 0}
    for open_us, group in rows.items():
        final = [bar for bar in group if bar.final]
        if not final:
            counts["oracle_provisional"] += 1
        elif len({tuple(getattr(bar, name) for name in _FIELDS) for bar in final}) > 1:
            counts["oracle_conflict"] += 1
        else:
            usable[open_us] = final[0]
    return usable, counts


def build_rollup(tf: str, open_us: int, days: dict[int, OracleBar]) -> OracleBar | None:
    """W1 / MO1 bar rolled up from native 1d bars, or None unless every day of the period is present and final."""
    close_us = compute_period_close(tf, open_us)
    parts = [days.get(day) for day in range(open_us, close_us, DAY_US)]
    if any(part is None for part in parts):
        return None
    return OracleBar(
        open_us, close_us, parts[0].open_e8, max(part.high_e8 for part in parts), min(part.low_e8 for part in parts), parts[-1].close_e8,
        sum(part.volume_e8 for part in parts), True, "1d_rollup",
    )


def _compute_diff(derived: DumpBar, oracle: OracleBar) -> dict[str, list[int | None]]:
    return {name: [getattr(derived, name), getattr(oracle, name)] for name in _FIELDS if getattr(derived, name) != getattr(oracle, name)}


def _resolve_latest_revisions(bars: Sequence[DumpBar], result: SeriesResult) -> dict[int, DumpBar]:
    latest: dict[int, DumpBar] = {}
    for bar in bars:
        if bar.open_time_us in latest:
            result.record("duplicate_lines")
        if bar.open_time_us not in latest or bar.revision > latest[bar.open_time_us].revision:
            latest[bar.open_time_us] = bar
    return latest


def compare_bar_series(symbol: str, tf: str, derived: Sequence[DumpBar], native: dict[int, OracleBar], days: dict[int, OracleBar], locks: Locks) -> SeriesResult:
    """Classify every derived bar and every final oracle bar of one series (module docs)."""
    result = SeriesResult(symbol, tf)
    latest = _resolve_latest_revisions(derived, result)
    for open_us, bar in sorted(latest.items()):
        example = {"open": format_utc(open_us)}
        close_us = compute_period_close(tf, open_us) if compute_period_open(tf, open_us) == open_us else None
        if close_us is None or bar.close_time_us != close_us:
            result.record("anchor_error", {**example, "close_time_us": bar.close_time_us, "expected_close_us": close_us})
            continue
        if is_lock_touched(open_us, close_us, locks):
            result.record("derived_in_lock", example)
            continue
        if bar.status != "FINALIZED":  # GAPPED · PROVISIONAL: not comparable, listed
            result.record(bar.status.lower(), {**example, "present_minutes": bar.present_minutes, "expected_minutes": bar.expected_minutes})
            continue
        oracle, source = native.get(open_us), "native"
        if oracle is None and tf != "D1":
            oracle, source = build_rollup(tf, open_us, days), "rollup"
        if oracle is None:
            result.record("oracle_missing", example)
            continue
        difference = _compute_diff(bar, oracle)
        result.record(f"compared_{source}")
        if difference and source == "native" and _is_oracle_inconsistent(tf, bar, oracle, days):
            result.record("oracle_inconsistent", {**example, "fields": difference, "oracle_key": oracle.key})
        elif difference:
            result.record(f"mismatch_{source}", {**example, "fields": difference, "oracle_key": oracle.key})
    _count_derived_missing(result, tf, latest, native, locks)
    return result


def _is_oracle_inconsistent(tf: str, derived: DumpBar, native: OracleBar, days: dict[int, OracleBar]) -> bool:
    """W1 / MO1 only: the native bar disagrees with the roll-up of Binance's own 1d bars and the derived bar equals
    that roll-up — the oracle contradicts itself, so the pair is listed apart instead of counted as a mismatch."""
    rolled = None if tf == "D1" else build_rollup(tf, native.open_time_us, days)
    return rolled is not None and bool(_compute_diff(native, rolled)) and not _compute_diff(derived, rolled)


def _count_derived_missing(result: SeriesResult, tf: str, latest: dict[int, DumpBar], native: dict[int, OracleBar], locks: Locks) -> None:
    if not latest:
        return
    span = (min(latest), max(bar.close_time_us for bar in latest.values()))
    for open_us, oracle in sorted(native.items()):
        if span[0] <= open_us and oracle.close_time_us <= span[1] and open_us not in latest:
            if is_lock_touched(open_us, oracle.close_time_us, locks):
                result.record("locked")
            else:
                result.record("derived_missing", {"open": format_utc(open_us), "oracle_key": oracle.key})


# ---------------------------------------------------------------- period levels


@dataclass
class PeriodMember:
    """One distinct period level (symbol, source, tf, formed_at) and every anchor / close the dump lines gave it."""

    symbol: str
    source: str
    tf: str
    formed_at_us: int
    kinds: set[str] = field(default_factory=set)
    anchors: set[int] = field(default_factory=set)
    available_at: set[int] = field(default_factory=set)


def collect_period_members(symbol: str, members: Iterable[MapMember], into: dict[tuple[str, str, str, int], PeriodMember]) -> None:
    """Adds the PERIOD_* members of one dump line to ``into`` (deduplicated across lines)."""
    for member in members:
        if member.source not in PERIOD_SOURCES:
            continue
        key = (symbol, member.source, member.tf, member.formed_at_us)
        entry = into.setdefault(key, PeriodMember(*key))
        entry.kinds.add(member.kind)
        entry.anchors.add(member.anchor_e8)
        entry.available_at.add(member.available_at_us)


def build_lock_exclusion(tf: str, locks: Locks) -> str:
    """SQL predicate dropping every row of a period that touches a lock (windows widened to whole periods)."""
    terms = []
    for start, end in locks:
        low = compute_period_open(tf, start)
        if end is None:
            terms.append(f"NOT (epoch_us(open_time) >= {low})")
        else:
            high = compute_period_close(tf, compute_period_open(tf, end - 1))
            terms.append(f"NOT (epoch_us(open_time) >= {low} AND epoch_us(open_time) < {high})")
    return " AND ".join(terms) if terms else "TRUE"


def read_period_rows(connection: Any, symbol: str, tf: str, locks: Locks) -> dict[int, tuple[int, int, int, int, int, int]]:
    """{period open: (rows, distinct minutes, high_e8, low_e8, last close_e8, max revision)} from the lake 1m."""
    sql = (
        f"SELECT {_SQL_KEY[tf]} AS period_us, count(*), count(DISTINCT epoch_us(open_time)), max(high_e8), min(low_e8), "
        f"arg_max(close_e8, open_time), max(revision) FROM {CATALOG_VIEW} WHERE symbol = ? AND {build_lock_exclusion(tf, locks)} GROUP BY 1"
    )
    return {int(row[0]): tuple(int(value) for value in row[1:]) for row in connection.execute(sql, [symbol]).fetchall()}


def _evaluate_member(member: PeriodMember, periods: dict[int, tuple[int, ...]], locks: Locks) -> tuple[str, dict[str, Any]]:
    """(class, example) of one period member: match · mismatch · unverified · member_in_lock."""
    example: dict[str, Any] = {"source": member.source, "tf": member.tf, "formed_at": format_utc(member.formed_at_us)}
    if member.tf not in _SQL_KEY or (member.source == "PERIOD_CLOSE" and member.tf == "D1"):
        return "mismatch", {**example, "reason": "no such canon period level (OBS-03 #3)"}
    close_us = compute_period_close(member.tf, member.formed_at_us)
    if compute_period_open(member.tf, member.formed_at_us) != member.formed_at_us or member.available_at != {close_us}:
        return "mismatch", {**example, "reason": "period boundaries", "available_at_us": sorted(member.available_at), "expected_close_us": close_us}
    if member.kinds != {PERIOD_SOURCES[member.source]} or len(member.anchors) != 1:
        return "mismatch", {**example, "reason": "kind / anchor not unique across lines", "kinds": sorted(member.kinds), "anchors_e8": sorted(member.anchors)}
    if is_lock_touched(member.formed_at_us, close_us, locks):
        return "member_in_lock", example
    row = periods.get(member.formed_at_us)
    expected_minutes = (close_us - member.formed_at_us) // MINUTE_US
    if row is None or row[1] != expected_minutes or row[0] != row[1] or row[5] != 0:
        reason = "no lake rows" if row is None else f"lake rows {row[0]} · minutes {row[1]}/{expected_minutes} · max revision {row[5]}"
        return "unverified", {**example, "reason": reason}
    sql_value = {"PERIOD_HIGH": row[2], "PERIOD_LOW": row[3], "PERIOD_CLOSE": row[4]}[member.source]
    anchor = next(iter(member.anchors))
    if anchor != sql_value:
        return "mismatch", {**example, "reason": "anchor", "anchor_e8": anchor, "sql_e8": sql_value}
    return "match", example


def compare_period_members(connection: Any, members: dict[tuple[str, str, str, int], PeriodMember], locks_by_symbol: dict[str, Locks]) -> dict[tuple[str, str, str], SeriesResult]:
    """Per (symbol, tf, source): compared / mismatch / unverified / member_in_lock with examples."""
    results: dict[tuple[str, str, str], SeriesResult] = {}
    cache: dict[tuple[str, str], dict[int, tuple[int, ...]]] = {}
    for key in sorted(members):
        member = members[key]
        locks = locks_by_symbol[member.symbol]
        if member.tf in _SQL_KEY and (member.symbol, member.tf) not in cache:
            cache[(member.symbol, member.tf)] = read_period_rows(connection, member.symbol, member.tf, locks)
        result = results.setdefault((member.symbol, member.tf, member.source), SeriesResult(member.symbol, f"{member.tf} {member.source}"))
        verdict, example = _evaluate_member(member, cache.get((member.symbol, member.tf), {}), locks)
        if verdict in ("match", "mismatch"):
            result.record("compared")
        result.record(verdict, None if verdict == "match" else example)
    return results


def compute_total_mismatch(bars: Iterable[SeriesResult], periods: Iterable[SeriesResult]) -> int:
    return sum(result.mismatch for result in bars) + sum(result.counts.get("mismatch", 0) for result in periods)
