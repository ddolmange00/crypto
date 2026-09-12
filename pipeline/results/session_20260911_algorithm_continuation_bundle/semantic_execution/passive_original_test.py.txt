"""maker E — passive(resting) 진입 수명주기 잠금 (설계 SSOT RED '수명주기/보호·reservation/
kill·invalidation·fallback' 목록의 소비자 절반).

실제 SqliteEffectStore/ScenarioStore/OwnershipStore 로 durable lane 을 구동하고, collector
의 tape 전진은 ``advance_passive_order`` 직접 호출로 재현한다(collector 자체 계약은
test_passive_tape.py 가 잠근다). PASSIVE_PREFERRED leg 하나로 claim→accept→partial→
generation 보호→terminal(fill/expire/cancel)→fallback 전 경로를 순회한다.
"""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import timedelta

import pytest

from auto_trade.entry.idempotency import build_entry_intent
from auto_trade.entry.lifecycle import EntryEvent, EntryEventType, reduce_leg
from auto_trade.execute.lifecycle import ExecutionStatus
from auto_trade.execute.queue_model import PassiveTapeState
from auto_trade.execution_costs import PassiveFillStatistics
from auto_trade.infra.effect_store import EffectState, SqliteEffectStore
from auto_trade.infra.scenario_store import SqliteScenarioStore
from auto_trade.risk.models import ReservationState
from auto_trade.scenario.models import EntryExecutionPreference
from tests.auto_trade.app.test_entry_execution import (
    _build,
    _reservation_state,
)
from tests.auto_trade.entry.test_models_idempotency import (
    _cell_key,
    _evidence,
    _scenario,
)
from tests.auto_trade.risk.test_engine import NOW


def _passive_intent():
    scenario = _scenario()
    leg = replace(
        scenario.legs[0],
        execution_preference=EntryExecutionPreference.PASSIVE_PREFERRED,
    )
    scenario = replace(scenario, legs=(leg,) + tuple(scenario.legs[1:]))
    return build_entry_intent(
        scenario,
        scenario.legs[0],
        _evidence(),
        decision_id="decision-1",
        cell_key=_cell_key(),
    )


def _tape(filled: float, *, cursor: int, seconds: float, queue: float = 0.0):
    return PassiveTapeState(
        effective_queue_remaining=queue,
        filled_quantity=filled,
        worst_markout_bps=-1.0,
        last_aggregate_id=cursor,
        last_event_time=NOW + timedelta(seconds=seconds),
    )


def _accept(tmp_path, **build_kwargs):
    harness = _build(
        tmp_path,
        intent=_passive_intent(),
        seed_via_scenario=True,
        **build_kwargs,
    )
    report = harness.pipeline.run_once(NOW)
    assert report.resting == 1 and report.consumed == 0, report
    return harness


def _active_protections(harness):
    projection = harness.effect_store.read_projection(harness.client_order_id)
    return dict(projection.active_protection_quantities)


def _reservation_id(harness) -> str:
    with sqlite3.connect(harness.path) as connection:
        row = connection.execute(
            "SELECT reservation_id FROM effect_approvals WHERE client_order_id = ?",
            (harness.client_order_id,),
        ).fetchone()
    assert row is not None
    return row[0]


def test_passive_claim_accepts_resting_and_preserves_intent(tmp_path):
    harness = _accept(tmp_path)
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row is not None and row.working is True
    assert row.limit_price == 99.9  # LONG join = max(bid, band.low)
    assert row.deadline == row.accepted_at + timedelta(seconds=120.0)
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.NEW
    assert _reservation_state(harness.path, _reservation_id(harness)) == "reserved"
    # intent 는 소비되지 않고 reaper 보존집합에도 남는다(복구 재료).
    assert harness.scenario_store.read_ready_intents(), "intent must stay READY"
    assert harness.effect_store.intent_ids_with_unsettled_passive() == frozenset(
        {harness.intent.intent_id}
    )
    # 다음 tick — tape 무변화면 계속 resting, 이벤트 중복 0.
    report = harness.pipeline.run_once(NOW + timedelta(seconds=5))
    assert report.resting == 1 and report.intent_errors == ()


def test_tape_partial_records_delta_with_maker_fee_and_partially_consumes(tmp_path):
    harness = _accept(tmp_path)
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.4, cursor=10, seconds=5.0),
        coverage_as_of=NOW + timedelta(seconds=6),
        expected_version=0,
    )
    report = harness.pipeline.run_once(NOW + timedelta(seconds=10))
    assert report.resting == 1
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.PARTIALLY_FILLED
    assert projection.cumulative_filled_quantity == pytest.approx(0.4)
    assert projection.average_fill_price == pytest.approx(99.9)  # 전량 limit 가격
    # C2: reservation 은 CONSUMED 가 아니라 PARTIALLY_CONSUMED + 잔여 3축.
    reservation_id = _reservation_id(harness)
    assert _reservation_state(harness.path, reservation_id) == "partially_consumed"
    with sqlite3.connect(harness.path) as connection:
        row = connection.execute(
            "SELECT risk_cash, residual_risk_cash, notional, residual_notional "
            "FROM risk_reservations WHERE reservation_id = ?",
            (reservation_id,),
        ).fetchone()
    fraction = 1.0 - 0.4 / 15.0  # E-1: 승인 수량 15.0
    assert row[1] == pytest.approx(row[0] * fraction)
    assert row[3] == pytest.approx(row[2] * fraction)
    # 보호: generation STOP 이 같은 tick 에 무장되고 protected == cumulative.
    refreshed = harness.effect_store.read_projection(harness.client_order_id)
    actives = _active_protections(harness)
    generation_id = f"protect:{harness.client_order_id}:g2"
    assert actives == {generation_id: pytest.approx(0.4)}
    assert refreshed.protected_quantity == pytest.approx(0.4)
    # maker fee 가 delta 로 명시 과금됐다(taker 폴백 요율 아님).
    with sqlite3.connect(harness.path) as connection:
        fees = connection.execute(
            "SELECT fees_paid FROM shadow_account_state WHERE singleton_id = 1"
        ).fetchone()[0]
    assert fees == pytest.approx(0.4 * 99.9 * 0.0002)


