"""Exact, fail-closed trigger evaluator registry."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Callable, Mapping, Tuple

from auto_trade.market_data.models import SymbolSnapshot, Timeframe, candle_cadence_errors
from auto_trade.market_data.quality import FieldQuality
from auto_trade.setup.models import LegSpec
from auto_trade.strategies.models import Side


@dataclass(frozen=True)
class TriggerAssessment:
    approached: bool
    confirmed: bool
    evidence_refs: Tuple[str, ...]
    facts: Mapping[str, object]
    #: WHERE this evaluator's confirmation places the market relative to the entry band —
    #: the trigger's OWN declaration, consumed downstream by the entry lane's execution-time
    #: region check (``app/entry_execution.py`` BAND RE-CHECK). ``False`` (default) = the
    #: confirmation means "inside the band" (``mark_inside_band_evaluator``); ``True`` = the
    #: confirmation means "closed strictly BEYOND the band on the confirmed side"
    #: (``_closed_reclaim_after_boundary``), where inside-band and confirmed are mutually
    #: exclusive by construction. Conservative default so an evaluator that says nothing
    #: keeps the strict inside-band contract.
    confirmed_beyond_band: bool = False

    def __post_init__(self) -> None:
        refs = tuple(value.strip() for value in self.evidence_refs if value.strip())
        if self.confirmed and not self.approached:
            raise ValueError("confirmed trigger must also be approached")
        if self.confirmed and not refs:
            raise ValueError("confirmed trigger requires evidence refs")
        if self.confirmed_beyond_band and not self.confirmed:
            raise ValueError("beyond-band placement requires a confirmed trigger")
        object.__setattr__(self, "evidence_refs", refs)
        object.__setattr__(self, "facts", MappingProxyType(dict(self.facts)))


TriggerEvaluator = Callable[[LegSpec, Side, SymbolSnapshot], TriggerAssessment]


def ladder_add_never_arms_evaluator(
    leg: LegSpec, side: Side, snapshot: SymbolSnapshot
) -> TriggerAssessment:
    """A ``LegRole.ADD`` rung is an 08-managed second entry — the 05 entry lane NEVER arms it.

    ``app/watch.py`` already skips ``LegRole.ADD`` legs before any trigger is evaluated, so this
    evaluator is a DEFENSIVE second line only: registered to satisfy the weapon-arsenal invariant
    (every declared trigger key needs an evaluator) while structurally guaranteeing that even if the
    entry lane ever reached an ADD rung it can never approach/confirm/arm a phantom position. Always
    returns not-approached / not-confirmed.
    """
    return TriggerAssessment(
        approached=False, confirmed=False, evidence_refs=(), facts={}
    )


class TriggerEvaluatorRegistry:
    def __init__(self, evaluators: Mapping[Tuple[str, str], TriggerEvaluator]) -> None:
        copied = {}
        for key, evaluator in evaluators.items():
            if len(key) != 2 or not all(value.strip() for value in key):
                raise ValueError("trigger evaluator key must be (event, confirmation)")
            if not callable(evaluator):
                raise ValueError("trigger evaluator must be callable")
            copied[(key[0].strip(), key[1].strip())] = evaluator
        if not copied:
            raise ValueError("trigger evaluator registry must be non-empty")
        self._evaluators = MappingProxyType(copied)

    @property
    def keys(self) -> frozenset[Tuple[str, str]]:
        return frozenset(self._evaluators)

    def evaluate(
        self, leg: LegSpec, side: Side, snapshot: SymbolSnapshot
    ) -> TriggerAssessment:
        key = (leg.trigger.event, leg.trigger.confirmation)
        try:
            evaluator = self._evaluators[key]
        except KeyError:
            raise KeyError(f"unknown trigger evaluator: {key[0]}+{key[1]}") from None
        return evaluator(leg, side, snapshot)


def _timeframe(value: str) -> Timeframe:
    try:
        return Timeframe(value)
    except ValueError:
        raise ValueError(f"unsupported trigger timeframe: {value}") from None


# NOTE (2026-08-01 via-negativa): the un-guarded ``touch_reclaim_evaluator`` was DELETED. It read
# ``candles[-1]`` with no ``not_before`` boundary, so a bar closed BEFORE the scenario existed could
# confirm the trigger (quant S2-6). Production had already been rewired to the ``not_before``-guarded
# ``new_closed_reclaim_evaluator``; keeping the unguarded twin as dead code left the defect available
# for accidental re-registration.


def mark_inside_band_evaluator(
    leg: LegSpec, side: Side, snapshot: SymbolSnapshot
) -> TriggerAssessment:
    del side
    mark_observed = snapshot.fields.get("mark")
    if (
        mark_observed is None
        or mark_observed.meta.quality is not FieldQuality.VALID
        or not isinstance(mark_observed.value, (int, float))
    ):
        raise ValueError("valid mark is required for trigger evaluation")
    mark = float(mark_observed.value)
    inside = leg.band.low <= mark <= leg.band.high
    refs = (f"mark:{snapshot.frame_id}", leg.anchor_id) if inside else ()
    # confirmed_beyond_band stays False (the default): this evaluator's confirmation IS
    # mark-inside-band, so the entry lane's acceptable region is the band itself.
    return TriggerAssessment(inside, inside, refs, {"mark": mark})


def _closed_reclaim_after_boundary(
    leg: LegSpec,
    side: Side,
    snapshot: SymbolSnapshot,
    *,
    include_boundary: bool,
) -> TriggerAssessment:
    not_before = leg.trigger.not_before
    if not_before is None:
        raise ValueError("new closed reclaim trigger requires not_before")
    mark_observed = snapshot.fields.get("mark")
    if (
        mark_observed is None
        or mark_observed.meta.quality is not FieldQuality.VALID
        or not isinstance(mark_observed.value, (int, float))
    ):
        raise ValueError("valid mark is required for trigger evaluation")
    mark = float(mark_observed.value)
    timeframe = _timeframe(leg.trigger.timeframe)
    source = snapshot.candles.get(timeframe, ())
    if candle_cadence_errors(source, timeframe):
        raise ValueError("trigger candle cadence is invalid")
    candles = tuple(
        candle
        for candle in source
        if candle.close_time <= snapshot.coherent_watermark
        and (
            candle.close_time >= not_before
            if include_boundary
            else candle.close_time > not_before
        )
    )
    if not candles:
        return TriggerAssessment(
            leg.band.low <= mark <= leg.band.high,
            False,
            (),
            {"mark": mark, "not_before": not_before.isoformat()},
        )
    candle = candles[-1]
    if side is Side.LONG:
        touched = candle.low <= leg.band.high
        confirmed = touched and candle.close > leg.band.high
    else:
        touched = candle.high >= leg.band.low
        confirmed = touched and candle.close < leg.band.low
    refs = (
        f"closed_bar:{leg.trigger.timeframe}:{candle.close_time.isoformat()}",
        leg.anchor_id,
    ) if confirmed else ()
    return TriggerAssessment(
        approached=leg.band.low <= mark <= leg.band.high or touched,
        confirmed=confirmed,
        evidence_refs=refs,
        # A confirmation here means the closed bar's close is strictly OUTSIDE the band on the
        # confirmed side (LONG close > band.high / SHORT close < band.low), so "confirmed" and
        # "mark inside band" can never both hold. Declare that placement to the entry lane —
        # only when the bar actually confirmed (the no-candles early return above keeps the
        # default False, as does a touched-but-not-reclaimed bar).
        confirmed_beyond_band=confirmed,
        facts={
            "mark": mark,
            "bar_low": candle.low,
            "bar_high": candle.high,
            "bar_close": candle.close,
            "bar_close_time": candle.close_time.isoformat(),
            "not_before": not_before.isoformat(),
        },
    )


def new_closed_reclaim_evaluator(
    leg: LegSpec, side: Side, snapshot: SymbolSnapshot
) -> TriggerAssessment:
    return _closed_reclaim_after_boundary(
        leg,
        side,
        snapshot,
        include_boundary=False,
    )


def closed_reclaim_at_or_after_not_before_evaluator(
    leg: LegSpec, side: Side, snapshot: SymbolSnapshot
) -> TriggerAssessment:
    return _closed_reclaim_after_boundary(
        leg,
        side,
        snapshot,
        include_boundary=True,
    )


__all__ = [
    "TriggerAssessment",
    "TriggerEvaluator",
    "TriggerEvaluatorRegistry",
    "closed_reclaim_at_or_after_not_before_evaluator",
    "mark_inside_band_evaluator",
    "new_closed_reclaim_evaluator",
]
