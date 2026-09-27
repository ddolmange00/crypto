"""Context source rows → lake rows (PLAN I38-a · I38-b): Binance Vision ``fundingRate`` · ``metrics`` · ``aggTrades``.

Formats (one CSV member per source; the Rust row rules of each lake schema are the contract):

- ``binance_funding`` (``fundingRate`` monthly): ``calc_time(ms), funding_interval_hours, last_funding_rate`` →
  ``funding_1m`` (``funding_rate.v1``). ``open_time = floor_minute(funding_time − 1 µs)``: the row labels the 1m bar
  that closes at or after the settlement, so ``available_at = open_time + 1m + publish_lag`` is never before it. A
  monthly file's coverage is therefore shifted one minute earlier (``[month − 1m, next month − 1m)``, see
  :func:`funding_coverage`): a settlement at 00:00:00.000 of a month is labelled 23:59 of the previous day.
- ``binance_metrics`` (``metrics`` daily): ``create_time`` ("YYYY-MM-DD HH:MM:SS" UTC, the 5m snapshot instant),
  symbol, …, ``sum_toptrader_long_short_ratio`` (top-trader position ratio), ``count_long_short_ratio`` (global
  account ratio), … → ``positioning_1m`` (``positioning.v1``); only the two ratios the kernel reads are kept (N1).
  The archive's rows are not in time order (seen 2026-09-27: ``BTCUSDT-metrics-2026-05-25.csv`` 288 rows shuffled), so
  a daily member is folded whole and sorted; an exact duplicate row is kept once (``METRICS_DUPLICATE_ROWS``), two
  different rows of one snapshot refuse the job (``sort_unique``). Older files (measured 2026-09-27 over 7,006 daily
  files, 2,017,051 rows of the five symbols 2021-07 … 2026-05) carry the ratios as float reprs of up to 16 decimals
  (e.g. ``2.6716341212744092``): a ratio is a statistic, so it is rounded half-even to the e8 of ``Rate``
  (``METRICS_RATIO_QUANTIZED``; exact decimals pass unchanged). A row without one of the two ratios (empty or ``""``,
  2021-12 … 2023-11 files), off the 5m grid (7 rows ``HH:MM:01~03``, 2024-04-02/03) or outside its file's UTC day
  (``SOLUSDT-metrics-2024-04-02.csv`` holds a ``2024-04-03 00:00:00`` row whose values differ from the 04-03 file's own
  row: the day's file owns its snapshots) is no snapshot of this table: not emitted, counted
  (``METRICS_ROWS_WITHOUT_RATIO`` · ``METRICS_ROWS_OFF_GRID`` · ``METRICS_ROWS_OUTSIDE_DAY``), so it reads as an older
  last snapshot.
- ``binance_metrics_oi`` (the same ``metrics`` daily files, PLAN I38-b): ``create_time`` and ``sum_open_interest`` (base
  asset open interest, the value REST ``/futures/data/openInterestHist`` serves as ``sumOpenInterest`` for the snapshot)
  → ``open_interest_hist_1m`` (``open_interest_hist.v1``), read by the liquidation map (map producer 7). Same grid, day
  and duplicate rules as ``binance_metrics``. The archive writes the quantity with 16 decimals
  (``112026.1090000000000000``); a value exact at e8 passes unchanged, a non-zero digit beyond e8 is rounded half-even
  and counted (``METRICS_OI_QUANTIZED``, none seen on the sampled files); a row without it (empty or ``""``) is not
  emitted and counted (``METRICS_ROWS_WITHOUT_OI``).
- ``binance_aggtrades`` (``aggTrades`` monthly/daily): aggregate trades folded per 1m of ``transact_time`` →
  ``trades_1m`` (``agg_trade_flow.v1``): taker buy = ``is_buyer_maker`` false, sell = true, count and first/last
  ``agg_trade_id``. Read with the pyarrow CSV reader (decimal128(38, 8) quantities: a quantity with a non-zero digit
  beyond 8 decimals is refused by the cast, never rounded). A minute whose ids are not contiguous
  (``last − first + 1 ≠ count``) is never emitted (``agg_trade_flow.v1`` row rule) and is counted in
  ``RowContext.counts[TRADE_MINUTES_ID_HOLE]`` so the job report shows it.

``PUBLISH_LAGS`` evidence (one value per series for the life of the lake, manifest rule): see each entry.
"""

