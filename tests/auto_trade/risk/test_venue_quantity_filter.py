"""ADD-1 — the dust filters: venue order grid + the minimum MEANINGFUL add unit.

The live defect these lock (durable ledger 2026-07-26/27, ``execution_order_facts`` action='add'
joined to filled projections): ONE ETHUSDT position absorbed 10 secondary adds whose notionals were
$0.0033 / $0.11 / $0.13 / $0.16 / $0.37 / $0.64 / $1.29 / $2.84 / $3.93 / $6.52, and one DOGEUSDT
position absorbed 15 of the same shape — every one of them paying a full taker round trip to move a
blended average by nothing. Two independent causes, two filters:

* the runtime had NO exchange quantity filter at all (``min_notional | step_size | lot_size`` grepped
  to 0 hits before this slice), so a size the venue would reject outright still became a reservation
  and an order -> :func:`resolve_leg_sizing` now quantizes DOWN onto the step grid and denies
  ``below_venue_minimum``;
* the venue minimum is $5-20, which is still dust against a $9,180 account -> the ADD lane
  additionally requires a unit worth ``limits.min_add_fraction_of_open`` of the open position, else
  ``add_below_min_unit``.

Every fixture number here is the MEASURED live geometry (ETHUSDT ~1914, the exchange's own
2026-07-27 filters: step/minQty 0.001, minNotional 20) so the reproduction is the real one, not a
synthetic analogue. Neither filter may ever ROUND UP to reach a minimum (06 Goal.md M3), and neither
touches a risk-REDUCING path — both are asserted below.
"""

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.position.intent import (
    ManageIntent,
    build_flatten_directive,
    build_reduce_directive,
)
from auto_trade.position.models import (
    DownstreamRoute,
    ManageAction,
    ManageDecision,
    Priority,
    ProposedGeometry,
    Situation,
)
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.risk.management import (
    evaluate_management_intent,
    expected_manage_intent_payload_digest,
)
from auto_trade.risk.models import (
    OpenPositionContext,
    PortfolioRiskSnapshot,
    PositionRisk,
    RiskLimits,
    VenueBracket,
)
from auto_trade.setup.edge import CellKey, EdgeEstimate
from auto_trade.setup.feasibility import ExecutionFeasibility, FeasibilityQuality
from auto_trade.strategies.models import Side


NOW = datetime(2026, 7, 27, 4, 40, tzinfo=timezone.utc)

# ── the live ETHUSDT geometry (2026-07-26 19:37 UTC ledger rows) ──────────────
SYMBOL = "ETHUSDT"
EQUITY = 9_180.0            # the account at the time of the dust chain
ENTRY = 1_914.0
STOP = 1_900.0
OPEN_QUANTITY = 0.15
ADD_BAND = (1_910.0, 1_912.0)   # worst fill (LONG) = band high = 1912
WORST_FILL = ADD_BAND[1]
# The exact filled quantity of one of the dust adds: 8.579e-05 ETH @ 1914.90 = $0.1643.
DUST_QUANTITY = 8.579324158142499e-05
# Binance USD-M ETHUSDT, GET /fapi/v1/exchangeInfo read 2026-07-27 (serverTime 1785088817221).
STEP_SIZE = 0.001
MIN_QUANTITY = 0.001
MIN_NOTIONAL = 20.0


def _cell_key() -> CellKey:
    return CellKey(strategy_id="A_pullback_swing", regime="trend", side=Side.LONG, style="swing")


def _intent(**overrides) -> ManageIntent:
    base = dict(
        manage_intent_id="mngi-add1-000000000001",
        payload_digest="recomputed-below",
        decision_id="decision-add1",
        idempotency_key="idem-add1",
        position_id="position-eth-1",
        position_version=11,
        scenario_id="scenario-add1",
        leg_id="leg1",
        planned_add_leg_id="secondary:scenario-fresh-add1",
        symbol=SYMBOL,
        side=Side.LONG,
        cell_key=_cell_key(),
        add_band=ADD_BAND,
        created_at=NOW - timedelta(seconds=1),
        expires_at=NOW + timedelta(seconds=60),
    )
    base.update(overrides)
    intent = ManageIntent(**base)
    return replace(intent, payload_digest=expected_manage_intent_payload_digest(intent))