def test_coverage_conflict_after_partial_still_arms_the_observed_fill(tmp_path):
    """UNKNOWN tape may freeze the residual, never protection for an observed fill."""
    harness = _accept(tmp_path)
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.4, cursor=10, seconds=5.0),
        coverage_as_of=NOW + timedelta(seconds=6),
        expected_version=0,
    )
    assert harness.effect_store.mark_passive_coverage_conflict(
        harness.client_order_id,
        detail="aggregate gap after a durable partial",
        expected_version=1,
    )

    report = harness.pipeline.run_once(NOW + timedelta(seconds=10))

    assert report.resting == 1
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.PARTIALLY_FILLED
    assert projection.cumulative_filled_quantity == pytest.approx(0.4)
    assert projection.protected_quantity == pytest.approx(0.4)
    assert _active_protections(harness) == {
        f"protect:{harness.client_order_id}:g2": pytest.approx(0.4)
    }


def test_terminal_race_keeps_partial_residual_until_fallback_settles(tmp_path):
    """A collector terminal commit racing the delta must not retire residual capacity."""

    class _TerminalDuringPartialRecordStore(SqliteEffectStore):
        def __init__(self, path):
            super().__init__(path)
            self._raced = False

        def record_execution(self, event, lease, **kwargs):
            if (
                not self._raced
                and event.status is ExecutionStatus.PARTIALLY_FILLED
            ):
                self._raced = True
                row = self.read_passive_order(event.client_order_id)
                assert row is not None and row.working
                assert self.advance_passive_order(
                    event.client_order_id,
                    state=row.state,
                    coverage_as_of=NOW + timedelta(seconds=125),
                    expected_version=row.version,
                    terminal_reason="expired",
                )
            return super().record_execution(event, lease, **kwargs)

    from tests.auto_trade.app.test_entry_execution import _deep_book

    harness = _accept(
        tmp_path,
        effect_store_cls=_TerminalDuringPartialRecordStore,
        depth_books=[
            _deep_book(),
            _deep_book(),
            _deep_book(received_at=NOW + timedelta(seconds=128)),
        ],
    )
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.4, cursor=10, seconds=5.0),
        coverage_as_of=NOW + timedelta(seconds=6),
        expected_version=0,
    )

    first = harness.pipeline.run_once(NOW + timedelta(seconds=10))
    assert first.resting == 1
    assert (
        _reservation_state(harness.path, _reservation_id(harness))
        == "partially_consumed"
    )

    second = harness.pipeline.run_once(NOW + timedelta(seconds=130))
    assert second.filled == 1
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.FILLED
    assert projection.cumulative_filled_quantity == pytest.approx(15.0)
    assert _reservation_state(harness.path, _reservation_id(harness)) == "consumed"


def test_terminal_passive_preserves_intent_until_late_settlement(tmp_path):
    """Terminal tape state is not settlement; reaping must wait for the claimed effect."""
    from tests.auto_trade.app.test_entry_execution import _deep_book

    harness = _accept(
        tmp_path,
        passive_max_wait_seconds=830.0,
        depth_books=[
            _deep_book(),
            _deep_book(),
            _deep_book(received_at=NOW + timedelta(seconds=841)),
        ],
    )
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.4, cursor=10, seconds=5.0),
        coverage_as_of=NOW + timedelta(seconds=6),
        expected_version=0,
    )
    harness.pipeline.run_once(NOW + timedelta(seconds=10))
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.4, cursor=11, seconds=831.0),
        coverage_as_of=NOW + timedelta(seconds=831),
        expected_version=1,
        terminal_reason="expired",
    )

    report = harness.pipeline.run_once(NOW + timedelta(seconds=841))

    assert report.reaped == 0
    assert report.partially_filled == 1
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.PARTIALLY_FILLED
    assert projection.cumulative_filled_quantity == pytest.approx(0.4)
    assert _reservation_state(harness.path, _reservation_id(harness)) == "consumed"
    assert (
        harness.effect_store.outbox_state(harness.client_order_id)
        is EffectState.TERMINAL
    )
    assert not harness.scenario_store.read_ready_intents()


def test_second_partial_supersedes_the_generation_stop(tmp_path):
    harness = _accept(tmp_path)
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.4, cursor=10, seconds=5.0),
        coverage_as_of=NOW + timedelta(seconds=6),
        expected_version=0,
    )
    harness.pipeline.run_once(NOW + timedelta(seconds=10))
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(1.0, cursor=20, seconds=15.0),
        coverage_as_of=NOW + timedelta(seconds=16),
        expected_version=1,
    )
    harness.pipeline.run_once(NOW + timedelta(seconds=20))
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.cumulative_filled_quantity == pytest.approx(1.0)
    actives = _active_protections(harness)
    # 구세대(g2)는 은퇴(LOST), 신세대(g3)만 활성 — 무방비 창 없이 교체.
    assert set(actives) == {f"protect:{harness.client_order_id}:g3"}
    assert projection.protected_quantity == pytest.approx(1.0)
    # 같은 tape 재적용(replay) — 이벤트 중복 0, 상태 불변.
    report = harness.pipeline.run_once(NOW + timedelta(seconds=25))
    assert report.resting == 1
    assert harness.effect_store.read_projection(
        harness.client_order_id
    ).cumulative_filled_quantity == pytest.approx(1.0)


