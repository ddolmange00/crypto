# -*- coding: utf-8 -*-
"""B7+B3-① — close-reason lineage: builder derivation, facts→fill copy, cohort exclusion, judge API.

The one column that lets (a) the calibration cohort separate SIGNAL exits from SYSTEM events
(a kill flatten closes winners and losers on an operational trigger — folding it poisons the
cell the graduation gate reads), and (b) the scan judge "1차 실패" for the Al Brooks
second-entry read. Built on the REAL store flow (수제 픽스처 착시 방지 — ledger helpers).
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from auto_trade.storage.effect_store import SqliteEffectStore
from auto_trade.market_data.models import FundingScheduleFact
from tests.auto_trade.storage.test_shadow_account_ledger import (
    NOW,
    _claim_entry,
    _entry_order_qty_10,
    _fill,
    _lease,
    _position_id,
    _protective_close,
)


def _open_long(tmp_path, name: str):
    path = tmp_path / name
    store = SqliteEffectStore(path, shadow_fee_rate=0.0, knowledge_clock=lambda: NOW)
    entry_order, decision = _entry_order_qty_10(f"cr-entry-{name}")
    store.prepare(entry_order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, entry_order, decision, lease)
    projection = store.record_execution(
        _fill(entry_order, event_id=f"cr-entry-fill-{name}", price=100.0), lease
    )
    return store, lease, entry_order, projection


def _close_full(store, lease, entry_order, projection, *, price: float, reason: str, name: str):
    from datetime import timedelta as _td

    from auto_trade.execution.models import (
        ManagementApproval,
        OrderAction,
        PositionRef,
        build_reduce_order,
    )

    approval = ManagementApproval(
        management_approval_id=f"cr-close-{name}",
        position_ref=PositionRef(
            scenario_id=entry_order.scenario_id,
            leg_id=entry_order.leg_id,
            symbol=entry_order.symbol,
            side=entry_order.side,
        ),
        action=OrderAction.REDUCE,
        quantity=projection.cumulative_filled_quantity,
        close_position=True,
        stop_price=None,
        take_profit_price=None,
        issued_at=NOW,
        expires_at=NOW + _td(minutes=5),
    )
    reduce_order = build_reduce_order(
        approval,
        projection,
        client_order_id=f"cr-close-{name}",
        close_reason=reason,
    )
    store.prepare_management(reduce_order)
    store.record_execution(
        _fill(reduce_order, event_id=f"cr-close-fill-{name}", price=price, sequence=2),
        lease,
        funding_schedule=FundingScheduleFact(
            interval_hours=8,
            anchor_settlement_at=NOW + timedelta(hours=8),
            available_at=NOW,
        ),
        funding_schedule_checked=True,
    )


def _close_fills(store):
    return tuple(
        fill
        for fill in store.read_shadow_fills(as_of=NOW + timedelta(days=1))
        if fill.close_reason is not None
    )


def test_close_reason_travels_order_facts_to_the_close_fill(tmp_path) -> None:
    store, lease, entry_order, projection = _open_long(tmp_path, "lineage.sqlite3")
    _close_full(
        store, lease, entry_order, projection, price=90.0, reason="kill_flatten", name="l1"
    )

    closes = _close_fills(store)
    assert len(closes) == 1
    assert closes[0].close_reason == "kill_flatten"
    assert closes[0].net_r is not None and closes[0].net_r < 0
    # the entry fill carries NO close lineage
    entries = tuple(
        fill
        for fill in store.read_shadow_fills(as_of=NOW + timedelta(days=1))
        if fill.close_reason is None
    )
    assert len(entries) == 1


def test_calibration_excludes_kill_flatten_but_keeps_signal_closes(tmp_path) -> None:
    from auto_trade.research.learn.calibration import SqliteCalibrationStore

    killed_store, lease, entry, projection = _open_long(tmp_path, "killed.sqlite3")
    _close_full(killed_store, lease, entry, projection, price=90.0, reason="kill_flatten", name="k")
    killed = SqliteCalibrationStore(tmp_path / "cal-killed.sqlite3")
    assert killed.refresh_from_shadow_fills(killed_store, as_of=NOW + timedelta(days=1)) == 0

    signal_store, lease2, entry2, projection2 = _open_long(tmp_path, "signal.sqlite3")
    _close_full(
        signal_store, lease2, entry2, projection2,
        price=90.0, reason="manage:signal_decay", name="s",
    )
    signal = SqliteCalibrationStore(tmp_path / "cal-signal.sqlite3")
    assert signal.refresh_from_shadow_fills(signal_store, as_of=NOW + timedelta(days=1)) == 1


def test_recent_protective_loss_close_judges_reason_side_symbol_and_window(tmp_path) -> None:
    store, lease, entry, projection = _open_long(tmp_path, "judge.sqlite3")
    _close_full(
        store, lease, entry, projection, price=90.0, reason="protective_stop", name="j"
    )
    observed = _close_fills(store)[0].observed_at

    assert store.recent_protective_loss_close(
        "BTCUSDT", "long", since=observed - timedelta(minutes=5), as_of=observed
    )
    assert not store.recent_protective_loss_close(
        "BTCUSDT", "short", since=observed - timedelta(minutes=5), as_of=observed
    )
    assert not store.recent_protective_loss_close(
        "ETHUSDT", "long", since=observed - timedelta(minutes=5), as_of=observed
    )
    assert not store.recent_protective_loss_close(
        "BTCUSDT",
        "long",
        since=observed - timedelta(minutes=10),
        as_of=observed - timedelta(seconds=1),
    )


def test_a_winning_stop_or_a_managed_close_is_not_a_first_failure(tmp_path) -> None:
    # profit-side protective close (price above entry) -> net_r > 0 -> not a failure
    store, lease, entry, projection = _open_long(tmp_path, "win.sqlite3")
    _close_full(
        store, lease, entry, projection, price=120.0, reason="protective_stop", name="w"
    )
    observed = _close_fills(store)[0].observed_at
    assert not store.recent_protective_loss_close(
        "BTCUSDT", "long", since=observed - timedelta(minutes=5), as_of=observed
    )

    # a losing MANAGED close is a judgment, not a stop-out failure
    store2, lease2, entry2, projection2 = _open_long(tmp_path, "managed.sqlite3")
    _close_full(
        store2, lease2, entry2, projection2,
        price=90.0, reason="manage:time_budget_exhausted", name="m",
    )
    observed2 = _close_fills(store2)[0].observed_at
    assert not store2.recent_protective_loss_close(
        "BTCUSDT", "long", since=observed2 - timedelta(minutes=5), as_of=observed2
    )


def test_protective_builder_derives_stop_and_tp_reasons(tmp_path) -> None:
    from tests.auto_trade.storage.test_shadow_account_ledger import _take_profit_close

    store, lease, entry, projection = _open_long(tmp_path, "derive.sqlite3")
    stop_order = _protective_close(entry, projection, stop_price=95.0)
    assert stop_order.close_reason == "protective_stop"
    tp_order = _take_profit_close(entry, projection, take_profit_price=120.0)
    assert tp_order.close_reason == "take_profit"


def test_migration_backfill_stays_under_its_own_column_guard(tmp_path) -> None:
    # grok REFUTE S1 lock: adding the close_reason column must NOT re-run the order_quantity
    # backfill — a displaced UPDATE rewrote every row from projections on first boot and failed
    # outright on an orphan facts row.
    import sqlite3 as _sql

    store, lease, entry, projection = _open_long(tmp_path, "migrate.sqlite3")
    path = tmp_path / "migrate.sqlite3"
    connection = _sql.connect(path)
    try:
        connection.execute(
            "UPDATE execution_order_facts SET order_quantity = 10.0"
        )
        connection.execute(
            "UPDATE execution_projections SET requested_quantity = 999.0"
        )
        # simulate a pre-slice DB: drop the lineage column (SQLite 3.35+)
        connection.execute(
            "ALTER TABLE execution_order_facts DROP COLUMN close_reason"
        )
        connection.commit()
    finally:
        connection.close()

    reopened = SqliteEffectStore(path, shadow_fee_rate=0.0)
    connection = _sql.connect(path)
    try:
        quantity, = connection.execute(
            "SELECT order_quantity FROM execution_order_facts LIMIT 1"
        ).fetchone()
        columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(execution_order_facts)")
        }
    finally:
        connection.close()
    assert "close_reason" in columns          # the new column landed
    assert quantity == 10.0                    # ...WITHOUT rewriting order_quantity


def test_scan_candidate_carries_the_second_entry_tag(tmp_path) -> None:
    # B7 wiring lock, two honest faces:
    # (a) unit: a candidate WITH a thesis timeframe consults the reader over exactly 10 bars and
    #     a True read appends the tag through the REAL disposition builder (spy at the reader seam
    #     only — the production _second_entry/_disposition_record run unmodified);
    # (b) spec-less candidates skip the reader (grok S3-6: a DOCUMENTED observation bias — no
    #     invented fallback timeframe).
    import asyncio as _asyncio
    from datetime import timedelta as _td
    from types import SimpleNamespace

    import tests.auto_trade.app.test_shadow_e2e_smoke as smoke
    from auto_trade.app.loops.scan_loop import TickContext

    calls = []

    def reader(symbol, side, *, since, as_of):
        calls.append((symbol, side, since, as_of))
        return True

    config = smoke._config()
    assembled, weapons, _transport = smoke._build(tmp_path)
    smoke._boot(assembled)
    scan = smoke._pinned_scan(assembled, weapons, config)
    scan._scan_disposition_store = assembled.scan_disposition_store
    scan._stop_loss_close_reader = reader

    # (a) the unit face — production judge, synthetic candidate with a 5m thesis
    snapshot = SimpleNamespace(symbol="BTCUSDT", captured_at=NOW)
    outcome = SimpleNamespace(side=SimpleNamespace(value="long"))
    candidate = SimpleNamespace(charter_spec=SimpleNamespace(thesis_timeframe="5m"))
    assert scan._second_entry(snapshot, outcome, candidate) is True
    symbol, side, since, as_of = calls[-1]
    assert (symbol, side, as_of) == ("BTCUSDT", "long", NOW)
    assert as_of - since == _td(seconds=10 * 300)  # 10 bars of the candidate's OWN 5m thesis

    # (b) the e2e face — the real pinned scan; its fixture candidate carries no charter_spec, so
    # the reader is NOT consulted and no tag lands (the documented bias, not a silent bug)
    before = len(calls)
    _asyncio.run(
        scan.run_scan(
            TickContext(tick_id="se", started_monotonic=1.0, deadline_monotonic=1e9)
        )
    )
    import sqlite3 as _sql

    connection = _sql.connect(assembled.scan_disposition_store._path)
    try:
        tagged = connection.execute(
            "SELECT COUNT(*) FROM scan_dispositions WHERE reasons_json LIKE '%second_entry%'"
        ).fetchone()[0]
        candidates = connection.execute(
            "SELECT COUNT(*) FROM scan_dispositions WHERE disposition='candidate'"
        ).fetchone()[0]
    finally:
        connection.close()
    assert candidates >= 1
    if len(calls) == before:
        assert tagged == 0  # spec-less -> honest skip
    else:
        assert tagged >= 1  # spec-carrying fixture -> the tag actually landed


def test_every_situation_value_is_a_valid_close_reason_token() -> None:
    # 안전 F5 lock: the reduce lane derives f"manage:{situation.value}" — a future Situation whose
    # value breaks the lowercase-token contract must fail HERE, not by silently blocking a live
    # risk-reducing order (the builder additionally normalizes, but the enum stays the SSOT).
    from auto_trade.position.models import Situation

    for situation in Situation:
        token = f"manage:{situation.value}"
        assert token == token.strip().lower()


def test_close_reason_never_enters_the_payload_digest(tmp_path) -> None:
    # 안전 F11 lock (이 슬라이스의 안전을 떠받치는 불변식): putting close_reason into the digest
    # would make every durable PREPARED management order conflict on restart -> unprotected
    # positions. Two different reasons must digest identically.
    from dataclasses import replace as dc_replace

    store, lease, entry, projection = _open_long(tmp_path, "digest.sqlite3")
    stop_order = _protective_close(entry, projection, stop_price=95.0)
    relabelled = dc_replace(stop_order, close_reason="take_profit")
    assert stop_order.payload_digest == relabelled.payload_digest


def test_kill_flatten_wiring_is_locked_at_the_manage_lane() -> None:
    # 안전 F7 lock: the ONLY producer of the exclusion token is _market_reduce's situation mapping —
    # source-lock it so a Situation rename cannot silently kill the cohort filter.
    import inspect

    from auto_trade.app import manage_execution

    body = inspect.getsource(manage_execution.ManageExecutionPipeline._market_reduce)
    assert '"kill_flatten"' in body
    assert "Situation.KILL_EXIT_REQUIRED" in body
    assert 'f"manage:{plan.decision.situation.value}"' in body


def test_pre_lineage_live_database_boots_with_the_close_reason_index(tmp_path) -> None:
    """2026-07-27 라이브 부팅사고 재현 잠금: 인덱스가 컬럼 마이그레이션보다 먼저 실행되면
    pre-lineage 라이브 DB(컬럼도 인덱스도 없는)에서 스토어 오픈 자체가 죽는다 — 기존 가드
    테스트는 facts 컬럼만 지워 fills 인덱스 경로를 통과시킨 거짓위안이었다."""
    import sqlite3

    path = tmp_path / "effects.sqlite3"
    SqliteEffectStore(path)
    connection = sqlite3.connect(path)
    connection.execute("DROP INDEX IF EXISTS idx_shadow_fills_close_reason")
    connection.execute("ALTER TABLE shadow_account_fills DROP COLUMN close_reason")
    connection.execute("ALTER TABLE execution_order_facts DROP COLUMN close_reason")
    connection.commit()
    connection.close()

    reopened = SqliteEffectStore(path)  # pre-fix: sqlite3.OperationalError here
    with reopened._connect() as conn:
        fills = {r[1] for r in conn.execute("PRAGMA table_info(shadow_account_fills)")}
        facts = {r[1] for r in conn.execute("PRAGMA table_info(execution_order_facts)")}
        indexes = {r[1] for r in conn.execute("PRAGMA index_list(shadow_account_fills)")}
    assert "close_reason" in fills
    assert "close_reason" in facts
    assert "idx_shadow_fills_close_reason" in indexes
