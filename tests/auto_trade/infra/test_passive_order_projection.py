"""maker 캠페인 슬라이스 C1: durable passive(maker) 주문 projection — store 계약 잠금.

설계 SSOT = 01_flow_V3/07_execute/MAKER_WIRING_DESIGN.md §③. 이 평면은 큐 상태의 진실만
소유한다(체결 사실 축은 execution_events/projections 불변 — 이중화 금지). 잠금 대상:
accept 멱등/divergent 거부 · advance CAS·단조 가드(체결/cursor/coverage 역행 거부) ·
row ↔ PassiveTapeState 무손실 왕복(crash-restart 동일 cursor 전진) · 취소는 working 에서만.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.execute.queue_model import PassiveTapeState
from auto_trade.infra.effect_store import SqliteEffectStore
from auto_trade.strategy.models import Side

NOW = datetime(2026, 8, 5, 12, 0, tzinfo=timezone.utc)
COID = "entry-mkr-1"


def _store(tmp_path) -> SqliteEffectStore:
    return SqliteEffectStore(tmp_path / "effects.db")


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
