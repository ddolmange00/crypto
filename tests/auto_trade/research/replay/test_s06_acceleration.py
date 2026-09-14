"""S06 equality and error oracles on temporary fixtures; no external data."""
from array import array
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from types import MethodType, SimpleNamespace
import json
import pickle
import sqlite3
import threading

import pytest

from auto_trade.research.learn.trials import TrialRecord
from auto_trade.research.replay import batch
from auto_trade.research.replay.clock import VirtualClock
from auto_trade.research.replay.transport import HistoricalTransport, SeriesKey, KLINES_SERIES
from tests.auto_trade.research.replay.test_batch import _lineage, _write_manifest
from tests.auto_trade.research.replay.test_transport import (
    START, SYMBOL, _bar, _ms, _request, dataset, KLINES_PATH, PREMIUM_INDEX_PATH,
    FUNDING_RATE_HISTORY_PATH,
)


class IndexedBars(list):
    def __init__(self, rows):
        super().__init__(rows)
        self.coordinates = array("q", (row[6] for row in rows))
        self.calls = 0

    def close_times(self):
        self.calls += 1
        return self.coordinates


def legacy_closed_bars(self, key, *, now_ms):
    """Independent pre-change +1ms materialization oracle, not a second new cache."""
    rows = self._rows(key)
    if callable(getattr(rows, "close_times", None)):
        available = array("q", (stamp + 1 for stamp in rows.close_times()))
    else:
        parsed = sorted(((int(row[6]) + 1, row) for row in rows), key=lambda p: p[0])
        available, rows = tuple(p[0] for p in parsed), tuple(p[1] for p in parsed)
    return available, rows, bisect_right(available, now_ms)


@pytest.mark.parametrize("indexed", (False, True))
@pytest.mark.parametrize("offset", (-1, 0, 1, 59999, 60000, 60001, 120000, 900000))
def test_close_boundary_wire_and_funding_equal_prior_materialized_index(indexed, offset):
    rows = dataset()
    # Equal close coordinates must keep provider order and the first max anchor.
    key = SeriesKey(KLINES_SERIES, SYMBOL, "1m")
    rows[key].insert(1, _bar(0, price=62000))
    if indexed:
        rows = {k: IndexedBars(v) if k.interval else v for k, v in rows.items()}
    else:
        rows[key] = list(reversed(rows[key]))  # unordered-provider stable sort
    clock = VirtualClock(START)
    # _closed_bars accepts historical queries independently of monotone VirtualClock.
    new = HistoricalTransport(clock=clock, dataset=rows)
    old = HistoricalTransport(clock=clock, dataset=rows)
    old._closed_bars = MethodType(legacy_closed_bars, old)
    now = _ms(0) + offset
    assert new._closed_bars(key, now_ms=now)[2] == old._closed_bars(key, now_ms=now)[2]
    for params in ({}, {"startTime": str(_ms(0))}, {"endTime": str(_ms(1))},
                   {"startTime": str(_ms(2)), "endTime": str(_ms(0))}):
        args = {"symbol": SYMBOL, "interval": "1m", "limit": "2", **params}
        assert new._klines_payload(args, now_ms=now) == old._klines_payload(args, now_ms=now)
    if offset >= 60000:
        assert new._anchor_bar(SYMBOL, now_ms=now) == old._anchor_bar(SYMBOL, now_ms=now)
    # Public wire response equality includes PIT, mark and funding dependencies.
    if offset >= 0:
        clock.advance(offset / 1000)
        for path, args in (
            (KLINES_PATH, {"symbol": SYMBOL, "interval": "1m"}),
            (PREMIUM_INDEX_PATH, {"symbol": SYMBOL}),
            (FUNDING_RATE_HISTORY_PATH, {"symbol": SYMBOL}),
        ):
            request = _request(path, args)
            try:
                expected = old.fetch(request)
            except Exception as exc:
                with pytest.raises(type(exc)) as observed:
                    new.fetch(request)
                assert str(observed.value) == str(exc)
            else:
                assert new.fetch(request) == expected


