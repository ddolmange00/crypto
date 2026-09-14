"""Physical source observations survive seal failure, retries and reopening."""
from dataclasses import replace
from datetime import timedelta
import sqlite3

import pytest

from auto_trade.storage.observation_snapshots import SqliteObservationSnapshotStore
from auto_trade.storage.scenario_store import SqliteScenarioStore, read_entry_evidence
from auto_trade.market_data.market_view import build_market_evidence_state
from auto_trade.setup.materializer import build_hypothesis_set
from tests.auto_trade.storage.test_observation_snapshots import _record
from tests.auto_trade.storage.test_entry_evidence import birth, _apply
from tests.auto_trade.storage.test_scenario_store import declaration_case, WRITE_SKIPPED_PROGRESS
from tests.auto_trade.market_data.test_market_evidence import NOW, snapshot
from tests.auto_trade.setup.test_hypothesis_set import market, opinions


def _dump(path):
    with sqlite3.connect(path) as connection:
        return tuple(connection.iterdump())


@pytest.fixture(params=["snapshot", "market", "hypothesis"])
def family(request, tmp_path):
    kind = request.param
    path = tmp_path / (kind + ".db")
    clock = [NOW]
    if kind == "hypothesis":
        cls = SqliteScenarioStore
        table, scope, visible = "hypothesis_sets", "hypothesis_sets", "visible_at_us"
        first = build_hypothesis_set(market(), opinions(), previous=(), decision_at=NOW)
        second = tuple(replace(item, state="watching", weight=None) for item in first)
        write = lambda store, newer=False: store.record_hypotheses(
            "BTCUSDT", second if newer else first, as_of=NOW, previous=first if newer else ())
        read = lambda store, cutoff: store.read_hypotheses("BTCUSDT", as_of=cutoff)
    else:
        cls = SqliteObservationSnapshotStore
        scope, visible = "observation_snapshots", "visible_at"
        if kind == "snapshot":
            table = "observation_snapshots"
            write = lambda store, newer=False: _record(store, observed_at=NOW, captured_at=NOW,
                frame_id="revision" if newer else "original")
            read = lambda store, cutoff: store.latest("BTCUSDT", as_of=cutoff)
        else:
            table = "market_evidence_states"
            first = build_market_evidence_state(snapshot(), None, decision_at=NOW)
            second = replace(first, regime="range", previous_state_digest=first.digest,
                             transition_reason="source_revised")
            write = lambda store, newer=False: store.record_market_evidence(second if newer else first)
            read = lambda store, cutoff: store.latest_market_evidence("BTCUSDT", as_of=cutoff)
    store = cls(path, knowledge_clock=lambda: clock[0])
    yield kind, path, clock, cls, store, table, scope, visible, write, read
    store.close()


def test_public_source_regression_cannot_publish_descendant_and_reopens(family):
    kind, path, clock, cls, store, table, scope, visible, write, read = family
    source_time = NOW + timedelta(seconds=20)
    calls = iter((source_time, NOW))
    store._knowledge_clock = lambda: next(calls)
    if kind == "hypothesis":
        with pytest.raises(ValueError, match="regressed"):
            write(store)
    else:
        assert write(store)  # Post-commit seal failure does not falsify source success.
    with sqlite3.connect(path) as connection:
        assert connection.execute(f"SELECT {visible} FROM {table}").fetchall() == [(None,)]
        assert connection.execute("SELECT last_observed FROM visibility_clocks_v1 WHERE scope=?",
                                  (scope,)).fetchone() == (source_time.timestamp(),)
    cutoff = NOW + timedelta(seconds=5)
    assert not read(store, cutoff)
    store._knowledge_clock = lambda: cutoff
    before = _dump(path)
    with pytest.raises(ValueError, match="regressed"):
        write(store, True)
    assert _dump(path) == before
    assert not read(store, cutoff)
    store.close()
    recovered = cls(path, knowledge_clock=lambda: source_time + timedelta(seconds=2))
    try:
        assert not read(recovered, cutoff)
        assert not read(recovered, source_time)
        assert read(recovered, source_time + timedelta(seconds=2))
        recovered._knowledge_clock = lambda: cutoff
        before = _dump(path)
        with pytest.raises(ValueError, match="regressed"):
            write(recovered, True)
        assert _dump(path) == before
        assert not read(recovered, cutoff)
    finally:
        recovered.close()


