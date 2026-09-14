"""U10-4: one macro frame per point-in-time cutoff, with identical facts.

실측 2026-09-13 (live bot, py-spy 30 s / 459 samples): the scan lane's single largest frame was
``_refresh_macro_relations -> MacroRelationReader.read -> macro_observations.history_all -> _row``
at 106 samples (~23% of the whole process). ``_refresh_macro_relations`` fixes one ``as_of`` for
the tick and then calls ``read`` once per symbol, so every symbol re-ran the SAME macro query and
re-hydrated the SAME rows.

The contract under test is not "it is faster" but "it is the same answer": for one cutoff the facts
must be byte-identical to the uncached ones, and a different cutoff must re-read.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from auto_trade.market_data.macro_relation import MacroRelationReader

NOW = datetime(2026, 9, 12, 12, 0, tzinfo=timezone.utc)


class _CountingMacroStore:
    """A macro history that records every ``history_all`` call it is asked to serve."""

    def __init__(self, rows):
        self._rows = list(rows)
        self.calls = []

    def history_all(self, since, as_of):
        self.calls.append((since, as_of))
        low, high = since.timestamp(), as_of.timestamp()
        return [row for row in self._rows if low <= row.observed_at <= high]


class _MarkStore:
    def __init__(self):
        self.calls = []

    def mark_samples_known_between(self, symbol, since, as_of):
        self.calls.append((symbol, since, as_of))
        base = NOW - timedelta(hours=6)
        return [
            (base + timedelta(minutes=5 * step), 64_000.0 + step * 10.0)
            for step in range(48)
        ]


def _macro_rows():
    from auto_trade.storage.macro_observations import MacroObservationRow

    base = (NOW - timedelta(hours=6)).timestamp()
    rows = []
    for step in range(48):
        for kind, symbol in (("etf", "SPY"), ("index", "^VIX")):
            rows.append(
                MacroObservationRow(
                    observed_at=base + step * 300.0,
                    kind=kind,
                    symbol=symbol,
                    value=100.0 + step,
                    change_pct=0.01 * step,
                    prev_close=99.0,
                    event_time=base + step * 300.0,
                    session_state="REGULAR",
                    freshness="FRESH",
                    source="test",
                    received_at=base + step * 300.0,
                    available_at=base + step * 300.0,
                    reception_status="delivered",
                    coverage="point",
                    calculation_version="raw_v1",
                )
            )
    return rows


SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT")


def test_one_cutoff_reads_the_macro_frame_once_for_every_symbol():
    store = _CountingMacroStore(_macro_rows())
    reader = MacroRelationReader(store, _MarkStore())
    facts = [reader.read(symbol, NOW) for symbol in SYMBOLS]

    assert len(facts) == len(SYMBOLS)
    assert len(store.calls) == 1, "five symbols at one as_of must materialize ONE macro frame"
    assert len(set(store.calls)) == 1


def test_the_cached_facts_are_byte_identical_to_the_uncached_ones():
    """The equality the cache must not break: same cutoff in, same fact out.

    ``baseline`` gives every symbol its OWN reader, so each one materializes a fresh frame and no
    memo can have touched it; ``cached`` runs all five through one reader, which serves four of
    them from the memo. ``MacroRelationFact`` is a frozen dataclass, so ``==`` compares the whole
    fact — the relations, the reason, the revision, the window and the usability flag.
    """
    rows = _macro_rows()
    baseline = [
        MacroRelationReader(_CountingMacroStore(rows), _MarkStore()).read(symbol, NOW)
        for symbol in SYMBOLS
    ]
    shared = MacroRelationReader(_CountingMacroStore(rows), _MarkStore())
    cached = [shared.read(symbol, NOW) for symbol in SYMBOLS]

    assert cached == baseline
    assert [fact.revision for fact in cached] == [fact.revision for fact in baseline]
    assert any(fact.usable for fact in cached), "the fixture must produce a real measurement"


def test_a_different_cutoff_re_reads_the_frame():
    store = _CountingMacroStore(_macro_rows())
    reader = MacroRelationReader(store, _MarkStore())
    reader.read("BTCUSDT", NOW)
    reader.read("ETHUSDT", NOW)
    assert len(store.calls) == 1
    reader.read("BTCUSDT", NOW + timedelta(seconds=1))
    assert len(store.calls) == 2, "a new point-in-time cutoff must not be served a stale frame"
    assert store.calls[0] != store.calls[1]


def test_a_row_that_becomes_visible_at_a_later_cutoff_reaches_the_later_fact():
    """MUTATION guard: the memo must not pin the universe across cutoffs.

    A frame that outlived its cutoff would freeze the macro universe for the rest of the process —
    the failure mode a cache of this shape is supposed to be suspected of.
    """
    rows = _macro_rows()
    store = _CountingMacroStore(rows)
    reader = MacroRelationReader(store, _MarkStore())
    first = reader.read("BTCUSDT", NOW)

    from auto_trade.storage.macro_observations import MacroObservationRow

    late = MacroObservationRow(
        observed_at=NOW.timestamp() + 60.0, kind="etf", symbol="SPY", value=999.0,
        change_pct=9.9, prev_close=99.0, event_time=NOW.timestamp() + 60.0,
        session_state="REGULAR", freshness="FRESH", source="test",
        received_at=NOW.timestamp() + 60.0, available_at=NOW.timestamp() + 60.0,
        reception_status="delivered", coverage="point", calculation_version="raw_v1",
    )
    store._rows.append(late)
    later = reader.read("BTCUSDT", NOW + timedelta(minutes=5))
    assert len(store.calls) == 2
    assert later.as_of != first.as_of
    assert store.calls[-1][1] == NOW + timedelta(minutes=5)


def test_the_macro_store_has_a_clock_index(tmp_path):
    """The other half of the fix: the query that walks the window is a SEARCH, not a table scan."""
    import sqlite3

    from auto_trade.storage.macro_observations import SqliteMacroObservationStore

    SqliteMacroObservationStore(tmp_path / "macro.sqlite3")
    with sqlite3.connect(tmp_path / "macro.sqlite3") as connection:
        names = {row[1] for row in connection.execute("PRAGMA index_list(macro_observations)")}
        assert "idx_macro_observations_clock" in names
        plan = connection.execute(
            "EXPLAIN QUERY PLAN SELECT observed_at FROM macro_observations "
            "WHERE observed_at >= ? AND observed_at <= ? AND available_at <= ?",
            (0.0, 1.0, 1.0),
        ).fetchall()
    assert any("idx_macro_observations_clock" in str(row) for row in plan), plan
