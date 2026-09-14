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

from auto_trade.app import scan as scan_module
from auto_trade.app.loops.scan_loop import ScanPipeline, _assumption_count
from auto_trade.app.types import TickContext
from auto_trade.storage.config import (
    SOURCE_RAW_RETENTION_DAYS_KEY,
    RuntimeConfig,
    RuntimeMode,
)
from auto_trade.storage.flow_observations import SqliteFlowObservationStore
from auto_trade.storage.liquidation_estimates import SqliteLiquidationEstimateStore
from auto_trade.storage.source_availability import (
    DEFAULT_SOURCE_RAW_RETENTION_DAYS,
    SourceAvailabilityStore,
)
from auto_trade.market_data.liquidation_estimate import (
    DEFAULT_EVALUATION_HORIZONS_SECONDS,
    ESTIMATE_STATUS_ESTIMATED,
    ESTIMATE_STATUS_REFUSED,
    LIQUIDATION_ESTIMATE_EVIDENCE_KIND,
    LIQUIDATION_ESTIMATE_METRIC,
    LIQUIDATION_ESTIMATE_PROVIDER,
    LIQUIDATION_ESTIMATE_UNIT,
    LiquidationEstimate,
    evaluate_liquidation_estimate,
)
from auto_trade.market_data.models import LiquidationPrint, SourceMetricIdentity, eligible_for_decision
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


def test_a_scan_tick_runs_the_raw_retention_lane(tmp_path) -> None:
    """U10-1 WIRING: the removal lane is not just implemented, it is actually called per tick.

    A producer nobody calls is the failure this project keeps paying for (§3-O), so the contract
    under test is the CALL, with the dial and the row budget the pipeline resolved.
    """
    scan, flow, estimates, availability = pipeline(tmp_path)
    calls = []
    original = availability.maybe_prune_raw

    def spy(**kwargs):
        calls.append(kwargs)
        return original(**kwargs)

    availability.maybe_prune_raw = spy
    try:
        seed_open_interest(flow)
        asyncio.run(scan.run_scan(tick()))
        assert len(calls) == 1, "exactly one budgeted retention pass per scan tick"
        assert calls[0]["retention_days"] == pytest.approx(DEFAULT_SOURCE_RAW_RETENTION_DAYS)
        assert calls[0]["limit"] >= 1 and calls[0]["min_interval_seconds"] > 0
    finally:
        availability.maybe_prune_raw = original
        estimates.close()
        flow.close()
        availability.close()


def test_the_retention_dial_reaches_the_lane_from_runtime_tuning(tmp_path) -> None:
    """An operator's value in ``runtime_tuning.json`` must be the one the lane uses."""
    flow = SqliteFlowObservationStore(tmp_path / "obs.sqlite3")
    estimates = SqliteLiquidationEstimateStore(
        tmp_path / "liq.sqlite3", knowledge_clock=lambda: BASE + timedelta(seconds=1)
    )
    availability = SourceAvailabilityStore(
        tmp_path / "src.sqlite3", clock=lambda: BASE + timedelta(seconds=1)
    )
    scan = ScanPipeline(
        source=fake_source(),
        assembly=fake_materializing_assembly(),
        config=RuntimeConfig(
            mode=RuntimeMode.SHADOW, symbols=("BTCUSDT",),
            numeric_tuning={SOURCE_RAW_RETENTION_DAYS_KEY: 3.0},
        ),
        clock=clock,
        monotonic=lambda: 0.0,
        flow_observation_store=flow,
        liquidation_estimate_store=estimates,
        venue_bracket_reader=bracket,
        source_availability_store=availability,
    )
    calls = []
    original = availability.maybe_prune_raw
    availability.maybe_prune_raw = lambda **kwargs: calls.append(kwargs)
    try:
        seed_open_interest(flow)
        asyncio.run(scan.run_scan(tick()))
        assert calls and calls[0]["retention_days"] == pytest.approx(3.0)
    finally:
        availability.maybe_prune_raw = original
        estimates.close()
        flow.close()
        availability.close()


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
        # U10 item 2: the series carries a SUMMARY that NAMES the surface, never a second copy of
        # its grid — the cells live in ``liquidation_estimates.sqlite3`` and the Desk reads them
        # there by ``estimate_id``. A grid stored twice per tick was 26~30 MB/h in an append-only
        # evidence store (2026-09-13), and two copies of a claim can disagree.
        value = reading.recorded_value
        stored = estimates.latest("BTCUSDT", as_of=BASE + timedelta(minutes=1))
        assert value["estimate_id"] == stored["estimate_id"]
        assert value["cell_count"] == stored["cell_count"]
        assert value["total_expected_notional"] == pytest.approx(stored["total_expected_notional"])
        assert value["grid_storage"].startswith("liquidation_estimates.sqlite3")
        assert "amounts" not in value and "y_axis" not in value
        # The join key is on the domain too, so a reader that only has the revision can still find
        # the grid without re-deriving it.
        assert reading.availability.coverage_basis == "assumption_conditional_estimate_summary"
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