def test_short_passive_partial_arms_a_stop_above_the_fill(tmp_path):
    """App-level mirror lock: SHORT shares the same passive lifecycle and protection lane."""
    from auto_trade.entry.idempotency import expected_entry_intent_payload_digest
    from auto_trade.strategy.models import Side
    from tests.auto_trade.app.test_entry_execution import _edge, _short_intent

    base = _short_intent()
    intent = replace(
        base,
        execution_preference=EntryExecutionPreference.PASSIVE_PREFERRED,
    )
    intent = replace(
        intent,
        payload_digest=expected_entry_intent_payload_digest(intent),
    )
    harness = _build(tmp_path, intent=intent, edge=_edge(side=Side.SHORT))
    report = harness.pipeline.run_once(NOW)
    assert report.resting == 1
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.4, cursor=10, seconds=5.0),
        coverage_as_of=NOW + timedelta(seconds=6),
        expected_version=0,
    )

    report = harness.pipeline.run_once(NOW + timedelta(seconds=10))

    assert report.resting == 1
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.PARTIALLY_FILLED
    assert projection.average_fill_price == pytest.approx(100.1)
    assert projection.protected_quantity == pytest.approx(0.4)
    stop_price = harness.effect_store.read_approved_stop_price(
        f"protect:{harness.client_order_id}:g2"
    )
    assert stop_price is not None and stop_price > projection.average_fill_price


def test_terminal_filled_places_full_protection_and_consumes(tmp_path):
    harness = _accept(tmp_path)
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(15.0, cursor=30, seconds=20.0),
        coverage_as_of=NOW + timedelta(seconds=21),
        expected_version=0,
        terminal_reason="filled",
    )
    report = harness.pipeline.run_once(NOW + timedelta(seconds=25))
    assert report.filled == 1 and report.consumed == 1
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.FILLED
    assert projection.average_fill_price == pytest.approx(99.9)
    actives = _active_protections(harness)
    assert f"protect:{harness.client_order_id}" in actives  # 최종 full STOP(X6 기계)
    assert not any(":g" in key for key in actives)  # 세대 STOP 전부 은퇴
    assert (
        _reservation_state(harness.path, _reservation_id(harness)) == "consumed"
    )
    assert not harness.effect_store.intent_ids_with_unsettled_passive()
    assert not harness.scenario_store.read_ready_intents()


def test_expired_zero_fill_falls_back_to_taker_and_fills(tmp_path):
    harness = _accept(tmp_path)
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.0, cursor=5, seconds=30.0, queue=3.0),
        coverage_as_of=NOW + timedelta(seconds=125),
        expected_version=0,
        terminal_reason="expired",
    )
    report = harness.pipeline.run_once(NOW + timedelta(seconds=130))
    assert report.filled == 1
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.FILLED
    # taker 폴백 체결 — 가격은 X6 시뮬(ask+latency)이고 limit 이 아니다.
    assert projection.average_fill_price > 100.0
    assert _reservation_state(harness.path, _reservation_id(harness)) == "consumed"
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row.working is False and row.terminal_reason == "expired"


def test_thin_book_partial_fallback_settles_the_terminal_residual(tmp_path):
    """A terminal maker cannot retain cap after its one-shot taker fallback ends partial."""
    from tests.auto_trade.app.test_entry_execution import _deep_book, _thin_book

    harness = _accept(
        tmp_path,
        depth_books=[
            _deep_book(),
            _deep_book(),
            _thin_book(received_at=NOW + timedelta(seconds=128)),
        ],
    )
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.0, cursor=5, seconds=30.0, queue=3.0),
        coverage_as_of=NOW + timedelta(seconds=125),
        expected_version=0,
        terminal_reason="expired",
    )

    report = harness.pipeline.run_once(NOW + timedelta(seconds=130))

    assert report.partially_filled == 1
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.PARTIALLY_FILLED
    assert projection.cumulative_filled_quantity == pytest.approx(0.5)
    assert projection.protected_quantity == pytest.approx(0.5)
    assert _reservation_state(harness.path, _reservation_id(harness)) == "consumed"
    assert harness.effect_store.outbox_state(harness.client_order_id) is EffectState.TERMINAL
    assert not harness.effect_store.intent_ids_with_unsettled_passive()
    assert not harness.scenario_store.read_ready_intents()


def test_expired_partial_fallback_records_weighted_average_and_both_fees(tmp_path):
    from tests.auto_trade.app.test_entry_execution import _deep_book

    # 폴백 집행 book 은 partial 의 tape 관측(NOW+5s)보다 뒤에 수신돼야 한다(projection
    # observed_at 모노토닉 가드 — 프로덕션에선 자연 충족·시계 skew 시 다음 tick 수렴).
    # fresh passive 경로는 depth 를 2회(feasibility·accept) 읽으므로 세 번째가 폴백 book.
    harness = _accept(
        tmp_path,
        depth_books=[
            _deep_book(),
            _deep_book(),
            _deep_book(received_at=NOW + timedelta(seconds=128)),
        ],
    )
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.4, cursor=10, seconds=5.0),
        coverage_as_of=NOW + timedelta(seconds=6),
        expected_version=0,
    )
    harness.pipeline.run_once(NOW + timedelta(seconds=10))
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.4, cursor=11, seconds=30.0),
        coverage_as_of=NOW + timedelta(seconds=125),
        expected_version=1,
        terminal_reason="expired",
    )
    report = harness.pipeline.run_once(NOW + timedelta(seconds=130))
    assert report.filled == 1
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.FILLED
    assert projection.cumulative_filled_quantity == pytest.approx(15.0)
    # blended 평균과 maker/taker delta fee를 실제 fill ledger 두 행으로 정확히 검산한다.
    with sqlite3.connect(harness.path) as connection:
        fills = [
            tuple(row)
            for row in connection.execute(
                "SELECT quantity, price, fee_quote, liquidity_role "
                "FROM shadow_account_fills WHERE client_order_id = ? "
                "ORDER BY observed_at",
                (harness.client_order_id,),
            ).fetchall()
        ]
        account_fees = connection.execute(
            "SELECT fees_paid FROM shadow_account_state WHERE singleton_id = 1"
        ).fetchone()[0]
    assert len(fills) == 2
    maker_qty, maker_price, maker_fee, maker_role = fills[0]
    taker_qty, taker_price, taker_fee, taker_role = fills[1]
    assert maker_qty == pytest.approx(0.4)
    assert maker_price == pytest.approx(99.9)
    assert maker_role == "maker"
    assert taker_qty == pytest.approx(14.6)
    assert taker_role == "taker"
    expected_average = (maker_qty * maker_price + taker_qty * taker_price) / 15.0
    assert projection.average_fill_price == pytest.approx(expected_average)
    assert maker_fee == pytest.approx(maker_qty * maker_price * 0.0002)
    assert taker_fee == pytest.approx(taker_qty * taker_price * 0.0004)
    assert account_fees == pytest.approx(maker_fee + taker_fee)
    # 최종 보호 + 세대 은퇴 + 소비.
    actives = _active_protections(harness)
    assert f"protect:{harness.client_order_id}" in actives
    assert not any(":g" in key for key in actives)
    assert not harness.scenario_store.read_ready_intents()


