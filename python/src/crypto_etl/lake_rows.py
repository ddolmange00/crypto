"""Source CSV rows → lake rows with the ``row_rules`` of the lake contracts (PLAN I21 C20-02).

Formats (one CSV member per source):

- ``binance_kline`` (Binance Vision ``klines``, USDⓈ-M): ``open_time(ms), open, high, low, close, volume,
  close_time(ms), quote_volume, count, taker_buy_volume, taker_buy_quote_volume, ignore`` → ``bars_1m``.
- ``binance_mark`` (Binance Vision ``markPriceKlines``): the same 12 columns → ``mark_1m``; the volume
  columns are not stored (``mark_ohlc.v1`` row rule) and ``mark_source`` = ``MARK_OFFICIAL``.
- ``kraken_ohlcvt`` (Kraken OHLCVT archive): ``timestamp(s), open, high, low, close, volume, trades`` →
  ``bars_1m`` with the Binance-only columns null.

A header row is accepted only as the first line and only when it equals the known Binance header
(seen 2026-09-24: ``BTCUSDT-1m-2026-07-30.csv`` carries one, ``BTCUSDT-1m-2021-08-01.csv`` does not);
anything else that is not a data row is a ``source_format`` violation. Timestamps go through
``parse_epoch`` in the declared unit (a file in another unit lands outside the plausible window and is
refused, T01). Every row gets revision 0 (historical staging carries first publications only).

Decimal text becomes e8 integers through ``parse_decimal_e8`` (a non-zero digit beyond 8 fractional digits
is refused, never rounded) with the one contract exception (``bar_ohlcv.v1`` row_rules): a Kraken
``volume`` whose text is the shortest float64 repr of itself is quantized half-even to 8 decimals when
``|text − quantized| ≤ |text| × 2^-40`` (exact ``Decimal`` arithmetic; the float is used only for the repr
test), counted in ``RowContext.counts[KRAKEN_VOLUME_QUANTIZED]``; any other long value is refused.

A violation carries its rule id, the exact failed condition (the contract's expression, e.g.
``taker_buy_volume_e8 <= volume_e8`` — what a ``config/v3/lake_source_defects.toml`` entry names), the
source, line, open_time and field names only — never a price or volume value, so a refusal inside a
locked window prints no locked data.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from typing import Any, Callable, Sequence

from crypto_contracts.num import NumError, parse_decimal_e8, parse_decimal_e8_i64
from crypto_contracts.timeutil import TimeError, parse_epoch

MARK_OFFICIAL = "MARK_OFFICIAL"
MARK_SOURCES = ("MARK_WS", "MARK_SAMPLED", MARK_OFFICIAL, "LAST_1M")
BINANCE_HEADER = (
    "open_time", "open", "high", "low", "close", "volume", "close_time", "quote_volume", "count",
    "taker_buy_volume", "taker_buy_quote_volume", "ignore",
)
#: Lake column order each format produces (checked against the contract at job start).
BAR_COLUMNS = (
    "open_time", "revision", "available_at", "open_e8", "high_e8", "low_e8", "close_e8", "volume_e8",
    "quote_volume_e8", "trade_count", "taker_buy_volume_e8", "taker_buy_quote_volume_e8",
)
MARK_COLUMNS = ("open_time", "revision", "available_at", "open_e8", "high_e8", "low_e8", "close_e8", "mark_source")
FORMAT_UNITS = {"binance_kline": "MILLIS", "binance_mark": "MILLIS", "kraken_ohlcvt": "SECONDS"}
FORMAT_COLUMNS = {"binance_kline": BAR_COLUMNS, "binance_mark": MARK_COLUMNS, "kraken_ohlcvt": BAR_COLUMNS}
DECIMAL128_LIMIT = 10**38
EXAMPLE_LIMIT = 10  # unverified initial: examples kept per refused job
STAGED_REVISION = 0
KRAKEN_VOLUME_QUANTIZED = "kraken_volume_quantized"
with localcontext() as _exact:
    _exact.prec = 100
    FLOAT_REPR_RELATIVE_BOUND = Decimal(1) / Decimal(2**40)  # 2^-40, exact: float64 summation error bound for up to 2^13 addends

RULE_FORMAT = "source_format"
RULE_TIME_UNIT = "source_time_unit"
RULE_DECIMAL = "exact_decimal"
RULE_MINUTE = "whole_minute"
RULE_CLOSE_TIME = "source_close_time"
RULE_COVERAGE = "source_coverage"
RULE_OHLC = "ohlc_order"
RULE_VOLUME = "volume_bounds"
RULE_SORT = "sort_unique"
RULE_AVAILABLE = "available_at"

CONDITION_MINUTE = "open_time % interval_us == 0"
CONDITION_OHLC = "0 < low_e8 <= min(open_e8, close_e8) and max(open_e8, close_e8) <= high_e8"
CONDITION_KRAKEN_VOLUME = "kraken volume: text == shortest float64 repr and |text - quantized| <= |text| * 2^-40"
#: Binance kline volume conditions in check order: the first one that fails is the row's condition.
_BINANCE_VOLUME_CONDITIONS: tuple[tuple[str, Callable[[int, int, int, int], bool], tuple[str, ...]], ...] = (
    ("volume_e8 >= 0", lambda volume, quote, base, quote_taker: volume >= 0, ("volume",)),
    ("quote_volume_e8 >= 0", lambda volume, quote, base, quote_taker: quote >= 0, ("quote_volume",)),
    ("taker_buy_volume_e8 >= 0", lambda volume, quote, base, quote_taker: base >= 0, ("taker_buy_volume",)),
    ("taker_buy_quote_volume_e8 >= 0", lambda volume, quote, base, quote_taker: quote_taker >= 0, ("taker_buy_quote_volume",)),
    ("taker_buy_volume_e8 <= volume_e8", lambda volume, quote, base, quote_taker: base <= volume, ("taker_buy_volume", "volume")),
    ("taker_buy_quote_volume_e8 <= quote_volume_e8", lambda volume, quote, base, quote_taker: quote_taker <= quote, ("taker_buy_quote_volume", "quote_volume")),
)


class RowRuleError(Exception):
    """One row breaks one rule; ``condition`` = the failed contract expression, ``fields`` = the columns (never values)."""

    def __init__(self, rule: str, fields: Sequence[str], open_time_us: int | None = None, condition: str | None = None) -> None:
        super().__init__(rule)
        self.rule = rule
        self.fields = tuple(fields)
        self.open_time_us = open_time_us
        self.condition = rule if condition is None else condition


@dataclass
class RowRuleReport:
    """Violation counts per rule and the first examples (value-free)."""

    counts: dict[str, int] = field(default_factory=dict)
    examples: list[dict[str, Any]] = field(default_factory=list)

    def record(self, error: RowRuleError, uri: str, line: int | None) -> None:
        self.counts[error.rule] = self.counts.get(error.rule, 0) + 1
        if len(self.examples) < EXAMPLE_LIMIT:
            self.examples.append(
                {"rule": error.rule, "condition": error.condition, "uri": uri, "line": line, "open_time_us": error.open_time_us, "fields": list(error.fields)}
            )

    @property
    def total(self) -> int:
        return sum(self.counts.values())


@dataclass(frozen=True)
class RowContext:
    """Per-source constants a row parser needs, and the job-wide ``counts`` (shared dict) it adds to."""

    interval_us: int
    publish_lag_us: int
    coverage_t0_us: int | None
    coverage_t1_us: int | None
    counts: dict[str, int] = field(default_factory=dict)


def is_binance_header(fields: Sequence[str]) -> bool:
    return tuple(fields) == BINANCE_HEADER


def _integer(text: str, name: str, open_time_us: int | None = None) -> int:
    if not text.isdigit():
        raise RowRuleError(RULE_FORMAT, [name], open_time_us)
    return int(text)


def _price(text: str, name: str, open_time_us: int) -> int:
    try:
        return parse_decimal_e8_i64(text)
    except NumError as error:
        raise RowRuleError(RULE_DECIMAL if error.kind != "invalid_decimal" else RULE_FORMAT, [name], open_time_us) from None


def _volume(text: str, name: str, open_time_us: int) -> int:
    try:
        value = parse_decimal_e8(text)
    except NumError as error:
        raise RowRuleError(RULE_DECIMAL if error.kind != "invalid_decimal" else RULE_FORMAT, [name], open_time_us) from None
    if not -DECIMAL128_LIMIT < value < DECIMAL128_LIMIT:
        raise RowRuleError(RULE_DECIMAL, [name], open_time_us)
    return value


def quantize_float_repr_e8(text: str) -> int | None:
    """e8 of a float64-repr decimal text quantized half-even, or None when the text is not the shortest repr
    of its float or the quantization moves it by more than ``|text| × 2^-40``."""
    try:
        if repr(float(text)) != text:
            return None
    except (ValueError, OverflowError):
        return None
    with localcontext() as exact:
        exact.prec = 200  # every operand here is a short decimal: no rounding at this precision
        value = Decimal(text)
        quantized = value.quantize(Decimal("1e-8"), rounding=ROUND_HALF_EVEN)
        if abs(value - quantized) > abs(value) * FLOAT_REPR_RELATIVE_BOUND:
            return None
        return int(quantized.scaleb(8))


def _kraken_volume(text: str, open_time_us: int, context: RowContext) -> int:
    try:
        return _volume(text, "volume", open_time_us)
    except RowRuleError as error:
        if error.rule != RULE_DECIMAL:
            raise
    value = quantize_float_repr_e8(text)
    if value is None or not -DECIMAL128_LIMIT < value < DECIMAL128_LIMIT:
        raise RowRuleError(RULE_DECIMAL, ["volume"], open_time_us, CONDITION_KRAKEN_VOLUME)
    context.counts[KRAKEN_VOLUME_QUANTIZED] = context.counts.get(KRAKEN_VOLUME_QUANTIZED, 0) + 1
    return value


def _open_time(text: str, unit: str, context: RowContext) -> int:
    raw = _integer(text, "open_time")
    try:
        open_time_us = parse_epoch(raw, unit)
    except TimeError:
        raise RowRuleError(RULE_TIME_UNIT, ["open_time"]) from None
    if open_time_us % context.interval_us:
        raise RowRuleError(RULE_MINUTE, ["open_time"], open_time_us, CONDITION_MINUTE)
    t0, t1 = context.coverage_t0_us, context.coverage_t1_us
    if (t0 is not None and open_time_us < t0) or (t1 is not None and open_time_us >= t1):
        raise RowRuleError(RULE_COVERAGE, ["open_time"], open_time_us)
    return open_time_us


def _ohlc(fields: Sequence[str], open_time_us: int) -> tuple[int, int, int, int]:
    open_e8, high_e8, low_e8, close_e8 = (_price(fields[index], name, open_time_us) for index, name in ((1, "open"), (2, "high"), (3, "low"), (4, "close")))
    if not (0 < low_e8 <= min(open_e8, close_e8) and max(open_e8, close_e8) <= high_e8):
        raise RowRuleError(RULE_OHLC, ["open", "high", "low", "close"], open_time_us, CONDITION_OHLC)
    return open_e8, high_e8, low_e8, close_e8


def _available_at(open_time_us: int, context: RowContext) -> int:
    available_at = open_time_us + context.interval_us + context.publish_lag_us
    if available_at < open_time_us + context.interval_us:
        raise RowRuleError(RULE_AVAILABLE, ["available_at"], open_time_us)
    return available_at


def _binance_open_time(fields: Sequence[str], context: RowContext) -> int:
    if len(fields) != len(BINANCE_HEADER):
        raise RowRuleError(RULE_FORMAT, [f"columns={len(fields)}"])
    open_time_us = _open_time(fields[0], "MILLIS", context)
    close_ms = _integer(fields[6], "close_time", open_time_us)
    if close_ms * 1_000 != open_time_us + context.interval_us - 1_000:
        raise RowRuleError(RULE_CLOSE_TIME, ["open_time", "close_time"], open_time_us)
    return open_time_us


def parse_binance_kline(fields: Sequence[str], context: RowContext) -> tuple[Any, ...]:
    """One ``klines`` CSV row → ``BAR_COLUMNS`` values."""
    open_time_us = _binance_open_time(fields, context)
    open_e8, high_e8, low_e8, close_e8 = _ohlc(fields, open_time_us)
    volume = _volume(fields[5], "volume", open_time_us)
    quote = _volume(fields[7], "quote_volume", open_time_us)
    count = _integer(fields[8], "count", open_time_us)
    taker_base = _volume(fields[9], "taker_buy_volume", open_time_us)
    taker_quote = _volume(fields[10], "taker_buy_quote_volume", open_time_us)
    for condition, holds, names in _BINANCE_VOLUME_CONDITIONS:
        if not holds(volume, quote, taker_base, taker_quote):
            raise RowRuleError(RULE_VOLUME, names, open_time_us, condition)
    available_at = _available_at(open_time_us, context)
    return (open_time_us, STAGED_REVISION, available_at, open_e8, high_e8, low_e8, close_e8, volume, quote, count, taker_base, taker_quote)


def parse_binance_mark(fields: Sequence[str], context: RowContext) -> tuple[Any, ...]:
    """One ``markPriceKlines`` CSV row → ``MARK_COLUMNS`` values (volume columns not read)."""
    open_time_us = _binance_open_time(fields, context)
    open_e8, high_e8, low_e8, close_e8 = _ohlc(fields, open_time_us)
    return (open_time_us, STAGED_REVISION, _available_at(open_time_us, context), open_e8, high_e8, low_e8, close_e8, MARK_OFFICIAL)


def parse_kraken_ohlcvt(fields: Sequence[str], context: RowContext) -> tuple[Any, ...]:
    """One Kraken OHLCVT CSV row → ``BAR_COLUMNS`` values (quote/taker columns null)."""
    if len(fields) != 7:
        raise RowRuleError(RULE_FORMAT, [f"columns={len(fields)}"])
    open_time_us = _open_time(fields[0], "SECONDS", context)
    open_e8, high_e8, low_e8, close_e8 = _ohlc(fields, open_time_us)
    volume = _kraken_volume(fields[5], open_time_us, context)
    trades = _integer(fields[6], "trades", open_time_us)
    if volume < 0:
        raise RowRuleError(RULE_VOLUME, ["volume"], open_time_us, "volume_e8 >= 0")
    return (open_time_us, STAGED_REVISION, _available_at(open_time_us, context), open_e8, high_e8, low_e8, close_e8, volume, None, trades, None, None)


def read_kraken_open_time(fields: Sequence[str]) -> int:
    """Only the timestamp of a Kraken row, in µs (the lock check runs before any price field is parsed)."""
    if len(fields) != 7:
        raise RowRuleError(RULE_FORMAT, [f"columns={len(fields)}"])
    raw = _integer(fields[0], "timestamp")
    try:
        return parse_epoch(raw, "SECONDS")
    except TimeError:
        raise RowRuleError(RULE_TIME_UNIT, ["timestamp"]) from None


FORMAT_PARSERS: dict[str, Callable[[Sequence[str], RowContext], tuple[Any, ...]]] = {
    "binance_kline": parse_binance_kline,
    "binance_mark": parse_binance_mark,
    "kraken_ohlcvt": parse_kraken_ohlcvt,
}