def _position(**overrides) -> OpenPositionContext:
    base = dict(
        position_id="position-eth-1",
        position_version=11,
        symbol=SYMBOL,
        side=Side.LONG,
        open_quantity=OPEN_QUANTITY,
        entry_price=ENTRY,
        current_stop=STOP,
        leverage=10.0,
        consumed_leg_ids=(),
        unknown_order_count=0,
    )
    base.update(overrides)
    return OpenPositionContext(**base)


def _edge(**overrides) -> EdgeEstimate:
    values = dict(
        strategy_id="A_pullback_swing",
        scenario_id="scenario-add1",
        regime="trend",
        side=Side.LONG,
        style="swing",
        graduated=True,
        calibration_band="B",
        liquidity_state="normal",
        n_eff=100.0,
        gross_r_mean=1.2,
        cost_r=0.1,
        funding_r=0.0,
        net_r_mean=1.1,
        net_r_lcb=1.0,
        gross_r_lcb=1.2,
        cost_r_tail=0.2,
        capacity_notional=1_000_000.0,
        calibrated_at=NOW - timedelta(days=1),
        expires_at=NOW + timedelta(hours=1),
        model_version="edge-v1",
        provenance=("locked-walk-forward",),
    )
    values.update(overrides)
    values["gross_r_lcb"] = values["net_r_lcb"] + values["cost_r_tail"] + values["funding_r"]
    return EdgeEstimate(**values)


def _feasibility(**overrides) -> ExecutionFeasibility:
    values = dict(
        scenario_id="scenario-add1",
        as_of=NOW - timedelta(seconds=1),
        expires_at=NOW + timedelta(seconds=30),
        liquidity_state="normal",
        spread_r=0.01,
        expected_impact_r=0.02,
        impact_tail_r=0.05,
        fill_probability=0.8,
        adverse_selection_r=0.02,
        participation_cap=0.1,
        capacity_notional=1_000_000.0,
        assumed_notional=1_000_000.0,
        latency_budget_ms=500,
        gap_through_r=0.1,
        cancel_risk=0.05,
        quality=FeasibilityQuality.VALID,
        provenance=("public-depth-live",),
        r_denominator_quote=1.0,
    )
    values.update(overrides)
    return ExecutionFeasibility(**values)


def _portfolio(**overrides) -> PortfolioRiskSnapshot:
    values = dict(
        version=9,
        as_of=NOW,
        equity=EQUITY,
        available_balance=4_000.0,
        daily_pnl=0.0,
        drawdown_fraction=0.0,
        positions=(
            PositionRisk(
                position_id="position-eth-1",
                position_version=11,
                symbol=SYMBOL,
                side=Side.LONG,
                quantity=OPEN_QUANTITY,
                entry_price=ENTRY,
                mark_price=ENTRY,
                stop_price=STOP,
                leverage=10,
                correlation_cluster="majors",
            ),
        ),
        reservations=(),
        kill_entries=False,
        kill_epoch=7,
        allowed_symbols=frozenset({SYMBOL}),
        bracket_version="brackets-add1",
        health_version="health-add1",
        correlation_clusters={SYMBOL: "majors"},
        protection_debt_quantity=0.0,
    )
    values.update(overrides)
    return PortfolioRiskSnapshot(**values)


def _bracket(**overrides) -> VenueBracket:
    values = dict(
        symbol=SYMBOL,
        version="brackets-add1",
        max_notional=1_000_000.0,
        max_leverage=20,
        maintenance_margin_rate=0.005,
        maintenance_amount=0.0,
        margin_mode="isolated",
        as_of=NOW - timedelta(minutes=1),
        expires_at=NOW + timedelta(hours=1),
        step_size=STEP_SIZE,
        min_quantity=MIN_QUANTITY,
        min_notional=MIN_NOTIONAL,
    )
    values.update(overrides)
    return VenueBracket(**values)


def _evaluate(**overrides):
    kwargs = dict(
        intent=_intent(),
        position=_position(),
        edge=_edge(),
        feasibility=_feasibility(),
        portfolio=_portfolio(),
        bracket=_bracket(),
        limits=RiskLimits(),
        now=NOW,
    )
    kwargs.update(overrides)
    return evaluate_management_intent(**kwargs)


# ─────────────────────────── the live reproduction ───────────────────────────


