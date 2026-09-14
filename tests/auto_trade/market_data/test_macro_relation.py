"""N5 rolling macro/crypto relation is causal, revision-safe and sign-free."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from auto_trade.storage.macro_observations import MacroObservationRow
from auto_trade.market_data.macro_relation import (
    REASON_INSUFFICIENT_HISTORY,
    REASON_OBSERVED,
    MacroRelationReader,
    build_macro_relation_fact,
)

BASE = datetime(2026, 8, 18, 13, 0, tzinfo=timezone.utc)


def _macro_row(index: int, value: float, *, observed_lag: int = 0) -> MacroObservationRow:
    event_at = BASE + timedelta(minutes=index)
    observed_at = event_at + timedelta(seconds=observed_lag)
    return MacroObservationRow(
        observed_at=observed_at.timestamp(),
        kind="etf",
        symbol="SPY",
        value=value,
        change_pct=None,
        prev_close=None,
        event_time=event_at.timestamp(),
        session_state="REGULAR",
        freshness="FRESH",
    )


def test_relation_deduplicates_source_event_and_uses_first_known_revision() -> None:
    macro_rows = []
    marks = []
    for index in range(12):
        value = 100.0 + index
        macro_rows.append(_macro_row(index, value))
        # A later revision for the same source event is intentionally extreme. It must not rewrite
        # what the decision process knew at first publication.
        macro_rows.append(_macro_row(index, value * 10.0, observed_lag=20))
        marks.append((BASE + timedelta(minutes=index), 200.0 + 2.0 * index))

    fact = build_macro_relation_fact(
        "BTCUSDT",
        BASE + timedelta(minutes=12),
        macro_rows,
        marks,
        minimum_samples=8,
        max_lag_steps=2,
    )

    assert fact.usable and fact.reason == REASON_OBSERVED
    relation = fact.relations["SPY"]
    assert relation.sample_count == 11
    assert relation.correlation > 0.99
    assert relation.beta > 0.0
    assert relation.latest_macro_return > 0.0
    assert relation.latest_crypto_return > 0.0


def test_relation_requires_real_history_and_never_fabricates_neutral() -> None:
    fact = build_macro_relation_fact(
        "BTCUSDT",
        BASE,
        [_macro_row(0, 100.0)],
        [(BASE, 200.0)],
        minimum_samples=8,
    )

    assert not fact.usable
    assert fact.reason == REASON_INSUFFICIENT_HISTORY
    assert fact.relations == {}


class _MacroStore:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def history_all(self, since, as_of):
        self.calls.append((since, as_of))
        return self.rows


class _MarkStore:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def mark_samples_known_between(self, symbol, since, as_of):
        self.calls.append((symbol, since, as_of))
        return self.rows


def test_reader_ceils_both_persisted_planes_at_the_same_decision_instant() -> None:
    macro = _MacroStore([_macro_row(i, 100.0 + i) for i in range(12)])
    marks = _MarkStore(
        [(BASE + timedelta(minutes=i), 200.0 + i) for i in range(12)]
    )
    reader = MacroRelationReader(macro, marks, window=timedelta(days=2), minimum_samples=8)
    as_of = BASE + timedelta(minutes=12)

    fact = reader.read("btcusdt", as_of)

    assert fact.usable
    assert macro.calls == [(as_of - timedelta(days=2), as_of)]
    assert marks.calls == [("BTCUSDT", as_of - timedelta(days=2), as_of)]
    assert fact.as_of == as_of


def test_future_mark_is_rejected_even_if_a_store_breaks_its_contract() -> None:
    macro_rows = [_macro_row(i, 100.0 + i) for i in range(12)]
    as_of = BASE + timedelta(minutes=12)
    marks = [(BASE + timedelta(minutes=i), 200.0 + i) for i in range(12)]
    marks.append((as_of + timedelta(seconds=1), 999999.0))

    fact = build_macro_relation_fact(
        "BTCUSDT", as_of, macro_rows, marks, minimum_samples=8
    )

    assert fact.usable
    assert fact.relations["SPY"].latest_crypto_return < 0.1
