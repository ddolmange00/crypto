"""Time charter (ARCHITECTURE.md §5-3 · §5-5 tf_rank), stdlib only, integer µs UTC.

Python twin of ``rust/crypto-domain/src/time.rs``; both are pinned by
``rust/crypto-domain/tests/golden/time_v1.json`` (C20-08, byte difference 0).

- Every instant is an int of epoch microseconds (UTC); timezone text is only ``"UTC"`` / ``"+00:00"``.
- :func:`parse_epoch` refuses a raw integer that lands outside a plausibility window in its declared
  unit (T01: 1726963200 seconds read as milliseconds is 1970-01-20).
- A bar is ``[open, open + interval)``; W1 opens Monday 00:00 UTC, MO1 on the 1st (integer civil
  calendar, no ``datetime``).
- Historical ``available_at = open + interval + publish_lag`` and always ``available_at >= open +
  interval``; Binance ``closeTime`` (1 ms earlier) is never an ``available_at``.

Failures raise :class:`TimeError` whose ``kind`` names the Rust ``TimeError`` variant in snake case.
"""

from __future__ import annotations

TIME_CONTRACT_VERSION = "crypto.v3.time.v1"

I64_MIN = -(2**63)
I64_MAX = 2**63 - 1
MINUTE_US = 60_000_000
HOUR_US = 3_600_000_000
DAY_US = 86_400_000_000

#: Fixed bar interval (µs); MO1 is a calendar month (``None``).
TF_FIXED_INTERVAL_US: dict[str, int | None] = {
    "M1": MINUTE_US,
    "M5": 5 * MINUTE_US,
    "M15": 15 * MINUTE_US,
    "H1": HOUR_US,
    "H4": 4 * HOUR_US,
    "D1": DAY_US,
    "W1": 7 * DAY_US,
    "MO1": None,
}
#: §5-5 Bar order MO1 > W1 > D1 > 4H > 1H > 15m > 5m > 1m (higher timeframe first).
TF_RANK = {"MO1": 0, "W1": 1, "D1": 2, "H4": 3, "H1": 4, "M15": 5, "M5": 6, "M1": 7}

EPOCH_UNIT_US = {"SECONDS": 1_000_000, "MILLIS": 1_000, "MICROS": 1}
#: Venue market data window [2010-01-01, 2100-01-01) in µs. # unverified initial
MARKET_DATA_EPOCH_WINDOW = (1_262_304_000_000_000, 4_102_444_800_000_000)


class TimeError(ValueError):
    """A refused time value; ``kind`` = snake-case Rust ``TimeError`` variant."""

    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(f"{kind}: {detail}")
        self.kind = kind


def _check_i64(value: int) -> int:
    if not I64_MIN <= value <= I64_MAX:
        raise TimeError("overflow", "time arithmetic leaves the i64 range")
    return value


