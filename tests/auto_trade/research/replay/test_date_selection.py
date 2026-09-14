"""UTC date selection runs only immutable temporary archive fixtures."""
from datetime import date, datetime, timezone
import hashlib
import sqlite3

import pytest

from auto_trade.research.replay import driver
from auto_trade.research.replay.dataset import DatasetSpec, KLINES
from auto_trade.market_data.models import Timeframe
from auto_trade.market_data.sources.binance_rest import BinancePublicRestSource
from auto_trade.research.learn.trials import SqliteTrialLedger
from tests.auto_trade.research.replay.test_driver import (
    INTERVALS, SYMBOL, _campaign, _csv_for, _write_dataset, build_dataset,
)


@pytest.mark.parametrize("start,end", [
    ("", None), (None, ""), (20260601, None), (None, []), (False, None),
    ("2026-6-01", None), ("20260601", None), ("2026-W23-1", None),
    ("2026-02-30", None), ("2026-06-01T00:00:00Z", None),
    (" 2026-06-01", None), ("2026-06-02", "2026-06-01"),
    ("2026-05-31", None), (None, "2026-06-03"),
])
def test_date_boundary_rejects_invalid_or_outside_values(start, end):
    with pytest.raises(driver.ReplayRefused):
        driver.validate_replay_dates(start, end, dataset_start="2026-06-01", dataset_end="2026-06-02")


@pytest.mark.parametrize("start,end,expected", [
    (None, None, ("2026-06-01", "2026-06-02")),
    ("2026-06-02", None, ("2026-06-02", "2026-06-02")),
    (None, "2026-06-01", ("2026-06-01", "2026-06-01")),
    ("2026-06-01", "2026-06-02", ("2026-06-01", "2026-06-02")),
])
def test_missing_bounds_resolve_to_dataset_extent(start, end, expected):
    assert driver.validate_replay_dates(start, end, dataset_start="2026-06-01", dataset_end="2026-06-02") == expected


