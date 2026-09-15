"""S16-c shared desk thread/control-job receipt contracts."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts.ops import crypto_desk as desk
from scripts.ops import desk_jobs


NOW = datetime(2026, 9, 8, 6, 12, 34, tzinfo=timezone.utc)
@pytest.fixture()
def isolated_receipts(tmp_path, monkeypatch):
    monkeypatch.setattr(desk_jobs, "_RECEIPT_DB", tmp_path / "desk_jobs.sqlite3")
    monkeypatch.setattr(desk_jobs, "_utc_now", lambda: NOW)
    monkeypatch.setattr(desk, "_load_dotenv_into_process", lambda: None)
    monkeypatch.setattr(desk, "_macro_refresh_seconds", lambda _now: 3600.0)


@pytest.mark.parametrize(
    ("lane", "function_name"),
    [
        ("direction-recorder", "_direction_recorder_loop"),
        ("macro-releases", "_macro_release_cycle"),
        ("public-figures", "_public_figure_cycle"),
        ("hyperliquid-cohort", "_hyperliquid_collector_loop"),
    ],
)
def test_each_once_lane_imports_and_calls_existing_desk_function(
    isolated_receipts, monkeypatch, capsys, lane, function_name
):
    calls = []

    def fake_lane(*, once=False):
        calls.append(once)
        return {"processed": 3, "errors": [], "details": {"source": "existing-body"}}

    monkeypatch.setattr(desk, function_name, fake_lane)

    assert desk_jobs.main([lane, "--once"]) == 0

    assert calls == [True]
    summary = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert summary["lane"] == lane
    assert summary["producer"] == "job"
    assert summary["processed"] == 3
    assert summary["errors"] == []
    assert summary["started_kst"] == "2026-09-08T15:12:34+09:00"
    assert summary["ended_kst"] == "2026-09-08T15:12:34+09:00"
    assert summary["details"]["source"] == "existing-body"


def test_once_lane_exit_code_and_summary_report_errors(isolated_receipts, monkeypatch, capsys):
    calls = []

    def failed_lane(*, once=False):
        calls.append(once)
        return {"processed": 2, "errors": ["BTCUSDT: failed"]}

    monkeypatch.setattr(desk, "_direction_recorder_loop", failed_lane)

    assert desk_jobs.main(["direction-recorder", "--once"]) == 1
    summary = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert desk_jobs.main(["direction-recorder", "--once"]) == 0
    duplicate = json.loads(capsys.readouterr().out.strip().splitlines()[-1])

    assert calls == [True]
    assert summary["processed"] == 2
    assert summary["errors"] == ["BTCUSDT: failed"]
    assert summary["idempotent_skip"] is False
    assert duplicate["processed"] == 0
    assert duplicate["idempotent_skip"] is True
    assert duplicate["details"]["previous_status"] == "ERROR"


def test_job_then_thread_share_one_receipt_and_execute_once(
    isolated_receipts, monkeypatch
):
    calls = []

    def fake_lane(*, once=False):
        calls.append(once)
        return {"processed": 7, "errors": [], "details": {}}

    monkeypatch.setattr(desk, "_public_figure_cycle", fake_lane)

    first = desk_jobs.run_lane("public-figures", producer="job")
    second = desk._run_receipted_lane("public-figures")

    assert calls == [True]
    assert first["processed"] == 7 and first["producer"] == "job"
    assert second["processed"] == 0 and second["producer"] == "thread"
    assert second["idempotent_skip"] is True
    assert second["details"]["previous_status"] == "OK"


def test_macro_due_guard_survives_process_boundaries(isolated_receipts, monkeypatch):
    calls = []

    def fake_macro(*, once=False):
        calls.append(once)
        return {"processed": 1, "errors": [], "details": {}}

    monkeypatch.setattr(desk, "_macro_release_cycle", fake_macro)

    first = desk_jobs.run_lane("macro-releases", producer="thread")
    monkeypatch.setattr(desk_jobs, "_utc_now", lambda: NOW + timedelta(minutes=5))
    early = desk_jobs.run_lane("macro-releases", producer="job")
    monkeypatch.setattr(
        desk_jobs, "_utc_now", lambda: NOW + timedelta(hours=1, seconds=1)
    )
    due = desk_jobs.run_lane("macro-releases", producer="job")

    assert first["processed"] == 1
    assert early["processed"] == 0 and early["idempotent_skip"] is True
    assert early["details"]["previous_status"] == "NOT_DUE"
    assert due["processed"] == 1
    assert calls == [True, True]


def test_stale_running_is_reclaimed_after_timeout_plus_grace(
    isolated_receipts, monkeypatch
):
    calls = []
    lane = "public-figures"
    slot = desk_jobs._slot_start(NOW, desk_jobs._LANES[lane]["interval_seconds"])
    old_started = NOW - timedelta(
        seconds=desk_jobs._LANES[lane]["timeout_seconds"]
        + desk_jobs._STALE_GRACE_SECONDS
        + 1
    )
    connection = desk_jobs._connect_receipts()
    connection.execute(
        "INSERT INTO desk_job_once "
        "(lane,slot_start_utc,status,started_at_utc) VALUES (?,?, 'RUNNING', ?)",
        (lane, slot, desk_jobs._iso(old_started)),
    )
    connection.close()

    def fake_lane(*, once=False):
        calls.append(once)
        return {"processed": 3, "errors": [], "details": {}}

    monkeypatch.setattr(desk, "_public_figure_cycle", fake_lane)
    result = desk_jobs.run_lane(lane, producer="job")

    assert calls == [True]
    assert result["details"]["claim_status"] == "STALE_RUNNING"
    assert result["processed"] == 3
    assert desk_jobs._finish(
        lane,
        slot,
        started_at_utc=desk_jobs._iso(old_started),
        status="ERROR",
        finished_at_utc=desk_jobs._iso(NOW),
        summary={"errors": ["late stale worker"]},
    ) is False


def test_fresh_running_is_not_reclaimed(isolated_receipts, monkeypatch):
    lane = "public-figures"
    slot = desk_jobs._slot_start(NOW, desk_jobs._LANES[lane]["interval_seconds"])
    connection = desk_jobs._connect_receipts()
    connection.execute(
        "INSERT INTO desk_job_once "
        "(lane,slot_start_utc,status,started_at_utc) VALUES (?,?, 'RUNNING', ?)",
        (lane, slot, desk_jobs._iso(NOW - timedelta(minutes=1))),
    )
    connection.close()
    monkeypatch.setattr(
        desk,
        "_public_figure_cycle",
        lambda **_kwargs: pytest.fail("fresh RUNNING must not execute"),
    )

    result = desk_jobs.run_lane(lane, producer="thread")

    assert result["idempotent_skip"] is True
    assert result["details"]["previous_status"] == "RUNNING"


def test_fresh_running_in_an_older_slot_blocks_lane_overlap(
    isolated_receipts, monkeypatch
):
    lane = "public-figures"
    old_slot = desk_jobs._slot_start(
        NOW - timedelta(minutes=4), desk_jobs._LANES[lane]["interval_seconds"]
    )
    connection = desk_jobs._connect_receipts()
    connection.execute(
        "INSERT INTO desk_job_once "
        "(lane,slot_start_utc,status,started_at_utc) VALUES (?,?, 'RUNNING', ?)",
        (lane, old_slot, desk_jobs._iso(NOW - timedelta(minutes=4))),
    )
    connection.close()
    monkeypatch.setattr(
        desk,
        "_public_figure_cycle",
        lambda **_kwargs: pytest.fail("a fresh older slot must block lane overlap"),
    )

    result = desk_jobs.run_lane(lane, producer="job")

    assert result["idempotent_skip"] is True
    assert result["details"]["previous_status"] == "RUNNING"


def test_stale_running_in_an_older_slot_is_closed_before_new_claim(
    isolated_receipts, monkeypatch
):
    lane = "public-figures"
    old_slot = desk_jobs._slot_start(
        NOW - timedelta(hours=1), desk_jobs._LANES[lane]["interval_seconds"]
    )
    old_started = NOW - timedelta(hours=1)
    connection = desk_jobs._connect_receipts()
    connection.execute(
        "INSERT INTO desk_job_once "
        "(lane,slot_start_utc,status,started_at_utc) VALUES (?,?, 'RUNNING', ?)",
        (lane, old_slot, desk_jobs._iso(old_started)),
    )
    connection.close()
    monkeypatch.setattr(
        desk,
        "_public_figure_cycle",
        lambda **_kwargs: {"processed": 3, "errors": [], "details": {}},
    )

    result = desk_jobs.run_lane(lane, producer="job")

    assert result["details"]["claim_status"] == "STALE_RUNNING"
    connection = desk_jobs._connect_receipts()
    stale = connection.execute(
        "SELECT status, summary_json FROM desk_job_once WHERE lane=? AND slot_start_utc=?",
        (lane, old_slot),
    ).fetchone()
    connection.close()
    assert stale["status"] == "ERROR"
    assert "STALE_RUNNING" in stale["summary_json"]


def test_lane_freshness_is_success_only_and_nullable_when_missing(
    isolated_receipts, monkeypatch
):
    assert desk_jobs.lane_freshness("direction-recorder") == {
        "last_produced_kst": None,
        "age_min": None,
        "producer": None,
    }
    monkeypatch.setattr(
        desk,
        "_direction_recorder_loop",
        lambda **_kwargs: {"processed": 65, "errors": [], "details": {}},
    )
    desk_jobs.run_lane("direction-recorder", producer="thread")

    assert desk_jobs.lane_freshness("direction-recorder", now=NOW) == {
        "last_produced_kst": "2026-09-08T15:12:34+09:00",
        "age_min": 0.0,
        "producer": "thread",
    }


def test_direction_lane_fails_on_axis_failure_unavailable_panel_and_zero_rows(
    monkeypatch,
):
    fake_data = SimpleNamespace(
        SYMBOLS=("BTCUSDT",),
        direction_panel=lambda _symbol: {
            "available": False,
            "axes": [],
            "failures": ["펀딩: TransportError"],
        },
        record_direction_feed=lambda *_args: pytest.fail("unavailable panel must not persist"),
    )
    monkeypatch.setitem(sys.modules, "desk_data", fake_data)

    result = desk._direction_recorder_loop(once=True)

    assert result["rows"] == 0
    assert result["failed_axes"] == 1
    assert result["warning"]
    assert any("TransportError" in error for error in result["errors"])
    assert any("panel unavailable" in error for error in result["errors"])
    assert any("0 rows" in error for error in result["errors"])


def test_direction_lane_warns_below_measured_baseline_without_faking_an_error(
    monkeypatch,
):
    fake_data = SimpleNamespace(
        SYMBOLS=("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT"),
        direction_panel=lambda _symbol: {
            "available": True,
            "axes": [object()] * 11,
            "failures": [],
        },
        record_direction_feed=lambda _symbol, panel: len(panel["axes"]),
    )
    monkeypatch.setitem(sys.modules, "desk_data", fake_data)

    result = desk._direction_recorder_loop(once=True)

    assert result["rows"] == 55
    assert result["failed_axes"] == 0
    assert result["errors"] == []
    assert result["warning"] == "direction rows below baseline: 55<60 for 5 symbols"


def test_once_flag_is_required(isolated_receipts):
    with pytest.raises(SystemExit) as exc:
        desk_jobs.main(["direction-recorder"])
    assert exc.value.code == 2


def test_dotenv_failure_is_reported_on_stdout(isolated_receipts, monkeypatch, capsys):
    def fail_dotenv():
        raise ValueError("bad env line")

    monkeypatch.setattr(desk, "_load_dotenv_into_process", fail_dotenv)

    assert desk_jobs.main(["direction-recorder", "--once"]) == 1
    summary = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert summary["processed"] == 0
    assert summary["errors"] == ["dotenv: ValueError: bad env line"]


def test_desk_jobs_registers_only_four_non_llm_lanes():
    expected = {
        "direction-recorder": ("_direction_recorder_loop", 240),
        "macro-releases": ("_macro_release_cycle", 300),
        "public-figures": ("_public_figure_cycle", 300),
        "hyperliquid-cohort": ("_hyperliquid_collector_loop", 300),
    }

    assert set(desk_jobs._LANES) == set(expected)
    for lane, (function_name, timeout_seconds) in expected.items():
        assert desk_jobs._LANES[lane]["function"] == function_name
        assert desk_jobs._LANES[lane]["timeout_seconds"] == timeout_seconds


def test_retired_llm_lane_is_a_successful_noop_without_loading_runtime_env(
    isolated_receipts, monkeypatch, capsys
):
    monkeypatch.setattr(
        desk,
        "_load_dotenv_into_process",
        lambda: pytest.fail("retired lane must not load runtime env or call Ollama"),
    )

    assert desk_jobs.main(["llm-scheduler", "--once"]) == 0

    summary = json.loads(capsys.readouterr().out.strip())
    assert summary["processed"] == 0 and summary["errors"] == []
    assert summary["idempotent_skip"] is True
    assert summary["details"]["retired"] is True
    assert not desk_jobs._RECEIPT_DB.exists()


def test_macro_legacy_daily_due_migrates_once_without_rewriting_receipt(isolated_receipts, monkeypatch):
    calls = []
    monkeypatch.setattr(desk, "_macro_release_cycle", lambda **kwargs: calls.append(True) or {"processed": 1, "errors": []})
    connection = desk_jobs._connect_receipts()
    legacy = {"started_kst": desk_jobs._kst_iso(NOW), "details": {"next_due_at_utc": desk_jobs._iso(NOW + timedelta(days=1))}}
    connection.execute("INSERT INTO desk_job_once VALUES (?, ?, ?, ?, ?, ?)",
                       ("macro-releases", desk_jobs._iso(NOW), "OK", desk_jobs._iso(NOW), desk_jobs._iso(NOW), json.dumps(legacy)))
    connection.close()
    before = desk_jobs._RECEIPT_DB.read_bytes()
    slot, skip = desk_jobs._macro_slot_or_skip(NOW + timedelta(minutes=59))
    assert slot is None and skip["next_due_at_utc"] == desk_jobs._iso(NOW + timedelta(hours=1))
    assert desk_jobs._RECEIPT_DB.read_bytes() == before
    slot1, _ = desk_jobs._macro_slot_or_skip(NOW + timedelta(hours=2))
    slot2, _ = desk_jobs._macro_slot_or_skip(NOW + timedelta(hours=2, seconds=20))
    assert slot1 == slot2 == desk_jobs._iso(NOW + timedelta(hours=1))
    monkeypatch.setattr(desk_jobs, "_utc_now", lambda: NOW + timedelta(hours=2))
    assert desk_jobs.run_lane("macro-releases", producer="thread")["processed"] == 1
    assert desk_jobs.run_lane("macro-releases", producer="job")["idempotent_skip"] is True
    assert calls == [True]


def test_macro_due_migration_preserves_faster_release_cadence(monkeypatch):
    due = NOW + timedelta(seconds=30)
    monkeypatch.setattr(desk_jobs, "_latest_finished_summary", lambda lane: {
        "started_kst": desk_jobs._kst_iso(NOW), "details": {"next_due_at_utc": desk_jobs._iso(due)}})
    assert desk_jobs._macro_slot_or_skip(NOW + timedelta(seconds=10))[1]["next_due_at_utc"] == desk_jobs._iso(due)
    assert desk_jobs._macro_slot_or_skip(due)[0] == desk_jobs._iso(due)


def test_content_cycle_uses_one_explicit_source_interpreter(tmp_path, monkeypatch):
    calls=[]
    monkeypatch.setattr(desk,'_IS_WINDOWS',False)
    monkeypatch.setattr(desk,'_llm_status',lambda **kw:{'connection':{'ready':True}})
    monkeypatch.setattr(desk,'_interpretation_db_path',lambda:tmp_path/'content.sqlite3')
    def run(command,**kwargs):
        calls.append((command,kwargs))
        return SimpleNamespace(returncode=0,stdout='done',stderr='')
    monkeypatch.setattr(desk.subprocess,'run',run)
    result=desk._content_interpretation_cycle()
    assert len(calls)==1
    assert Path(calls[0][0][1]).name=='ollama_desk_brief.py'
    assert calls[0][0][2:5]==['--content-only','--content-store',str(tmp_path/'content.sqlite3')]
    assert calls[0][1]['timeout']==600
    assert result['details']['explicit_request'] is True


def test_content_only_cli_never_collects_full_market_context(monkeypatch, tmp_path):
    from scripts.llm import ollama_desk_brief as producer
    content_store=tmp_path/'content.sqlite3'
    initialized=[]
    drained=[]
    monkeypatch.setattr(sys,'argv',['ollama_desk_brief.py','--content-only','--content-store',str(content_store),'--model','fixture'])
    monkeypatch.setattr(producer,'initialize_archive',lambda path:initialized.append(path))
    monkeypatch.setattr(producer,'_ensure_store',lambda path:pytest.fail('content pass must not open full brief store'))
    monkeypatch.setattr(producer,'drain_pending',lambda *args,**kwargs:drained.append((args,kwargs)) or {'processed':2,'errors':[]})
    monkeypatch.setattr(producer,'_gather_facts',lambda *args:pytest.fail('content pass must not gather market context'))
    assert producer.main()==0
    assert initialized==[content_store]
    assert drained[0][0][0]==content_store
    assert drained[0][1]['content_only'] is True
