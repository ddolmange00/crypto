"""Bootstrap :class:`ExecutionFeasibility` producer from public book data.

Conservative, minimal-invention estimator that makes the ``ExecutionFeasibility``
``usable()`` gate (scenario/feasibility.py:85-101) actually function off real market
data before any calibrated execution model exists:

  * ``spread_r``            — the full top-of-book spread (bookTicker) in R units.
  * ``capacity_notional`` / ``expected_impact_r`` / ``impact_tail_r`` /
    ``participation_cap`` — walked from the depth book (a standard VWAP book-walk,
    not an invented formula).
  * ``fill_probability`` / ``adverse_selection_r`` / ``cancel_risk`` /
    ``gap_through_r`` — conservative constant dials (NUMERIC_TUNING pattern). The cost
    dials that actually enter ``conservative_cost_tail_r`` (spread + impact tail +
    adverse + gap) are biased HIGH so the tail never understates execution cost: this
    conservatism lives in ``adverse_selection_r``, ``gap_through_r``, and the impact
    tail (inflated by ``impact_tail_mult``). ``fill_probability`` does NOT feed the cost
    tail — it only has to clear the ``usable()`` ``> 0`` gate (a low bootstrap value
    still passes) — and ``cancel_risk`` is informational (neither gates nor costs).
    Paper measurement will replace them with shrunk empirical estimates.

Safety: only *graduated* edges consume the after-cost LCB in the risk engine
(risk/engine.py:93-97; a bootstrap edge is exempt from the economic LCB gate — see
tests/auto_trade/risk/test_engine.py::test_bootstrap_edge_bypasses...). A bootstrap
cell therefore does not consume the cost-tail LCB gate, but ``capacity_notional`` and
``usable()`` still apply (both gate live risk regardless of graduation), so an
over-conservative bootstrap feasibility can only tighten — never loosen — sizing. This
module performs no network I/O — it consumes already-parsed public book data.
"""

from __future__ import annotations

import math
from datetime import datetime

from auto_trade.market_data.models import BookLevel, OrderBookSnapshot
from auto_trade.setup.feasibility import ExecutionFeasibility, FeasibilityQuality
from auto_trade.strategies.models import Side


# Conservative constant dials (paper-measured shrinkage will replace them). Direction
# is deliberately one-sided — costs high, fill certainty low — so the bootstrap can
# only ever over-state execution cost, never under-state it.
DEFAULT_PARTICIPATION_CAP = 0.10  # claim at most 10% of visible book depth as capacity
DEFAULT_IMPACT_TAIL_MULT = 3.0  # tail impact = 3x the expected VWAP impact
DEFAULT_LATENCY_BUDGET_MS = 1000
BOOTSTRAP_FILL_PROBABILITY = 0.5  # marketable-but-uncertain lower bound
BOOTSTRAP_ADVERSE_SELECTION_R = 0.05  # conservative adverse-selection cost floor (R)
BOOTSTRAP_CANCEL_RISK = 0.5  # conservative resting-cancel probability
BOOTSTRAP_GAP_THROUGH_R = 0.10  # conservative stop gap-through cost floor (R)

_FILL_TOLERANCE = 1e-9


def _vwap_for_notional(levels: tuple[BookLevel, ...], target_notional: float) -> float:
    """Volume-weighted average fill price for taking ``target_notional`` off ``levels``.

    Levels are best-first (asks ascending / bids descending). Because the caller only
    ever asks for a notional bounded by ``participation_cap`` of the visible depth, the
    walk always completes; the actually-spent notional is tracked so a short book can
    never inflate the VWAP.
    """
    remaining = target_notional
    filled_quantity = 0.0
    spent_notional = 0.0
    for level in levels:
        if remaining <= _FILL_TOLERANCE:
            break
        level_notional = level.price * level.quantity
        take_notional = min(remaining, level_notional)
        if take_notional <= 0:
            continue
        filled_quantity += take_notional / level.price
        spent_notional += take_notional
        remaining -= take_notional
    if filled_quantity <= 0 or spent_notional <= 0:
        raise ValueError("cannot compute VWAP for a non-positive fill")
    return spent_notional / filled_quantity


def _unusable(
    *,
    scenario_id: str,
    as_of: datetime,
    expires_at: datetime,
    assumed_notional: float,
    participation_cap: float,
    latency_budget_ms: int,
    liquidity_state: str,
    provenance: tuple[str, ...],
    risk_per_unit: float,
) -> ExecutionFeasibility:
    """A well-formed but ``UNUSABLE`` feasibility (capacity 0 -> ``usable()`` is False)."""
    return ExecutionFeasibility(
        scenario_id=scenario_id,
        as_of=as_of,
        expires_at=expires_at,
        liquidity_state=liquidity_state,
        spread_r=0.0,
        expected_impact_r=0.0,
        impact_tail_r=0.0,
        fill_probability=0.0,
        adverse_selection_r=BOOTSTRAP_ADVERSE_SELECTION_R,
        participation_cap=participation_cap,
        capacity_notional=0.0,
        assumed_notional=assumed_notional,
        latency_budget_ms=latency_budget_ms,
        gap_through_r=BOOTSTRAP_GAP_THROUGH_R,
        cancel_risk=BOOTSTRAP_CANCEL_RISK,
        quality=FeasibilityQuality.UNUSABLE,
        provenance=provenance,
        r_denominator_quote=risk_per_unit,
    )


