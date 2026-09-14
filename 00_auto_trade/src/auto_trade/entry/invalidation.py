"""Typed, fail-closed invalidation evaluator registry."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone
from types import MappingProxyType
from typing import Callable, Mapping, Optional

from auto_trade.market_data.indicators import warmed_wilder_atr
from auto_trade.entry.models import ValidationCursor
from auto_trade.market_data.models import CandleBar, SymbolSnapshot, Timeframe, timeframe_seconds
from auto_trade.setup.models import LegSpec, ScenarioCandidate
from auto_trade.strategies.models import Side


InvalidationEvaluator = Callable[[ScenarioCandidate, LegSpec, SymbolSnapshot], bool]


@dataclass(frozen=True)
class ClosedBarValidation:
    cursor: ValidationCursor
    invalidated_at: Optional[datetime] = None
    missing_range: Optional[tuple[datetime, datetime]] = None


def closed_bar_grid_floor(at: datetime, timeframe: Timeframe) -> datetime:
    """UTC venue grid, including Monday-open weekly candles."""
    anchor = datetime(1970, 1, 5 if timeframe is Timeframe.W1 else 1, tzinfo=timezone.utc)
    interval = timedelta(seconds=timeframe_seconds(timeframe))
    return anchor + ((at - anchor) // interval) * interval


@dataclass(frozen=True)
class ClosedBarTerminalEvaluator:
    """Explicit opt-in for a candle-only predicate's post-birth event fold.

    Calling the wrapper directly preserves the original current-state contract.
    The registry uses this declaration only in its entry terminal evaluation.
    Predicates consuming live fields/derived facts must retain their own temporal
    contract and must not opt into this candle-prefix interpretation.
    """

    evaluator: InvalidationEvaluator
    # None preserves arbitrary prefix/context callbacks. Zero explicitly declares
    # a candle-local predicate whose terminal OR can resume after a durable cut.
    context_bars: Optional[int] = None
    contract_version: int = 1

    def __post_init__(self) -> None:
        if self.context_bars is not None and self.context_bars != 0:
            raise ValueError("resumable terminal predicates require context_bars=0")
        if self.contract_version < 1:
            raise ValueError("terminal contract version must be positive")

    def __call__(self, scenario, leg, snapshot) -> bool:
        return self.evaluator(scenario, leg, snapshot)


class InvalidationEvaluatorRegistry:
    def __init__(self, evaluators: Mapping[str, InvalidationEvaluator]) -> None:
        copied = {}
        for key, evaluator in evaluators.items():
            if not isinstance(key, str) or not key.strip() or key != key.strip():
                raise ValueError("invalidation evaluator key must be normalized")
            if not callable(evaluator):
                raise ValueError("invalidation evaluator must be callable")
            if key in copied:
                raise ValueError("duplicate invalidation evaluator key")
            copied[key] = evaluator
        if not copied:
            raise ValueError("invalidation evaluator registry must be non-empty")
        self._evaluators = MappingProxyType(copied)

    @property
    def keys(self) -> frozenset[str]:
        return frozenset(self._evaluators)

    def validation_contract(self, scenario: ScenarioCandidate, leg: LegSpec) -> Optional[str]:
        """Stable proof identity; this is not an intent semantic revision token."""
        rule = scenario.invalidation.observation_rule
        try:
            evaluator = self._evaluators[rule]
        except KeyError:
            raise KeyError(f"unknown invalidation evaluator: {rule}") from None
        if evaluator is not closed_boundary_invalidation_evaluator and not (
            isinstance(evaluator, ClosedBarTerminalEvaluator) and evaluator.context_bars == 0
        ):
            return None
        payload = {
            "schema": 1,
            "scenario_id": scenario.scenario_id,
            "blueprint": (scenario.blueprint_id, scenario.blueprint_version),
            "symbol": scenario.symbol,
            "side": scenario.side.value,
            "birth": scenario.created_at.isoformat(),
            "invalidation": asdict(scenario.invalidation),
            "targets": [asdict(target) for target in scenario.payoff.targets],
            "leg": (leg.leg_id, leg.trigger.timeframe),
            "conditions": sorted(set(scenario.thesis_plan.eligibility_conditions)),
            "disqualifiers": sorted(set(scenario.thesis_plan.disqualifiers)),
            "predicate_version": getattr(evaluator, "contract_version", 1),
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def validate_closed_history(
        self, scenario: ScenarioCandidate, leg: LegSpec, snapshot: SymbolSnapshot,
        *, bars: tuple[CandleBar, ...], cursor: Optional[ValidationCursor],
        available_at: datetime,
    ) -> "ClosedBarValidation":
        """Evaluate a contiguous prefix and expose the first real missing range.

        Bars are evidence at available_at, not reconstructed historical frames.
        Only explicitly candle-local predicates use this incremental contract.
        """
        digest = self.validation_contract(scenario, leg)
        if digest is None:
            raise ValueError("invalidation predicate has no resumable candle contract")
        tf = Timeframe(leg.trigger.timeframe)
        interval = timedelta(seconds=timeframe_seconds(tf))
        birth_open = closed_bar_grid_floor(scenario.created_at, tf)
        target = closed_bar_grid_floor(snapshot.coherent_watermark, tf)
        if available_at < snapshot.captured_at or available_at < snapshot.coherent_watermark:
            raise ValueError("validation availability cannot precede current evidence")
        if cursor is not None and cursor.available_at > available_at:
            raise ValueError("validation availability cannot move backwards")
        resume = min(birth_open, target)
        if cursor is not None and (cursor.contract_digest, cursor.timeframe) == (digest, tf.value):
            if cursor.evaluated_through != closed_bar_grid_floor(cursor.evaluated_through, tf):
                raise ValueError("validation cursor is not on the candle grid")
            resume = max(resume, cursor.evaluated_through)
            if resume > target:
                raise ValueError("snapshot precedes validation cursor")
        by_open = {}
        for bar in bars:
            if bar.close_time > snapshot.coherent_watermark or bar.close_time > available_at:
                raise ValueError("validation candle is beyond known watermark")
            if bar.close_time <= scenario.created_at or bar.close_time <= resume:
                continue
            if bar.open_time != closed_bar_grid_floor(bar.open_time, tf) or bar.close_time - bar.open_time != interval:
                raise ValueError("invalid validation candle cadence")
            if bar.open_time in by_open and by_open[bar.open_time] != bar:
                raise ValueError("conflicting validation candle evidence")
            by_open[bar.open_time] = bar
        safe_through = resume
        missing = None
        invalidated_at = None
        # A proven terminal occurrence is useful even if earlier coverage is absent.
        # It does not certify that it was the earliest historical occurrence.
        evaluator = self._evaluators[scenario.invalidation.observation_rule]
        for opening, bar in sorted(by_open.items()):
            if opening > safe_through and missing is None:
                missing = (safe_through, opening)
            if evaluator is closed_boundary_invalidation_evaluator:
                invalidated = _boundary_breached(scenario, bar.close)
            else:
                evidence = replace(
                    snapshot, captured_at=available_at,
                    candles={tf: (bar,)}, klines_received_times={tf: available_at},
                    trend_facts={}, bar_flow_facts={}, range_vol_facts={},
                )
                invalidated = self.evaluate(scenario, leg, evidence)
            if invalidated:
                invalidated_at = bar.close_time
                break
            if missing is None:
                safe_through = bar.close_time
        if invalidated_at is None and missing is None and safe_through < target:
            missing = (safe_through, target)
        proof = ValidationCursor(digest, tf.value, safe_through, available_at)
        if (cursor is not None and invalidated_at is None
            and (cursor.contract_digest, cursor.timeframe, cursor.evaluated_through)
            == (digest, tf.value, safe_through)):
            # No newly certified bars: preserve the proof's original knowledge
            # clock rather than turning every live-quote tick into a DB write.
            proof = cursor
        return ClosedBarValidation(proof, invalidated_at, missing)

    def evaluate(
        self,
        scenario: ScenarioCandidate,
        leg: LegSpec,
        snapshot: SymbolSnapshot,
    ) -> bool:
        rule = scenario.invalidation.observation_rule
        try:
            evaluator = self._evaluators[rule]
        except KeyError:
            raise KeyError(f"unknown invalidation evaluator: {rule}") from None
        result = evaluator(scenario, leg, snapshot)
        if not isinstance(result, bool):
            raise TypeError("invalidation evaluator must return bool")
        return result

    def evaluate_since_creation(
        self,
        scenario: ScenarioCandidate,
        leg: LegSpec,
        snapshot: SymbolSnapshot,
    ) -> bool:
        """Fold closed-bar terminal predicates over this opportunity's lifetime.

        Entry invalidation is an occurrence, whereas the manage lane deliberately
        asks whether the latest close is still broken. Keep ``evaluate`` and the
        shared current-close evaluator unchanged for that distinction. Prefixes
        are evidence windows at the CURRENT decision time, not reconstructed past
        snapshots; no clock is rewound and no new historical intent is produced.

        Only bars closing strictly after birth belong to this opportunity. Scan
        them in order so a missed break cannot disappear behind a later recovery.
        The watcher persists the resulting terminal event through its existing
        revision CAS, including for working/partially filled legs.

        This certifies occurrences in the supplied closed history only. A gap or
        a breach already evicted from that window requires a durable coverage /
        validation cursor; this method does not manufacture that evidence.
        """
        rule = scenario.invalidation.observation_rule
        if rule not in self._evaluators:
            raise KeyError(f"unknown invalidation evaluator: {rule}")
        evaluator = self._evaluators[rule]
        if (
            evaluator is not closed_boundary_invalidation_evaluator
            and not isinstance(evaluator, ClosedBarTerminalEvaluator)
        ):
            # Registries also accept predicates on fields/events rather than
            # candles. Do not impose a candle dependency or silently skip their
            # evaluation just because no post-birth candle exists.
            return self.evaluate(scenario, leg, snapshot)
        closed = _closed_invalidation_series(leg, snapshot)
        timeframe = Timeframe(leg.trigger.timeframe)
        # All production rules except L2's POC composite use this primitive.
        # Reuse its exact comparison without constructing O(n) snapshot copies.
        if evaluator is closed_boundary_invalidation_evaluator:
            return any(
                _boundary_breached(scenario, bar.close)
                for bar in closed
                if bar.close_time > scenario.created_at
            )
        for index, bar in enumerate(closed):
            if bar.close_time <= scenario.created_at:
                continue
            evidence_window = replace(
                snapshot,
                # Birth bounds the terminal event, not the context a multi-bar
                # predicate may need to interpret it. Retain earlier context.
                candles={**snapshot.candles, timeframe: closed[:index + 1]},
                # Derived facts belong to the original full window. Do not carry
                # them as if they had been derived from a truncated prefix.
                trend_facts={
                    tf: facts for tf, facts in snapshot.trend_facts.items() if tf != timeframe
                },
                bar_flow_facts={
                    tf: facts for tf, facts in snapshot.bar_flow_facts.items() if tf != timeframe
                },
                range_vol_facts={
                    tf: facts for tf, facts in snapshot.range_vol_facts.items() if tf != timeframe
                },
            )
            if self.evaluate(scenario, leg, evidence_window):
                return True
        return False


def _closed_invalidation_series(
    leg: LegSpec, snapshot: SymbolSnapshot
) -> tuple[CandleBar, ...]:
    """Closed candles of the invalidation TF up to the coherent watermark (shared extraction).

    Raises ``ValueError`` when the TF is unsupported or no closed bar is available — the same
    fail-safe contract the boundary evaluator has always had (caller falls back to the mark).
    """
    try:
        timeframe = Timeframe(leg.trigger.timeframe)
    except ValueError:
        raise ValueError("unsupported invalidation timeframe") from None
    closed = tuple(
        candle
        for candle in snapshot.candles.get(timeframe, ())
        if candle.close_time <= snapshot.coherent_watermark
    )
    if not closed:
        raise ValueError("closed invalidation bar unavailable")
    return closed


def closed_boundary_invalidation_evaluator(
    scenario: ScenarioCandidate,
    leg: LegSpec,
    snapshot: SymbolSnapshot,
) -> bool:
    return _boundary_breached(scenario, _closed_invalidation_series(leg, snapshot)[-1].close)


def _boundary_breached(scenario: ScenarioCandidate, close: float) -> bool:
    if scenario.side is Side.LONG:
        return close < scenario.invalidation.boundary
    return close > scenario.invalidation.boundary


def closed_boundary_invalidation_decisive(
    scenario: ScenarioCandidate,
    leg: LegSpec,
    snapshot: SymbolSnapshot,
    *,
    atr_mult: float,
    atr_period: int = 14,
) -> Optional[bool]:
    """Is a CLOSED-bar boundary breach DECISIVE — beyond the boundary by >= ``atr_mult`` * ATR?

    S1 chop-shakeout fix (2026-07-24). The 2026-07-23 fix already requires a CLOSED bar (not an
    intra-bar wick) to breach the invalidation boundary, but a *marginal* close 0.01% beyond the
    line in a chop / end-of-trend TRANSITION is still noise, not thesis death — live exit_reviews
    showed 3/3 recent premature-stops were ``structural_invalidation -> full_exit`` that then
    reverted ~+0.6R. This adds a volatility-adaptive noise band on top of the closed-bar check:

      * ``True``  — the last closed bar breached the boundary by at least ``atr_mult`` * ATR: a
        real structural break — the classifier fires STRUCTURAL_INVALIDATION (unchanged behaviour).
      * ``False`` — the bar closed beyond the boundary but only MARGINALLY (inside the ATR noise
        band): chop/false-break — HOLD and let the resting protective stop (unchanged, still on the
        intra-bar mark) back-stop it. If the break is real it either closes decisively next bar or
        the stop catches it, so no unprotected hold is introduced.
      * ``None``  — decisiveness cannot be judged (no closed bar, no breach, or ATR unavailable on a
        zero-volatility / too-short window). The caller MUST fail safe by keeping the pre-existing
        behaviour (fire on any closed breach); this never weakens protection when noise is unknown.

    ATR reuses the shared fixed-warm-up Wilder SSOT over the invalidation TF's closed candles, so the
    band is volatility-adaptive (not a fixed price constant) and replay-deterministic.
    """
    try:
        series = _closed_invalidation_series(leg, snapshot)
    except ValueError:
        return None
    boundary = scenario.invalidation.boundary
    close = series[-1].close
    breach = (boundary - close) if scenario.side is Side.LONG else (close - boundary)
    if breach <= 0.0:
        return None  # the closed bar did not breach the boundary — decisiveness is N/A
    atr = warmed_wilder_atr(series, atr_period)
    if atr is None or atr <= 0.0:
        return None  # no usable noise scale — fail safe (caller keeps existing behaviour)
    return breach >= atr_mult * atr


def closed_boundary_invalidation_held(
    scenario: ScenarioCandidate,
    leg: LegSpec,
    snapshot: SymbolSnapshot,
) -> Optional[bool]:
    """Has a closed-bar boundary breach PERSISTED for one confirmation bar (next-bar reclaim tolerance)?

    premature-stop 근본수정 (2026-07-25). The S1 decisiveness gate already suppresses a MARGINAL close
    inside the ATR noise band, but a bar can close DECISIVELY beyond the boundary (clearing even the ATR
    band) and then RECLAIM on the very next bar — live exit_reviews: 4 BNBUSDT ``structural_invalidation
    -> full_exit`` that reverted +0.52..0.68R. S1 cannot catch these (they are not marginal). This adds a
    one-bar HOLD confirmation on top of the closed-bar + decisive gates:

      * ``True``  — the PRIOR closed bar (``series[-2]``) also closed beyond the boundary = 2 consecutive
        closed breaks: the break persisted → the classifier fires STRUCTURAL_INVALIDATION (with breached +
        decisive). Unchanged full-exit behaviour once a break holds.
      * ``False`` — the prior closed bar was INSIDE the boundary: this tick is a FRESH single-bar break —
        PROVISIONAL, do NOT fire yet, wait one bar. A next-bar reclaim closes back inside, so the current
        breach (``closed_boundary_invalidation_evaluator``) is False then and no exit fires either — the
        position survives the shakeout. A REAL break closes beyond again next bar and fires one bar later,
        backstopped meanwhile by the resting protective SL / LIQUIDATION_IMMINENT (intra-bar ``mark``,
        unchanged). Held is only meaningful when the CURRENT bar breached — the caller computes it under
        ``invalidation_closed_confirmed`` and ANDs it as ``held is not False``.
      * ``None``  — fewer than two closed invalidation bars (cannot inspect the prior bar): fail safe to
        the pre-fix single-bar fire, never weakening protection when history is thin.

    A provisional (not-yet-held) break can never mask a risk-increase during the 1-bar hold (3렌즈 확인,
    both P5 add types blocked): the invalidation boundary sits on the ADVERSE side of entry (below leg1 for
    LONG / above for SHORT, ``scenario/geometry.py``), so a bar closing beyond it means ``favorable_r`` is
    negative — (i) a PYRAMID needs ``favorable_r >= pyramid_proof_r`` (the system proof SSOT: the book's
    0.5R since PYR-1, or the position's charter-normalized bar since S2 — clamped strictly positive either
    way, so structurally impossible there);
    (ii) a PLANNED_LADDER add needs a dip-hold-resume WINDOW with no adverse close past the rung
    (``_ladder_dip_hold_resume``, M2-1 2026-09-03: any bar in the window may dip, the last bar must
    close in the thesis direction, and ONE close beyond the rung on the adverse side voids the whole
    window), which the bearish breakdown bar (closed BEYOND the boundary, past the rung band that sits
    on the thesis side of it) trips — it voids the window outright, a stronger block than the old
    single-bar "close inside the band" test. So a delayed STRUCTURAL_INVALIDATION never lets an add into
    a breaking structure (대표님 실패① 보존). ⚠️ This add-block now rests on the pyramid fav-gate + the
    ladder window's adverse-close veto rather than on STRUCTURAL_INVALIDATION firing — a future geometry
    change letting a ladder band reach the invalidation boundary must keep that veto (regression-locked
    in ``tests/auto_trade/position/test_adds.py``). The 1-bar hold also defers the fact's rung-retirement / thesis-death by one closed bar,
    backstopped by the resting protective SL / LIQUIDATION_IMMINENT (intra-bar mark).
    """
    try:
        series = _closed_invalidation_series(leg, snapshot)
    except ValueError:
        return None
    if len(series) < 2:
        return None  # need the prior closed bar to confirm a hold — fail safe to single-bar fire
    boundary = scenario.invalidation.boundary
    prior_close = series[-2].close
    if scenario.side is Side.LONG:
        return prior_close < boundary
    return prior_close > boundary


__all__ = [
    "ClosedBarTerminalEvaluator",
    "InvalidationEvaluator",
    "InvalidationEvaluatorRegistry",
    "closed_boundary_invalidation_evaluator",
    "closed_boundary_invalidation_decisive",
    "closed_boundary_invalidation_held",
]