def test_one_turn_retires_every_horizon_one_surface_owes(tmp_path) -> None:
    """A6 #4: a per-call COUNT budget below the horizons-per-surface count is a permanent debt.

    Each sealed surface eventually owes THREE scores (1h/4h/24h) while the old budget retired
    two, so the queue grew by one per surface forever. The budget is wall time now, so one turn
    clears what one surface owes and leaves nothing waiting.
    """
    scan, flow, estimates, _ = pipeline(tmp_path, sources=False)
    try:
        seed_open_interest(flow)
        asyncio.run(scan.run_scan(tick()))
        later = BASE + timedelta(days=2)
        assert scan._evaluate_due_liquidation_estimates(later) == 3  # noqa: SLF001
        assert scan._evaluate_due_liquidation_estimates(later) == 0  # noqa: SLF001
        assert len(estimates.evaluations("BTCUSDT", as_of=later)) == 3
        assert estimates.due_evaluations(
            now=later, horizons_seconds=DEFAULT_EVALUATION_HORIZONS_SECONDS, limit=64
        ) == []
    finally:
        estimates.close()
        flow.close()


def test_the_turn_still_stops_at_its_hard_ceiling(tmp_path, monkeypatch) -> None:
    """Draining is bounded, not unbounded: the tick is still the thing that must not be eaten."""
    scan, flow, estimates, _ = pipeline(tmp_path, sources=False)
    try:
        seed_open_interest(flow)
        asyncio.run(scan.run_scan(tick()))
        monkeypatch.setattr(scan_module, "_LIQUIDATION_EVALUATION_MAX_PER_TURN", 1)
        later = BASE + timedelta(days=2)
        assert scan._evaluate_due_liquidation_estimates(later) == 1  # noqa: SLF001
        assert scan._evaluate_due_liquidation_estimates(later) == 1  # noqa: SLF001
    finally:
        estimates.close()
        flow.close()


def test_forty_scans_leave_no_evaluation_backlog(tmp_path, monkeypatch) -> None:
    """A6 #4 reproduced on the real methods: the astra run grew 1 -> 7 -> 16 waiting.

    One surface per hour for forty hours, each turn calling the production evaluation lane at the
    same instant the surface was sealed. Nothing here fails; the queue simply has to keep up.

    The WALL budget is lifted for the duration, and deliberately so: the defect being pinned is
    STRUCTURAL — a per-turn count below the three scores a surface owes is a debt no amount of
    time can pay off — and leaving a 200 ms ceiling in would make the assertion a measurement of
    how loaded this host happens to be (it failed exactly that way under a contended run). The
    ceiling itself is pinned next door in ``test_the_turn_still_stops_at_its_hard_ceiling``, and
    the count mutation (MAX_PER_TURN=2) turns this test red with the budget lifted, which is the
    proof that lifting it did not defuse the test.
    """
    monkeypatch.setattr(scan_module, "_LIQUIDATION_EVALUATION_TIME_BUDGET_MS", 3_600_000.0)
    scan, flow, estimates, _ = pipeline(tmp_path, sources=False)
    try:
        backlog = []
        for index in range(40):
            moment = BASE + timedelta(hours=index)
            surface = LiquidationEstimate(
                symbol="BTCUSDT", venue="binance_usdm", decision_at=moment, mark=64_000.0,
                cells=(synthetic_cell(moment),),
                assumptions={"coverage": {"atr_1h": 400.0}},
                policy_version="liquidation_estimate_v1", status=ESTIMATE_STATUS_ESTIMATED,
                reason="assumption_conditional_estimate",
            )
            estimates.record(surface, available_at=moment)
            scan._evaluate_due_liquidation_estimates(moment)  # noqa: SLF001
            backlog.append(len(estimates.due_evaluations(
                now=moment, horizons_seconds=DEFAULT_EVALUATION_HORIZONS_SECONDS, limit=64)))
        assert backlog[23] == 0 and backlog[29] == 0 and backlog[38] == 0, backlog
        assert max(backlog) == 0, backlog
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


