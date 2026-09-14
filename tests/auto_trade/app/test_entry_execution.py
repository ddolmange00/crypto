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
from auto_trade.execution_costs import PassiveFillStatistics
from auto_trade.execution.lifecycle import ExecutionStatus
from auto_trade.storage.effect_store import (
    EffectState,
    SqliteEffectStore,
    position_identity,
)
from auto_trade.storage.ownership import SqliteOwnershipStore
from auto_trade.storage.passive_measurement_store import (
    PassiveMeasurementCohort,
    SqlitePassiveMeasurementStore,
)
from auto_trade.storage.scenario_store import (
    INTENT_READY,
    SqliteScenarioStore,
    deserialize_candidate,
    serialize_intent,
)
from auto_trade.market_data.models import BookLevel, OrderBookSnapshot
from auto_trade.market_data.sources.binance_rest import BookTickerQuote
from auto_trade.risk.joint_allocation import AllocationBinding
from auto_trade.risk.models import (
    PositionRisk,
    ReservationState,
    RiskLimits,
    RiskReservation,
)
from auto_trade.setup.models import EntryExecutionPreference, PriceBand
from auto_trade.strategies.models import Side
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
#: ``_intent()`` 가 여는 포지션의 원장 정체 — 증거금 블렌드/되더하기의 범위(교정 3차 B).
#: 원장과 같은 함수로 만들고, 그 방언(``scenario:leg:symbol:side``)을 리터럴로 잠근다.
_ENTRY_POSITION_ID = position_identity("scenario-1", "leg1", "BTCUSDT", "long")
assert _ENTRY_POSITION_ID == "scenario-1:leg1:BTCUSDT:long"
#: S12: "원장이 이미 이만큼 측정했다"는 상태. 픽스처 호가(99.9/100.1)·요율에서 총비용 비교가
#: passive 를 고르는 지점이며, 어떤 값도 프로덕션 기본값이 아니다(프로덕션은 이 세 수를 원장
#: 에서만 얻는다). 표본 수는 유도된 하한(ceil(log2(1/α)) = 7)을 넘긴다.
_MEASURED_PASSIVE_STATISTICS = PassiveFillStatistics(
    fill_probability=0.8,
    adverse_selection_bps=2.0,
    wait_loss_bps=5.0,
    sample_count=12,
)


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

    def read_entry_declaration_denial(self, scenario_id, *, decision_as_of):
        return self.inner.read_entry_declaration_denial(scenario_id, decision_as_of=decision_as_of)

    def read_allocation_stamp(self, intent_id):
        return self.inner.read_allocation_stamp(intent_id)

    def mark_consumed(self, intent_id):
        self.consume_calls += 1
        if self.fail_first and self.consume_calls == 1:
            raise RuntimeError("simulated crash before consume commit")
        return self.inner.mark_consumed(intent_id)

    def resolve_intent(self, intent_id, *, event_kind, occurred_at, reason=None):
        self.consume_calls += 1
        if self.fail_first and self.consume_calls == 1:
            raise RuntimeError("simulated crash before consume commit")
        # ``reason`` (U3) is forwarded, not dropped: this double stands in for the real store on
        # the crash-resume path, and swallowing it here would hide a lane that forgot to plumb
        # the durable disposition.
        return self.inner.resolve_intent(
            intent_id, event_kind=event_kind, occurred_at=occurred_at, reason=reason
        )


class _FlakyFillStore(SqliteEffectStore):
    """Crash on the first entry FILLED record (claim has already committed)."""

    def __init__(self, path, **kwargs) -> None:
        super().__init__(path, **kwargs)
        self._entry_fill_calls = 0

    def record_execution(self, event, lease, **kwargs):
        if event.status is ExecutionStatus.FILLED and self._entry_fill_calls == 0:
            self._entry_fill_calls += 1
            raise RuntimeError("simulated crash before fill commit")
        return super().record_execution(event, lease, **kwargs)


class _FlakyClaimStore(SqliteEffectStore):
    """Crash on the first claim (prepare has already committed) -> DEFERRED state."""

    def __init__(self, path, **kwargs) -> None:
        super().__init__(path, **kwargs)
        self._claim_calls = 0

    def claim(self, order, context, lease):
        self._claim_calls += 1
        if self._claim_calls == 1:
            raise RuntimeError("simulated crash before claim commit")
        return super().claim(order, context, lease)


class _FlakyProtectionStore(SqliteEffectStore):
    """Crash on the first protective placement (entry fill has already committed)."""

    def __init__(self, path, **kwargs) -> None:
        super().__init__(path, **kwargs)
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

    def __init__(self, path, *, clear_after_trip: bool = False, **kwargs) -> None:
        super().__init__(path, **kwargs)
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

    def __init__(self, path, **kwargs) -> None:
        super().__init__(path, **kwargs)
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
            scenario_store = SqliteScenarioStore(
                self._path, knowledge_clock=lambda: event.observed_at
            )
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
        return _edge(scenario_id=scenario_id, strategy_id=cell_key.strategy_id,
                     regime=cell_key.regime, side=cell_key.side, style=cell_key.style)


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
        strategy_id="strategy-2",
    )
    return build_entry_intent(
        scenario,
        scenario.legs[0],
        _evidence(),
        decision_id="decision-2",
        cell_key=replace(_cell_key(), strategy_id=scenario.strategy_id),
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


#: A stamp that is PRESENT but never binds: the R it grants is orders above anything this
#: fixture's equity can size, so a test that is not about the ceiling gets the pre-S07 sizing
#: while still looking like a real gate-admitted row (which always carries its solve's identity —
#: S07 검수 R2: an intent with NO stamp is now deferred, not sized without a ceiling).
_NON_BINDING_ALLOCATION = AllocationBinding("alloc-seed", "dist-seed", allocated_r=1e9)


def _seed_ready_intent(path, intent, allocation=_NON_BINDING_ALLOCATION) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute(
            "INSERT INTO intents (intent_id, intent_json, state, created_at, "
            "allocation_version, distribution_digest, allocated_r) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                intent.intent_id,
                serialize_intent(intent),
                INTENT_READY,
                intent.created_at.isoformat(),
                None if allocation is None else allocation.allocation_version,
                None if allocation is None else allocation.distribution_digest,
                None if allocation is None else float(allocation.allocated_r),
            ),
        )


def _seed_scenario_handoff(
    store, candidate, intent, allocation=_NON_BINDING_ALLOCATION
) -> None:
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
            allocation=allocation if kind is EntryEventType.INTENT_EMITTED else None,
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
    # S07: the allocation THIS candidate was admitted under, written by the real
    # ``apply_leg_event`` handoff (never by SQL injection into the row). ``None`` seeds a row with
    # NO stamp — which the entry lane now defers (S07 검수 R2).
    allocation=_NON_BINDING_ALLOCATION,
    # S07: the CURRENT published allocation the fill-time re-check compares against. ``None``
    # mirrors production on the tick right after admission — the gate publishes the solve it just
    # made, so the live binding EQUALS the intent's own stamp and the re-check finds no drift.
    # A test that wants drift publishes a different one (see ``_reallocation_verdict``).
    allocation_binding_reader=None,
    # S12: 05 resolver 의 총비용 비교가 읽는 maker 항(원장 실측). 프로덕션은 effect store 의
    # 종결 passive 주문에서 이 값을 만들고(``passive_entry_execution_samples`` ->
    # ``passive_fill_statistics``), 표본이 유도된 하한 미만이면 ``None`` = 미측정 = taker 다.
    # 이 하니스의 store 는 매번 새로 만들어져 표본이 0 이므로, **경로 기계**(수명주기·부분체결·
    # fallback)를 검증하는 테스트는 "이미 측정된 상태"를 명시 주입한다 — 판정 자체의 계약은
    # ``tests/auto_trade/entry/test_execution_policy.py`` 가 잠근다.
    # ``None`` 을 넘기면 소스 미주입 = 미측정 = taker(=AGGRESSIVE_REQUIRED 기본 로스터와 동일).
    passive_statistics=_MEASURED_PASSIVE_STATISTICS,
    passive_measurement_store=None,
    knowledge_clock=None,
    # U3: the coherent-frame registry the premise re-check reads. ``None`` (every
    # pre-U3 caller) composes the lane WITHOUT a snapshot source, which the premise
    # gate reads as UNOBSERVED — byte-identical to the legacy behaviour.
    snapshot_source=None,
    # U3e: the structure premise axis's level-book recipe. ``None`` = the axis is inert.
    level_config=None,
):
    path = tmp_path / "entry-exec.sqlite3"
    intent = _intent() if intent is None else intent
    portfolio = portfolio if portfolio is not None else _portfolio()

    # All source receipts live on this fixture's virtual clock. Wall-clock
    # scenario INSERTs cannot be visible to an evaluation in historical NOW.
    fixture_clock = knowledge_clock if knowledge_clock is not None else (lambda: NOW)
    effect_options = {"knowledge_clock": fixture_clock, **(effect_store_kwargs or {})}
    effect_store = effect_store_cls(path, **effect_options)
    real_scenario_store = SqliteScenarioStore(path, knowledge_clock=fixture_clock)
    ownership_store = SqliteOwnershipStore(path)
    if seed_intent and not seed_via_scenario:
        _seed_ready_intent(path, intent, allocation)
    elif seed_intent:
        candidate = _scenario()
        # The source leg must carry the passive/aggressive preference that produced this
        # intent; the durable handoff now verifies the candidate/intent birth pair.
        candidate = replace(candidate, legs=tuple(
            replace(leg, execution_preference=intent.execution_preference)
            if leg.leg_id == intent.leg_id else leg for leg in candidate.legs
        ))
        _seed_scenario_handoff(real_scenario_store, candidate, intent, allocation)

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
        allocation_binding_reader=(
            allocation_binding_reader
            if allocation_binding_reader is not None
            else (None if allocation is None else (lambda: allocation))
        ),
        taker_fee_rate=_TAKER_FEE_RATE,
        latency_adverse_move_bps=_LATENCY_ADVERSE_MOVE_BPS,
        passive_measurement_store=passive_measurement_store,
        knowledge_clock=fixture_clock,
        snapshot_source=snapshot_source,
        level_config=level_config,
        passive_statistics_source=(
            None
            if passive_statistics is None
            else (lambda symbol, as_of: passive_statistics)
        ),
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


def _premised_intent(**changes):
    """The fixture intent carrying the premise bundle the watcher would have stamped."""
    from auto_trade.entry.premise import build_premise_set
    from auto_trade.market_data.models import MarketConditionSet, MarketRegime

    scenario = _scenario()
    intent = _intent()
    leg = next(item for item in scenario.legs if item.leg_id == intent.leg_id)
    premise = build_premise_set(
        scenario,
        leg,
        MarketConditionSet(MarketRegime.TREND, frozenset(), ("fixture",), NOW, 1),
        confirmed_beyond_band=intent.trigger_evidence.confirmed_beyond_band,
        validation_contract_digest=None,
        validated_through=intent.created_at,
    )
    return replace(intent, premise=replace(premise, **changes) if changes else premise)


def test_a_live_premise_lets_the_entry_fill_exactly_as_before(tmp_path) -> None:
    """U3 회귀 기준선: 전제가 그대로면 진입 경로는 종전과 동일하다."""
    harness = _build(tmp_path, seed_via_scenario=True, intent=_premised_intent())

    report = harness.pipeline.run_once(NOW)

    assert (report.ready, report.filled, report.risk_denied) == (1, 1, 0)
    assert report.intent_errors == ()


def test_a_premise_reason_is_never_classified_as_structural_invalidation() -> None:
    """A7 S1: pending 레인이 ``"invalidat" in reason`` 으로 분류하던 자리.

    ``premise_invalidated:...`` 가 그 부분문자열에 걸려 **구조적 닫힌봉 INVALIDATED** 로
    기록됐다 — fresh 레인은 같은 원인을 RISK_DENIED 로 적는데도. 접두사 기반 명시 매핑으로
    바꾼 뒤에도 기존 두 사유의 매핑은 그대로여야 한다.
    """
    from auto_trade.app.manage_execution import ManageAction  # noqa: F401  (import sanity)
    from auto_trade.app.entry_execution import refusal_event_kind

    assert refusal_event_kind(
        "premise_invalidated:persistent:regime:trend->range"
    ) is EntryEventType.RISK_DENIED
    assert refusal_event_kind("premise_invalidated:trigger:validation_contract_changed") is (
        EntryEventType.RISK_DENIED
    )
    # The legacy causes keep their existing classification.
    assert refusal_event_kind("intent_invalidated") is EntryEventType.INVALIDATED
    assert refusal_event_kind("intent_expired") is EntryEventType.EXPIRED
    assert refusal_event_kind("entry_boundary_breached_unconfirmed") is (
        EntryEventType.RISK_DENIED
    )
    assert refusal_event_kind(None) is EntryEventType.RISK_DENIED


