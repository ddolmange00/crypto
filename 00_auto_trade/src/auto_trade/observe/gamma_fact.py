"""Sign-FREE options-pin fact — the one shape a judgment path may read from the GEX plane.

WHY A SEPARATE, TINY MODULE. The dealer-gamma plane (``observe/option_gamma.py`` ->
``infra/gex_observations.py``) records a SIGNED reading (``gex_total``) under a DECLARED
convention (``sign_convention = "dealer_long_call_short_put"``) that was measured on US equity
index options. Whether that convention holds on Deribit is an open EMPIRICAL question, and both
producers say so in their own docstrings (``observe/option_gamma.py``: "Which one holds on Deribit
is an EMPIRICAL question that must be answered from taker flow before any weapon reads the sign";
``observe/macro_collector.py``: weapon promotion "only after the crypto dealer sign is measured").

This module makes that boundary a TYPE rather than a convention. :class:`GammaPinFact` has no
signed field at all — no ``gex_total``, no ``sign_convention`` — so a weapon that consumes it
CANNOT read the unmeasured sign even by accident. The three quantities it does carry are the ones
whose meaning survives an inversion of the dealer assumption:

* ``max_pain`` / ``max_pain_expiry`` — the strike minimising total intrinsic payout of the NEAREST
  expiry. Pure open-interest arithmetic; no dealer side is assumed anywhere in it.
* ``gamma_flip_level`` — invariant under a GLOBAL sign inversion (negating a function preserves its
  zeros; ``observe/option_gamma.py`` module docstring derives this and states the limits).
* ``gamma_notional_total`` / ``dominant_wall_notional`` — magnitudes. Size, not direction.

HORIZONS ARE NOT UNIFORM AND THE FACT SAYS SO. ``max_pain`` is NEAREST-EXPIRY only; the walls and
``gamma_notional_total`` aggregate ALL expiries. The producer warns that the two must not be
compared as if measured on one horizon, so this fact keeps them in separate fields (never a merged
"pin" scalar) and :attr:`pin_source` labels which horizon the resolved coordinate came from. A
consumer whose thesis is expiry-local must require the ``max_pain`` source.

BLIND IS NOT QUIET. ``usable=False`` always carries a ``reason``; there is no silent neutral. An
absent feed, a stale row and a row with no pin coordinate are three DIFFERENT facts and a consumer
that treats them alike is reading a fabricated "no pin" (§3-O② 조용한 폴백 금지).

This module imports nothing from the gamma lane (or anything else in ``auto_trade``) on purpose:
it is pure value arithmetic over floats a caller already holds, which is what lets a judgment layer
depend on it without depending on the record-only plane behind it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

#: Label recorded on :attr:`GammaPinFact.pin_source` when the coordinate is the nearest expiry's
#: max-pain strike (expiry-LOCAL horizon).
PIN_SOURCE_MAX_PAIN = "max_pain"
#: Label recorded when the coordinate is the dominant open-interest wall (ALL-expiry horizon).
PIN_SOURCE_DOMINANT_WALL = "dominant_wall"


def _price_or_none(value: Optional[float], name: str) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be numeric or None")
    numeric = float(value)
    if not math.isfinite(numeric) or numeric <= 0.0:
        raise ValueError(f"{name} must be finite and positive")
    return numeric


def _magnitude_or_none(value: Optional[float], name: str) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be numeric or None")
    numeric = float(value)
    if not math.isfinite(numeric) or numeric < 0.0:
        raise ValueError(f"{name} must be finite and non-negative")
    return numeric


def _aware_or_none(value: Optional[datetime], name: str) -> Optional[datetime]:
    if value is None:
        return None
    if not isinstance(value, datetime):
        raise ValueError(f"{name} must be a datetime or None")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value


@dataclass(frozen=True)
class GammaPinFact:
    """One currency's sign-free options-pin reading at one decision instant.

    ``usable=True`` means a point-in-time row was found, graded fresh, and carries at least one pin
    COORDINATE. It does NOT mean "a pin is in force" — that judgment belongs to the consumer, which
    also owns whether its own thesis needs the expiry-local coordinate.
    """

    currency: str
    usable: bool
    reason: str
    #: The store row's no-lookahead coordinate (``gex_observations.observed_at``).
    observed_at: Optional[datetime] = None
    #: Age of that row at the decision instant — what the freshness grade was made from.
    snapshot_age_seconds: Optional[float] = None
    max_pain: Optional[float] = None
    max_pain_expiry: Optional[datetime] = None
    #: Strike of the wall row carrying the largest ``gamma_notional`` (ALL expiries).
    dominant_wall_strike: Optional[float] = None
    dominant_wall_notional: Optional[float] = None
    #: UNSIGNED total gamma notional — magnitude only, convention-free.
    gamma_notional_total: Optional[float] = None
    #: Spot level where signed GEX crosses zero. Invariant under a global sign inversion.
    gamma_flip_level: Optional[float] = None
    #: The OPTIONS VENUE's own spot index at the chain snapshot (Deribit), sign-free.
    #:
    #: Every other coordinate here is a Deribit strike, while the weapon trades a Binance perp — two
    #: different price frames whose basis is small but non-zero. This field exists so that basis can
    #: be MEASURED (a consumer can record ``pin/deribit_spot`` against its own mark and see the
    #: distribution). NORMALISING by it is deliberately NOT implemented: applying an unmeasured
    #: correction would be the same "inherited assumption" mistake as reading the dealer sign.
    deribit_spot: Optional[float] = None

    def __post_init__(self) -> None:
        if not isinstance(self.currency, str) or not self.currency.strip():
            raise ValueError("currency must be a non-empty string")
        object.__setattr__(self, "currency", self.currency.strip().upper())
        if not isinstance(self.reason, str) or not self.reason.strip():
            raise ValueError("reason must be a non-empty string")
        object.__setattr__(self, "reason", self.reason.strip())
        if not isinstance(self.usable, bool):
            raise ValueError("usable must be a bool")
        object.__setattr__(self, "observed_at", _aware_or_none(self.observed_at, "observed_at"))
        object.__setattr__(
            self, "max_pain_expiry", _aware_or_none(self.max_pain_expiry, "max_pain_expiry")
        )
        for name in ("max_pain", "dominant_wall_strike", "gamma_flip_level", "deribit_spot"):
            object.__setattr__(self, name, _price_or_none(getattr(self, name), name))
        for name in ("dominant_wall_notional", "gamma_notional_total"):
            object.__setattr__(self, name, _magnitude_or_none(getattr(self, name), name))
        age = self.snapshot_age_seconds
        if age is not None:
            if isinstance(age, bool) or not isinstance(age, (int, float)):
                raise ValueError("snapshot_age_seconds must be numeric or None")
            if not math.isfinite(float(age)) or float(age) < 0.0:
                raise ValueError("snapshot_age_seconds must be finite and non-negative")
            object.__setattr__(self, "snapshot_age_seconds", float(age))
        if self.max_pain is not None and self.max_pain_expiry is None:
            # The producer emits the strike and its expiry together (``option_gamma._max_pain``);
            # a strike without its expiry would let a consumer treat an all-expiry aggregate as
            # expiry-local, which is exactly the horizon mix the producer warns against.
            raise ValueError("max_pain requires its expiry")
        if self.usable:
            if self.observed_at is None:
                raise ValueError("a usable fact must carry its observation instant")
            if self.pin_coordinate is None:
                raise ValueError("a usable fact must carry a pin coordinate")

    @property
    def pin_coordinate(self) -> Optional[float]:
        """The resolved pin price: the nearest expiry's max pain, else the dominant wall.

        Max pain wins because it is expiry-LOCAL (a pin is an expiry-local effect) and derived
        without any dealer-side assumption. The wall is the fallback COORDINATE only; whether an
        all-expiry wall may stand in for an expiry-local pin is the consumer's thesis question,
        which is why :attr:`pin_source` is published alongside.
        """
        if self.max_pain is not None:
            return self.max_pain
        return self.dominant_wall_strike

    @property
    def pin_source(self) -> Optional[str]:
        """Which horizon :attr:`pin_coordinate` came from, or ``None`` when there is none."""
        if self.max_pain is not None:
            return PIN_SOURCE_MAX_PAIN
        if self.dominant_wall_strike is not None:
            return PIN_SOURCE_DOMINANT_WALL
        return None


def abstain(currency: str, reason: str) -> GammaPinFact:
    """A reasoned no-reading (``observe/cascade.py::_abstain`` shape)."""
    return GammaPinFact(currency=currency, usable=False, reason=reason)


__all__ = [
    "PIN_SOURCE_DOMINANT_WALL",
    "PIN_SOURCE_MAX_PAIN",
    "GammaPinFact",
    "abstain",
]
