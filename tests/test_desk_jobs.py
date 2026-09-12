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
CONTROL_ROOT = Path(__file__).resolve().parents[2] / "control"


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
        ("llm-scheduler", "_llm_scheduler_loop"),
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
    slot = desk_jobs._slot_start(NOW, 1800)
    old_started = NOW - timedelta(
        seconds=desk_jobs._LANES["llm-scheduler"]["timeout_seconds"]
        + desk_jobs._STALE_GRACE_SECONDS
        + 1
    )
    connection = desk_jobs._connect_receipts()
    connection.execute(
        "INSERT INTO desk_job_once "
        "(lane,slot_start_utc,status,started_at_utc) VALUES (?,?, 'RUNNING', ?)",
        ("llm-scheduler", slot, desk_jobs._iso(old_started)),
    )
    connection.close()

    def fake_lane(*, once=False):
        calls.append(once)
        return {"processed": 3, "errors": [], "details": {}}

    monkeypatch.setattr(desk, "_llm_scheduler_loop", fake_lane)
    result = desk_jobs.run_lane("llm-scheduler", producer="job")

    assert calls == [True]
    assert result["details"]["claim_status"] == "STALE_RUNNING"
    assert result["processed"] == 3
    assert desk_jobs._finish(
        "llm-scheduler",
        slot,
        started_at_utc=desk_jobs._iso(old_started),
        status="ERROR",
        finished_at_utc=desk_jobs._iso(NOW),
        summary={"errors": ["late stale worker"]},
    ) is False


def test_fresh_running_is_not_reclaimed(isolated_receipts, monkeypatch):
    slot = desk_jobs._slot_start(NOW, 1800)
    connection = desk_jobs._connect_receipts()
    connection.execute(
        "INSERT INTO desk_job_once "
        "(lane,slot_start_utc,status,started_at_utc) VALUES (?,?, 'RUNNING', ?)",
        ("llm-scheduler", slot, desk_jobs._iso(NOW - timedelta(minutes=30))),
    )
    connection.close()
    monkeypatch.setattr(
        desk,
        "_llm_scheduler_loop",
        lambda **_kwargs: pytest.fail("fresh RUNNING must not execute"),
    )

    result = desk_jobs.run_lane("llm-scheduler", producer="thread")

    assert result["idempotent_skip"] is True
    assert result["details"]["previous_status"] == "RUNNING"


def test_fresh_running_in_an_older_slot_blocks_lane_overlap(
    isolated_receipts, monkeypatch
):
    old_slot = desk_jobs._slot_start(NOW - timedelta(minutes=30), 1800)
    connection = desk_jobs._connect_receipts()
    connection.execute(
        "INSERT INTO desk_job_once "
        "(lane,slot_start_utc,status,started_at_utc) VALUES (?,?, 'RUNNING', ?)",
        ("llm-scheduler", old_slot, desk_jobs._iso(NOW - timedelta(minutes=30))),
    )
    connection.close()
    monkeypatch.setattr(
        desk,
        "_llm_scheduler_loop",
        lambda **_kwargs: pytest.fail("a fresh older slot must block lane overlap"),
    )

    result = desk_jobs.run_lane("llm-scheduler", producer="job")

    assert result["idempotent_skip"] is True
    assert result["details"]["previous_status"] == "RUNNING"