def test_the_reason_classifier_is_a_table_not_a_substring_hunt() -> None:
    """A7c: 분류는 **선언된 wrapper + 명시 표**로 하고, 부분문자열은 미등록 사유의 폴백뿐이다.

    두 방향을 함께 잠근다. ①선언되지 않은 wrapper 는 premise 판정으로 해석되지 않는다(U3c 는
    ``:premise_invalidated:`` 를 문자열로 찾았기 때문에 아무 접두사나 통과시켰다). ②"invalidat"
    을 포함하지만 이 레인이 만들지 않은 사유는 **종전 분류를 그대로 유지**한다 — 표를 도입하면서
    기존 거동을 조용히 바꾸지 않았다는 증거다.
    """
    from auto_trade.app.entry_execution import refusal_event_kind
    from auto_trade.entry.premise import premise_refusal_within, unwrap_reason

    # 선언된 wrapper 만 해석된다.
    assert premise_refusal_within(
        "passive_canceled:premise_invalidated:persistent:regime:trend->range"
    ) == "premise_invalidated:persistent:regime:trend->range"
    assert premise_refusal_within("canceled:premise_invalidated:birth:x") == (
        "premise_invalidated:birth:x"
    )
    assert premise_refusal_within("someone_elses_wrapper:premise_invalidated:x") is None
    assert unwrap_reason("passive_expired") == "expired"

    # 이 레인의 사유는 표로 분류된다.
    assert refusal_event_kind("intent_invalidated") is EntryEventType.INVALIDATED
    assert refusal_event_kind("intent_expired") is EntryEventType.EXPIRED
    assert refusal_event_kind("passive_expired") is EntryEventType.EXPIRED
    assert refusal_event_kind("kill_entries") is EntryEventType.RISK_DENIED
    assert refusal_event_kind("premise_invalidated:clock:validated_through_in_future") is (
        EntryEventType.RISK_DENIED
    )
    assert refusal_event_kind(
        "passive_canceled:premise_invalidated:persistent:regime:trend->range"
    ) is EntryEventType.RISK_DENIED

    # 표를 비우면 여기서 깨진다(astra A7d S2): 이 세 사유는 substring 폴백과 **결론이 다르다**.
    # ``reservation_expired`` 는 "expir" 을 포함하지만 구조적 만료가 아니라 권한 거절이고,
    # exposure recheck 의 예외 텍스트는 임의 문자열이라 폴백에 닿으면 무엇이든 될 수 있다.
    assert refusal_event_kind("reservation_expired") is EntryEventType.RISK_DENIED
    assert refusal_event_kind("reservation_expiry_missing") is EntryEventType.RISK_DENIED
    assert refusal_event_kind("exposure recheck: order expired") is EntryEventType.RISK_DENIED
    assert refusal_event_kind("campaign_cost_from_future") is EntryEventType.RISK_DENIED
    assert refusal_event_kind("passive_wait_loss_exceeded_budget") is EntryEventType.RISK_DENIED

    # 미등록 사유는 종전 규칙을 유지한다.
    assert refusal_event_kind("some_other_invalidation_cause") is EntryEventType.INVALIDATED
    assert refusal_event_kind("a_future_expiry_thing") is EntryEventType.EXPIRED


def test_a_premise_proven_in_the_future_denies_the_entry_end_to_end(tmp_path) -> None:
    """A7b S1: 미래 ``validated_through`` 위에서 전체 파이프라인이 체결되면 안 된다.

    검수자 재현: ``validated_through = t + 1 day`` + 이미 관측 가능한 TREND->RANGE 반전으로
    ``filled=1, risk_denied=0`` 이 나왔다. ``premise_refusal`` 의 ``None`` 은 소비자에게
    중립이 아니라 진행 허가였기 때문이다. 여기서는 시장 축을 아예 관측하지 않는 하니스로
    돌린다 — 시계 결함 하나만으로 거절되는지가 요점이다.
    """
    harness = _build(
        tmp_path,
        seed_via_scenario=True,
        intent=_premised_intent(validated_through=NOW + timedelta(days=1)),
    )

    report = harness.pipeline.run_once(NOW)

    assert (report.ready, report.filled, report.risk_denied) == (1, 0, 1)
    assert report.intent_errors == ()
    assert harness.effect_store.outbox_state(harness.client_order_id) is None
    leg = harness.scenario_store.read_leg(
        harness.intent.scenario_id, harness.intent.leg_id
    )
    assert leg.runtime.state is LegState.RISK_DENIED
    assert [
        row[1] for row in harness.scenario_store.read_leg_disposition_reasons(
            harness.intent.scenario_id, harness.intent.leg_id
        )
    ] == ["premise_invalidated:clock:validated_through_in_future"]


def test_a_breached_premise_cancels_the_entry_with_a_durable_axis_reason(tmp_path) -> None:
    """U3 배선 실증: 실제 파이프라인이 전제 불일치를 잡고, 사유가 durable 하게 남는가.

    Counter-example: the stored candidate no longer declares the birth premise this intent was
    built on. Before U3 the entry lane had no comparison at all — it re-read the leg terminal
    and the invalidation boundary only — so this intent filled.
    """
    harness = _build(
        tmp_path,
        seed_via_scenario=True,
        intent=_premised_intent(birth_digest="a-birth-declaration-that-no-longer-exists"),
    )

    report = harness.pipeline.run_once(NOW)

    assert (report.ready, report.filled, report.risk_denied) == (1, 0, 1)
    assert report.intent_errors == ()
    # Zero exposure: no fill, no protective order, no live reservation left behind.
    assert harness.effect_store.outbox_state(harness.client_order_id) is None
    assert harness.scenario_store.read_ready_intents() == ()
    leg = harness.scenario_store.read_leg(
        harness.intent.scenario_id, harness.intent.leg_id
    )
    assert leg.runtime.state is LegState.RISK_DENIED
    # The AXIS is durable, not just the fact of a denial.
    reasons = harness.scenario_store.read_leg_disposition_reasons(
        harness.intent.scenario_id, harness.intent.leg_id
    )
    assert [row[1] for row in reasons] == [
        "premise_invalidated:birth:birth_declaration_changed"
    ]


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