def test_sealed_exact_retry_never_resamples_clock_or_mutates_database(family):
    _, path, _, _, store, _, _, _, write, _ = family
    assert write(store)
    before = _dump(path)
    def forbidden_clock():
        raise AssertionError("exact retry must not sample a new physical clock")
    store._knowledge_clock = forbidden_clock
    assert write(store) is False
    assert _dump(path) == before  # Includes sqlite_sequence, not just source rows.


def test_source_insert_failure_rolls_back_physical_fence_with_source(family):
    _, path, _, _, store, table, _, _, write, read = family
    with sqlite3.connect(path) as connection:
        connection.execute(f"CREATE TRIGGER fail_source BEFORE INSERT ON {table} "
                           "BEGIN SELECT RAISE(ABORT,'source insert failed'); END")
    store._knowledge_clock = lambda: NOW + timedelta(seconds=20)
    before = _dump(path)
    with pytest.raises(sqlite3.IntegrityError, match="source insert failed"):
        write(store)
    assert _dump(path) == before
    with sqlite3.connect(path) as connection:
        connection.execute("DROP TRIGGER fail_source")
    store._knowledge_clock = lambda: NOW + timedelta(seconds=5)
    assert write(store)
    assert read(store, NOW + timedelta(seconds=5))


def test_source_event_floor_does_not_poison_physical_clock(tmp_path):
    clock = [NOW]
    store = SqliteObservationSnapshotStore(tmp_path / "future.db", knowledge_clock=lambda: clock[0])
    future = NOW + timedelta(seconds=100)
    try:
        assert _record(store, observed_at=future, captured_at=future, frame_id="future")
        with sqlite3.connect(store._path) as connection:
            assert connection.execute("SELECT last_observed FROM visibility_clocks_v1").fetchall() == [(NOW.timestamp(),)]
        clock[0] = NOW + timedelta(seconds=1)
        assert _record(store, observed_at=NOW, captured_at=NOW, frame_id="present")
        assert store.latest("BTCUSDT", as_of=clock[0]).frame_id == "present"
    finally:
        store.close()


def test_entry_evidence_source_clock_is_durable_before_seal_and_after_reopen(birth):
    store, path, clock, _, intent, _, _ = birth
    recorded = clock[0]
    calls = iter((recorded, recorded - timedelta(seconds=1)))
    store._knowledge_clock = lambda: next(calls)
    assert _apply(birth)
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT last_observed FROM visibility_clocks_v1 WHERE scope='entry_evidence'").fetchone() == (recorded.timestamp(),)
    assert read_entry_evidence(path, intent.intent_id, as_of=recorded) is None
    store.close()
    present = recorded + timedelta(seconds=2)
    recovered = SqliteScenarioStore(path, knowledge_clock=lambda: present)
    try:
        assert recovered.seal_entry_evidence(intent.intent_id)
        assert read_entry_evidence(path, intent.intent_id, as_of=recorded) is None
        assert read_entry_evidence(path, intent.intent_id, as_of=present)
        before = _dump(path)
        recovered._knowledge_clock = lambda: (_ for _ in ()).throw(AssertionError("sealed retry clock"))
        assert recovered.seal_entry_evidence(intent.intent_id)
        assert _dump(path) == before
    finally:
        recovered.close()


