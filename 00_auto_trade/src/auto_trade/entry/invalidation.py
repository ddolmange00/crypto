"""Typed, fail-closed invalidation evaluator registry."""

from __future__ import annotations

from types import MappingProxyType
from typing import Callable, Mapping, Optional

from auto_trade.observe.indicators import warmed_wilder_atr
from auto_trade.observe.models import CandleBar, SymbolSnapshot, Timeframe
from auto_trade.scenario.models import LegSpec, ScenarioCandidate
from auto_trade.strategy.models import Side


InvalidationEvaluator = Callable[[ScenarioCandidate, LegSpec, SymbolSnapshot], bool]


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
    close = _closed_invalidation_series(leg, snapshot)[-1].close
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
    in ``tests/auto_trade/manage/test_adds.py``). The 1-bar hold also defers the fact's rung-retirement / thesis-death by one closed bar,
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
    "InvalidationEvaluator",
    "InvalidationEvaluatorRegistry",
    "closed_boundary_invalidation_evaluator",
    "closed_boundary_invalidation_decisive",
    "closed_boundary_invalidation_held",
]