def test_execution_fill_that_cannot_pay_its_round_trip_is_abandoned(tmp_path) -> None:
    """06 may pass, but the later execution book/latency must be rechecked before commit.

    S03 재표현: 체결 시점 경제 재검의 임계가 수수료 하한 배수(0.303%)에서 **손익분기**로 바뀌었다.
    06 의 판정 앵커(밴드 상단 101 + 터치 위 추가 체결비용 ~0.75 = 101.75)에서 목표 102.50 은
    순보상 +0.63 으로 승인되지만, 실제 체결가(103.1 + 지연)에서는 순보상 -0.73 이라 커밋 전에
    포기된다.

    **closed-reclaim 확정 intent** 를 쓰는 이유(검수 반영 후 필수): 판정 앵커가 밴드 상단 위
    체결비용까지 이미 문 뒤로는, 밴드 **안** 체결은 정의상 그 앵커보다 유리하다 — 그러니 이
    게이트가 발화할 수 있는 좌표는 "허용 영역이 밴드 밖으로 열려 있는" reclaim 확정뿐이다.
    그 자리가 정확히 이 재검이 존재하는 이유이기도 하다(밴드 밖 체결 = 승인 시점에 없던 정보).
    """
    base = _reclaim_confirmed(_intent())
    near = replace(
        base.payoff.targets[0],
        band=replace(base.payoff.targets[0].band, low=102.50, high=103.00, reference=102.50),
    )
    intent = replace(base, payoff=replace(base.payoff, targets=(near,)))
    intent = replace(intent, payload_digest=expected_entry_intent_payload_digest(intent))
    harness = _build(
        tmp_path,
        intent=intent,
        depth_books=[_deep_book(), _drift_book(103.1, NOW + timedelta(seconds=5))],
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
    assert reason == "entry_geometry_invalid_at_fill"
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


def test_a_fill_past_the_old_drift_ceiling_now_fills_and_records_its_drift(tmp_path) -> None:
    """S03 재표현 — 고정 1.8 배 drift 상한(``max_fill_risk_drift``)은 기준값으로 강등됐다(§15.2).

    좌표는 그대로다: 1.0 unit at ask 100.9 다음 102.6 까지의 air pocket → 15 unit 테이커 walk 평균
    102.4969 → ``|102.4969 - 95| / 6.0 = 1.2495``. 옛 레인은 이 배수만 보고 포기했지만, 그 좌표에서
    목표(픽스처 109~111 밴드)는 여전히 왕복 비용을 충분히 갚는다 — 예산의 1.25 배로 체결됐다는
    사실 하나로 좋은 거래를 버리지 않는다는 것이 강등의 내용이다. 실현 배수는 원장에 관측치로
    남아 재보정 근거가 된다.
    """
    harness = _build(
        tmp_path,
        limits=RiskLimits(max_fill_risk_drift=1.15),  # 옛 캡을 명시해도 판정에 닿지 않는다
        depth_books=[
            _deep_book(),
            _walk_book(100.9, 1.0, 102.6, NOW + timedelta(seconds=3)),
        ],
    )

    report = harness.pipeline.run_once(NOW)

    assert report.filled == 1
    assert report.consumed == 1
    drift = _recorded_fill_drift(harness.path, harness.client_order_id)
    assert drift == pytest.approx(1.2494859, abs=1e-6)
    assert drift > harness.pipeline._limits.max_fill_risk_drift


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


def test_the_drift_dial_no_longer_moves_the_fill_verdict(tmp_path) -> None:
    """강등의 정의 — 다이얼을 실현 배수 아래로 내려도 체결 판정은 같다.

    옛 계약은 ``drift > cap`` 경계(포함/배제)를 잠갔다. 그 경계 자체가 사라졌으므로 여기서
    잠그는 것은 "이 다이얼은 더 이상 판정 입력이 아니다"이다 — 실현 배수보다 낮은 캡을 줘도
    체결되고, 배수는 그대로 기록된다.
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

    below_cap, below_report = _run("below-cap", math.nextafter(exact, 1.0))
    assert below_report.filled == 1
    assert _recorded_fill_drift(below_cap.path, below_cap.client_order_id) == pytest.approx(
        exact
    )


def test_a_short_fill_past_the_old_ceiling_is_measured_on_the_same_scale(tmp_path) -> None:
    """SHORT 대칭 — 강등도 방향 대칭이다(스톱 105 위, 예산 6.0, 불리한 쪽은 아래).

    1.0 unit at bid 99.1 다음 97.4 까지의 air pocket → 15 unit walk 평균 97.5036 →
    ``|97.5036 - 105| / 6.0 = 1.2494``. 89~91 목표가 그 좌표에서도 왕복 비용을 갚으므로 체결되고,
    배수는 LONG 과 **하나의 척도**로 기록된다.
    """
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

    assert report.filled == 1
    drift = _recorded_fill_drift(harness.path, harness.client_order_id)
    assert drift == pytest.approx(1.2494, abs=1e-3)
    assert harness.effect_store.read_shadow_account().open_positions != ()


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
    base = _reclaim_confirmed(_intent())
    # 06 통과 / 체결가 재검사 탈락 구간 (위 테스트와 같은 기하 — 손익분기).
    near = replace(
        base.payoff.targets[0],
        band=replace(base.payoff.targets[0].band, low=102.50, high=103.00, reference=102.50),
    )
    intent = replace(base, payoff=replace(base.payoff, targets=(near,)))
    intent = replace(intent, payload_digest=expected_entry_intent_payload_digest(intent))
    harness = _build(
        tmp_path,
        intent=intent,
        scenario_store=flaky,
        depth_books=[_deep_book(), _drift_book(103.1)],
        # S03: RR 하한은 기준값으로 강등돼 판정에 참여하지 않는다 — 이 픽스처는 체결 시점 경제
        # 재검(손익분기)의 crash-resume 계약만 잠근다.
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

    effect_store = SqliteEffectStore(path, knowledge_clock=lambda: NOW)
    scenario_store = SqliteScenarioStore(path, knowledge_clock=lambda: NOW)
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
        knowledge_clock=lambda: NOW,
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


def _entry_declaration_candidate(harness):
    with sqlite3.connect(harness.path) as connection:
        encoded = connection.execute(
            "SELECT candidate_json FROM scenarios WHERE scenario_id = ?",
            (harness.intent.scenario_id,),
        ).fetchone()[0]
    return deserialize_candidate(encoded)


def _propose_entry_declaration_change(harness, *, informational=False):
    """Use the actual scan persistence boundary, never inject an authority row."""
    original = _entry_declaration_candidate(harness)
    revised = replace(
        original,
        scenario_id=original.scenario_id + "-declaration-change",
        frame_id="new-declaration-frame",
        created_at=NOW,
        blueprint_version=(
            original.blueprint_version if informational else original.blueprint_version + 1
        ),
    )
    writer = SqliteScenarioStore(harness.path, knowledge_clock=lambda: NOW)
    try:
        assert writer.write_candidate(revised) == "skipped_progress"
    finally:
        writer.close()
    return original


@pytest.mark.parametrize("seam", ["before_tick", "prepare", "claim", "record_execution"])
def test_entry_declaration_withdrawal_fences_each_new_exposure_boundary(tmp_path, seam):
    harness = _build(tmp_path, seed_via_scenario=True)
    with sqlite3.connect(harness.path) as connection:
        original_candidate = connection.execute(
            "SELECT candidate_json FROM scenarios WHERE scenario_id = ?",
            (harness.intent.scenario_id,),
        ).fetchone()[0]
        original_intent = connection.execute(
            "SELECT intent_json FROM intents WHERE intent_id = ?", (harness.intent.intent_id,)
        ).fetchone()[0]
    reached = []
    if seam == "before_tick":
        _propose_entry_declaration_change(harness)
        reached.append(seam)
    else:
        operation = getattr(harness.effect_store, seam)

        def withdraw_then_call(*args, **kwargs):
            if not reached:
                _propose_entry_declaration_change(harness)
                reached.append(seam)
            return operation(*args, **kwargs)

        setattr(harness.effect_store, seam, withdraw_then_call)

    report = harness.pipeline.run_once(NOW)

    assert reached == [seam]
    assert report.filled == report.partially_filled == 0
    assert report.intent_errors == ()
    assert report.consumed == 1
    assert not harness.effect_store.has_open_shadow_position(harness.client_order_id)
    with sqlite3.connect(harness.path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM execution_events").fetchone()[0] == 0
        assert connection.execute(
            "SELECT candidate_json FROM scenarios WHERE scenario_id = ?",
            (harness.intent.scenario_id,),
        ).fetchone()[0] == original_candidate
        assert connection.execute(
            "SELECT intent_json FROM intents WHERE intent_id = ?", (harness.intent.intent_id,)
        ).fetchone()[0] == original_intent
        assert connection.execute(
            "SELECT COUNT(*) FROM risk_reservations WHERE state != ?",
            (ReservationState.RELEASED.value,),
        ).fetchone()[0] == 0
        if seam in {"claim", "record_execution"}:
            assert connection.execute(
                "SELECT state, reason FROM effect_outbox WHERE client_order_id = ?",
                (harness.client_order_id,),
            ).fetchone() == (EffectState.DENIED.value, "intent_semantic_stale")
        else:
            assert connection.execute("SELECT COUNT(*) FROM effect_outbox").fetchone()[0] == 0
    replay = harness.pipeline.run_once(NOW + timedelta(seconds=1))
    assert replay.ready == replay.filled == 0 and replay.intent_errors == ()


def test_entry_declaration_withdrawal_survives_claimed_restart(tmp_path):
    crashed = _build(tmp_path, effect_store_cls=_FlakyFillStore, seed_via_scenario=True)
    first = crashed.pipeline.run_once(NOW)
    assert len(first.intent_errors) == 1
    assert crashed.effect_store.outbox_state(crashed.client_order_id) is EffectState.CLAIMED
    original = _propose_entry_declaration_change(crashed)
    encoded = serialize_intent(crashed.intent)

    reborn = _build(tmp_path, seed_intent=False)
    report = reborn.pipeline.run_once(NOW + timedelta(seconds=1))

    assert report.filled == report.partially_filled == 0 and report.intent_errors == ()
    assert report.consumed == 1
    assert _entry_declaration_candidate(reborn) == original
    assert serialize_intent(reborn.intent) == encoded
    assert reborn.effect_store.outbox_state(reborn.client_order_id) is EffectState.DENIED
    with sqlite3.connect(reborn.path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM execution_events").fetchone()[0] == 0
        assert connection.execute("SELECT state FROM risk_reservations").fetchall() == [
            (ReservationState.RELEASED.value,)
        ]


def test_informational_declaration_refresh_keeps_original_entry_permission(tmp_path):
    harness = _build(tmp_path, seed_via_scenario=True)
    original = _propose_entry_declaration_change(harness, informational=True)
    report = harness.pipeline.run_once(NOW)
    assert report.filled == 1 and report.intent_errors == ()
    assert _entry_declaration_candidate(harness) == original
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.protected_quantity == pytest.approx(projection.cumulative_filled_quantity)
    assert projection.protected_quantity > 0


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
    """영역은 무제한이 아니다 — 천장은 ``reclaim_region_span_mult`` x **단일 R** 이다.

    S03 검수 반영: 그 R 은 세 판정 지점이 공유하는 |밴드 손실측 끝 − 무장 스톱| = |101 − 95| = 6
    이라 천장은 95 + 1.8*6 = **105.8** 이다(구 코드는 여기서만 |reference − 무효화| = 5 로 재
    104 였고, 체결 fence 는 승인 좌표로 재고 있었다 — 같은 트리거의 영역이 지점마다 달랐다).
    천장 밖이면 종전과 같은 BAND_DRIFTED 보류·재시도.
    """
    harness = _quoted(
        _build(tmp_path, intent=_reclaim_confirmed(_intent())),
        bid=105.9,
        ask=106.1,  # mid 106.0 > 105.8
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
        bid=93.9,
        ask=94.1,  # mid 94.0 < 105 - 1.8*|99 - 105| = 94.2 (단일 R = 밴드 손실측 끝 기준)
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


# ── S03 검수 반영(항목 9, Codex REFUTE ③): 체결 시 배분 적합성 재평가 ─────────────────────
#
# "목표가 비용을 갚는다"는 사실은 최종 수량의 증거금·청산 적합성을 증명하지 않는다. 06 이 승인한
# **수량**이 그대로여도 불리하게 체결되면 명목가·증거금·스톱 폭이 전부 커진다 — 수량 불증가는
# 금액 위험 불증가가 아니다. 그래서 실현 좌표에서 06 과 **같은 솔버**를 다시 푼다.


def test_a_realized_fill_that_breaks_the_liquidation_buffer_is_abandoned(tmp_path) -> None:
    """승인 레버리지가 실현 좌표에서 더 이상 버퍼를 지탱하지 못하면 체결을 포기한다.

    사라진 고정 1.8 배 drift 상한의 자리를 **실제 자원 제약**이 대신한다: 스톱까지의 거리가
    커지면 ``equity_at_stop`` 이 유지증거금+버퍼 아래로 내려가고, 그때 그 레버리지는 이 포지션을
    존재시킬 수 없다.
    """
    harness = _build(tmp_path)
    pipeline = harness.pipeline
    # 승인 레버리지 10 배 = 증거금 10%. 스톱이 진입가에서 20% 떨어져 있으면 스톱에 닿기 전에
    # 증거금이 먼저 소진되므로 어떤 유지증거금 요구에도 버퍼가 남지 않는다.
    reason = pipeline._fill_allocation_reason(
        _intent(),
        average_price=100.0,
        filled_quantity=1.0,
        approved_stop=80.0,
        approved_leverage=10.0,
        budgeted_risk_per_unit=6.0,
        drift=3.33,
        now=NOW,
    )
    assert reason == "entry_fill_allocation_unfit"


def test_a_realized_fill_inside_its_resources_is_not_abandoned(tmp_path) -> None:
    """같은 축의 반대편: 자원이 남으면 예산의 몇 배로 체결됐든 이 축은 통과시킨다.

    (경제 조건은 앞선 ``entry_geometry_invalid_at_fill`` 축이 따로 본다 — 두 축은 다른 질문이다.)
    """
    harness = _build(tmp_path)
    reason = harness.pipeline._fill_allocation_reason(
        _intent(),
        average_price=100.0,
        filled_quantity=1.0,
        approved_stop=99.0,
        approved_leverage=2.0,
        budgeted_risk_per_unit=6.0,
        drift=0.17,
        now=NOW,
    )
    assert reason is None


def test_the_allocation_recheck_blends_the_same_position_identity(tmp_path) -> None:
    """합산 포지션: isolated 포지션은 레버리지가 하나이고 청산가는 **블렌드 진입가**에서 다시
    계산된다 — 레그 하나만 보면 그 상호작용이 사라진다(Codex ③).

    합산 범위는 원장의 포지션 정체(``scenario:leg:symbol:side``)다(교정 3차 B). 같은 정체의
    포지션이 훨씬 나쁜 평단으로 열려 있으면(부분체결 뒤 잔여 taker) 이 레그 단독으로는 통과하던
    좌표가 블렌드 좌표에서는 버퍼를 깨뜨린다.
    """
    parent = PositionRisk(
        position_id=_ENTRY_POSITION_ID,
        symbol="BTCUSDT",
        side=Side.LONG,
        quantity=9.0,
        entry_price=120.0,
        mark_price=100.0,
        stop_price=99.0,
        leverage=10,
        correlation_cluster="btc-beta",
    )
    solo = _build(tmp_path)
    assert solo.pipeline._fill_allocation_reason(
        _intent(),
        average_price=100.0,
        filled_quantity=1.0,
        approved_stop=99.0,
        approved_leverage=10.0,
        budgeted_risk_per_unit=6.0,
        drift=0.17,
        now=NOW,
    ) is None

    blended_dir = tmp_path / "blended"
    blended_dir.mkdir()
    blended = _build(blended_dir, portfolio=_portfolio(positions=(parent,)))
    assert blended.pipeline._fill_allocation_reason(
        _intent(),
        average_price=100.0,
        filled_quantity=1.0,
        approved_stop=99.0,
        approved_leverage=10.0,
        budgeted_risk_per_unit=6.0,
        drift=0.17,
        now=NOW,
    ) == "entry_fill_allocation_unfit"

    # 반대편(교정 3차 B): **정체가 다른** 레그는 같은 심볼·방향이어도 이 체결의 좌표에 섞이지
    # 않는다 — 남의 평단으로 내 청산가를 계산하면 실제로 존재하는 체결이 죽는다.
    sibling_dir = tmp_path / "sibling"
    sibling_dir.mkdir()
    sibling = _build(
        sibling_dir,
        portfolio=_portfolio(
            positions=(
                dataclasses.replace(parent, position_id="scenario-1:leg9:BTCUSDT:long"),
            )
        ),
    )
    assert sibling.pipeline._fill_allocation_reason(
        _intent(),
        average_price=100.0,
        filled_quantity=1.0,
        approved_stop=99.0,
        approved_leverage=10.0,
        budgeted_risk_per_unit=6.0,
        drift=0.17,
        now=NOW,
    ) is None


# ── S03 교정 2차(항목 4): 체결 시 자본 검사와 판독 실패 fail-closed ────────────────────────
#
# 첫 판은 필요 증거금을 그대로 "가용 증거금"으로 넘겨 항진명제를 검사했고(Codex probe: 가용 100 ·
# 필요 100.5 통과), bracket 판독 실패는 None 으로 통과시켜 판독 실패가 자원 게이트의 우회로가 됐다.


def test_a_fill_that_needs_more_margin_than_is_available_is_abandoned(tmp_path) -> None:
    """Codex 반례: 가용 증거금 100 · 필요 증거금 100.5 -> 이 체결은 존재할 수 없다.

    청산 버퍼 솔버는 명목가만 잘라내므로(캡이 작아지면 버퍼는 오히려 쉬워진다) 이 부족을 잡지
    못한다 — 자본 부등식이 따로 있어야 한다.
    """
    thin = dataclasses.replace(_portfolio(), available_balance=100.0)
    harness = _build(tmp_path, portfolio=thin)

    # 명목 100.5 를 레버리지 1 로 들면 증거금 100.5 가 필요한데 가용은 100.0 이다.
    assert harness.pipeline._fill_allocation_reason(
        _intent(),
        average_price=100.0,
        filled_quantity=1.005,
        approved_stop=99.0,
        approved_leverage=1.0,
        budgeted_risk_per_unit=1.0,
        drift=1.0,
        now=NOW,
    ) == "entry_fill_allocation_unfit"

    # 0.5 만 더 있으면 같은 체결이 통과한다 — 판정이 자본에 실제로 반응한다는 대조군.
    enough_dir = tmp_path / "enough"
    enough_dir.mkdir()
    enough = _build(
        enough_dir,
        portfolio=dataclasses.replace(_portfolio(), available_balance=101.0),
    )
    assert enough.pipeline._fill_allocation_reason(
        _intent(),
        average_price=100.0,
        filled_quantity=1.005,
        approved_stop=99.0,
        approved_leverage=1.0,
        budgeted_risk_per_unit=1.0,
        drift=1.0,
        now=NOW,
    ) is None


def test_another_intents_active_reservation_is_subtracted_from_available_margin(
    tmp_path,
) -> None:
    """타 예약은 아직 체결되지 않은 약속이므로 가용에서 빠진다(자기 예약은 체결분으로 치환).

    ``available_balance`` 는 열린 포지션 증거금만 차감하므로, 예약을 세지 않으면 두 레그가 같은
    돈을 각각 다 쓸 수 있다고 판정한다.
    """
    from auto_trade.risk.models import ReservationState, RiskReservation

    foreign = RiskReservation(
        reservation_id="res-other",
        group_id="group-other",
        intent_id="intent-other",
        intent_payload_digest="digest-other",
        portfolio_version=3,
        version=1,
        symbol="BTCUSDT",
        side=Side.LONG,
        correlation_cluster="btc-beta",
        risk_cash=1.0,
        notional=50.0,
        initial_margin=50.0,
        state=ReservationState.RESERVED,
        created_at=NOW - timedelta(seconds=5),
        expires_at=NOW + timedelta(minutes=5),
        allocation_frac=1.0,
    )
    portfolio = dataclasses.replace(
        _portfolio(reservations=(foreign,)), available_balance=100.0
    )
    harness = _build(tmp_path, portfolio=portfolio)

    # 명목 80 / 레버리지 1 = 증거금 80. 예약 50 을 빼면 가용은 50 뿐이다.
    assert harness.pipeline._fill_allocation_reason(
        _intent(),
        average_price=100.0,
        filled_quantity=0.8,
        approved_stop=99.0,
        approved_leverage=1.0,
        budgeted_risk_per_unit=1.0,
        drift=1.0,
        now=NOW,
    ) == "entry_fill_allocation_unfit"


def test_unreadable_allocation_inputs_abandon_instead_of_passing(tmp_path) -> None:
    """판독 실패는 통과가 아니라 포기다 — 같은 체결이 정상 bracket 에서 거부되는데 예외에서
    통과하면 판독 실패가 자원 게이트의 우회로가 된다(Codex REFUTE R2 항목 4)."""

    class _Exploding:
        def current(self, *args, **kwargs):
            raise RuntimeError("venue bracket read failed")

    harness = _build(tmp_path)
    harness.pipeline._bracket_port = _Exploding()
    assert harness.pipeline._fill_allocation_reason(
        _intent(),
        average_price=100.0,
        filled_quantity=1.0,
        approved_stop=99.0,
        approved_leverage=2.0,
        budgeted_risk_per_unit=6.0,
        drift=0.17,
        now=NOW,
    ) == "entry_fill_allocation_unreadable"


# ── S03 교정 3차(Codex R3 A·B): 예약 잔량 수명주기 · 증거금 귀속 범위 ────────────────────
#
# A. 자기 예약을 "체결 **금액**"으로 깎던 첫 판은 원장 수명주기와 어긋났다 — 전량 체결과 X6 단발은
#    예약을 CONSUMED 로 **종결**하므로 남는 잔량이 없는데, 금액 산술은 잔량을 남겨 통과해야 할
#    체결을 거부했다.
# B. 되더하는 증거금의 범위가 필요 증거금의 범위와 달랐다 — 원장 정체는 ``scenario:leg:symbol:side``
#    이고, 심볼·방향만 같은 별도 LEG 는 다른 증거금 주머니다.


def _own_reservation(*, initial_margin: float, notional: float):
    """이 intent 자신의 활성 예약 한 건(승인 10@100 · L10 = 증거금 100)."""
    return RiskReservation(
        reservation_id="res-own",
        group_id=_intent().reservation_group_id,
        intent_id=_intent().intent_id,
        intent_payload_digest=_intent().payload_digest,
        portfolio_version=3,
        version=1,
        symbol="BTCUSDT",
        side=Side.LONG,
        correlation_cluster="btc-beta",
        risk_cash=10.0,
        notional=notional,
        initial_margin=initial_margin,
        state=ReservationState.RESERVED,
        created_at=NOW - timedelta(seconds=5),
        expires_at=NOW + timedelta(minutes=5),
        allocation_frac=1.0,
    )


def test_a_full_fill_does_not_keep_holding_its_own_reservation(tmp_path) -> None:
    """Codex 반례 A-1: 승인 10@100 · L10(예약 증거금 100) → 전량 10@99 · 가용 99.5.

    필요 증거금은 990/10 = 99 이고 가용은 99.5 다. 전량 체결은 예약을 종결시키므로(원장
    ``CONSUMED``) 남길 잔량이 없다 — 체결 금액(990/10 = 99)을 예약 100 에서 빼 잔량 1 을 남기던
    첫 판은 가용을 98.5 로 만들어 이 체결을 거부했다.
    """
    portfolio = dataclasses.replace(
        _portfolio(reservations=(_own_reservation(initial_margin=100.0, notional=1000.0),)),
        available_balance=99.5,
    )
    harness = _build(tmp_path, portfolio=portfolio)

    assert harness.pipeline._fill_allocation_reason(
        _intent(),
        average_price=99.0,
        filled_quantity=10.0,
        approved_stop=98.0,
        approved_leverage=10.0,
        budgeted_risk_per_unit=1.0,
        drift=1.0,
        now=NOW,
    ) is None

    # 대조군: 가용이 필요 증거금 아래로 내려가면 같은 체결이 거부된다(자본에 실제로 반응).
    thin_dir = tmp_path / "thin"
    thin_dir.mkdir()
    thin = _build(
        thin_dir,
        portfolio=dataclasses.replace(portfolio, available_balance=98.5),
    )
    assert thin.pipeline._fill_allocation_reason(
        _intent(),
        average_price=99.0,
        filled_quantity=10.0,
        approved_stop=98.0,
        approved_leverage=10.0,
        budgeted_risk_per_unit=1.0,
        drift=1.0,
        now=NOW,
    ) == "entry_fill_allocation_unfit"


def test_a_single_shot_partial_fill_releases_its_whole_reservation(tmp_path) -> None:
    """Codex 반례 A-2: 같은 승인의 X6 단발 5@100 · 가용 60 → 필요 50 ≤ 60.

    X6 은 잔여를 반복하지 않으므로(``_fill_entry``) 원장은 working passive row 가 없는 partial 을
    ``CONSUMED`` 로 종결한다 — 잔여 주문은 존재하지 않는다. 잔량 50 을 남기던 첫 판은 가용을 10 으로
    만들어 거부했다.
    """
    portfolio = dataclasses.replace(
        _portfolio(reservations=(_own_reservation(initial_margin=100.0, notional=1000.0),)),
        available_balance=60.0,
    )
    harness = _build(tmp_path, portfolio=portfolio)

    assert harness.pipeline._fill_allocation_reason(
        _intent(),
        average_price=100.0,
        filled_quantity=5.0,
        approved_stop=99.0,
        approved_leverage=10.0,
        budgeted_risk_per_unit=1.0,
        drift=1.0,
        now=NOW,
    ) is None


def test_a_separate_open_leg_is_not_re_levered_into_this_fills_margin(tmp_path) -> None:
    """Codex 반례 B-1: 기존 LEG1 ``1@100·L1`` + 신규 LEG2 ``1@100·L10`` · W105 · 가용 5.

    두 레그는 원장에서 **다른 포지션**(``scenario:leg:symbol:side``)이고 각자 자기 증거금을 문다 —
    실제 필요는 100(기존, 그대로) + 10(신규) = 110 > 105 다. 기존분을 새 레버리지로 다시 계산하고
    그 증거금을 가용에 되더하던 첫 판은 필요 20 · 가용 105 로 통과시켰다.
    """
    other_leg = PositionRisk(
        position_id="scenario-1:leg9:BTCUSDT:long",  # 같은 심볼·방향, **다른 레그**
        symbol="BTCUSDT",
        side=Side.LONG,
        quantity=1.0,
        entry_price=100.0,
        mark_price=100.0,
        stop_price=None,
        leverage=1,
        correlation_cluster="btc-beta",
    )
    portfolio = dataclasses.replace(
        _portfolio(positions=(other_leg,)),
        equity=105.0,
        available_balance=5.0,  # 105 − 기존 레그 증거금 100
    )
    harness = _build(tmp_path, portfolio=portfolio)

    assert harness.pipeline._fill_allocation_reason(
        _intent(),
        average_price=100.0,
        filled_quantity=1.0,
        approved_stop=99.0,
        approved_leverage=10.0,
        budgeted_risk_per_unit=1.0,
        drift=1.0,
        now=NOW,
    ) == "entry_fill_allocation_unfit"

    # 대조군: 같은 돈이 자기 포지션(같은 정체)에 묶여 있으면 그것은 이 체결의 재원이 맞다.
    same_dir = tmp_path / "same"
    same_dir.mkdir()
    same = _build(
        same_dir,
        portfolio=dataclasses.replace(
            portfolio,
            positions=(dataclasses.replace(other_leg, position_id=_ENTRY_POSITION_ID),),
        ),
    )
    assert same.pipeline._fill_allocation_reason(
        _intent(),
        average_price=100.0,
        filled_quantity=1.0,
        approved_stop=99.0,
        approved_leverage=10.0,
        budgeted_risk_per_unit=1.0,
        drift=1.0,
        now=NOW,
    ) is None


# ── S03 교정 4차(Codex R4 S1): venue bracket 상한만은 **심볼 전체 노출** ────────────────────
#
# 교정 3차 B 는 증거금·청산 블렌드를 포지션 정체로 좁혔는데, 그 합산을 bracket 명목 상한 검사에까지
# 그대로 썼다. 브래킷은 포지션이 아니라 **심볼**에 걸리는 거래소 사실이고 06 도 같은 범위로 예산을
# 짠다(``resolve_leg_sizing`` 의 ``venue_bracket`` = ``max_notional − 같은 심볼 전체 노출``) — 범위가
# 갈리면 심볼 상한이 포지션별 상한으로 축소된다.


def _capped_bracket_port(max_notional: float):
    return _FakeBracketPort(_bracket(max_notional=max_notional))


def test_the_venue_bracket_ceiling_counts_the_whole_symbol_not_just_this_position(
    tmp_path,
) -> None:
    """Codex 반례 R4: 기존 별도 LEG ``5@100`` + 이 체결 ``5@101`` · 상한 1000.

    실제 심볼 노출은 500 + 505 = 1005 > 1000 인데, 포지션 정체로 좁힌 블렌드(505)만 보던 판정은
    ``None`` 으로 통과시켰다. 증거금·청산 축은 여전히 정체 단위다(위 B 반례가 그 축을 잠근다) —
    이 축만 06 과 같은 심볼 범위다.
    """
    other_leg = PositionRisk(
        position_id="scenario-1:leg9:BTCUSDT:long",  # 같은 심볼, **다른 포지션**
        symbol="BTCUSDT",
        side=Side.LONG,
        quantity=5.0,
        entry_price=100.0,
        mark_price=100.0,
        stop_price=None,
        leverage=10,
        correlation_cluster="btc-beta",
    )
    portfolio = dataclasses.replace(
        _portfolio(positions=(other_leg,)),
        equity=10_000.0,
        available_balance=9_950.0,  # 10,000 − 기존 레그 증거금 50 (자본 축은 넉넉하다)
    )
    harness = _build(tmp_path, portfolio=portfolio)
    harness.pipeline._bracket_port = _capped_bracket_port(1_000.0)

    assert harness.pipeline._fill_allocation_reason(
        _intent(),
        average_price=101.0,
        filled_quantity=5.0,
        approved_stop=99.0,
        approved_leverage=10.0,
        budgeted_risk_per_unit=2.0,
        drift=1.0,
        now=NOW,
    ) == "entry_fill_allocation_unfit"

    # 대조군: 같은 노출 1005 가 상한 아래면 통과한다 — 판정을 가른 것은 오직 상한과의 대소다
    # (자기 블렌드 505 만 보던 판정은 상한 1000 에서도 통과했다).
    under_dir = tmp_path / "under-cap"
    under_dir.mkdir()
    under = _build(under_dir, portfolio=portfolio)
    under.pipeline._bracket_port = _capped_bracket_port(1_010.0)
    assert under.pipeline._fill_allocation_reason(
        _intent(),
        average_price=101.0,
        filled_quantity=5.0,
        approved_stop=99.0,
        approved_leverage=10.0,
        budgeted_risk_per_unit=2.0,
        drift=1.0,
        now=NOW,
    ) is None


# ── S03 교정 5차(Codex R5 S1 ×2): bracket 축은 06 의 집계와 **글자 그대로** 같다 ─────────────
#
# (1) 원가 바닥(``max(blended_notional, …)``)이 06 이 승인한 체결을 거부했다 — 06 의 venue_bracket
#     예산은 **mark** 노출로 짜인다.
# (2) 06 이 예산에서 빼는 **타 활성 예약**을 재검이 세지 않아 상한을 넘는 체결이 통과했다.


def _other_reservation(*, notional: float, initial_margin: float):
    """같은 심볼의 **다른 intent** 활성 예약 — 06 의 venue_bracket 예산이 이미 빼는 항."""
    return RiskReservation(
        reservation_id="res-other",
        group_id="other-group",
        intent_id="other-intent",
        intent_payload_digest="d" * 64,
        portfolio_version=3,
        version=1,
        symbol="BTCUSDT",
        side=Side.LONG,
        correlation_cluster="btc-beta",
        risk_cash=5.0,
        notional=notional,
        initial_margin=initial_margin,
        state=ReservationState.RESERVED,
        created_at=NOW - timedelta(seconds=5),
        expires_at=NOW + timedelta(minutes=5),
        allocation_frac=1.0,
    )


def test_the_bracket_axis_uses_mark_exposure_not_the_cost_basis_floor(tmp_path) -> None:
    """Codex 반례 R5-1: 같은 정체 ``5@102``(mark 100) + 이 체결 ``5@100`` · 상한 1000.

    06 은 mark 노출(500 + 500 = 1000)로 예산을 짜 이 수량을 승인한다. 원가 바닥
    ``max(blended_notional=1010, 1000)`` 을 두던 판정은 그 승인을 1010 > 1000 으로 **거부**했다 —
    거래소 명목 상한의 좌표는 mark 이고 원가 블렌드는 증거금·청산 축의 좌표다.
    """
    same_position = PositionRisk(
        position_id=_ENTRY_POSITION_ID,  # 같은 정체(부분체결 잔여 taker) — 원가 > mark
        symbol="BTCUSDT",
        side=Side.LONG,
        quantity=5.0,
        entry_price=102.0,
        mark_price=100.0,
        stop_price=None,
        leverage=5,
        correlation_cluster="btc-beta",
    )
    portfolio = dataclasses.replace(
        _portfolio(positions=(same_position,)),
        equity=10_000.0,
        available_balance=9_900.0,  # 자본 축은 넉넉하다 — 이 판정은 상한 축이다
    )
    harness = _build(tmp_path, portfolio=portfolio)
    harness.pipeline._bracket_port = _capped_bracket_port(1_000.0)

    assert harness.pipeline._fill_allocation_reason(
        _intent(),
        average_price=100.0,
        filled_quantity=5.0,
        approved_stop=99.0,
        approved_leverage=5.0,
        budgeted_risk_per_unit=2.0,
        drift=1.0,
        now=NOW,
    ) is None

    # 대조군: 같은 mark 노출 1000 이 상한 위로 올라가면 거부된다 — 축은 여전히 상한에 반응한다
    # (원가 1010 이 아니라 mark 1000 이 판정선이라는 것까지 이 두 줄이 잠근다).
    over_dir = tmp_path / "over-cap"
    over_dir.mkdir()
    over = _build(over_dir, portfolio=portfolio)
    over.pipeline._bracket_port = _capped_bracket_port(999.0)
    assert over.pipeline._fill_allocation_reason(
        _intent(),
        average_price=100.0,
        filled_quantity=5.0,
        approved_stop=99.0,
        approved_leverage=5.0,
        budgeted_risk_per_unit=2.0,
        drift=1.0,
        now=NOW,
    ) == "entry_fill_allocation_unfit"


def test_other_active_reservations_are_counted_in_the_bracket_exposure(tmp_path) -> None:
    """Codex 반례 R5-2: 타 활성 예약 500 + 06 승인 ``4.95@102`` = 1004.9 > 상한 1000.

    06 의 ``venue_bracket`` 예산은 ``max_notional − (열린 같은 심볼 노출 + 활성 같은 심볼 예약)``
    이다. 재검이 예약 항을 빼먹으면 06 이 이미 예산에서 뺀 노출이 사라져 상한을 넘는 체결이
    통과한다(후속 maker 체결은 이 재검을 거치지 않으므로 사전 06 검사만으로 정당화되지 않는다).
    """
    portfolio = dataclasses.replace(
        _portfolio(
            reservations=(_other_reservation(notional=500.0, initial_margin=50.0),)
        ),
        equity=10_000.0,
        available_balance=9_900.0,
    )
    harness = _build(tmp_path, portfolio=portfolio)
    harness.pipeline._bracket_port = _capped_bracket_port(1_000.0)

    assert harness.pipeline._fill_allocation_reason(
        _intent(),
        average_price=102.0,
        filled_quantity=4.95,
        approved_stop=100.0,
        approved_leverage=10.0,
        budgeted_risk_per_unit=2.0,
        drift=1.0,
        now=NOW,
    ) == "entry_fill_allocation_unfit"

    # 대조군 ①: 같은 노출 1004.9 가 상한 아래면 통과한다.
    roomy_dir = tmp_path / "roomy"
    roomy_dir.mkdir()
    roomy = _build(roomy_dir, portfolio=portfolio)
    roomy.pipeline._bracket_port = _capped_bracket_port(1_010.0)
    assert roomy.pipeline._fill_allocation_reason(
        _intent(),
        average_price=102.0,
        filled_quantity=4.95,
        approved_stop=100.0,
        approved_leverage=10.0,
        budgeted_risk_per_unit=2.0,
        drift=1.0,
        now=NOW,
    ) is None

    # 대조군 ②: 타 예약이 없으면 같은 체결이 같은 상한에서 통과한다 — 판정을 가른 것은 그 예약이다.
    alone_dir = tmp_path / "alone"
    alone_dir.mkdir()
    alone = _build(
        alone_dir,
        portfolio=dataclasses.replace(portfolio, reservations=()),
    )
    alone.pipeline._bracket_port = _capped_bracket_port(1_000.0)
    assert alone.pipeline._fill_allocation_reason(
        _intent(),
        average_price=102.0,
        filled_quantity=4.95,
        approved_stop=100.0,
        approved_leverage=10.0,
        budgeted_risk_per_unit=2.0,
        drift=1.0,
        now=NOW,
    ) is None

    # 대조군 ③: **자기 예약**은 이 체결로 종결되므로 세지 않는다(그 명목은 실현 명목이 된다).
    own_dir = tmp_path / "own"
    own_dir.mkdir()
    own = _build(
        own_dir,
        portfolio=dataclasses.replace(
            portfolio,
            reservations=(_own_reservation(initial_margin=100.0, notional=1000.0),),
        ),
    )
    own.pipeline._bracket_port = _capped_bracket_port(1_000.0)
    assert own.pipeline._fill_allocation_reason(
        _intent(),
        average_price=102.0,
        filled_quantity=4.95,
        approved_stop=100.0,
        approved_leverage=10.0,
        budgeted_risk_per_unit=2.0,
        drift=1.0,
        now=NOW,
    ) is None


def test_a_realized_fill_does_not_pay_the_entry_latency_twice(tmp_path) -> None:
    """교정 2차 2 — 체결 시 경제 재검이 진입 λ 를 다시 물지 않는다.

    Codex 반례를 체결 게이트 자체로 실행한다: LONG 실현 진입 100.01 · 목표 100.125 는 정직한
    현금손익이 +0.004925006 인데, 왕복 요율을 통째로 물리던 첫 판은 -0.005081 로 계산해
    ``entry_geometry_invalid_at_fill`` 로 버렸다.
    """
    from auto_trade.risk.economic_geometry import GeometryVerdict, solve_economic_geometry

    harness = _build(tmp_path)
    limits = harness.pipeline._limits
    realized = solve_economic_geometry(
        side=Side.LONG,
        entry_reference=100.01,
        band_low=100.01,
        band_high=100.01,
        invalidation_price=99.0,
        target_near_edge=100.125,
        execution_cost_tail_r=0.0,
        cost_r_denominator_quote=1.0,
        cost_rates=limits.realized_entry_cost_rates,
        armed_stop_override=99.0,
    )
    assert realized.verdict is GeometryVerdict.FEASIBLE
    assert realized.net_reward_quote == pytest.approx(0.004925006, abs=1e-9)


# ── S07 (R4 §2-c): a partial fill may not ride a REPLACED joint allocation ──────────────
#
# R4: "상관을 반영한 배분에서는 한쪽 수량만 줄이는 것이 항상 위험 감소가 아닙니다. 헤지의 한쪽만
# 체결되거나 취소되면 공동 위험이 커질 수 있습니다." A joint allocation solves a VECTOR — each leg's
# size is only correct given the others — so the residual of a partial fill is authorized by the
# solve it was approved under, and by no other. These lock the four states R4 names, including the
# two that must NOT be refused (a refusal that fires too widely is a supply outage, not a guard).


def _reallocation_verdict(
    harness, *, approved, current, filled, requested=1.0
):
    """Drive ``_reallocation_reason`` with a durable approved binding and a live current one."""
    from auto_trade.risk import joint_allocation as ja

    with sqlite3.connect(harness.path) as connection:
        # ``approved=None`` = the order row carries NO binding at all (a management-path order or a
        # legacy row) — it must be WRITTEN as absent, because the harness now seeds every intent
        # with its gate stamp and the approval propagates that onto the order row.
        connection.execute(
            "UPDATE execution_order_facts SET allocation_version = ?, "
            "distribution_digest = ? WHERE client_order_id = ?",
            (
                None if approved is None else approved[0],
                None if approved is None else approved[1],
                harness.client_order_id,
            ),
        )
    holder = ja.AllocationBindingHolder()
    if current is not None:
        holder.publish(ja.AllocationBinding(current[0], current[1]))
    # The pipeline owns an INJECTED seam, so one test cannot publish an allocation another test
    # then compares against (S07 검수, Codex ② — the module global is gone).
    harness.pipeline._allocation_binding_reader = holder.latest
    return harness.pipeline._reallocation_reason(
        harness.intent,
        harness.client_order_id,
        filled_quantity=filled,
        requested_quantity=requested,
    )


def test_a_partial_fill_under_a_replaced_allocation_is_abandoned(tmp_path) -> None:
    """THE R4 case: the residual is not authorized by a solve that no longer describes the book."""
    harness = _build(tmp_path, depth_books=[_deep_book(), _thin_book()])
    harness.pipeline.run_once(NOW)
    reason = _reallocation_verdict(
        harness, approved=("alloc-v1", "dist-1"), current=("alloc-v2", "dist-2"), filled=0.5
    )
    assert reason == "entry_fill_reallocation_required"


def test_a_partial_fill_under_the_same_allocation_still_fills(tmp_path) -> None:
    """A smaller same-direction fill is INSIDE the solve — the allocator's cap bounds it from above.

    Refusing this would abandon every ordinary thin-book partial, which is a supply outage rather
    than a correlation guard.
    """
    harness = _build(tmp_path, depth_books=[_deep_book(), _thin_book()])
    harness.pipeline.run_once(NOW)
    reason = _reallocation_verdict(
        harness, approved=("alloc-v1", "dist-1"), current=("alloc-v1", "dist-1"), filled=0.5
    )
    assert reason is None


def test_a_partial_fill_with_no_recorded_binding_is_not_treated_as_stale(tmp_path) -> None:
    """"기록 없음" is not "낡음".

    A management-path order, a legacy row, or a tick whose allocation could not be published carries
    no binding. Turning that absence into an abandonment would convert a bookkeeping gap into a
    supply outage — the §3-O② failure in the other direction.
    """
    harness = _build(tmp_path, depth_books=[_deep_book(), _thin_book()])
    harness.pipeline.run_once(NOW)
    assert _reallocation_verdict(
        harness, approved=None, current=("alloc-v2", "dist-2"), filled=0.5
    ) is None


def test_a_partial_fill_with_no_live_allocation_is_abandoned_not_assumed_current(tmp_path) -> None:
    """The paired-leg / cancel state: the book moved and NOTHING is currently allocated.

    An absent current allocation is not agreement with the approved one — ``AllocationBinding.matches``
    returns False for ``None`` on purpose. Assuming "no news is the same news" is precisely how a
    half-filled hedge would ride an allocation that no longer exists.
    """
    harness = _build(tmp_path, depth_books=[_deep_book(), _thin_book()])
    harness.pipeline.run_once(NOW)
    assert _reallocation_verdict(
        harness, approved=("alloc-v1", "dist-1"), current=None, filled=0.5
    ) == "entry_fill_reallocation_required"


def test_the_single_shot_fill_path_is_not_armed_by_the_reallocation_recheck(tmp_path) -> None:
    """S07 검수 (quant #11): 5s 마다 갱신되는 배분 버전으로 **단발 체결**을 버리지 않는다.

    ``allocation_version`` 은 게이트 tick 마다 다시 풀리므로 "승인 이후 배분이 바뀌었다"는 거의 항상
    참이다. X6 단발 경로에서 이 재검이 걸리면 잔여가 방면되는 것이 아니라 **체결 전체가 폐기**되고
    그 다리는 이후 아무도 채워주지 않는다 — 얇은 호가 부분체결이 거의 전부 사라진다. R4 가 요구하는
    것은 **잔여의 승인**을 옛 배분으로 자동 처리하지 말라는 것이고, 잔여를 실제로 주는 경로는
    passive→taker top-up 하나다. 그래서 재검은 그 경로에서만 무장한다.
    """
    harness = _build(tmp_path, depth_books=[_deep_book(), _thin_book()])
    harness.pipeline.run_once(NOW)
    with sqlite3.connect(harness.path) as connection:
        connection.execute(
            "UPDATE execution_order_facts SET allocation_version = ?, "
            "distribution_digest = ? WHERE client_order_id = ?",
            ("alloc-v1", "dist-1", harness.client_order_id),
        )
    from auto_trade.risk import joint_allocation as ja

    holder = ja.AllocationBindingHolder()
    holder.publish(ja.AllocationBinding("alloc-v2", "dist-2"))
    harness.pipeline._allocation_binding_reader = holder.latest
    # Single-shot shape: the caller states no ORDER-level fill state, so the check is not armed.
    assert harness.pipeline._fill_time_gate_reason(
        harness.intent,
        harness.client_order_id,
        average_price=float(harness.intent.entry_band.reference),
        filled_quantity=0.5,
        requested_quantity=1.0,
        now=NOW,
        book=harness.pipeline._shadow_book(
            harness.intent.symbol,
            harness.pipeline._book_source.depth(harness.intent.symbol, 100),
        ),
    ) != "entry_fill_reallocation_required"
    # Top-up shape: the same stale allocation IS refused.
    assert (
        harness.pipeline._reallocation_reason(
            harness.intent,
            harness.client_order_id,
            filled_quantity=0.5,
            requested_quantity=1.0,
        )
        == "entry_fill_reallocation_required"
    )


def test_the_approval_binding_reaches_the_durable_order_facts(tmp_path) -> None:
    """승인 결속 E2E: the stamp travels intent -> 06 approval -> order -> durable row.

    S07 검수 (Codex ② / safety F11): the first cut was only exercised by writing the columns with
    SQL, so nothing proved the LIVE path ever produced a non-empty binding — and it did not (the
    approval read a process-wide ``latest()`` that no test ever published into). Here the stamp is
    written by the real ``apply_leg_event`` handoff the 04 gate uses, and the assertion is that a
    NON-EMPTY binding comes back out of ``execution_order_facts``.

    An in-memory approval is not reconstructable after a crash-resume, so a binding that never
    reached the row would make the whole fill-time re-check silently inert.
    """
    from auto_trade.risk.joint_allocation import AllocationBinding

    stamp = AllocationBinding("alloc-live-1", "dist-live-1", allocated_r=4.0)
    harness = _build(
        tmp_path,
        depth_books=[_deep_book(), _deep_book()],
        seed_via_scenario=True,
        allocation=stamp,
    )
    harness.pipeline.run_once(NOW)
    assert harness.effect_store.read_allocation_binding(harness.client_order_id) == (
        "alloc-live-1",
        "dist-live-1",
    )


def _reservation_row(path, intent_id: str):
    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            "SELECT notional, risk_cash FROM risk_reservations WHERE intent_id = ?",
            (intent_id,),
        ).fetchone()
    return None if row is None else (row["notional"], row["risk_cash"])


def test_an_unreadable_allocation_stamp_defers_instead_of_lifting_the_ceiling(tmp_path) -> None:
    """S07 검수 R2 (Codex S1 반례): 스탬프 **판독 실패**가 상한을 풀어 승인 수량을 키웠다.

    구 ``_allocation_stamp`` 는 읽기 예외를 삼키고 ``None`` 을 돌려줬고, 06 은 ``None`` 을 "상한
    없음"으로 읽는다 — 배분이 절반으로 묶어 둔 승인 명목가가 판독 실패 한 번으로 두 배가 됐다.
    증거 판독 실패는 완화 사유가 될 수 없다(승인 수량 불증가): fail-closed 로 그 틱을 보류하고,
    다음 틱에 읽히는 스탬프로 다시 경쟁한다.
    """
    from auto_trade.risk.joint_allocation import AllocationBinding

    unit_cash = _portfolio().equity * max(RiskLimits().style_base_r.values())
    baseline_dir = tmp_path / "baseline"
    baseline_dir.mkdir()
    baseline = _build(baseline_dir, seed_via_scenario=True)
    baseline.pipeline.run_once(NOW)
    unbounded = _reservation_row(baseline.path, baseline.intent.intent_id)
    assert unbounded is not None
    half_r = (unbounded[1] / unit_cash) / 2.0

    faulted_dir = tmp_path / "faulted"
    faulted_dir.mkdir()
    harness = _build(
        faulted_dir,
        seed_via_scenario=True,
        allocation=AllocationBinding("alloc-1", "dist-1", allocated_r=half_r),
    )

    def _boom(intent_id):
        raise RuntimeError("stamp read failed")

    harness.pipeline._scenario_store.read_allocation_stamp = _boom
    report = harness.pipeline.run_once(NOW)
    # The ceiling is not lifted — and the half-sized approval it bounded is not published either.
    assert _reservation_row(harness.path, harness.intent.intent_id) is None
    assert report.filled == 0
    assert report.consumed == 0
    assert report.deferred == 1


def test_an_intent_with_no_allocation_stamp_is_deferred_not_sized_without_a_ceiling(
    tmp_path,
) -> None:
    """S07 검수 R2 (Codex S1): 결속 없는 승인은 **게이트를 거치지 않은 후보**의 승인이다.

    라이브에서 READY outbox 행은 전부 04 기회 게이트의 ``apply_leg_event`` 가 자기 배분 스탬프와
    **한 트랜잭션**으로 쓴다. 스탬프가 없는 행은 그 배분에 들어간 적이 없는 후보이고, 그것을
    "상한 없음"으로 통과시키면 공동 배분을 우회하는 경로가 된다 — 계측만 남기고 통과시키지 않는다.
    """
    harness = _build(tmp_path, seed_via_scenario=True, allocation=None)
    report = harness.pipeline.run_once(NOW)
    assert _reservation_row(harness.path, harness.intent.intent_id) is None
    assert report.filled == 0
    assert report.consumed == 0
    assert report.deferred == 1


def test_a_topped_up_order_is_re_checked_even_when_the_residual_completes_it(tmp_path) -> None:
    """S07 검수 R2 (Codex S1 반례): 0.4 체결 + 잔여 0.6 을 **합산**해 넘기면 완결로 읽혀 면제됐다.

    재검이 무장되는 경로는 passive->taker top-up 하나뿐이고, 그 경로의 주문은 정의상 **이미 부분
    체결된** 주문이다. 잔여가 주문을 완결시킨다는 사실은 "그 벡터 그대로 한 번에 채워졌다"는 뜻이
    아니다 — 완결로 면제하면 배분이 교체된 뒤의 잔여가 결속 조회 없이 통과한다.
    """
    harness = _build(tmp_path, depth_books=[_deep_book(), _thin_book()])
    harness.pipeline.run_once(NOW)
    # 0.4 already filled under alloc-v1; the residual 0.6 completes the order under alloc-v2.
    assert _reallocation_verdict(
        harness,
        approved=("alloc-v1", "dist-1"),
        current=("alloc-v2", "dist-2"),
        filled=1.0,
        requested=1.0,
    ) == "entry_fill_reallocation_required"
    # ...and the gate seam the top-up actually calls says the same thing.
    from auto_trade.risk import joint_allocation as ja

    holder = ja.AllocationBindingHolder()
    holder.publish(ja.AllocationBinding("alloc-v2", "dist-2"))
    harness.pipeline._allocation_binding_reader = holder.latest
    assert harness.pipeline._fill_time_gate_reason(
        harness.intent,
        harness.client_order_id,
        average_price=float(harness.intent.entry_band.reference),
        filled_quantity=0.6,
        requested_quantity=0.6,
        now=NOW,
        book=harness.pipeline._shadow_book(
            harness.intent.symbol,
            harness.pipeline._book_source.depth(harness.intent.symbol, 100),
        ),
        order_filled_quantity=1.0,
        order_requested_quantity=1.0,
    ) == "entry_fill_reallocation_required"


def test_a_topped_up_order_under_the_same_allocation_still_completes(tmp_path) -> None:
    """면제가 사라져도 **같은 배분**의 잔여는 그대로 통과한다(과차단 = 공급 outage)."""
    harness = _build(tmp_path, depth_books=[_deep_book(), _thin_book()])
    harness.pipeline.run_once(NOW)
    assert _reallocation_verdict(
        harness,
        approved=("alloc-v1", "dist-1"),
        current=("alloc-v1", "dist-1"),
        filled=1.0,
        requested=1.0,
    ) is None


def test_the_allocated_r_is_the_approved_sizes_ceiling(tmp_path) -> None:
    """S07 검수 (Codex ① / quant #5 / safety F4): 배분량이 실제로 승인 수량을 묶는다.

    반례였던 사실: weight 를 ``1`` -> ``1e-9`` 로 바꿔도 승인 수량·위험액이 동일했다 — 배분 해에
    소비자가 없었기 때문이다. 이제 ``allocated_r`` 은 06 min-combine 의 상한이므로, 배분을 절반으로
    줄이면 승인 수량도 절반이고, 먼지로 줄이면 아예 승인되지 않는다. 상한이므로 넉넉한 배분은
    수량을 **키우지 않는다**(불증가 불변식).
    """
    from auto_trade.risk.joint_allocation import AllocationBinding

    counter = [0]

    def _approved(allocated_r):
        counter[0] += 1
        directory = tmp_path / f"alloc-{counter[0]}"
        directory.mkdir()
        harness = _build(
            directory,
            seed_via_scenario=True,
            allocation=AllocationBinding("alloc-1", "dist-1", allocated_r=allocated_r),
        )
        harness.pipeline.run_once(NOW)
        with sqlite3.connect(harness.path) as connection:
            connection.row_factory = sqlite3.Row
            row = connection.execute(
                "SELECT notional, risk_cash FROM risk_reservations WHERE intent_id = ?",
                (harness.intent.intent_id,),
            ).fetchone()
        return None if row is None else (row["notional"], row["risk_cash"])

    # The R unit is the gate's own: risk cash / (equity x max(style_base_r)).
    unit_cash = _portfolio().equity * max(RiskLimits().style_base_r.values())
    unbounded = _approved(1e9)
    assert unbounded is not None and unbounded[0] > 0
    # A generous allocation can only ever be non-binding — never a size increase.
    assert _approved(1e12)[0] == pytest.approx(unbounded[0])
    consumed_r = unbounded[1] / unit_cash
    half = _approved(consumed_r / 2.0)
    assert half[0] == pytest.approx(unbounded[0] / 2.0, rel=1e-6)
    # Dust: the allocation grants an R the economic size floor refuses, so nothing is published.
    assert _approved(consumed_r * 1e-9) is None


def _measurable_intent(preference=EntryExecutionPreference.ADAPTIVE):
    intent = _intent()
    trigger = _scenario().legs[0].trigger
    updated = replace(intent, execution_preference=preference, trigger_evidence=replace(
        intent.trigger_evidence,
        facts={**intent.trigger_evidence.facts,
               "trigger_event": trigger.event,
               "trigger_confirmation": trigger.confirmation,
               "trigger_timeframe": trigger.timeframe},
    ))
    return replace(updated, payload_digest=expected_entry_intent_payload_digest(updated))


def test_unmeasured_taker_still_opens_same_approved_maker_measurement(tmp_path):
    store = SqlitePassiveMeasurementStore(tmp_path / "cost.sqlite3", knowledge_clock=lambda: NOW)
    harness = _build(tmp_path, intent=_measurable_intent(), passive_measurement_store=store)
    report = harness.pipeline.run_once(NOW)
    assert report.intent_errors == () and report.filled == 1
    assert harness.effect_store.read_passive_order(harness.client_order_id) is None
    row = store.read(harness.client_order_id)
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert row is not None and row.status == "pending"
    assert row.state.spec.requested_quantity == projection.requested_quantity
    assert row.state.spec.limit_price == 99.9
    assert row.state.spec.decision_book.as_of == _deep_book().received_at
    assert row.state.spec.accepted_at == NOW
    assert row.state.spec.deadline == NOW + timedelta(seconds=120)
    assert row.state.spec.provenance == "MODEL"
    assert row.state.spec.observation_id == harness.client_order_id
    assert store.samples(row.state.spec.context_key, NOW) == ()
    harness.pipeline.run_once(NOW + timedelta(seconds=5))
    assert len(store.revisions(harness.client_order_id)) == 1


def test_hard_aggressive_requirement_does_not_open_passive_measurement(tmp_path):
    store = SqlitePassiveMeasurementStore(tmp_path / "cost.sqlite3", knowledge_clock=lambda: NOW)
    harness = _build(tmp_path, intent=_measurable_intent(EntryExecutionPreference.AGGRESSIVE_REQUIRED),
                     passive_measurement_store=store)
    assert harness.pipeline.run_once(NOW).filled == 1
    assert store.pending() == ()


def test_measurement_context_separates_trigger_side_horizon_and_fee_but_not_strategy(tmp_path):
    harness = _build(tmp_path, intent=_measurable_intent())
    pipeline, intent = harness.pipeline, harness.intent
    context = pipeline._passive_measurement_context(intent)
    assert context is not None
    assert pipeline._passive_measurement_context(replace(
        intent, strategy_id="other", cell_key=replace(intent.cell_key, strategy_id="other")
    )) == context
    assert pipeline._passive_measurement_context(replace(
        intent, side=Side.SHORT, cell_key=replace(intent.cell_key, side=Side.SHORT)
    )) != context
    for name in ("trigger_event", "trigger_confirmation", "trigger_timeframe"):
        changed = replace(intent, trigger_evidence=replace(intent.trigger_evidence,
            facts={**intent.trigger_evidence.facts, name: "different"}))
        assert pipeline._passive_measurement_context(changed) != context
    assert pipeline._passive_measurement_context(_intent()) is None
    pipeline._maker_fee_rate += 0.0001
    assert pipeline._passive_measurement_context(intent) != context
    fee_context = pipeline._passive_measurement_context(intent)
    pipeline._passive_max_wait_seconds += 1
    assert pipeline._passive_measurement_context(intent) != fee_context


def test_measurement_birth_failure_does_not_interrupt_fill_or_protection(tmp_path, caplog):
    class UnavailableStore:
        def sample_cohort(self, context, as_of, *, expectations=()):
            assert expectations == ()
            return PassiveMeasurementCohort((), ())

        def open(self, spec, *, available_at):
            raise OSError("test disk failure")

    harness = _build(tmp_path, intent=_measurable_intent(),
                     passive_measurement_store=UnavailableStore())
    report = harness.pipeline.run_once(NOW)
    assert report.filled == 1 and report.intent_errors == ()
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.protected_quantity == projection.cumulative_filled_quantity
    assert "passive measurement birth unavailable" in caplog.text


@pytest.mark.parametrize("failed_birth", [False, True])
def test_enrollment_qa_seven_successes_cannot_hide_failed_birth(tmp_path, monkeypatch, failed_birth):
    from auto_trade.execution.passive_measurement import PassiveMeasurementSpec
    from auto_trade.execution.shadow import ShadowBook, ShadowLevel
    from auto_trade.market_data.models import PublicAggregateTrade

    store = SqlitePassiveMeasurementStore(tmp_path / "cost.sqlite3", knowledge_clock=lambda: NOW)
    harness = _build(tmp_path, intent=_measurable_intent(), passive_measurement_store=store,
                     effect_store_kwargs={"knowledge_clock": lambda: NOW})
    context = harness.pipeline._passive_measurement_context(harness.intent)
    start, deadline = NOW - timedelta(seconds=130), NOW - timedelta(seconds=10)
    original = ShadowBook((ShadowLevel(99.9, 1),), (ShadowLevel(100.1, 1000),), "qa-origin", start)
    for index in range(7):
        candidate = PassiveMeasurementSpec(
            f"qa-root-{index}", "BTCUSDT", Side.LONG, 5, 99.9, start, deadline, original,
            context, _TAKER_FEE_RATE, 0.0002, _LATENCY_ADVERSE_MOVE_BPS,
        )
        store.open(candidate, available_at=start)
        tape = PublicAggregateTrade("BTCUSDT", 1, 1, 1, 99.9, 5, start + timedelta(seconds=1), True)
        assert store.advance(candidate.observation_id, 0, (tape,), deadline,
                             replace(original, as_of=deadline), available_at=deadline)
    if failed_birth:
        def fail_open(*args, **kwargs):
            raise OSError("qa measurement disk failure")
        monkeypatch.setattr(store, "open", fail_open)
    report = harness.pipeline.run_once(NOW)
    assert report.intent_errors == () and report.resting == 1
    assert (store.read(harness.client_order_id) is None) is failed_birth
    cutoff = NOW + timedelta(seconds=120)
    assert harness.effect_store.passive_measurement_expectations(context, cutoff - timedelta(microseconds=1)) == ()
    # Reopen BOTH databases: an in-memory list cannot preserve the denominator.
    restarted = SqliteEffectStore(harness.path, knowledge_clock=lambda: cutoff)
    measurements = SqlitePassiveMeasurementStore(tmp_path / "cost.sqlite3", knowledge_clock=lambda: cutoff)
    expectations = restarted.passive_measurement_expectations(context, cutoff)
    assert len(expectations) == 1 and expectations[0].observation_id == harness.client_order_id
    cohort = measurements.sample_cohort(context, cutoff, expectations=expectations)
    assert len(cohort.samples) == 7
    assert cohort.unmeasured_observation_ids == (harness.client_order_id,)
    harness.pipeline._effect_store = restarted
    harness.pipeline._passive_measurement_store = measurements
    costs = harness.pipeline._entry_cost_inputs(harness.intent, 0.0, cutoff)
    assert costs.statistics is None
    assert costs.unmeasured_reason == "passive_measurement_cohort_incomplete=1"


def test_enrollment_qa_prepare_birth_crash_retains_original_without_refreezing(tmp_path, monkeypatch):
    class BirthBoundaryCrash(BaseException):
        pass

    store = SqlitePassiveMeasurementStore(tmp_path / "cost.sqlite3", knowledge_clock=lambda: NOW)
    harness = _build(tmp_path, intent=_measurable_intent(), passive_measurement_store=store,
                     effect_store_kwargs={"knowledge_clock": lambda: NOW})
    def crash(spec):
        assert spec is not None
        raise BirthBoundaryCrash()
    with monkeypatch.context() as patch:
        patch.setattr(harness.pipeline, "_open_passive_measurement", crash)
        with pytest.raises(BirthBoundaryCrash):
            harness.pipeline.run_once(NOW)
    assert store.read(harness.client_order_id) is None
    assert harness.effect_store.read_projection(harness.client_order_id).status is ExecutionStatus.PREPARED
    context = harness.pipeline._passive_measurement_context(harness.intent)
    cutoff = NOW + timedelta(seconds=120)
    before = harness.effect_store.passive_measurement_expectations(context, cutoff)
    assert len(before) == 1
    assert before[0].spec.accepted_at == NOW and before[0].spec.deadline == cutoff
    assert before[0].spec.decision_book.as_of == _deep_book().received_at
    resumed = _build(tmp_path, intent=harness.intent, seed_intent=False,
                     depth_books=[_deep_book(NOW + timedelta(seconds=5))],
                     passive_measurement_store=store, effect_store_kwargs={"knowledge_clock": lambda: NOW})
    def forbidden_refreeze(*args, **kwargs):
        pytest.fail("prepared restart must not reconstruct the original measurement")
    monkeypatch.setattr(resumed.pipeline, "_passive_measurement_spec", forbidden_refreeze)
    monkeypatch.setattr(store, "open", forbidden_refreeze)
    report = resumed.pipeline.run_once(NOW + timedelta(seconds=5))
    # The existing READY-before-claim recovery defers until expiry; it must not
    # claim an order by rebuilding its immutable approval at a later clock.
    assert report.intent_errors == () and report.deferred == 1 and report.filled == 0
    projection = resumed.effect_store.read_projection(harness.client_order_id)
    assert projection.protected_quantity == projection.cumulative_filled_quantity == 0
    assert resumed.effect_store.passive_measurement_expectations(context, cutoff) == before
    costs = resumed.pipeline._entry_cost_inputs(harness.intent, 0.0, cutoff)
    assert costs.statistics is None and costs.unmeasured_reason == "passive_measurement_cohort_incomplete=1"


def test_enrollment_qa_hard_aggressive_has_no_expected_candidate(tmp_path):
    store = SqlitePassiveMeasurementStore(tmp_path / "cost.sqlite3", knowledge_clock=lambda: NOW)
    harness = _build(tmp_path, intent=_measurable_intent(EntryExecutionPreference.AGGRESSIVE_REQUIRED),
                     passive_measurement_store=store, effect_store_kwargs={"knowledge_clock": lambda: NOW})
    assert harness.pipeline.run_once(NOW).filled == 1
    context = harness.pipeline._passive_measurement_context(harness.intent)
    assert harness.effect_store.passive_measurement_expectations(context, NOW + timedelta(days=1)) == ()
    assert store.pending() == ()


def test_enrollment_qa_legacy_context_preserves_taker_fill_and_protection(tmp_path):
    store = SqlitePassiveMeasurementStore(tmp_path / "cost.sqlite3", knowledge_clock=lambda: NOW)
    intent = replace(_intent(), execution_preference=EntryExecutionPreference.ADAPTIVE)
    intent = replace(intent, payload_digest=expected_entry_intent_payload_digest(intent))
    harness = _build(tmp_path, intent=intent, passive_measurement_store=store,
                     effect_store_kwargs={"knowledge_clock": lambda: NOW})
    assert harness.pipeline._passive_measurement_context(harness.intent) is None
    report = harness.pipeline.run_once(NOW)
    assert report.intent_errors == () and report.filled == 1
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.protected_quantity == projection.cumulative_filled_quantity > 0
    assert store.pending() == ()
    costs = harness.pipeline._entry_cost_inputs(harness.intent, 0.0, NOW)
    assert costs.statistics is None
    assert costs.unmeasured_reason == "passive_measurement_trigger_context_missing"


def test_common_completed_measurements_feed_real_resolver_and_incremental_fallback_budget(tmp_path):
    from auto_trade.execution.passive_measurement import PassiveMeasurementSpec
    from auto_trade.execution.shadow import ShadowBook, ShadowLevel
    from auto_trade.market_data.models import PublicAggregateTrade

    store = SqlitePassiveMeasurementStore(tmp_path / "cost.sqlite3", knowledge_clock=lambda: NOW)
    harness = _build(tmp_path, intent=_measurable_intent(), passive_measurement_store=store)
    context = harness.pipeline._passive_measurement_context(harness.intent)
    start, deadline = NOW - timedelta(seconds=130), NOW - timedelta(seconds=10)
    original = ShadowBook((ShadowLevel(99.9, 1),), (ShadowLevel(100.1, 1000),), "test-origin", start)
    completion = replace(original, source_frame_id="test-completion", as_of=deadline)
    for index in range(7):
        spec = PassiveMeasurementSpec(
            observation_id=f"test-cost-root-{index}", symbol="BTCUSDT", side=Side.LONG,
            requested_quantity=5, limit_price=99.9, accepted_at=start, deadline=deadline,
            decision_book=original, context_key=context, taker_fee_rate=_TAKER_FEE_RATE,
            maker_fee_rate=0.0002, latency_adverse_move_bps=_LATENCY_ADVERSE_MOVE_BPS,
        )
        store.open(spec, available_at=start)
        trade = PublicAggregateTrade(
            symbol="BTCUSDT", aggregate_id=1, first_trade_id=1, last_trade_id=1,
            price=99.9, quantity=5, event_time=start + timedelta(seconds=1), buyer_is_maker=True,
        )
        assert store.advance(spec.observation_id, 0, (trade,), deadline, completion,
                             available_at=deadline)
    assert store.samples(context, NOW - timedelta(microseconds=1)) == ()  # commit visibility
    assert len(store.samples(context, NOW)) == 7
    assert store.samples(context + ":other", NOW) == ()
    report = harness.pipeline.run_once(NOW)
    assert report.intent_errors == () and report.resting == 1
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row is not None
    measurement = store.read(harness.client_order_id)
    initial = measurement.state.initial_taker_price
    tiny_budget = replace(row, wait_loss_budget_quote=0.01)
    assert initial - row.limit_price > tiny_budget.wait_loss_budget_quote
    assert harness.pipeline._passive_wait_loss_reason(harness.intent, tiny_budget, initial) is None
    assert harness.pipeline._passive_wait_loss_reason(harness.intent, tiny_budget, initial + 0.02) == "passive_wait_loss_exceeded_budget"
    restarted = SqlitePassiveMeasurementStore(tmp_path / "cost.sqlite3", knowledge_clock=lambda: NOW)
    harness.pipeline._passive_measurement_store = restarted
    assert harness.pipeline._passive_wait_loss_reason(harness.intent, tiny_budget, initial) is None
    with sqlite3.connect(harness.path) as connection:
        basis = connection.execute("SELECT execution_cost_basis FROM execution_order_facts WHERE client_order_id=?",
                                   (harness.client_order_id,)).fetchone()[0]
    assert "MODEL:paper_queue_model_v2" in basis and "passive_cost_samples=7" in basis


def test_chronological_collector_measurements_select_maker_and_protect_partial_fill(tmp_path):
    """Synthetic MODEL contract, not historical exposure or shared-capital performance.

    Eight independent execution fixtures share ONE chronological measurement store.
    Birth, tape reduction, cost aggregation, final risk and protection are production
    paths. Only market inputs, portfolio snapshots and calibration are fixture data.
    """
    from auto_trade.app.passive_tape import PassiveTapeCollector
    from auto_trade.research.learn.effective_n import passive_fill_statistics
    from auto_trade.market_data.models import PublicAggregateTrade

    clock = [NOW]
    measurement_path = tmp_path / "common-cost.sqlite3"
    measurements = SqlitePassiveMeasurementStore(measurement_path, knowledge_clock=lambda: clock[0])
    harnesses = []
    roots = []
    context = None

    class TapeSource:
        # Both the working order and MODEL observer independently read this tape.
        # A global FIFO would silently give one consumer the other one's page.
        def __init__(self):
            self.trades = []
            self.calls = []

        def agg_trades(self, symbol, *, from_id=None, start_time=None, limit=1000):
            self.calls.append((symbol, from_id, start_time))
            assert (from_id is None) != (start_time is None)
            return tuple(trade for trade in self.trades
                         if trade.symbol == symbol and trade.event_time <= clock[0]
                         and trade.available_at <= clock[0]
                         and (from_id is None or trade.aggregate_id >= from_id)
                         and (start_time is None or trade.event_time >= start_time))[:limit]

    def at(harness, instant):
        clock[0] = instant
        harness.pipeline._book_source.quote = replace(_quote(), event_time=instant)
        harness.pipeline._book_source.depth_books = [_deep_book(instant)]
        harness.pipeline._portfolio_port.snapshot = _portfolio(as_of=instant)

    def account_evidence(harness):
        with sqlite3.connect(harness.path) as connection:
            return (
                tuple(connection.execute("SELECT * FROM shadow_account_state")),
                tuple(connection.execute("SELECT * FROM execution_events ORDER BY rowid")),
                tuple(connection.execute("SELECT * FROM risk_reservations ORDER BY rowid")),
                harness.effect_store.read_projection(harness.client_order_id),
            )

    def append_trade(source, root, index, seconds, quantity):
        instant = root.state.spec.accepted_at + timedelta(seconds=seconds)
        source.trades.append(PublicAggregateTrade(
            symbol=root.state.spec.symbol, aggregate_id=index,
            first_trade_id=index, last_trade_id=index,
            price=root.state.spec.limit_price, quantity=quantity, normal_quantity=quantity,
            event_time=instant, available_at=instant, buyer_is_maker=True,
        ))

    try:
        for index in range(8):
            instant = NOW + timedelta(seconds=130 * index)
            clock[0] = instant
            scenario = _scenario()
            leg = replace(scenario.legs[0], execution_preference=EntryExecutionPreference.ADAPTIVE)
            scenario = replace(
                scenario, scenario_id=f"chronological-{index}",
                input_digest=f"chronological-input-{index}", frame_id=f"frame-{index}",
                created_at=instant - timedelta(seconds=60),
                expires_at=instant + timedelta(hours=1), legs=(leg,),
            )
            evidence = replace(_evidence(), observed_at=instant, frame_id=f"trigger-{index}", facts={
                **_evidence().facts, "trigger_event": leg.trigger.event,
                "trigger_confirmation": leg.trigger.confirmation,
                "trigger_timeframe": leg.trigger.timeframe,
            })
            intent = build_entry_intent(scenario, leg, evidence,
                                       decision_id=f"decision-{index}", cell_key=_cell_key())
            directory = tmp_path / f"window-{index}"
            directory.mkdir()
            harness = _build(
                directory, intent=intent, seed_intent=False,
                passive_statistics=None, passive_measurement_store=measurements,
                portfolio=_portfolio(as_of=instant),
                edge=_edge(scenario_id=scenario.scenario_id), depth_books=[_deep_book(instant)],
                knowledge_clock=lambda: clock[0],
            )
            harnesses.append(harness)
            at(harness, instant)
            _seed_scenario_handoff(harness.scenario_store, scenario, intent)
            current_context = harness.pipeline._passive_measurement_context(intent)
            context = current_context if context is None else context
            assert current_context == context
            cohort = measurements.sample_cohort(context, instant)
            assert len(cohort.samples) == index and cohort.unmeasured_observation_ids == ()
            stats = passive_fill_statistics(cohort.samples)
            assert (stats is None) == (index < 7)

            report = harness.pipeline.run_once(instant)
            assert report.intent_errors == () and report.risk_denied == 0
            assert (report.filled, report.resting) == ((1, 0) if index < 7 else (0, 1))
            root = measurements.read(harness.client_order_id)
            projection = harness.effect_store.read_projection(harness.client_order_id)
            assert root.status == "pending" and root.state.spec.provenance == "MODEL"
            assert root.state.spec.observation_id == harness.client_order_id
            assert root.state.spec.requested_quantity == projection.requested_quantity
            assert root.state.spec.accepted_at == instant
            assert root.state.spec.deadline == instant + timedelta(seconds=120)
            assert root.state.spec.decision_book.as_of == instant
            assert len(measurements.revisions(harness.client_order_id)) == 1
            roots.append(root)
            with sqlite3.connect(harness.path) as connection:
                quantity, kind, basis = connection.execute(
                    "SELECT order_quantity, order_kind, execution_cost_basis FROM execution_order_facts "
                    "WHERE client_order_id=?", (harness.client_order_id,),
                ).fetchone()
            assert quantity == root.state.spec.requested_quantity
            assert kind == ("market" if index < 7 else "limit")
            assert f"passive_cost_samples={0 if index < 7 else 7}" in basis
            assert "MODEL:paper_queue_model_v2" in basis

            source = TapeSource()
            collector = PassiveTapeCollector(
                effect_store=harness.effect_store, source=source,
                measurement_store=measurements, book_source=harness.pipeline._book_source,
                knowledge_clock=lambda: clock[0],
            )
            if index == 7:
                assert stats.sample_count == 7 and stats.fill_probability == pytest.approx(1)
                plan = harness.pipeline._sized_execution_plan(
                    intent, _deep_book(instant), quantity, None, instant,
                )
                assert plan.comparison.expected_maker_cost_bps < plan.comparison.taker_cost_bps
                assert "adaptive_resolved" in basis
                working = harness.effect_store.read_passive_order(harness.client_order_id)
                assert working.working and working.requested_quantity == quantity
                assert projection.status is ExecutionStatus.NEW
                assert projection.cumulative_filled_quantity == 0
                assert harness.scenario_store.read_ready_intents()
                with sqlite3.connect(harness.path) as connection:
                    reservation_id = connection.execute(
                        "SELECT reservation_id FROM effect_approvals WHERE client_order_id=?",
                        (harness.client_order_id,),
                    ).fetchone()[0]
                assert _reservation_state(harness.path, reservation_id) == "reserved"
                break

            assert harness.effect_store.read_passive_order(harness.client_order_id) is None
            economic_before = account_evidence(harness)
            queue = root.state.tape_state.effective_queue_remaining
            append_trade(source, root, index * 10 + 1, 4, queue + quantity + 1)
            at(harness, instant + timedelta(seconds=5))
            collected = collector.collect_once(clock[0])
            assert collected.errors == collected.measurement_errors == ()
            assert collected.polled_orders == 0 and collected.measurement_completed == 0
            filled = measurements.read(harness.client_order_id)
            assert filled.status == "pending"
            assert filled.state.tape_state.filled_quantity == quantity
            assert len(measurements.sample_cohort(context, clock[0]).samples) == index
            at(harness, instant + timedelta(seconds=120) - timedelta(microseconds=1))
            assert len(measurements.sample_cohort(context, clock[0]).samples) == index
            # Persist completion later than the economic horizon, then query the
            # old cutoff again: a future sealed revision must not leak backwards.
            at(harness, instant + timedelta(seconds=121))
            collected = collector.collect_once(clock[0])
            assert collected.measurement_completed == 1 and collected.measurement_errors == ()
            completed = measurements.read(harness.client_order_id)
            assert completed.status == "completed" and completed.reason == "horizon_complete"
            assert completed.state.spec == root.state.spec
            assert source.calls == [(intent.symbol, None, instant), (intent.symbol, index * 10 + 2, None)]
            cohort = measurements.sample_cohort(context, clock[0])
            assert len(cohort.samples) == index + 1 and cohort.unmeasured_observation_ids == ()
            historical = measurements.sample_cohort(context, instant + timedelta(seconds=120))
            assert len(historical.samples) == index
            assert historical.unmeasured_observation_ids == (harness.client_order_id,)
            assert measurements.samples(context, instant + timedelta(seconds=120)) == ()
            assert account_evidence(harness) == economic_before
            if index == 6:
                measurements.close()
                measurements = SqlitePassiveMeasurementStore(measurement_path, knowledge_clock=lambda: clock[0])
                assert measurements.sample_cohort(context, clock[0]) == cohort

        assert len({row.state.spec.observation_id for row in roots}) == 8
        assert all(a.state.spec.deadline < b.state.spec.accepted_at for a, b in zip(roots, roots[1:]))
        assert len(measurements.sample_cohort(context, clock[0]).samples) == 7
        # Collector drives both order and MODEL cursors; entry owns economic fills/protection.
        partial = quantity / 2
        assert 0 < partial < quantity
        append_trade(source, root, 71, 4, working.state.effective_queue_remaining + partial)
        append_trade(source, root, 72, 14, quantity - partial + 1)
        for seconds, expected in ((5, partial), (15, quantity)):
            at(harness, instant + timedelta(seconds=seconds))
            collected = collector.collect_once(clock[0])
            assert collected.errors == collected.measurement_errors == ()
            assert collected.polled_orders == 1 and collected.polled_measurements == 1
            report = harness.pipeline.run_once(clock[0])
            assert report.intent_errors == ()
            projection = harness.effect_store.read_projection(harness.client_order_id)
            assert projection.cumulative_filled_quantity == pytest.approx(expected)
            assert projection.protected_quantity == pytest.approx(expected)
            assert measurements.read(harness.client_order_id).status == "pending"
            assert len(measurements.sample_cohort(context, clock[0]).samples) == 7
            with sqlite3.connect(harness.path) as connection:
                fees = connection.execute("SELECT fees_paid FROM shadow_account_state WHERE singleton_id=1").fetchone()[0]
                fills = connection.execute(
                    "SELECT liquidity_role,quantity FROM shadow_account_fills WHERE client_order_id=?",
                    (harness.client_order_id,),
                ).fetchall()
            assert fees == pytest.approx(expected * working.limit_price * 0.0002)
            assert len(fills) == (1 if seconds == 5 else 2)
            assert all(role == "maker" for role, _ in fills)
            assert sum(filled_quantity for _, filled_quantity in fills) == pytest.approx(expected)
            stops = [key for key in dict(projection.active_protection_quantities)
                     if key.startswith(f"protect:{harness.client_order_id}")]
            assert len(stops) == 1
            stop_id = stops[0]
            stop_projection = harness.effect_store.read_projection(stop_id)
            assert stop_projection.status is ExecutionStatus.NEW
            assert stop_projection.requested_quantity == pytest.approx(expected)
            assert stop_projection.last_observed_at == clock[0]
            with sqlite3.connect(harness.path) as connection:
                stop_kind, stop_quantity, stop_price = connection.execute(
                    "SELECT order_kind,order_quantity,stop_price FROM execution_order_facts WHERE client_order_id=?",
                    (stop_id,),
                ).fetchone()
            assert stop_kind == "stop_market" and stop_quantity == pytest.approx(expected)
            assert stop_price == harness.effect_store.read_approved_stop_price(harness.client_order_id)
            if seconds == 5:
                assert projection.status is ExecutionStatus.PARTIALLY_FILLED
                assert _reservation_state(harness.path, reservation_id) == "partially_consumed"
                assert any(":g" in key for key in dict(projection.active_protection_quantities))
                interim_stop_id = stop_id
            else:
                assert projection.status is ExecutionStatus.FILLED
                assert _reservation_state(harness.path, reservation_id) == "consumed"
                assert not harness.scenario_store.read_ready_intents()
                assert not harness.effect_store.read_passive_order(harness.client_order_id).working
                assert not any(":g" in key for key in dict(projection.active_protection_quantities))
                assert stop_id == f"protect:{harness.client_order_id}"
                retired = harness.effect_store.read_projection(interim_stop_id)
                assert retired.status is ExecutionStatus.CANCELED
                assert retired.last_observed_at == clock[0]
        assert source.calls == [(intent.symbol, None, instant)] * 2 + [(intent.symbol, 72, None)] * 2
        before_repeat = account_evidence(harness)
        collector.collect_once(clock[0])
        assert harness.pipeline.run_once(clock[0]).intent_errors == ()
        assert account_evidence(harness) == before_repeat
    finally:
        measurements.close()
        for harness in harnesses:
            harness.effect_store.close()
            harness.scenario_store.close()


def test_sized_cost_comparison_uses_order_quantity_not_feasibility_capacity(tmp_path):
    from auto_trade.entry.execution_policy import EntryExecutionRoute

    harness = _build(tmp_path, intent=_measurable_intent(),
        limits=replace(RiskLimits(), round_trip_fee_fraction=0, latency_leg_cost_fraction=0),
        passive_statistics=PassiveFillStatistics(0.5, 250, 0, 12))
    pipeline = harness.pipeline
    pipeline._maker_fee_rate = 0
    depth = OrderBookSnapshot(
        last_update_id=1, bids=(BookLevel(99, 100),),
        asks=(BookLevel(101, 1), BookLevel(103, 100)), received_at=NOW,
    )
    small = pipeline._sized_execution_plan(harness.intent, depth, 1, None, NOW)
    large = pipeline._sized_execution_plan(harness.intent, depth, 2, None, NOW)
    assert small.comparison.taker_cost_bps == pytest.approx(100)
    assert small.comparison.expected_maker_cost_bps == pytest.approx(125)
    assert small.route is EntryExecutionRoute.TAKER
    assert large.comparison.taker_cost_bps == pytest.approx(200)
    assert large.comparison.expected_maker_cost_bps == pytest.approx(175)
    assert large.route is EntryExecutionRoute.PASSIVE_THEN_TAKER


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT], ids=["long", "short"])
@pytest.mark.parametrize("quantity,taker_bps,maker_bps", [(1.0, 100.0, 125.0), (2.0, 200.0, 175.0)])
def test_run_once_prices_and_captures_the_final_risk_quantity(
    tmp_path, monkeypatch, side, quantity, taker_bps, maker_bps,
):
    """Real prepare/risk/effects: the second book level changes the selected route."""
    from auto_trade.execution_costs import PassiveEntrySample

    intent = _measurable_intent()
    if side is Side.SHORT:
        mirrored = _short_intent()
        intent = replace(
            mirrored, execution_preference=intent.execution_preference,
            trigger_evidence=intent.trigger_evidence,
        )
        intent = replace(intent, payload_digest=expected_entry_intent_payload_digest(intent))
    depth = OrderBookSnapshot(
        last_update_id=101,
        bids=(BookLevel(99, 100),) if side is Side.LONG else (BookLevel(99, 1), BookLevel(97, 100)),
        asks=(BookLevel(101, 1), BookLevel(103, 100)) if side is Side.LONG else (BookLevel(101, 100),),
        received_at=NOW,
    )
    limit_price, touch = (99.0, 101.0) if side is Side.LONG else (101.0, 99.0)
    # Supply historical observations only. Their real aggregator yields p=.5,
    # adverse selection=250 decision-mid bps and zero incremental wait loss.
    samples = tuple(
        PassiveEntrySample(
            client_order_id=f"oracle-{index}", side=side, requested_quantity=2,
            filled_quantity=1, limit_price=limit_price,
            worst_markout_bps=-250 * 100 / limit_price,
            fallback_taker_price=touch, decision_mid_price=100,
            initial_taker_price=touch, taker_fee_rate=0,
        )
        for index in range(12)
    )
    measurement_path = tmp_path / "measurements.sqlite3"
    measurements = SqlitePassiveMeasurementStore(measurement_path, knowledge_clock=lambda: NOW)
    def oracle_cohort(context, as_of, *, expectations=()):
        assert expectations == ()  # This is the first approval in a fresh effect ledger.
        return PassiveMeasurementCohort(samples, ())

    monkeypatch.setattr(measurements, "sample_cohort", oracle_cohort)
    harness = _build(
        tmp_path, intent=intent, edge=_edge(side=side), depth_books=[depth],
        limits=replace(
            RiskLimits(), round_trip_fee_fraction=0, latency_leg_cost_fraction=0,
            max_symbol_notional_fraction=quantity * touch / _portfolio().equity,
            min_size_fraction_of_intent=0,
        ),
        passive_measurement_store=measurements,
    )
    pipeline = harness.pipeline
    pipeline._taker_fee_rate = pipeline._maker_fee_rate = pipeline._latency_adverse_move_bps = 0
    pipeline._book_source.quote = BookTickerQuote(
        symbol=intent.symbol, bid_price=99, bid_quantity=depth.bids[0].quantity,
        ask_price=101, ask_quantity=depth.asks[0].quantity, event_time=NOW,
    )

    report = pipeline.run_once(NOW)

    assert report.intent_errors == ()
    assert (report.filled, report.resting) == ((1, 0) if quantity == 1 else (0, 1))
    # Reopen both durable products so an in-memory plan/measurement cannot pass.
    with sqlite3.connect(harness.path) as connection:
        facts = connection.execute(
            "SELECT order_quantity, order_kind, execution_cost_basis FROM execution_order_facts "
            "WHERE client_order_id = ?", (harness.client_order_id,),
        ).fetchone()
    assert facts is not None
    assert facts[0] == pytest.approx(quantity)
    assert facts[1] == ("market" if quantity == 1 else "limit")
    assert f"taker_cost_bps={taker_bps:.4f}" in facts[2]
    assert f"expected_maker_cost_bps={maker_bps:.4f}" in facts[2]
    row = SqlitePassiveMeasurementStore(measurement_path, knowledge_clock=lambda: NOW).read(
        harness.client_order_id,
    )
    assert row is not None
    spec = row.state.spec
    assert spec.provenance == "MODEL" and spec.side is side
    assert spec.requested_quantity == facts[0]
    assert spec.limit_price == limit_price
    assert spec.taker_fee_rate == spec.maker_fee_rate == spec.latency_adverse_move_bps == 0
    assert tuple((level.price, level.quantity) for level in spec.decision_book.bids) == tuple(
        (level.price, level.quantity) for level in depth.bids
    )
    assert tuple((level.price, level.quantity) for level in spec.decision_book.asks) == tuple(
        (level.price, level.quantity) for level in depth.asks
    )


def test_real_incomplete_measurement_cohort_reaches_taker_order_reason(tmp_path):
    from auto_trade.execution.passive_measurement import PassiveMeasurementSpec
    from auto_trade.execution.shadow import ShadowBook, ShadowLevel
    from auto_trade.market_data.models import PublicAggregateTrade

    store = SqlitePassiveMeasurementStore(tmp_path / "cohort.sqlite3", knowledge_clock=lambda: NOW)
    try:
        harness = _build(tmp_path, intent=_measurable_intent(), passive_measurement_store=store)
        pipeline = harness.pipeline
        context = pipeline._passive_measurement_context(harness.intent)
        start, deadline = NOW - timedelta(seconds=130), NOW - timedelta(seconds=10)
        original = ShadowBook(
            (ShadowLevel(99.9, 1),), (ShadowLevel(100.1, 1000),), "cohort-origin", start,
        )
        completion = replace(original, source_frame_id="cohort-full", as_of=deadline)
        thin = replace(completion, asks=(ShadowLevel(100.1, 0.1),), source_frame_id="cohort-thin")
        trade = PublicAggregateTrade(
            symbol="BTCUSDT", aggregate_id=1, first_trade_id=1, last_trade_id=1,
            price=99.9, quantity=6, event_time=start + timedelta(seconds=1), buyer_is_maker=True,
        )
        for index in range(14):
            spec = PassiveMeasurementSpec(
                observation_id=f"cohort-{index:02d}", symbol="BTCUSDT", side=Side.LONG,
                requested_quantity=5, limit_price=99.9, accepted_at=start, deadline=deadline,
                decision_book=original, context_key=context, taker_fee_rate=_TAKER_FEE_RATE,
                maker_fee_rate=0.0002, latency_adverse_move_bps=_LATENCY_ADVERSE_MOVE_BPS,
            )
            assert store.open(spec, available_at=start)
            assert store.advance(
                spec.observation_id, 0, (trade,) if index < 7 else (), deadline,
                completion if index < 7 else thin, available_at=deadline,
            )
        cohort = store.sample_cohort(context, NOW)
        assert len(cohort.samples) == 7
        assert cohort.unmeasured_observation_ids == tuple(f"cohort-{index:02d}" for index in range(7, 14))
        assert store.samples(context, NOW) == ()
        inputs = pipeline._entry_cost_inputs(harness.intent, 0.0, NOW)
        assert inputs.statistics is None
        assert inputs.unmeasured_reason == "passive_measurement_cohort_incomplete=7"

        report = pipeline.run_once(NOW)

        assert report.intent_errors == () and report.filled == 1 and report.resting == 0
        with sqlite3.connect(harness.path) as connection:
            kind, basis = connection.execute(
                "SELECT order_kind, execution_cost_basis FROM execution_order_facts "
                "WHERE client_order_id = ?", (harness.client_order_id,),
            ).fetchone()
        assert kind == "market"
        assert "passive_measurement_cohort_incomplete=7" in basis
        assert "expected_maker_cost_bps=unmeasured" in basis
    finally:
        store.close()