def test_kill_after_accept_cancels_zero_fill_and_releases_everything(tmp_path):
    harness = _accept(tmp_path)
    harness.effect_store.authority_store().trip("test kill")
    cancel_at = NOW + timedelta(seconds=10)
    assert harness.pipeline.run_once(cancel_at).resting == 1
    pending = harness.effect_store.read_passive_order(harness.client_order_id)
    assert pending.cancel_requested_at == cancel_at and pending.working
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=pending.state,
        coverage_as_of=cancel_at,
        expected_version=pending.version,
    )
    report = harness.pipeline.run_once(cancel_at + timedelta(seconds=1))
    assert report.claim_denied == 1
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row.working is False and row.terminal_reason == "canceled:kill_entries"
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.CANCELED
    assert (
        harness.effect_store.outbox_state(harness.client_order_id)
        is EffectState.DENIED
    )
    assert _reservation_state(harness.path, _reservation_id(harness)) == "released"
    assert not harness.scenario_store.read_ready_intents()


def test_kill_after_partial_cancels_residual_but_keeps_the_protected_position(tmp_path):
    harness = _accept(tmp_path)
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.4, cursor=10, seconds=5.0),
        coverage_as_of=NOW + timedelta(seconds=6),
        expected_version=0,
    )
    harness.pipeline.run_once(NOW + timedelta(seconds=10))
    harness.effect_store.authority_store().trip("test kill")
    cancel_at = NOW + timedelta(seconds=20)
    assert harness.pipeline.run_once(cancel_at).resting == 1
    pending = harness.effect_store.read_passive_order(harness.client_order_id)
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=pending.state,
        coverage_as_of=cancel_at,
        expected_version=pending.version,
    )
    report = harness.pipeline.run_once(cancel_at + timedelta(seconds=1))
    assert report.partially_filled == 1
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row.working is False and row.terminal_reason.startswith("canceled:")
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.PARTIALLY_FILLED
    assert projection.cumulative_filled_quantity == pytest.approx(0.4)
    assert projection.protected_quantity == pytest.approx(0.4)
    assert harness.effect_store.has_open_shadow_position(harness.client_order_id)
    assert _reservation_state(harness.path, _reservation_id(harness)) == "consumed"
    assert not harness.scenario_store.read_ready_intents()


def test_pre_cancel_tape_fill_is_settled_even_after_kill_epoch_advanced(tmp_path):
    """A resting order fill before the detected cancel cutoff is historical fact, not new entry."""
    harness = _accept(tmp_path)
    harness.effect_store.authority_store().trip("test kill")
    cancel_at = NOW + timedelta(seconds=5)
    assert harness.pipeline.run_once(cancel_at).resting == 1
    pending = harness.effect_store.read_passive_order(harness.client_order_id)
    tape = _tape(0.4, cursor=10, seconds=2.0)
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=tape,
        coverage_as_of=cancel_at + timedelta(seconds=1),
        expected_version=pending.version,
    )

    report = harness.pipeline.run_once(cancel_at + timedelta(seconds=2))

    assert report.partially_filled == 1 and report.intent_errors == ()
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.cumulative_filled_quantity == pytest.approx(0.4)
    assert projection.protected_quantity == pytest.approx(0.4)
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row.working is False and row.terminal_reason.startswith("canceled:")
    projection = harness.effect_store.read_projection(harness.client_order_id)
    # 체결분(0.4)은 포지션으로 남고 보호 유지 — 잔여 reservation 만 정산(CONSUMED).
    assert projection.status is ExecutionStatus.PARTIALLY_FILLED
    assert projection.cumulative_filled_quantity == pytest.approx(0.4)
    assert projection.protected_quantity == pytest.approx(0.4)
    assert harness.effect_store.has_open_shadow_position(harness.client_order_id)
    assert _reservation_state(harness.path, _reservation_id(harness)) == "consumed"
    assert not harness.scenario_store.read_ready_intents()


def test_invalidation_while_resting_cancels_the_order(tmp_path):
    from auto_trade.observe.sources.binance_rest import BookTickerQuote

    harness = _accept(tmp_path)
    # 보수적 주문 거부: mark 가 boundary(95.0) 아래로 — 다음 tick 이 resting 주문을 취소한다.
    # 단, closed-bar watcher 사실이 아니므로 scenario structural INVALIDATED로 기록하지 않는다.
    harness.pipeline._book_source.quote = BookTickerQuote(
        symbol="BTCUSDT",
        bid_price=94.8,
        bid_quantity=10.0,
        ask_price=94.9,
        ask_quantity=10.0,
        event_time=NOW + timedelta(seconds=9),
    )
    cancel_at = NOW + timedelta(seconds=10)
    assert harness.pipeline.run_once(cancel_at).resting == 1
    pending = harness.effect_store.read_passive_order(harness.client_order_id)
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=pending.state,
        coverage_as_of=cancel_at,
        expected_version=pending.version,
    )
    report = harness.pipeline.run_once(cancel_at + timedelta(seconds=1))
    assert report.risk_denied == 1
    assert report.claim_denied == 0
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row.terminal_reason == "canceled:entry_boundary_breached_unconfirmed"
    assert _reservation_state(harness.path, _reservation_id(harness)) == "released"
    assert (
        harness.scenario_store.read_leg(
            harness.intent.scenario_id, harness.intent.leg_id
        ).runtime.state.value
        == "risk_denied"
    )


