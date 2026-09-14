"""M9-c LIVE exit-review plane: verdict classification, markout PIT, persistence, fail-soft, firewall.

Covers the live wiring of the post-hoc trade self-critique (learn/exit_review.py):
  * regret bucket -> operator verdict (good / regret / unevaluable) end-to-end from fills + marks;
  * markout maturity (full horizon vs wait-deadline backstop) and PIT bounds (no future mark);
  * durable round-trip + idempotency + conflict on a divergent re-write;
  * fail-soft (open position skipped, one bad position never aborts the batch);
  * the lookahead firewall (the verdict store is imported by no decision-plane package).
"""

from __future__ import annotations

import ast
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from auto_trade.execution.models import OrderAction
from auto_trade.storage.effect_store import ShadowFillRecord
from auto_trade.storage.observation_snapshots import SqliteObservationSnapshotStore
from auto_trade.research.learn.exit_review import (
    ExitReviewConflict,
    KillEpisodeReadError,
    LedgerKillEpisodeReader,
    SqliteExitReviewStore,
    marks_to_post_exit_candles,
    verdict_for,
)
from auto_trade.research.learn.attribution import RegretKind
from auto_trade.research.learn.counterfactual import (
    CounterfactualStatus,
    SqliteCounterfactualOutcomeStore,
)
from auto_trade.position.journal import ManageDecisionRecord
from auto_trade.strategies.models import Side


NOW = datetime(2026, 7, 20, 10, tzinfo=timezone.utc)
POSITION_ID = "scenario-1:leg1:BTCUSDT:long"


# --------------------------------------------------------------------------- fixtures


def _fill(
    event_id: str,
    action: OrderAction,
    quantity: float,
    observed_at: datetime,
    *,
    price: float,
    net_pnl: float | None = None,
    net_r: float | None = None,
    initial_risk_cash: float = 100.0,
    position_id: str = POSITION_ID,
) -> ShadowFillRecord:
    return ShadowFillRecord(
        event_id=event_id,
        client_order_id=f"order-{event_id}",
        position_id=position_id,
        action=action,
        side=Side.LONG if action in (OrderAction.ENTRY, OrderAction.ADD) else Side.SHORT,
        strategy_id="A_pullback_swing",
        regime="trend",
        position_side=Side.LONG,
        style="swing",
        correlation_cluster="btc-beta",
        quantity=quantity,
        price=price,
        realized_pnl=0.0 if net_pnl is None else net_pnl,
        fee_quote=0.0,
        initial_risk_cash=initial_risk_cash,
        allocated_entry_fee_quote=0.0,
        net_pnl=net_pnl,
        net_r=net_r,
        observed_at=observed_at,
        available_at=observed_at,
        funding_complete=True,
    )


def _winner_fills(exit_at: datetime, *, exit_price: float = 140.0) -> tuple[ShadowFillRecord, ...]:
    """LONG qty1 @100 (risk 100, per-unit-risk 100), closed +40 net (net_r 0.4)."""
    return (
        _fill("e1", OrderAction.ENTRY, 1.0, NOW, price=100.0),
        _fill("x1", OrderAction.REDUCE, 1.0, exit_at, price=exit_price,
              net_pnl=40.0, net_r=0.4),
    )


def _loser_fills(exit_at: datetime, *, exit_price: float = 90.0) -> tuple[ShadowFillRecord, ...]:
    """LONG qty1 @100 (risk 100), stopped -40 net (net_r -0.4)."""
    return (
        _fill("e1", OrderAction.ENTRY, 1.0, NOW, price=100.0),
        _fill("x1", OrderAction.REDUCE, 1.0, exit_at, price=exit_price,
              net_pnl=-40.0, net_r=-0.4),
    )


def _open_fills() -> tuple[ShadowFillRecord, ...]:
    """A funded but never-closed position (exit qty does not reconcile)."""
    return (_fill("e1", OrderAction.ENTRY, 1.0, NOW, price=100.0),)


class _FillReader:
    def __init__(self, fills: tuple[ShadowFillRecord, ...]) -> None:
        self._fills = fills

    def read_shadow_fills(self, *, as_of: datetime) -> tuple[ShadowFillRecord, ...]:
        return tuple(f for f in self._fills if f.observed_at <= as_of)


class _DecisionReader:
    def __init__(self, records: tuple[ManageDecisionRecord, ...] = ()) -> None:
        self._records = records

    def records_for_position(
        self, position_id: str, *, as_of: datetime
    ) -> tuple[ManageDecisionRecord, ...]:
        return tuple(
            r
            for r in self._records
            if r.position_id == position_id and r.available_at <= as_of
        )


class _RaisingMarkReader:
    def marks_after(self, symbol, after, *, until=None, observed_until=None):
        raise RuntimeError("mark source unavailable")


def _mark_store(tmp_path) -> SqliteObservationSnapshotStore:
    return SqliteObservationSnapshotStore(tmp_path / "observation_snapshots.sqlite3", knowledge_clock=lambda: NOW)


