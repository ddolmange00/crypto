"""Causal rolling relation between persisted macro observations and crypto marks.

This is an observation fact, not a trading opinion.  It measures how each cross-asset component
has related to one crypto symbol over a bounded, point-in-time window and preserves the sample and
lag coordinates needed by a later detector.  It never hard-codes risk-on/risk-off signs and never
manufactures a zero correlation when history is unavailable.
"""

from __future__ import annotations

import bisect
import hashlib
import json
import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from types import MappingProxyType
from typing import TYPE_CHECKING, Mapping, Optional, Protocol, Sequence, Tuple

if TYPE_CHECKING:
    from auto_trade.storage.macro_observations import MacroObservationRow

REASON_OBSERVED = "observed"
REASON_INSUFFICIENT_HISTORY = "insufficient_paired_history"
REASON_STORE_UNWIRED = "relation_store_unwired"
REASON_READ_FAILED = "relation_read_failed"

DEFAULT_RELATION_WINDOW = timedelta(days=3)
DEFAULT_MINIMUM_SAMPLES = 20
DEFAULT_MAX_LAG_STEPS = 3

_USABLE_FRESHNESS = frozenset({"FRESH", "SESSION_CLOSED"})


def _aware(value: datetime, name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value


def _finite(value: float) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(float(value))


@dataclass(frozen=True)
class MacroRelationEstimate:
    component: str
    kind: str
    sample_count: int
    correlation: float
    beta: float
    macro_lead_steps: int
    lead_correlation: float
    residual_zscore: float
    latest_macro_return: float
    latest_crypto_return: float
    first_paired_at: datetime
    last_paired_at: datetime

    def __post_init__(self) -> None:
        component = self.component.strip().upper()
        kind = self.kind.strip().lower()
        if not component or not kind:
            raise ValueError("relation component and kind must be non-empty")
        if isinstance(self.sample_count, bool) or self.sample_count < 2:
            raise ValueError("sample_count must be an integer >= 2")
        if isinstance(self.macro_lead_steps, bool) or self.macro_lead_steps < 0:
            raise ValueError("macro_lead_steps must be a non-negative integer")
        for name in (
            "correlation",
            "beta",
            "lead_correlation",
            "residual_zscore",
            "latest_macro_return",
            "latest_crypto_return",
        ):
            if not _finite(getattr(self, name)):
                raise ValueError(f"{name} must be finite")
        if not -1.0 <= self.correlation <= 1.0 or not -1.0 <= self.lead_correlation <= 1.0:
            raise ValueError("correlations must be in [-1, 1]")
        _aware(self.first_paired_at, "first_paired_at")
        _aware(self.last_paired_at, "last_paired_at")
        if self.last_paired_at < self.first_paired_at:
            raise ValueError("last_paired_at precedes first_paired_at")
        object.__setattr__(self, "component", component)
        object.__setattr__(self, "kind", kind)


@dataclass(frozen=True)
class MacroRelationFact:
    symbol: str
    as_of: datetime
    window_start: datetime
    usable: bool
    reason: str
    revision: str
    relations: Mapping[str, MacroRelationEstimate]

    def __post_init__(self) -> None:
        symbol = self.symbol.strip().upper()
        reason = self.reason.strip()
        if not symbol or not reason:
            raise ValueError("symbol and reason must be non-empty")
        _aware(self.as_of, "as_of")
        _aware(self.window_start, "window_start")
        if self.window_start > self.as_of:
            raise ValueError("window_start cannot follow as_of")
        copied = dict(self.relations)
        if any(key.strip().upper() != value.component for key, value in copied.items()):
            raise ValueError("relation mapping key differs from component")
        if self.usable and (not copied or not self.revision):
            raise ValueError("usable relation fact requires estimates and revision")
        if not self.usable and copied:
            raise ValueError("unusable relation fact cannot carry estimates")
        object.__setattr__(self, "symbol", symbol)
        object.__setattr__(self, "reason", reason)
        object.__setattr__(self, "relations", MappingProxyType(copied))


class MacroHistory(Protocol):
    def history_all(self, since: datetime, as_of: datetime) -> list[MacroObservationRow]: ...


class MarkHistory(Protocol):
    def mark_samples_known_between(
        self, symbol: str, since: datetime, as_of: datetime
    ) -> list[tuple[datetime, float]]: ...


def _pearson(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    if len(xs) != len(ys) or len(xs) < 2:
        return None
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    dx = [value - mean_x for value in xs]
    dy = [value - mean_y for value in ys]
    sum_x2 = sum(value * value for value in dx)
    sum_y2 = sum(value * value for value in dy)
    if sum_x2 <= 0.0 or sum_y2 <= 0.0:
        return None
    return max(-1.0, min(1.0, sum(a * b for a, b in zip(dx, dy)) / math.sqrt(sum_x2 * sum_y2)))


def _estimate(
    kind: str,
    component: str,
    paired: Sequence[tuple[datetime, float, float]],
    *,
    minimum_samples: int,
    max_lag_steps: int,
) -> MacroRelationEstimate | None:
    macro_returns = [math.log(current[1] / previous[1]) for previous, current in zip(paired, paired[1:])]
    crypto_returns = [math.log(current[2] / previous[2]) for previous, current in zip(paired, paired[1:])]
    if len(macro_returns) < minimum_samples:
        return None
    correlation = _pearson(macro_returns, crypto_returns)
    if correlation is None:
        return None
    mean_x = sum(macro_returns) / len(macro_returns)
    mean_y = sum(crypto_returns) / len(crypto_returns)
    variance_x = sum((value - mean_x) ** 2 for value in macro_returns)
    if variance_x <= 0.0:
        return None
    beta = sum(
        (x - mean_x) * (y - mean_y) for x, y in zip(macro_returns, crypto_returns)
    ) / variance_x
    intercept = mean_y - beta * mean_x
    residuals = [y - (intercept + beta * x) for x, y in zip(macro_returns, crypto_returns)]
    residual_mean = sum(residuals) / len(residuals)
    residual_variance = sum((value - residual_mean) ** 2 for value in residuals) / len(residuals)
    residual_z = 0.0 if residual_variance <= 0.0 else (residuals[-1] - residual_mean) / math.sqrt(residual_variance)

    best_lag = 0
    best_corr = correlation
    for lag in range(1, max_lag_steps + 1):
        if len(macro_returns) - lag < minimum_samples:
            break
        candidate = _pearson(macro_returns[:-lag], crypto_returns[lag:])
        if candidate is not None and abs(candidate) > abs(best_corr):
            best_lag = lag
            best_corr = candidate
    return MacroRelationEstimate(
        component=component,
        kind=kind,
        sample_count=len(macro_returns),
        correlation=correlation,
        beta=beta,
        macro_lead_steps=best_lag,
        lead_correlation=best_corr,
        residual_zscore=residual_z,
        latest_macro_return=macro_returns[-1],
        latest_crypto_return=crypto_returns[-1],
        first_paired_at=paired[0][0],
        last_paired_at=paired[-1][0],
    )


def _revision(symbol: str, as_of: datetime, window_start: datetime, relations: Mapping[str, MacroRelationEstimate]) -> str:
    payload = {
        "symbol": symbol,
        "as_of": as_of.isoformat(),
        "window_start": window_start.isoformat(),
        "dedup": "first_observed_per_kind_symbol_event_time",
        "relations": [
            {
                "component": item.component,
                "kind": item.kind,
                "sample_count": item.sample_count,
                "correlation": item.correlation,
                "beta": item.beta,
                "macro_lead_steps": item.macro_lead_steps,
                "lead_correlation": item.lead_correlation,
                "residual_zscore": item.residual_zscore,
                "latest_macro_return": item.latest_macro_return,
                "latest_crypto_return": item.latest_crypto_return,
                "first_paired_at": item.first_paired_at.isoformat(),
                "last_paired_at": item.last_paired_at.isoformat(),
            }
            for item in sorted(relations.values(), key=lambda value: value.component)
        ],
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:16]


def build_macro_relation_fact(
    symbol: str,
    as_of: datetime,
    macro_rows: Sequence[MacroObservationRow],
    mark_rows: Sequence[tuple[datetime, float]],
    *,
    window_start: datetime | None = None,
    minimum_samples: int = DEFAULT_MINIMUM_SAMPLES,
    max_lag_steps: int = DEFAULT_MAX_LAG_STEPS,
) -> MacroRelationFact:
    """Build a sign-free relation fact from rows already ceilinged at ``as_of``."""
    as_of = _aware(as_of, "as_of")
    normalized_symbol = symbol.strip().upper()
    if not normalized_symbol:
        raise ValueError("symbol must be non-empty")
    if isinstance(minimum_samples, bool) or not isinstance(minimum_samples, int) or minimum_samples < 2:
        raise ValueError("minimum_samples must be an integer >= 2")
    if isinstance(max_lag_steps, bool) or not isinstance(max_lag_steps, int) or max_lag_steps < 0:
        raise ValueError("max_lag_steps must be a non-negative integer")
    start = _aware(window_start or (as_of - DEFAULT_RELATION_WINDOW), "window_start")

    marks = sorted(
        (known_at, float(value))
        for known_at, value in mark_rows
        if _aware(known_at, "mark known_at") <= as_of and _finite(value) and float(value) > 0.0
    )
    mark_times = [item[0].timestamp() for item in marks]
    grouped: dict[tuple[str, str], dict[float, MacroObservationRow]] = {}
    for row in sorted(macro_rows, key=lambda item: (item.observed_at, item.kind, item.symbol)):
        if row.observed_at > as_of.timestamp() or row.event_time is None:
            continue
        if row.freshness.upper() not in _USABLE_FRESHNESS or not _finite(row.value) or float(row.value) <= 0.0:
            continue
        # A source event can be repeated every collector cycle or revised later.  The first row is
        # the only value known at first publication; later repeats/revisions cannot rewrite history.
        grouped.setdefault((row.kind.lower(), row.symbol.upper()), {}).setdefault(row.event_time, row)

    relations: dict[str, MacroRelationEstimate] = {}
    for (kind, component), by_event in grouped.items():
        paired = []
        for row in sorted(by_event.values(), key=lambda item: (item.observed_at, item.event_time or 0.0)):
            position = bisect.bisect_right(mark_times, row.observed_at) - 1
            if position < 0:
                continue
            known_at, mark = marks[position]
            paired.append(
                (datetime.fromtimestamp(row.observed_at, tz=timezone.utc), float(row.value), mark)
            )
        estimate = _estimate(
            kind,
            component,
            paired,
            minimum_samples=minimum_samples,
            max_lag_steps=max_lag_steps,
        )
        if estimate is not None:
            relations[component] = estimate

    usable = bool(relations)
    return MacroRelationFact(
        symbol=normalized_symbol,
        as_of=as_of,
        window_start=start,
        usable=usable,
        reason=REASON_OBSERVED if usable else REASON_INSUFFICIENT_HISTORY,
        revision=_revision(normalized_symbol, as_of, start, relations) if usable else "",
        relations=relations,
    )


def abstain(symbol: str, as_of: datetime, reason: str, *, window_start: datetime | None = None) -> MacroRelationFact:
    as_of = _aware(as_of, "as_of")
    return MacroRelationFact(
        symbol=symbol,
        as_of=as_of,
        window_start=window_start or (as_of - DEFAULT_RELATION_WINDOW),
        usable=False,
        reason=reason,
        revision="",
        relations={},
    )


class MacroRelationReader:
    """Join the durable macro and flow-mark planes at one decision-time ceiling."""

    def __init__(
        self,
        macro_store: MacroHistory,
        mark_store: MarkHistory,
        *,
        window: timedelta = DEFAULT_RELATION_WINDOW,
        minimum_samples: int = DEFAULT_MINIMUM_SAMPLES,
        max_lag_steps: int = DEFAULT_MAX_LAG_STEPS,
    ) -> None:
        if window.total_seconds() <= 0:
            raise ValueError("window must be positive")
        self._macro_store = macro_store
        self._mark_store = mark_store
        self._window = window
        self._minimum_samples = minimum_samples
        self._max_lag_steps = max_lag_steps
        #: The last ``(since, as_of)`` macro frame this reader materialized, and the rows it
        #: contained. ONE entry, keyed by the exact point-in-time cutoff pair.
        self._frame_key: Optional[Tuple[datetime, datetime]] = None
        self._frame_rows: Tuple = ()

    def _macro_frame(self, since: datetime, as_of: datetime) -> Sequence:
        """The macro universe at one cutoff, materialized at most once per cutoff.

        WHY (2026-09-13 실측, py-spy 30 s / 459 samples on the live bot): the scan lane calls
        :meth:`read` once PER SYMBOL and every one of those calls passed the SAME ``(since, as_of)``
        to ``history_all`` — ``_refresh_macro_relations`` fixes ``as_of`` once for the whole tick by
        design ("All symbols share the exact same as_of"). ``macro_observations`` carried no index,
        so each call full-scanned the table and re-hydrated every row into a dataclass:
        ``_refresh_macro_relations -> read -> history_all -> _row`` was **106 of 459 samples (~23%
        of the whole process)**, five identical reads deep. One frame per cutoff removes four of
        every five.

        This is not a staleness trade: the key IS the cutoff pair, so a different cutoff re-reads,
        and within one cutoff the memo returns the same rows the second read would have produced —
        while also making the tick STRICTLY more coherent. Without it, a macro row committed
        between symbol 1 and symbol 5 could enter the later symbols' measurement and not the
        earlier ones, so two symbols of one tick could be measured against different universes at
        the same declared ``as_of``. The frame is the "one decision ceiling" this class's own
        contract already claims.
        """
        key = (since, as_of)
        if self._frame_key != key:
            self._frame_rows = tuple(self._macro_store.history_all(since, as_of))
            self._frame_key = key
        return self._frame_rows

    def read(self, symbol: str, as_of: datetime) -> MacroRelationFact:
        since = _aware(as_of, "as_of") - self._window
        return build_macro_relation_fact(
            symbol,
            as_of,
            self._macro_frame(since, as_of),
            self._mark_store.mark_samples_known_between(symbol.strip().upper(), since, as_of),
            window_start=since,
            minimum_samples=self._minimum_samples,
            max_lag_steps=self._max_lag_steps,
        )


__all__ = [
    "DEFAULT_MAX_LAG_STEPS",
    "DEFAULT_MINIMUM_SAMPLES",
    "DEFAULT_RELATION_WINDOW",
    "REASON_INSUFFICIENT_HISTORY",
    "REASON_OBSERVED",
    "REASON_READ_FAILED",
    "REASON_STORE_UNWIRED",
    "MacroRelationEstimate",
    "MacroRelationFact",
    "MacroRelationReader",
    "abstain",
    "build_macro_relation_fact",
]