def test_durable_watcher_invalidation_cancels_resting_order_after_mark_reclaims(tmp_path):
    """The watcher FSM fact is durable authority; a later valid mark cannot revive the order."""
    harness = _accept(tmp_path)
    current = harness.scenario_store.read_leg(
        harness.intent.scenario_id, harness.intent.leg_id
    )
    invalidated = reduce_leg(
        current.runtime,
        EntryEvent(
            event_id="watcher-invalidates-resting-passive",
            scenario_id=harness.intent.scenario_id,
            leg_id=harness.intent.leg_id,
            kind=EntryEventType.INVALIDATED,
            revision=current.revision + 1,
            occurred_at=NOW + timedelta(seconds=5),
        ),
    )
    assert harness.scenario_store.apply_leg_event(
        harness.intent.scenario_id,
        harness.intent.leg_id,
        invalidated,
        expected_revision=current.revision,
    )
    cancel_at = NOW + timedelta(seconds=10)
    assert harness.pipeline.run_once(cancel_at).resting == 1
    pending = harness.effect_store.read_passive_order(harness.client_order_id)
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=pending.state,
        coverage_as_of=cancel_at,
        expected_version=pending.version,
    )

    report = harness.pipeline.run_once(cancel_at + timedelta(seconds=1))

    assert report.claim_denied == 1
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row.terminal_reason == "canceled:intent_invalidated"
    assert _reservation_state(harness.path, _reservation_id(harness)) == "released"


def test_fill_observed_before_watcher_invalidation_is_recorded_and_protected(tmp_path):
    """A terminal setup fact cannot erase an already-observed passive economic fill."""
    harness = _accept(tmp_path)
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.4, cursor=10, seconds=2.0),
        coverage_as_of=NOW + timedelta(seconds=6),
        expected_version=0,
    )
    current = harness.scenario_store.read_leg(
        harness.intent.scenario_id, harness.intent.leg_id
    )
    invalidated = reduce_leg(
        current.runtime,
        EntryEvent(
            event_id="watcher-invalidates-after-passive-fill",
            scenario_id=harness.intent.scenario_id,
            leg_id=harness.intent.leg_id,
            kind=EntryEventType.INVALIDATED,
            revision=current.revision + 1,
            occurred_at=NOW + timedelta(seconds=5),
        ),
    )
    assert harness.scenario_store.apply_leg_event(
        harness.intent.scenario_id,
        harness.intent.leg_id,
        invalidated,
        expected_revision=current.revision,
    )

    report = harness.pipeline.run_once(NOW + timedelta(seconds=10))

    assert report.resting == 1
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.cumulative_filled_quantity == pytest.approx(0.4)
    assert projection.protected_quantity == pytest.approx(0.4)


def test_restart_parity_after_partial_converges_without_duplicates(tmp_path):
    harness = _accept(tmp_path)
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.4, cursor=10, seconds=5.0),
        coverage_as_of=NOW + timedelta(seconds=6),
        expected_version=0,
    )
    harness.pipeline.run_once(NOW + timedelta(seconds=10))
    with sqlite3.connect(harness.path) as connection:
        events_before = connection.execute(
            "SELECT COUNT(*) FROM execution_events"
        ).fetchone()[0]
    # 재시작: 같은 sqlite 위에 완전히 새 프로세스 상태(파이프라인·store 인스턴스)를 조립.
    reborn = _build(tmp_path, intent=_passive_intent(), seed_intent=False)
    report = reborn.pipeline.run_once(NOW + timedelta(seconds=20))
    assert report.resting == 1 and report.intent_errors == ()
    with sqlite3.connect(harness.path) as connection:
        events_after = connection.execute(
            "SELECT COUNT(*) FROM execution_events"
        ).fetchone()[0]
    assert events_after == events_before  # byte-parity: 재기록·중복 0
    projection = reborn.effect_store.read_projection(harness.client_order_id)
    assert projection.cumulative_filled_quantity == pytest.approx(0.4)


def test_accept_crash_before_new_record_converges_on_resume(tmp_path):
    class _FlakyPassiveNewStore(SqliteEffectStore):
        def __init__(self, path):
            super().__init__(path)
            self._refused = False

        def record_execution(self, event, lease, **kwargs):
            if (
                not self._refused
                and event.event_id.startswith("entry-passive-v1|")
                and event.status is ExecutionStatus.NEW
            ):
                self._refused = True
                raise RuntimeError("simulated crash between accept and NEW")
            return super().record_execution(event, lease, **kwargs)

    harness = _build(
        tmp_path, intent=_passive_intent(), effect_store_cls=_FlakyPassiveNewStore
    )
    report = harness.pipeline.run_once(NOW)
    assert len(report.intent_errors) == 1  # crash 는 격리되고 intent 는 보존
    # 재시도 tick: PREPARED + durable row → NEW 재기록 → resting 수렴.
    report = harness.pipeline.run_once(NOW + timedelta(seconds=5))
    assert report.resting == 1 and report.intent_errors == ()
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.NEW


