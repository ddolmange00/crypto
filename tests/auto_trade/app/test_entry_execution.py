"""End-to-end tests for the entry execution tick (I-3c-2 orchestrator).

Real SqliteEffectStore / SqliteScenarioStore / SqliteOwnershipStore drive the durable
order lane; the market book, portfolio, and venue bracket are the only fakes. Each test
exercises one branch of the chain: fill, risk deny, claim deny, incomplete-fill back-out,
and crash-before-consume idempotency.
"""

from __future__ import annotations

import dataclasses
import math
import sqlite3
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

import pytest

from auto_trade.app.entry_execution import EntryExecutionPipeline
from auto_trade.app.entry_service import EntryPreparationService, _client_order_id
from auto_trade.entry.idempotency import build_entry_intent
from auto_trade.entry.idempotency import expected_entry_intent_payload_digest
from auto_trade.entry.lifecycle import EntryEvent, EntryEventType, LegState, reduce_leg
from auto_trade.execute.lifecycle import ExecutionStatus
from auto_trade.infra.effect_store import EffectState, SqliteEffectStore
from auto_trade.infra.ownership import SqliteOwnershipStore
from auto_trade.infra.scenario_store import (
    INTENT_READY,
    SqliteScenarioStore,
    serialize_intent,
)
from auto_trade.observe.models import BookLevel, OrderBookSnapshot
from auto_trade.observe.sources.binance_rest import BookTickerQuote
from auto_trade.risk.models import PositionRisk, ReservationState, RiskLimits
from auto_trade.scenario.models import PriceBand
from auto_trade.strategy.models import Side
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

    def reap_intents(self, now, *, protected_intent_ids=None):
        return self.inner.reap_intents(now, protected_intent_ids=protected_intent_ids)

    def read_ready_intents(self):
        return self.inner.read_ready_intents()

    def read_leg(self, scenario_id, leg_id):
        return self.inner.read_leg(scenario_id, leg_id)

    def mark_consumed(self, intent_id):
        self.consume_calls += 1
        if self.fail_first and self.consume_calls == 1:
            raise RuntimeError("simulated crash before consume commit")
        return self.inner.mark_consumed(intent_id)

    def resolve_intent(self, intent_id, *, event_kind, occurred_at):
        self.consume_calls += 1
        if self.fail_first and self.consume_calls == 1:
            raise RuntimeError("simulated crash before consume commit")
        return self.inner.resolve_intent(
            intent_id, event_kind=event_kind, occurred_at=occurred_at
        )


class _FlakyFillStore(SqliteEffectStore):
    """Crash on the first entry FILLED record (claim has already committed)."""

    def __init__(self, path) -> None:
        super().__init__(path)
        self._entry_fill_calls = 0

    def record_execution(self, event, lease, **kwargs):
        if event.status is ExecutionStatus.FILLED and self._entry_fill_calls == 0:
            self._entry_fill_calls += 1
            raise RuntimeError("simulated crash before fill commit")
        return super().record_execution(event, lease, **kwargs)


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


class _KillRaceStore(SqliteEffectStore):
    """Trip the durable kill in the claim->fill window (kill TOCTOU race).

    The claim has already committed (verifying + storing the epoch); this store trips the
    entry kill *just before* the entry fill's record_execution commit — the exact window
    the record_execution epoch guard must fail closed on. ``clear_after_trip`` additionally
    clears the kill (kill_entries back to False, epoch left advanced) to prove the guard
    compares the monotonic epoch, not only the boolean flag.
    """

    def __init__(self, path, *, clear_after_trip: bool = False) -> None:
        super().__init__(path)
        self._raced = False
        self._clear_after_trip = clear_after_trip

    def record_execution(self, event, lease, **kwargs):
        if not self._raced and event.status in (
            ExecutionStatus.FILLED,
            ExecutionStatus.PARTIALLY_FILLED,
        ):
            self._raced = True
            authority = self.authority_store()
            authority.trip("kill during claim->fill race")
            if self._clear_after_trip:
                authority.clear()
        return super().record_execution(event, lease, **kwargs)


class _InvalidateBeforeFillStore(SqliteEffectStore):
    """Land watcher INVALIDATED after claim but immediately before the fill transaction."""

    def __init__(self, path) -> None:
        super().__init__(path)
        self._raced = False

    def record_execution(self, event, lease, **kwargs):
        if not self._raced and event.status in (
            ExecutionStatus.FILLED,
            ExecutionStatus.PARTIALLY_FILLED,
        ):
            self._raced = True
            with self._connect() as connection:
                facts = connection.execute(
                    "SELECT scenario_id, leg_id FROM execution_order_facts "
                    "WHERE client_order_id = ?",
                    (event.client_order_id,),
                ).fetchone()
            assert facts is not None
            scenario_id, leg_id = facts["scenario_id"], facts["leg_id"]
            scenario_store = SqliteScenarioStore(self._path)
            current = scenario_store.read_leg(scenario_id, leg_id)
            assert current is not None
            terminal = reduce_leg(
                current.runtime,
                EntryEvent(
                    event_id="race-invalidated-before-fill",
                    scenario_id=scenario_id,
                    leg_id=leg_id,
                    kind=EntryEventType.INVALIDATED,
                    revision=current.revision + 1,
                    occurred_at=event.observed_at,
                ),
            )
            assert scenario_store.apply_leg_event(
                scenario_id,
                leg_id,
                terminal,
                expected_revision=current.revision,
            )
        return super().record_execution(event, lease, **kwargs)


class _InvalidateAfterStaleReadStore:
    """Return INTENT_EMITTED once while committing INVALIDATED before prepare/claim."""

    def __init__(self, inner: SqliteScenarioStore) -> None:
        self.inner = inner
        self._raced = False

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def read_leg(self, scenario_id, leg_id):
        stale = self.inner.read_leg(scenario_id, leg_id)
        if not self._raced:
            self._raced = True
            terminal = reduce_leg(
                stale.runtime,
                EntryEvent(
                    event_id="race-invalidated-after-read",
                    scenario_id=scenario_id,
                    leg_id=leg_id,
                    kind=EntryEventType.INVALIDATED,
                    revision=stale.revision + 1,
                    occurred_at=NOW,
                ),
            )
            assert self.inner.apply_leg_event(
                scenario_id,
                leg_id,
                terminal,
                expected_revision=stale.revision,
            )
        return stale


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


def _deep_book(received_at: datetime = NOW) -> OrderBookSnapshot:
    return OrderBookSnapshot(
        last_update_id=1,
        bids=(BookLevel(99.9, 1000.0), BookLevel(99.8, 1000.0)),
        asks=(BookLevel(100.1, 1000.0), BookLevel(100.2, 1000.0)),
        received_at=received_at,
    )


def _thin_book(received_at: datetime = NOW) -> OrderBookSnapshot:
    # Only a sliver of ask depth — a market entry of ~18 units fills only partially.
    return OrderBookSnapshot(
        last_update_id=2,
        bids=(BookLevel(99.9, 1000.0),),
        asks=(BookLevel(100.1, 0.5),),
        received_at=received_at,
    )


