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
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from auto_trade.execute.models import OrderAction
from auto_trade.infra.effect_store import ShadowFillRecord
from auto_trade.infra.observation_snapshots import SqliteObservationSnapshotStore
from auto_trade.learn.exit_review import (
    ExitReviewConflict,
    SqliteExitReviewStore,
    marks_to_post_exit_candles,
    verdict_for,
)
from auto_trade.learn.attribution import RegretKind
from auto_trade.manage.journal import ManageDecisionRecord
from auto_trade.strategy.models import Side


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

    def records_for_position(self, position_id: str) -> tuple[ManageDecisionRecord, ...]:
        return tuple(r for r in self._records if r.position_id == position_id)


class _RaisingMarkReader:
    def marks_after(self, symbol, after, *, until=None):
        raise RuntimeError("mark source unavailable")


def _mark_store(tmp_path) -> SqliteObservationSnapshotStore:
    return SqliteObservationSnapshotStore(tmp_path / "observation_snapshots.sqlite3")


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
    from auto_trade.learn.exit_review import ExitReviewRecord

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


# --------------------------------------------------------------------------- lookahead firewall


def test_verdict_store_not_imported_by_decision_plane():
    """The exit-review verdict must not flow into any decision — no decision-plane import of it."""
    src_root = Path("00_auto_trade/src/auto_trade")
    forbidden = ("auto_trade.learn.exit_review", "auto_trade.learn.attribution")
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