def synthetic_cell(decision_at):
    """One cell whose bin sits below the mark — enough for the evaluation lane to score."""
    from auto_trade.market_data.liquidation_estimate import LiquidationCell, SIDE_LONG_LIQ

    return LiquidationCell(
        venue="binance_usdm", symbol="BTCUSDT", side=SIDE_LONG_LIQ,
        price_bin_low=63_000.0, price_bin_high=63_100.0, leverage_bucket="mid_10_25x",
        expected_notional=1_000_000.0, confidence=0.4,
        created_at=decision_at, available_at=decision_at, asof_decision_time=decision_at,
        source_receipt_ids=(), decay_half_life_seconds=28800.0,
    )


def test_a_print_at_the_decision_instant_no_longer_jams_the_evaluation_queue(tmp_path) -> None:
    """A6 #3: the caller passes ``decision_at + 1us``; the store used to truncate it back.

    ``int(epoch*1000)`` floored the exclusive bound onto the decision instant's own millisecond
    and the comparison was ``>=``, so the print that describes the moment the surface was BUILT
    came back inside the window. The evaluator refuses it (correctly), the whole score fails, and
    because the failing rows are the oldest they held LIMIT hostage: astra measured two passes
    with 0 stored and 3 waiting.
    """
    scan, flow, estimates, _ = pipeline(tmp_path, sources=False)
    try:
        seed_open_interest(flow)
        asyncio.run(scan.run_scan(tick()))
        row = estimates.latest("BTCUSDT", as_of=BASE + timedelta(minutes=1))
        cells = estimates.cells(row["estimate_id"])
        assert cells
        decision_ms = int(BASE.timestamp() * 1000)
        assert row["decision_at"] == BASE
        inside = BASE + timedelta(minutes=10)
        flow.record_liquidation_prints(
            [
                # AT the decision instant - must never reach the evaluator.
                LiquidationPrint(
                    symbol="BTCUSDT", event_time_ms=decision_ms, received_at=BASE,
                    side="SELL", price=cells[0].price_bin_mid, quantity=0.5,
                    payload_digest="at-decision",
                ),
                # One millisecond later - the first print that IS about what happened next.
                LiquidationPrint(
                    symbol="BTCUSDT", event_time_ms=decision_ms + 1, received_at=BASE,
                    side="SELL", price=cells[0].price_bin_mid, quantity=0.5,
                    payload_digest="one-ms-after",
                ),
                LiquidationPrint(
                    symbol="BTCUSDT", event_time_ms=int(inside.timestamp() * 1000),
                    received_at=inside, side="SELL", price=cells[0].price_bin_mid, quantity=0.5,
                    payload_digest="inside",
                ),
            ],
            available_at=inside,
        )
        later = BASE + timedelta(hours=1, minutes=1)
        first = scan._evaluate_due_liquidation_estimates(later)  # noqa: SLF001
        second = scan._evaluate_due_liquidation_estimates(later)  # noqa: SLF001
        assert first >= 1
        scores = estimates.evaluations("BTCUSDT", as_of=later)
        assert len(scores) >= 1
        assert estimates.due_evaluations(
            now=later, horizons_seconds=DEFAULT_EVALUATION_HORIZONS_SECONDS, limit=64
        ) == []
        assert second == 0
        # The boundary is exact, not merely "wide enough": the at-decision print is excluded and
        # the one a millisecond later is not.
        hourly = next(item for item in scores if item["horizon_seconds"] == 3600)
        assert hourly["prints_observed"] == 2
        # And the failure ledger stayed empty, because nothing failed.
        assert estimates.evaluation_failure(row["estimate_id"], 3600) is None
    finally:
        estimates.close()
        flow.close()


def test_a_score_that_keeps_failing_is_retired_instead_of_reoccupying_the_queue(tmp_path) -> None:
    """The structural guard behind the boundary fix: a deterministic failure must terminate."""
    scan, flow, estimates, _ = pipeline(tmp_path, sources=False)
    try:
        seed_open_interest(flow)
        asyncio.run(scan.run_scan(tick()))
        row = estimates.latest("BTCUSDT", as_of=BASE + timedelta(minutes=1))

        def explode(*args, **kwargs):
            raise ValueError("evaluation print lies outside the estimate horizon")

        flow.liquidation_prints = explode  # type: ignore[assignment]
        later = BASE + timedelta(hours=1, minutes=1)
        for _ in range(4):
            assert scan._evaluate_due_liquidation_estimates(later) == 0  # noqa: SLF001
        ledger = estimates.evaluation_failure(row["estimate_id"], 3600)
        assert ledger is not None and ledger["retired"] is True
        assert "outside the estimate horizon" in ledger["last_reason"]
        assert estimates.due_evaluations(
            now=later, horizons_seconds=(3600,), limit=8
        ) == []
    finally:
        estimates.close()
        flow.close()