def _record_mark(
    store: SqliteObservationSnapshotStore, symbol: str, observed_at: datetime, price: float
) -> None:
    store.record(
        symbol,
        observed_at,
        captured_at=observed_at,
        frame_id=f"{symbol}:{observed_at.isoformat()}",
        data_health="HEALTHY",
        regime="trend",
        overlays="",
        condition_evidence="",
        condition_revision=1,
        level_book_quality="ok",
        levels_json="[]",
        mark_price=price,
    )


def _store(tmp_path, **kwargs) -> SqliteExitReviewStore:
    return SqliteExitReviewStore(
        tmp_path / "learning.sqlite3", horizon_bars=2, **kwargs
    )


# --------------------------------------------------------------------------- verdict mapping


def test_verdict_lookup_is_fixed_and_total():
    assert verdict_for(RegretKind.CAPTURED) == "good"
    assert verdict_for(RegretKind.CORRECT_INVALIDATION) == "good"
    # 손절 정당성 미입증(노이즈)은 "good"이 아니다 — 증거 없는 칭찬은 학습을 오염시킨다.
    assert verdict_for(RegretKind.INDECISIVE) == "inconclusive"
    assert verdict_for(RegretKind.INDECISIVE) != "good"
    assert verdict_for(RegretKind.MISSED_RUNNER) == "regret"
    assert verdict_for(RegretKind.PREMATURE_STOP) == "regret"
    assert verdict_for(RegretKind.UNEVALUABLE) == "unevaluable"
    # every RegretKind is covered (no missing bucket).
    for kind in RegretKind:
        assert verdict_for(kind) in {"good", "regret", "inconclusive", "unevaluable"}


# --------------------------------------------------------------------------- classification e2e


def test_winner_that_kept_running_is_missed_runner_regret(tmp_path):
    store = _store(tmp_path)
    marks = _mark_store(tmp_path)
    exit_at = NOW + timedelta(minutes=30)
    # Post-exit price keeps climbing well past exit(140)+0.25R(25)=165 -> markout final_r > tau.
    _record_mark(marks, "BTCUSDT", exit_at + timedelta(minutes=1), 168.0)
    _record_mark(marks, "BTCUSDT", exit_at + timedelta(minutes=2), 175.0)
    now = exit_at + timedelta(minutes=3)

    written = store.review_matured_positions(
        fill_reader=_FillReader(_winner_fills(exit_at)),
        decision_reader=_DecisionReader(),
        mark_reader=marks,
        now=now,
    )
    assert written == 1
    review = store.read(POSITION_ID)
    assert review is not None
    assert review.regret_kind == RegretKind.MISSED_RUNNER.value
    assert review.verdict == "regret"
    assert review.symbol == "BTCUSDT"
    assert review.side == "long"
    assert review.realized_net_r == pytest.approx(0.4)
    assert review.markout_evaluable is True
    assert review.markout_final_r == pytest.approx(0.35)  # (175-140)/100
    assert tuple(item[0] for item in review.source_fill_economics_refs) == (
        review.source_fill_event_ids
    )
    assert review.source_fill_economics_digest is not None
    assert review.source_decision_record_digest is not None


def test_exit_review_waits_for_exact_funding_coverage(tmp_path):
    store = _store(tmp_path)
    marks = _mark_store(tmp_path)
    exit_at = NOW + timedelta(minutes=30)
    fills = list(_winner_fills(exit_at))
    fills[-1] = replace(fills[-1], funding_complete=False)
    _record_mark(marks, "BTCUSDT", exit_at + timedelta(minutes=1), 168.0)
    _record_mark(marks, "BTCUSDT", exit_at + timedelta(minutes=2), 175.0)

    assert store.review_matured_positions(
        fill_reader=_FillReader(tuple(fills)),
        decision_reader=_DecisionReader(),
        mark_reader=marks,
        now=exit_at + timedelta(minutes=3),
    ) == 0
    assert store.read(POSITION_ID) is None


def test_winner_that_stalled_is_captured_good(tmp_path):
    store = _store(tmp_path)
    marks = _mark_store(tmp_path)
    exit_at = NOW + timedelta(minutes=30)
    # Price stays flat near the exit -> markout ~0 < tau -> CAPTURED (no regret).
    _record_mark(marks, "BTCUSDT", exit_at + timedelta(minutes=1), 140.5)
    _record_mark(marks, "BTCUSDT", exit_at + timedelta(minutes=2), 141.0)
    now = exit_at + timedelta(minutes=3)

    store.review_matured_positions(
        fill_reader=_FillReader(_winner_fills(exit_at)),
        decision_reader=_DecisionReader(),
        mark_reader=marks,
        now=now,
    )
    review = store.read(POSITION_ID)
    assert review.regret_kind == RegretKind.CAPTURED.value
    assert review.verdict == "good"


def test_loser_that_recovered_is_premature_stop_regret(tmp_path):
    store = _store(tmp_path)
    marks = _mark_store(tmp_path)
    exit_at = NOW + timedelta(minutes=30)
    # Stopped at 90; price then recovers past 90 + 0.25R -> markout > tau -> PREMATURE_STOP.
    _record_mark(marks, "BTCUSDT", exit_at + timedelta(minutes=1), 120.0)
    _record_mark(marks, "BTCUSDT", exit_at + timedelta(minutes=2), 130.0)
    now = exit_at + timedelta(minutes=3)

    store.review_matured_positions(
        fill_reader=_FillReader(_loser_fills(exit_at)),
        decision_reader=_DecisionReader(),
        mark_reader=marks,
        now=now,
    )
    review = store.read(POSITION_ID)
    assert review.regret_kind == RegretKind.PREMATURE_STOP.value
    assert review.verdict == "regret"
    assert review.realized_net_r == pytest.approx(-0.4)