def _adverse_execution_book(received_at: datetime = NOW) -> OrderBookSnapshot:
    return OrderBookSnapshot(
        last_update_id=3,
        bids=(BookLevel(101.0, 1000.0),),
        asks=(BookLevel(101.1, 1000.0),),
        received_at=received_at,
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


def _seed_scenario_handoff(store, candidate, intent) -> None:
    assert candidate.scenario_id == intent.scenario_id
    store.write_candidate(candidate)
    for revision, kind in enumerate(
        (
            EntryEventType.APPROACHED,
            EntryEventType.ARMED,
            EntryEventType.INTENT_EMITTED,
        ),
        start=1,
    ):
        current = store.read_leg(intent.scenario_id, intent.leg_id)
        event = EntryEvent(
            event_id=f"seed-{intent.intent_id}-{kind.value}",
            scenario_id=intent.scenario_id,
            leg_id=intent.leg_id,
            kind=kind,
            revision=revision,
            occurred_at=intent.created_at,
        )
        advanced = reduce_leg(current.runtime, event)
        assert store.apply_leg_event(
            intent.scenario_id,
            intent.leg_id,
            advanced,
            expected_revision=current.revision,
            intent=intent if kind is EntryEventType.INTENT_EMITTED else None,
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
    effect_store_kwargs=None,
    intent=None,
    # S1 charter passthrough. ``None`` (every existing caller) resolves no charter, which is the
    # legacy state — so those tests stay byte-identical.
    charter_book=None,
    # Risk-limits passthrough (fill risk-drift ceiling tests). ``None`` = the production defaults
    # every existing caller already got.
    limits=None,
    # Calibration edge passthrough (SHORT-side lane tests need a SHORT edge; 06 refuses a
    # side-mismatched one). ``None`` = the LONG fixture edge every existing caller already got.
    edge=None,
    seed_via_scenario=False,
    # maker E restart-parity harness: False = 재조립(기존 sqlite 위 새 프로세스 상태)이라
    # intent 를 다시 시드하지 않는다. 기존 전 호출자는 True 로 byte-identical.
    seed_intent=True,
    passive_max_wait_seconds=None,
    # E-2: BAND_DRIFTED 연속 보류 상한. ``None`` = consumer 기본값(3) — 기존 전 호출자
    # 는 byte-identical.
    band_drift_max_holds=None,
):
    path = tmp_path / "entry-exec.sqlite3"
    intent = _intent() if intent is None else intent
    portfolio = portfolio if portfolio is not None else _portfolio()

    effect_store = effect_store_cls(path, **(effect_store_kwargs or {}))
    real_scenario_store = SqliteScenarioStore(path)
    ownership_store = SqliteOwnershipStore(path)
    if seed_intent and not seed_via_scenario:
        _seed_ready_intent(path, intent)
    elif seed_intent:
        _seed_scenario_handoff(real_scenario_store, _scenario(), intent)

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
        calibration_store=_EdgeCalibrationSpy(edge if edge is not None else _edge()),
    )
    pipeline = EntryExecutionPipeline(
        scenario_store=scenario_store or real_scenario_store,
        effect_store=effect_store,
        entry_service=entry_service,
        book_source=_FakeBookSource(_quote(), depth_books or [_deep_book()]),
        portfolio_port=_FakePortfolioPort(portfolio),
        bracket_port=_FakeBracketPort(_bracket()),
        lease_store=ownership_store,
        limits=limits if limits is not None else RiskLimits(),
        charter_book=charter_book,
        lease_owner_id="executor-entry",
        taker_fee_rate=_TAKER_FEE_RATE,
        latency_adverse_move_bps=_LATENCY_ADVERSE_MOVE_BPS,
        **(
            {}
            if passive_max_wait_seconds is None
            else {"passive_max_wait_seconds": passive_max_wait_seconds}
        ),
        **(
            {}
            if band_drift_max_holds is None
            else {"band_drift_max_holds": band_drift_max_holds}
        ),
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
    harness = _build(tmp_path, seed_via_scenario=True)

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


def test_execution_fill_that_falls_under_the_target_fee_floor_is_abandoned(tmp_path) -> None:
    """06 may pass, but the later execution book/latency must be rechecked before commit."""
    base = _intent()
    # 하한 0.3030%(왕복 0.10%/0.33): 06 의 adverse entry 101.00 은 >=101.306 이면 통과하지만,
    # 실제 체결가(adverse book 101.1 + 지연)는 >=101.417 을 요구한다 — 그 사이의 목표.
    near = replace(
        base.payoff.targets[0],
        band=replace(base.payoff.targets[0].band, low=101.35, high=101.42, reference=101.385),
    )
    intent = replace(base, payoff=replace(base.payoff, targets=(near,)))
    intent = replace(intent, payload_digest=expected_entry_intent_payload_digest(intent))
    harness = _build(
        tmp_path,
        intent=intent,
        depth_books=[_deep_book(), _adverse_execution_book(NOW + timedelta(seconds=5))],
        # 2026-09-05: 06 RR 하한(기본 1.2) 도입 — 이 픽스처(목표 101.35: 보상 0.35 / 리스크 6.0 =
        # RR 0.058, 두 다리 모두 불리한 진입가 101 기준)는 체결시점 수수료 재검사 계약만 잠그므로
        # RR 축은 명시적으로 그 아래로 낮춘다(기하 불변).
        limits=RiskLimits(min_reward_to_risk=0.05),
    )

    report = harness.pipeline.run_once(NOW)

    assert report.filled == 0
    assert report.partially_filled == 0
    assert report.claim_denied == 1
    assert report.consumed == 1
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.PREPARED
    with sqlite3.connect(harness.path) as connection:
        state, reason = connection.execute(
            "SELECT state, reason FROM effect_outbox WHERE client_order_id = ?",
            (harness.client_order_id,),
        ).fetchone()
        reservation_state = connection.execute(
            "SELECT state FROM risk_reservations"
        ).fetchone()[0]
    assert state == "denied"
    assert reason == "target_reward_under_fee_floor_at_fill"
    assert reservation_state == "released"
    denial = harness.effect_store.read_binding_telemetry()[-1]
    assert denial.decision == "deny"
    assert denial.observed_at == NOW + timedelta(seconds=5)
    assert denial.observed_at != NOW


# ── fill-time risk-drift guard (2026-07-28 원장 분해, quant S1-1) ──
#
# Fixture geometry (tests.auto_trade.risk.test_engine._intent + RiskLimits defaults):
#   approved entry price  = entry_band.HIGH (E-1 worst-fill coordinate)  = 101.0
#   approved stop         = 100 * (1 - max(0.01, 0.05))                  =  95.0
#                           (the stop is still anchored on the 100 reference; the invalidation is
#                            the wider of the two fractions)
#   budgeted risk/unit    = |101 - 95|                                   =   6.0
#
# E-1 (2026-09-03) IS THE REASON THESE NUMBERS MOVED. Sizing on the band edge farthest from the
# stop makes "any fill inside the declared band risks <= budget" an invariant, so an ordinary
# in-band fill now measures BELOW 1.0 (the deep book's 100.1 ask fills at 100.11001 = 0.852x) and
# the ceiling has stopped being a cleanup for the lane's own mid-band pricing. What it still gates
# — and what the deny cases below now construct — is a fill that WALKS past the band on thin depth
# while the book mid is still inside it (the band fence reads the mid, this ratio reads the fill).


def _drift_book(ask: float, received_at: datetime = NOW) -> OrderBookSnapshot:
    """A deep execution book at a chosen ask — the only lever the drift tests need."""
    return OrderBookSnapshot(
        last_update_id=4,
        bids=(BookLevel(ask - 0.2, 1000.0),),
        asks=(BookLevel(ask, 1000.0),),
        received_at=received_at,
    )


def _short_fill_book(bid: float, received_at: datetime = NOW) -> OrderBookSnapshot:
    """A deep execution book at a chosen bid — a SHORT entry lifts the bid side."""
    return OrderBookSnapshot(
        last_update_id=5,
        bids=(BookLevel(bid, 1000.0),),
        asks=(BookLevel(bid + 0.2, 1000.0),),
        received_at=received_at,
    )


def _walk_book(
    top: float,
    top_quantity: float,
    deep: float,
    received_at: datetime = NOW,
) -> OrderBookSnapshot:
    """A LONG execution book whose MID is inside the band but whose ASK depth is a sliver.

    E-1 made the entry lane budget the band's far edge, so the drift ceiling no longer fires on
    ordinary in-band variation — the failure it still owns is a taker order that WALKS past the
    declared band on thin depth. The band fence reads the book mid (inside), this ratio reads the
    realized average (outside), which is exactly the gap these two tests pin.
    """
    return OrderBookSnapshot(
        last_update_id=6,
        bids=(BookLevel(top - 0.2, 1000.0),),
        asks=(BookLevel(top, top_quantity), BookLevel(deep, 1000.0)),
        received_at=received_at,
    )


def _short_walk_book(
    top: float,
    top_quantity: float,
    deep: float,
    received_at: datetime = NOW,
) -> OrderBookSnapshot:
    """The SHORT mirror of :func:`_walk_book` — a sliver of BID depth over an air pocket."""
    return OrderBookSnapshot(
        last_update_id=7,
        bids=(BookLevel(top, top_quantity), BookLevel(deep, 1000.0)),
        asks=(BookLevel(top + 0.2, 1000.0),),
        received_at=received_at,
    )


def _short_intent():
    """The LONG fixture setup mirrored to SHORT (invalidation ABOVE, targets BELOW).

    Same 100.0 entry reference and same 5.0 budgeted per-unit risk, so the SHORT assertions read on
    exactly the same scale as the LONG ones — the mirror is the point of the test.
    """
    base = _scenario()
    scenario = replace(
        base,
        input_digest="scenario-short-digest",
        side=Side.SHORT,
        invalidation=replace(base.invalidation, boundary=105.0),
        payoff=replace(
            base.payoff,
            targets=(
                replace(base.payoff.targets[0], band=PriceBand(89.0, 91.0, 90.0)),
            ),
        ),
    )
    return build_entry_intent(
        scenario,
        scenario.legs[0],
        _evidence(),
        decision_id="decision-short",
        cell_key=_cell_key(side=Side.SHORT),
    )


def _recorded_fill_drift(path, client_order_id: str):
    with sqlite3.connect(path) as connection:
        row = connection.execute(
            "SELECT fill_risk_drift FROM shadow_account_fills WHERE client_order_id = ?",
            (client_order_id,),
        ).fetchone()
    return None if row is None else row[0]


def test_a_fill_inside_the_risk_budget_is_unchanged_and_records_its_drift(tmp_path) -> None:
    """The ordinary path: the guard does not move it, and the fill's drift is durably measured."""
    harness = _build(tmp_path)

    report = harness.pipeline.run_once(NOW)

    assert report.filled == 1
    assert report.consumed == 1
    # |100.11001 - 95| / 6.0 — BELOW 1.0, which is E-1's whole point: the budget was taken at the
    # band top (101), so a fill at 100.11 is strictly inside the risk 06 approved. Before E-1 the
    # same fill measured 1.022x and the ceiling was silently absorbing the lane's own mid-band
    # pricing error.
    # ⚠️ 0.852 is a FIXTURE number, not a live one: this fixture's stop is 5% wide (invalidation 95
    # on a 100 reference) against a 2% band, and its book spread is 20 bp (99.9/100.1). The only
    # authority on the live distribution is the ledger cohort the ceiling was set from.
    drift = _recorded_fill_drift(harness.path, harness.client_order_id)
    assert drift == pytest.approx(0.8516683, abs=1e-6)
    assert drift < 1.0  # every in-band fill is inside the budget by construction now


def test_a_fill_that_drifts_past_the_risk_budget_is_atomically_abandoned(tmp_path) -> None:
    """The S1-1 defect: 06 approved the size, the fill landed 1.15x+ farther from the armed stop."""
    # 1.0 unit at ask 100.9 then an air pocket to 102.6: the book MID is 100.8 (inside the 99-101
    # band, so the band fence passes) but the 15-unit taker walk averages 102.4969 ->
    # |102.4969 - 95| / 6.0 = 1.2495. The payoff target is the fixture's own 109-111 band, so the
    # target fee floor (checked BEFORE this guard) passes with room — the denial can only come
    # from the drift ceiling.
    # 가드 거동은 기본값이 아니라 명시 캡에서 검증한다(기본 1.8은 07-29 백필 정정 — 이 좌표는
    # 원 설계 캡 1.15를 기준으로 만든 것이라 캡을 그대로 고정 주입).
    harness = _build(
        tmp_path,
        limits=RiskLimits(max_fill_risk_drift=1.15),
        depth_books=[
            _deep_book(),
            _walk_book(100.9, 1.0, 102.6, NOW + timedelta(seconds=3)),
        ],
    )

    report = harness.pipeline.run_once(NOW)

    assert report.filled == 0
    assert report.partially_filled == 0
    assert report.claim_denied == 1
    assert report.consumed == 1
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.PREPARED
    with sqlite3.connect(harness.path) as connection:
        state, reason = connection.execute(
            "SELECT state, reason FROM effect_outbox WHERE client_order_id = ?",
            (harness.client_order_id,),
        ).fetchone()
        reservation_state = connection.execute(
            "SELECT state FROM risk_reservations"
        ).fetchone()[0]
    assert state == "denied"
    assert reason == "entry_risk_drift_exceeded_at_fill"
    # Fail-closed all the way: the capacity is returned, no position exists, and no fee was paid for
    # a trade that never happened.
    assert reservation_state == "released"
    assert harness.effect_store.read_shadow_account().open_positions == ()
    assert harness.effect_store.read_shadow_account().fees_paid == 0.0
    assert _recorded_fill_drift(harness.path, harness.client_order_id) is None
    assert harness.scenario_store.read_ready_intents() == ()


def test_a_fill_just_under_the_ceiling_still_fills(tmp_path) -> None:
    """The other side of the same boundary — the guard refuses a tail, not ordinary slippage."""
    # The SAME shape as the deny case with a shallower pocket: 5.0 units at 100.9 then 102.2 ->
    # a 101.7768 average -> 1.1295 < 1.15. Only the walk depth differs, so the pair isolates the
    # ceiling itself rather than two unrelated books.
    harness = _build(
        tmp_path,
        limits=RiskLimits(max_fill_risk_drift=1.15),
        depth_books=[
            _deep_book(),
            _walk_book(100.9, 5.0, 102.2, NOW + timedelta(seconds=3)),
        ],
    )

    report = harness.pipeline.run_once(NOW)

    assert report.filled == 1
    assert report.consumed == 1
    drift = _recorded_fill_drift(harness.path, harness.client_order_id)
    assert drift == pytest.approx(1.1294739, abs=1e-6)
    assert drift < 1.15


def test_the_ceiling_is_inclusive_so_a_fill_exactly_at_the_cap_is_kept(tmp_path) -> None:
    """``drift > cap`` (not >=): a fill sitting exactly ON the budget is not a budget breach.

    The boundary is taken from the lane's OWN recorded measurement rather than re-derived here, so
    the test cannot drift away from the production formula it is pinning.
    """
    def _run(name, cap):
        directory = tmp_path / name
        directory.mkdir()
        harness = _build(
            directory,
            depth_books=[_deep_book(), _drift_book(101.0, NOW + timedelta(seconds=3))],
            limits=RiskLimits(max_fill_risk_drift=cap),
        )
        return harness, harness.pipeline.run_once(NOW)

    permissive, report = _run("permissive", 1.9)
    assert report.filled == 1
    exact = _recorded_fill_drift(permissive.path, permissive.client_order_id)
    assert exact is not None and exact > 1.0

    _at_cap, at_cap_report = _run("at-cap", exact)
    assert at_cap_report.filled == 1

    just_below_cap, report = _run("below-cap", math.nextafter(exact, 1.0))
    assert report.filled == 0 and report.claim_denied == 1
    with sqlite3.connect(just_below_cap.path) as connection:
        reason = connection.execute(
            "SELECT reason FROM effect_outbox WHERE client_order_id = ?",
            (just_below_cap.client_order_id,),
        ).fetchone()[0]
    assert reason == "entry_risk_drift_exceeded_at_fill"


def test_a_short_entry_is_gated_on_the_same_scale_as_a_long(tmp_path) -> None:
    """Mirror geometry (stop 105 ABOVE, budget 6.0): the adverse side is DOWN, the ceiling is one.

    E-1 sizes a SHORT on the band BOTTOM (99), so its budget is |99 - 105| = 6.0 — the same number
    the LONG carries from |101 - 95|. The mirror is the point of the test.
    """
    # 1.0 unit at bid 99.1 then an air pocket to 97.4: mid 99.2 is inside the band, the 15-unit
    # walk averages 97.5036 (1 bp latency, adverse = downward for a SHORT) ->
    # |97.5036 - 105| / 6.0 = 1.2494 > 1.15. The 89-91 target sits far below the fill, so the fee
    # floor passes.
    harness = _build(
        tmp_path,
        intent=_short_intent(),
        edge=_edge(side=Side.SHORT),
        limits=RiskLimits(max_fill_risk_drift=1.15),
        depth_books=[
            _deep_book(),
            _short_walk_book(99.1, 1.0, 97.4, NOW + timedelta(seconds=3)),
        ],
    )

    report = harness.pipeline.run_once(NOW)

    assert report.filled == 0
    assert report.claim_denied == 1
    with sqlite3.connect(harness.path) as connection:
        state, reason = connection.execute(
            "SELECT state, reason FROM effect_outbox WHERE client_order_id = ?",
            (harness.client_order_id,),
        ).fetchone()
    assert (state, reason) == ("denied", "entry_risk_drift_exceeded_at_fill")
    assert harness.effect_store.read_shadow_account().open_positions == ()


def test_a_short_entry_inside_its_budget_still_fills(tmp_path) -> None:
    """The SHORT ceiling is not a blanket refusal — the mirror of the LONG pass case."""
    # bid 99.5 -> fill 99.49005 -> |99.49005 - 105| / 6.0 = 0.9183 — inside the budget, as every
    # in-band fill now is (E-1).
    harness = _build(
        tmp_path,
        intent=_short_intent(),
        edge=_edge(side=Side.SHORT),
        depth_books=[_deep_book(), _short_fill_book(99.5, NOW + timedelta(seconds=3))],
    )

    report = harness.pipeline.run_once(NOW)

    assert report.filled == 1
    drift = _recorded_fill_drift(harness.path, harness.client_order_id)
    assert drift == pytest.approx(0.9183250, abs=1e-6)
    assert drift < 1.0


# ── wrong-side fill (P3): the ADD lane's ``add_fill_crosses_current_stop`` symmetry ──


def test_a_long_fill_that_punched_through_the_approved_stop_is_abandoned(tmp_path) -> None:
    """A position born already stopped out is refused as its OWN cause, not as a drift number.

    This is the case the ratio structurally cannot express: |94.0094 - 95| / 6.0 = 0.165, i.e. the
    V-shaped magnitude reads a TINY drift for a catastrophic fill and would sail through the ceiling.
    """
    harness = _build(
        tmp_path,
        depth_books=[_deep_book(), _drift_book(94.0, NOW + timedelta(seconds=3))],
    )

    report = harness.pipeline.run_once(NOW)

    assert report.filled == 0
    assert report.claim_denied == 1
    assert report.consumed == 1
    with sqlite3.connect(harness.path) as connection:
        state, reason = connection.execute(
            "SELECT state, reason FROM effect_outbox WHERE client_order_id = ?",
            (harness.client_order_id,),
        ).fetchone()
        reservation_state = connection.execute(
            "SELECT state FROM risk_reservations"
        ).fetchone()[0]
    assert (state, reason) == ("denied", "entry_fill_crosses_approved_stop")
    assert reservation_state == "released"
    assert harness.effect_store.read_shadow_account().open_positions == ()
    assert harness.effect_store.read_shadow_account().fees_paid == 0.0


def test_a_short_fill_that_punched_through_the_approved_stop_is_abandoned(tmp_path) -> None:
    """Directional mirror: for a SHORT the stop is ABOVE, so crossing means filling too HIGH."""
    # bid 106 -> fill 105.9894 >= the approved stop 105.0.
    harness = _build(
        tmp_path,
        intent=_short_intent(),
        edge=_edge(side=Side.SHORT),
        depth_books=[_deep_book(), _short_fill_book(106.0, NOW + timedelta(seconds=3))],
    )

    report = harness.pipeline.run_once(NOW)

    assert report.filled == 0
    assert report.claim_denied == 1
    with sqlite3.connect(harness.path) as connection:
        state, reason = connection.execute(
            "SELECT state, reason FROM effect_outbox WHERE client_order_id = ?",
            (harness.client_order_id,),
        ).fetchone()
    assert (state, reason) == ("denied", "entry_fill_crosses_approved_stop")
    assert harness.effect_store.read_shadow_account().open_positions == ()


def test_the_crossing_check_owns_the_reason_before_the_drift_ceiling(tmp_path) -> None:
    """Ordering lock: a fill that is BOTH through the stop and far from it reports the crossing.

    ask 89 -> fill 89.0089: |89.0089 - 95| / 5.0 = 1.198 would trip the drift ceiling too, so this
    pins which of the two owns the denial (the more specific cause) rather than leaving it to
    statement order drifting in a later edit.
    """
    harness = _build(
        tmp_path,
        depth_books=[_deep_book(), _drift_book(89.0, NOW + timedelta(seconds=3))],
    )

    report = harness.pipeline.run_once(NOW)

    assert report.filled == 0
    with sqlite3.connect(harness.path) as connection:
        reason = connection.execute(
            "SELECT reason FROM effect_outbox WHERE client_order_id = ?",
            (harness.client_order_id,),
        ).fetchone()[0]
    assert reason == "entry_fill_crosses_approved_stop"


def test_an_entry_whose_durable_risk_budget_is_unreadable_is_abandoned_not_retried(tmp_path) -> None:
    """No measurable budget -> no fill. Fail-closed, and TERMINAL rather than an endless retry.

    Without those durable facts the fill transaction refuses the risk increase anyway and
    ``_place_protection`` would raise AFTER the fill — i.e. a filled, unprotected position on an
    unconsumed intent. Abandoning here makes the disposition terminal and diagnosable.
    """

    class _NoUnitRiskStore(SqliteEffectStore):
        def read_approved_unit_risk(self, client_order_id):
            return None

    harness = _build(tmp_path, effect_store_cls=_NoUnitRiskStore)

    report = harness.pipeline.run_once(NOW)

    assert report.filled == 0
    assert report.claim_denied == 1
    assert report.consumed == 1
    assert report.intent_errors == ()
    with sqlite3.connect(harness.path) as connection:
        state, reason = connection.execute(
            "SELECT state, reason FROM effect_outbox WHERE client_order_id = ?",
            (harness.client_order_id,),
        ).fetchone()
    assert (state, reason) == ("denied", "entry_risk_budget_unreadable_at_fill")
    assert harness.effect_store.read_shadow_account().open_positions == ()


def test_execution_book_after_reservation_expiry_is_atomically_abandoned(tmp_path) -> None:
    """A late fill is denied even when no periodic reservation reaper ran first."""
    late_receive = NOW + timedelta(seconds=6)
    harness = _build(
        tmp_path,
        depth_books=[_deep_book(), _deep_book(received_at=late_receive)],
    )

    report = harness.pipeline.run_once(NOW)

    assert report.filled == 0
    assert report.partially_filled == 0
    assert report.claim_denied == 1
    assert report.consumed == 1
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.PREPARED
    with sqlite3.connect(harness.path) as connection:
        state, reason = connection.execute(
            "SELECT state, reason FROM effect_outbox WHERE client_order_id = ?",
            (harness.client_order_id,),
        ).fetchone()
        reservation_state = connection.execute(
            "SELECT state FROM risk_reservations"
        ).fetchone()[0]
    assert state == "denied"
    assert reason == "reservation_expired"
    assert reservation_state == "released"
    denial = harness.effect_store.read_binding_telemetry()[-1]
    assert denial.decision == "deny"
    assert denial.reasons == ("reservation_expired",)
    assert denial.observed_at == late_receive


def test_crash_after_fill_economics_deny_resumes_at_durable_deny(tmp_path) -> None:
    path = tmp_path / "entry-exec.sqlite3"
    real_scenario_store = SqliteScenarioStore(path)
    flaky = _FlakyConsumeStore(real_scenario_store)
    base = _intent()
    # 06 통과 / 체결가 재검사 탈락 구간 (위 테스트와 같은 기하 — 하한 0.3030%).
    near = replace(
        base.payoff.targets[0],
        band=replace(base.payoff.targets[0].band, low=101.35, high=101.42, reference=101.385),
    )
    intent = replace(base, payoff=replace(base.payoff, targets=(near,)))
    intent = replace(intent, payload_digest=expected_entry_intent_payload_digest(intent))
    harness = _build(
        tmp_path,
        intent=intent,
        scenario_store=flaky,
        depth_books=[_deep_book(), _adverse_execution_book()],
        # 2026-09-05: 06 RR 하한(기본 1.2) 도입 — 이 픽스처(목표 101.35: 보상 0.35 / 리스크 6.0 =
        # RR 0.058, 두 다리 모두 불리한 진입가 101 기준)는 체결시점 수수료 재검사 계약만 잠그므로
        # RR 축은 명시적으로 그 아래로 낮춘다(기하 불변).
        limits=RiskLimits(min_reward_to_risk=0.05),
    )

    first = harness.pipeline.run_once(NOW)
    assert first.consumed == 0
    assert len(first.intent_errors) == 1
    assert harness.effect_store.outbox_state(harness.client_order_id) is EffectState.DENIED
    assert harness.scenario_store.read_ready_intents()

    second = harness.pipeline.run_once(NOW + timedelta(seconds=1))
    assert second.claim_denied == 1
    assert second.consumed == 1
    assert second.intent_errors == ()
    assert harness.effect_store.read_projection(harness.client_order_id).status is ExecutionStatus.PREPARED
    assert harness.effect_store.read_shadow_account().open_positions == ()
    assert harness.scenario_store.read_ready_intents() == ()


def test_risk_denied_intent_is_consumed_without_effect_record(tmp_path) -> None:
    harness = _build(
        tmp_path, portfolio=_portfolio(kill=True), seed_via_scenario=True
    )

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
    assert (
        harness.scenario_store.read_leg(
            harness.intent.scenario_id, harness.intent.leg_id
        ).runtime.state.value
        == "risk_denied"
    )


def test_claim_kill_trip_denies_releases_reservation_and_consumes(tmp_path) -> None:
    harness = _build(tmp_path, trip_kill=True, seed_via_scenario=True)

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
    assert (
        harness.scenario_store.read_leg(
            harness.intent.scenario_id, harness.intent.leg_id
        ).runtime.state.value
        == "risk_denied"
    )


def test_incomplete_fill_records_partial_position_honestly(tmp_path) -> None:
    # Deep decision book (sizes the order), thin execution book (fills only partially).
    # X6 single-shot: the executed sliver + its taker fee are recorded honestly as
    # PARTIALLY_FILLED and a real partial position is opened and protected — the fill is
    # NOT censored as a REJECTED zero-fill (which would delete real units + fee from the
    # shadow ledger and starve calibration).
    harness = _build(tmp_path, depth_books=[_deep_book(), _thin_book()])

    report = harness.pipeline.run_once(NOW)

    assert report.partially_filled == 1
    assert report.zero_fill == 0
    assert report.filled == 0
    assert report.consumed == 1
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.PARTIALLY_FILLED
    # Only the visible 0.5 units filled (thin ask), strictly below the requested size.
    assert 0 < projection.cumulative_filled_quantity < projection.requested_quantity
    assert projection.cumulative_filled_quantity == pytest.approx(0.5)
    # The partial stop protection was atomically placed for the executed quantity.
    assert projection.protected_quantity == pytest.approx(
        projection.cumulative_filled_quantity
    )
    # The real (partial) fill and its taker fee reached the shadow ledger.
    account = harness.effect_store.read_shadow_account()
    assert account.fees_paid > 0
    assert len(account.open_positions) == 1
    assert account.open_positions[0].quantity == pytest.approx(0.5)
    # The reservation converted to the (partial) position — CONSUMED, not left active
    # (which would double-count risk against the caps).
    with sqlite3.connect(harness.path) as connection:
        state = connection.execute(
            "SELECT state FROM risk_reservations"
        ).fetchone()
    assert state[0] == ReservationState.CONSUMED.value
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
    _seed_scenario_handoff(scenario_store, _scenario(), first)
    _seed_scenario_handoff(
        scenario_store,
        replace(
            _scenario(),
            scenario_id="scenario-2",
            input_digest="scenario-2-digest",
            strategy_id="strategy-2",
        ),
        second,
    )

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


def _sole_reservation_id(path) -> str:
    with sqlite3.connect(path) as connection:
        return connection.execute(
            "SELECT reservation_id FROM risk_reservations"
        ).fetchone()[0]


def test_kill_tripped_between_claim_and_fill_recovers_in_the_same_tick(tmp_path) -> None:
    # S0-1 kill TOCTOU + S1-2 same-tick recovery: the claim committed (storing the verified
    # epoch), then the kill trips before the fill commits. The record_execution epoch guard
    # re-reads the live authority INSIDE the fill transaction and fails closed — no shadow
    # position opens, the fill rolls back. The entry lane then recovers in THIS SAME tick
    # (not the next resume): it denies the CLAIMED outbox and releases the reservation, so
    # the released cap is never left dangling across the ≤TTL resume window.
    harness = _build(tmp_path, effect_store_cls=_KillRaceStore)

    first = harness.pipeline.run_once(NOW)

    assert first.filled == 0
    assert first.partially_filled == 0
    assert first.claim_denied == 1
    assert first.consumed == 1
    assert first.intent_errors == ()  # recovered gracefully — no per-intent error
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.PREPARED  # fill rolled back
    assert projection.cumulative_filled_quantity == 0
    assert harness.effect_store.read_shadow_account().open_positions == ()
    # The reservation is released in the SAME tick as the abort (the S1-2 fix).
    assert (
        _reservation_state(harness.path, _sole_reservation_id(harness.path))
        == ReservationState.RELEASED.value
    )

    # A follow-up tick is a no-op: the intent is already consumed and the outbox DENIED.
    second = harness.pipeline.run_once(NOW + timedelta(seconds=1))
    assert second.claim_denied == 0
    assert second.filled == 0
    assert harness.effect_store.read_shadow_account().open_positions == ()


def test_kill_tripped_then_cleared_between_claim_and_fill_recovers_on_epoch(tmp_path) -> None:
    # S0-1 epoch comparison + S1-2 same-tick recovery: the kill trips AND clears in the
    # claim->fill window, so kill_entries reads False at fill time — but the monotonic epoch
    # advanced. The guard compares the epoch (not just the boolean), so the fill still fails
    # closed, and the same-tick recovery denies + releases on the epoch DRIFT (kill_epoch_
    # changed), not the boolean flag. Without the epoch check a trip->clear race would slip a
    # forbidden entry through.
    harness = _build(
        tmp_path,
        effect_store_cls=_KillRaceStore,
        effect_store_kwargs={"clear_after_trip": True},
    )

    first = harness.pipeline.run_once(NOW)

    assert first.filled == 0
    assert first.claim_denied == 1
    assert first.consumed == 1
    assert first.intent_errors == ()
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.PREPARED
    assert harness.effect_store.read_shadow_account().open_positions == ()
    # Released in the same tick despite kill_entries reading clear — the epoch drift drives it.
    assert (
        _reservation_state(harness.path, _sole_reservation_id(harness.path))
        == ReservationState.RELEASED.value
    )


def test_depth_received_after_now_is_stamped_honestly_not_laundered(tmp_path) -> None:
    # S0-2 timestamp laundering: a depth that arrives AFTER this tick's ``now`` must record
    # its real (post-now) receive instant as the fill's acceptance clock — never be
    # re-labelled to ``now``. The shadow lookahead guard then anchors to truth: as_of ==
    # accepted_at == the real receive time, and a genuinely future book could no longer
    # masquerade as coincident with an earlier decision.
    late_receive = NOW + timedelta(seconds=5)
    harness = _build(tmp_path, depth_books=[_deep_book(received_at=late_receive)])

    report = harness.pipeline.run_once(NOW)

    assert report.filled == 1
    projection = harness.effect_store.read_projection(harness.client_order_id)
    # The fill's observed instant is the real receive time (after ``now``) — honest, not
    # laundered back to the tick clock.
    assert projection.last_observed_at == late_receive
    assert projection.last_observed_at > NOW


def test_filled_but_unprotected_intent_survives_ttl_and_protects_on_late_resume(
    tmp_path,
) -> None:
    # S1-5 unprotected-position permanence: the entry fills but the protection placement
    # crashes, then the process is down past the intent TTL. The tick-head reaper must
    # PRESERVE the filled-but-unprotected intent (not prune it as stale) so a late resume can
    # place the deferred stop — otherwise the shadow position is stranded unprotected forever.
    harness = _build(tmp_path, effect_store_cls=_FlakyProtectionStore)

    first = harness.pipeline.run_once(NOW)
    assert first.filled == 0
    assert first.consumed == 0
    projection_after_first = harness.effect_store.read_projection(harness.client_order_id)
    assert projection_after_first.status is ExecutionStatus.FILLED
    assert projection_after_first.protected_quantity == 0

    # Late resume, PAST the intent TTL: the reaper preserves the unprotected intent, and the
    # deferred protection is placed (the flaky store's second prepare_management succeeds).
    late = harness.intent.expires_at + timedelta(seconds=1)
    second = harness.pipeline.run_once(late)

    assert second.filled == 1
    assert second.consumed == 1
    assert second.intent_errors == ()
    projection_after_second = harness.effect_store.read_projection(harness.client_order_id)
    assert projection_after_second.protected_quantity == pytest.approx(
        projection_after_second.cumulative_filled_quantity
    )
    assert harness.scenario_store.read_ready_intents() == ()


def test_late_resume_protection_is_timestamped_now_not_backdated_to_the_fill(
    tmp_path,
) -> None:
    # S1-6 protection backdate: a late resume must stamp the protection ledger at the resume
    # ``now`` — NOT backdate it to the (long-past) fill instant, which would record an
    # already-expired stop as if it had existed since the fill.
    harness = _build(tmp_path, effect_store_cls=_FlakyProtectionStore)

    harness.pipeline.run_once(NOW)  # fill commits; protection crashes
    fill_projection = harness.effect_store.read_projection(harness.client_order_id)
    fill_instant = fill_projection.last_observed_at

    late = harness.intent.expires_at + timedelta(seconds=1)
    harness.pipeline.run_once(late)

    protect_projection = harness.effect_store.read_projection(
        f"protect:{harness.client_order_id}"
    )
    # The stop's activation (NEW) event was stamped at the resume ``now``, not backdated.
    assert protect_projection.last_observed_at == late
    assert protect_projection.last_observed_at != fill_instant


def test_band_drift_holds_the_intent_without_consuming(tmp_path):
    """05-4/07-4(2026-08-04 채택): 체결 직전 존 재확인 — 술어는 트리거의 mark-inside-band 를
    집행 시점의 북 mid 로 미러링한다. 시장(mid)이 밴드 밖이면 그 틱은 체결하지 않고 durable
    intent 를 그대로 둔다(비소비, 다음 틱 재시도). 시장이 밴드로 돌아오면 같은 intent 가 그대로
    체결된다. 07-28 실사고(자기 밴드 상단 위 체결 후 가격 폭주)의 재발 방지 잠금."""
    from dataclasses import replace as _replace

    harness = _build(tmp_path)
    harness.pipeline._book_source.quote = _replace(
        _quote(), bid_price=199.8, ask_price=200.0  # 밴드 [99,101] 위로 폭주한 시장
    )

    held = harness.pipeline.run_once(NOW)

    assert held.band_drifted == 1
    assert held.filled == 0 and held.consumed == 0  # 소비 안 됨 — 다음 틱 재평가

    harness.pipeline._book_source.quote = _quote()  # 시장 복귀
    resumed = harness.pipeline.run_once(NOW)
    assert resumed.filled == 1  # 같은 intent 그대로 체결


def test_intrabar_boundary_breach_cancels_without_claiming_structural_invalidation(tmp_path):
    """A READY intent is canceled conservatively, but a quote flicker is not a closed-bar fact."""
    from dataclasses import replace as _replace

    harness = _build(tmp_path, seed_via_scenario=True)
    harness.pipeline._book_source.quote = _replace(
        _quote(), bid_price=93.9, ask_price=94.1  # LONG invalidation boundary is 95
    )

    report = harness.pipeline.run_once(NOW)

    assert report.risk_denied == 1
    assert report.claim_denied == 0
    assert report.filled == 0 and report.consumed == 1
    assert harness.effect_store.outbox_state(harness.client_order_id) is None
    assert harness.scenario_store.read_ready_intents() == ()
    assert (
        harness.scenario_store.read_leg(
            harness.intent.scenario_id, harness.intent.leg_id
        ).runtime.state.value
        == "risk_denied"
    )


def test_durable_watcher_invalidation_blocks_fill_after_mark_reclaims(tmp_path):
    """A closed-bar watcher fact outranks a later intrabar mark reclaim in the order lane."""
    harness = _build(tmp_path, seed_via_scenario=True)
    current = harness.scenario_store.read_leg(
        harness.intent.scenario_id, harness.intent.leg_id
    )
    invalidated = reduce_leg(
        current.runtime,
        EntryEvent(
            event_id="watcher-closed-bar-invalidated",
            scenario_id=harness.intent.scenario_id,
            leg_id=harness.intent.leg_id,
            kind=EntryEventType.INVALIDATED,
            revision=current.revision + 1,
            occurred_at=NOW,
        ),
    )
    assert harness.scenario_store.apply_leg_event(
        harness.intent.scenario_id,
        harness.intent.leg_id,
        invalidated,
        expected_revision=current.revision,
    )

    report = harness.pipeline.run_once(NOW)

    assert report.claim_denied == 1
    assert report.filled == 0 and report.consumed == 1
    assert harness.effect_store.outbox_state(harness.client_order_id) is None
    assert harness.scenario_store.read_ready_intents() == ()


def test_terminal_cas_after_stale_read_is_rechecked_atomically_at_claim(tmp_path):
    real_store = SqliteScenarioStore(tmp_path / "entry-exec.sqlite3")
    raced_store = _InvalidateAfterStaleReadStore(real_store)
    harness = _build(
        tmp_path,
        scenario_store=raced_store,
        seed_via_scenario=True,
    )

    report = harness.pipeline.run_once(NOW)

    assert report.filled == 0
    assert report.claim_denied == 1
    assert harness.effect_store.outbox_state(harness.client_order_id) is EffectState.DENIED
    stored = real_store.read_leg(harness.intent.scenario_id, harness.intent.leg_id)
    assert stored is not None
    assert stored.runtime.state is LegState.INVALIDATED


def test_terminal_cas_after_claim_is_rechecked_in_the_fill_transaction(tmp_path):
    harness = _build(
        tmp_path,
        effect_store_cls=_InvalidateBeforeFillStore,
        seed_via_scenario=True,
    )

    report = harness.pipeline.run_once(NOW)

    assert report.filled == 0
    assert report.claim_denied == 1
    assert report.intent_errors == ()
    assert harness.effect_store.has_open_shadow_position(harness.client_order_id) is False
    assert harness.effect_store.outbox_state(harness.client_order_id) is EffectState.DENIED
    assert harness.scenario_store.read_ready_intents() == ()
    with sqlite3.connect(harness.path) as connection:
        reservation_state = connection.execute(
            "SELECT state FROM risk_reservations"
        ).fetchone()[0]
        approval_state = connection.execute(
            "SELECT state FROM effect_approvals"
        ).fetchone()[0]
        fill_events = connection.execute(
            "SELECT COUNT(*) FROM execution_events"
        ).fetchone()[0]
    assert reservation_state == ReservationState.RELEASED.value
    assert approval_state == EffectState.DENIED.value
    assert fill_events == 0
    replay = harness.pipeline.run_once(NOW + timedelta(seconds=1))
    assert replay.ready == 0 and replay.filled == 0 and replay.intent_errors == ()


def test_restart_with_claimed_entry_and_durable_invalidation_denies_without_fill(tmp_path):
    crashed = _build(
        tmp_path,
        effect_store_cls=_FlakyFillStore,
        seed_via_scenario=True,
    )
    first = crashed.pipeline.run_once(NOW)
    assert len(first.intent_errors) == 1
    assert crashed.effect_store.outbox_state(crashed.client_order_id) is EffectState.CLAIMED
    current = crashed.scenario_store.read_leg(
        crashed.intent.scenario_id, crashed.intent.leg_id
    )
    invalidated = reduce_leg(
        current.runtime,
        EntryEvent(
            event_id="watcher-invalidates-during-restart-gap",
            scenario_id=crashed.intent.scenario_id,
            leg_id=crashed.intent.leg_id,
            kind=EntryEventType.INVALIDATED,
            revision=current.revision + 1,
            occurred_at=NOW + timedelta(milliseconds=1),
        ),
    )
    assert crashed.scenario_store.apply_leg_event(
        crashed.intent.scenario_id,
        crashed.intent.leg_id,
        invalidated,
        expected_revision=current.revision,
    )

    reborn = _build(tmp_path, seed_intent=False)
    report = reborn.pipeline.run_once(NOW + timedelta(seconds=1))

    assert report.claim_denied == 1
    assert report.filled == 0 and report.intent_errors == ()
    assert reborn.effect_store.outbox_state(reborn.client_order_id) is EffectState.DENIED
    assert reborn.effect_store.has_open_shadow_position(reborn.client_order_id) is False
    assert reborn.scenario_store.read_ready_intents() == ()
    stored = reborn.scenario_store.read_leg(
        reborn.intent.scenario_id, reborn.intent.leg_id
    )
    assert stored.runtime.state is LegState.INVALIDATED


def test_band_recheck_is_mid_semantics_not_far_touch(tmp_path):
    """상단 접촉 + 스프레드 교차 = 체결. mid 가 band.high(101.0)에 정확히 닿고 ask(101.1)는 밴드
    밖인 북 — far-touch 술어라면 굶기는(과차단) 케이스지만, 시장이 존 안에 있으므로 테이커가
    반스프레드를 지불하고 체결하는 것이 정당하다. 반대로 mid 가 반틱이라도 넘으면 보류."""
    from dataclasses import replace as _replace

    harness = _build(tmp_path)
    harness.pipeline._book_source.quote = _replace(
        _quote(), bid_price=100.9, ask_price=101.1  # mid 101.0 == band.high
    )
    report = harness.pipeline.run_once(NOW)
    assert report.band_drifted == 0
    assert report.filled == 1

    over_dir = tmp_path / "over"
    over_dir.mkdir()
    harness2 = _build(over_dir)
    harness2.pipeline._book_source.quote = _replace(
        _quote(), bid_price=101.0, ask_price=101.2  # mid 101.1 > band.high
    )
    report2 = harness2.pipeline.run_once(NOW)
    assert report2.band_drifted == 1
    assert report2.filled == 0


def test_fill_book_outside_the_band_is_abandoned_not_filled(tmp_path):
    """codex T4 S1(2026-08-04): 결정북 mid 검사(BAND_DRIFTED)는 fresh 경로 전용이고 집행 depth
    는 별도의 늦은 읽기다 — 존을 이탈한 집행북 체결이 드리프트 비율(스톱이 멀면 소값)만으로는
    안 잡힌다. 체결 직전 집행북 mid 가 밴드 밖이면 형제 재검들과 동일하게 terminal abandon.
    결정 quote(ask 100.1)는 밴드 [99,101] 안 → 첫 관문 통과, 집행북 mid ≈ 101.6 → 이탈."""
    harness = _build(
        tmp_path,
        depth_books=[_deep_book(), _drift_book(101.7, NOW + timedelta(seconds=3))],
    )

    report = harness.pipeline.run_once(NOW)

    assert report.filled == 0
    assert report.claim_denied == 1
    assert report.consumed == 1
    with sqlite3.connect(harness.path) as connection:
        state, reason = connection.execute(
            "SELECT state, reason FROM effect_outbox WHERE client_order_id = ?",
            (harness.client_order_id,),
        ).fetchone()
        reservation_state = connection.execute(
            "SELECT state FROM risk_reservations"
        ).fetchone()[0]
    assert (state, reason) == ("denied", "entry_band_departed_at_fill")
    assert reservation_state == "released"
    assert harness.effect_store.read_shadow_account().open_positions == ()


# ── 트리거가 선언한 확정 위치별 집행 영역 (closed-reclaim 확정의 영구 보류 회귀) ──
#
# Fixture geometry (tests.auto_trade.risk.test_engine._intent / _short_intent):
#   entry band            = [99, 101] (reference 100)
#   approved stop         = invalidation.boundary = 95 (LONG) / 105 (SHORT)
#   risk_per_unit         = |100 - stop| = 5.0
#   RiskLimits().max_fill_risk_drift = 1.8  ->  span = 9.0
# 따라서 reclaim 확정의 허용 영역은 LONG (95, 104], SHORT [96, 105) 이다. 결정 quote 와
# 집행 depth 는 이 하네스에서 서로 다른 늦은 읽기라(위 test_fill_book_outside_the_band...
# 와 같은 축) quote 만 밴드 밖으로 옮겨 **결정 시점 영역 술어 하나**를 격리 검증한다.


def _reclaim_confirmed(intent):
    """같은 intent 를 'closed-reclaim 이 확정한' 것으로 표시 — 기하는 한 글자도 바뀌지 않는다."""
    reclaimed = replace(
        intent,
        trigger_evidence=replace(intent.trigger_evidence, confirmed_beyond_band=True),
    )
    return replace(
        reclaimed, payload_digest=expected_entry_intent_payload_digest(reclaimed)
    )


def _quoted(harness, *, bid: float, ask: float):
    harness.pipeline._book_source.quote = replace(
        _quote(), bid_price=bid, ask_price=ask
    )
    return harness


def test_a_reclaim_confirmed_long_just_past_its_band_is_not_held(tmp_path):
    """라이브 진입 차단의 재현·회귀: closed-reclaim 계열(11 무기)은 '닫힌 봉 종가가 밴드 밖'
    일 때만 확정한다 — 확정과 inside-band 가 상호배타라 종전 술어에서는 모든 확정이
    BAND_DRIFTED 로 영구 보류됐다. 확정 방향으로 조금 벗어난 시장은 보류 대상이 아니다."""
    harness = _quoted(
        _build(tmp_path, intent=_reclaim_confirmed(_intent())),
        bid=101.1,
        ask=101.3,  # mid 101.2 — 밴드 [99,101] 위, 드리프트 천장 104 아래
    )

    report = harness.pipeline.run_once(NOW)

    assert report.band_drifted == 0
    assert report.filled == 1
    assert report.consumed == 1


def test_a_reclaim_confirmed_long_that_fell_back_below_its_band_is_held(tmp_path):
    """적대검수 S1 회귀: 되돌파가 **반증된** 구간은 싼 진입이 아니라 죽은 논지다.

    최초 구현은 허용 영역의 근단을 stop 에 뒀다. 그러면 (stop, band.low) — 밴드 위로 수용됐다가
    그 밴드 **아래로** 되돌아온 구간 — 이 통째로 허용된다. 실측된 대가: mid 95.05 에서 95.16 에
    체결되어 realized ``entry_cost_r`` 0.597, 정책 상한 0.33 의 1.8배다. 06 은 이걸 못 잡는다 —
    ``evaluate_entry_intent`` 는 전부 ``entry_band.reference`` 로 값을 매기고 호가를 보지 않는다.
    영역은 밴드를 **확정 방향으로만** 넓힌 상위집합이어야 한다.
    """
    harness = _quoted(
        _build(tmp_path, intent=_reclaim_confirmed(_intent())),
        bid=94.95,
        ask=95.15,  # mid 95.05 — 스톱(95) 위이지만 밴드 하단(99) 아래 = 되돌파 반증
    )

    report = harness.pipeline.run_once(NOW)

    assert report.band_drifted == 1
    assert report.filled == 0
    assert report.consumed == 0  # 보류이지 소비가 아니다 — 다음 틱에 재시도한다


def test_a_reclaim_confirmed_short_that_rallied_back_above_its_band_is_held(tmp_path):
    """SHORT 미러: 붕괴가 반증된 구간(band.high 위)은 허용 영역 밖이다."""
    harness = _quoted(
        _build(
            tmp_path,
            intent=_reclaim_confirmed(_short_intent()),
            edge=_edge(side=Side.SHORT),
        ),
        bid=104.85,
        ask=105.05,  # mid 104.95 — 스톱(105) 아래이지만 밴드 상단(101) 위
    )

    report = harness.pipeline.run_once(NOW)

    assert report.band_drifted == 1
    assert report.filled == 0
    assert report.consumed == 0


def test_a_reclaim_confirmed_short_just_past_its_band_is_not_held(tmp_path):
    """SHORT 미러: 확정 방향은 아래쪽(종가 < band.low)이고 허용 영역은 스톱(105) 아래로 열린다."""
    harness = _quoted(
        _build(
            tmp_path,
            intent=_reclaim_confirmed(_short_intent()),
            edge=_edge(side=Side.SHORT),
        ),
        bid=98.7,
        ask=98.9,  # mid 98.8 — 밴드 [99,101] 아래, 드리프트 바닥 96 위
    )

    report = harness.pipeline.run_once(NOW)

    assert report.band_drifted == 0
    assert report.filled == 1
    assert report.consumed == 1


def test_a_reclaim_confirmed_long_past_the_drift_ceiling_is_still_held(tmp_path):
    """영역은 무제한이 아니다 — 상한은 체결 게이트가 이미 집행하는 바로 그 max_fill_risk_drift
    다(새 상수 없음). 천장(95 + 1.8*5 = 104) 밖이면 종전과 같은 BAND_DRIFTED 보류·재시도."""
    harness = _quoted(
        _build(tmp_path, intent=_reclaim_confirmed(_intent())),
        bid=104.4,
        ask=104.6,  # mid 104.5 > 104
    )

    report = harness.pipeline.run_once(NOW)

    assert report.band_drifted == 1
    assert report.filled == 0 and report.consumed == 0  # 비소비 — 다음 틱 재평가
    assert harness.effect_store.outbox_state(harness.client_order_id) is None
    assert harness.effect_store.read_shadow_account().open_positions == ()


def test_a_reclaim_confirmed_short_past_the_drift_ceiling_is_still_held(tmp_path):
    harness = _quoted(
        _build(
            tmp_path,
            intent=_reclaim_confirmed(_short_intent()),
            edge=_edge(side=Side.SHORT),
        ),
        bid=95.4,
        ask=95.6,  # mid 95.5 < 105 - 1.8*5 = 96
    )

    report = harness.pipeline.run_once(NOW)

    assert report.band_drifted == 1
    assert report.filled == 0 and report.consumed == 0
    assert harness.effect_store.outbox_state(harness.client_order_id) is None
    assert harness.effect_store.read_shadow_account().open_positions == ()


def test_a_reclaim_confirmed_long_on_the_wrong_side_of_the_stop_is_held(tmp_path):
    """영역의 아래 끝은 승인 스톱이고 배타적이다 — 스톱에 정확히 닿은 mid 는 진입이 아니라
    무효화 지점이라 보류된다. 스톱을 완전히 관통한 mid 는 그보다 앞선 관문
    (``_intent_refusal`` = entry_boundary_breached_unconfirmed)이 이미 소유한다."""
    at_stop = _quoted(
        _build(tmp_path, intent=_reclaim_confirmed(_intent())),
        bid=94.9,
        ask=95.1,  # mid 95.0 == 승인 스톱
    )

    report = at_stop.pipeline.run_once(NOW)

    assert report.band_drifted == 1
    assert report.filled == 0 and report.consumed == 0
    assert at_stop.effect_store.read_shadow_account().open_positions == ()

    through_dir = tmp_path / "through"
    through_dir.mkdir()
    through = _quoted(
        _build(through_dir, intent=_reclaim_confirmed(_intent())),
        bid=93.9,
        ask=94.1,  # mid 94.0 < 스톱 — 노출은 어느 관문에서든 생기지 않는다
    )

    through_report = through.pipeline.run_once(NOW)

    assert through_report.filled == 0
    assert through_report.risk_denied == 1
    assert through.effect_store.read_shadow_account().open_positions == ()


def test_a_reclaim_confirmed_long_beyond_its_band_clears_both_gates(tmp_path):
    """두 집행 관문(결정 quote·집행 book)이 **같은** 영역을 써야 한다 — 갈라지면 pre-claim 이
    통과시킨 reclaim 진입을 체결 관문이 terminal 로 버려(보류 아님·소비됨) 확정이 그대로 죽는다.
    시장이 실제로 밴드 위에 있는(quote·depth 가 일치하는) 프로덕션 모양의 케이스."""
    beyond = _drift_book(101.7, NOW + timedelta(seconds=3))  # 두 북 모두 mid 101.6
    harness = _quoted(
        _build(
            tmp_path,
            intent=_reclaim_confirmed(_intent()),
            depth_books=[beyond, beyond],
        ),
        bid=101.5,
        ask=101.7,
    )

    report = harness.pipeline.run_once(NOW)

    assert report.band_drifted == 0
    assert report.filled == 1
    assert report.consumed == 1
    assert harness.effect_store.read_shadow_account().open_positions != ()


def test_a_reclaim_confirmed_short_beyond_its_band_clears_both_gates(tmp_path):
    beyond = _short_fill_book(98.3, NOW + timedelta(seconds=3))  # 두 북 모두 mid 98.4
    harness = _quoted(
        _build(
            tmp_path,
            intent=_reclaim_confirmed(_short_intent()),
            edge=_edge(side=Side.SHORT),
            depth_books=[beyond, beyond],
        ),
        bid=98.3,
        ask=98.5,
    )

    report = harness.pipeline.run_once(NOW)

    assert report.band_drifted == 0
    assert report.filled == 1
    assert report.consumed == 1
    assert harness.effect_store.read_shadow_account().open_positions != ()


@pytest.mark.parametrize(
    "name, intent_factory, edge_side, exec_book",
    (
        ("long", _intent, Side.LONG, _drift_book(106.0, NOW + timedelta(seconds=3))),
        (
            "short",
            _short_intent,
            Side.SHORT,
            _short_fill_book(94.0, NOW + timedelta(seconds=3)),
        ),
    ),
)
def test_a_reclaim_confirmed_execution_book_past_the_ceiling_is_abandoned(
    tmp_path, name, intent_factory, edge_side, exec_book
):
    """체결 관문의 영역도 무제한이 아니다 — 결정 시점에는 영역 안이었지만(기본 quote mid 100)
    집행북이 드리프트 천장(LONG 104 / SHORT 96)을 넘어가면 형제 재검들과 동일하게 terminal
    abandon. 사유 토큰·소비 거동은 종전 그대로다.

    천장 좌표는 E-1 로 이동했다: span = max_fill_risk_drift x **승인** 단위리스크이고 그 단위
    리스크가 5.0 -> 6.0 (밴드 far edge 사이징)이 됐으므로 LONG 천장 95+10.8 = 105.8 · SHORT
    바닥 105-10.8 = 94.2 다(종전 104 / 96)."""
    directory = tmp_path / name
    directory.mkdir()
    harness = _build(
        directory,
        intent=_reclaim_confirmed(intent_factory()),
        edge=_edge(side=edge_side),
        depth_books=[_deep_book(), exec_book],
    )

    report = harness.pipeline.run_once(NOW)

    assert report.filled == 0
    assert report.claim_denied == 1
    assert report.consumed == 1
    with sqlite3.connect(harness.path) as connection:
        state, reason = connection.execute(
            "SELECT state, reason FROM effect_outbox WHERE client_order_id = ?",
            (harness.client_order_id,),
        ).fetchone()
        reservation_state = connection.execute(
            "SELECT state FROM risk_reservations"
        ).fetchone()[0]
    assert (state, reason) == ("denied", "entry_band_departed_at_fill")
    assert reservation_state == "released"
    assert harness.effect_store.read_shadow_account().open_positions == ()


@pytest.mark.parametrize(
    "name, intent_factory, edge_side, inside, outside",
    (
        ("long", _intent, Side.LONG, (99.9, 100.1), (101.1, 101.3)),
        ("short", _short_intent, Side.SHORT, (99.9, 100.1), (98.7, 98.9)),
    ),
)
def test_a_mark_inside_band_intent_keeps_the_strict_band_predicate(
    tmp_path, name, intent_factory, edge_side, inside, outside
):
    """mark-inside-band 계열(8 무기)은 확정이 곧 inside-band 라 종전 술어가 그대로 옳다 —
    같은 좌표에서 reclaim 확정본은 통과하고(위 테스트) 이쪽은 보류된다. 차이는 트리거의
    선언 하나뿐이라는 것이 이 짝의 요지."""
    inside_dir = tmp_path / f"{name}-inside"
    inside_dir.mkdir()
    inside_harness = _quoted(
        _build(
            inside_dir, intent=intent_factory(), edge=_edge(side=edge_side)
        ),
        bid=inside[0],
        ask=inside[1],
    )
    inside_report = inside_harness.pipeline.run_once(NOW)
    assert inside_report.band_drifted == 0
    assert inside_report.filled == 1

    outside_dir = tmp_path / f"{name}-outside"
    outside_dir.mkdir()
    outside_harness = _quoted(
        _build(
            outside_dir, intent=intent_factory(), edge=_edge(side=edge_side)
        ),
        bid=outside[0],
        ask=outside[1],
    )
    outside_report = outside_harness.pipeline.run_once(NOW)
    assert outside_report.band_drifted == 1
    assert outside_report.filled == 0 and outside_report.consumed == 0
    assert outside_harness.effect_store.read_shadow_account().open_positions == ()


def test_a_band_drift_streak_expires_the_intent_and_frees_the_symbol(tmp_path):
    """E-2(2026-09-03 라이브 부검): 보류는 무한 재시도가 아니다.

    라이브에서 ``band_drifted`` 는 1,176 건이었고(감사 시점 로그 전체) 보류된 intent 는 TTL
    15분 동안 그 심볼을 점유해 다른 시나리오를 전부 defer 시켰다(``0/N admitted`` 98 건).
    밴드가 N 틱 연속으로 비어 있으면 그 트리거 관측은 이미 낡은 것이므로 intent 를 EXPIRED 로
    **소비**해 심볼을 즉시 놓아준다. 트레이드오프 정직화(quant REFUTE S2-2): ``LegState.EXPIRED``
    는 터미널이라 이 레그는 여기서 끝나고, 셋업은 04 가 다음 스캔에서 새 좌표로 다시
    materialize 해야 살아난다 — watcher 가 같은 레그를 재무장하는 것이 아니다.
    """
    from dataclasses import replace as _replace

    harness = _build(tmp_path, band_drift_max_holds=3)
    harness.pipeline._book_source.quote = _replace(
        _quote(), bid_price=199.8, ask_price=200.0  # 밴드 [99,101] 위로 폭주한 시장
    )

    for tick in range(2):
        held = harness.pipeline.run_once(NOW + timedelta(seconds=5 * tick))
        assert held.band_drifted == 1
        assert held.band_drift_expired == 0
        assert held.consumed == 0
        assert harness.scenario_store.read_ready_intents(), "still the symbol's opportunity"

    expired = harness.pipeline.run_once(NOW + timedelta(seconds=10))

    assert expired.band_drift_expired == 1
    assert expired.band_drifted == 0
    assert expired.consumed == 1
    assert expired.filled == 0
    # 심볼 해제: outbox 에 READY intent 가 남지 않으므로 04 기회 게이트의 점유도 사라진다.
    assert harness.scenario_store.read_ready_intents() == ()
    # 노출 0 — 예약도 포지션도 남기지 않는다.
    assert harness.effect_store.read_shadow_account().open_positions == ()


def test_an_economic_floor_deny_holds_the_intent_instead_of_retiring_the_leg(tmp_path):
    """B6 F-3: ``size_below_economic_floor`` 는 셋업 판정이 아니라 그 틱의 예산 사실이다.

    06 은 이 사유의 재시도 의미론을 진입 레인 계약으로 명시했는데(``RiskLimits.
    min_size_fraction_of_intent``), 종전 RISK_DENIED 경로는 레그를 ``LegState.RISK_DENIED``
    터미널로 닫아 그 전제를 거짓으로 만들었다 — 지연이 아니라 셋업 상실."""
    harness = _build(
        tmp_path,
        limits=RiskLimits(max_total_margin_fraction=0.01, max_leverage=3),
        band_drift_max_holds=3,
    )

    report = harness.pipeline.run_once(NOW)

    assert report.budget_held == 1
    assert report.risk_denied == 0
    assert report.consumed == 0  # 비소비 — intent 는 다음 틱에 그대로 남는다
    assert harness.scenario_store.read_ready_intents(), "leg stays READY for the next tick"
    assert harness.effect_store.read_shadow_account().open_positions == ()


def test_an_economic_floor_hold_streak_retires_on_the_shared_cap(tmp_path):
    """무한 보류 금지 — BAND_DRIFTED 와 **같은 카운터**를 쓰고 같은 상한에서 은퇴한다.
    라벨만 원인별로 갈라 센서스를 보존한다(band-drift 은퇴와 합산되지 않는다)."""
    harness = _build(
        tmp_path,
        limits=RiskLimits(max_total_margin_fraction=0.01, max_leverage=3),
        band_drift_max_holds=3,
    )

    for tick in range(2):
        held = harness.pipeline.run_once(NOW + timedelta(seconds=5 * tick))
        assert held.budget_held == 1 and held.budget_held_expired == 0

    expired = harness.pipeline.run_once(NOW + timedelta(seconds=10))

    assert expired.budget_held_expired == 1
    assert expired.band_drift_expired == 0  # 원인별 라벨 분리
    assert expired.budget_held == 0
    assert expired.consumed == 1
    assert harness.scenario_store.read_ready_intents() == ()


def test_a_deny_for_another_reason_still_consumes_the_intent(tmp_path):
    """단독 사유일 때만 보류다 — 사유가 다르면(여기서는 같은 심볼 포지션 중복) 레그가 진짜로
    게이트를 통과하지 못한 것이므로 종전 RISK_DENIED(소비) 경로가 그대로 선다."""
    from tests.auto_trade.risk.test_engine import _open_position

    harness = _build(
        tmp_path,
        portfolio=_portfolio(
            positions=(_open_position("BTCUSDT", "btc-beta", quantity=1.0, leverage=5),)
        ),
    )

    report = harness.pipeline.run_once(NOW)

    assert report.risk_denied == 1
    assert report.budget_held == 0
    assert report.consumed == 1
    assert harness.scenario_store.read_ready_intents() == ()


def test_a_returning_market_resets_the_band_drift_streak(tmp_path):
    """연속(streak)이지 누적이 아니다 — 밴드로 돌아오면 카운터는 0 으로 돌아간다."""
    from dataclasses import replace as _replace

    harness = _build(tmp_path, band_drift_max_holds=2)
    away = _replace(_quote(), bid_price=199.8, ask_price=200.0)
    home = _quote()

    harness.pipeline._book_source.quote = away
    assert harness.pipeline.run_once(NOW).band_drifted == 1
    harness.pipeline._book_source.quote = home
    # 복귀한 틱에 그대로 체결된다 — 상한 2 였지만 streak 이 끊겼으므로 만료는 없다.
    returned = harness.pipeline.run_once(NOW + timedelta(seconds=5))
    assert returned.filled == 1 and returned.band_drift_expired == 0


# ── E-4 배선: 06 이 승인 시점 adverse top-of-book 으로 사이징한다 ─────────────────────


def _approved_sizing_price(path, client_order_id: str):
    """``execution_order_facts.reference_price`` = ``RiskApproval.approved_entry_price``
    (``execute/models.build_entry_order``) = 06 이 실제로 사이징한 좌표다."""
    with sqlite3.connect(path) as connection:
        row = connection.execute(
            "SELECT reference_price, order_quantity, initial_risk_cash, stop_price "
            "FROM execution_order_facts WHERE client_order_id = ?",
            (client_order_id,),
        ).fetchone()
    return row


def test_the_entry_lane_sizes_on_the_best_ask_it_would_actually_pay(tmp_path):
    """E-4 배선 계약: pre-claim 게이트가 이미 쥐고 있는 book 의 adverse top-of-book 이
    06 사이징 좌표로 흘러야 한다. 배선이 없으면 다이얼이 아니라 죽은 인자가 된다(§3-O).

    호가 99.9/101.1 은 mid 100.5 라 밴드 [99,101] 안(=보류 없음)이지만, LONG 이 실제로
    지불할 가격은 101.1 로 밴드 상단(E-1 좌표 101.0)보다 손실측이다.

    RR 축은 낮춰 둔다(2026-09-05): 이 120bp 스프레드 호가에서 조립되는 집행 tail 이 불리한 진입가를
    밴드 위로 밀어 RR 이 1.2 아래로 내려간다 — 이 테스트는 사이징 좌표 배선 계약이지 RR 정책이 아니다."""
    harness = _quoted(
        _build(tmp_path, limits=RiskLimits(min_reward_to_risk=0.5)), bid=99.9, ask=101.1
    )

    report = harness.pipeline.run_once(NOW)

    assert report.filled == 1 and report.band_drifted == 0
    reference_price, quantity, risk_cash, stop_price = _approved_sizing_price(
        harness.path, harness.client_order_id
    )
    assert reference_price == pytest.approx(101.1)
    assert stop_price == pytest.approx(95.0)  # 스톱은 논지 기하 소유 — 불변
    assert quantity == pytest.approx(risk_cash / (101.1 - 95.0))


def test_a_top_of_book_inside_the_band_keeps_the_e1_edge(tmp_path):
    """단조 fail-closed 배선판: 기본 픽스처 호가(ask 100.1)는 밴드 상단 안쪽이라
    E-1 좌표 101.0 이 그대로 예산이다 — 기존 전 테스트가 무변경으로 통과하는 이유다."""
    harness = _build(tmp_path)

    assert harness.pipeline.run_once(NOW).filled == 1

    reference_price, quantity, risk_cash, _stop = _approved_sizing_price(
        harness.path, harness.client_order_id
    )
    assert reference_price == pytest.approx(101.0)
    assert quantity == pytest.approx(risk_cash / 6.0)


def test_a_short_entry_lane_sizes_on_the_best_bid(tmp_path):
    """SHORT 대칭 배선: adverse 는 아래이므로 best bid 가 밴드 하단보다 낮으면 그것이 예산."""
    harness = _quoted(
        _build(
            tmp_path,
            intent=_short_intent(),
            edge=_edge(side=Side.SHORT),
            limits=RiskLimits(min_reward_to_risk=0.5),  # LONG 판과 같은 이유 — 배선 계약
        ),
        bid=98.7,
        ask=100.1,  # mid 99.4 — 밴드 [99,101] 안이지만 지불가는 98.7
    )

    report = harness.pipeline.run_once(NOW)

    assert report.band_drifted == 0
    reference_price, quantity, risk_cash, stop_price = _approved_sizing_price(
        harness.path, harness.client_order_id
    )
    assert reference_price == pytest.approx(98.7)
    assert stop_price == pytest.approx(105.0)
    assert quantity == pytest.approx(risk_cash / (105.0 - 98.7))


def test_the_fill_row_records_the_executing_top_of_book_for_drift_decomposition(tmp_path):
    """E-6 배선: 생산자(시뮬)만 만들고 멈추지 않는다 — 컬럼이 원장에 실제로 앉아야
    ``slippage_bps``(밴드 reference 대비 시장 변위)와 실행 슬리피지가 분리된다."""
    harness = _build(tmp_path)

    assert harness.pipeline.run_once(NOW).filled == 1

    with sqlite3.connect(harness.path) as connection:
        row = connection.execute(
            "SELECT price, benchmark_price, book_best_bid, book_best_ask "
            "FROM shadow_account_fills WHERE client_order_id = ? AND action = 'entry'",
            (harness.client_order_id,),
        ).fetchone()
    price, benchmark, best_bid, best_ask = row
    # 집행 북 = _deep_book() (99.9 / 100.1)
    assert best_bid == pytest.approx(99.9)
    assert best_ask == pytest.approx(100.1)
    # benchmark 는 여전히 밴드 reference(100.0) — 의미 불변.
    assert benchmark == pytest.approx(100.0)
    # 두 성분 분해가 가능해진다: 시장 변위(best_ask - benchmark) + 실행분(price - best_ask).
    assert best_ask - benchmark == pytest.approx(0.1)
    assert price - best_ask == pytest.approx(0.01001, abs=1e-6)  # 지연 1bp, 단일 레벨


@pytest.mark.parametrize("bad", (True, 0, -1, 2.5, "3"))
def test_band_drift_max_holds_rejects_booleans_and_non_positive_ints(tmp_path, bad) -> None:
    # ``True`` is an ``int`` subclass equal to 1 — a boolean dial would silently become "one hold then
    # retire" (nemotron REFUTE). Reject it like every other dial does, along with 0/negative/non-int.
    with pytest.raises(ValueError, match="band_drift_max_holds"):
        _build(tmp_path, band_drift_max_holds=bad)
