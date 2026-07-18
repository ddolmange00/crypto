"""End-to-end tests for the entry execution tick (I-3c-2 orchestrator).

Real SqliteEffectStore / SqliteScenarioStore / SqliteOwnershipStore drive the durable
order lane; the market book, portfolio, and venue bracket are the only fakes. Each test
exercises one branch of the chain: fill, risk deny, claim deny, incomplete-fill back-out,
and crash-before-consume idempotency.
"""

from __future__ import annotations

import dataclasses
import sqlite3
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

import pytest

from auto_trade.app.entry_execution import EntryExecutionPipeline
from auto_trade.app.entry_service import EntryPreparationService, _client_order_id
from auto_trade.entry.idempotency import build_entry_intent
from auto_trade.execute.lifecycle import ExecutionStatus
from auto_trade.infra.effect_store import SqliteEffectStore
from auto_trade.infra.ownership import SqliteOwnershipStore
from auto_trade.infra.scenario_store import (
    INTENT_READY,
    SqliteScenarioStore,
    serialize_intent,
)
from auto_trade.observe.models import BookLevel, OrderBookSnapshot
from auto_trade.observe.sources.binance_rest import BookTickerQuote
from auto_trade.risk.models import PositionRisk, ReservationState, RiskLimits
from tests.auto_trade.entry.test_models_idempotency import (
    _cell_key,
    _evidence,
    _scenario,
)
from tests.auto_trade.risk.test_engine import (
    NOW,
    _bracket,
    _edge,
    _intent,
    _portfolio,
)


_TAKER_FEE_RATE = 0.0004
_LATENCY_ADVERSE_MOVE_BPS = 1.0


# ── fakes ──


@dataclass
class _EdgeCalibrationSpy:
    edge: object

    def lookup(
        self,
        cell_key,
        now,
        *,
        scenario_id,
        liquidity_state,
        expires_at,
        capacity_notional,
    ):
        return self.edge


@dataclass
class _FakeBookSource:
    quote: BookTickerQuote
    depth_books: list
    _calls: int = 0

    def book_ticker(self, symbol):
        return self.quote

    def depth(self, symbol, limit):
        index = min(self._calls, len(self.depth_books) - 1)
        self._calls += 1
        return self.depth_books[index]


@dataclass
class _FakePortfolioPort:
    snapshot: object
    watermarks: list = field(default_factory=list)

    def current(self, watermark):
        self.watermarks.append(watermark)
        return self.snapshot


@dataclass
class _FakeBracketPort:
    bracket: object

    def current(self, symbol, now):
        return self.bracket


@dataclass
class _FlakyConsumeStore:
    """Wrap a real scenario store; make the first ``mark_consumed`` crash (pre-commit)."""

    inner: SqliteScenarioStore
    fail_first: bool = True
    consume_calls: int = 0

    def reap_intents(self, now):
        return self.inner.reap_intents(now)

    def read_ready_intents(self):
        return self.inner.read_ready_intents()

    def mark_consumed(self, intent_id):
        self.consume_calls += 1
        if self.fail_first and self.consume_calls == 1:
            raise RuntimeError("simulated crash before consume commit")
        return self.inner.mark_consumed(intent_id)


class _FlakyFillStore(SqliteEffectStore):
    """Crash on the first entry FILLED record (claim has already committed)."""

    def __init__(self, path) -> None:
        super().__init__(path)
        self._entry_fill_calls = 0

    def record_execution(self, event, lease):
        if event.status is ExecutionStatus.FILLED and self._entry_fill_calls == 0:
            self._entry_fill_calls += 1
            raise RuntimeError("simulated crash before fill commit")
        return super().record_execution(event, lease)


class _FlakyClaimStore(SqliteEffectStore):
    """Crash on the first claim (prepare has already committed) -> DEFERRED state."""

    def __init__(self, path) -> None:
        super().__init__(path)
        self._claim_calls = 0

    def claim(self, order, context, lease):
        self._claim_calls += 1
        if self._claim_calls == 1:
            raise RuntimeError("simulated crash before claim commit")
        return super().claim(order, context, lease)


class _FlakyProtectionStore(SqliteEffectStore):
    """Crash on the first protective placement (entry fill has already committed)."""

    def __init__(self, path) -> None:
        super().__init__(path)
        self._prepare_management_calls = 0

    def prepare_management(self, order):
        self._prepare_management_calls += 1
        if self._prepare_management_calls == 1:
            raise RuntimeError("simulated crash before protection commit")
        return super().prepare_management(order)