def _contents(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*") if p.is_file()}


def test_selected_day_drives_real_runtime_and_has_a_distinct_run_store(tmp_path, monkeypatch):
    dataset = build_dataset(tmp_path / "input")
    before = _contents(dataset)
    # Other workers may edit the source tree; isolate that unrelated identity axis.
    monkeypatch.setattr(driver, "runtime_source_content_digest", lambda: "0" * 64)
    captured = []
    histories = []
    original = driver._drive

    async def traced(runtime, **kwargs):
        captured.append((tuple(kwargs["boundaries"]), kwargs["transport"]))
        histories.append(BinancePublicRestSource(kwargs["transport"]).klines(SYMBOL, Timeframe.H4, 100))
        return await original(runtime, **kwargs)

    monkeypatch.setattr(driver, "_drive", traced)
    reports = [driver.run_replay(dataset, runs_root=tmp_path / "runs", step_interval="4h",
                                start_date=day, end_date=day)
               for day in ("2026-06-01", "2026-06-02")]
    assert reports[0].run_id != reports[1].run_id
    for report, (boundaries, _transport), day in zip(reports, captured, (1, 2)):
        start_ms = int(datetime(2026, 6, day, tzinfo=timezone.utc).timestamp() * 1000)
        assert all(start_ms <= t < start_ms + 86_400_000 for t in boundaries)
        assert boundaries[-1] == start_ms + 86_400_000 - 1
        assert report.window_start == datetime(2026, 6, day, 4, tzinfo=timezone.utc)
        assert report.window_end == datetime(2026, 6, day + 1, tzinfo=timezone.utc)
        assert report.funnel.scan_cell_observations > 0
        assert report.time_axis.planned_total == len(boundaries)
        assert (tmp_path / "runs" / report.run_id / "report.json").is_file()
    # The actual runner transport serves preceding history, but no future bars.
    assert [len(history) for history in histories] == [1, 7]
    assert histories[1][0].open_time == datetime(2026, 6, 1, tzinfo=timezone.utc)
    assert all(c.close_time <= reports[1].window_start for c in histories[1])
    assert _contents(dataset) == before


def test_bounds_apply_before_warmup_and_tick_limit(tmp_path):
    dataset = build_dataset(tmp_path / "input")
    report = driver.run_replay(dataset, runs_root=tmp_path / "runs", step_interval="4h",
                               start_date="2026-06-02", end_date="2026-06-02",
                               warmup_ticks=1, max_ticks=2)
    assert report.window_start == datetime(2026, 6, 2, 8, tzinfo=timezone.utc)
    assert report.window_end == datetime(2026, 6, 2, 12, tzinfo=timezone.utc)


def test_empty_selected_day_refuses_before_store_creation(tmp_path):
    spec = DatasetSpec(symbol=SYMBOL, start_date=date(2026, 6, 1), end_date=date(2026, 6, 2), intervals=INTERVALS)

    def csv(planned):
        text = _csv_for(planned)
        if planned.series == KLINES.name and planned.interval == "4h" and planned.partition == "2026-06-02":
            return text.splitlines()[0] + "\n"
        return text

    dataset = _write_dataset(spec, tmp_path / "input", csv)
    before = _contents(dataset)
    with pytest.raises(driver.ReplayRefused, match="no shared bars"):
        driver.run_replay(dataset, runs_root=tmp_path / "runs", step_interval="4h",
                          start_date="2026-06-02", end_date="2026-06-02")
    assert not (tmp_path / "runs").exists()
    assert _contents(dataset) == before


def test_runner_rejects_outside_date_against_real_manifest(tmp_path):
    dataset = build_dataset(tmp_path / "input")
    with pytest.raises(driver.ReplayRefused, match="within dataset"):
        driver.run_replay(dataset, runs_root=tmp_path / "runs", start_date="2026-05-31")
    assert not (tmp_path / "runs").exists()


def test_runner_rejects_invalid_date_before_reading_any_dataset(tmp_path, monkeypatch):
    def must_not_read(*args, **kwargs):
        pytest.fail("invalid dates must fail before manifest/load or runtime assembly")
    monkeypatch.setattr(driver, "manifest_refs", must_not_read)
    monkeypatch.setattr(driver, "build_runtime", must_not_read)
    with pytest.raises(driver.ReplayRefused, match="YYYY-MM-DD"):
        driver.run_replay(tmp_path / "absent", runs_root=tmp_path / "runs", start_date="")
    assert not (tmp_path / "runs").exists()


def test_explicit_full_extent_and_omitted_dates_are_the_same_run(tmp_path, monkeypatch):
    dataset = build_dataset(tmp_path / "input")
    monkeypatch.setattr(driver, "runtime_source_content_digest", lambda: "0" * 64)
    implicit = driver.run_replay(dataset, runs_root=tmp_path / "implicit", max_ticks=1)
    explicit = driver.run_replay(dataset, runs_root=tmp_path / "explicit", max_ticks=1,
                                 start_date="2026-06-01", end_date="2026-06-02")
    assert implicit.to_json() == explicit.to_json()


def test_date_bounds_use_common_multi_symbol_extent(tmp_path):
    wide = build_dataset(tmp_path / "wide")
    narrow = build_dataset(tmp_path / "narrow", symbol="ETHUSDT", start_date=date(2026, 6, 2))
    with pytest.raises(driver.ReplayRefused, match="within dataset UTC dates 2026-06-02"):
        driver.run_replay([wide, narrow], runs_root=tmp_path / "runs", start_date="2026-06-01")
    assert not (tmp_path / "runs").exists()


@pytest.fixture
def date_lineage(tmp_path, monkeypatch):
    dataset = build_dataset(tmp_path / "input")
    path = tmp_path / "trials.sqlite3"
    ledger = SqliteTrialLedger(path)
    _campaign(ledger, "dates")
    monkeypatch.setattr(driver, "runtime_source_content_digest", lambda: "0" * 64)
    return dataset, ledger, path


def _ledger_rows(path):
    with sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True) as connection:
        return {table: connection.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()
                for table in ("trial_campaigns", "trial_records", "holdout_access")}


def _dated_trial(tmp_path, dataset, ledger, runs, *, campaign="dates", final=False, **dates):
    return driver.run_replay(
        dataset, runs_root=tmp_path / runs, step_interval="4h", max_ticks=1,
        trial_ledger=ledger, campaign_id=campaign,
        holdout_reason="date selection contract", final_holdout=final, **dates,
    )


def test_different_dates_record_distinct_trials(date_lineage, tmp_path):
    dataset, ledger, path = date_lineage
    first = _dated_trial(tmp_path, dataset, ledger, "day-one",
                         start_date="2026-06-01", end_date="2026-06-01")
    second = _dated_trial(tmp_path, dataset, ledger, "day-two",
                          start_date="2026-06-02", end_date="2026-06-02")
    rows = _ledger_rows(path)
    assert first.run_id != second.run_id
    assert len(rows["trial_records"]) == 2
    assert len({row[0] for row in rows["trial_records"]}) == 2
    assert rows["holdout_access"] == []
    _dated_trial(tmp_path, dataset, ledger, "day-two-again",
                 start_date="2026-06-02", end_date="2026-06-02")
    assert _ledger_rows(path) == rows


def test_another_date_cannot_reuse_the_old_holdout_approval(date_lineage, tmp_path, monkeypatch):
    dataset, ledger, path = date_lineage
    _dated_trial(tmp_path, dataset, ledger, "day-one", final=True,
                 start_date="2026-06-01", end_date="2026-06-01")
    before = _ledger_rows(path)
    loads = []
    original = driver.load_universe

    def traced(*args, **kwargs):
        loads.append(args)
        return original(*args, **kwargs)

    monkeypatch.setattr(driver, "load_universe", traced)
    with pytest.raises(RuntimeError, match="sealed"):
        _dated_trial(tmp_path, dataset, SqliteTrialLedger(path), "day-two", final=True,
                     start_date="2026-06-02", end_date="2026-06-02")
    assert loads == []
    assert _ledger_rows(path) == before
    assert not (tmp_path / "day-two").exists()


