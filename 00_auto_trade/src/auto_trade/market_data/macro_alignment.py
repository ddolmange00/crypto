"""Typed raw US cross-asset frame for the N5 strategy boundary.

This module deliberately does **not** decide risk-on/risk-off, a trading side, or a fixed
SPY/QQQ/DXY/VIX sign.  The empirical relation between crypto and US assets is time-varying; those
judgments belong to a detector after rolling relation quality has been measured.  The observation
boundary instead preserves exactly what a later detector needs to make that judgment honestly:

* one content revision shared by every symbol in a scan tick;
* the source event time and session-aware freshness of every component;
* explicit coverage against the known collection universe; and
* a reasoned abstain when the numeric context is unavailable.

``from_market_context`` is pure and point-in-time: it only projects the already-published
``MarketContext``.  It performs no network/store read and cannot manufacture a neutral frame for a
replay whose global macro plane is absent.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import Iterable, Mapping, Optional

from auto_trade.market_data.market_context import MarketContext
from auto_trade.market_data.us_session import MacroFreshness, UsSessionState

MACRO_ALIGNMENT_MAX_AGE_SECONDS = 600.0

# Stable denominator for coverage.  Optional credentials may make only part of this universe
# available, which is precisely why coverage must not use merely ``len(fields_present)``.
MACRO_ALIGNMENT_UNIVERSE = frozenset(
    {"SPY", "QQQ", "UUP", "TLT", "VIXY", "^VIX", "^TNX", "DGS10", "VIXCLS"}
)

REASON_OBSERVED = "observed"
REASON_NO_HEALTHY_FIELDS = "no_healthy_macro_fields"
REASON_COLLECTOR_UNWIRED = "collector_unwired"
REASON_CONTEXT_UNAVAILABLE = "context_missing_or_stale"
REASON_CLOCK_UNREADABLE = "clock_unreadable"
REASON_READ_FAILED = "read_failed"


def _text(value: str, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value.strip()


def _finite_or_none(value: Optional[float], name: str) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be numeric or None")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError(f"{name} must be finite or None")
    return numeric


def _aware_or_none(value: Optional[datetime], name: str) -> Optional[datetime]:
    if value is None:
        return None
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be a timezone-aware datetime or None")
    return value


@dataclass(frozen=True)
class MacroAlignmentComponent:
    """One raw cross-asset component with its original PIT/freshness coordinates."""

    name: str
    kind: str
    value: Optional[float]
    change_pct: Optional[float]
    prev_close: Optional[float]
    event_time: Optional[datetime]
    freshness: MacroFreshness

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", _text(self.name, "name").upper())
        object.__setattr__(self, "kind", _text(self.kind, "kind").lower())
        if not isinstance(self.freshness, MacroFreshness):
            raise ValueError("freshness must be MacroFreshness")
        for name in ("value", "change_pct", "prev_close"):
            object.__setattr__(self, name, _finite_or_none(getattr(self, name), name))
        object.__setattr__(
            self, "event_time", _aware_or_none(self.event_time, "event_time")
        )

    @property
    def is_healthy(self) -> bool:
        return (
            self.freshness in (MacroFreshness.FRESH, MacroFreshness.SESSION_CLOSED)
            and self.value is not None
            and self.event_time is not None
        )

    def usable_for(self, *, accept_session_closed: bool) -> bool:
        if not self.is_healthy:
            return False
        return self.freshness is MacroFreshness.FRESH or accept_session_closed


@dataclass(frozen=True)
class MacroAlignmentFact:
    """One immutable cross-asset reading; raw facts only, with no direction authority."""

    usable: bool
    reason: str
    resolved_at: Optional[datetime]
    revision: str
    coverage: float
    session_state: Optional[UsSessionState]
    components: Mapping[str, MacroAlignmentComponent]

    def __post_init__(self) -> None:
        if not isinstance(self.usable, bool):
            raise ValueError("usable must be a bool")
        object.__setattr__(self, "reason", _text(self.reason, "reason"))
        object.__setattr__(
            self, "resolved_at", _aware_or_none(self.resolved_at, "resolved_at")
        )
        if not isinstance(self.revision, str):
            raise ValueError("revision must be a string")
        if (
            isinstance(self.coverage, bool)
            or not isinstance(self.coverage, (int, float))
            or not math.isfinite(float(self.coverage))
            or not 0.0 <= float(self.coverage) <= 1.0
        ):
            raise ValueError("coverage must be finite in [0, 1]")
        object.__setattr__(self, "coverage", float(self.coverage))
        if self.session_state is not None and not isinstance(
            self.session_state, UsSessionState
        ):
            raise ValueError("session_state must be UsSessionState or None")
        copied = dict(self.components)
        for name, component in copied.items():
            if not isinstance(component, MacroAlignmentComponent):
                raise ValueError("components must contain MacroAlignmentComponent")
            if name.strip().upper() != component.name:
                raise ValueError("component key differs from component name")
            if (
                self.resolved_at is not None
                and component.is_healthy
                and component.event_time > self.resolved_at
            ):
                raise ValueError("a healthy component cannot be future-dated")
        if self.usable:
            if self.resolved_at is None or self.session_state is None or not self.revision:
                raise ValueError("usable fact requires resolved_at, session_state and revision")
            if not any(component.is_healthy for component in copied.values()):
                raise ValueError("usable fact requires a healthy component")
        object.__setattr__(self, "components", MappingProxyType(copied))

    @property
    def healthy_fields(self) -> tuple[str, ...]:
        return tuple(
            sorted(name for name, component in self.components.items() if component.is_healthy)
        )

    def coverage_for(
        self,
        names: Iterable[str],
        *,
        accept_session_closed: bool,
    ) -> float:
        required = frozenset(_text(name, "field name").upper() for name in names)
        if not required:
            raise ValueError("coverage fields must be non-empty")
        usable = sum(
            1
            for name in required
            if (component := self.components.get(name)) is not None
            and component.usable_for(accept_session_closed=accept_session_closed)
        )
        return usable / len(required)


def _revision(
    context: MarketContext, components: Mapping[str, MacroAlignmentComponent]
) -> str:
    payload = {
        "resolved_at": context.resolved_at.isoformat(),
        "session_state": context.us_market.session_state.value,
        "components": [
            {
                "name": component.name,
                "kind": component.kind,
                "value": component.value,
                "change_pct": component.change_pct,
                "prev_close": component.prev_close,
                "event_time": (
                    None if component.event_time is None else component.event_time.isoformat()
                ),
                "freshness": component.freshness.value,
            }
            for component in sorted(components.values(), key=lambda item: item.name)
        ],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:16]


def from_market_context(context: MarketContext) -> MacroAlignmentFact:
    """Project a published numeric context into the raw N5 strategy fact."""
    if not isinstance(context, MarketContext):
        raise ValueError("context must be a MarketContext")
    if context.us_market.resolved_at != context.resolved_at:
        raise ValueError("MarketContext and UsMarketContext resolved_at differ")
    components = {
        name.strip().upper(): MacroAlignmentComponent(
            name=field.name,
            kind=field.kind,
            value=field.value,
            change_pct=field.change_pct,
            prev_close=field.prev_close,
            event_time=field.event_time,
            freshness=field.freshness,
        )
        for name, field in context.us_market.fields.items()
    }
    healthy = {
        name
        for name, component in components.items()
        if name in MACRO_ALIGNMENT_UNIVERSE and component.is_healthy
    }
    coverage = len(healthy) / len(MACRO_ALIGNMENT_UNIVERSE)
    usable = bool(healthy)
    return MacroAlignmentFact(
        usable=usable,
        reason=REASON_OBSERVED if usable else REASON_NO_HEALTHY_FIELDS,
        resolved_at=context.resolved_at,
        revision=_revision(context, components),
        coverage=coverage,
        session_state=context.us_market.session_state,
        components=components,
    )


def abstain(reason: str) -> MacroAlignmentFact:
    """A reasoned absence; never a fabricated neutral cross-asset reading."""
    return MacroAlignmentFact(
        usable=False,
        reason=reason,
        resolved_at=None,
        revision="",
        coverage=0.0,
        session_state=None,
        components={},
    )


__all__ = [
    "MACRO_ALIGNMENT_MAX_AGE_SECONDS",
    "MACRO_ALIGNMENT_UNIVERSE",
    "REASON_CLOCK_UNREADABLE",
    "REASON_COLLECTOR_UNWIRED",
    "REASON_CONTEXT_UNAVAILABLE",
    "REASON_NO_HEALTHY_FIELDS",
    "REASON_OBSERVED",
    "REASON_READ_FAILED",
    "MacroAlignmentComponent",
    "MacroAlignmentFact",
    "abstain",
    "from_market_context",
]