@dataclass
class _ScenarioEdgeSpy:
    """Return a per-scenario edge so several distinct intents each stay selectable."""

    def lookup(
        self,
        cell_key,
        now,
        *,
        scenario_id,
        liquidity_state,
        expires_at,
        capacity_notional,
    ):
        return _edge(scenario_id=scenario_id)


@dataclass
class _DurablePortfolioPort:
    """Portfolio port that re-reads open positions from the durable effect store.

    Mirrors the production SqlitePortfolioSnapshotStore's checkpoint-on-read: each call
    reflects the shadow positions committed by earlier intents this tick, so a second
    same-symbol LEG1 sees the first entry's open position (duplicate-position deny).
    """

    effect_store: SqliteEffectStore
    base: object

    def current(self, watermark):
        account = self.effect_store.read_shadow_account()
        positions = tuple(
            PositionRisk(
                position_id=item.position_id,
                symbol=item.symbol,
                side=item.side,
                quantity=item.quantity,
                entry_price=item.average_entry_price,
                mark_price=item.average_entry_price,
                stop_price=item.average_entry_price * 0.9,
                leverage=5,
                correlation_cluster="btc-beta",
            )
            for item in account.open_positions
        )
        return dataclasses.replace(self.base, positions=positions, as_of=watermark)


def _second_leg1_intent():
    """A second, independent BTCUSDT LEG1 (distinct scenario/group/intent id)."""
    scenario = replace(
        _scenario(),
        scenario_id="scenario-2",
        input_digest="scenario-2-digest",
    )
    return build_entry_intent(
        scenario,
        scenario.legs[0],
        _evidence(),
        decision_id="decision-2",
        cell_key=_cell_key(),
    )


def _quote() -> BookTickerQuote:
    return BookTickerQuote(
        symbol="BTCUSDT",
        bid_price=99.9,
        bid_quantity=50.0,
        ask_price=100.1,
        ask_quantity=50.0,
        event_time=NOW,
    )


def _deep_book() -> OrderBookSnapshot:
    return OrderBookSnapshot(
        last_update_id=1,
        bids=(BookLevel(99.9, 1000.0), BookLevel(99.8, 1000.0)),
        asks=(BookLevel(100.1, 1000.0), BookLevel(100.2, 1000.0)),
    )


def _thin_book() -> OrderBookSnapshot:
    # Only a sliver of ask depth — a market entry of ~18 units cannot fully fill.
    return OrderBookSnapshot(
        last_update_id=2,
        bids=(BookLevel(99.9, 1000.0),),
        asks=(BookLevel(100.1, 0.5),),
    )


def _seed_ready_intent(path, intent) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute(
            "INSERT INTO intents (intent_id, intent_json, state, created_at) "
            "VALUES (?, ?, ?, ?)",
            (
                intent.intent_id,
                serialize_intent(intent),
                INTENT_READY,
                intent.created_at.isoformat(),
            ),
        )


def _prime_authority(store, order) -> None:
    authority = store.authority_store()
    authority.initialize(
        kill_epoch=order.kill_epoch,
        portfolio_version=order.portfolio_version,
        bracket_version=order.bracket_version,
        health_version=order.health_version,
    )
    authority.clear()
    return authority


@dataclass
class _Harness:
    pipeline: EntryExecutionPipeline
    effect_store: SqliteEffectStore
    scenario_store: SqliteScenarioStore
    intent: object
    client_order_id: str
    path: object