from __future__ import annotations

import io
from datetime import datetime, timezone
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation, localcontext
from typing import Any, BinaryIO, Callable, Iterator, Sequence

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pa_csv

from crypto_contracts.num import NumError, parse_decimal_e8_i64
from crypto_contracts.timeutil import TimeError, parse_epoch
from crypto_etl import lake_rows
from crypto_etl.lake_rows import RULE_COVERAGE, RULE_DECIMAL, RULE_FORMAT, RULE_SORT, RULE_TIME_UNIT, STAGED_REVISION, RowContext, RowRuleError

MINUTE_US = 60_000_000
FIVE_MINUTES_US = 5 * MINUTE_US
TRADE_MINUTES_ID_HOLE = "trade_minutes_id_hole"
METRICS_DUPLICATE_ROWS = "metrics_duplicate_rows"
METRICS_RATIO_QUANTIZED = "metrics_ratio_quantized"
METRICS_ROWS_WITHOUT_RATIO = "metrics_rows_without_ratio"
METRICS_ROWS_OFF_GRID = "metrics_rows_off_grid"
METRICS_ROWS_OUTSIDE_DAY = "metrics_rows_outside_day"
METRICS_ROWS_WITHOUT_OI = "metrics_rows_without_oi"
METRICS_OI_QUANTIZED = "metrics_oi_quantized"
CSV_LINE_END = "\r\n"
RULE_INTERVAL_HOURS = "funding_interval_hours"
RULE_RATIO = "ratio_positive"

FUNDING_HEADER = ("calc_time", "funding_interval_hours", "last_funding_rate")
METRICS_HEADER = (
    "create_time", "symbol", "sum_open_interest", "sum_open_interest_value", "count_toptrader_long_short_ratio",
    "sum_toptrader_long_short_ratio", "count_long_short_ratio", "sum_taker_long_short_vol_ratio",
)
AGGTRADES_HEADER = ("agg_trade_id", "price", "quantity", "first_trade_id", "last_trade_id", "transact_time", "is_buyer_maker")
FUNDING_COLUMNS = ("open_time", "revision", "available_at", "funding_time", "funding_interval_hours", "funding_rate_e8")
POSITIONING_COLUMNS = ("open_time", "revision", "available_at", "global_long_short_ratio_e8", "top_position_long_short_ratio_e8")
OPEN_INTEREST_HIST_COLUMNS = ("open_time", "revision", "available_at", "sum_open_interest_e8")
TRADE_COLUMNS = (
    "open_time", "revision", "available_at", "taker_buy_volume_e8", "taker_sell_volume_e8", "cvd_e8", "agg_trade_count",
    "first_agg_trade_id", "last_agg_trade_id",
)

