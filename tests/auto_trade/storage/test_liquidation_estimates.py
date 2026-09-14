"""U5 — the sealed estimate plane: visibility, idempotence, and the evaluation gate.

The store's job is not storage, it is SEALING: a surface must become unchangeable before the
window it predicts starts happening, and a score must be impossible to compute early or twice.
Each test below locks one of those, because every one of them is a way a self-evaluating model
quietly grades itself.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.storage.liquidation_estimates import (
    _EVALUATION_MAX_ATTEMPTS,
    SqliteLiquidationEstimateStore,
)
from auto_trade.market_data.liquidation_estimate import (
    ESTIMATE_STATUS_ESTIMATED,
    ESTIMATE_STATUS_REFUSED,
    FORCE_ORDER_DENOMINATOR_BASIS,
    SIDE_LONG_LIQ,
    LiquidationCell,
    LiquidationEstimate,
    LiquidationEstimateEvaluation,
)

NOW = datetime(2026, 9, 13, 12, 0, tzinfo=timezone.utc)


def cell(low: float = 99_000.0, high: float = 99_100.0, expected: float = 1_000_000.0,
         decision_at: datetime = NOW) -> LiquidationCell:
    return LiquidationCell(
        venue="binance_usdm", symbol="BTCUSDT", side=SIDE_LONG_LIQ,
        price_bin_low=low, price_bin_high=high, leverage_bucket="mid_10_25x",
        expected_notional=expected, confidence=0.4,
        created_at=decision_at, available_at=decision_at, asof_decision_time=decision_at,
        source_receipt_ids=("receipt-1",), decay_half_life_seconds=28800.0,
    )


def surface(decision_at: datetime = NOW, *, cells=None,
            status: str = ESTIMATE_STATUS_ESTIMATED, reason: str = "assumption_conditional_estimate",
            marker: str = "a") -> LiquidationEstimate:
    return LiquidationEstimate(
        symbol="BTCUSDT", venue="binance_usdm", decision_at=decision_at, mark=100_000.0,
        cells=tuple(cells if cells is not None else (cell(decision_at=decision_at),)),
        assumptions={"leverage_prior": {"version": "engineering_prior_v1_major"}, "marker": marker},
        policy_version="liquidation_estimate_v1", status=status, reason=reason,
    )


def evaluation(digest: str, *, horizon: int = 3600, at: datetime | None = None,
               prints: int = 2) -> LiquidationEstimateEvaluation:
    return LiquidationEstimateEvaluation(
        estimate_digest=digest, symbol="BTCUSDT", decision_at=NOW, horizon_seconds=horizon,
        evaluated_at=at or NOW + timedelta(seconds=horizon), prints_observed=prints,
        prints_notional=500_000.0, captured_notional=200_000.0, capture_ratio=0.4, topk=5,
        topk_precision=0.2, topk_recall=0.4, price_err_atr_median=1.25, brier=0.3,
        sampling_saturation=prints / horizon,
    )


@pytest.fixture()
def store(tmp_path):
    clock = {"now": NOW}
    instance = SqliteLiquidationEstimateStore(
        tmp_path / "liq.sqlite3", knowledge_clock=lambda: clock["now"]
    )
    instance.clock = clock  # type: ignore[attr-defined]
    try:
        yield instance
    finally:
        instance.close()


def test_a_recorded_surface_is_sealed_visible_and_reads_back_whole(store):
    store.clock["now"] = NOW + timedelta(seconds=1)
    digest = store.record(surface(), available_at=NOW + timedelta(seconds=1))
    latest = store.latest("BTCUSDT", as_of=NOW + timedelta(minutes=1))
    assert latest is not None
    assert latest["estimate_id"] == digest
    assert latest["status"] == ESTIMATE_STATUS_ESTIMATED
    assert latest["cell_count"] == 1
    assert latest["visible_at"] is not None
    assert latest["assumptions"]["leverage_prior"]["version"] == "engineering_prior_v1_major"
    assert latest["cells"][0]["price_bin_low"] == 99_000.0
    # The rehydrated cells are the same objects the evaluation lane will score.
    cells = store.cells(digest)
    assert len(cells) == 1 and cells[0].price_bin_low == 99_000.0


def test_a_surface_is_invisible_to_a_reader_whose_cutoff_precedes_its_seal(store):
    store.clock["now"] = NOW + timedelta(minutes=10)
    store.record(surface(), available_at=NOW + timedelta(minutes=10))
    # The surface DESCRIBES NOW, but the process could not answer for it until 10 minutes later.
    assert store.latest("BTCUSDT", as_of=NOW + timedelta(minutes=5)) is None
    assert store.latest("BTCUSDT", as_of=NOW + timedelta(minutes=15)) is not None


def test_the_same_surface_recorded_twice_is_one_row(store):
    store.clock["now"] = NOW + timedelta(seconds=1)
    first = store.record(surface(), available_at=NOW + timedelta(seconds=1))
    second = store.record(surface(), available_at=NOW + timedelta(seconds=2))
    assert first == second
    assert len(store.recent("BTCUSDT", as_of=NOW + timedelta(minutes=1), limit=10)) == 1


def test_a_surface_cannot_claim_availability_before_the_instant_it_describes(store):
    with pytest.raises(ValueError, match="availability precedes"):
        store.record(surface(), available_at=NOW - timedelta(seconds=1))


def test_a_refused_surface_is_stored_with_its_reason_and_never_scheduled_for_scoring(store):
    store.clock["now"] = NOW + timedelta(seconds=1)
    store.record(
        surface(cells=(), status=ESTIMATE_STATUS_REFUSED,
                reason="maintenance_bracket_table_missing"),
        available_at=NOW + timedelta(seconds=1),
    )
    latest = store.latest("BTCUSDT", as_of=NOW + timedelta(minutes=1))
    assert latest["status"] == ESTIMATE_STATUS_REFUSED
    assert latest["reason"] == "maintenance_bracket_table_missing"
    due = store.due_evaluations(now=NOW + timedelta(days=2), horizons_seconds=(3600,))
    assert due == []


# -- the evaluation gate ------------------------------------------------------


def test_a_surface_is_due_only_after_its_horizon_has_actually_closed(store):
    store.clock["now"] = NOW + timedelta(seconds=1)
    digest = store.record(surface(), available_at=NOW + timedelta(seconds=1))
    assert store.due_evaluations(now=NOW + timedelta(minutes=59), horizons_seconds=(3600,)) == []
    due = store.due_evaluations(now=NOW + timedelta(minutes=61), horizons_seconds=(3600,))
    assert [item["estimate_id"] for item in due] == [digest]
    assert due[0]["horizon_seconds"] == 3600


def test_an_unsealed_surface_is_never_due_however_old_its_horizon_is(store):
    """A committed-but-unsealed row participates in dedup and in nothing else."""
    store.clock["now"] = NOW + timedelta(seconds=1)
    store.record(surface(), available_at=NOW + timedelta(seconds=1))
    with store._connect() as connection:  # noqa: SLF001 — simulating an interrupted seal
        connection.execute("UPDATE liquidation_estimates_v1 SET visible_at_us = NULL")
    assert store.due_evaluations(now=NOW + timedelta(days=2), horizons_seconds=(3600,)) == []


def test_each_horizon_is_scheduled_once_and_retires_when_it_is_scored(store):
    store.clock["now"] = NOW + timedelta(seconds=1)
    digest = store.record(surface(), available_at=NOW + timedelta(seconds=1))
    later = NOW + timedelta(days=2)
    due = store.due_evaluations(now=later, horizons_seconds=(3600, 14400), limit=10)
    assert sorted(item["horizon_seconds"] for item in due) == [3600, 14400]
    assert store.record_evaluation(evaluation(digest, horizon=3600)) is True
    remaining = store.due_evaluations(now=later, horizons_seconds=(3600, 14400), limit=10)
    assert [item["horizon_seconds"] for item in remaining] == [14400]


def test_a_second_score_for_the_same_horizon_is_refused_not_overwritten(store):
    """Re-scoring would replace a point-in-time score with a hindsight one."""
    store.clock["now"] = NOW + timedelta(seconds=1)
    digest = store.record(surface(), available_at=NOW + timedelta(seconds=1))
    assert store.record_evaluation(evaluation(digest, prints=2)) is True
    assert store.record_evaluation(evaluation(digest, prints=99)) is False
    rows = store.evaluations("BTCUSDT", as_of=NOW + timedelta(days=2))
    assert len(rows) == 1 and rows[0]["prints_observed"] == 2


def test_a_score_that_precedes_its_horizon_is_refused_by_the_store_too(store):
    store.clock["now"] = NOW + timedelta(seconds=1)
    digest = store.record(surface(), available_at=NOW + timedelta(seconds=1))
    with pytest.raises(ValueError, match="precedes the horizon"):
        store.record_evaluation(
            evaluation(digest, horizon=3600, at=NOW + timedelta(minutes=30))
        )


def test_scoring_a_surface_that_was_never_recorded_is_refused(store):
    with pytest.raises(ValueError, match="never recorded"):
        store.record_evaluation(evaluation("not-a-stored-digest"))


def test_a_stored_score_keeps_the_sampled_denominator_label(store):
    store.clock["now"] = NOW + timedelta(seconds=1)
    digest = store.record(surface(), available_at=NOW + timedelta(seconds=1))
    store.record_evaluation(evaluation(digest))
    row = store.evaluations("BTCUSDT", as_of=NOW + timedelta(days=2))[0]
    assert row["denominator_basis"] == FORCE_ORDER_DENOMINATOR_BASIS
    assert row["capture_ratio"] == pytest.approx(0.4)
    assert row["brier"] == pytest.approx(0.3)


def test_recent_returns_newest_first_and_respects_its_limit(store):
    for minute in range(4):
        moment = NOW + timedelta(minutes=minute)
        store.clock["now"] = moment + timedelta(seconds=1)
        store.record(surface(moment, cells=(cell(decision_at=moment),), marker=str(minute)),
                     available_at=moment + timedelta(seconds=1))
    rows = store.recent("BTCUSDT", as_of=NOW + timedelta(hours=1), limit=2)
    assert [row["decision_at"] for row in rows] == [NOW + timedelta(minutes=3),
                                                    NOW + timedelta(minutes=2)]


# -- A6 #5: a score cannot exist before the surface it grades is knowable ----


def test_a_score_cannot_be_written_before_its_estimate_becomes_knowable(store):
    """A6 #5 counter-example: decided 12:00, sealed visible 14:00, scored at 13:00.

    The horizon check alone let that through, and then ``latest(as_of=13:00)`` correctly said
    "no surface" while ``evaluations(as_of=13:00)`` handed back a score for it. A score is a
    statement ABOUT a row; it cannot be knowable before the row is.
    """
    store.clock["now"] = NOW + timedelta(hours=2)  # sealed visible at 14:00
    digest = store.record(surface(), available_at=NOW)
    row = store.latest("BTCUSDT", as_of=NOW + timedelta(hours=3))
    assert row["visible_at"] == NOW + timedelta(hours=2)
    assert store.latest("BTCUSDT", as_of=NOW + timedelta(hours=1)) is None

    with pytest.raises(ValueError, match="became knowable"):
        store.record_evaluation(evaluation(digest, at=NOW + timedelta(hours=1)))
    # At or after the seal it is accepted - the gate is the visibility, not a blanket refusal.
    assert store.record_evaluation(evaluation(digest, at=NOW + timedelta(hours=2))) is True


def test_a_score_written_around_the_api_is_still_invisible_before_its_estimate(store):
    """Defense in depth: the READ checks both visibilities, not only the write path.

    A row written by an older build (or by hand) must not be able to surface a score at an
    instant where its own estimate reads as absent.
    """
    store.clock["now"] = NOW + timedelta(hours=2)
    digest = store.record(surface(), available_at=NOW)
    scored_at = NOW + timedelta(hours=1)
    raw = sqlite3.connect(store._path)  # noqa: SLF001 - simulating a pre-fix row
    try:
        raw.execute(
            "INSERT INTO liquidation_estimate_evaluations_v1 (estimate_id, horizon_seconds, symbol,"
            " evaluated_at_us, prints_observed, prints_notional, captured_notional, capture_ratio,"
            " topk, topk_precision, topk_recall, price_err_atr_median, brier, sampling_saturation,"
            " denominator_basis, metrics_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (digest, 3600, "BTCUSDT", int(scored_at.timestamp() * 1_000_000), 2, 1.0, 1.0, 1.0,
             5, None, None, None, None, None, FORCE_ORDER_DENOMINATOR_BASIS, "{}"),
        )
        raw.commit()
    finally:
        raw.close()
    assert store.latest("BTCUSDT", as_of=scored_at) is None
    assert store.evaluations("BTCUSDT", as_of=scored_at) == []
    # Once the surface is knowable, so is its score.
    assert len(store.evaluations("BTCUSDT", as_of=NOW + timedelta(hours=3))) == 1


# -- A6 #3: a score that keeps failing is retired, not retried forever -------


def test_a_repeatedly_failing_score_is_retired_from_the_due_queue(store):
    """A6 #3: the failing pair is the OLDEST, and the queue is ordered oldest-first.

    Without a durable terminus it occupies the page on every tick for the life of the row, so a
    single deterministic failure starves every surface behind it - which is exactly what the
    boundary bug did (two passes, 0 written, 3 waiting).
    """
    store.clock["now"] = NOW + timedelta(seconds=1)
    digest = store.record(surface(), available_at=NOW + timedelta(seconds=1))
    later = NOW + timedelta(days=2)

    def due_ids():
        return [item["estimate_id"] for item in store.due_evaluations(
            now=later, horizons_seconds=(3600,), limit=8)]

    assert due_ids() == [digest]
    for attempt in range(1, _EVALUATION_MAX_ATTEMPTS):
        assert store.record_evaluation_failure(
            digest, 3600, reason="ValueError: print outside horizon", at=later
        ) == attempt
        assert due_ids() == [digest]  # below the cap it is still owed a retry
    assert store.record_evaluation_failure(
        digest, 3600, reason="ValueError: print outside horizon", at=later
    ) == _EVALUATION_MAX_ATTEMPTS
    assert due_ids() == []

    ledger = store.evaluation_failure(digest, 3600)
    assert ledger["retired"] is True
    assert ledger["attempts"] == _EVALUATION_MAX_ATTEMPTS
    assert "print outside horizon" in ledger["last_reason"]
    # Retiring one horizon never retires the others.
    assert [item["estimate_id"] for item in store.due_evaluations(
        now=later, horizons_seconds=(3600, 14400), limit=8)] == [digest]


def test_a_score_that_finally_succeeds_leaves_its_failure_receipts_standing(store):
    """A6b #4: a past attempt is a FACT, and a later success does not un-happen it.

    U5b deleted the ledger row on success, which is the in-place mutation the append-only
    receipts exist to stop. The pair leaves the queue because it now has a score, and the reader
    is told ``scored`` so "retired and still broken" stays distinguishable from "retired, fixed".
    """
    store.clock["now"] = NOW + timedelta(seconds=1)
    digest = store.record(surface(), available_at=NOW + timedelta(seconds=1))
    store.record_evaluation_failure(digest, 3600, reason="transient", at=NOW + timedelta(days=1))
    ledger = store.evaluation_failure(digest, 3600)
    assert ledger["attempts"] == 1 and ledger["scored"] is False

    store.clock["now"] = NOW + timedelta(days=1)
    assert store.record_evaluation(evaluation(digest, at=NOW + timedelta(days=1))) is True
    after = store.evaluation_failure(digest, 3600)
    assert after["attempts"] == 1          # the receipt survives
    assert after["scored"] is True         # and the reader can see it was resolved
    assert store.due_evaluations(
        now=NOW + timedelta(days=2), horizons_seconds=(3600,), limit=8
    ) == []


# -- A6 #8: the ATR the surface was built with travels with the due row ------


def test_a_due_row_carries_the_atr_the_surface_was_built_with(store):
    store.clock["now"] = NOW + timedelta(seconds=1)
    with_atr = LiquidationEstimate(
        symbol="BTCUSDT", venue="binance_usdm", decision_at=NOW, mark=100_000.0,
        cells=(cell(),), assumptions={"coverage": {"atr_1h": 412.5}},
        policy_version="liquidation_estimate_v1", status=ESTIMATE_STATUS_ESTIMATED,
        reason="assumption_conditional_estimate",
    )
    digest = store.record(with_atr, available_at=NOW + timedelta(seconds=1))
    due = store.due_evaluations(now=NOW + timedelta(days=2), horizons_seconds=(3600,), limit=8)
    assert [item["estimate_id"] for item in due] == [digest]
    assert due[0]["atr_1h"] == 412.5
    # A surface whose ATR was unavailable says so rather than inventing one.
    without_at = NOW + timedelta(minutes=1)
    without = LiquidationEstimate(
        symbol="BTCUSDT", venue="binance_usdm", decision_at=without_at, mark=100_000.0,
        cells=(cell(decision_at=without_at),), assumptions={"coverage": {"atr_1h": None}},
        policy_version="liquidation_estimate_v1", status=ESTIMATE_STATUS_ESTIMATED,
        reason="assumption_conditional_estimate",
    )
    second = store.record(without, available_at=without_at)
    due = store.due_evaluations(now=NOW + timedelta(days=2), horizons_seconds=(3600,), limit=8)
    assert {item["estimate_id"]: item["atr_1h"] for item in due}[second] is None


def test_pruning_removes_the_failure_ledger_with_its_surface(store):
    store.clock["now"] = NOW + timedelta(seconds=1)
    digest = store.record(surface(), available_at=NOW + timedelta(seconds=1))
    store.record_evaluation_failure(digest, 3600, reason="boom", at=NOW + timedelta(days=1))
    assert store.prune(NOW + timedelta(days=1)) == 1
    assert store.evaluation_failure(digest, 3600) is None


# -- A6b #4: the failure ledger and the scores both carry a physical clock ---


def test_the_failure_ledger_answers_for_a_past_instant_instead_of_rewriting_it(store):
    """A6b #4 repro: 1 pending at 13:00 -> three failures at 15:00 -> 13:00 now shows 0.

    A counter that is overwritten in place has no past: adding a time filter to it could not
    reconstruct the attempts, because the attempts were never rows. Append-only receipts with
    their own ``available_at`` make "what did the queue hold at 13:00" answerable.
    """
    store.clock["now"] = NOW + timedelta(seconds=1)
    digest = store.record(surface(), available_at=NOW + timedelta(seconds=1))
    one = NOW + timedelta(hours=1)     # the "13:00" reader
    three = NOW + timedelta(hours=3)   # the "15:00" writer

    def pending(as_of):
        return len(store.due_evaluations(
            now=as_of, horizons_seconds=(3600,), limit=8))

    assert pending(one) == 1
    store.clock["now"] = three
    for attempt in range(1, _EVALUATION_MAX_ATTEMPTS + 1):
        assert store.record_evaluation_failure(
            digest, 3600, reason="boom-%d" % attempt, at=three
        ) == attempt
    # Retired from NOW on ...
    assert pending(three + timedelta(seconds=1)) == 0
    # ... but 13:00 still held one pending, because at 13:00 none of those attempts existed.
    assert pending(one) == 1
    assert store.evaluation_failure(digest, 3600, as_of=one) is None
    assert store.evaluation_failure(digest, 3600, as_of=three)["attempts"] == _EVALUATION_MAX_ATTEMPTS


def test_a_backwards_failure_clock_is_refused_rather_than_written(store):
    """The other half: a caller handing back an earlier clock is a fault, not a late arrival."""
    store.clock["now"] = NOW + timedelta(seconds=1)
    digest = store.record(surface(), available_at=NOW + timedelta(seconds=1))
    store.clock["now"] = NOW + timedelta(hours=3)
    store.record_evaluation_failure(digest, 3600, reason="first", at=NOW + timedelta(hours=3))
    store.clock["now"] = NOW + timedelta(hours=1)
    with pytest.raises(ValueError, match="regressed"):
        store.record_evaluation_failure(digest, 3600, reason="rewind", at=NOW + timedelta(hours=1))
    # Nothing was written, so the count is untouched.
    assert store.evaluation_failure(digest, 3600)["attempts"] == 1


def test_a_score_is_invisible_before_the_instant_it_was_physically_written(store):
    """A6b #4: sealed 12:00, stored 15:00 claiming ``evaluated_at=13:00`` — invisible at 13:00.

    ``evaluated_at`` is what a score SPEAKS FOR; ``available_at`` is when the process could first
    answer for it. Without the second clock a score written two hours later was already visible
    to a reader standing at the instant it claimed.
    """
    store.clock["now"] = NOW + timedelta(seconds=1)
    digest = store.record(surface(), available_at=NOW + timedelta(seconds=1))
    claimed = NOW + timedelta(hours=1)
    written_at = NOW + timedelta(hours=3)
    store.clock["now"] = written_at
    assert store.record_evaluation(evaluation(digest, at=claimed)) is True

    assert store.evaluations("BTCUSDT", as_of=claimed) == []
    assert store.evaluations("BTCUSDT", as_of=written_at - timedelta(seconds=1)) == []
    visible = store.evaluations("BTCUSDT", as_of=written_at)
    assert len(visible) == 1
    assert visible[0]["evaluated_at"] == claimed
    assert visible[0]["available_at"] == written_at


def test_the_evaluation_availability_column_is_added_to_an_existing_store(tmp_path):
    """Additive migration: a pre-migration row keeps NULL and reads as available when evaluated.

    That fallback is the honest reading for a row whose write instant was never recorded, and it
    applies ONLY to those rows — anything written after the migration carries a real clock.
    """
    path = tmp_path / "legacy.sqlite3"
    clock = {"now": NOW + timedelta(seconds=1)}
    first = SqliteLiquidationEstimateStore(path, knowledge_clock=lambda: clock["now"])
    try:
        digest = first.record(surface(), available_at=NOW + timedelta(seconds=1))
    finally:
        first.close()

    # Simulate the pre-U5c shape: drop the column's value and re-create the old failure table.
    raw = sqlite3.connect(str(path))
    try:
        raw.execute(
            "INSERT INTO liquidation_estimate_evaluations_v1 (estimate_id, horizon_seconds,"
            " symbol, evaluated_at_us, available_at_us, prints_observed, prints_notional,"
            " captured_notional, capture_ratio, topk, topk_precision, topk_recall,"
            " price_err_atr_median, brier, sampling_saturation, denominator_basis, metrics_json)"
            " VALUES (?,?,?,?,NULL,?,?,?,?,?,?,?,?,?,?,?,?)",
            (digest, 3600, "BTCUSDT", int((NOW + timedelta(hours=1)).timestamp() * 1_000_000),
             1, 1.0, 1.0, 1.0, 5, None, None, None, None, None,
             FORCE_ORDER_DENOMINATOR_BASIS, "{}"),
        )
        raw.execute(
            "CREATE TABLE IF NOT EXISTS liquidation_estimate_evaluation_failures_v1 ("
            "estimate_id TEXT NOT NULL, horizon_seconds INTEGER NOT NULL,"
            " attempts INTEGER NOT NULL, last_reason TEXT NOT NULL,"
            " last_attempt_at_us INTEGER NOT NULL, PRIMARY KEY (estimate_id, horizon_seconds))"
        )
        raw.execute(
            "INSERT INTO liquidation_estimate_evaluation_failures_v1 VALUES (?,?,?,?,?)",
            (digest, 14400, 3, "legacy boom",
             int((NOW + timedelta(hours=2)).timestamp() * 1_000_000)),
        )
        raw.commit()
    finally:
        raw.close()

    second = SqliteLiquidationEstimateStore(path, knowledge_clock=lambda: clock["now"])
    try:
        # The NULL row falls back to its evaluated_at — visible then, invisible before.
        assert second.evaluations("BTCUSDT", as_of=NOW + timedelta(minutes=59)) == []
        assert len(second.evaluations("BTCUSDT", as_of=NOW + timedelta(hours=1))) == 1
        # The legacy counter became receipts, and a retired pair stays retired.
        ledger = second.evaluation_failure(digest, 14400)
        assert ledger["attempts"] == 3 and ledger["retired"] is True
        assert ledger["last_reason"].startswith("legacy_migrated: ")
        assert second.due_evaluations(
            now=NOW + timedelta(days=2), horizons_seconds=(14400,), limit=8
        ) == []
        # The old table is gone, so the same fact cannot be read from two places.
        with sqlite3.connect(str(second._path)) as raw:  # noqa: SLF001 — schema assertion
            names = {
                row[0] for row in raw.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
        assert "liquidation_estimate_evaluation_failures_v1" not in names
        assert "liquidation_estimate_evaluation_failures_v2" in names
    finally:
        second.close()


def test_the_queue_serves_the_oldest_OBLIGATION_not_the_oldest_surface(store):
    """A6b #8: decision order pushed a fresh 1h score behind every old surface's 24h backlog.

    An obligation becomes owed at ``decision_at + horizon``; serving them in that order is the
    FIFO the queue is meant to be. It does not manufacture capacity — a sustained inflow above
    the per-turn ceiling still grows the backlog — but no surface's horizons are pushed back
    forever by work that was not yet owed.
    """
    store.clock["now"] = NOW + timedelta(seconds=1)
    old_at = NOW
    fresh_at = NOW + timedelta(hours=23)
    old_digest = store.record(surface(old_at, cells=(cell(decision_at=old_at),), marker="old"),
                              available_at=old_at + timedelta(seconds=1))
    store.clock["now"] = fresh_at
    fresh_digest = store.record(
        surface(fresh_at, cells=(cell(decision_at=fresh_at),), marker="fresh"),
        available_at=fresh_at,
    )
    # At T+24h05: the old surface owes 1h/4h/24h, the fresh one owes its 1h (due at T+24h).
    now = NOW + timedelta(hours=24, minutes=5)
    due = store.due_evaluations(now=now, horizons_seconds=(3600, 14400, 86400), limit=8)
    order = [(item["estimate_id"], item["horizon_seconds"]) for item in due]
    assert order == [
        (old_digest, 3600), (old_digest, 14400),
        (fresh_digest, 3600), (old_digest, 86400),
    ], order
    # The fresh 1h obligation (owed at T+24h) is served BEFORE the old 24h one (owed at T+24h).
    assert due == sorted(due, key=lambda item: item["due_at"])
    assert order.index((fresh_digest, 3600)) < order.index((old_digest, 86400))


def test_pruning_removes_a_surface_and_its_scores_together(store):
    store.clock["now"] = NOW + timedelta(seconds=1)
    digest = store.record(surface(), available_at=NOW + timedelta(seconds=1))
    store.record_evaluation(evaluation(digest))
    assert store.prune(NOW + timedelta(days=1)) == 1
    assert store.latest("BTCUSDT", as_of=NOW + timedelta(days=2)) is None
    assert store.evaluations("BTCUSDT", as_of=NOW + timedelta(days=2)) == []


def test_a_regressed_clock_leaves_the_row_invisible_and_retryable_rather_than_sealing_it(store):
    """A backwards clock must not be able to publish a surface under an older visibility.

    The seal runs in its own transaction after the source COMMIT, so a rejected clock costs the
    row its VISIBILITY, never its durability: it stays out of every reader (and out of the
    evaluation queue) until a forward clock seals it on a later write.
    """
    store.clock["now"] = NOW + timedelta(minutes=5)
    store.record(surface(), available_at=NOW + timedelta(minutes=5))
    store.clock["now"] = NOW - timedelta(hours=1)
    second_at = NOW + timedelta(minutes=1)
    later = surface(second_at, cells=(cell(decision_at=second_at),), marker="second")
    digest = store.record(later, available_at=second_at)
    visible = store.recent("BTCUSDT", as_of=NOW + timedelta(days=1), limit=10)
    assert digest not in {row["estimate_id"] for row in visible}
    assert store.due_evaluations(now=NOW + timedelta(days=2), horizons_seconds=(3600,)) == [
        item for item in store.due_evaluations(now=NOW + timedelta(days=2), horizons_seconds=(3600,))
        if item["estimate_id"] != digest
    ]
    # A forward clock on the next write seals the backlog.
    store.clock["now"] = NOW + timedelta(minutes=10)
    third_at = NOW + timedelta(minutes=2)
    store.record(surface(third_at, cells=(cell(decision_at=third_at),), marker="third"),
                 available_at=third_at)
    assert digest in {
        row["estimate_id"] for row in store.recent("BTCUSDT", as_of=NOW + timedelta(days=1), limit=10)
    }