def test_stale_running_in_an_older_slot_is_closed_before_new_claim(
    isolated_receipts, monkeypatch
):
    old_slot = desk_jobs._slot_start(NOW - timedelta(hours=1), 1800)
    old_started = NOW - timedelta(hours=1)
    connection = desk_jobs._connect_receipts()
    connection.execute(
        "INSERT INTO desk_job_once "
        "(lane,slot_start_utc,status,started_at_utc) VALUES (?,?, 'RUNNING', ?)",
        ("llm-scheduler", old_slot, desk_jobs._iso(old_started)),
    )
    connection.close()
    monkeypatch.setattr(
        desk,
        "_llm_scheduler_loop",
        lambda **_kwargs: {"processed": 3, "errors": [], "details": {}},
    )

    result = desk_jobs.run_lane("llm-scheduler", producer="job")

    assert result["details"]["claim_status"] == "STALE_RUNNING"
    connection = desk_jobs._connect_receipts()
    stale = connection.execute(
        "SELECT status, summary_json FROM desk_job_once WHERE lane=? AND slot_start_utc=?",
        ("llm-scheduler", old_slot),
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


def test_control_jobs_registry_contains_five_offset_desk_lanes():
    document = json.loads((CONTROL_ROOT / "registry" / "jobs.json").read_text(encoding="utf-8"))
    jobs = {row["id"]: row for row in document["jobs"]}
    expected = {
        "crypto-direction-recorder": (
            "direction-recorder", "2,7,12,17,22,27,32,37,42,47,52,57 * * * *", 240
        ),
        "crypto-macro-releases": (
            "macro-releases", "3,13,23,33,43,53 * * * *", 300
        ),
        "crypto-public-figures": (
            "public-figures", "4,9,14,19,24,29,34,39,44,49,54,59 * * * *", 300
        ),
        "crypto-hyperliquid-cohort": (
            "hyperliquid-cohort", "6,21,36,51 * * * *", 300
        ),
        "crypto-llm-scheduler": ("llm-scheduler", "11,41 * * * *", 2400),
    }

    for job_id, (lane, schedule, timeout_sec) in expected.items():
        row = jobs[job_id]
        assert row["project"] == "crypto"
        assert row["command"] == [
            ".venv-win/Scripts/python.exe",
            "scripts/ops/desk_jobs.py",
            lane,
            "--once",
        ]
        assert row["schedule"] == schedule
        assert row["timeout_sec"] == timeout_sec
        assert row["concurrency"] == "exclusive-per-project"
        assert row["approval"] is None
        assert row["on_failure"] == "record-and-continue"
        assert row["requires_health"] is True
        assert row["held_by_service"] == "dashboard"

    assert "crypto-briefing-observations" not in jobs
    assert "crypto-shadow-keepalive" in {row["id"] for row in document["staged_jobs"]}
    assert jobs["crypto-desk-keepalive"]["schedule"] == "*/5 * * * *"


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


def test_content_receipts_do_not_postpone_full_llm_after_restart(isolated_receipts):
    assert desk_jobs.llm_full_cycle_due(now=NOW)
    con=desk_jobs._connect_receipts()
    for minutes, full in [(29, True), (5, False)]:
        stamp=desk_jobs._iso(NOW-timedelta(minutes=minutes))
        con.execute("INSERT INTO desk_job_once VALUES (?,?,'OK',?,?,?)",
                    ('llm-scheduler',stamp,stamp,stamp,json.dumps({'details':{'full_cycle':full,'producers':{}}})))
    con.close()
    assert desk_jobs.llm_full_cycle_due(now=NOW) is False
    assert desk_jobs.llm_full_cycle_due(now=NOW+timedelta(minutes=1)) is True
    assert desk_jobs._LANES['llm-scheduler']['interval_seconds']==300


def test_legacy_full_llm_receipt_keeps_original_cadence(isolated_receipts):
    con=desk_jobs._connect_receipts()
    stamp=desk_jobs._iso(NOW-timedelta(minutes=4))
    con.execute("INSERT INTO desk_job_once VALUES (?,?,'ERROR',?,?,?)",
                ('llm-scheduler',stamp,stamp,stamp,json.dumps({'details':{'producers':{'desk_brief':{'ok':False}}}})))
    con.close()
    assert desk_jobs.llm_full_cycle_due(now=NOW) is False


def test_content_cycle_uses_same_serial_producer_without_full_work(isolated_receipts,monkeypatch):
    calls=[]
    monkeypatch.setattr(desk_jobs,'llm_full_cycle_due',lambda:False)
    monkeypatch.setattr(desk,'_IS_WINDOWS',False)
    monkeypatch.setattr(desk,'_llm_status',lambda **kw:{'connection':{'ready':True}})
    def run(command,**kwargs):
        calls.append((command,kwargs))
        return SimpleNamespace(returncode=0,stdout='done',stderr='')
    monkeypatch.setattr(desk.subprocess,'run',run)
    result=desk._llm_cycle()
    assert len(calls)==1
    assert Path(calls[0][0][1]).name=='ollama_desk_brief.py'
    assert calls[0][0][-1]=='--content-only'
    assert calls[0][1]['timeout']==600
    assert result['details']['full_cycle'] is False


def test_content_only_cli_never_collects_full_market_context(monkeypatch):
    from scripts.llm import ollama_desk_brief as producer
    closed=[]
    monkeypatch.setattr(sys,'argv',['ollama_desk_brief.py','--content-only','--model','fixture'])
    monkeypatch.setattr(producer,'_ensure_store',lambda path:SimpleNamespace(close=lambda:closed.append(True)))
    monkeypatch.setattr(producer,'drain_pending',lambda *args,**kwargs:{'processed':2,'errors':[]})
    monkeypatch.setattr(producer,'_gather_facts',lambda *args:pytest.fail('content pass must not gather market context'))
    assert producer.main()==0
    assert closed==[True]