def _is_leap_year(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def _days_in_month(year: int, month: int) -> int:
    if month == 2:
        return 29 if _is_leap_year(year) else 28
    return 30 if month in (4, 6, 9, 11) else 31


def days_from_civil(year: int, month: int, day: int) -> int:
    """Days since 1970-01-01 of the proleptic Gregorian date; a non-existent day raises ``invalid_date``.

    Intermediate values are checked against i64 exactly where the Rust twin uses checked arithmetic.
    """
    _check_i64(year)
    if not 1 <= month <= 12 or not 1 <= day <= _days_in_month(year, month):
        raise TimeError("invalid_date", f"{year}-{month}-{day}")
    year = _check_i64(year - 1) if month <= 2 else year
    era = year // 400
    year_of_era = year % 400
    shifted_month = (month + 9) % 12
    day_of_year = (153 * shifted_month + 2) // 5 + day - 1
    day_of_era = year_of_era * 365 + year_of_era // 4 - year_of_era // 100 + day_of_year
    return _check_i64(_check_i64(_check_i64(era * 146_097) + day_of_era) - 719_468)


def civil_from_days(days: int) -> tuple[int, int, int]:
    """Inverse of :func:`days_from_civil`: ``(year, month, day)``."""
    _check_i64(days)
    shifted = _check_i64(days + 719_468)
    era = shifted // 146_097
    day_of_era = shifted - era * 146_097
    year_of_era = (day_of_era - day_of_era // 1_460 + day_of_era // 36_524 - day_of_era // 146_096) // 365
    day_of_year = day_of_era - (365 * year_of_era + year_of_era // 4 - year_of_era // 100)
    shifted_month = (5 * day_of_year + 2) // 153
    day = day_of_year - (153 * shifted_month + 2) // 5 + 1
    month = shifted_month + 3 if shifted_month < 10 else shifted_month - 9
    return year_of_era + era * 400 + (1 if month <= 2 else 0), month, day


def _interval(tf: str) -> int | None:
    if tf not in TF_FIXED_INTERVAL_US:
        raise ValueError(f"unknown timeframe {tf!r}")
    return TF_FIXED_INTERVAL_US[tf]


def bar_open(tf: str, at_us: int) -> int:
    """Open of the ``tf`` bar containing ``at_us``."""
    interval = _interval(tf)
    days = at_us // DAY_US
    if tf == "W1":
        return _check_i64((days - (days + 3) % 7) * DAY_US)
    if interval is not None:
        return _check_i64(at_us - at_us % interval)
    year, month, _ = civil_from_days(days)
    return _check_i64(days_from_civil(year, month, 1) * DAY_US)


def is_bar_open(tf: str, at_us: int) -> bool:
    return bar_open(tf, at_us) == at_us


def bar_close(tf: str, open_us: int) -> int:
    """Exclusive end of the ``tf`` bar opening at ``open_us`` (= the next bar's open)."""
    if not is_bar_open(tf, open_us):
        raise TimeError("misaligned", f"{open_us} is not a {tf} bar boundary")
    interval = _interval(tf)
    if interval is not None:
        return _check_i64(open_us + interval)
    year, month, _ = civil_from_days(open_us // DAY_US)
    next_year, next_month = (year + 1, 1) if month == 12 else (year, month + 1)
    return _check_i64(days_from_civil(next_year, next_month, 1) * DAY_US)


def parse_epoch(raw: int, unit: str, window: tuple[int, int] = MARKET_DATA_EPOCH_WINDOW) -> int:
    """Raw venue integer in ``unit`` (``SECONDS`` / ``MILLIS`` / ``MICROS``) → µs inside ``window``."""
    if unit not in EPOCH_UNIT_US:
        raise ValueError(f"unknown epoch unit {unit!r}")
    micros = _check_i64(raw * EPOCH_UNIT_US[unit])
    start, end = window
    if not start <= micros < end:
        raise TimeError("implausible", f"{raw} read as {unit} lies outside the plausible window")
    return micros


def normalize_tz(tz: str) -> str:
    """``"UTC"`` and ``"+00:00"`` → ``"UTC"``; anything else is refused."""
    if tz in ("UTC", "+00:00"):
        return "UTC"
    raise TimeError("unsupported_tz", repr(tz))


def bar_open_from_label(label_us: int, semantics: str, tf: str) -> int:
    """Bar open named by a ``START`` / ``END`` label (on a boundary); ``INSTANT`` is not a bar label."""
    if semantics == "START":
        if is_bar_open(tf, label_us):
            return label_us
        raise TimeError("misaligned", f"{label_us} is not a {tf} bar boundary")
    if semantics == "END":
        opened = bar_open(tf, _check_i64(label_us - 1))
        if bar_close(tf, opened) == label_us:
            return opened
        raise TimeError("misaligned", f"{label_us} is not a {tf} bar boundary")
    if semantics == "INSTANT":
        raise TimeError("not_a_bar_label", "INSTANT")
    raise ValueError(f"unknown label semantics {semantics!r}")


def historical_available_at(open_us: int, tf: str, publish_lag_us: int) -> int:
    """``open + interval + publish_lag`` (lag >= 0)."""
    if publish_lag_us < 0:
        raise TimeError("negative_lag", str(publish_lag_us))
    return _check_i64(bar_close(tf, open_us) + publish_lag_us)


def check_bar_available_at(open_us: int, tf: str, available_at_us: int) -> None:
    """Loader invariant ``available_at >= open + interval``."""
    close = bar_close(tf, open_us)
    if available_at_us < close:
        raise TimeError("available_before_close", f"{available_at_us} < {close}")
