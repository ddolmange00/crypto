"""Fixed-point numeric contract (ARCHITECTURE.md §5-1 · §5-2), stdlib only.

Python twin of ``rust/crypto-domain/src/num.rs`` + ``num/convert.rs``. Every function below has a Rust
function of the same name; both are pinned by ``rust/crypto-domain/tests/golden/num_v1.json`` (C20-08,
byte difference 0).

- Integers are e8 (price, quantity, rate, volume) or e16 (money = ``px_e8 × qty_e8`` exact). i64/i128
  bounds are enforced exactly as the Rust checked arithmetic does.
- Floats are statistics only; they cross into integers through :func:`stat_to_hash_e8`,
  :func:`stat_to_e8` and :func:`quantize_from_f64_snap`, and back through :func:`e8_to_f64`.
- Source decimal text becomes e8 without passing through a float (:func:`parse_decimal_e8`).

Failures raise :class:`NumError` whose ``kind`` names the Rust ``NumError`` variant in snake case.
"""

from __future__ import annotations

import math
import re
from decimal import ROUND_FLOOR, ROUND_HALF_EVEN, Decimal, localcontext

NUMERIC_CONTRACT_VERSION = "crypto.v3.numeric.v1"

E8 = 100_000_000
I64_MIN = -(2**63)
I64_MAX = 2**63 - 1
I128_MIN = -(2**127)
I128_MAX = 2**127 - 1

#: Arm A ``_STEP_SNAP_FRACTION`` (``00_auto_trade/src/auto_trade/risk/models.py:715``).
STEP_SNAP_FRACTION = Decimal("1e-9")
#: Python ``decimal`` default context precision, which the Arm A quantizer divides in.
DECIMAL_CONTEXT_PRECISION = 28

_MAX_EXPONENT_DIGITS = 4
_DECIMAL_RE = re.compile(r"([+-]?)([0-9]*)(?:\.([0-9]*))?(?:[eE]([+-]?)([0-9]+))?")
_LONG, _SHORT = "LONG", "SHORT"
_FLOOR, _CEIL = "FLOOR", "CEIL"
_PAY, _RECEIVE = "PAY", "RECEIVE"


class NumError(ValueError):
    """A refused numeric operation; ``kind`` = snake-case Rust ``NumError`` variant."""

    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(f"{kind}: {detail}")
        self.kind = kind


def _check_i64(value: int, op: str) -> int:
    if not I64_MIN <= value <= I64_MAX:
        raise NumError("overflow", f"{op} leaves the i64 range")
    return value


def _check_i128(value: int, op: str) -> int:
    if not I128_MIN <= value <= I128_MAX:
        raise NumError("overflow", f"{op} leaves the i128 range")
    return value


def parse_decimal_e8(text: str) -> int:
    """Source decimal text → e8 integer (i128 range), exact; a non-zero digit below 1e-8 is refused.

    Grammar: ``[+-]? (digits ('.' digits?)? | '.' digits) ([eE] [+-]? digits{1,4})?``, ASCII digits only.
    """
    match = _DECIMAL_RE.fullmatch(text)
    if match is None:
        raise NumError("invalid_decimal", repr(text))
    sign, int_part, frac_part, exp_sign, exp_digits = match.groups()
    frac_part = frac_part or ""
    if not int_part and not frac_part:
        raise NumError("invalid_decimal", repr(text))
    exponent = 0
    if exp_digits is not None:
        if len(exp_digits) > _MAX_EXPONENT_DIGITS:
            raise NumError("invalid_decimal", repr(text))
        exponent = -int(exp_digits) if exp_sign == "-" else int(exp_digits)
    without_leading = (int_part + frac_part).lstrip("0")
    if not without_leading:
        return 0
    significant = without_leading.rstrip("0")
    power = (len(without_leading) - len(significant)) - len(frac_part) + exponent + 8
    if power < 0:
        raise NumError("precision_loss", repr(text))
    if len(significant) + power > 39:
        raise NumError("overflow", "decimal → e8")
    magnitude = int(significant) * 10**power
    return _check_i128(-magnitude if sign == "-" else magnitude, "decimal → e8")


def parse_decimal_e8_i64(text: str) -> int:
    """:func:`parse_decimal_e8` narrowed to i64 (``Px``/``Qty``/``Rate::from_decimal_str``)."""
    return _check_i64(parse_decimal_e8(text), "e8 → i64")


def e8_to_f64(value: int) -> float:
    """e8 integer (i128 range) → f64, exactly rounded (CPython int true division is correctly rounded)."""
    _check_i128(value, "e8_to_f64 input")
    return value / E8


def _integral_to_i64(value: int) -> int:
    if not I64_MIN <= value <= I64_MAX:
        raise NumError("out_of_range", "i64")
    return value


def stat_to_hash_e8(x: float) -> int:
    """Statistic → hash input: ``round(x * 1e8)`` (round half to even), refused outside i64."""
    if not math.isfinite(x):
        raise NumError("non_finite", repr(x))
    scaled = x * 1e8
    if not math.isfinite(scaled):
        raise NumError("out_of_range", "i64")
    return _integral_to_i64(round(scaled))