_FUTURES_DOC = "https://developers.binance.com/docs/derivatives/usds-margined-futures/websocket-market-streams"
#: (venue, stream) → (publish_lag_us, evidence) of the context streams (merged into ``lake_staging.PUBLISH_LAGS``).
CONTEXT_PUBLISH_LAGS: dict[tuple[str, str], tuple[int, str]] = {
    ("binance_um", "trades_1m"): (
        100_000,
        f"{_FUTURES_DOC}/Aggregate-Trade-Streams 'Update Speed: 100ms' = the last aggregate trade of a minute is pushed at "
        "most one update period after the minute closes; the archive carries no receipt time (ARCHITECTURE.md §3-10 H1 mask "
        "'aggTrades 수신시각: MISSING'), so available_at = close + 100 ms",
    ),
    ("binance_um", "funding_1m"): (
        3_000_000,
        f"{_FUTURES_DOC}/Mark-Price-Stream 'Mark price and funding rate for all symbols pushed every 3 seconds or every "
        "second' = the settled rate is visible at most one 3000 ms period after the settlement; no /fapi/v1/fundingRate "
        "publish latency is documented. The row labels the 1m bar closing at or after the settlement",
    ),
    ("binance_um", "positioning_1m"): (
        240_000_000,
        "own measurement 2026-09-27 (public GET /futures/data/globalLongShortAccountRatio period=5m, polled around two 5m "
        "boundaries): the row labelled T appeared between T+5 s and T+26 s (05:50) and at T+70 s (05:55); no latency is "
        "documented. Conservative: available one full 5m period after the snapshot (open_time + 60 s + 240 s)",
    ),
    ("binance_um", "open_interest_hist_1m"): (
        240_000_000,
        "the same metrics snapshot as positioning_1m (one /futures/data 5m snapshot family; PLAN I38-b): own measurement "
        "2026-09-27 of /futures/data/globalLongShortAccountRatio period=5m, the row labelled T appeared between T+5 s and "
        "T+70 s; no latency is documented. Conservative: available one full 5m period after the snapshot "
        "(open_time + 60 s + 240 s)",
    ),
}
CONTEXT_FORMAT_UNITS = {"binance_funding": "MILLIS", "binance_metrics": "MILLIS", "binance_metrics_oi": "MILLIS", "binance_aggtrades": "MILLIS"}
CONTEXT_FORMAT_COLUMNS = {
    "binance_funding": FUNDING_COLUMNS, "binance_metrics": POSITIONING_COLUMNS, "binance_metrics_oi": OPEN_INTEREST_HIST_COLUMNS,
    "binance_aggtrades": TRADE_COLUMNS,
}
#: The header row each format may carry as its first line (archives from some dates omit it).
FORMAT_HEADERS = {
    "binance_kline": lake_rows.BINANCE_HEADER, "binance_mark": lake_rows.BINANCE_HEADER, "binance_funding": FUNDING_HEADER,
    "binance_metrics": METRICS_HEADER, "binance_metrics_oi": METRICS_HEADER,
}


def funding_coverage(t0_us: int, t1_us: int) -> tuple[int, int]:
    """Coverage of a ``fundingRate`` file of ``[t0, t1)``: labels sit one minute before the settlement (module docs)."""
    return t0_us - MINUTE_US, t1_us - MINUTE_US


def _decimal_i64(text: str, name: str, open_time_us: int | None) -> int:
    try:
        return parse_decimal_e8_i64(text)
    except NumError as error:
        raise RowRuleError(RULE_DECIMAL if error.kind != "invalid_decimal" else RULE_FORMAT, [name], open_time_us) from None


def _inside(open_time_us: int, context: RowContext, name: str) -> None:
    t0, t1 = context.coverage_t0_us, context.coverage_t1_us
    if (t0 is not None and open_time_us < t0) or (t1 is not None and open_time_us >= t1):
        raise RowRuleError(RULE_COVERAGE, [name], open_time_us)


def parse_binance_funding(fields: Sequence[str], context: RowContext) -> tuple[Any, ...]:
    """One ``fundingRate`` CSV row → ``FUNDING_COLUMNS`` values (module docs)."""
    if len(fields) != len(FUNDING_HEADER) or not fields[0].isdigit() or not fields[1].isdigit():
        raise RowRuleError(RULE_FORMAT, [f"columns={len(fields)}"])
    try:
        funding_time_us = parse_epoch(int(fields[0]), "MILLIS")
    except TimeError:
        raise RowRuleError(RULE_TIME_UNIT, ["calc_time"]) from None
    open_time_us = (funding_time_us - 1) // MINUTE_US * MINUTE_US
    _inside(open_time_us, context, "calc_time")
    hours = int(fields[1])
    if not 1 <= hours <= 24:
        raise RowRuleError(RULE_INTERVAL_HOURS, ["funding_interval_hours"], open_time_us, "1 <= funding_interval_hours <= 24")
    rate = _decimal_i64(fields[2], "last_funding_rate", open_time_us)
    available_at = open_time_us + context.interval_us + context.publish_lag_us
    return (open_time_us, STAGED_REVISION, available_at, funding_time_us, hours, rate)