def test_index_borrows_loader_coordinates_and_empty_queries_stay_empty():
    key = SeriesKey(KLINES_SERIES, SYMBOL, "1m")
    rows = IndexedBars([_bar(0, price=60000), _bar(1, price=60001)])
    store = HistoricalTransport(clock=VirtualClock(START), dataset={key: rows})
    coordinates, selected, count = store._closed_bars(key, now_ms=_ms(2))
    assert coordinates is rows.coordinates and selected is rows and count == 2
    assert store._closed_bars(key, now_ms=_ms(0))[2] == 0
    assert rows.calls == 1
    empty = HistoricalTransport(clock=VirtualClock(START), dataset={key: IndexedBars([])})
    assert empty._closed_bars(key, now_ms=_ms(2))[2] == 0


@pytest.mark.parametrize("bad", ([1], [0, 0, 0, 0, 0, 0, None, 0, 0, 0, 0, 0]))
def test_malformed_future_row_still_fails_before_cache_and_retries(bad):
    key = SeriesKey(KLINES_SERIES, SYMBOL, "1m")
    store = HistoricalTransport(clock=VirtualClock(START), dataset={key: [_bar(0, price=1), bad]})
    for _ in range(2):
        with pytest.raises(ValueError):
            store._closed_bars(key, now_ms=_ms(0))
        assert key not in store._bars_cache


@pytest.mark.parametrize("workers", (0, 3, -1, True, 1.0, "2", None))
def test_batch_invalid_worker_count_rejects_before_dataset_access(tmp_path, workers):
    with pytest.raises(ValueError, match="workers"):
        batch.run_batch(tmp_path / "absent", workers=workers,
                        trial_ledger=object(), campaign_id="campaign")


def test_parallel_refuses_nondurable_lineage_before_dataset_access(tmp_path):
    with pytest.raises(ValueError, match="durable"):
        batch.run_batch(tmp_path / "absent", workers=2,
                        trial_ledger=object(), campaign_id="campaign")


def test_custom_replay_failure_keeps_original_text_through_pickle(tmp_path, monkeypatch):
    from auto_trade.research.replay.driver import ReplayStoreExists
    failure = ReplayStoreExists(tmp_path / "existing")
    # Demonstrate the actual old exception reconstruction hazard first.
    assert str(pickle.loads(pickle.dumps(failure))) != str(failure)
    monkeypatch.setattr(batch, "run_replay", lambda *a, **k: (_ for _ in ()).throw(failure))
    with pytest.raises(batch._BatchReplayFailure) as caught:
        batch._replay_document([], "fixture", batch.BASELINE_SCORING_PLAYBOOK,
            runs_root=tmp_path, step_interval="1m", trial_ledger=None,
            campaign_id="fixture", note="fixture")
    reconstructed = pickle.loads(pickle.dumps(caught.value))
    assert str(reconstructed) == f"ReplayStoreExists: {failure}"


