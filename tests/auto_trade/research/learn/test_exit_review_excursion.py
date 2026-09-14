"""M-A wiring: the exit-review lane folds each closed position's IN-TRADE journey into the census.

Three claims are load-bearing here and each is checked mechanically:

1. **no lookahead (S0)** — every excursion scalar comes from the decision records the review already
   reads point-in-time (``as_of = min(now, closed_at)``); a record that only became available AFTER
   the close cannot reach the census, and no post-exit mark can either;
2. **lossless schema addition** — a position with nothing measurable serializes to the EXACT
   pre-slice payload (the sparse-key discipline the cell / kill axes already use), so a legacy row is
   an idempotent re-present rather than an ``ExitReviewConflict``;
3. **subordination** — the census is measurement: an unwired store changes nothing, and the verdict
   is still written when the census cannot be.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.execution.models import OrderAction
from auto_trade.storage.effect_store import ShadowFillRecord
from auto_trade.research.learn.excursion_stats import SqlitePositionExcursionStore
from auto_trade.research.learn.exit_review import SqliteExitReviewStore
from auto_trade.position.journal import ManageDecisionRecord
from auto_trade.strategies.models import Side


NOW = datetime(2026, 9, 5, 10, tzinfo=timezone.utc)
POSITION_ID = "scenario-1:leg1:BTCUSDT:long"
EXIT_AT = NOW + timedelta(minutes=30)


def _fill(
    event_id: str,
    action: OrderAction,
    quantity: float,
    observed_at: datetime,
    *,
    price: float,
    net_pnl: float | None = None,
    net_r: float | None = None,
) -> ShadowFillRecord:
    return ShadowFillRecord(
        event_id=event_id,
        client_order_id=f"order-{event_id}",
        position_id=POSITION_ID,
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
        initial_risk_cash=100.0,
        allocated_entry_fee_quote=0.0,
        net_pnl=net_pnl,
        net_r=net_r,
        observed_at=observed_at,
        available_at=observed_at,
        funding_complete=True,
    )


def _winner_fills() -> tuple[ShadowFillRecord, ...]:
    """LONG qty1 @100 (risk 100), closed +40 net (net_r 0.4)."""
    return (
        _fill("e1", OrderAction.ENTRY, 1.0, NOW, price=100.0),
        _fill(
            "x1", OrderAction.REDUCE, 1.0, EXIT_AT, price=140.0, net_pnl=40.0, net_r=0.4
        ),
    )


def _decision(
    decision_id: str,
    minute: int,
    favorable_r: float | None,
    max_favorable_r: float | None,
    *,
    available_at: datetime | None = None,
    charter_kappa: float | None = None,
) -> ManageDecisionRecord:
    observed_at = NOW + timedelta(minutes=minute)
    # The S1 charter census is ALL FIVE or NONE on a record; ``charter_kappa`` is the birth κ the
    # excursion census re-derives ``kappa_scale`` from (κ 정규화 분모, 2026-09-06).
    census = (
        {}
        if charter_kappa is None
        else {
            "charter_digest": "charter-birth",
            "charter_kappa": charter_kappa,
            "charter_rho": 0.5,
            "charter_phi": 0.01,
            "charter_floor_r": 0.1,
        }
    )
    return ManageDecisionRecord(
        decision_id=decision_id,
        position_id=POSITION_ID,
        frame_id=f"manage:{decision_id}",
        observed_at=observed_at,
        available_at=observed_at if available_at is None else available_at,
        position_version=1,
        situation="trend_alive",
        action="hold",
        route="none",
        reason="observed",
        suppressed_situations=(),
        favorable_r=favorable_r,
        max_favorable_r=max_favorable_r,
        **census,
    )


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


class _EmptyMarkReader:
    def marks_after(self, symbol, after, *, until=None, observed_until=None):
        return ()


def _stores(tmp_path, *, wired: bool = True):
    census = (
        SqlitePositionExcursionStore(
            tmp_path / "learning.sqlite3",
            # Injected so ``visible_at`` does not depend on when the suite runs.
            knowledge_clock=lambda: NOW,
        )
        if wired
        else None
    )
    review = SqliteExitReviewStore(
        tmp_path / "learning.sqlite3", horizon_bars=2, excursion_store=census
    )
    return review, census


def _run(review_store, records, *, now=None):
    return review_store.review_matured_positions(
        fill_reader=_FillReader(_winner_fills()),
        decision_reader=_DecisionReader(records),
        mark_reader=_EmptyMarkReader(),
        # Past the 2h wait deadline so the position matures with zero post-exit marks (an honest
        # UNEVALUABLE markout — the census does not depend on the markout at all).
        now=EXIT_AT + timedelta(hours=3) if now is None else now,
    )


def _payload(tmp_path) -> dict:
    connection = sqlite3.connect(tmp_path / "learning.sqlite3")
    try:
        row = connection.execute(
            "SELECT payload_json FROM exit_reviews WHERE position_id = ?", (POSITION_ID,)
        ).fetchone()
    finally:
        connection.close()
    return json.loads(row[0])


# --------------------------------------------------------------------------- measurement


def test_the_verdict_carries_the_in_trade_journey(tmp_path):
    review_store, census = _stores(tmp_path)
    records = (
        _decision("d1", 5, 0.2, 0.2),
        _decision("d2", 10, 1.0, 1.0),  # peak first reached
        _decision("d3", 15, 0.3, 1.0),  # 0.7 handed back
        _decision("d4", 20, -0.4, 1.0),  # deepest adverse travel from entry
    )
    assert _run(review_store, records) == 1

    review = review_store.read(POSITION_ID)
    assert review.peak_favorable_r == pytest.approx(1.0)
    assert review.peak_giveback_r == pytest.approx(1.4)  # 1.0 peak -> -0.4
    assert review.mae_r == pytest.approx(0.4)
    assert review.time_to_peak_seconds == pytest.approx(10 * 60.0)
    assert review.excursion_sample_count == 4

    rows = census.excursions(as_of=EXIT_AT + timedelta(hours=4))
    assert len(rows) == 1
    assert rows[0].cell == ("A_pullback_swing", "trend", "long", "swing")
    assert rows[0].peak_giveback_r == pytest.approx(1.4)
    assert rows[0].net_r == pytest.approx(0.4)
    assert rows[0].correlation_cluster == "btc-beta"
    # No charter census on these records -> a legacy row: no birth κ, never imputed as 1.0.
    assert rows[0].kappa_scale is None


def test_a_record_that_became_available_after_the_close_is_not_measured(tmp_path):
    """S0 lookahead guard: the census reads the SAME point-in-time record set the verdict does."""
    review_store, census = _stores(tmp_path)
    records = (
        _decision("d1", 5, 0.2, 0.2),
        # Knowledge that only became durable an hour AFTER the close: invisible to the review's
        # ``as_of = min(now, closed_at)`` cut, so it can move no measure.
        _decision("late", 20, -0.9, 1.0, available_at=EXIT_AT + timedelta(hours=1)),
    )
    assert _run(review_store, records) == 1
    review = review_store.read(POSITION_ID)
    assert review.excursion_sample_count == 1
    assert review.mae_r == pytest.approx(0.0)
    assert review.peak_giveback_r == pytest.approx(0.0)


def test_the_review_round_trips_the_excursion_axes(tmp_path):
    review_store, _ = _stores(tmp_path)
    _run(review_store, (_decision("d1", 5, 0.4, 1.1),))
    reloaded = review_store.read(POSITION_ID)
    assert reloaded.peak_giveback_r == pytest.approx(0.7)
    assert reloaded.mae_r == pytest.approx(0.0)
    assert reloaded.excursion_sample_count == 1
    payload = _payload(tmp_path)
    assert payload["peak_giveback_r"] == pytest.approx(0.7)


# --------------------------------------------------------------------------- lossless addition


def test_a_position_with_no_measurable_journey_keeps_the_pre_slice_payload(tmp_path):
    review_store, census = _stores(tmp_path)
    # No decision records at all -> nothing measurable. The excursion keys must be ABSENT from the
    # payload (not present-and-null), so a legacy row re-presented later stays an idempotent no-op.
    assert _run(review_store, ()) == 1
    payload = _payload(tmp_path)
    for key in (
        "mae_r",
        "peak_giveback_r",
        "time_to_peak_seconds",
        "excursion_sample_count",
    ):
        assert key not in payload
    review = review_store.read(POSITION_ID)
    assert review.mae_r is None
    assert review.peak_giveback_r is None
    assert review.excursion_sample_count is None
    # ...and nothing was written to the census: an unmeasurable position is not a zero sample.
    assert census.excursions(as_of=EXIT_AT + timedelta(hours=4)) == ()


def test_re_presenting_the_same_verdict_is_idempotent_with_the_new_axes(tmp_path):
    review_store, _ = _stores(tmp_path)
    records = (_decision("d1", 5, 0.4, 1.1),)
    assert _run(review_store, records) == 1
    stored = review_store.read(POSITION_ID)
    assert review_store.record(stored) is False


# --------------------------------------------------------------------------- subordination


def test_an_unwired_census_changes_nothing_about_the_verdict(tmp_path):
    wired_path = tmp_path / "wired"
    bare_path = tmp_path / "bare"
    wired_path.mkdir()
    bare_path.mkdir()
    records = (_decision("d1", 5, 0.4, 1.1),)

    wired_store, _ = _stores(wired_path, wired=True)
    bare_store, census = _stores(bare_path, wired=False)
    assert census is None
    assert _run(wired_store, records) == 1
    assert _run(bare_store, records) == 1

    # The verdict payload is identical either way — the census is a SINK, never an input.
    assert _payload(wired_path) == _payload(bare_path)


def test_the_verdict_survives_a_census_that_refuses_the_write(tmp_path):
    class _RefusingCensus:
        def record(self, excursion):
            raise RuntimeError("census unavailable")

        def estimate_coefficients(self, *, as_of):
            raise RuntimeError("census unavailable")

    review_store = SqliteExitReviewStore(
        tmp_path / "learning.sqlite3",
        horizon_bars=2,
        excursion_store=_RefusingCensus(),
    )
    assert _run(review_store, (_decision("d1", 5, 0.4, 1.1),)) == 1
    assert review_store.read(POSITION_ID) is not None


def test_the_birth_kappa_on_the_records_becomes_the_census_rows_kappa_scale(tmp_path):
    """κ 정규화 분모 (2026-09-06): the decision records carry the BIRTH ``charter_kappa`` (a birth
    fact, identical on every record of one position); the census row stores the charter's own
    ``kappa_scale_for(kappa)`` so the coefficient can divide this give-back by its own κ scaling.
    kappa 4.0 (a 4-ATR stop) -> 2.0 / 4.0 = 0.5 -> clamped to the band floor 0.6."""
    from auto_trade.position.charter import kappa_scale_for

    review_store, census = _stores(tmp_path)
    records = (
        _decision("d1", 5, 0.2, 0.2, charter_kappa=4.0),
        _decision("d2", 10, 1.0, 1.0, charter_kappa=4.0),
        _decision("d3", 15, 0.3, 1.0, charter_kappa=4.0),
    )
    assert _run(review_store, records) == 1
    (row,) = census.excursions(as_of=EXIT_AT + timedelta(hours=4))
    assert row.kappa_scale == pytest.approx(kappa_scale_for(4.0)) == pytest.approx(0.6)
    assert row.peak_giveback_r == pytest.approx(0.7)
    assert row.peak_giveback_norm_r == pytest.approx(0.7 / 0.6)


def test_a_record_set_whose_first_record_lacks_the_census_still_finds_the_birth_kappa(tmp_path):
    """The birth fact is read from the FIRST record that carries it, not only from records[0]."""
    review_store, census = _stores(tmp_path)
    records = (
        _decision("d1", 5, 0.2, 0.2),  # a pre-charter tick (no census)
        _decision("d2", 10, 1.0, 1.0, charter_kappa=2.0),
        _decision("d3", 15, 0.3, 1.0, charter_kappa=2.0),
    )
    assert _run(review_store, records) == 1
    (row,) = census.excursions(as_of=EXIT_AT + timedelta(hours=4))
    assert row.kappa_scale == pytest.approx(1.0)  # 2 ATR = the Turtle anchor


# ── U2-4: 결정 표본 계열 vs 마크 경로 계열 ────────────────────────────────────


class _MarkPathReader:
    """A faithful ``marks_after`` stub: marks STRICTLY after ``after`` (the event lower bound)."""

    def __init__(self, marks: tuple[tuple[datetime, float], ...]) -> None:
        self._marks = marks

    def marks_after(self, symbol, after, *, until=None, observed_until=None):
        # The store applies the market-time ceiling in SQL, so the stand-in applies it too —
        # a fake that ignored it could not catch a caller that forgot to pass it.
        return tuple(
            (at, price)
            for at, price in self._marks
            if at > after and (observed_until is None or at <= observed_until)
        )


def _run_with_marks(review_store, records, marks):
    return review_store.review_matured_positions(
        fill_reader=_FillReader(_winner_fills()),
        decision_reader=_DecisionReader(records),
        mark_reader=_MarkPathReader(marks),
        now=EXIT_AT + timedelta(hours=3),
    )


def test_a_drop_between_two_decisions_is_invisible_to_the_decision_series_and_visible_on_the_marks(
    tmp_path,
):
    """The measurement gap this slice closes, made executable (U2-4).

    LONG 1 @ 100 with 100 of risk, so 1R = 100 in price. Two decisions, both taken while price sat
    at 120 (+0.2R). BETWEEN them price fell to 60 (-0.4R) and came back — a drawdown that used 40%
    of the position's risk and that the decision journal never sampled. The decision-sampled series
    is therefore *correct about what the bot saw* and reports an MAE of 0; only the mark path can
    say the drop happened, which is precisely why the two series stay separate and labelled.
    """
    review_store, _census = _stores(tmp_path)
    records = (_decision("d1", 5, 0.2, 0.2), _decision("d2", 15, 0.2, 0.2))
    marks = (
        (NOW + timedelta(minutes=5), 120.0),
        (NOW + timedelta(minutes=10), 60.0),   # the drop, between the two decisions
        (NOW + timedelta(minutes=15), 120.0),  # and the recovery
        (NOW + timedelta(minutes=20), 130.0),
    )

    assert _run_with_marks(review_store, records, marks) == 1
    review = review_store.read(POSITION_ID)

    # The decision-sampled series: never below entry at any sampled instant.
    assert review.excursion_basis == "decision_samples_entry_r"
    assert review.mae_r == pytest.approx(0.0)
    assert review.peak_giveback_r == pytest.approx(0.0)
    # The mark-path series: the drop, and the give-back measured from the running peak.
    assert review.mark_path_basis == "mark_path_entry_r"
    assert review.mark_path_mae_r == pytest.approx(0.4)
    assert review.mark_path_peak_giveback_r == pytest.approx(0.6)
    assert review.mark_path_mfe_r == pytest.approx(0.3)
    assert review.mark_path_time_to_peak_seconds == pytest.approx(1200.0)
    assert review.mark_path_sample_count == 4
    # A sampled path is never sold as the market's exact extreme: coverage names the sampling and
    # the widest unobserved stretch (here the 10 minutes between the last mark and the close).
    assert review.mark_path_coverage == "mark_sampled"
    assert review.mark_path_max_gap_seconds == pytest.approx(600.0)


def test_the_mark_path_series_round_trips_and_never_borrows_a_post_exit_mark(tmp_path):
    """Marks after the close belong to the markout plane, never to the in-trade journey."""
    review_store, _census = _stores(tmp_path)
    records = (_decision("d1", 5, 0.2, 0.2),)
    marks = (
        (NOW + timedelta(minutes=10), 60.0),
        (EXIT_AT + timedelta(minutes=5), 400.0),   # post-exit: markout evidence only
        (EXIT_AT + timedelta(minutes=10), 400.0),
    )

    assert _run_with_marks(review_store, records, marks) == 1
    review = review_store.read(POSITION_ID)

    assert review.mark_path_sample_count == 1
    assert review.mark_path_mfe_r == pytest.approx(-0.4)  # the ONE in-trade mark, not the +3R after
    assert review.mark_path_mae_r == pytest.approx(0.4)

    payload = _payload(tmp_path)
    assert payload["mark_path_basis"] == "mark_path_entry_r"
    assert payload["mark_path_coverage"] == "mark_sampled"
    reopened = SqliteExitReviewStore(tmp_path / "learning.sqlite3", horizon_bars=2)
    assert reopened.read(POSITION_ID) == review
    assert not reopened.record(review)


def test_a_holding_interval_with_no_marks_omits_the_mark_path_axes_entirely(tmp_path):
    """No marks -> the eight keys are absent, so a pre-slice payload stays byte-identical."""
    review_store, _census = _stores(tmp_path)
    assert _run_with_marks(review_store, (_decision("d1", 5, 0.2, 0.2),), ()) == 1

    review = review_store.read(POSITION_ID)
    payload = _payload(tmp_path)

    assert review.mark_path_sample_count is None
    assert review.mark_path_basis is None
    assert not [key for key in payload if key.startswith("mark_path_")]