def _parse_utc_seconds(text: str) -> int:
    try:
        stamp = datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        raise RowRuleError(RULE_FORMAT, ["create_time"]) from None
    return parse_epoch(int(stamp.timestamp()) * 1_000, "MILLIS")


def _count(context: RowContext, key: str) -> None:
    context.counts[key] = context.counts.get(key, 0) + 1


def _ratio_e8(text: str, name: str, open_time_us: int, context: RowContext) -> int:
    """A long/short ratio (a statistic, not a price) → e8: exact when it has ≤ 8 decimals, else the older archive's
    float repr rounded half-even to e8 and counted (module docs)."""
    try:
        return parse_decimal_e8_i64(text)
    except NumError as error:
        if error.kind == "invalid_decimal":
            raise RowRuleError(RULE_FORMAT, [name], open_time_us) from None
    try:
        with localcontext() as exact:
            exact.prec = 60
            value = int(Decimal(text).quantize(Decimal("1e-8"), rounding=ROUND_HALF_EVEN).scaleb(8))
    except (InvalidOperation, ValueError):
        raise RowRuleError(RULE_DECIMAL, [name], open_time_us) from None
    _count(context, METRICS_RATIO_QUANTIZED)
    return value


def _metrics_snapshot_time(fields: Sequence[str], context: RowContext) -> int | None:
    """The 5m snapshot instant of one ``metrics`` row inside its file's day, or ``None`` (counted, module docs)."""
    if len(fields) != len(METRICS_HEADER):
        raise RowRuleError(RULE_FORMAT, [f"columns={len(fields)}"])
    open_time_us = _parse_utc_seconds(fields[0])
    if open_time_us % FIVE_MINUTES_US:
        _count(context, METRICS_ROWS_OFF_GRID)
        return None
    t0, t1 = context.coverage_t0_us, context.coverage_t1_us
    if (t0 is not None and open_time_us < t0) or (t1 is not None and open_time_us >= t1):
        _count(context, METRICS_ROWS_OUTSIDE_DAY)
        return None
    return open_time_us


def parse_binance_metrics(fields: Sequence[str], context: RowContext) -> tuple[Any, ...] | None:
    """One ``metrics`` CSV row → ``POSITIONING_COLUMNS`` values, or ``None`` for a row that is not a two-ratio snapshot on
    the 5m grid (counted, module docs)."""
    open_time_us = _metrics_snapshot_time(fields, context)
    if open_time_us is None:
        return None
    if any(fields[index] in ("", '""') for index in (5, 6)):
        _count(context, METRICS_ROWS_WITHOUT_RATIO)
        return None
    top = _ratio_e8(fields[5], "sum_toptrader_long_short_ratio", open_time_us, context)
    crowd = _ratio_e8(fields[6], "count_long_short_ratio", open_time_us, context)
    if top <= 0 or crowd <= 0:
        raise RowRuleError(RULE_RATIO, ["count_long_short_ratio", "sum_toptrader_long_short_ratio"], open_time_us, "ratios > 0")
    available_at = open_time_us + context.interval_us + context.publish_lag_us
    return (open_time_us, STAGED_REVISION, available_at, crowd, top)


def _quantity_e8(text: str, name: str, open_time_us: int, context: RowContext) -> int:
    """A base-asset quantity → e8: exact when every digit beyond e8 is zero, else rounded half-even and counted."""
    try:
        with localcontext() as exact:
            exact.prec = 60
            value = Decimal(text)
            scaled = value.scaleb(8)
            if scaled == scaled.to_integral_value():
                return int(scaled)
            rounded = int(value.quantize(Decimal("1e-8"), rounding=ROUND_HALF_EVEN).scaleb(8))
    except (InvalidOperation, ValueError):
        raise RowRuleError(RULE_FORMAT, [name], open_time_us) from None
    _count(context, METRICS_OI_QUANTIZED)
    return rounded