# --------------------------------------------------------------------------- markout PIT / maturity


def test_future_mark_beyond_now_is_never_read(tmp_path):
    """A mark stamped AFTER the review clock (now) must not enter the markout (PIT upper bound)."""
    store = _store(tmp_path)
    marks = _mark_store(tmp_path)
    exit_at = NOW + timedelta(minutes=30)
    now = exit_at + timedelta(minutes=3)
    # Two in-window marks (mature) that stall -> CAPTURED; a THIRD mark AFTER now that would flip it
    # to MISSED_RUNNER if leaked.
    _record_mark(marks, "BTCUSDT", exit_at + timedelta(minutes=1), 141.0)
    _record_mark(marks, "BTCUSDT", exit_at + timedelta(minutes=2), 141.0)
    _record_mark(marks, "BTCUSDT", now + timedelta(minutes=5), 200.0)  # strictly after now

    store.review_matured_positions(
        fill_reader=_FillReader(_winner_fills(exit_at)),
        decision_reader=_DecisionReader(),
        mark_reader=marks,
        now=now,
    )
    review = store.read(POSITION_ID)
    # The post-now mark (200) was excluded, so the verdict is CAPTURED, not MISSED_RUNNER.
    assert review.regret_kind == RegretKind.CAPTURED.value


def test_pre_close_mark_is_not_counted_as_post_exit(tmp_path):
    """A mark at/before the close instant is excluded (only strictly-after marks are markout)."""
    store = _store(tmp_path)
    marks = _mark_store(tmp_path)
    exit_at = NOW + timedelta(minutes=30)
    # One mark BEFORE the close and one AT the close (both excluded), one after (counted).
    _record_mark(marks, "BTCUSDT", exit_at - timedelta(minutes=1), 300.0)
    _record_mark(marks, "BTCUSDT", exit_at, 300.0)
    _record_mark(marks, "BTCUSDT", exit_at + timedelta(minutes=1), 141.0)
    # Only 1 post-exit mark < horizon(2); force maturity via the wait deadline.
    store = _store(tmp_path, wait_deadline_seconds=60.0)
    now = exit_at + timedelta(minutes=5)

    store.review_matured_positions(
        fill_reader=_FillReader(_winner_fills(exit_at)),
        decision_reader=_DecisionReader(),
        mark_reader=marks,
        now=now,
    )
    review = store.read(POSITION_ID)
    # Markout uses only the single post-exit mark (141) -> ~0 -> CAPTURED, not the 300 pre-close spike.
    assert review.markout_final_r == pytest.approx(0.01)  # (141-140)/100
    assert review.regret_kind == RegretKind.CAPTURED.value


def test_not_yet_mature_position_is_skipped_then_reviewed_on_horizon(tmp_path):
    store = _store(tmp_path, wait_deadline_seconds=100_000.0)  # deadline far away
    marks = _mark_store(tmp_path)
    exit_at = NOW + timedelta(minutes=30)
    fills = _FillReader(_winner_fills(exit_at))

    # Only ONE post-exit mark so far (< horizon 2) and deadline not reached -> not reviewed.
    _record_mark(marks, "BTCUSDT", exit_at + timedelta(minutes=1), 141.0)
    assert store.review_matured_positions(
        fill_reader=fills, decision_reader=_DecisionReader(), mark_reader=marks,
        now=exit_at + timedelta(minutes=2),
    ) == 0
    assert store.read(POSITION_ID) is None

    # A second post-exit mark reaches the full horizon -> now reviewed.
    _record_mark(marks, "BTCUSDT", exit_at + timedelta(minutes=3), 142.0)
    assert store.review_matured_positions(
        fill_reader=fills, decision_reader=_DecisionReader(), mark_reader=marks,
        now=exit_at + timedelta(minutes=4),
    ) == 1
    assert store.read(POSITION_ID) is not None


def test_wait_deadline_backstop_records_unevaluable_when_no_marks(tmp_path):
    store = _store(tmp_path, wait_deadline_seconds=60.0)
    marks = _mark_store(tmp_path)  # no marks recorded at all
    exit_at = NOW + timedelta(minutes=30)
    now = exit_at + timedelta(minutes=5)  # past the deadline

    written = store.review_matured_positions(
        fill_reader=_FillReader(_winner_fills(exit_at)),
        decision_reader=_DecisionReader(),
        mark_reader=marks,
        now=now,
    )
    assert written == 1
    review = store.read(POSITION_ID)
    assert review.markout_evaluable is False
    assert review.regret_kind == RegretKind.UNEVALUABLE.value
    assert review.verdict == "unevaluable"
    assert review.realized_net_r == pytest.approx(0.4)  # economics still known


# --------------------------------------------------------------------------- persistence discipline