def test_claim_crash_before_accept_is_released_fail_closed(tmp_path):
    class _FlakyAcceptStore(SqliteEffectStore):
        def __init__(self, path):
            super().__init__(path)
            self._refused = False

        def accept_passive_order(self, **kwargs):
            if not self._refused:
                self._refused = True
                raise RuntimeError("simulated crash between claim and accept")
            return super().accept_passive_order(**kwargs)

    harness = _build(
        tmp_path, intent=_passive_intent(), effect_store_cls=_FlakyAcceptStore
    )
    report = harness.pipeline.run_once(NOW)
    assert len(report.intent_errors) == 1
    # acceptance book 은 소실됐다 — 재구성하지 않고 fail-closed 방면(설계 §③).
    report = harness.pipeline.run_once(NOW + timedelta(seconds=5))
    assert report.claim_denied == 1
    assert (
        harness.effect_store.outbox_state(harness.client_order_id)
        is EffectState.DENIED
    )
    assert _reservation_state(harness.path, _reservation_id(harness)) == "released"
    assert harness.effect_store.read_passive_order(harness.client_order_id) is None


def test_terminal_cas_between_claim_and_passive_accept_creates_no_resting_order(tmp_path):
    class _InvalidateBeforePassiveAcceptStore(SqliteEffectStore):
        def __init__(self, path):
            super().__init__(path)
            self._raced = False

        def accept_passive_order(self, **kwargs):
            if not self._raced:
                self._raced = True
                with self._connect() as connection:
                    facts = connection.execute(
                        "SELECT scenario_id, leg_id FROM execution_order_facts "
                        "WHERE client_order_id = ?",
                        (kwargs["client_order_id"],),
                    ).fetchone()
                assert facts is not None
                store = SqliteScenarioStore(self._path)
                current = store.read_leg(facts["scenario_id"], facts["leg_id"])
                assert current is not None
                invalidated = reduce_leg(
                    current.runtime,
                    EntryEvent(
                        event_id="race-invalidated-before-passive-accept",
                        scenario_id=facts["scenario_id"],
                        leg_id=facts["leg_id"],
                        kind=EntryEventType.INVALIDATED,
                        revision=current.revision + 1,
                        occurred_at=NOW,
                    ),
                )
                assert store.apply_leg_event(
                    facts["scenario_id"],
                    facts["leg_id"],
                    invalidated,
                    expected_revision=current.revision,
                )
            return super().accept_passive_order(**kwargs)

    harness = _build(
        tmp_path,
        intent=_passive_intent(),
        seed_via_scenario=True,
        effect_store_cls=_InvalidateBeforePassiveAcceptStore,
    )

    report = harness.pipeline.run_once(NOW)

    assert report.claim_denied == 1
    assert report.intent_errors == ()
    assert harness.effect_store.read_passive_order(harness.client_order_id) is None
    assert harness.effect_store.outbox_state(harness.client_order_id) is EffectState.DENIED
    assert _reservation_state(harness.path, _reservation_id(harness)) == "released"


def test_passive_accept_idempotent_replay_survives_later_setup_terminal(tmp_path):
    harness = _accept(tmp_path)
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row is not None
    current = harness.scenario_store.read_leg(
        harness.intent.scenario_id, harness.intent.leg_id
    )
    invalidated = reduce_leg(
        current.runtime,
        EntryEvent(
            event_id="terminal-after-durable-passive-accept",
            scenario_id=harness.intent.scenario_id,
            leg_id=harness.intent.leg_id,
            kind=EntryEventType.INVALIDATED,
            revision=current.revision + 1,
            occurred_at=NOW + timedelta(seconds=1),
        ),
    )
    assert harness.scenario_store.apply_leg_event(
        harness.intent.scenario_id,
        harness.intent.leg_id,
        invalidated,
        expected_revision=current.revision,
    )

    accepted = harness.effect_store.accept_passive_order(
        client_order_id=row.client_order_id,
        symbol=row.symbol,
        side=row.side,
        requested_quantity=row.requested_quantity,
        limit_price=row.limit_price,
        accepted_at=row.accepted_at,
        deadline=row.deadline,
        book_frame_id=row.book_frame_id,
        wait_loss_budget_quote=row.wait_loss_budget_quote,
        state=PassiveTapeState(
            effective_queue_remaining=row.queue_ahead_quantity,
            filled_quantity=0.0,
            worst_markout_bps=None,
            last_aggregate_id=None,
            last_event_time=None,
        ),
    )

    assert accepted is False


def test_terminal_cas_before_taker_fallback_cannot_add_residual_exposure(tmp_path):
    class _InvalidateBeforeFallbackFillStore(SqliteEffectStore):
        def __init__(self, path):
            super().__init__(path)
            self._raced = False

        def record_execution(self, event, lease, **kwargs):
            if not self._raced and event.liquidity_role == "taker":
                passive = self.read_passive_order(event.client_order_id)
                if passive is not None:
                    self._raced = True
                    with self._connect() as connection:
                        facts = connection.execute(
                            "SELECT scenario_id, leg_id FROM execution_order_facts "
                            "WHERE client_order_id = ?",
                            (event.client_order_id,),
                        ).fetchone()
                    store = SqliteScenarioStore(self._path)
                    current = store.read_leg(facts["scenario_id"], facts["leg_id"])
                    invalidated = reduce_leg(
                        current.runtime,
                        EntryEvent(
                            event_id="race-invalidated-before-fallback-fill",
                            scenario_id=facts["scenario_id"],
                            leg_id=facts["leg_id"],
                            kind=EntryEventType.INVALIDATED,
                            revision=current.revision + 1,
                            occurred_at=event.observed_at,
                        ),
                    )
                    assert store.apply_leg_event(
                        facts["scenario_id"],
                        facts["leg_id"],
                        invalidated,
                        expected_revision=current.revision,
                    )
            return super().record_execution(event, lease, **kwargs)

    harness = _accept(
        tmp_path,
        effect_store_cls=_InvalidateBeforeFallbackFillStore,
    )
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.0, cursor=5, seconds=30.0, queue=3.0),
        coverage_as_of=NOW + timedelta(seconds=125),
        expected_version=0,
        terminal_reason="expired",
    )

    report = harness.pipeline.run_once(NOW + timedelta(seconds=130))

    assert report.claim_denied == 1
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.cumulative_filled_quantity == 0.0
    assert harness.effect_store.outbox_state(harness.client_order_id) is EffectState.DENIED
    assert _reservation_state(harness.path, _reservation_id(harness)) == "released"