def test_declaration_source_clock_is_durable_and_reopen_seals_at_present(declaration_case):
    store, original, proposed, clock = declaration_case
    recorded = clock[0]
    calls = iter((recorded, recorded - timedelta(seconds=1)))
    store._knowledge_clock = lambda: next(calls)
    assert store.write_candidate(proposed) == WRITE_SKIPPED_PROGRESS
    with sqlite3.connect(store._path) as connection:
        assert connection.execute("SELECT last_observed FROM visibility_clocks_v1 WHERE scope='entry_declaration_withdrawals'").fetchone() == (recorded.timestamp(),)
    assert store.read_entry_declaration_denial(original.scenario_id, decision_as_of=recorded) == "entry_declaration_unsealed"
    store.close()
    present = recorded + timedelta(seconds=2)
    recovered = SqliteScenarioStore(store._path, knowledge_clock=lambda: present)
    try:
        assert recovered.read_entry_declaration_denial(original.scenario_id, decision_as_of=recorded) == "entry_declaration_clock_stale"
        assert recovered.read_entry_declaration_denial(original.scenario_id, decision_as_of=present) == "intent_semantic_stale"
        before = _dump(store._path)
        recovered._knowledge_clock = lambda: (_ for _ in ()).throw(AssertionError("sealed retry clock"))
        assert recovered.write_candidate(proposed) == WRITE_SKIPPED_PROGRESS
        assert _dump(store._path) == before
    finally:
        recovered.close()


def _effect_entry(tmp_path, *, source_ahead=False):
    from auto_trade.execution_costs import RoundTripCostRates
    from auto_trade.execution.lifecycle import ExecutionEvent, ExecutionStatus
    from auto_trade.storage.effect_store import SqliteEffectStore
    from auto_trade.storage.ownership import SqliteOwnershipStore
    from auto_trade.setup.models import TradeCampaignSpec
    from tests.auto_trade.execution.test_models_approval import NOW as at, _order, _context
    from tests.auto_trade.storage.test_effect_store import _ready_authority

    order, decision = _order()
    clock = [at]
    store = SqliteEffectStore(tmp_path / "effect.db", knowledge_clock=lambda: clock[0])
    store.prepare(order, decision.reservation, campaign_spec=TradeCampaignSpec(
        "clock-campaign", order.symbol, "clock-root", order.approved_at,
        decision.reservation.group_risk_cap_cash, order.policy_version, "clock-state"),
        campaign_cost_rates=RoundTripCostRates(.0005, .0001),
        campaign_unpaid_entry_book_quote=0.0)
    _ready_authority(store, order)
    lease = SqliteOwnershipStore(store._path).acquire("effect-outbox", "clock-audit", at, timedelta(days=2))
    assert store.claim(order, _context(decision), lease).acquired
    event = ExecutionEvent(event_id="clock-entry", client_order_id=order.client_order_id,
        exchange_order_id="clock-entry", status=ExecutionStatus.FILLED,
        cumulative_filled_quantity=order.quantity, average_fill_price=order.reference_price,
        source_sequence=1, observed_at=at+timedelta(seconds=1), available_at=at+timedelta(seconds=1))
    seal = store._seal_after_commit
    if source_ahead:
        clock[0] = at+timedelta(seconds=20)
        def regressed_seal(connection, context):
            clock[0] = at+timedelta(seconds=1)
            return seal(connection, context)
        store._seal_after_commit = regressed_seal
    else:
        clock[0] = at+timedelta(seconds=1)
    try:
        projection = store.record_execution(event, lease)
    finally:
        store._seal_after_commit = seal
    parent, = store.read_shadow_account().open_positions
    return store, clock, at, order, lease, projection, parent, event


