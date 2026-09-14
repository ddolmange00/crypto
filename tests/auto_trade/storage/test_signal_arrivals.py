"""S7 — the durable SignalFlow plane: dedup, point-in-time census, and the co-shipped reaper.

This table is the highest row-rate addition in the tree (설계 §8.3-5), and the 2026-07-25 bot stall was
an observation plane with no reaper (24,159 rows / 124 MB / a Python row loop inside a write lock). So
the boundedness rules are pinned as hard as the measurement:

* **dedup** — ``(position_id, evidence_digest)`` is the PK, so re-observing the same candidate on every
  manage tick (5s ticks against 30s scans, candidates that never expire) costs ONE row;
* **census** — aggregated in SQL, truncated at the frame watermark (an arrival that postdates the frame
  is stored but invisible to it) and bounded below by the position's window;
* **reaper, three rules** — window expiry (every row's ``expires_at`` is finite), a position that is no
  longer open, and the full-close path deleting the rows inside the SAME transaction as the position
  row (the funding-ledger precedent);
* **bound** — N ticks of the same reads do not grow the table, and a closed position leaves nothing.
"""

from __future__ import annotations

import sqlite3
from datetime import timedelta

import pytest

from auto_trade.storage.effect_store import SqliteEffectStore
from auto_trade.position.secondary import SecondaryRelation
from auto_trade.position.signal_flow import SignalArrival
from auto_trade.strategies.models import Side
from tests.auto_trade.storage.test_funding_accrual import _full_reduce
from tests.auto_trade.storage.test_shadow_account_ledger import (
    NOW,
    _claim_entry,
    _entry_order_qty_10,
    _fill,
    _lease,
    _position_id,
    _position_row,
    _reduce,
)

WINDOW = 3600.0
POSITION = "scenario-1:leg1:BTCUSDT:long"


def _store(tmp_path, name="signal-arrivals.sqlite3"):
    return SqliteEffectStore(tmp_path / name, shadow_fee_rate=0.0), tmp_path / name


def _arrival(
    *,
    position_id: str = POSITION,
    digest: str = "digest-1",
    scenario_id: str = "scenario-fresh",
    strategy_id: str = "A_pullback_swing",
    symbol: str = "BTCUSDT",
    side: Side = Side.LONG,
    relation: SecondaryRelation = SecondaryRelation.SAME,
    available_offset_seconds: float = -30.0,
    observed_offset_seconds: float = 0.0,
    window_seconds: float = WINDOW,
    regime: str | None = None,
) -> SignalArrival:
    available_at = NOW + timedelta(seconds=available_offset_seconds)
    return SignalArrival(
        position_id=position_id,
        evidence_digest=digest,
        scenario_id=scenario_id,
        strategy_id=strategy_id,
        symbol=symbol,
        side=side,
        relation=relation,
        observed_at=NOW + timedelta(seconds=observed_offset_seconds),
        available_at=available_at,
        expires_at=available_at + timedelta(seconds=window_seconds),
        regime=regime,
    )