# ── S12: 대기 후 재승인 — 폴백 전 총비용 재비교 ─────────────────────────────────────────


def _wait_loss_sensitive_statistics():
    """대기의 무차별 한계가 실현 이탈보다 **좁은** 측정 상태.

    accept 시점 한계 = ``p(절감 − 역선택)/(1 − p)`` = 0.5(24.0085 − 20)/0.5 ≈ 4.0bps 이고
    측정된 대기손실 1.0bps 가 그보다 작아 passive 가 선택된다. 폴백 시점의 실현 이탈은
    limit 99.9 -> taker ≈ 100.11 로 ≈ 21bps 라 그 한계를 넘는다.
    """
    return PassiveFillStatistics(
        fill_probability=0.5,
        adverse_selection_bps=20.0,
        wait_loss_bps=1.0,
        sample_count=12,
    )


def test_realized_wait_loss_beyond_the_comparison_budget_refuses_the_fallback(tmp_path):
    harness = _accept(tmp_path, passive_statistics=_wait_loss_sensitive_statistics())
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.0, cursor=5, seconds=30.0, queue=3.0),
        coverage_as_of=NOW + timedelta(seconds=125),
        expected_version=0,
        terminal_reason="expired",
    )

    report = harness.pipeline.run_once(NOW + timedelta(seconds=130))

    # 폴백은 거절되고 잔여는 방면된다(같은 만료 조건에서 폴백이 성립하는 경우 =
    # ``test_expired_zero_fill_falls_back_to_taker_and_fills``). 노출 0, 보호 무장 0.
    assert report.claim_denied == 1 and report.filled == 0
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.cumulative_filled_quantity == 0.0
    assert dict(projection.active_protection_quantities) == {}
    assert _reservation_state(harness.path, _reservation_id(harness)) == "released"


def test_the_route_decision_basis_is_durable_on_the_order_facts(tmp_path):
    # census: 어느 경로로 갔는지 **그리고 왜**가 주문 사실에 남는다(항별 수치 + 미측정 표기).
    harness = _accept(tmp_path)
    with sqlite3.connect(harness.path) as connection:
        row = connection.execute(
            "SELECT execution_cost_basis FROM execution_order_facts "
            "WHERE client_order_id = ?",
            (harness.client_order_id,),
        ).fetchone()
    assert row is not None and row[0]
    parts = row[0].split(",")
    # 사유 라벨이 먼저, 그 뒤에 비교의 항별 수치가 온다.
    assert parts[0] == "passive_preferred_resolved"
    basis = dict(item.split("=", 1) for item in parts if "=" in item)
    assert float(basis["taker_cost_bps"]) > float(basis["maker_filled_cost_bps"])
    assert float(basis["expected_maker_cost_bps"]) < float(basis["taker_cost_bps"])
    assert float(basis["saving_bps"]) > 0.0


@pytest.mark.parametrize("side_name", ["long", "short"])
@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("maker_filled", [0.0, 0.4])
def test_acceptance_budget_survives_market_drift_new_statistics_and_restart(
    tmp_path, monkeypatch, side_name, restart, maker_filled
):
    from auto_trade.entry.idempotency import expected_entry_intent_payload_digest
    from auto_trade.strategy.models import Side
    from tests.auto_trade.app.test_entry_execution import (
        _deep_book, _drift_book, _edge, _short_fill_book, _short_intent,
    )

    side = Side(side_name)
    intent = _passive_intent() if side is Side.LONG else replace(
        _short_intent(), execution_preference=EntryExecutionPreference.PASSIVE_PREFERRED,
    )
    intent = replace(intent, payload_digest=expected_entry_intent_payload_digest(intent))
    moved_at = NOW + timedelta(seconds=128)
    moved_book = (
        _drift_book(100.85, moved_at) if side is Side.LONG
        else _short_fill_book(99.15, moved_at)
    )
    harness = _build(
        tmp_path, intent=intent, edge=_edge(side=side),
        depth_books=[_deep_book(), _deep_book(), moved_book],
    )
    assert harness.pipeline.run_once(NOW).resting == 1
    accepted = harness.effect_store.read_passive_order(harness.client_order_id)
    original_budget = accepted.wait_loss_budget_quote
    assert original_budget is not None and 0 < original_budget < 0.95
    # Observational, rounded strings are not an authorization source.
    with sqlite3.connect(harness.path) as connection:
        connection.execute(
            "UPDATE execution_order_facts SET execution_cost_basis = ? WHERE client_order_id = ?",
            ("wait_loss_budget_bps=999999,wait_loss_budget_quote=999999", harness.client_order_id),
        )
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(maker_filled, cursor=5, seconds=30.0),
        coverage_as_of=NOW + timedelta(seconds=125),
        expected_version=0, terminal_reason="expired",
    )
    if restart:
        harness = _build(
            tmp_path, intent=intent, edge=_edge(side=side), seed_intent=False,
            depth_books=[moved_book],
        )
    reads = []

    def new_statistics(*args):
        reads.append(args)
        return PassiveFillStatistics(0.999, 0.0, 0.0, 100)

    monkeypatch.setattr(harness.pipeline, "_passive_statistics_source", new_statistics)
    check_budget = harness.pipeline._passive_wait_loss_reason
    checked = []

    def check_after_protection(*args, **kwargs):
        projection = harness.effect_store.read_projection(harness.client_order_id)
        if maker_filled:
            assert projection.protected_quantity == pytest.approx(maker_filled)
        checked.append(True)
        return check_budget(*args, **kwargs)

    monkeypatch.setattr(harness.pipeline, "_passive_wait_loss_reason", check_after_protection)
    report = harness.pipeline.run_once(NOW + timedelta(seconds=130))
    assert report.intent_errors == () and report.filled == 0
    assert checked == [True] and reads == []
    assert (report.partially_filled if maker_filled else report.claim_denied) == 1
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.cumulative_filled_quantity == pytest.approx(maker_filled)
    assert projection.protected_quantity == pytest.approx(maker_filled)
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row.wait_loss_budget_quote == original_budget
    assert _reservation_state(harness.path, _reservation_id(harness)) == (
        "consumed" if maker_filled else "released"
    )
    reason = "passive_wait_loss_exceeded_budget"
    with sqlite3.connect(harness.path) as connection:
        assert connection.execute(
            "SELECT reason FROM effect_outbox WHERE client_order_id = ?",
            (harness.client_order_id,),
        ).fetchone()[0] == reason
        assert connection.execute(
            "SELECT COUNT(*) FROM shadow_account_fills WHERE client_order_id = ? "
            "AND liquidity_role = 'taker'", (harness.client_order_id,),
        ).fetchone()[0] == 0
    if not maker_filled:
        assert harness.effect_store.read_binding_telemetry()[-1].reasons == (reason,)
    assert not harness.scenario_store.read_ready_intents()
    again = harness.pipeline.run_once(NOW + timedelta(seconds=135))
    assert again.intent_errors == () and again.filled == 0