def test_effect_clock_rejects_descendant_at_prepare_and_reopen_keeps_past_empty(tmp_path):
    from auto_trade.storage.effect_store import SqliteEffectStore
    from tests.auto_trade.storage.test_effect_store import _active_stop

    store, clock, at, order, lease, projection, _, _ = _effect_entry(tmp_path, source_ahead=True)
    try:
        clock[0] = at+timedelta(seconds=2)
        before = _dump(store._path)
        with pytest.raises(ValueError, match="regressed"):
            _active_stop(store, order, projection, lease)
        assert _dump(store._path) == before
        cutoff = at+timedelta(seconds=5)
        campaign, = store.read_trade_campaigns(as_of=cutoff)
        assert campaign["layers"][0]["fill_ids"] == []
        assert campaign["layers"][0]["open_qty"] == 0
        with sqlite3.connect(store._path) as connection:
            assert connection.execute("SELECT visible_at FROM shadow_account_fills").fetchall() == [(None,)]
        store.close()
        recovered = SqliteEffectStore(store._path, knowledge_clock=lambda: at+timedelta(seconds=25))
        try:
            recovered.read_shadow_fills(as_of=at+timedelta(seconds=25))
            past, = recovered.read_trade_campaigns(as_of=cutoff)
            assert past["layers"][0]["fill_ids"] == []
            assert past["layers"][0]["open_qty"] == 0
            present, = recovered.read_trade_campaigns(as_of=at+timedelta(seconds=25))
            assert present["layers"][0]["open_qty"] == order.quantity
        finally:
            recovered.close()
    finally:
        store.close()


@pytest.fixture
def effect_funding_case(tmp_path):
    from auto_trade.execution.lifecycle import ExecutionEvent, ExecutionStatus
    from auto_trade.market_data.models import FundingSettlementFact
    from tests.auto_trade.storage.test_effect_store import _active_stop

    store, clock, at, order, lease, projection, parent, _ = _effect_entry(tmp_path)
    clock[0] = at+timedelta(seconds=2)
    stop = _active_stop(store, order, projection, lease)
    settled = at+timedelta(hours=8)
    def fact(amount):
        return FundingSettlementFact(settlement_at=settled, available_at=settled,
            funding_rate=-amount/(parent.quantity*parent.average_entry_price), mark_price=parent.average_entry_price)
    close = ExecutionEvent(event_id="clock-close", client_order_id=stop.client_order_id,
        exchange_order_id=f"exchange:{stop.client_order_id}", status=ExecutionStatus.FILLED,
        cumulative_filled_quantity=parent.quantity, average_fill_price=parent.average_entry_price,
        source_sequence=2, observed_at=settled-timedelta(seconds=1), available_at=settled+timedelta(seconds=2))
    yield store, clock, parent, lease, settled, fact, close
    store.close()


@pytest.mark.parametrize("amount", [-3., 3.])
def test_correction_duplicate_and_reopen_preserve_exact_physical_cash(effect_funding_case, amount):
    from auto_trade.storage.effect_store import SqliteEffectStore

    store, clock, parent, lease, settled, fact, close = effect_funding_case
    clock[0] = settled
    assert store.accrue_exact_position_funding(parent.position_id, settlements=(fact(amount),), now=settled) == pytest.approx(amount)
    historical = store.read_trade_campaigns(as_of=settled)
    clock[0] = close.available_at
    store.record_execution(close, lease)
    account = store.read_shadow_account()
    expected = account.realized_pnl-account.fees_paid+account.funding_pnl
    assert account.funding_pnl == pytest.approx(0.)
    current, = store.read_trade_campaigns(as_of=clock[0])
    assert current["cumulative_net_cash"] == pytest.approx(expected)
    assert store.read_trade_campaigns(as_of=settled) == historical
    with sqlite3.connect(store._path) as connection:
        correction = connection.execute("SELECT event_key,signed_funding_cash FROM campaign_cash_events_v1 "
            "WHERE event_key LIKE 'funding-close-correction:%'").fetchall()
        assert correction == [("funding-close-correction:clock-close", -amount)]
    before = _dump(store._path)
    store.record_execution(close, lease)
    assert _dump(store._path) == before
    path, present = store._path, clock[0]
    store.close()
    recovered = SqliteEffectStore(path, knowledge_clock=lambda: present+timedelta(seconds=1))
    try:
        before = _dump(path)
        recovered.record_execution(close, lease)
        assert _dump(path) == before
        assert recovered.read_trade_campaigns(as_of=present) == (current,)
        assert recovered.read_trade_campaigns(as_of=settled) == historical
    finally:
        recovered.close()