def parse_binance_metrics_oi(fields: Sequence[str], context: RowContext) -> tuple[Any, ...] | None:
    """One ``metrics`` CSV row → ``OPEN_INTEREST_HIST_COLUMNS`` values, or ``None`` (counted, module docs)."""
    open_time_us = _metrics_snapshot_time(fields, context)
    if open_time_us is None:
        return None
    if fields[2] in ("", '""'):
        _count(context, METRICS_ROWS_WITHOUT_OI)
        return None
    open_interest = _quantity_e8(fields[2], "sum_open_interest", open_time_us, context)
    if open_interest < 0:
        raise RowRuleError(RULE_FORMAT, ["sum_open_interest"], open_time_us, "sum_open_interest >= 0")
    available_at = open_time_us + context.interval_us + context.publish_lag_us
    return (open_time_us, STAGED_REVISION, available_at, open_interest)


CONTEXT_FORMAT_PARSERS: dict[str, Callable[[Sequence[str], RowContext], tuple[Any, ...]]] = {
    "binance_funding": parse_binance_funding,
    "binance_metrics": parse_binance_metrics,
    "binance_metrics_oi": parse_binance_metrics_oi,
}


def _unscaled(value: Any) -> int:
    """e8 integer of a decimal128(38, 8) Python value (exact)."""
    return int(value.scaleb(8))


def _read_aggtrade_batches(member: BinaryIO) -> Iterator[pa.RecordBatch]:
    head = member.peek(64)[:64] if hasattr(member, "peek") else b""
    has_header = head.startswith(b"agg_trade_id")
    read = pa_csv.ReadOptions(block_size=1 << 24, column_names=None if has_header else list(AGGTRADES_HEADER))
    convert = pa_csv.ConvertOptions(
        column_types={"agg_trade_id": pa.int64(), "quantity": pa.decimal128(38, 8), "transact_time": pa.int64(), "is_buyer_maker": pa.bool_()},
        include_columns=["agg_trade_id", "quantity", "transact_time", "is_buyer_maker"],
    )
    try:
        yield from pa_csv.open_csv(member, read_options=read, convert_options=convert)
    except (pa.ArrowInvalid, pa.ArrowTypeError) as error:
        raise RowRuleError(RULE_FORMAT if "Rescal" not in str(error) else RULE_DECIMAL, ["quantity/agg_trade_id/transact_time"], None, str(error)[:120]) from None


def _fold_batch(batch: pa.RecordBatch, minutes: dict[int, list[int]]) -> None:
    table = pa.Table.from_batches([batch])
    times = table["transact_time"]
    low, high = pc.min(times).as_py(), pc.max(times).as_py()
    for raw in (low, high):
        try:
            parse_epoch(raw, "MILLIS")
        except TimeError:
            raise RowRuleError(RULE_TIME_UNIT, ["transact_time"]) from None
    table = table.append_column("minute", pc.divide(times, pa.scalar(60_000, pa.int64())))
    grouped = table.group_by(["minute", "is_buyer_maker"]).aggregate(
        [("quantity", "sum"), ("agg_trade_id", "min"), ("agg_trade_id", "max"), ("agg_trade_id", "count")]
    )
    for row in grouped.to_pylist():
        slot = minutes.setdefault(row["minute"], [0, 0, 0, row["agg_trade_id_min"], row["agg_trade_id_max"]])
        slot[1 if row["is_buyer_maker"] else 0] += _unscaled(row["quantity_sum"])
        slot[2] += row["agg_trade_id_count"]
        slot[3] = min(slot[3], row["agg_trade_id_min"])
        slot[4] = max(slot[4], row["agg_trade_id_max"])