@pytest.mark.parametrize("missing", ["legacy", "p1"])
def test_nullable_acceptance_budget_does_not_invent_a_restart_limit(tmp_path, missing):
    from tests.auto_trade.app.test_entry_execution import _MEASURED_PASSIVE_STATISTICS

    statistics = _MEASURED_PASSIVE_STATISTICS
    if missing == "p1":
        statistics = replace(statistics, fill_probability=1.0)
    harness = _accept(tmp_path, passive_statistics=statistics)
    if missing == "legacy":
        with sqlite3.connect(harness.path) as connection:
            connection.execute(
                "UPDATE passive_order_projections SET wait_loss_budget_quote = NULL "
                "WHERE client_order_id = ?", (harness.client_order_id,),
            )
    assert harness.effect_store.read_passive_order(harness.client_order_id).wait_loss_budget_quote is None
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id, state=_tape(0.0, cursor=5, seconds=30.0),
        coverage_as_of=NOW + timedelta(seconds=125), expected_version=0,
        terminal_reason="expired",
    )
    reborn = _build(
        tmp_path, intent=_passive_intent(), seed_intent=False,
        passive_statistics=_wait_loss_sensitive_statistics(),
    )
    report = reborn.pipeline.run_once(NOW + timedelta(seconds=130))
    assert report.intent_errors == () and report.filled == 1
    assert reborn.effect_store.read_passive_order(harness.client_order_id).wait_loss_budget_quote is None


def test_review_exact_drift_case_uses_original_quote_budget_without_fresh_statistics(tmp_path):
    from auto_trade.execution_costs import compare_entry_execution_cost
    from tests.auto_trade.app.test_entry_execution import _MEASURED_PASSIVE_STATISTICS

    harness = _accept(tmp_path)
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    taker_price = 101.11011
    widened = compare_entry_execution_cost(
        side=harness.intent.side, bid_price=100.9, ask_price=101.1,
        limit_price=row.limit_price, rates=harness.pipeline._limits.cost_rates,
        maker_fee_leg_fraction=harness.pipeline._maker_fee_rate,
        taker_impact_quote=taker_price - 101.1,
        statistics=_MEASURED_PASSIVE_STATISTICS,
    )
    realized_bps = (taker_price - row.limit_price) / row.limit_price * 10000.0
    assert row.wait_loss_budget_quote == pytest.approx(88.034002 * 100.0 / 10000.0)
    # Fees/latency apply to depth VWAP, including the impact cross-terms.
    assert widened.wait_loss_budget_bps == pytest.approx(487.3667807942526, rel=1e-8)
    assert realized_bps == pytest.approx(121.132132, rel=1e-8)
    assert realized_bps < widened.wait_loss_budget_bps  # The former moving-budget test admitted it.
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id, state=_tape(0.0, cursor=5, seconds=30.0),
        coverage_as_of=NOW + timedelta(seconds=125), expected_version=0,
        terminal_reason="expired",
    )
    calls = []

    def newly_expired_cohort_is_unmeasured(*args):
        calls.append(args)
        return None  # Current expired order has no fallback observation yet.

    harness.pipeline._passive_statistics_source = newly_expired_cohort_is_unmeasured
    terminal = harness.effect_store.read_passive_order(harness.client_order_id)
    assert harness.pipeline._passive_wait_loss_reason(
        harness.intent, terminal, taker_price,
    ) == "passive_wait_loss_exceeded_budget"
    assert calls == []


@pytest.mark.parametrize("side_name", ["long", "short"])
@pytest.mark.parametrize(
    "budget,drift,denied",
    [(0.0, 0.0, False), (0.0, 0.01, True), (0.25, 0.25, False),
     (0.25, 0.26, True), (0.25, -0.5, False), (None, 2.0, False)],
)
def test_fixed_quote_budget_direction_zero_equality_and_missing_semantics(
    tmp_path, side_name, budget, drift, denied
):
    from auto_trade.strategy.models import Side
    from tests.auto_trade.app.test_entry_execution import _short_intent

    harness = _accept(tmp_path)
    side = Side(side_name)
    intent = harness.intent if side is Side.LONG else _short_intent()
    row = replace(
        harness.effect_store.read_passive_order(harness.client_order_id),
        side=side, limit_price=100.0, wait_loss_budget_quote=budget,
    )
    taker_price = row.limit_price + (drift if side is Side.LONG else -drift)
    assert harness.pipeline._passive_wait_loss_reason(intent, row, taker_price) == (
        "passive_wait_loss_exceeded_budget" if denied else None
    )
