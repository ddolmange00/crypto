"""U5 — the scan lane's liquidation-ESTIMATE plane: wiring, identity, refusal, PIT evaluation.

The estimate is OBSERVATION-ONLY, so these tests care about two things above all: that the
surface reaches disk carrying its own assumptions and an identity a vendor model can never be
confused with, and that nothing about it can abort or slow a scan tick.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.app.scan import ScanPipeline, _assumption_count
from auto_trade.app.types import TickContext
from auto_trade.infra.config import RuntimeConfig, RuntimeMode
from auto_trade.infra.flow_observations import SqliteFlowObservationStore
from auto_trade.infra.liquidation_estimates import SqliteLiquidationEstimateStore
from auto_trade.infra.source_availability import SourceAvailabilityStore
from auto_trade.observe.liquidation_estimate import (
    ESTIMATE_STATUS_ESTIMATED,
    ESTIMATE_STATUS_REFUSED,
    LIQUIDATION_ESTIMATE_EVIDENCE_KIND,
    LIQUIDATION_ESTIMATE_METRIC,
    LIQUIDATION_ESTIMATE_PROVIDER,
    LIQUIDATION_ESTIMATE_UNIT,
)
from auto_trade.observe.models import LiquidationPrint, SourceMetricIdentity, eligible_for_decision
from auto_trade.risk.models import VenueBracket
from tests.auto_trade.scan_fixtures import (
    BASE,
    clock,
    fake_materializing_assembly,
    fake_source,
)


def bracket(symbol: str, now: datetime) -> VenueBracket:
    """A stand-in for ``ConfigVenueBracketPort.current`` — the port the runtime actually injects."""
    return VenueBracket(
        symbol=symbol, version="config-bracket:test", max_notional=1_000_000.0, max_leverage=20,
        maintenance_margin_rate=0.004, maintenance_amount=0.0, margin_mode="isolated",
        as_of=now, expires_at=now + timedelta(minutes=5),
        step_size=0.001, min_quantity=0.001, min_notional=5.0,
    )


def seed_open_interest(store: SqliteFlowObservationStore, *, rising: bool = True) -> None:
    """Twenty point-in-time OI rows before the tick, so the estimate has a window to attribute."""
    for index in range(20):
        moment = BASE - timedelta(minutes=(20 - index) * 5)
        quantity = 12_000.0 + (index * 40.0 if rising else -index * 40.0)
        store.record(
            "BTCUSDT", moment, open_interest=quantity,
            open_interest_event_time=moment, mark_price=64_000.0, available_at=moment,
        )


def pipeline(tmp_path, *, with_bracket: bool = True, sources: bool = True):
    flow = SqliteFlowObservationStore(tmp_path / "obs.sqlite3")
    estimates = SqliteLiquidationEstimateStore(
        tmp_path / "liq.sqlite3", knowledge_clock=lambda: BASE + timedelta(seconds=1)
    )
    availability = (
        SourceAvailabilityStore(tmp_path / "src.sqlite3", clock=lambda: BASE + timedelta(seconds=1))
        if sources else None
    )
    scan = ScanPipeline(
        source=fake_source(),
        assembly=fake_materializing_assembly(),
        config=RuntimeConfig(mode=RuntimeMode.SHADOW, symbols=("BTCUSDT",), numeric_tuning={}),
        clock=clock,
        monotonic=lambda: 0.0,
        flow_observation_store=flow,
        liquidation_estimate_store=estimates,
        venue_bracket_reader=bracket if with_bracket else None,
        source_availability_store=availability,
    )
    return scan, flow, estimates, availability


def tick() -> TickContext:
    return TickContext(tick_id="t1", started_monotonic=1.0, deadline_monotonic=21.0)


def test_a_scan_tick_seals_one_assumption_conditional_surface(tmp_path) -> None:
    scan, flow, estimates, _ = pipeline(tmp_path)
    try:
        seed_open_interest(flow)
        asyncio.run(scan.run_scan(tick()))
        row = estimates.latest("BTCUSDT", as_of=BASE + timedelta(minutes=1))
        assert row is not None
        assert row["status"] == ESTIMATE_STATUS_ESTIMATED
        assert row["cell_count"] > 0
        assert row["decision_at"] == BASE
        # The assumptions travel WITH the surface, not in a comment somewhere else.
        assumptions = row["assumptions"]
        assert assumptions["leverage_prior"]["basis"] == "engineering_prior_unverified"
        assert assumptions["maintenance_bracket"]["basis"].startswith("unverified_flat_single_tier")
        assert assumptions["policy"]["decay"]["half_life_seconds"] > 0
        assert assumptions["coverage"]["oi_samples_in_window"] >= 2
    finally:
        estimates.close()
        flow.close()


def test_a_missing_bracket_port_records_a_refusal_with_its_reason(tmp_path) -> None:
    """No maintenance rate means no liquidation price — and a stated reason, not a default."""
    scan, flow, estimates, _ = pipeline(tmp_path, with_bracket=False)
    try:
        seed_open_interest(flow)
        asyncio.run(scan.run_scan(tick()))
        row = estimates.latest("BTCUSDT", as_of=BASE + timedelta(minutes=1))
        assert row is not None
        assert row["status"] == ESTIMATE_STATUS_REFUSED
        assert row["reason"] == "maintenance_bracket_table_missing"
        assert row["cell_count"] == 0
    finally:
        estimates.close()
        flow.close()


def test_the_surface_registers_a_series_a_vendor_model_can_never_be_confused_with(tmp_path) -> None:
    scan, flow, estimates, availability = pipeline(tmp_path)
    try:
        seed_open_interest(flow)
        asyncio.run(scan.run_scan(tick()))
        with availability.read_only_connection() as connection:
            rows = connection.execute("SELECT identity_json FROM source_series").fetchall()
        identities = [SourceMetricIdentity(**json.loads(row[0])) for row in rows]
        mine = [item for item in identities if item.metric == LIQUIDATION_ESTIMATE_METRIC]
        assert len(mine) == 1
        identity = mine[0]
        assert identity.provider == LIQUIDATION_ESTIMATE_PROVIDER != "coinglass"
        assert identity.metric != "liquidation_heatmap_model1"
        assert identity.unit == LIQUIDATION_ESTIMATE_UNIT
        assert identity.asset == "BTC"  # the desk projection keys on the bare asset
        reading = availability.latest(identity, decision_at=BASE + timedelta(minutes=1))
        assert reading.availability.evidence_kind == LIQUIDATION_ESTIMATE_EVIDENCE_KIND
        # Observation-only is a property of the recorded fact, checkable without trusting a comment.
        assert reading.availability.computation_admissibility == "unusable"
        assert eligible_for_decision(reading.availability, BASE + timedelta(minutes=1)) is False
        # The stored value is exactly the grid shape the desk heatmap renderer consumes.
        value = reading.recorded_value
        assert value["x_axis"] == [BASE.timestamp()]
        assert len(value["amounts"][0]) == len(value["y_axis"])
    finally:
        estimates.close()
        flow.close()
        availability.close()


def test_the_assumption_count_on_the_series_matches_the_stored_surface(tmp_path) -> None:
    """(g) the same assumption set is readable from the surface AND from the series domain.

    The Desk label quotes the count; if the two could disagree, the screen would be able to
    advertise a different number of assumptions than the payload it is drawn from.
    """
    scan, flow, estimates, availability = pipeline(tmp_path)
    try:
        seed_open_interest(flow)
        asyncio.run(scan.run_scan(tick()))
        row = estimates.latest("BTCUSDT", as_of=BASE + timedelta(minutes=1))
        with availability.read_only_connection() as connection:
            domain = connection.execute(
                "SELECT coverage_domain_json FROM source_revisions r JOIN source_series s "
                "USING(series_digest) WHERE json_extract(s.identity_json,'$.metric')=?",
                (LIQUIDATION_ESTIMATE_METRIC,),
            ).fetchone()
        payload = json.loads(domain[0])
        assert payload["not_a_liquidation_ledger"] is True
        assert payload["realized_comparison_denominator_is_sampled"] is True
        assert payload["assumption_count"] == _assumption_count(row["assumptions"])
        assert payload["assumption_count"] > 10
    finally:
        estimates.close()
        flow.close()
        availability.close()


def test_a_broken_estimate_store_never_costs_the_tick_its_frame(tmp_path) -> None:
    class ExplodingStore:
        def record(self, *args, **kwargs):
            raise RuntimeError("estimate plane is down")

        def due_evaluations(self, *args, **kwargs):
            raise RuntimeError("estimate plane is down")

    flow = SqliteFlowObservationStore(tmp_path / "obs.sqlite3")
    try:
        seed_open_interest(flow)
        scan = ScanPipeline(
            source=fake_source(),
            assembly=fake_materializing_assembly(),
            config=RuntimeConfig(mode=RuntimeMode.SHADOW, symbols=("BTCUSDT",), numeric_tuning={}),
            clock=clock, monotonic=lambda: 0.0,
            flow_observation_store=flow,
            liquidation_estimate_store=ExplodingStore(),
            venue_bracket_reader=bracket,
        )
        report = asyncio.run(scan.run_scan(tick()))
        assert report.outcomes  # the frame survived
        assert report.deadline_skipped == ()
    finally:
        flow.close()


def test_the_estimate_costs_a_small_fraction_of_the_scan_budget(tmp_path) -> None:
    """A4: the per-symbol cost is MEASURED here, not asserted in prose.

    The ceiling is deliberately generous versus the observed cost (single-digit ms on this host):
    the test exists to catch an order-of-magnitude regression — an unbounded history read, an
    accidental O(cells x prints) sweep — not to pin a machine-specific number.
    """
    scan, flow, estimates, _ = pipeline(tmp_path, sources=False)
    try:
        seed_open_interest(flow)
        asyncio.run(scan.run_scan(tick()))
        cost = scan._liquidation_estimate_cost_ms["BTCUSDT"]  # noqa: SLF001 — the measurement itself
        assert cost > 0
        # 40s tick budget; 1% of it is 400 ms.
        assert cost < 400.0
    finally:
        estimates.close()
        flow.close()


# -- the evaluation lane -----------------------------------------------------


def record_prints(flow: SqliteFlowObservationStore, prices, *, minutes: int = 10) -> None:
    moment = BASE + timedelta(minutes=minutes)
    flow.record_liquidation_prints(
        [
            LiquidationPrint(
                symbol="BTCUSDT", event_time_ms=int(moment.timestamp() * 1000) + index,
                received_at=moment, side="SELL", price=price, quantity=0.5,
                payload_digest=f"print-{index}",
            )
            for index, price in enumerate(prices)
        ],
        available_at=moment,
    )


def test_a_sealed_surface_is_scored_only_after_its_horizon_closes(tmp_path) -> None:
    scan, flow, estimates, _ = pipeline(tmp_path, sources=False)
    try:
        seed_open_interest(flow)
        asyncio.run(scan.run_scan(tick()))
        row = estimates.latest("BTCUSDT", as_of=BASE + timedelta(minutes=1))
        cells = estimates.cells(row["estimate_id"])
        assert cells
        record_prints(flow, [cells[0].price_bin_mid, 1_000.0])

        # Thirty minutes in, the 1h horizon has not closed: nothing may be scored.
        assert scan._evaluate_due_liquidation_estimates(  # noqa: SLF001
            BASE + timedelta(minutes=30)
        ) == 0
        assert estimates.evaluations("BTCUSDT", as_of=BASE + timedelta(hours=2)) == []

        written = scan._evaluate_due_liquidation_estimates(BASE + timedelta(hours=1, minutes=1))  # noqa: SLF001
        assert written == 1
        scores = estimates.evaluations("BTCUSDT", as_of=BASE + timedelta(hours=2))
        assert len(scores) == 1
        score = scores[0]
        assert score["horizon_seconds"] == 3600
        assert score["prints_observed"] == 2
        assert score["capture_ratio"] is not None
        assert score["denominator_basis"].startswith("binance_sampled_force_order_stream")
    finally:
        estimates.close()
        flow.close()


def test_a_print_committed_after_the_evaluation_instant_is_invisible_to_the_score(tmp_path) -> None:
    """The knowledge clock, not the event clock: a late commit cannot re-grade a closed horizon."""
    scan, flow, estimates, _ = pipeline(tmp_path, sources=False)
    try:
        seed_open_interest(flow)
        asyncio.run(scan.run_scan(tick()))
        row = estimates.latest("BTCUSDT", as_of=BASE + timedelta(minutes=1))
        cells = estimates.cells(row["estimate_id"])
        # An event INSIDE the horizon whose durable write lands a day later.
        moment = BASE + timedelta(minutes=10)
        flow.record_liquidation_prints(
            [
                LiquidationPrint(
                    symbol="BTCUSDT", event_time_ms=int(moment.timestamp() * 1000),
                    received_at=moment, side="SELL", price=cells[0].price_bin_mid, quantity=0.5,
                    payload_digest="late-commit",
                )
            ],
            available_at=BASE + timedelta(days=1),
        )
        assert scan._evaluate_due_liquidation_estimates(  # noqa: SLF001
            BASE + timedelta(hours=1, minutes=1)
        ) == 1
        score = estimates.evaluations("BTCUSDT", as_of=BASE + timedelta(hours=2))[0]
        assert score["prints_observed"] == 0
        assert score["capture_ratio"] is None
    finally:
        estimates.close()
        flow.close()


def test_the_evaluation_lane_is_capped_per_turn(tmp_path) -> None:
    """A backlog after downtime must not turn one tick into a catch-up batch."""
    scan, flow, estimates, _ = pipeline(tmp_path, sources=False)
    try:
        seed_open_interest(flow)
        asyncio.run(scan.run_scan(tick()))
        later = BASE + timedelta(days=2)
        # Three horizons are due at once; the budget retires at most two per turn.
        assert scan._evaluate_due_liquidation_estimates(later) == 2  # noqa: SLF001
        assert scan._evaluate_due_liquidation_estimates(later) == 1  # noqa: SLF001
        assert scan._evaluate_due_liquidation_estimates(later) == 0  # noqa: SLF001
        assert len(estimates.evaluations("BTCUSDT", as_of=later)) == 3
    finally:
        estimates.close()
        flow.close()


@pytest.mark.parametrize("symbol", ["BTCUSDT"])
def test_the_bracket_table_carries_the_ports_own_provenance(tmp_path, symbol) -> None:
    scan, flow, estimates, _ = pipeline(tmp_path, sources=False)
    try:
        table = scan._maintenance_bracket_table(symbol, BASE)  # noqa: SLF001
        assert table is not None
        assert table.symbol == symbol
        assert "SIGNED endpoint" in table.source
        assert table.basis == "unverified_flat_single_tier_not_the_venue_ladder"
        assert table.tiers[0].maintenance_margin_rate == 0.004
    finally:
        estimates.close()
        flow.close()