def test_effect_seal_failure_preserves_committed_source_clock_without_visibility(effect_funding_case):
    store, clock, parent, _, at, fact, _ = effect_funding_case
    clock[0] = at
    before = store.read_trade_campaigns(as_of=at)
    with sqlite3.connect(store._path) as connection:
        connection.execute("CREATE TRIGGER fail_seal BEFORE UPDATE OF visible_at ON campaign_cash_events_v1 "
            "WHEN OLD.visible_at IS NULL BEGIN SELECT RAISE(ABORT,'seal failed'); END")
    assert store.accrue_exact_position_funding(parent.position_id, settlements=(fact(-3.),), now=at) == pytest.approx(-3.)
    with sqlite3.connect(store._path) as connection:
        assert connection.execute("SELECT last_observed FROM visibility_clocks_v1 WHERE scope='effect_store'").fetchone() == (at.timestamp(),)
        assert connection.execute("SELECT visible_at FROM shadow_funding_settlements").fetchall() == [(None,)]
        assert connection.execute("SELECT visible_at FROM campaign_cash_events_v1 ORDER BY sequence DESC LIMIT 1").fetchone() == (None,)
        assert connection.execute("SELECT funding_pnl FROM shadow_account_state").fetchone() == (-3.,)
        connection.execute("DROP TRIGGER fail_seal")
    assert store.read_trade_campaigns(as_of=at) == before
    clock[0] = at+timedelta(seconds=2)
    store.read_shadow_fills(as_of=clock[0])
    assert store.read_trade_campaigns(as_of=at) == before
    current, = store.read_trade_campaigns(as_of=clock[0])
    assert current["cumulative_net_cash"] == pytest.approx(before[0]["cumulative_net_cash"]-3.)


def test_correction_insert_failure_rolls_back_account_close_and_physical_fence(effect_funding_case):
    store, clock, parent, lease, settled, fact, close = effect_funding_case
    clock[0] = settled
    store.accrue_exact_position_funding(parent.position_id, settlements=(fact(3.),), now=settled)
    with sqlite3.connect(store._path) as connection:
        connection.execute("CREATE TRIGGER fail_correction BEFORE INSERT ON campaign_cash_events_v1 "
            "WHEN NEW.event_key LIKE 'funding-close-correction:%' BEGIN SELECT RAISE(ABORT,'correction failed'); END")
    clock[0] = close.available_at
    before = _dump(store._path)
    with pytest.raises(sqlite3.IntegrityError, match="correction failed"):
        store.record_execution(close, lease)
    assert _dump(store._path) == before
    assert len(store.read_shadow_account().open_positions) == 1


def test_exact_effect_retries_do_not_reenter_source_clock_or_advance_fence(effect_funding_case, monkeypatch):
    store, clock, parent, lease, settled, fact, close = effect_funding_case
    clock[0] = settled
    store.accrue_exact_position_funding(parent.position_id, settlements=(fact(3.),), now=settled)
    before = _dump(store._path)
    def forbidden_source(*args):
        raise AssertionError("exact retry entered source attestation")
    monkeypatch.setattr(store, "_source_write_clock", forbidden_source)
    clock[0] = settled-timedelta(seconds=1)
    assert store.accrue_exact_position_funding(parent.position_id, settlements=(fact(3.),), now=settled) == 0.
    assert _dump(store._path) == before


def test_effect_correction_replay_calls_only_existing_seal_clock(effect_funding_case, monkeypatch):
    store, clock, parent, lease, settled, fact, close = effect_funding_case
    clock[0] = settled
    store.accrue_exact_position_funding(parent.position_id, settlements=(fact(3.),), now=settled)
    clock[0] = close.available_at
    store.record_execution(close, lease)
    before = _dump(store._path)
    calls = []
    def retry_clock():
        calls.append("seal")
        return settled  # Earlier than the correction's durable source observation.
    def forbidden_source(*args):
        raise AssertionError("correction replay attempted new source attestation")
    monkeypatch.setattr(store, "_knowledge_clock", retry_clock)
    monkeypatch.setattr(store, "_source_write_clock", forbidden_source)
    store.record_execution(close, lease)
    assert calls == ["seal"]
    assert _dump(store._path) == before
