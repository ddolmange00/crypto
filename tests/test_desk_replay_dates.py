"""Desk replay date wire: in-memory handlers/workers, no threads or real datasets."""
from io import BytesIO
import json
from types import SimpleNamespace

import pytest

from scripts.ops import crypto_desk as desk
from auto_trade.research.replay import driver, report as report_module


@pytest.fixture
def replay_boundary(monkeypatch, tmp_path):
    meta = {"id": "fixture", "start": "2026-06-01", "end": "2026-06-05"}
    state = {"status": "idle", "preserved": "previous report"}
    launched = []

    class Thread:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def start(self):
            launched.append(self.kwargs)

    monkeypatch.setattr(desk, "_replay_datasets", lambda: [meta])
    monkeypatch.setattr(desk, "_REPLAY_STATE", state)
    monkeypatch.setattr(desk.threading, "Thread", Thread)
    monkeypatch.setattr(desk, "_REPLAY_DATASETS_ROOT", tmp_path / "datasets")
    monkeypatch.setattr(desk, "_REPLAY_BUNDLES_ROOT", tmp_path / "bundles")
    return meta, state, launched


@pytest.mark.parametrize("start,end", [
    ("", None), (None, ""), ([], None), (None, {}), (20260601, None),
    (True, None), ("2026-6-01", None), ("2026-02-30", None),
    ("2026-06-01T00:00:00Z", None), ("2026-06-04", "2026-06-03"),
    ("2026-05-31", None), (None, "2026-06-06"),
])
def test_invalid_dates_do_not_change_state_or_launch_worker(replay_boundary, start, end):
    _, state, launched = replay_boundary
    before = dict(state)
    result = desk._replay_start("fixture", start_date=start, end_date=end)
    assert result["error"]
    assert state == before
    assert launched == []


@pytest.mark.parametrize("bad_meta", [None, "", "not-a-date"])
def test_invalid_dataset_extent_fails_before_state_change(replay_boundary, bad_meta):
    meta, state, launched = replay_boundary
    meta["start"] = bad_meta
    before = dict(state)
    assert desk._replay_start("fixture")["error"]
    assert state == before and launched == []


def test_selected_day_counts_and_worker_arguments_are_exact(replay_boundary):
    _, state, launched = replay_boundary
    result = desk._replay_start("fixture", strategy_id="A", start_date="2026-06-02", end_date="2026-06-03")
    assert result["start_date"] == "2026-06-02"
    assert result["end_date"] == "2026-06-03"
    assert state["total_ticks"] == 2 * 288
    assert state["start_date"] == result["start_date"]
    assert state["end_date"] == result["end_date"]
    assert launched[0]["target"] is desk._replay_worker
    assert launched[0]["args"] == ("fixture", "A", None)
    assert launched[0]["kwargs"] == {"start_date":"2026-06-02", "end_date":"2026-06-03"}
    before = dict(state)
    assert desk._replay_start("fixture")["error"]
    assert state == before and len(launched) == 1


def test_omitted_dates_still_run_full_dataset_extent(replay_boundary):
    _, state, launched = replay_boundary
    assert desk._replay_start("fixture")["started"] == "fixture"
    assert state["total_ticks"] == 5 * 288
    assert launched[0]["kwargs"] == {"start_date":"2026-06-01", "end_date":"2026-06-05"}


@pytest.mark.parametrize("dates", [
    {"start_date":"2026-06-02", "end_date":"2026-06-03"},
    {"start_date":[], "end_date":False}, {"start_date":"", "end_date":23}, {},
])
def test_post_preserves_raw_date_types_at_boundary(monkeypatch, dates):
    calls, responses = [], []
    monkeypatch.setattr(desk, "_replay_start", lambda dataset, **kwargs: calls.append((dataset,kwargs)) or {"fixture":True})
    body = json.dumps({"dataset":"fixture", "strategy":"A", "bundle":"", **dates}).encode()
    handler = desk.DeskHandler.__new__(desk.DeskHandler)
    handler.path = "/api/replay/run"
    handler.headers = {"Content-Length":str(len(body)), "X-Crypto-Desk":"1"}
    handler.rfile = BytesIO(body)
    handler._json = lambda code, payload: responses.append((code,payload))
    handler.do_POST()
    assert responses == [(200,{"fixture":True})]
    assert calls == [("fixture", {"strategy_id":"A", "bundle_file":None,
                                  "start_date":dates.get("start_date"), "end_date":dates.get("end_date")})]


def test_worker_passes_dates_and_strategy_to_existing_runner(replay_boundary, monkeypatch):
    _, state, _ = replay_boundary
    calls = []
    payload = {"dataset":{}, "fidelity":{}}
    monkeypatch.setattr(driver, "run_replay", lambda dataset, **kwargs: calls.append((dataset,kwargs)) or SimpleNamespace(
        as_document=lambda:dict(payload), run_id="fixture", economics=SimpleNamespace(seed_equity=100)))
    monkeypatch.setattr(report_module, "build_quant_report", lambda *args, **kwargs: {"fixture":True})
    desk._replay_worker("fixture", strategy_id="A5_htf_day_pullback", start_date="2026-06-02", end_date="2026-06-03")
    assert state["status"] == "done", state
    dataset, options = calls[0]
    assert dataset == desk._REPLAY_DATASETS_ROOT / "fixture"
    assert options["start_date"] == "2026-06-02" and options["end_date"] == "2026-06-03"
    assert options["step_interval"] == "5m"
    assert options["bundle"].strategy_id == "A5_htf_day_pullback"


def test_empty_runner_interval_surfaces_as_error(replay_boundary, monkeypatch):
    _, state, _ = replay_boundary
    def empty(*args, **kwargs):
        raise driver.ReplayRefused("selected UTC dates contain no shared bars to replay")
    monkeypatch.setattr(driver, "run_replay", empty)
    desk._replay_worker("fixture", start_date="2026-06-02", end_date="2026-06-02")
    assert state["status"] == "error"
    assert "no shared bars" in state["error"]
    assert "report" not in state