def _open_position_row(path, position_id: str = POSITION) -> None:
    """A minimal live position row, so the reaper's ORPHAN rule does not fire in expiry-only tests."""
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            INSERT OR IGNORE INTO shadow_account_positions (
                position_id, symbol, side, quantity, average_entry_price, position_version
            ) VALUES (?, 'BTCUSDT', 'long', 1.0, 100.0, 1)
            """,
            (position_id,),
        )


def _rows(path):
    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        return connection.execute(
            "SELECT * FROM position_signal_arrivals ORDER BY position_id, evidence_digest"
        ).fetchall()


def _census(store, *, as_of=None, window_seconds: float = WINDOW):
    return store.signal_flow_census(
        POSITION,
        as_of=NOW if as_of is None else as_of,
        window_seconds=window_seconds,
    )


# ── dedup ─────────────────────────────────────────────────────────────────────────────────────────


def test_the_same_evidence_is_one_row_however_often_it_is_re_observed(tmp_path) -> None:
    store, path = _store(tmp_path)

    assert store.record_signal_arrivals([_arrival()]) == 1
    # The scenario store keeps presenting the same candidate on every 5s manage tick.
    for tick in range(1, 6):
        assert (
            store.record_signal_arrivals(
                [_arrival(observed_offset_seconds=5.0 * tick)]
            )
            == 0
        )

    assert len(_rows(path)) == 1
    # The FIRST observation is kept (append-only semantics; a later tick never rewrites it).
    assert _rows(path)[0]["observed_at"] == pytest.approx(NOW.timestamp())


def test_a_different_evidence_from_the_same_weapon_is_its_own_row(tmp_path) -> None:
    # The blueprint digest folds the frame id, so a re-materialized setup arrives under a NEW digest —
    # counted as a new emission (which is what the λ̂ denominator counts too) and collapsed only on the
    # WEAPON axis by the census.
    store, path = _store(tmp_path)

    store.record_signal_arrivals([_arrival(digest="d1")])
    store.record_signal_arrivals([_arrival(digest="d2", available_offset_seconds=-20.0)])

    assert len(_rows(path)) == 2
    census = _census(store)
    assert census.same_count == 2
    assert census.same_weapons == 1


def test_each_position_keeps_its_own_view_of_one_evidence(tmp_path) -> None:
    store, path = _store(tmp_path)

    store.record_signal_arrivals(
        [
            _arrival(position_id="pos-a"),
            _arrival(position_id="pos-b"),
        ]
    )

    assert {row["position_id"] for row in _rows(path)} == {"pos-a", "pos-b"}


def test_an_arrival_older_than_the_recorded_frontier_is_not_re_attempted(tmp_path) -> None:
    # Work avoidance only (the PK is the guarantee): a back-dated arrival is skipped so a tick does not
    # re-attempt one insert per in-window candidate.
    store, path = _store(tmp_path)
    store.record_signal_arrivals([_arrival(digest="fresh", available_offset_seconds=-10.0)])

    assert (
        store.record_signal_arrivals(
            [_arrival(digest="older", available_offset_seconds=-600.0)]
        )
        == 0
    )
    assert [row["evidence_digest"] for row in _rows(path)] == ["fresh"]


def test_a_sibling_at_the_same_availability_instant_is_still_recorded(tmp_path) -> None:
    # Several candidates share one scan's availability instant, so the frontier test must not be strict.
    store, path = _store(tmp_path)
    store.record_signal_arrivals([_arrival(digest="a", available_offset_seconds=-10.0)])

    assert (
        store.record_signal_arrivals(
            [_arrival(digest="b", available_offset_seconds=-10.0)]
        )
        == 1
    )
    assert len(_rows(path)) == 2


# ── census: relations, weapons, point-in-time, window ─────────────────────────────────────────────


def test_the_census_separates_the_two_relations_and_counts_distinct_weapons(tmp_path) -> None:
    store, _ = _store(tmp_path)
    store.record_signal_arrivals(
        [
            _arrival(digest="s1", strategy_id="A_pullback_swing"),
            _arrival(digest="s2", strategy_id="A_pullback_swing"),
            _arrival(digest="s3", strategy_id="L1_fvg_reclaim_day"),
            _arrival(
                digest="o1",
                relation=SecondaryRelation.OPPOSITE,
                side=Side.SHORT,
                strategy_id="A6_breakdown_short_swing",
            ),
        ]
    )

    census = _census(store)

    assert (census.same_count, census.same_weapons) == (3, 2)
    assert (census.opposite_count, census.opposite_weapons) == (1, 1)


def test_a_correlated_row_is_counted_in_neither_side(tmp_path) -> None:
    # It is recorded for a future consumer (a real cluster map), never folded into the position's own
    # agree/oppose flow.
    store, _ = _store(tmp_path)
    store.record_signal_arrivals(
        [_arrival(digest="c1", relation=SecondaryRelation.CORRELATED, symbol="ETHUSDT")]
    )

    census = _census(store)

    assert (census.same_count, census.opposite_count) == (0, 0)


def test_an_arrival_that_postdates_the_frame_is_stored_but_not_counted(tmp_path) -> None:
    # PIT truncation — the S7 completion condition.
    store, path = _store(tmp_path)
    store.record_signal_arrivals(
        [_arrival(digest="future", available_offset_seconds=+5.0)]
    )

    assert len(_rows(path)) == 1
    assert _census(store).same_count == 0
    # ...and the very next frame, whose watermark has caught up, sees it.
    assert _census(store, as_of=NOW + timedelta(seconds=10)).same_count == 1


def test_an_arrival_outside_the_window_is_not_counted(tmp_path) -> None:
    store, _ = _store(tmp_path)
    store.record_signal_arrivals(
        [
            _arrival(digest="inside", available_offset_seconds=-(WINDOW - 1)),
            _arrival(digest="outside", available_offset_seconds=-(WINDOW + 1)),
        ]
    )

    assert _census(store).same_count == 1


def test_an_empty_plane_is_a_zero_census_not_an_error(tmp_path) -> None:
    store, _ = _store(tmp_path)

    census = _census(store)

    assert (census.same_count, census.same_weapons) == (0, 0)
    assert (census.opposite_count, census.opposite_weapons) == (0, 0)
    assert census.window_seconds == WINDOW


def test_the_census_refuses_a_naive_instant_or_a_bad_window(tmp_path) -> None:
    store, _ = _store(tmp_path)

    with pytest.raises(ValueError, match="as_of"):
        store.signal_flow_census(
            POSITION, as_of=NOW.replace(tzinfo=None), window_seconds=WINDOW
        )
    with pytest.raises(ValueError, match="window_seconds"):
        store.signal_flow_census(POSITION, as_of=NOW, window_seconds=0.0)


# ── reaper ────────────────────────────────────────────────────────────────────────────────────────


def test_the_reaper_deletes_rows_past_their_own_expiry(tmp_path) -> None:
    store, path = _store(tmp_path)
    _open_position_row(path)
    store.record_signal_arrivals(
        [
            _arrival(digest="short", window_seconds=60.0),
            _arrival(digest="long", window_seconds=WINDOW),
        ]
    )

    # +90s: the 60s-window row has expired, the 1h one has not.
    assert store.reap_signal_arrivals(NOW + timedelta(seconds=90)) == 1
    assert [row["evidence_digest"] for row in _rows(path)] == ["long"]


def test_the_reaper_deletes_rows_of_a_position_that_is_no_longer_open(tmp_path) -> None:
    # The crash-window backstop: it is what bounds the table by the OPEN position set.
    store, path = _store(tmp_path)
    store.record_signal_arrivals([_arrival()])

    assert store.reap_signal_arrivals(NOW) == 1
    assert _rows(path) == []


def test_the_reaper_refuses_a_naive_now(tmp_path) -> None:
    store, _ = _store(tmp_path)

    with pytest.raises(ValueError, match="now must be timezone-aware"):
        store.reap_signal_arrivals(NOW.replace(tzinfo=None))


def test_the_plane_stops_growing_under_repeated_ticks_and_is_emptied_by_the_reaper(
    tmp_path,
) -> None:
    # Boundedness, stated as the two facts that make it true: repeated observation adds nothing, and
    # every row is reachable by the clock reaper (no no-clock-expiry cohort exists).
    store, path = _store(tmp_path)
    _open_position_row(path)
    for tick in range(20):
        store.record_signal_arrivals(
            [
                _arrival(digest="d1", observed_offset_seconds=5.0 * tick),
                _arrival(digest="d2", observed_offset_seconds=5.0 * tick),
            ]
        )
    assert len(_rows(path)) == 2

    store.reap_signal_arrivals(NOW + timedelta(seconds=WINDOW + 1))

    assert _rows(path) == []


# ── the state-based half: a full close takes the plane with it ─────────────────────────────────────


def test_a_full_close_deletes_the_positions_arrivals_in_the_fill_transaction(
    tmp_path,
) -> None:
    path = tmp_path / "close-reap.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, decision = _entry_order_qty_10("sf-entry")
    store.prepare(entry_order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, entry_order, decision, lease)
    entry_projection = store.record_execution(
        _fill(entry_order, event_id="sf-entry-fill", price=100.0), lease
    )
    position_id = _position_id(entry_order)
    store.record_signal_arrivals(
        [_arrival(position_id=position_id, digest="live-1")]
    )
    assert len(_rows(path)) == 1

    close_order = _full_reduce(
        entry_order, entry_projection, quantity=10.0, client_order_id="sf-close"
    )
    store.prepare_management(close_order)
    store.record_execution(
        _fill(close_order, event_id="sf-close-fill", price=95.0, sequence=2), lease
    )

    # The position row is gone, and so is its arrival plane — one transaction, no orphan window.
    assert _position_row(path, position_id) is None
    assert _rows(path) == []


def test_a_partial_reduce_keeps_the_positions_arrivals(tmp_path) -> None:
    # Only a FULL close retires the plane: a reduced position is still open and still accumulating flow.
    path = tmp_path / "partial-keep.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, decision = _entry_order_qty_10("sf-partial-entry")
    store.prepare(entry_order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, entry_order, decision, lease)
    entry_projection = store.record_execution(
        _fill(entry_order, event_id="sf-partial-entry-fill", price=100.0), lease
    )
    position_id = _position_id(entry_order)
    store.record_signal_arrivals([_arrival(position_id=position_id, digest="live-1")])

    reduce_order = _reduce(
        entry_order, entry_projection, quantity=4.0, client_order_id="sf-partial-reduce"
    )
    store.prepare_management(reduce_order)
    store.record_execution(
        _fill(reduce_order, event_id="sf-partial-fill", price=101.0, sequence=2), lease
    )

    assert len(_rows(path)) == 1


def test_a_regime_conditioned_census_counts_only_that_regimes_arrivals(tmp_path) -> None:
    # S8 잔여 봉합 (검수 S2 axis mismatch): the numerator must share the λ̂ expectation's
    # conditioning cell. Arrivals recorded under another regime — or under NO regime (legacy
    # pre-slice rows) — stay stored but do not count in a conditioned census; the unconditioned
    # read keeps the old whole-window view.
    store, _ = _store(tmp_path)
    store.record_signal_arrivals(
        (
            _arrival(digest="d-trend-1", regime="trend"),
            _arrival(digest="d-trend-2", strategy_id="L1_fvg_reclaim_day", regime="trend"),
            _arrival(digest="d-transition", regime="transition"),
            _arrival(digest="d-legacy", regime=None),
        )
    )

    conditioned = store.signal_flow_census(
        POSITION, as_of=NOW, window_seconds=WINDOW, regime="trend"
    )
    assert (conditioned.same_count, conditioned.same_weapons) == (2, 2)

    other = store.signal_flow_census(
        POSITION, as_of=NOW, window_seconds=WINDOW, regime="transition"
    )
    assert (other.same_count, other.same_weapons) == (1, 1)

    blind = store.signal_flow_census(POSITION, as_of=NOW, window_seconds=WINDOW)
    assert (blind.same_count, blind.same_weapons) == (4, 2)