def test_open_position_is_not_reviewed(tmp_path):
    store = _store(tmp_path)
    marks = _mark_store(tmp_path)
    written = store.review_matured_positions(
        fill_reader=_FillReader(_open_fills()),
        decision_reader=_DecisionReader(),
        mark_reader=marks,
        now=NOW + timedelta(hours=2),
    )
    assert written == 0
    assert store.reviews() == ()


def test_review_is_idempotent_and_immutable(tmp_path):
    store = _store(tmp_path, wait_deadline_seconds=60.0)
    marks = _mark_store(tmp_path)
    exit_at = NOW + timedelta(minutes=30)
    _record_mark(marks, "BTCUSDT", exit_at + timedelta(minutes=1), 175.0)
    _record_mark(marks, "BTCUSDT", exit_at + timedelta(minutes=2), 176.0)
    fills = _FillReader(_winner_fills(exit_at))

    first = store.review_matured_positions(
        fill_reader=fills, decision_reader=_DecisionReader(), mark_reader=marks,
        now=exit_at + timedelta(minutes=3),
    )
    assert first == 1
    # A second run at a LATER now (more marks could exist) is a no-op — already reviewed, never
    # recomputed (immutable verdict).
    _record_mark(marks, "BTCUSDT", exit_at + timedelta(minutes=4), 999.0)
    second = store.review_matured_positions(
        fill_reader=fills, decision_reader=_DecisionReader(), mark_reader=marks,
        now=exit_at + timedelta(minutes=5),
    )
    assert second == 0
    assert len(store.reviews()) == 1


def test_divergent_verdict_rewrite_raises_conflict(tmp_path):
    store = _store(tmp_path)
    exit_at = NOW + timedelta(minutes=30)
    # Build one verdict directly, then present a DIFFERENT payload for the same position_id.
    from auto_trade.research.learn.exit_review import ExitReviewRecord

    base = ExitReviewRecord(
        position_id=POSITION_ID, symbol="BTCUSDT", side="long",
        opened_at=NOW, closed_at=exit_at, reviewed_at=exit_at + timedelta(minutes=3),
        holding_seconds=1800.0, decision_count=0, exit_channel="manage_reduce",
        realized_net_r=0.4, cost_r=0.0, markout_evaluable=True, markout_final_r=0.35,
        markout_horizon_bars=2, regret_kind=RegretKind.MISSED_RUNNER.value,
        regret_threshold_r=0.25, verdict="regret", reason="classified from net-R x markout",
        terminal_situation=None, terminal_action=None, terminal_reason=None,
    )
    assert store.record(base) is True
    assert store.record(base) is False  # identical -> idempotent
    diverged = ExitReviewRecord(**{**base.__dict__, "verdict": "good",
                                   "regret_kind": RegretKind.CAPTURED.value})
    with pytest.raises(ExitReviewConflict):
        store.record(diverged)


def test_exit_review_rejects_partial_v2_source_closure():
    from auto_trade.research.learn.exit_review import ExitReviewRecord, _source_digest

    with pytest.raises(ValueError, match="fill, decision, and mark provenance"):
        ExitReviewRecord(
            position_id=POSITION_ID, symbol="BTCUSDT", side="long",
            opened_at=NOW, closed_at=NOW + timedelta(minutes=30),
            reviewed_at=NOW + timedelta(minutes=33), holding_seconds=1800.0,
            decision_count=0, exit_channel="manage_reduce", realized_net_r=0.4,
            cost_r=0.0, markout_evaluable=True, markout_final_r=0.35,
            markout_horizon_bars=2, regret_kind=RegretKind.MISSED_RUNNER.value,
            regret_threshold_r=0.25, verdict="regret", reason="source closure probe",
            terminal_situation=None, terminal_action=None, terminal_reason=None,
            source_fill_event_ids=("fill-1",),
            source_fill_digest=_source_digest(("fill-1",)),
        )


def test_batch_is_failsoft_when_mark_source_raises(tmp_path):
    store = _store(tmp_path)
    exit_at = NOW + timedelta(minutes=30)
    # The mark reader raises for every position; the batch must not crash and writes nothing.
    written = store.review_matured_positions(
        fill_reader=_FillReader(_winner_fills(exit_at)),
        decision_reader=_DecisionReader(),
        mark_reader=_RaisingMarkReader(),
        now=exit_at + timedelta(minutes=3),
    )
    assert written == 0
    assert store.reviews() == ()


def test_unparseable_position_id_is_skipped(tmp_path):
    store = _store(tmp_path, wait_deadline_seconds=60.0)
    marks = _mark_store(tmp_path)
    exit_at = NOW + timedelta(minutes=30)
    bad = "onlyonesegment"
    fills = (
        _fill("e1", OrderAction.ENTRY, 1.0, NOW, price=100.0, position_id=bad),
        _fill("x1", OrderAction.REDUCE, 1.0, exit_at, price=140.0, net_pnl=40.0,
              net_r=0.4, position_id=bad),
    )
    written = store.review_matured_positions(
        fill_reader=_FillReader(fills),
        decision_reader=_DecisionReader(),
        mark_reader=marks,
        now=exit_at + timedelta(minutes=5),
    )
    assert written == 0


# --------------------------------------------------------------------------- markout candle adapter