def test_the_wired_evaluation_carries_the_atr_the_surface_was_built_with(tmp_path) -> None:
    """A6 #8: ``price_err_atr_median`` was structurally always None on the wired path.

    The reconstruction dropped the stored ATR and never passed ``atr_1h``, so the metric existed,
    was stored and was read - and never once carried a number. Compared here against the same
    evaluator called directly with the same ATR.
    """
    scan, flow, estimates, _ = pipeline(tmp_path, sources=False)
    try:
        seed_open_interest(flow)
        asyncio.run(scan.run_scan(tick()))
        row = estimates.latest("BTCUSDT", as_of=BASE + timedelta(minutes=1))
        atr = row["assumptions"]["coverage"]["atr_1h"]
        assert atr is not None and atr > 0
        cells = estimates.cells(row["estimate_id"])
        record_prints(flow, [cells[0].price_bin_mid + 3.0, cells[0].price_bin_mid - 3.0])
        later = BASE + timedelta(hours=1, minutes=1)
        assert scan._evaluate_due_liquidation_estimates(later) >= 1  # noqa: SLF001
        wired = next(
            item for item in estimates.evaluations("BTCUSDT", as_of=later)
            if item["horizon_seconds"] == 3600
        )
        assert wired["price_err_atr_median"] is not None

        rehydrated = LiquidationEstimate(
            symbol="BTCUSDT", venue=cells[0].venue, decision_at=BASE, mark=row["mark"],
            cells=cells, assumptions={"rehydrated_for_evaluation": True},
            policy_version=row["policy_version"], status=ESTIMATE_STATUS_ESTIMATED,
            reason="rehydrated_for_evaluation",
        )
        direct = evaluate_liquidation_estimate(
            rehydrated,
            flow.liquidation_prints(
                "BTCUSDT", since=BASE + timedelta(milliseconds=1),
                until=BASE + timedelta(hours=1), decision_at=later,
            ),
            horizon_seconds=3600, evaluated_at=later, atr_1h=atr,
        )
        assert wired["price_err_atr_median"] == pytest.approx(direct.price_err_atr_median)
    finally:
        estimates.close()
        flow.close()


def test_the_series_identity_survives_a_change_in_the_observation(tmp_path) -> None:
    """A6 #7: the sample count and the bracket stamp used to mint a new series every tick.

    The Desk enumerates every identity it finds, so per-tick churn is work that only ever grows.
    A policy change must still split the series - that half is asserted in the estimator's own
    unit tests; here the wiring is asserted end to end.
    """
    scan, flow, estimates, availability = pipeline(tmp_path)
    try:
        seed_open_interest(flow)
        asyncio.run(scan.run_scan(tick()))
        # A later OI row (a different sample count) and a fresh bracket ``as_of`` on the next tick.
        flow.record(
            "BTCUSDT", BASE - timedelta(minutes=1), open_interest=12_900.0,
            open_interest_event_time=BASE - timedelta(minutes=1), mark_price=64_000.0,
            available_at=BASE - timedelta(minutes=1),
        )
        asyncio.run(scan.run_scan(tick()))
        with availability.read_only_connection() as connection:
            rows = connection.execute(
                "SELECT identity_json FROM source_series WHERE json_extract(identity_json,'$.metric')=?",
                (LIQUIDATION_ESTIMATE_METRIC,),
            ).fetchall()
        assert len(rows) == 1, [row[0] for row in rows]
        # Both ticks really did produce different observations of that one series.
        surfaces = estimates.recent("BTCUSDT", as_of=BASE + timedelta(minutes=1), limit=10)
        counts = {row["assumptions"]["coverage"]["oi_samples_in_window"] for row in surfaces}
        assert len(counts) == 2, counts
    finally:
        estimates.close()
        flow.close()
        availability.close()


class _Ticker:
    """A virtual ``perf_counter`` so a budget test never has to actually sleep."""

    def __init__(self) -> None:
        self.value = 0.0

    def __call__(self) -> float:
        return self.value