def _build(
    tmp_path,
    *,
    portfolio=None,
    depth_books=None,
    scenario_store=None,
    trip_kill=False,
    effect_store_cls=SqliteEffectStore,
):
    path = tmp_path / "entry-exec.sqlite3"
    intent = _intent()
    portfolio = portfolio if portfolio is not None else _portfolio()

    effect_store = effect_store_cls(path)
    real_scenario_store = SqliteScenarioStore(path)
    ownership_store = SqliteOwnershipStore(path)
    _seed_ready_intent(path, intent)

    # Prime the durable authority to the versions the approval will carry so claim's
    # durable re-read clears (unless the test explicitly trips the kill).
    order_client_order_id = _client_order_id(intent)
    authority = effect_store.authority_store()
    authority.initialize(
        kill_epoch=portfolio.kill_epoch,
        portfolio_version=portfolio.version,
        bracket_version=portfolio.bracket_version,
        health_version=portfolio.health_version,
    )
    authority.clear()
    if trip_kill:
        authority.trip("manual trip")

    entry_service = EntryPreparationService(
        effect_store=effect_store,
        calibration_store=_EdgeCalibrationSpy(_edge()),
    )
    pipeline = EntryExecutionPipeline(
        scenario_store=scenario_store or real_scenario_store,
        effect_store=effect_store,
        entry_service=entry_service,
        book_source=_FakeBookSource(_quote(), depth_books or [_deep_book()]),
        portfolio_port=_FakePortfolioPort(portfolio),
        bracket_port=_FakeBracketPort(_bracket()),
        lease_store=ownership_store,
        limits=RiskLimits(),
        lease_owner_id="executor-entry",
        taker_fee_rate=_TAKER_FEE_RATE,
        latency_adverse_move_bps=_LATENCY_ADVERSE_MOVE_BPS,
    )
    return _Harness(
        pipeline=pipeline,
        effect_store=effect_store,
        scenario_store=real_scenario_store,
        intent=intent,
        client_order_id=order_client_order_id,
        path=path,
    )


def _reservation_state(path, reservation_id: str) -> str:
    with sqlite3.connect(path) as connection:
        row = connection.execute(
            "SELECT state FROM risk_reservations WHERE reservation_id = ?",
            (reservation_id,),
        ).fetchone()
    return None if row is None else row[0]


# ── tests ──


def test_ready_intent_flows_to_filled_protected_and_consumed(tmp_path) -> None:
    harness = _build(tmp_path)

    report = harness.pipeline.run_once(NOW)

    assert report.ready == 1
    assert report.filled == 1
    assert report.consumed == 1
    assert report.intent_errors == ()

    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.FILLED
    assert projection.cumulative_filled_quantity > 0
    # Stop protection was atomically placed on the entry fill.
    assert projection.protected_quantity == pytest.approx(
        projection.cumulative_filled_quantity
    )
    # The taker fee for the fill was carried into the shadow ledger.
    assert harness.effect_store.read_shadow_account().fees_paid > 0
    # Exactly one entry execution event (the single-shot fill).
    assert len(projection.execution_event_digests) == 1
    # The intent is retired from the durable outbox.
    assert harness.scenario_store.read_ready_intents() == ()


def test_risk_denied_intent_is_consumed_without_effect_record(tmp_path) -> None:
    harness = _build(tmp_path, portfolio=_portfolio(kill=True))

    report = harness.pipeline.run_once(NOW)

    assert report.risk_denied == 1
    assert report.consumed == 1
    assert report.filled == 0
    # A risk deny creates no effect/reservation; only durable deny telemetry.
    assert harness.effect_store.counts() == {
        "reservations": 0,
        "approvals": 0,
        "outbox": 0,
    }
    denials = harness.effect_store.read_binding_telemetry()
    assert tuple(record.decision for record in denials) == ("deny",)
    assert harness.scenario_store.read_ready_intents() == ()


def test_claim_kill_trip_denies_releases_reservation_and_consumes(tmp_path) -> None:
    harness = _build(tmp_path, trip_kill=True)

    report = harness.pipeline.run_once(NOW)

    assert report.claim_denied == 1
    assert report.consumed == 1
    # prepare created the reservation; the claim deny released it in the same txn.
    with sqlite3.connect(harness.path) as connection:
        state = connection.execute(
            "SELECT state FROM risk_reservations"
        ).fetchone()
    assert state is not None
    assert state[0] == ReservationState.RELEASED.value
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.PREPARED
    assert projection.cumulative_filled_quantity == 0
    assert harness.scenario_store.read_ready_intents() == ()


def test_incomplete_fill_backs_out_and_releases_the_reservation(tmp_path) -> None:
    # Deep decision book (sizes the order), thin execution book (cannot fully fill).
    harness = _build(tmp_path, depth_books=[_deep_book(), _thin_book()])

    report = harness.pipeline.run_once(NOW)

    assert report.zero_fill == 1
    assert report.consumed == 1
    assert report.filled == 0
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.REJECTED
    assert projection.cumulative_filled_quantity == 0
    # Terminal zero-fill releases the reservation cap via the existing transition.
    with sqlite3.connect(harness.path) as connection:
        state = connection.execute(
            "SELECT state FROM risk_reservations"
        ).fetchone()
    assert state[0] == ReservationState.RELEASE_PENDING.value
    assert harness.scenario_store.read_ready_intents() == ()