def test_marks_to_post_exit_candles_skips_non_positive_and_carries_close():
    t = NOW
    candles = marks_to_post_exit_candles(
        [(t, 100.0), (t + timedelta(minutes=1), -5.0), (t + timedelta(minutes=2), 110.0)]
    )
    assert len(candles) == 2  # the -5.0 (non-positive) mark skipped
    assert candles[0].close == 100.0
    assert candles[1].close == 110.0
    assert candles[0].close_time > candles[0].open_time


def test_observation_marks_after_bounds(tmp_path):
    marks = _mark_store(tmp_path)
    base = NOW
    for i, price in enumerate((100.0, 101.0, 102.0, 103.0)):
        _record_mark(marks, "BTCUSDT", base + timedelta(minutes=i), price)
    # strictly-after lower bound + inclusive upper bound.
    got = marks.marks_after("BTCUSDT", base, until=base + timedelta(minutes=2))
    assert [p for _, p in got] == [101.0, 102.0]  # excludes the base mark and the minute-3 mark


def test_observation_marks_after_excludes_late_captured_backfill(tmp_path):
    marks = _mark_store(tmp_path)
    event_at = NOW + timedelta(minutes=1)
    marks.record(
        "BTCUSDT",
        event_at,
        captured_at=NOW + timedelta(minutes=10),
        frame_id="late-captured-mark",
        data_health="HEALTHY",
        regime="trend",
        overlays="",
        condition_evidence="",
        condition_revision=1,
        level_book_quality="ok",
        levels_json="[]",
        mark_price=101.0,
    )

    assert marks.marks_after(
        "BTCUSDT", NOW, until=NOW + timedelta(minutes=5)
    ) == []


def test_exit_review_rejects_future_available_fills_from_adversarial_reader(tmp_path):
    close_at = NOW + timedelta(minutes=1)
    cut = close_at + timedelta(minutes=10)
    future = cut + timedelta(hours=1)
    fills = tuple(
        replace(fill, available_at=future)
        for fill in _winner_fills(close_at)
    )
    store = _store(tmp_path)

    assert store.review_matured_positions(
        fill_reader=_FillReader(fills),
        decision_reader=_DecisionReader(),
        mark_reader=_mark_store(tmp_path),
        now=cut,
    ) == 0
    assert store.reviews() == ()


# --------------------------------------------------------------------------- lookahead firewall


def test_verdict_store_not_imported_by_decision_plane():
    """The exit-review verdict must not flow into any decision — no decision-plane import of it."""
    src_root = Path("00_auto_trade/src/auto_trade")
    forbidden = ("auto_trade.research.learn.exit_review", "auto_trade.research.learn.attribution")
    offenders = []
    for package in ("observe", "scenario", "strategy", "entry", "manage", "risk"):
        for path in (src_root / package).rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                mods = []
                if isinstance(node, ast.Import):
                    mods = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    mods = [node.module]
                if any(m.startswith(forbidden) for m in mods):
                    offenders.append(str(path))
    assert offenders == []


# ------------------------------------------------- P2-KX kill-exit counterfactual <-> outcome join


def _kill_event(
    *,
    sequence: str,
    observed_at: datetime,
    disposition: str = "flattened",
    net_r: float | None = -0.35,
    mark_only_net_r: float | None = -0.30,
    cost_r: float | None = 0.05,
    complete: bool = True,
    position_id: str = POSITION_ID,
    available_at: datetime | None = None,
    policy_version: str | None = None,
):
    from auto_trade.research.learn.events import build_event

    payload = {
        "reason": "drawdown:limit",
        "kill_epoch": 7,
        "mark": 100.0,
        "favorable_r": mark_only_net_r,
        "open_quantity": 1.0,
        "disposition": disposition,
        "complete": complete,
    }
    if net_r is not None:
        payload.update(
            {
                "net_r": net_r,
                "mark_only_net_r": mark_only_net_r,
                "cost_r": cost_r,
                "fill_model": "public_book_taker",
                "book_frame_id": "book-frame-kill-1",
                "book_digest": "book-content-digest-kill-1",
                "book_as_of": observed_at.isoformat(),
                "top_of_book_price": 100.0,
                "taker_fee_rate": 0.001,
                "latency_adverse_move_bps": 0.0,
                "book_impact_bps": 500.0,
                "reference_mark": 100.0,
                "executable_price": 95.0,
                "filled_quantity": 1.0,
                "slippage_bps": 500.0,
                "fee_quote": 0.1,
                "gross_pnl_quote": -5.0,
                "net_pnl_quote": -5.1,
                "incremental_gross_pnl_quote": -5.0,
                "incremental_net_pnl_quote": -5.1,
                "incremental_net_r": -0.051,
                "execution_cost_r": 0.051,
                "risk_cash_basis": 100.0,
            }
        )
    return build_event(
        event_type=(
            "kill_exit.flatten_estimate" if disposition == "flattened" else "kill_exit.would_flatten"
        ),
        source="manage",
        source_sequence=sequence,
        payload=payload,
        event_time=observed_at,
        observed_at=observed_at,
        ingested_at=observed_at,
        available_at=available_at or observed_at,
        schema_version=1,
        position_id=position_id,
        policy_version=policy_version,
    )