def test_the_live_dust_add_is_denied_below_the_venue_minimum():
    """THE 2026-07-26 REPRODUCTION: the $0.16 ETH add the runtime actually filled.

    The crumb arrives the way it did live — some cap (here the proof cushion, the same shape as the
    freed-margin sliver) only affords 8.58e-05 ETH. That is 1/12th of ONE 0.001 step, so the venue
    grid truncates it to nothing and 06 refuses instead of minting an order the exchange would
    reject. Before ADD-1 this evaluation was ALLOWED and became a filled shadow order.
    """
    decision = _evaluate(intent=_intent(max_add_quantity=DUST_QUANTITY))
    assert not decision.allowed
    assert decision.reasons == ("below_venue_minimum",)
    # Sanity on the reproduction itself: this really is the ~$0.16 notional from the ledger.
    assert DUST_QUANTITY * 1_914.9014710000001 == pytest.approx(0.164, abs=0.001)


def test_a_size_that_clears_both_floors_is_still_approved():
    """The control: the filters remove dust, not the ADD lane.

    0.05 ETH is 33% of the open position (past the 0.25 unit floor) and $95.6 of notional (past the
    $20 venue minimum), so it approves — and its exposure fields stay internally consistent with the
    quantized quantity.
    """
    decision = _evaluate(intent=_intent(max_add_quantity=0.05))
    assert decision.allowed, decision.reasons
    approval = decision.approval
    assert approval.quantity == pytest.approx(0.05)
    assert approval.notional == pytest.approx(0.05 * WORST_FILL)
    assert approval.risk_cash == pytest.approx(0.05 * (WORST_FILL - STOP))
    assert approval.initial_margin == pytest.approx(approval.notional / approval.leverage)


def test_the_step_grid_truncates_down_and_never_up():
    """Quantization is a FLOOR (06 Goal.md M3: never round UP to meet a filter).

    A 0.0459 cap lands between grid points; the approved size is 0.045, never 0.046 — so the order
    can only ever be SMALLER than every budget allowed, never larger.
    """
    decision = _evaluate(intent=_intent(max_add_quantity=0.0459))
    assert decision.allowed, decision.reasons
    assert decision.approval.quantity == pytest.approx(0.045)
    assert decision.approval.quantity < 0.0459
    # And the truncation is EXACT on the grid (no accumulated binary drift).
    assert decision.approval.quantity / STEP_SIZE == pytest.approx(45.0)


def test_an_exact_step_multiple_is_not_shaved_by_float_noise():
    """The noise repair: an exact multiple must survive the divide/multiply round trip.

    ``0.045 / 0.001`` is 44.99999999999999 in IEEE, so a literal floor would silently return 0.044 —
    a whole step lost on every order. The bounded snap (1e-9 of one step) keeps the exact multiple.
    """
    bracket = _bracket()
    assert bracket.quantize_quantity(0.045) == pytest.approx(0.045)
    assert bracket.quantize_quantity(3.0) == pytest.approx(3.0)
    # ... while a genuine shortfall larger than the noise window still truncates.
    assert bracket.quantize_quantity(0.0459) == pytest.approx(0.045)
    assert bracket.quantize_quantity(0.0009) == 0.0  # below one whole step -> nothing


# ────────────────────── the minimum MEANINGFUL unit (Turtle) ──────────────────


def test_an_add_below_the_minimum_unit_fraction_is_denied():
    """$38 of notional clears the VENUE floor and is still not a unit of a $287 position.

    0.02 of a 0.15 open position is 13% — under the 0.25 Turtle-unit floor — so it denies
    ``add_below_min_unit``. This is the second half of the live defect: minNotional alone would have
    let the $6.52 / $3.93 / $2.84 adds through.
    """
    decision = _evaluate(intent=_intent(max_add_quantity=0.02))
    assert not decision.allowed
    assert decision.reasons == ("add_below_min_unit",)


def test_the_minimum_unit_boundary_is_inclusive():
    """EXACTLY 0.25 of the open position is a unit — the floor admits its own boundary.

    Measured on an open size whose quarter lands ON the step grid (0.16 -> 0.04), because the floor is
    checked AFTER quantization: with an off-grid boundary (0.15 -> 0.0375) the submittable size is
    0.037, genuinely below the boundary, and denying that is correct rather than a boundary bug.
    """
    decision = _evaluate(
        position=_position(open_quantity=0.16),
        portfolio=_portfolio(
            positions=(
                PositionRisk(
                    position_id="position-eth-1",
                    position_version=11,
                    symbol=SYMBOL,
                    side=Side.LONG,
                    quantity=0.16,
                    entry_price=ENTRY,
                    mark_price=ENTRY,
                    stop_price=STOP,
                    leverage=10,
                    correlation_cluster="majors",
                ),
            )
        ),
        intent=_intent(max_add_quantity=0.04),
    )
    assert decision.allowed, decision.reasons
    assert decision.approval.quantity == pytest.approx(0.04)