def fold_aggtrades(member: BinaryIO, context: RowContext) -> Iterator[tuple[Any, ...]]:
    """The ``trades_1m`` rows of one ``aggTrades`` CSV member, minute order (module docs)."""
    minutes: dict[int, list[int]] = {}
    for batch in _read_aggtrade_batches(member):
        _fold_batch(batch, minutes)
    for minute in sorted(minutes):
        buy, sell, count, first, last = minutes[minute]
        open_time_us = minute * MINUTE_US
        _inside(open_time_us, context, "transact_time")
        if last - first + 1 != count:
            context.counts[TRADE_MINUTES_ID_HOLE] = context.counts.get(TRADE_MINUTES_ID_HOLE, 0) + 1
            continue
        available_at = open_time_us + context.interval_us + context.publish_lag_us
        yield (open_time_us, STAGED_REVISION, available_at, buy, sell, buy - sell, count, first, last)


def _fold_metrics_with(
    member: BinaryIO, context: RowContext, parse: Callable[[Sequence[str], RowContext], tuple[Any, ...] | None]
) -> Iterator[tuple[Any, ...]]:
    rows: dict[int, tuple[Any, ...]] = {}
    for number, line in enumerate(io.TextIOWrapper(member, encoding="ascii", newline=""), start=1):
        fields = line.rstrip(CSV_LINE_END).split(",")
        if number == 1 and tuple(fields) == METRICS_HEADER:
            continue
        row = parse(fields, context)
        if row is None:
            continue
        held = rows.get(row[0])
        if held is not None and held != row:
            raise RowRuleError(RULE_SORT, ["create_time"], row[0], "one row per snapshot (different duplicate)")
        if held is not None:
            context.counts[METRICS_DUPLICATE_ROWS] = context.counts.get(METRICS_DUPLICATE_ROWS, 0) + 1
        rows[row[0]] = row
    for open_time_us in sorted(rows):
        yield rows[open_time_us]


def fold_metrics(member: BinaryIO, context: RowContext) -> Iterator[tuple[Any, ...]]:
    """The ``positioning_1m`` rows of one ``metrics`` member in time order (module docs: the archive is unsorted)."""
    return _fold_metrics_with(member, context, parse_binance_metrics)


def fold_metrics_oi(member: BinaryIO, context: RowContext) -> Iterator[tuple[Any, ...]]:
    """The ``open_interest_hist_1m`` rows of one ``metrics`` member in time order (same rules as :func:`fold_metrics`)."""
    return _fold_metrics_with(member, context, parse_binance_metrics_oi)


#: Job report counters of the context formats (``lake_staging`` job outcome).
CONTEXT_COUNTS = (
    TRADE_MINUTES_ID_HOLE, METRICS_DUPLICATE_ROWS, METRICS_RATIO_QUANTIZED, METRICS_ROWS_WITHOUT_RATIO, METRICS_ROWS_OFF_GRID,
    METRICS_ROWS_OUTSIDE_DAY, METRICS_ROWS_WITHOUT_OI, METRICS_OI_QUANTIZED,
)

#: Formats whose rows are folded from the whole member (not one row per CSV line).
CONTEXT_AGGREGATORS: dict[str, Callable[[BinaryIO, RowContext], Iterator[tuple[Any, ...]]]] = {
    "binance_aggtrades": fold_aggtrades,
    "binance_metrics": fold_metrics,
    "binance_metrics_oi": fold_metrics_oi,
}
FORMAT_PARSERS = {**lake_rows.FORMAT_PARSERS, **CONTEXT_FORMAT_PARSERS}
FORMAT_COLUMNS = {**lake_rows.FORMAT_COLUMNS, **CONTEXT_FORMAT_COLUMNS}
FORMAT_UNITS = {**lake_rows.FORMAT_UNITS, **CONTEXT_FORMAT_UNITS}


def is_format_header(csv_format: str, fields: Sequence[str]) -> bool:
    """The first line equals the known header of ``csv_format`` (a data row never does)."""
    return tuple(fields) == FORMAT_HEADERS.get(csv_format)