def stat_to_e8(x: float, rounding: str) -> int:
    """Statistic → e8 with a stated direction: ``floor(x * 1e8)`` (``FLOOR``) / ``ceil`` (``CEIL``)."""
    if not math.isfinite(x):
        raise NumError("non_finite", repr(x))
    scaled = x * 1e8
    if not math.isfinite(scaled):
        raise NumError("out_of_range", "i64")
    if rounding == _FLOOR:
        return _integral_to_i64(math.floor(scaled))
    if rounding == _CEIL:
        return _integral_to_i64(math.ceil(scaled))
    raise ValueError(f"rounding must be {_FLOOR} or {_CEIL}: {rounding!r}")


def quantize_from_f64_snap(qty: float, step_e8: int) -> int:
    """Float-born quantity → step multiple (e8), Arm A ``VenueBracket.quantize_quantity`` semantics.

    ``units = Decimal(repr(qty)) / step`` in a 28-digit half-even context, ``floor(units)``, plus one
    step when the fractional part is ``>= 1 − 1e-9``. NaN/∞ and negative quantities raise (Arm A returned
    0.0); zero and sub-step quantities return 0 and the caller denies them.
    """
    if not math.isfinite(qty):
        raise NumError("non_finite", repr(qty))
    if step_e8 <= 0:
        raise NumError("not_positive", "step")
    if qty < 0:
        raise NumError("negative", "qty")
    if qty <= 0:
        return 0
    with localcontext() as ctx:
        ctx.prec = DECIMAL_CONTEXT_PRECISION
        ctx.rounding = ROUND_HALF_EVEN
        step = Decimal(step_e8).scaleb(-8)
        units = Decimal(repr(qty)) / step
        floor_units = units.to_integral_value(rounding=ROUND_FLOOR)
        if units - floor_units >= Decimal(1) - STEP_SNAP_FRACTION:
            floor_units += 1
    return _check_i64(int(floor_units) * step_e8, "quantize_from_f64_snap")


def _floor_multiple(value: int, unit: int, what: str) -> int:
    if unit <= 0:
        raise NumError("not_positive", what)
    return _check_i64(value - value % unit, "floor_multiple")


def _ceil_multiple(value: int, unit: int, what: str) -> int:
    if unit <= 0:
        raise NumError("not_positive", what)
    remainder = value % unit
    return value if remainder == 0 else _check_i64(value + (unit - remainder), "ceil_multiple")


def floor_to_tick(px: int, tick: int) -> int:
    """Largest tick multiple ``<= px`` (buy entry, long target, zone ``lo``)."""
    return _floor_multiple(px, tick, "tick")


def ceil_to_tick(px: int, tick: int) -> int:
    """Smallest tick multiple ``>= px`` (sell entry, short target, zone ``hi``, ε)."""
    return _ceil_multiple(px, tick, "tick")


def stop_outward(px: int, tick: int, side: str) -> int:
    """Stop / emergency line aligned outward: ``LONG`` floor, ``SHORT`` ceil."""
    if side == _LONG:
        return floor_to_tick(px, tick)
    if side == _SHORT:
        return ceil_to_tick(px, tick)
    raise ValueError(f"side must be {_LONG} or {_SHORT}: {side!r}")


def floor_to_step(qty: int, step: int) -> int:
    """Largest step multiple ``<= qty``; never rounds up."""
    if qty < 0:
        raise NumError("negative", "qty")
    return _floor_multiple(qty, step, "step")


def notional(px: int, qty: int) -> int:
    """Exact ``px_e8 × qty_e8`` money (e16)."""
    return px * qty


def mul_rate(money: int, rate: int, rounding: str) -> int:
    """``money × rate`` (e16 × e8 → e16), the e8 remainder rounded ``FLOOR`` / ``CEIL``."""
    product = _check_i128(money * rate, "Money × Rate")
    quotient, remainder = divmod(product, E8)
    if rounding == _FLOOR:
        return quotient
    if rounding == _CEIL:
        return quotient + (1 if remainder else 0)
    raise ValueError(f"rounding must be {_FLOOR} or {_CEIL}: {rounding!r}")


def settle_cash_flow(base: int, rate: int, flow: str) -> int:
    """Fee / funding amount for non-negative magnitudes: ``PAY`` rounds up, ``RECEIVE`` rounds down."""
    if base < 0:
        raise NumError("negative", "base")
    if rate < 0:
        raise NumError("negative", "rate")
    if flow == _PAY:
        return mul_rate(base, rate, _CEIL)
    if flow == _RECEIVE:
        return mul_rate(base, rate, _FLOOR)
    raise ValueError(f"flow must be {_PAY} or {_RECEIVE}: {flow!r}")


def parse_canonical_i128(text: str) -> int:
    """The ``{"i128": "<decimal>"}`` payload: exactly ``str(int)`` form within i128."""
    try:
        value = int(text)
    except ValueError:
        raise NumError("invalid_i128", repr(text)) from None
    if str(value) != text or not I128_MIN <= value <= I128_MAX:
        raise NumError("invalid_i128", repr(text))
    return value