def test_the_minimum_unit_fraction_is_an_operator_dial():
    # A looser floor admits the same crumb (proving the DIAL is what gated it, not an accident of
    # another budget), and a stricter one refuses a size the default admits.
    loose = _evaluate(
        intent=_intent(max_add_quantity=0.02),
        limits=RiskLimits(min_add_fraction_of_open=0.1),
    )
    assert loose.allowed, loose.reasons
    strict = _evaluate(
        intent=_intent(max_add_quantity=0.05),
        limits=RiskLimits(min_add_fraction_of_open=0.5),
    )
    assert not strict.allowed
    assert strict.reasons == ("add_below_min_unit",)


@pytest.mark.parametrize("bad", [0.0, -0.25, 1.5])
def test_a_corrupt_minimum_unit_fraction_fails_loud(bad):
    # 0 would silently disable the dust floor; above 1 would demand an add larger than the position.
    with pytest.raises(ValueError, match="min_add_fraction_of_open"):
        RiskLimits(min_add_fraction_of_open=bad)


# ───────────────── the risk-REDUCING lane is never filtered ──────────────────


def _reduce_frame(open_quantity: float) -> ManageFrame:
    return ManageFrame(
        frame_id="frame-exit-1",
        observed_at=NOW,
        mark_price=1_905.0,
        kill_exit_required=False,
        protected_quantity=open_quantity,
        position=PositionSnapshot(
            position_id="position-eth-1",
            position_version=11,
            symbol=SYMBOL,
            side=Side.LONG,
            entry_price=ENTRY,
            open_quantity=open_quantity,
            scenario_id="scenario-add1",
            leg_id="leg1",
            current_stop=STOP,
        ),
    )


def _exit_decision(action: ManageAction, geometry: ProposedGeometry) -> ManageDecision:
    return ManageDecision(
        decision_id="decision-exit-1",
        position_id="position-eth-1",
        frame_id="frame-exit-1",
        position_version=11,
        situation=Situation.STRUCTURAL_INVALIDATION,
        action=action,
        priority=Priority.P1_HARD_INVALIDATION,
        evidence_refs=("frame:frame-exit-1",),
        suppressed_situations=(),
        required_downstream_route=DownstreamRoute.RISK_REDUCE,
        proposed_geometry=geometry,
        idempotency_key="idem-exit-1",
    )


def test_a_flatten_of_a_sub_minimum_residual_is_never_blocked_by_the_venue_filter():
    """An EXIT must always be able to leave — even a residual below the venue minimum.

    Structural, not incidental: the risk-reducing lane does not route through the min-combine at all
    (``resolve_leg_sizing`` is the risk-INCREASE sizing core), so there is no code path by which the
    quantity filter can refuse an exit. A real venue also applies different rules to reduce-only
    orders, which is why importing the entry grid here would be wrong as well as dangerous.
    """
    dust_residual = MIN_QUANTITY / 10  # 0.0001 ETH = ~$0.19: below BOTH minQty and minNotional
    directive = build_flatten_directive(
        _exit_decision(ManageAction.FULL_EXIT, ProposedGeometry()),
        _reduce_frame(dust_residual),
        issued_at=NOW,
        ttl_sec=30.0,
    )
    assert directive.approval.quantity == pytest.approx(dust_residual)
    assert directive.supersede.full_close is True


def test_a_partial_reduce_below_the_venue_minimum_is_never_blocked_either():
    # The partial lane mirrors it: a $9.5 reduce (under the $20 venue minNotional) still assembles.
    directive = build_reduce_directive(
        _exit_decision(ManageAction.PARTIAL_EXIT, ProposedGeometry(exit_fraction=0.5)),
        _reduce_frame(0.01),
        issued_at=NOW,
        ttl_sec=30.0,
    )
    assert directive.approval.quantity == pytest.approx(0.005)
    assert directive.approval.quantity * WORST_FILL < MIN_NOTIONAL