def test_crash_before_consume_is_idempotent_on_retry(tmp_path) -> None:
    real_scenario_store = None

    # Build once to get the real store, then wrap it so the first consume crashes.
    path = tmp_path / "entry-exec.sqlite3"
    real_scenario_store = SqliteScenarioStore(path)
    flaky = _FlakyConsumeStore(real_scenario_store)
    harness = _build(tmp_path, scenario_store=flaky)

    # First tick: fills + protects durably, then the consume crashes → not consumed.
    first = harness.pipeline.run_once(NOW)
    assert first.filled == 0
    assert first.consumed == 0
    assert len(first.intent_errors) == 1
    assert harness.scenario_store.read_ready_intents()  # still READY

    projection_after_first = harness.effect_store.read_projection(harness.client_order_id)
    assert projection_after_first.status is ExecutionStatus.FILLED
    assert len(projection_after_first.execution_event_digests) == 1

    # Second tick: the entry is already FILLED (skip re-fill), protection already credited
    # (skip), and the consume lands — no double fill, no double fee.
    second = harness.pipeline.run_once(NOW + timedelta(seconds=1))
    assert second.filled == 1
    assert second.consumed == 1
    assert second.intent_errors == ()

    projection_after_second = harness.effect_store.read_projection(
        harness.client_order_id
    )
    assert (
        projection_after_second.cumulative_filled_quantity
        == projection_after_first.cumulative_filled_quantity
    )
    assert len(projection_after_second.execution_event_digests) == 1
    assert projection_after_second.protected_quantity == pytest.approx(
        projection_after_second.cumulative_filled_quantity
    )
    assert harness.scenario_store.read_ready_intents() == ()


def test_crash_between_claim_and_fill_resumes_without_leaking_the_reservation(
    tmp_path,
) -> None:
    harness = _build(tmp_path, effect_store_cls=_FlakyFillStore)

    # First tick: claim commits, then the entry fill record crashes → not consumed.
    first = harness.pipeline.run_once(NOW)
    assert first.filled == 0
    assert first.consumed == 0
    assert len(first.intent_errors) == 1
    projection_after_first = harness.effect_store.read_projection(harness.client_order_id)
    assert projection_after_first.status is ExecutionStatus.PREPARED
    with sqlite3.connect(harness.path) as connection:
        claimed_state = connection.execute(
            "SELECT state FROM effect_outbox"
        ).fetchone()
    assert claimed_state[0] == "claimed"

    # Second tick: the effect is CLAIMED-but-unfilled → resume at the fill (no re-claim),
    # driving the reservation to CONSUMED (no leaked cap).
    second = harness.pipeline.run_once(NOW + timedelta(seconds=1))
    assert second.filled == 1
    assert second.consumed == 1
    assert second.intent_errors == ()
    projection_after_second = harness.effect_store.read_projection(
        harness.client_order_id
    )
    assert projection_after_second.status is ExecutionStatus.FILLED
    with sqlite3.connect(harness.path) as connection:
        reservation_state = connection.execute(
            "SELECT state FROM risk_reservations"
        ).fetchone()
    assert reservation_state[0] == ReservationState.CONSUMED.value
    assert harness.scenario_store.read_ready_intents() == ()


def test_empty_outbox_tick_is_a_noop(tmp_path) -> None:
    path = tmp_path / "empty.sqlite3"
    SqliteEffectStore(path)
    scenario_store = SqliteScenarioStore(path)
    ownership_store = SqliteOwnershipStore(path)
    effect_store = SqliteEffectStore(path)
    entry_service = EntryPreparationService(
        effect_store=effect_store,
        calibration_store=_EdgeCalibrationSpy(_edge()),
    )
    pipeline = EntryExecutionPipeline(
        scenario_store=scenario_store,
        effect_store=effect_store,
        entry_service=entry_service,
        book_source=_FakeBookSource(_quote(), [_deep_book()]),
        portfolio_port=_FakePortfolioPort(_portfolio()),
        bracket_port=_FakeBracketPort(_bracket()),
        lease_store=ownership_store,
        limits=RiskLimits(),
        lease_owner_id="executor-entry",
        taker_fee_rate=_TAKER_FEE_RATE,
        latency_adverse_move_bps=_LATENCY_ADVERSE_MOVE_BPS,
    )

    report = pipeline.run_once(NOW)

    assert report.ready == 0
    assert report.consumed == 0
    assert report.intent_errors == ()