def test_the_budget_is_checked_before_an_evaluation_runs(tmp_path, monkeypatch) -> None:
    """A6b #8: the wall budget was consulted only AFTER a score had already been computed.

    astra burned five seconds inside the due query and the lane still went on to run a full
    scoring pass before noticing it was over budget — so the ceiling was always "the budget plus
    one evaluation", and under a slow store that one evaluation is the expensive one. A budget
    bounds what the tick is ABOUT to do.
    """
    scan, flow, estimates, _ = pipeline(tmp_path, sources=False)
    try:
        seed_open_interest(flow)
        asyncio.run(scan.run_scan(tick()))
        later = BASE + timedelta(days=2)

        ticker = _Ticker()
        monkeypatch.setattr(scan_module.time, "perf_counter", ticker)
        real_due = estimates.due_evaluations

        def slow_due(*args, **kwargs):
            ticker.value += 5.0  # five seconds spent inside the query itself
            return real_due(*args, **kwargs)

        monkeypatch.setattr(estimates, "due_evaluations", slow_due)
        attempted = []
        real_score = scan._score_one_liquidation_estimate  # noqa: SLF001

        def counting_score(store, flow_store, item, now):
            attempted.append((item["estimate_id"], item["horizon_seconds"]))
            return real_score(store, flow_store, item, now)

        monkeypatch.setattr(scan, "_score_one_liquidation_estimate", counting_score)  # noqa: SLF001

        assert scan._evaluate_due_liquidation_estimates(later) == 0  # noqa: SLF001
        assert attempted == []
        # The work is still owed — the budget deferred it, it did not drop it.
        assert len(estimates.due_evaluations(
            now=later, horizons_seconds=DEFAULT_EVALUATION_HORIZONS_SECONDS, limit=64)) == 3
    finally:
        estimates.close()
        flow.close()


def test_a_burst_of_older_estimates_does_not_strand_any_of_them(tmp_path, monkeypatch) -> None:
    """A6b #8 fairness, on the case an ordering can actually fix.

    A burst of surfaces lands at once, each owing three scores. Every obligation that was due
    must end up evaluated (or retired) within a bounded number of turns — none may be pushed
    behind work that was not yet owed. Capacity is a separate question: a SUSTAINED inflow above
    the per-turn ceiling grows the backlog by arithmetic, and no ordering changes that; the
    ceiling itself is pinned by ``test_the_turn_still_stops_at_its_hard_ceiling``.
    """
    monkeypatch.setattr(scan_module, "_LIQUIDATION_EVALUATION_TIME_BUDGET_MS", 3_600_000.0)
    scan, flow, estimates, _ = pipeline(tmp_path, sources=False)
    try:
        digests = []
        for index in range(30):
            moment = BASE - timedelta(days=3) + timedelta(minutes=index)
            digests.append(
                estimates.record(
                    LiquidationEstimate(
                        symbol="BTCUSDT", venue="binance_usdm", decision_at=moment, mark=64_000.0,
                        cells=(synthetic_cell(moment),),
                        assumptions={"coverage": {"atr_1h": 400.0}},
                        policy_version=scan_module.LIQUIDATION_ESTIMATE_POLICY_VERSION,
                        status=ESTIMATE_STATUS_ESTIMATED,
                        reason="assumption_conditional_estimate",
                    ),
                    available_at=moment,
                )
            )
        # After the store's own seal clock (BASE + 1s), or the surfaces are not yet knowable and
        # their scores are not yet available — both correct, and both make the queue look empty.
        now = BASE + timedelta(minutes=1)
        owed = len(digests) * len(DEFAULT_EVALUATION_HORIZONS_SECONDS)
        turns = 0
        while estimates.due_evaluations(
            now=now, horizons_seconds=DEFAULT_EVALUATION_HORIZONS_SECONDS, limit=256
        ):
            scan._evaluate_due_liquidation_estimates(now)  # noqa: SLF001
            turns += 1
            assert turns <= 5, "the burst is not draining"
        scores = estimates.evaluations("BTCUSDT", as_of=now, limit=owed + 10)
        assert len(scores) == owed
        # EVERY estimate got all three horizons — not the oldest few at the expense of the rest.
        by_estimate: dict = {}
        for row in scores:
            by_estimate.setdefault(row["estimate_id"], set()).add(row["horizon_seconds"])
        assert set(by_estimate) == set(digests)
        assert all(
            horizons == set(DEFAULT_EVALUATION_HORIZONS_SECONDS)
            for horizons in by_estimate.values()
        )
        # 90 obligations at a 64 ceiling is two turns, not thirty.
        assert turns == 2, turns
    finally:
        estimates.close()
        flow.close()