@pytest.mark.parametrize("final", [False, True])
def test_outside_dates_do_not_commit_lineage_or_load_series(date_lineage, tmp_path, monkeypatch, final):
    dataset, ledger, path = date_lineage
    before = _ledger_rows(path)
    loads = []
    original = driver.load_universe

    def traced(*args, **kwargs):
        loads.append(args)
        return original(*args, **kwargs)

    monkeypatch.setattr(driver, "load_universe", traced)
    with pytest.raises(driver.ReplayRefused, match="within dataset"):
        _dated_trial(tmp_path, dataset, ledger, "invalid", final=final,
                     start_date="2026-05-31", end_date="2026-06-01")
    assert _ledger_rows(path) == before
    assert loads == []
    assert not (tmp_path / "invalid").exists()


@pytest.mark.parametrize("final", [False, True])
@pytest.mark.parametrize("explicit", [
    {"start_date": "2026-06-01", "end_date": "2026-06-02"},
    {"start_date": "2026-06-01"}, {"end_date": "2026-06-02"},
])
def test_omitted_and_explicit_full_dates_share_one_trial(date_lineage, tmp_path, final, explicit):
    dataset, ledger, path = date_lineage
    first = _dated_trial(tmp_path, dataset, ledger, "implicit", final=final)
    before = _ledger_rows(path)
    assert len(before["trial_records"]) == 1
    assert len(before["holdout_access"]) == int(final)
    second = _dated_trial(tmp_path, dataset, SqliteTrialLedger(path), "explicit", final=final, **explicit)
    assert first.to_json() == second.to_json()
    assert _ledger_rows(path) == before


@pytest.mark.parametrize("first_is_holdout", [False, True])
def test_a_date_change_does_not_change_the_dataset_seal(date_lineage, tmp_path, monkeypatch, first_is_holdout):
    dataset, ledger, path = date_lineage
    _dated_trial(tmp_path, dataset, ledger, "first-day", final=first_is_holdout,
                 start_date="2026-06-01", end_date="2026-06-01")
    _campaign(ledger, "new-dates", holdout_id="new-holdout")
    before = _ledger_rows(path)
    data_identity = driver.universe_data_identity(driver.manifest_refs(dataset))
    assert before["trial_records"][0][4] == data_identity
    if first_is_holdout:
        assert before["holdout_access"][0][4] == data_identity

    def must_not_load(*args, **kwargs):
        pytest.fail("the unchanged dataset seal must deny before series load")

    monkeypatch.setattr(driver, "load_universe", must_not_load)
    message = "DATA was already accessed" if first_is_holdout else "holdout_already_used_in_research"
    with pytest.raises(RuntimeError, match=message):
        _dated_trial(tmp_path, dataset, SqliteTrialLedger(path), "another-day", final=True, campaign="new-dates",
                     start_date="2026-06-02", end_date="2026-06-02")
    assert _ledger_rows(path) == before
    assert not (tmp_path / "another-day").exists()


@pytest.mark.parametrize("dates", [
    {"start_date": ""}, {"end_date": []},
    {"start_date": "2026-02-30"}, {"start_date": "2026-06-02", "end_date": "2026-06-01"},
])
def test_invalid_date_shapes_leave_the_registered_holdout_unspent(date_lineage, tmp_path, monkeypatch, dates):
    dataset, ledger, path = date_lineage
    before = _ledger_rows(path)
    def must_not_load(*args, **kwargs):
        pytest.fail("invalid date shape must fail without loading series")
    monkeypatch.setattr(driver, "load_universe", must_not_load)
    with pytest.raises(driver.ReplayRefused):
        _dated_trial(tmp_path, dataset, ledger, "invalid", final=True, **dates)
    assert _ledger_rows(path) == before
    assert not (tmp_path / "invalid").exists()


def test_disjoint_manifest_dates_do_not_spend_holdout(date_lineage, tmp_path, monkeypatch):
    dataset, ledger, path = date_lineage
    other = build_dataset(tmp_path / "other", symbol="ETHUSDT", start_date=date(2026, 6, 3), end_date=date(2026, 6, 3))
    before = _ledger_rows(path)
    def must_not_load(*args, **kwargs):
        pytest.fail("disjoint manifest dates must fail before opening any series")
    monkeypatch.setattr(driver, "load_universe", must_not_load)
    with pytest.raises(driver.ReplayRefused, match="no common UTC date window"):
        _dated_trial(tmp_path, [dataset, other], ledger, "disjoint", final=True)
    assert _ledger_rows(path) == before
    assert not (tmp_path / "disjoint").exists()