def test_batch_order_error_lineage_and_retry_equal_with_concurrent_fixture(tmp_path, monkeypatch):
    """Real parent/worker protocol + SQLite; thread pool runs ONLY the pure stand-in.

    This is not evidence of replay-process parity or process launch performance.
    """
    root = tmp_path / "dataset"
    root.mkdir()
    _write_manifest(root, "fixture")
    lineage = _lineage(tmp_path)
    assert pickle.loads(pickle.dumps(lineage["trial_ledger"]))._path == lineage["trial_ledger"]._path
    barrier = threading.Barrier(2)
    parallel = [False]
    seen = []

    def replay(directories, *, bundle, runs_root, step_interval, trial_ledger,
               campaign_id, holdout_reason):
        strategy = bundle.strategy_id
        # Each attempt remains recorded even if that strategy fails.
        trial_ledger.append_trial(TrialRecord(strategy, campaign_id, holdout_reason,
            "code", "data", "config", START))
        if parallel[0] and strategy != "c":
            barrier.wait(timeout=5)
        seen.append(strategy)
        if strategy == "b":
            raise ValueError("fixture failure")
        doc = {"run_id": strategy, "bundle": {"effect": "strategy_filter"},
               "funnel": {"entry_fills": 2}, "economics": {"closes": 1, "net_r_sum": 0.25}}
        return SimpleNamespace(as_document=lambda: doc)

    def fixture_pool(*, max_workers, mp_context):
        assert max_workers == 2 and mp_context.get_start_method() == "spawn"
        return ThreadPoolExecutor(max_workers=max_workers)

    monkeypatch.setattr(batch, "run_replay", replay)
    monkeypatch.setattr(batch, "ProcessPoolExecutor", fixture_pool)
    monkeypatch.setattr(batch, "build_quant_report", lambda *a, **k: None)
    monkeypatch.setattr(batch, "_strategy_source_snapshot", lambda *a, **k: None)
    def run(workers):
        return json.loads(batch.run_batch(root, strategy_ids=["a", "b", "c"],
            runs_root=tmp_path / "runs", batches_root=tmp_path / "batches",
            workers=workers, **lineage).read_text(encoding="utf-8"))
    expected = run(1)
    parallel[0] = True
    assert run(2) == expected
    assert [row["strategy_id"] for row in expected["rows"]] == ["a", "b", "c"]
    assert expected["rows"][1]["error"] == "ValueError: fixture failure"
    with sqlite3.connect(lineage["trial_ledger"]._path) as connection:
        assert connection.execute("SELECT count(*) FROM trial_records").fetchone() == (3,)
        assert connection.execute("SELECT count(*) FROM holdout_access").fetchone() == (0,)
    assert sorted(seen) == ["a", "a", "b", "b", "c", "c"]


def test_duplicate_strategy_jobs_remain_sequential_and_reuse(tmp_path, monkeypatch):
    calls = []
    def replay(*args, **kwargs):
        calls.append(args[1])
        return {"run_id": "same"}, len(calls) > 1
    monkeypatch.setattr(batch, "_replay_document", replay)
    monkeypatch.setattr(batch, "ProcessPoolExecutor", lambda **kw: pytest.fail("duplicate raced"))
    futures = batch._batch_replays([], ["a", "a"], {}, workers=2)
    assert [future.result() for future in futures] == [({"run_id": "same"}, False), ({"run_id": "same"}, True)]
    assert calls == ["a", "a"]


def _spawn_fixture_document(directories, strategy_id, playbook, **kwargs):
    """Picklable pure work item for a real spawn pool; it never calls run_replay."""
    if strategy_id == "bad":
        raise ValueError("fixture failure")
    return {"strategy_id": strategy_id, "playbook_digest": playbook.digest,
            "result": sum(i * i for i in range(10000))}, False


def test_spawn_fixture_results_and_errors_equal_sequential(monkeypatch):
    monkeypatch.setattr(batch, "_replay_document", _spawn_fixture_document)
    def results(workers):
        result = []
        for future in batch._batch_replays([], ["a", "bad", "b"], {}, workers=workers):
            try:
                result.append(future.result())
            except ValueError as exc:
                result.append((type(exc).__name__, str(exc)))
        return result
    assert results(2) == results(1)


def test_s06_index_preserves_nonempty_traded_run(tmp_path, monkeypatch):
    from tests.auto_trade.research.replay.test_driver import (
        build_scripted_dataset, _run_lifecycle, _lifecycle_fills, _lifecycle_rows,
    )
    fixture = build_scripted_dataset(tmp_path, lifecycle=True)
    new, new_dir = _run_lifecycle(tmp_path, dataset=fixture, runs="indexed")
    assert new.funnel.entry_fills > 0 and new.funnel.closing_fills > 0
    monkeypatch.setattr(HistoricalTransport, "_closed_bars", legacy_closed_bars)
    old, old_dir = _run_lifecycle(tmp_path, dataset=fixture, runs="materialized-index")
    assert new.run_id == old.run_id
    assert new.to_json() == old.to_json()
    assert _lifecycle_fills(new_dir) == _lifecycle_fills(old_dir)
    for table in ("manage_decisions", "exit_reviews", "position_excursions"):
        rows = _lifecycle_rows(new_dir, table)
        assert rows and rows == _lifecycle_rows(old_dir, table)