def _ledger_with(*events):
    from auto_trade.research.learn.ledger import InMemoryEventLedger

    ledger = InMemoryEventLedger()
    for event in events:
        ledger.append(event)
    return ledger


def _kill_reader(*events):
    from auto_trade.research.learn.exit_review import LedgerKillEpisodeReader

    return LedgerKillEpisodeReader(_ledger_with(*events))


def _mature_review(tmp_path, fills, *, exit_at, kill_reader=None, marks=None):
    store = _store(tmp_path)
    mark_store = marks or _mark_store(tmp_path)
    _record_mark(mark_store, "BTCUSDT", exit_at + timedelta(minutes=1), 141.0)
    _record_mark(mark_store, "BTCUSDT", exit_at + timedelta(minutes=2), 142.0)
    written = store.review_matured_positions(
        fill_reader=_FillReader(fills),
        decision_reader=_DecisionReader(),
        mark_reader=mark_store,
        now=exit_at + timedelta(minutes=3),
        kill_reader=kill_reader,
    )
    return store, written


def test_kill_episode_joins_the_actual_hold_outcome_by_epoch(tmp_path):
    # P2-KX ②: the kill said "flatten here"; the position was held to its real close. The verdict row
    # carries BOTH sides — the cost-honest flatten valuation and what holding actually produced —
    # keyed by the kill epoch, so 승격 판정이 실측 위에서 이뤄진다.
    exit_at = NOW + timedelta(minutes=30)
    kill_at = NOW + timedelta(minutes=10)
    store, written = _mature_review(
        tmp_path,
        _winner_fills(exit_at),
        exit_at=exit_at,
        kill_reader=_kill_reader(
            _kill_event(sequence="kill_exit_flatten_estimate:7:drawdown:limit:p", observed_at=kill_at)
        ),
    )
    assert written == 1
    review = store.read(POSITION_ID)
    assert review is not None
    assert review.kill_epoch == 7
    assert review.kill_reason == "drawdown:limit"
    assert review.kill_disposition == "flattened"
    assert review.kill_observed_at == kill_at
    assert review.kill_episode_count == 1
    assert review.kill_flatten_net_r == pytest.approx(-0.35)
    assert review.kill_flatten_cost_r == pytest.approx(0.05)
    # Hold (+0.4R realized) vs the flatten (-0.35R, entry fee 0 in this fixture): holding won by 0.75R.
    assert review.kill_hold_minus_flatten_r == pytest.approx(0.75)
    # The hold side keeps its multi-horizon markout / MAE-MFE arithmetic (the join adds, never replaces).
    assert review.realized_net_r == pytest.approx(0.4)
    assert review.markout_final_r is not None
    # Durable round trip: the sparse kill axes survive persistence.
    reopened = SqliteExitReviewStore(tmp_path / "learning.sqlite3", horizon_bars=2)
    rehydrated = reopened.read(POSITION_ID)
    assert rehydrated == review


def test_mature_exit_materializes_exact_kill_counterfactual_sources_and_economics(tmp_path):
    exit_at = NOW + timedelta(minutes=30)
    learning_db = tmp_path / "learning.sqlite3"
    counterfactuals = SqliteCounterfactualOutcomeStore(learning_db)
    store = SqliteExitReviewStore(
        learning_db,
        horizon_bars=2,
        counterfactual_store=counterfactuals,
    )
    marks = _mark_store(tmp_path)
    _record_mark(marks, "BTCUSDT", exit_at + timedelta(minutes=1), 141.0)
    _record_mark(marks, "BTCUSDT", exit_at + timedelta(minutes=2), 142.0)
    event = _kill_event(
        sequence="kill_exit_would_flatten:7:drawdown:limit:p",
        observed_at=NOW + timedelta(minutes=10),
        disposition="observed",
        policy_version="kill.v1",
    )
    assert store.review_matured_positions(
        fill_reader=_FillReader(_winner_fills(exit_at)),
        decision_reader=_DecisionReader(),
        mark_reader=marks,
        now=exit_at + timedelta(minutes=3),
        kill_reader=_kill_reader(event),
    ) == 1

    (outcome,) = counterfactuals.outcomes(as_of=exit_at + timedelta(minutes=3))
    assert outcome.status is CounterfactualStatus.EVALUABLE
    assert outcome.root_id == event.event_id
    assert outcome.actual_fill_event_ids == ("e1", "x1")
    assert outcome.market_source_ids == (
        "book:book-frame-kill-1",
        "book_digest:book-content-digest-kill-1",
        event.event_id,
    )
    assert outcome.gross_pnl_quote == pytest.approx(-5.0)
    assert outcome.fee_quote == pytest.approx(0.1)
    assert outcome.funding_quote == pytest.approx(0.0)
    assert outcome.slippage_quote == pytest.approx(5.0)
    assert outcome.net_pnl_quote == pytest.approx(-5.1)
    assert outcome.net_r == pytest.approx(-0.051)
    assert outcome.code_digest
    assert outcome.horizon_seconds == 0
    assert outcome.horizon_kind == "immediate_root_book"
    assert outcome.economics_basis == "post_root_incremental"
    assert outcome.reason == "exact_public_book_immediate_execution_cost"