def build_execution_feasibility(
    *,
    scenario_id: str,
    side: Side,
    best_bid: float,
    best_ask: float,
    book: OrderBookSnapshot,
    risk_per_unit: float,
    assumed_notional: float,
    as_of: datetime,
    expires_at: datetime,
    provenance: tuple[str, ...],
    participation_cap: float = DEFAULT_PARTICIPATION_CAP,
    impact_tail_mult: float = DEFAULT_IMPACT_TAIL_MULT,
    latency_budget_ms: int = DEFAULT_LATENCY_BUDGET_MS,
) -> ExecutionFeasibility:
    """Build a conservative bootstrap :class:`ExecutionFeasibility` from public book data.

    ``best_bid``/``best_ask`` (from bookTicker) drive the spread; ``book`` (from depth)
    drives capacity and impact. A long entry lifts the ask side; a short entry hits the
    bid side. Degenerate inputs (crossed touch, empty take side, no capacity) grade
    ``UNUSABLE`` fail-closed rather than raise, so ``usable()`` simply returns False.
    """
    # NaN slips through a bare ``<= 0`` comparison (every NaN comparison is False) and
    # would then propagate through the spread/impact math into ExecutionFeasibility,
    # raising far downstream with an opaque message. Reject non-finite inputs explicitly.
    if not math.isfinite(risk_per_unit) or risk_per_unit <= 0:
        raise ValueError("risk_per_unit must be finite and positive")
    if not math.isfinite(assumed_notional) or assumed_notional <= 0:
        raise ValueError("assumed_notional must be finite and positive")
    if not 0 < participation_cap <= 1:
        raise ValueError("participation_cap must be in (0, 1]")
    # Same NaN-slip class as ``risk_per_unit`` above: ``NaN < 1`` is False, so a bare
    # ``< 1`` lets a non-finite multiplier through into ``impact_tail_r = expected * mult``
    # and propagate an opaque NaN downstream. ``participation_cap`` already fails closed
    # (``0 < NaN`` is False -> the ``not`` raises); this is the remaining slip point.
    if not math.isfinite(impact_tail_mult) or impact_tail_mult < 1:
        raise ValueError("impact_tail_mult must be at least 1 (tail >= expected)")

    take_levels = book.asks if side is Side.LONG else book.bids
    if best_ask <= best_bid or best_bid <= 0 or not take_levels:
        return _unusable(
            scenario_id=scenario_id,
            as_of=as_of,
            expires_at=expires_at,
            assumed_notional=assumed_notional,
            participation_cap=participation_cap,
            latency_budget_ms=latency_budget_ms,
            liquidity_state="degenerate",
            provenance=provenance,
            risk_per_unit=risk_per_unit,
        )

    spread_r = (best_ask - best_bid) / risk_per_unit
    visible_notional = sum(level.price * level.quantity for level in take_levels)
    capacity_notional = min(assumed_notional, participation_cap * visible_notional)
    if capacity_notional <= 0:
        return _unusable(
            scenario_id=scenario_id,
            as_of=as_of,
            expires_at=expires_at,
            assumed_notional=assumed_notional,
            participation_cap=participation_cap,
            latency_budget_ms=latency_budget_ms,
            liquidity_state="empty",
            provenance=provenance,
            risk_per_unit=risk_per_unit,
        )

    touch_price = take_levels[0].price
    vwap = _vwap_for_notional(take_levels, capacity_notional)
    expected_impact_r = abs(vwap - touch_price) / risk_per_unit
    impact_tail_r = expected_impact_r * impact_tail_mult
    liquidity_state = "normal" if capacity_notional >= assumed_notional else "thin"

    return ExecutionFeasibility(
        scenario_id=scenario_id,
        as_of=as_of,
        expires_at=expires_at,
        liquidity_state=liquidity_state,
        spread_r=spread_r,
        expected_impact_r=expected_impact_r,
        impact_tail_r=impact_tail_r,
        fill_probability=BOOTSTRAP_FILL_PROBABILITY,
        adverse_selection_r=BOOTSTRAP_ADVERSE_SELECTION_R,
        participation_cap=participation_cap,
        capacity_notional=capacity_notional,
        assumed_notional=assumed_notional,
        latency_budget_ms=latency_budget_ms,
        gap_through_r=BOOTSTRAP_GAP_THROUGH_R,
        cancel_risk=BOOTSTRAP_CANCEL_RISK,
        quality=FeasibilityQuality.VALID,
        provenance=provenance,
        # S03 (b): 위 세 tail 을 무차원으로 만든 그 분모를 그대로 실어 보낸다 — 소비자가 자기
        # R 로 되곱아 금액을 틀리게 읽던 이원화의 뿌리.
        r_denominator_quote=risk_per_unit,
    )


__all__ = ["build_execution_feasibility"]
