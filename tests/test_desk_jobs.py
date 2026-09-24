"""Retired desk producer lanes — control-job no-op and read-only receipt freshness contracts.

대표님 2026-09-24 승인 "데스크 부속 수집기 제거": 레인은 전부 은퇴했다. 외부 제어면에 남은
``desk_jobs.py <lane> --once`` 등록은 성공 no-op 만 받고 어떤 저장소도 만들거나 바꾸지 않는다.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts.ops import crypto_desk as desk
from scripts.ops import desk_jobs


NOW = datetime(2026, 9, 8, 6, 12, 34, tzinfo=timezone.utc)
_RETIRED_LANES = (
    "direction-recorder",
    "macro-releases",
    "public-figures",
    "hyperliquid-cohort",
    "llm-scheduler",
)
_MISSING = {"last_produced_kst": None, "age_min": None, "producer": None}


@pytest.fixture()
def isolated_receipts(tmp_path, monkeypatch):
    monkeypatch.setattr(desk_jobs, "_RECEIPT_DB", tmp_path / "desk_jobs.sqlite3")
    monkeypatch.setattr(desk_jobs, "_utc_now", lambda: NOW)


def test_desk_jobs_accepts_only_retired_lanes():
    assert set(desk_jobs._RETIRED_LANES) == set(_RETIRED_LANES)


@pytest.mark.parametrize("lane", _RETIRED_LANES)
def test_retired_lane_is_a_successful_noop_that_creates_no_store(
    isolated_receipts, capsys, lane
):
    assert desk_jobs.main([lane, "--once"]) == 0

    summary = json.loads(capsys.readouterr().out.strip())
    assert summary["lane"] == lane and summary["producer"] == "job"
    assert summary["processed"] == 0 and summary["errors"] == []
    assert summary["idempotent_skip"] is True
    assert summary["details"]["retired"] is True
    assert summary["started_kst"] == "2026-09-08T15:12:34+09:00"
    assert not desk_jobs._RECEIPT_DB.exists()


def test_lane_freshness_reads_the_last_success_without_mutating_receipts(isolated_receipts):
    assert desk_jobs.lane_freshness("direction-recorder") == _MISSING

    connection = sqlite3.connect(desk_jobs._RECEIPT_DB)
    try:
        connection.execute(
            "CREATE TABLE desk_job_once (lane TEXT NOT NULL, slot_start_utc TEXT NOT NULL, "
            "status TEXT NOT NULL, started_at_utc TEXT NOT NULL, finished_at_utc TEXT, "
            "summary_json TEXT, PRIMARY KEY (lane, slot_start_utc))"
        )
        connection.executemany(
            "INSERT INTO desk_job_once VALUES (?,?,?,?,?,?)",
            [
                ("direction-recorder", "2026-09-08T06:00:00+00:00", "OK",
                 "2026-09-08T06:00:00+00:00", "2026-09-08T06:02:34+00:00",
                 json.dumps({"producer": "job"})),
                # A later failure is not production: freshness quotes the last success only.
                ("direction-recorder", "2026-09-08T06:05:00+00:00", "ERROR",
                 "2026-09-08T06:05:00+00:00", "2026-09-08T06:07:00+00:00",
                 json.dumps({"producer": "thread"})),
            ],
        )
        connection.commit()
    finally:
        connection.close()
    before = desk_jobs._RECEIPT_DB.read_bytes()

    assert desk_jobs.lane_freshness("direction-recorder", now=NOW) == {
        "last_produced_kst": "2026-09-08T15:02:34+09:00",
        "age_min": 10.0,
        "producer": "job",
    }
    assert desk_jobs.lane_freshness("unknown-lane", now=NOW) == _MISSING
    assert desk_jobs._RECEIPT_DB.read_bytes() == before


def test_once_flag_is_required(isolated_receipts):
    with pytest.raises(SystemExit) as exc:
        desk_jobs.main(["direction-recorder"])
    assert exc.value.code == 2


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
