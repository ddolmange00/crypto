from datetime import datetime, timedelta, timezone

import auto_trade.learn as learn
from auto_trade.scenario.edge import EdgeEstimate
from auto_trade.strategy.models import Side


NOW = datetime(2026, 7, 17, 9, tzinfo=timezone.utc)


def test_missing_ungraduated_cell_resolves_to_typed_bootstrap_edge():
    edge = learn.resolve_edge_estimate(
        None,
        strategy_id="A_pullback_swing",
        scenario_id="scenario-live-1",
        regime="trend",
        side=Side.LONG,
        style="swing",
        liquidity_state="normal",
        calibrated_at=NOW,
        expires_at=NOW + timedelta(minutes=5),
    )

    assert isinstance(edge, EdgeEstimate)
    assert edge.n_eff == 0.0
    assert edge.graduated is False
    assert edge.calibration_band is None
    assert edge.capacity_notional == 0.0
    assert edge.fresh_and_matched(
        NOW,
        strategy_id="A_pullback_swing",
        scenario_id="scenario-live-1",
        side=Side.LONG,
        style="swing",
    )
    assert not edge.economically_selectable(0.0)


def test_existing_graduated_edge_remains_the_typed_lookup_result():
    calibrated = EdgeEstimate(
        strategy_id="A_pullback_swing",
        scenario_id="scenario-live-1",
        regime="trend",
        side=Side.LONG,
        style="swing",
        graduated=True,
        calibration_band="A",
        liquidity_state="normal",
        n_eff=80.0,
        gross_r_mean=0.7,
        cost_r=0.1,
        funding_r=0.0,
        net_r_mean=0.6,
        net_r_lcb=0.2,
        gross_r_lcb=0.35,
        cost_r_tail=0.15,
        capacity_notional=50_000.0,
        calibrated_at=NOW,
        expires_at=NOW + timedelta(minutes=5),
        model_version="calibration-v1",
        provenance=("cell-ledger",),
    )

    resolved = learn.resolve_edge_estimate(
        calibrated,
        strategy_id=calibrated.strategy_id,
        scenario_id=calibrated.scenario_id,
        regime=calibrated.regime,
        side=calibrated.side,
        style=calibrated.style,
        liquidity_state=calibrated.liquidity_state,
        calibrated_at=NOW,
        expires_at=calibrated.expires_at,
    )

    assert resolved is calibrated