def test_two_same_symbol_leg1_in_one_tick_fills_one_and_denies_the_second(
    tmp_path,
) -> None:
    # grok S1 regression: a tick-wide (stale) portfolio snapshot let two independent LEG1s
    # on one symbol both pass the duplicate-position gate and both fill (filled == 2). The
    # per-intent re-read makes the second LEG1 see the first entry's durable open position.
    path = tmp_path / "dup-entry.sqlite3"
    first = _intent()
    second = _second_leg1_intent()
    portfolio = _portfolio()

    effect_store = SqliteEffectStore(path)
    scenario_store = SqliteScenarioStore(path)
    ownership_store = SqliteOwnershipStore(path)
    _seed_ready_intent(path, first)
    _seed_ready_intent(path, second)

    authority = effect_store.authority_store()
    authority.initialize(
        kill_epoch=portfolio.kill_epoch,
        portfolio_version=portfolio.version,
        bracket_version=portfolio.bracket_version,
        health_version=portfolio.health_version,
    )
    authority.clear()

    entry_service = EntryPreparationService(
        effect_store=effect_store,
        calibration_store=_ScenarioEdgeSpy(),
    )
    pipeline = EntryExecutionPipeline(
        scenario_store=scenario_store,
        effect_store=effect_store,
        entry_service=entry_service,
        book_source=_FakeBookSource(_quote(), [_deep_book()]),
        portfolio_port=_DurablePortfolioPort(effect_store, portfolio),
        bracket_port=_FakeBracketPort(_bracket()),
        lease_store=ownership_store,
        limits=RiskLimits(),
        lease_owner_id="executor-entry",
        taker_fee_rate=_TAKER_FEE_RATE,
        latency_adverse_move_bps=_LATENCY_ADVERSE_MOVE_BPS,
    )

    report = pipeline.run_once(NOW)

    assert report.ready == 2
    assert report.filled == 1
    assert report.risk_denied == 1
    assert report.claim_denied == 0
    assert report.consumed == 2
    assert report.intent_errors == ()
    # Exactly one BTCUSDT shadow position — the two independent setups did not stack.
    assert len(effect_store.read_shadow_account().open_positions) == 1
    # The second LEG1 was denied specifically by the duplicate-position gate (the durable
    # open position it saw via the per-intent re-read), not some incidental reason.
    deny_reasons = {
        reason
        for record in effect_store.read_binding_telemetry()
        if record.decision == "deny"
        for reason in record.reasons
    }
    assert "symbol_position_exists" in deny_reasons


def test_reap_expired_reservations_runs_at_tick_head(tmp_path) -> None:
    # The DEFERRED docstring claims reap_expired_reservations releases the unclaimed READY
    # reservation; wire it so that is actually true. A crash between prepare and claim leaves
    # a RESERVED cap that a later tick (past expiry) must release at its head.
    harness = _build(tmp_path, effect_store_cls=_FlakyClaimStore)

    first = harness.pipeline.run_once(NOW)
    assert first.consumed == 0
    assert len(first.intent_errors) == 1
    with sqlite3.connect(harness.path) as connection:
        reservation_id, expires_at, state = connection.execute(
            "SELECT reservation_id, expires_at, state FROM risk_reservations"
        ).fetchone()
    assert state == ReservationState.RESERVED.value

    expiry = datetime.fromisoformat(expires_at)
    harness.pipeline.run_once(expiry + timedelta(seconds=1))

    # Only the tick-head reaper releases an unclaimed reservation; a DEFERRED outcome does not.
    assert (
        _reservation_state(harness.path, reservation_id)
        == ReservationState.RELEASED.value
    )