def test_kill_join_is_absent_when_the_position_never_met_a_kill(tmp_path):
    # Byte-identical to a pre-slice row: no kill axes at all (never zero-filled).
    exit_at = NOW + timedelta(minutes=30)
    store, written = _mature_review(
        tmp_path,
        _winner_fills(exit_at),
        exit_at=exit_at,
        kill_reader=_kill_reader(
            _kill_event(
                sequence="kill_exit_flatten_estimate:7:drawdown:limit:other",
                observed_at=NOW + timedelta(minutes=10),
                position_id="scenario-9:leg1:ETHUSDT:long",
            )
        ),
    )
    assert written == 1
    review = store.read(POSITION_ID)
    assert review.kill_epoch is None
    assert review.kill_reason is None
    assert review.kill_hold_minus_flatten_r is None


def test_kill_episode_after_the_close_is_not_joined(tmp_path):
    # A kill that tripped AFTER this position closed says nothing about holding it.
    exit_at = NOW + timedelta(minutes=30)
    store, _ = _mature_review(
        tmp_path,
        _winner_fills(exit_at),
        exit_at=exit_at,
        kill_reader=_kill_reader(
            _kill_event(
                sequence="kill_exit_flatten_estimate:7:drawdown:limit:p",
                observed_at=exit_at + timedelta(minutes=1),
            )
        ),
    )
    assert store.read(POSITION_ID).kill_epoch is None


def test_kill_join_is_point_in_time_bounded_by_the_review_clock(tmp_path):
    # PIT: an episode whose knowledge becomes available AFTER the review clock is not visible to it.
    exit_at = NOW + timedelta(minutes=30)
    review_now = exit_at + timedelta(minutes=3)
    store, _ = _mature_review(
        tmp_path,
        _winner_fills(exit_at),
        exit_at=exit_at,
        kill_reader=_kill_reader(
            _kill_event(
                sequence="kill_exit_flatten_estimate:7:drawdown:limit:p",
                observed_at=NOW + timedelta(minutes=10),
                available_at=review_now + timedelta(minutes=1),
            )
        ),
    )
    assert store.read(POSITION_ID).kill_epoch is None


def test_incomparable_units_report_the_two_sides_but_no_delta(tmp_path):
    # An ADD re-based the risk unit -> the entry-leg flatten valuation and the blended realized net-R
    # are NOT in the same R. The join records both sides and refuses to invent a delta.
    exit_at = NOW + timedelta(minutes=30)
    fills = (
        _fill("e1", OrderAction.ENTRY, 1.0, NOW, price=100.0),
        _fill("a1", OrderAction.ADD, 1.0, NOW + timedelta(minutes=5), price=102.0),
        _fill("x1", OrderAction.REDUCE, 2.0, exit_at, price=140.0, net_pnl=40.0, net_r=0.4),
    )
    store, _ = _mature_review(
        tmp_path,
        fills,
        exit_at=exit_at,
        kill_reader=_kill_reader(
            _kill_event(
                sequence="kill_exit_flatten_estimate:7:drawdown:limit:p",
                observed_at=NOW + timedelta(minutes=10),
            )
        ),
    )
    review = store.read(POSITION_ID)
    assert review.kill_flatten_net_r == pytest.approx(-0.35)
    assert review.kill_hold_minus_flatten_r is None


def test_join_prefers_the_flattened_episode_over_an_earlier_observation(tmp_path):
    """S0 (2026-07-27): a position spanning a disposition change must report the decision that ENDED it.

    The join used to take the EARLIEST joinable episode unconditionally. A position held across a
    policy boundary (a dormant ``observed`` counterfactual early, then the ``flattened`` episode that
    actually closed it) therefore reported the counterfactual and BURIED the real exit — pooling
    evidence across exactly the boundary ``kill_policy_version`` exists to separate. A flatten is not
    an opinion about the position, it is what ended it, so it wins regardless of order.
    """
    exit_at = NOW + timedelta(minutes=30)
    observed_at = NOW + timedelta(minutes=5)
    flattened_at = NOW + timedelta(minutes=20)
    store, written = _mature_review(
        tmp_path,
        _winner_fills(exit_at),
        exit_at=exit_at,
        kill_reader=_kill_reader(
            _kill_event(
                sequence="kill_exit_would_flatten:6:drawdown:limit:p",
                observed_at=observed_at,
                disposition="observed",
                policy_version="kill_exit;flatten=manual:;observe=drawdown:",
            ),
            _kill_event(
                sequence="kill_exit_flatten_estimate:7:drawdown:limit:p",
                observed_at=flattened_at,
                disposition="flattened",
                policy_version="kill_exit;flatten=drawdown:+manual:;observe=-",
            ),
        ),
    )
    assert written == 1
    review = store.read(POSITION_ID)
    assert review.kill_disposition == "flattened"
    assert review.kill_observed_at == flattened_at  # NOT the earlier observation
    assert review.kill_episode_count == 2  # the earlier episode is still counted, not hidden
    assert len(review.kill_episode_source_refs) == 2
    assert review.kill_episode_source_digest is not None
    # And the policy that priced the SELECTED episode rides along (no silent pooling).
    assert review.kill_policy_version == "kill_exit;flatten=drawdown:+manual:;observe=-"


