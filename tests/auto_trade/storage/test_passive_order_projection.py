"""maker 캠페인 슬라이스 C1: durable passive(maker) 주문 projection — store 계약 잠금.

설계 SSOT = 01_flow_V3/07_execute/MAKER_WIRING_DESIGN.md §③. 이 평면은 큐 상태의 진실만
소유한다(체결 사실 축은 execution_events/projections 불변 — 이중화 금지). 잠금 대상:
accept 멱등/divergent 거부 · advance CAS·단조 가드(체결/cursor/coverage 역행 거부) ·
row ↔ PassiveTapeState 무손실 왕복(crash-restart 동일 cursor 전진) · 취소는 working 에서만.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.execution.queue_model import PassiveTapeState
from auto_trade.storage.effect_store import SqliteEffectStore
from auto_trade.strategies.models import Side

NOW = datetime(2026, 8, 5, 12, 0, tzinfo=timezone.utc)
COID = "entry-mkr-1"
#: S12 조인 테스트가 원장 행을 직접 넣을 때 쓰는 store 경로(테스트별로 세팅).
_DB = None


def _store(tmp_path) -> SqliteEffectStore:
    return SqliteEffectStore(tmp_path / "effects.db", knowledge_clock=lambda: NOW)


def _fresh_state(queue: float = 5.0) -> PassiveTapeState:
    return PassiveTapeState(
        effective_queue_remaining=queue, filled_quantity=0.0,
        worst_markout_bps=None, last_aggregate_id=None, last_event_time=None,
    )


def _accept(store, **overrides) -> bool:
    kwargs = dict(
        client_order_id=COID, symbol="BTCUSDT", side=Side.LONG,
        requested_quantity=2.0, limit_price=100.0,
        accepted_at=NOW, deadline=NOW + timedelta(minutes=5),
        book_frame_id="frame-1", state=_fresh_state(),
    )
    kwargs.update(overrides)
    return store.accept_passive_order(**kwargs)


def test_accept_is_idempotent_and_divergent_replay_is_refused(tmp_path):
    store = _store(tmp_path)
    assert _accept(store) is True
    assert _accept(store) is False  # 같은 payload 재시도 = no-op
    with pytest.raises(ValueError, match="diverges"):
        _accept(store, limit_price=101.0)  # crash-replay 분기 = 거부
    row = store.read_passive_order(COID)
    assert row.limit_price == 100.0 and row.working is True and row.version == 0


def test_accept_requires_a_fresh_pre_tape_state(tmp_path):
    store = _store(tmp_path)
    progressed = PassiveTapeState(
        effective_queue_remaining=1.0, filled_quantity=0.5,
        worst_markout_bps=None, last_aggregate_id=10, last_event_time=NOW,
    )
    with pytest.raises(ValueError, match="fresh"):
        _accept(store, state=progressed)


def test_advance_round_trips_the_tape_state_losslessly(tmp_path):
    """crash-restart 계약: row → PassiveTapeState 가 무손실이라 같은 cursor 에서 전진."""
    store = _store(tmp_path)
    _accept(store)
    advanced = PassiveTapeState(
        effective_queue_remaining=1.0, filled_quantity=1.5,
        worst_markout_bps=-42.5, last_aggregate_id=17,
        last_event_time=NOW + timedelta(seconds=9),
    )
    assert store.advance_passive_order(
        COID, state=advanced, coverage_as_of=NOW + timedelta(seconds=10),
        expected_version=0,
    ) is True
    row = store.read_passive_order(COID)
    assert row.state == advanced  # 무손실 왕복
    assert row.version == 1 and row.working is True
    assert store.working_passive_symbols() == frozenset({"BTCUSDT"})


def test_advance_cas_mismatch_returns_false_without_mutation(tmp_path):
    store = _store(tmp_path)
    _accept(store)
    ok = store.advance_passive_order(
        COID, state=_fresh_state(4.0), coverage_as_of=NOW + timedelta(seconds=5),
        expected_version=7,  # 낡은 버전
    )
    assert ok is False
    assert store.read_passive_order(COID).version == 0


@pytest.mark.parametrize(
    "mutation, message",
    [
        (dict(filled=0.5, cursor=17, regress="fill"), "cannot regress"),
        (dict(filled=2.0, cursor=10, regress="cursor"), "cannot regress"),
    ],
)
def test_advance_monotonic_guards(tmp_path, mutation, message):
    store = _store(tmp_path)
    _accept(store)
    base = PassiveTapeState(
        effective_queue_remaining=1.0, filled_quantity=1.0,
        worst_markout_bps=None, last_aggregate_id=15,
        last_event_time=NOW + timedelta(seconds=5),
    )
    assert store.advance_passive_order(
        COID, state=base, coverage_as_of=NOW + timedelta(seconds=6), expected_version=0
    )
    bad = PassiveTapeState(
        effective_queue_remaining=1.0,
        filled_quantity=mutation["filled"],
        worst_markout_bps=None,
        last_aggregate_id=mutation["cursor"],
        last_event_time=NOW + timedelta(seconds=7),
    )
    with pytest.raises(ValueError, match=message):
        store.advance_passive_order(
            COID, state=bad, coverage_as_of=NOW + timedelta(seconds=8),
            expected_version=1,
        )


def test_coverage_watermark_cannot_regress(tmp_path):
    store = _store(tmp_path)
    _accept(store)
    assert store.advance_passive_order(
        COID, state=_fresh_state(5.0), coverage_as_of=NOW + timedelta(seconds=30),
        expected_version=0,
    )
    with pytest.raises(ValueError, match="coverage"):
        store.advance_passive_order(
            COID, state=_fresh_state(5.0), coverage_as_of=NOW + timedelta(seconds=10),
            expected_version=1,
        )


def test_terminal_advance_closes_working_and_blocks_further_advance(tmp_path):
    store = _store(tmp_path)
    _accept(store)
    full = PassiveTapeState(
        effective_queue_remaining=0.0, filled_quantity=2.0,
        worst_markout_bps=-10.0, last_aggregate_id=20,
        last_event_time=NOW + timedelta(seconds=20),
    )
    assert store.advance_passive_order(
        COID, state=full, coverage_as_of=NOW + timedelta(seconds=21),
        expected_version=0, terminal_reason="filled",
    )
    row = store.read_passive_order(COID)
    assert row.working is False and row.terminal_reason == "filled"
    assert store.working_passive_symbols() == frozenset()
    with pytest.raises(ValueError, match="terminal"):
        store.advance_passive_order(
            COID, state=full, coverage_as_of=NOW + timedelta(seconds=22),
            expected_version=1,
        )


def test_cancel_only_lands_on_a_working_order_and_needs_a_reason(tmp_path):
    store = _store(tmp_path)
    _accept(store)
    with pytest.raises(ValueError, match="reason"):
        store.cancel_passive_order(COID, reason="  ", expected_version=0, requested_at=NOW)
    assert store.cancel_passive_order(
        COID, reason="kill_latch", expected_version=0, requested_at=NOW
    )
    row = store.read_passive_order(COID)
    assert row.working is False and row.terminal_reason == "canceled:kill_latch"
    # 이미 terminal — 재취소는 CAS 미스로 False
    assert store.cancel_passive_order(
        COID, reason="again", expected_version=1, requested_at=NOW
    ) is False


def test_cancel_waits_for_tape_coverage_through_the_latched_request_instant(tmp_path):
    store = _store(tmp_path)
    _accept(store)
    cancel_at = NOW + timedelta(seconds=5)

    # Last poll covered only acceptance. Cancellation is requested, but the order remains in
    # collector scope and cannot hide a fill from the unobserved five-second interval.
    assert store.cancel_passive_order(
        COID, reason="invalidation", expected_version=0, requested_at=cancel_at
    ) is False
    pending = store.read_passive_order(COID)
    assert pending.working is True
    assert pending.cancel_requested_at == cancel_at
    assert pending.cancel_reason == "invalidation"
    assert pending.version == 1
    assert store.working_passive_symbols() == frozenset({"BTCUSDT"})

    assert store.advance_passive_order(
        COID,
        state=_fresh_state(),
        coverage_as_of=cancel_at,
        expected_version=1,
    )
    covered = store.read_passive_order(COID)
    assert covered.version == 2 and covered.working is True

    # A changed live reason cannot rewrite the durable cancellation decision.
    assert store.cancel_passive_order(
        COID, reason="later_reason", expected_version=2, requested_at=cancel_at
    ) is True
    terminal = store.read_passive_order(COID)
    assert terminal.working is False
    assert terminal.terminal_reason == "canceled:invalidation"


def test_cancel_request_visibility_uses_source_and_seal_and_retry_is_noop(tmp_path, monkeypatch):
    from auto_trade.execution.approval import ApprovalConflict
    from auto_trade.storage.exposure_targets import _assert_runtime_visible

    path = tmp_path / "effects.db"
    clock = [NOW]
    store = SqliteEffectStore(path, knowledge_clock=lambda: clock[0])
    _accept(store)
    clock[0] = NOW + timedelta(seconds=20)
    monkeypatch.setattr(store, "_seal_after_commit", lambda *_: None)
    assert not store.cancel_passive_order(COID, reason="target-reduce", expected_version=0,
                                          requested_at=NOW + timedelta(seconds=5))
    with store._connect() as connection:
        with pytest.raises(ApprovalConflict, match="unsealed"):
            _assert_runtime_visible(connection, clock[0])
        before = tuple(connection.iterdump())
    # An unchanged cancellation cannot manufacture a newer receipt or hit the clock.
    store._knowledge_clock = lambda: pytest.fail("unchanged request sampled the clock")
    assert not store.cancel_passive_order(COID, reason="different", expected_version=1,
                                          requested_at=NOW + timedelta(seconds=30))
    with store._connect() as connection:
        assert tuple(connection.iterdump()) == before
    reopened = SqliteEffectStore(path, knowledge_clock=lambda: NOW + timedelta(seconds=25))
    assert reopened.read_effect_transitions(as_of=NOW + timedelta(seconds=25))
    with reopened._connect() as connection:
        with pytest.raises(ApprovalConflict, match="newer|future"):
            _assert_runtime_visible(connection, NOW + timedelta(seconds=21))
        _assert_runtime_visible(connection, NOW + timedelta(seconds=25))
    pending = reopened.read_passive_order(COID)
    assert pending.working and pending.cancel_requested_at == NOW + timedelta(seconds=5)
    assert pending.state.filled_quantity == 0.0  # request is not an acknowledgement


def test_regressed_cancel_request_rolls_back_latch_and_transition(tmp_path):
    clock = [NOW]
    store = SqliteEffectStore(tmp_path / "effects.db", knowledge_clock=lambda: clock[0])
    _accept(store)
    _accept(store, client_order_id="second-maker")
    clock[0] = NOW + timedelta(seconds=20)
    assert not store.cancel_passive_order(COID, reason="first", expected_version=0,
                                          requested_at=NOW + timedelta(seconds=5))
    with store._connect() as connection:
        before = tuple(connection.iterdump())
    clock[0] = NOW + timedelta(seconds=10)
    with pytest.raises(ValueError, match="regressed"):
        store.cancel_passive_order("second-maker", reason="second", expected_version=0,
                                   requested_at=NOW + timedelta(seconds=6))
    with store._connect() as connection:
        assert tuple(connection.iterdump()) == before
    assert store.read_passive_order("second-maker").cancel_requested_at is None


def test_cancel_latch_survives_additive_migration_and_store_restarts(tmp_path):
    path = tmp_path / "legacy-effects.db"
    store = SqliteEffectStore(path)
    with store._connect() as connection:
        connection.execute(
            "ALTER TABLE passive_order_projections DROP COLUMN cancel_requested_at"
        )
        connection.execute(
            "ALTER TABLE passive_order_projections DROP COLUMN cancel_reason"
        )
    first = SqliteEffectStore(path)  # additive migration restores both nullable columns
    _accept(first)
    cancel_at = NOW + timedelta(seconds=5)
    assert first.cancel_passive_order(
        COID, reason="first", expected_version=0, requested_at=cancel_at
    ) is False

    second = SqliteEffectStore(path)
    pending = second.read_passive_order(COID)
    assert pending.cancel_requested_at == cancel_at and pending.cancel_reason == "first"
    assert second.advance_passive_order(
        COID,
        state=pending.state,
        coverage_as_of=cancel_at,
        expected_version=pending.version,
    )

    third = SqliteEffectStore(path)
    covered = third.read_passive_order(COID)
    assert third.cancel_passive_order(
        COID, reason="changed", expected_version=covered.version, requested_at=cancel_at
    )
    assert third.read_passive_order(COID).terminal_reason == "canceled:first"


def test_read_missing_order_is_none_and_advance_refuses(tmp_path):
    store = _store(tmp_path)
    assert store.read_passive_order("nope") is None
    with pytest.raises(ValueError, match="no passive order"):
        store.advance_passive_order(
            "nope", state=_fresh_state(), coverage_as_of=NOW, expected_version=0
        )


# ── 슬라이스 E: collector 소비 표면 (working 전수·coverage conflict 동결) ──────────────


def test_working_passive_orders_returns_only_working_rows_in_accept_order(tmp_path):
    store = _store(tmp_path)
    _accept(store)
    _accept(
        store, client_order_id="entry-mkr-2", symbol="ETHUSDT",
        accepted_at=NOW + timedelta(seconds=1),
    )
    rows = store.working_passive_orders()
    assert [r.client_order_id for r in rows] == [COID, "entry-mkr-2"]
    assert all(r.coverage_state == "ok" for r in rows)
    store.cancel_passive_order(COID, reason="kill", expected_version=0, requested_at=NOW)
    assert [r.client_order_id for r in store.working_passive_orders()] == ["entry-mkr-2"]


def test_coverage_conflict_freezes_the_row_and_surfaces_the_symbol(tmp_path):
    store = _store(tmp_path)
    _accept(store)
    assert store.passive_tape_conflict_symbols() == frozenset()
    assert store.mark_passive_coverage_conflict(
        COID, detail="aggregate tape gap 17 -> 23", expected_version=0
    ) is True
    row = store.read_passive_order(COID)
    assert row.working is True  # 추정 terminal 금지 — 동결이지 종결이 아니다
    assert row.coverage_state.startswith("conflict:")
    assert store.passive_tape_conflict_symbols() == frozenset({"BTCUSDT"})
    # CAS: 낡은 버전으로의 재동결은 False
    assert store.mark_passive_coverage_conflict(
        COID, detail="again", expected_version=0
    ) is False


def test_coverage_conflict_needs_a_working_row(tmp_path):
    store = _store(tmp_path)
    _accept(store)
    store.cancel_passive_order(COID, reason="done", expected_version=0, requested_at=NOW)
    assert store.mark_passive_coverage_conflict(
        COID, detail="late", expected_version=1
    ) is False
    assert store.passive_tape_conflict_symbols() == frozenset()


# ── S12: 총비용 비교의 maker 항 원재료 판독 ────────────────────────────────────────────


def _terminate(store, coid: str, *, filled: float, markout, as_of):
    assert store.advance_passive_order(
        coid,
        state=PassiveTapeState(
            effective_queue_remaining=0.0,
            filled_quantity=filled,
            worst_markout_bps=markout,
            last_aggregate_id=7,
            last_event_time=as_of,
        ),
        coverage_as_of=as_of,
        expected_version=0,
        terminal_reason="expired",
    )


def _insert_taker_fill(store, coid: str, *, price: float, available_at):
    # 폴백 taker 체결의 원장 행. 이 테스트가 잠그는 것은 **조인과 PIT 컷**이므로 회계 축은
    # 최소값으로 두고, 체결 경제의 계약은 test_effect_store / 수명주기 테스트가 소유한다.
    del store  # 행을 직접 넣는다 — store 는 조인 판독만 담당한다.
    with sqlite3.connect(_DB) as connection:
        connection.execute(
            "INSERT INTO shadow_account_fills ("
            "event_id, client_order_id, position_id, action, side, quantity, price, "
            "realized_pnl, fee_quote, initial_risk_cash, allocated_entry_fee_quote, "
            "observed_at, available_at, liquidity_role) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0, 0, 0, ?, ?, 'taker')",
            (
                f"evt-{coid}",
                coid,
                "pos-1",
                "entry",
                "long",
                1.0,
                price,
                available_at.isoformat(),
                available_at.isoformat(),
            ),
        )
        connection.commit()


def test_terminal_passive_rows_are_read_as_cost_comparison_samples(tmp_path):
    global _DB
    _DB = tmp_path / "effects.db"
    store = _store(tmp_path)
    assert _accept(store, client_order_id="a", requested_quantity=2.0) is True
    assert _accept(store, client_order_id="b", requested_quantity=2.0) is True
    _terminate(store, "a", filled=2.0, markout=-6.0, as_of=NOW + timedelta(minutes=1))
    _terminate(store, "b", filled=0.0, markout=None, as_of=NOW + timedelta(minutes=1))
    _insert_taker_fill(store, "b", price=100.2, available_at=NOW + timedelta(minutes=2))

    samples = store.passive_entry_execution_samples(
        "BTCUSDT", as_of=NOW + timedelta(minutes=5)
    )

    assert [sample.client_order_id for sample in samples] == ["a", "b"]
    assert samples[0].filled_quantity == pytest.approx(2.0)
    assert samples[0].worst_markout_bps == pytest.approx(-6.0)
    assert samples[0].fallback_taker_price is None
    assert samples[1].filled_quantity == 0.0
    assert samples[1].fallback_taker_price == pytest.approx(100.2)
    assert samples[1].realized_wait_loss_bps == pytest.approx(20.0)


@pytest.mark.parametrize("offset_hours", [0, 9, -7])
def test_samples_are_point_in_time_bounded(tmp_path, offset_hours):
    global _DB
    _DB = tmp_path / "effects.db"
    store = _store(tmp_path)
    assert _accept(store, client_order_id="a") is True
    _terminate(store, "a", filled=0.0, markout=None, as_of=NOW + timedelta(minutes=3))
    _insert_taker_fill(store, "a", price=100.2, available_at=NOW + timedelta(minutes=4))
    zone = timezone(timedelta(hours=offset_hours))

    # coverage 가 아직 as_of 를 넘지 않은 시점에는 그 행이 존재하지 않는다.
    assert store.passive_entry_execution_samples("BTCUSDT", as_of=NOW.astimezone(zone)) == ()
    # 폴백 체결이 아직 알려지기 전에는 대기손실도 알 수 없다(추정 금지).
    early = store.passive_entry_execution_samples(
        "BTCUSDT", as_of=(NOW + timedelta(minutes=3)).astimezone(zone)
    )
    assert len(early) == 1 and early[0].fallback_taker_price is None
    late = store.passive_entry_execution_samples(
        "BTCUSDT", as_of=(NOW + timedelta(minutes=5)).astimezone(zone)
    )
    assert late[0].fallback_taker_price == pytest.approx(100.2)


def test_working_rows_are_not_samples(tmp_path):
    global _DB
    _DB = tmp_path / "effects.db"
    store = _store(tmp_path)
    assert _accept(store, client_order_id="a") is True
    assert store.passive_entry_execution_samples(
        "BTCUSDT", as_of=NOW + timedelta(minutes=5)
    ) == ()


def test_delayed_terminal_write_cannot_backdate_sample_knowledge(tmp_path):
    learned_at = NOW + timedelta(minutes=10)
    store = SqliteEffectStore(tmp_path / "effects.db", knowledge_clock=lambda: learned_at)
    _accept(store)
    _terminate(store, COID, filled=2.0, markout=-2.0, as_of=NOW + timedelta(minutes=3))
    assert store.passive_entry_execution_samples(
        "BTCUSDT", as_of=NOW + timedelta(minutes=5)
    ) == ()
    assert len(store.passive_entry_execution_samples("BTCUSDT", as_of=learned_at)) == 1


@pytest.mark.parametrize("offset_hours", [9, -7])
def test_fallback_fill_offset_and_microsecond_knowledge_are_respected(tmp_path, offset_hours):
    global _DB
    _DB = tmp_path / "effects.db"
    store = _store(tmp_path)
    _accept(store)
    cutoff = NOW + timedelta(minutes=3)
    _terminate(store, COID, filled=0.0, markout=None, as_of=cutoff)
    visible_at = (cutoff + timedelta(microseconds=1)).astimezone(
        timezone(timedelta(hours=offset_hours))
    )
    _insert_taker_fill(store, COID, price=100.2, available_at=visible_at)
    assert store.passive_entry_execution_samples(
        "BTCUSDT", as_of=cutoff
    )[0].fallback_taker_price is None
    assert store.passive_entry_execution_samples(
        "BTCUSDT", as_of=visible_at
    )[0].fallback_taker_price == 100.2


def test_terminal_knowledge_survives_restart_and_legacy_is_not_backfilled(tmp_path):
    path = tmp_path / "effects.db"
    learned_at = NOW + timedelta(minutes=10)
    store = SqliteEffectStore(path, knowledge_clock=lambda: learned_at)
    _accept(store)
    _terminate(store, COID, filled=2.0, markout=-2.0, as_of=NOW)
    restarted = SqliteEffectStore(path, knowledge_clock=lambda: learned_at + timedelta(days=1))
    assert len(restarted.passive_entry_execution_samples("BTCUSDT", as_of=learned_at)) == 1
    with sqlite3.connect(path) as connection:
        connection.execute("ALTER TABLE passive_order_projections DROP COLUMN terminal_available_at")
    migrated = SqliteEffectStore(path, knowledge_clock=lambda: learned_at)
    assert migrated.read_passive_order(COID).state.filled_quantity == 2.0
    assert migrated.passive_entry_execution_samples(
        "BTCUSDT", as_of=learned_at + timedelta(days=2)
    ) == ()  # Legacy terminal knowledge is unknown; migration does not invent it.


def test_cancel_knowledge_is_recorded_when_terminal_not_when_requested(tmp_path):
    learned_at = NOW + timedelta(minutes=10)
    store = SqliteEffectStore(tmp_path / "effects.db", knowledge_clock=lambda: learned_at)
    _accept(store)
    assert store.cancel_passive_order(COID, reason="done", expected_version=0, requested_at=NOW)
    assert store.passive_entry_execution_samples("BTCUSDT", as_of=NOW) == ()
    assert len(store.passive_entry_execution_samples("BTCUSDT", as_of=learned_at)) == 1


@pytest.mark.parametrize("state", ["recovering:cmd", "resolved:abandon:cmd"])
def test_unresolved_or_abandoned_tape_is_not_measured_cost_evidence(tmp_path, state):
    store = _store(tmp_path)
    _accept(store)
    _terminate(store, COID, filled=2.0, markout=-2.0, as_of=NOW)
    with sqlite3.connect(tmp_path / "effects.db") as connection:
        connection.execute("UPDATE passive_order_projections SET coverage_state = ?", (state,))
    assert store.passive_entry_execution_samples("BTCUSDT", as_of=NOW) == ()


@pytest.mark.parametrize("terminal_path", ["advance", "cancel"])
def test_terminal_sample_uses_the_clock_after_source_commit(tmp_path, monkeypatch, terminal_path):
    clock = [NOW]
    store = SqliteEffectStore(tmp_path / "effects.db", knowledge_clock=lambda: clock[0])
    _accept(store)
    seal = store._seal_after_commit

    def delayed_seal(connection, context):
        assert not connection.in_transaction
        clock[0] = NOW + timedelta(minutes=10)
        seal(connection, context)

    monkeypatch.setattr(store, "_seal_after_commit", delayed_seal)
    if terminal_path == "advance":
        _terminate(store, COID, filled=2.0, markout=-2.0, as_of=NOW)
    else:
        assert store.cancel_passive_order(COID, reason="done", expected_version=0, requested_at=NOW)
    assert store.passive_entry_execution_samples(
        "BTCUSDT", as_of=NOW + timedelta(minutes=5)
    ) == ()
    assert len(store.passive_entry_execution_samples("BTCUSDT", as_of=clock[0])) == 1


@pytest.mark.parametrize("visibility_minutes", [None, 10, 2])
def test_read_only_cost_sample_obeys_fallback_commit_visibility(tmp_path, visibility_minutes):
    global _DB
    _DB = tmp_path / "effects.db"
    store = _store(tmp_path)
    _accept(store)
    _terminate(store, COID, filled=0.0, markout=None, as_of=NOW)
    _insert_taker_fill(store, COID, price=100.2, available_at=NOW + timedelta(minutes=1))
    with sqlite3.connect(_DB) as connection:
        connection.execute(
            "UPDATE shadow_account_fills SET visible_at = ?",
            (None if visibility_minutes is None else
             (NOW + timedelta(minutes=visibility_minutes)).timestamp(),),
        )
    reader = SqliteEffectStore(_DB, read_only=True, initialize=False)
    sample = reader.passive_entry_execution_samples("BTCUSDT", as_of=NOW + timedelta(minutes=5))[0]
    assert sample.fallback_taker_price == (100.2 if visibility_minutes == 2 else None)


def test_terminal_source_clock_blocks_regressed_successor_after_failed_seal(tmp_path):
    store = _store(tmp_path)
    _accept(store)
    _accept(store, client_order_id="second-maker")
    instants = iter((NOW+timedelta(seconds=20), NOW+timedelta(seconds=1)))
    store._knowledge_clock = lambda: next(instants)
    assert store.advance_passive_order(COID, state=_fresh_state(),
        coverage_as_of=NOW+timedelta(seconds=1), expected_version=0, terminal_reason="expired")
    with sqlite3.connect(store._path) as connection:
        assert connection.execute("SELECT terminal_visible_at FROM passive_order_projections WHERE client_order_id=?", (COID,)).fetchone() == (None,)
    store._knowledge_clock = lambda: NOW+timedelta(seconds=5)
    with pytest.raises(ValueError, match="regressed"):
        store.advance_passive_order("second-maker", state=_fresh_state(),
            coverage_as_of=NOW+timedelta(seconds=5), expected_version=0, terminal_reason="expired")
    assert store.read_passive_order("second-maker").working
    assert store.read_passive_order("second-maker").version == 0
    store.close()


def test_unsealed_terminal_after_crash_is_not_backdated_by_recovery(tmp_path, monkeypatch):
    path = tmp_path / "effects.db"
    store = _store(tmp_path)
    _accept(store)
    monkeypatch.setattr(store, "_seal_after_commit", lambda *_: None)
    _terminate(store, COID, filled=2.0, markout=-2.0, as_of=NOW)
    reader = SqliteEffectStore(path, read_only=True, initialize=False)
    later = NOW + timedelta(minutes=10)
    assert reader.passive_entry_execution_samples("BTCUSDT", as_of=later) == ()
    recovered = SqliteEffectStore(path, knowledge_clock=lambda: later)
    assert recovered.passive_entry_execution_samples("BTCUSDT", as_of=NOW) == ()
    assert len(recovered.passive_entry_execution_samples("BTCUSDT", as_of=later)) == 1


def test_visibility_clock_follows_a_competing_writer_commit(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    path = tmp_path / "effects.db"
    clock = [NOW + timedelta(seconds=11)]
    store = SqliteEffectStore(path, knowledge_clock=lambda: clock[0])
    _accept(store)
    attempted_write = Event()
    writer = sqlite3.connect(path, isolation_level=None)
    sealer = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    sealer.row_factory = sqlite3.Row
    sealer.set_trace_callback(
        lambda sql: attempted_write.set()
        if sql.startswith(("BEGIN IMMEDIATE", "UPDATE effect_transitions_v1")) else None
    )
    writer.execute("BEGIN IMMEDIATE")
    writer.execute(
        "UPDATE passive_order_projections SET working=0, terminal_reason='filled', "
        "cumulative_filled_quantity=2, worst_markout_bps=-2, coverage_as_of=?, "
        "terminal_available_at=?, terminal_visible_at=NULL",
        ((NOW + timedelta(seconds=9)).isoformat(), (NOW + timedelta(seconds=10)).isoformat()),
    )
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(store._seal_effect_transition_visibility, sealer)
            try:
                assert attempted_write.wait(5), "sealer did not reach the held write lock"
                clock[0] = NOW + timedelta(seconds=12)
            finally:
                writer.commit()
            future.result(timeout=10)
        reader = SqliteEffectStore(path, read_only=True, initialize=False)
        assert reader.passive_entry_execution_samples(
            "BTCUSDT", as_of=NOW + timedelta(seconds=11.5)
        ) == ()
        assert len(reader.passive_entry_execution_samples("BTCUSDT", as_of=clock[0])) == 1
    finally:
        writer.close()
        sealer.close()