def test_claimed_orphan_reservation_is_released_after_intent_expiry(tmp_path) -> None:
    # quant leak: a crash between claim and fill, then downtime > intent TTL, prunes the intent
    # (no resume possible) while the RESERVED cap of the CLAIMED effect leaks forever. The
    # tick-head reaper now releases it.
    harness = _build(tmp_path, effect_store_cls=_FlakyFillStore)

    first = harness.pipeline.run_once(NOW)
    assert first.filled == 0
    assert first.consumed == 0
    with sqlite3.connect(harness.path) as connection:
        reservation_id, state = connection.execute(
            "SELECT reservation_id, state FROM risk_reservations"
        ).fetchone()
    assert state == ReservationState.RESERVED.value

    late = harness.intent.expires_at + timedelta(seconds=1)
    report = harness.pipeline.run_once(late)

    assert report.reaped >= 1  # the expired intent was pruned (no resume possible)
    assert report.ready == 0
    assert report.filled == 0
    assert (
        _reservation_state(harness.path, reservation_id)
        == ReservationState.RELEASED.value
    )
    assert harness.effect_store.read_shadow_account().open_positions == ()


def test_kill_tripped_during_downtime_abandons_the_resume_fill(tmp_path) -> None:
    # 정책3 (kill blocks every new entry): a resume fill is a fresh simulation, not an
    # in-flight order, so a kill tripped during the crash downtime must abandon it.
    harness = _build(tmp_path, effect_store_cls=_FlakyFillStore)

    first = harness.pipeline.run_once(NOW)
    assert first.filled == 0
    assert first.consumed == 0
    with sqlite3.connect(harness.path) as connection:
        reservation_id = connection.execute(
            "SELECT reservation_id FROM risk_reservations"
        ).fetchone()[0]

    harness.effect_store.authority_store().trip("kill during downtime")

    report = harness.pipeline.run_once(NOW + timedelta(seconds=1))

    assert report.filled == 0
    assert report.claim_denied == 1
    assert report.consumed == 1
    assert report.intent_errors == ()
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.PREPARED
    assert projection.cumulative_filled_quantity == 0
    assert (
        _reservation_state(harness.path, reservation_id)
        == ReservationState.RELEASED.value
    )
    assert harness.scenario_store.read_ready_intents() == ()
    assert harness.effect_store.read_shadow_account().open_positions == ()


def test_crash_between_prepare_and_claim_defers_without_consuming(tmp_path) -> None:
    # DEFERRED branch: a crash lands between the prepare and claim commits, leaving a
    # prepared-but-unclaimed effect. Its order clock cannot be reproduced to re-claim, so the
    # intent is left unconsumed for the reapers — no double fill, no premature consume.
    harness = _build(tmp_path, effect_store_cls=_FlakyClaimStore)

    first = harness.pipeline.run_once(NOW)
    assert first.consumed == 0
    assert len(first.intent_errors) == 1
    with sqlite3.connect(harness.path) as connection:
        outbox_state = connection.execute(
            "SELECT state FROM effect_outbox"
        ).fetchone()[0]
    assert outbox_state == "ready"

    second = harness.pipeline.run_once(NOW + timedelta(seconds=1))

    assert second.deferred == 1
    assert second.consumed == 0
    assert second.intent_errors == ()
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.PREPARED
    assert harness.scenario_store.read_ready_intents()  # still READY, awaiting the reapers


def test_crash_between_fill_and_protection_resumes_and_places_protection(tmp_path) -> None:
    # Fill -> protection crash window: the entry fill committed but the protective placement
    # crashed. The resume re-uses the committed FILLED projection (no re-fill) and places the
    # deferred protection debt idempotently.
    harness = _build(tmp_path, effect_store_cls=_FlakyProtectionStore)

    first = harness.pipeline.run_once(NOW)
    assert first.filled == 0
    assert first.consumed == 0
    assert len(first.intent_errors) == 1
    projection_after_first = harness.effect_store.read_projection(harness.client_order_id)
    assert projection_after_first.status is ExecutionStatus.FILLED
    assert projection_after_first.protected_quantity == 0  # protection not yet placed

    second = harness.pipeline.run_once(NOW + timedelta(seconds=1))

    assert second.filled == 1
    assert second.consumed == 1
    assert second.intent_errors == ()
    projection_after_second = harness.effect_store.read_projection(
        harness.client_order_id
    )
    assert (
        projection_after_second.cumulative_filled_quantity
        == projection_after_first.cumulative_filled_quantity
    )
    assert projection_after_second.protected_quantity == pytest.approx(
        projection_after_second.cumulative_filled_quantity
    )
    assert harness.scenario_store.read_ready_intents() == ()