def test_join_falls_back_to_the_earliest_counterfactual_when_none_flattened(tmp_path):
    # Rule 2 is unchanged: with no real flatten, the earliest would-flatten is the decision instant.
    exit_at = NOW + timedelta(minutes=30)
    first = NOW + timedelta(minutes=5)
    store, _ = _mature_review(
        tmp_path,
        _winner_fills(exit_at),
        exit_at=exit_at,
        kill_reader=_kill_reader(
            _kill_event(
                sequence="kill_exit_would_flatten:6:drawdown:limit:p",
                observed_at=first,
                disposition="observed",
            ),
            _kill_event(
                sequence="kill_exit_would_flatten:7:drawdown:limit:p",
                observed_at=NOW + timedelta(minutes=20),
                disposition="observed",
            ),
        ),
    )
    review = store.read(POSITION_ID)
    assert review.kill_disposition == "observed"
    assert review.kill_observed_at == first
    assert review.kill_episode_count == 2


def test_missing_kill_policy_version_stays_none(tmp_path):
    # 결측을 값으로 위장하지 않는다: a legacy event with no policy stamp yields None, never "" or 0.
    exit_at = NOW + timedelta(minutes=30)
    store, _ = _mature_review(
        tmp_path,
        _winner_fills(exit_at),
        exit_at=exit_at,
        kill_reader=_kill_reader(
            _kill_event(
                sequence="kill_exit_flatten_estimate:7:drawdown:limit:p",
                observed_at=NOW + timedelta(minutes=10),
            )
        ),
    )
    review = store.read(POSITION_ID)
    assert review.kill_epoch == 7  # the episode DID join
    assert review.kill_policy_version is None
    # Sparse payload: an absent axis is omitted entirely, so a pre-slice row stays byte-identical.
    reopened = SqliteExitReviewStore(tmp_path / "learning.sqlite3", horizon_bars=2)
    assert reopened.read(POSITION_ID) == review


def test_mark_only_degraded_episode_joins_without_a_delta(tmp_path):
    # The book was unavailable at the kill instant -> no executable valuation. The episode is still
    # joined (the kill happened) but no comparison is fabricated from the mark.
    exit_at = NOW + timedelta(minutes=30)
    store, _ = _mature_review(
        tmp_path,
        _winner_fills(exit_at),
        exit_at=exit_at,
        kill_reader=_kill_reader(
            _kill_event(
                sequence="kill_exit_would_flatten:7:drawdown:limit:p",
                observed_at=NOW + timedelta(minutes=10),
                disposition="observed",
                net_r=None,
                complete=False,
            )
        ),
    )
    review = store.read(POSITION_ID)
    assert review.kill_disposition == "observed"
    assert review.kill_flatten_net_r is None
    assert review.kill_hold_minus_flatten_r is None


def test_kill_reader_failure_defers_immutable_verdict_instead_of_sealing_absence(tmp_path):
    class _RaisingKillReader:
        def kill_episodes(self, *, as_of):
            raise RuntimeError("evidence ledger unavailable")

    exit_at = NOW + timedelta(minutes=30)
    store, written = _mature_review(
        tmp_path,
        _winner_fills(exit_at),
        exit_at=exit_at,
        kill_reader=_RaisingKillReader(),
    )
    assert written == 0
    assert store.read(POSITION_ID) is None


def test_concrete_kill_reader_rejects_a_partial_namespace_read() -> None:
    class _PartialLedger:
        def events_by_source_prefix(self, source, namespace):
            if namespace == "kill_exit_would_flatten:":
                raise OSError("one evidence namespace is unavailable")
            return ()

    with pytest.raises(KillEpisodeReadError, match="namespace read failed"):
        LedgerKillEpisodeReader(_PartialLedger()).kill_episodes(as_of=NOW)


def test_new_review_binds_exact_fill_decision_and_mark_sources(tmp_path):
    exit_at = NOW + timedelta(minutes=30)
    store, written = _mature_review(tmp_path, _winner_fills(exit_at), exit_at=exit_at)
    assert written == 1
    review = store.read(POSITION_ID)
    assert review is not None
    assert review.source_fill_event_ids == ("e1", "x1")
    assert review.source_fill_digest
    assert review.source_decision_digest
    assert review.source_mark_count is not None
    assert review.source_mark_digest
    assert review.review_code_digest
    assert review.review_config_digest


def test_exit_review_is_not_pit_visible_before_its_postcommit_seal(tmp_path):
    exit_at = NOW + timedelta(minutes=30)
    review_now = exit_at + timedelta(minutes=3)
    visible_at = review_now + timedelta(minutes=10)
    store = _store(tmp_path, knowledge_clock=lambda: visible_at)
    marks = _mark_store(tmp_path)
    _record_mark(marks, "BTCUSDT", exit_at + timedelta(minutes=1), 141.0)
    _record_mark(marks, "BTCUSDT", exit_at + timedelta(minutes=2), 142.0)
    assert store.review_matured_positions(
        fill_reader=_FillReader(_winner_fills(exit_at)),
        decision_reader=_DecisionReader(),
        mark_reader=marks,
        now=review_now,
    ) == 1

    assert store.reviews(as_of=visible_at - timedelta(microseconds=1)) == ()
    assert len(store.reviews(as_of=visible_at)) == 1
