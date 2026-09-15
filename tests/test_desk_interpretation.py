"""Saved-input advisory integration: temporary SQLite and fake LLM only."""
from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from dashboard import desk_interpretation as archive
from scripts.llm import ollama_desk_brief as producer
from scripts.ops import crypto_desk as desk


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / archive.STORE_NAME
    archive.initialize_archive(path)
    monkeypatch.setattr(desk, "_interpretation_db_path", lambda: path)
    return path


def capture(db, payload=None, *, scope="trade", panel="trade", cutoff=None):
    return archive.capture_response(db, payload if payload is not None else {"count": 3},
                                    scope=scope, panel=panel, source_ref="/api/" + panel,
                                    source_cutoff=cutoff)


def capture_content_page(db, path, payload):
    """Explicit-request test helper; ordinary Desk GETs no longer call this path."""
    from scripts.ops.desk_data import briefing_content_snapshot

    def attach(kind, rows, context=None):
        return [
            {**row, **archive.capture_content(
                db, briefing_content_snapshot(kind, row, context=context)
            )}
            for row in rows or []
        ]

    if path == "/api/markets":
        people = payload.get("public_figures")
        return {
            **payload,
            "news": attach("news", payload.get("news")),
            "public_figures": (
                {**people, "rows": attach("people", people.get("rows"))}
                if isinstance(people, dict) else people
            ),
        }
    if path == "/api/hyperliquid/cohort":
        return {**payload, "rows": attach("whales", payload.get("rows"), payload)}
    return payload


def identity(response):
    return response["desk_evidence"]["evidence_id"]


def fake_llm(prompt, **kwargs):
    meta_text, raw_text = prompt.split("\nEVIDENCE:\n")[1].split("\nSAVED_SNAPSHOT:\n")
    meta, raw = json.loads(meta_text), json.loads(raw_text)
    ref = meta["model_input_refs"][0]
    return {"input_digest": meta["input_digest"], "summary": "저장된 화면의 관측입니다.",
            "findings": [{"text": "저장된 근거가 있습니다.", "refs": [ref]}],
            "caveats": "매매에 사용하지 않는 저장 시점 해석입니다."}


def drain(db, generate=fake_llm, **kwargs):
    return archive.drain_pending(db, model="fake-local", generate=generate, **kwargs)


def test_exact_response_is_committed_before_model_with_immutable_roots(db):
    payload = {"count": 3, "evidence": {"id": "existing"}, "ai": ["existing-type"],
               "nested": {"null": None, "f": 1.5}, "as_of": "2026-01-01T00:00:00Z"}
    response = capture(db, payload)
    eid = identity(response)
    assert payload == {key: response[key] for key in payload}
    assert "desk_evidence" not in payload
    assert response["desk_interpretation"]["state"] == "pending"
    serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    assert response["desk_evidence"]["input_digest"] == hashlib.sha256(serialized.encode()).hexdigest()

    def model(prompt, **kwargs):
        saved = archive.read_interpretation(db, eid)
        assert saved["raw_snapshot"] == payload
        assert saved["desk_interpretation"]["result"] is None
        assert serialized in prompt
        return fake_llm(prompt, **kwargs)

    assert drain(db, model)["processed"] == 1
    current = archive.read_interpretation(db, eid)
    result = current["desk_interpretation"]["result"]
    assert current["desk_interpretation"]["state"] == "ready"
    assert result["evidence_id"] == eid
    assert result["input_digest"] == response["desk_evidence"]["input_digest"]
    assert result["snapshot_url"].endswith(eid)
    assert result["model"] == "fake-local"
    assert result["captured_at"] == response["desk_evidence"]["captured_at"]
    assert result["source_cutoff"] is None and result["analysis"] == "snapshot"
    with sqlite3.connect(db) as con:
        for table in ("desk_evidence", "desk_interpretation_results"):
            with pytest.raises(sqlite3.IntegrityError, match="immutable"):
                con.execute(f"DELETE FROM {table}")
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            con.execute("UPDATE desk_evidence SET payload_json='{}'")


def test_latest_pending_per_scope_dedup_and_bounded_drain(db):
    first = capture(db, {"count": 1})
    latest = capture(db, {"count": 2})
    for _ in range(20):
        assert identity(capture(db, {"count": 2})) == identity(latest)
    for number in range(8):
        capture(db, {"count": number}, scope=f"other:{number}")
    assert drain(db, limit=100)["processed"] == 5
    assert archive.read_interpretation(db, identity(first))["desk_interpretation"]["state"] == "old"
    assert archive.read_interpretation(db, identity(latest))["desk_interpretation"]["state"] == "ready"
    assert drain(db)["processed"] == 4
    assert drain(db)["processed"] == 0
    with sqlite3.connect(db) as con:
        assert con.execute("SELECT count(*) FROM desk_evidence").fetchone()[0] == 10


def test_content_only_drain_never_processes_legacy_page_snapshots(db):
    page = capture(db, {"count": 7}, scope="trade", panel="trade")
    content = capture_content_page(
        db, "/api/markets", {"news": [{"title": "Explicit source document"}]}
    )["news"][0]

    result = drain(db, content_llm, content_only=True)

    assert result == {"processed": 1, "errors": []}
    assert archive.read_interpretation(db, content["evidence_id"])["desk_interpretation"]["state"] == "ready"
    assert archive.read_interpretation(db, identity(page))["desk_interpretation"]["state"] == "pending"


def test_duplicate_current_head_is_readonly_and_refreshes_interpretation(db, monkeypatch):
    first = capture(db)
    drain(db)
    connect = archive._connect
    modes = []

    def checked_connect(path, *, readonly=True):
        modes.append(readonly)
        assert readonly, "unchanged head must not acquire a writer"
        return connect(path, readonly=readonly)

    monkeypatch.setattr(archive, "_connect", checked_connect)
    with sqlite3.connect(db) as writer:
        writer.execute("BEGIN IMMEDIATE")
        response = capture(db)
    assert modes and all(modes)
    assert identity(response) == identity(first)
    assert response["desk_interpretation"]["state"] == "ready"
    assert response["desk_interpretation"]["result"]["evidence_id"] == identity(first)


def test_retained_nonhead_requires_write_and_reports_failure(db, monkeypatch):
    first = capture(db, {"count": 1})
    latest = capture(db, {"count": 2})
    connect = archive._connect

    def deny_write(path, *, readonly=True):
        if not readonly:
            raise sqlite3.OperationalError("database is locked")
        return connect(path, readonly=True)

    monkeypatch.setattr(archive, "_connect", deny_write)
    failed = capture(db, {"count": 1})
    assert failed["desk_evidence"]["state"] == "persistence_error"
    assert "locked" in failed["desk_evidence"]["error"]
    assert archive.read_interpretation(db, identity(first))["desk_interpretation"]["superseded"]
    assert not archive.read_interpretation(db, identity(latest))["desk_interpretation"]["superseded"]
    monkeypatch.setattr(archive, "_connect", connect)
    restored = capture(db, {"count": 1})
    assert identity(restored) == identity(first)
    assert not restored["desk_interpretation"]["superseded"]


def test_duplicate_read_rechecks_concurrently_changed_head(db, monkeypatch):
    first = capture(db)
    save = archive.save_evidence

    def interleaved_save(path, payload, **kwargs):
        result = save(path, payload, **kwargs)
        save(path, {"count": 4}, **kwargs)
        return result

    monkeypatch.setattr(archive, "save_evidence", interleaved_save)
    response = capture(db)
    assert identity(response) == identity(first)
    assert response["desk_interpretation"]["superseded"]
    assert response["desk_interpretation"]["state"] == "old"


def test_previous_result_never_rebound_to_new_source_and_read_never_uses_future_result(db):
    old = capture(db, {"count": 1})
    drain(db)
    new = capture(db, {"count": 2})
    state = new["desk_interpretation"]
    assert state["state"] == "pending" and state["result"] is None
    assert state["previous"]["evidence_id"] == identity(old)
    assert state["previous"]["input_digest"] != new["desk_evidence"]["input_digest"]
    assert state["previous"]["snapshot_url"] == old["desk_evidence"]["snapshot_url"]
    assert state["previous"]["captured_at"] == old["desk_evidence"]["captured_at"]
    drain(db)
    old_read = archive.read_interpretation(db, identity(old))
    assert old_read["desk_interpretation"]["state"] == "old"
    assert old_read["desk_interpretation"]["result"]["evidence_id"] == identity(old)
    assert old_read["desk_interpretation"]["previous"] is None


@pytest.mark.parametrize("kind", ["exception", "ref", "digest", "number", "imperative", "keys"])
def test_errors_never_claim_model_success_or_relabel_prior_success(db, kind):
    old = capture(db, {"count": 1})
    drain(db)
    latest = capture(db, {"count": 2})

    def model(prompt, **kwargs):
        doc = fake_llm(prompt, **kwargs)
        if kind == "exception":
            raise TimeoutError("fake unavailable")
        if kind == "ref":
            doc["findings"][0]["refs"] = ["/missing"]
        if kind == "digest":
            doc["input_digest"] = "wrong-root"
        if kind == "number":
            doc["findings"][0]["text"] = "건수는 999개입니다."
        if kind == "imperative":
            doc["summary"] = "지금 매수하세요."
        if kind == "keys":
            doc["instruction"] = "buy"
        return doc

    assert len(drain(db, model)["errors"]) == 1
    state = archive.read_interpretation(db, identity(latest))["desk_interpretation"]
    assert state["state"] == "error" and state["result"] is None and state["error"]
    assert state["previous"]["evidence_id"] == identity(old)
    assert drain(db)["processed"] == 0  # no poll-triggered retry storm


def test_capture_clock_is_not_backdated_and_original_source_clocks_survive(db, monkeypatch):
    now = "2026-09-10T10:00:00+00:00"
    monkeypatch.setattr(archive, "_now", lambda: now)
    source = {"as_of": "2026-01-01T00:00:00Z", "rows": [{"event_time": "2025-12-31", "observed_at": None}],
              "future_calendar": {"event_time": "2026-12-01"}}
    response = capture(db, source, cutoff=source["as_of"])
    evidence = response["desk_evidence"]
    assert evidence["captured_at"] == now and evidence["source_cutoff"] == source["as_of"]
    assert evidence["analysis"] == "retrospective"
    assert evidence["source_clocks"]["/rows/0/observed_at"] is None
    assert evidence["source_clocks"]["/future_calendar/event_time"] == "2026-12-01"
    assert archive.read_interpretation(db, identity(response))["raw_snapshot"] == source
    monkeypatch.setattr(archive, "_now", lambda: "2026-09-10T12:00:00+00:00")
    assert archive.read_interpretation(db, identity(response))["desk_interpretation"]["state"] == "old"


def test_missing_and_legacy_store_are_read_only_and_never_invent_raw_input(tmp_path):
    db = tmp_path / "missing" / "legacy.sqlite3"
    assert archive.read_interpretation(db, "ev_missing")["desk_interpretation"]["state"] == "unavailable"
    assert not db.parent.exists()
    db.parent.mkdir()
    with sqlite3.connect(db) as con:
        con.execute("CREATE TABLE desk_brief(input_digest TEXT, brief_json TEXT)")
        con.execute("INSERT INTO desk_brief VALUES ('old','{}')")
    before = db.read_bytes(), db.stat().st_mtime_ns
    result = archive.read_interpretation(db, "ev_missing")
    assert result["raw_snapshot"] is None and result["desk_interpretation"]["result"] is None
    assert (db.read_bytes(), db.stat().st_mtime_ns) == before
    assert capture(db)["desk_evidence"]["state"] == "persistence_error"
    assert (db.read_bytes(), db.stat().st_mtime_ns) == before


def test_archive_failure_keeps_original_source_data(db, monkeypatch):
    def fail(*args, **kwargs):
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(archive, "save_evidence", fail)
    original = {"available": True, "evidence": "legacy", "count": 7}
    response = capture(db, original)
    assert all(response[key] == value for key, value in original.items())
    assert response["desk_interpretation"]["state"] == "persistence_error"
    assert response["desk_interpretation"]["result"] is None
    assert response["desk_evidence"]["snapshot_url"] is None


def test_restart_recovers_expired_claim_without_a_new_source_read(db, monkeypatch):
    response = capture(db)
    claimed = archive._claim(db, "trade")
    assert claimed
    assert drain(db)["processed"] == 0
    with sqlite3.connect(db) as con:
        con.execute("UPDATE desk_interpretation_claims SET expires_at=0")
    monkeypatch.setattr(producer, "_gather_facts", lambda *_: pytest.fail("must not repull source"))
    assert drain(Path(str(db)))["processed"] == 1
    with pytest.raises(ValueError, match="superseded"):
        archive.record_result(db, identity(response), model="stale-worker", result={}, claim_token=claimed[1])


def test_concurrent_claims_generate_only_once(db):
    capture(db)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: drain(db), range(4)))
    assert sum(result["processed"] for result in results) == 1


def test_raw_input_retained_after_upstream_pruning_and_restart(db, tmp_path):
    source = tmp_path / "upstream.sqlite3"
    with sqlite3.connect(source) as con:
        con.execute("CREATE TABLE source(value TEXT)")
        con.execute("INSERT INTO source VALUES ('original')")
    payload = {"events": [{"source_id": "root-1", "value": "original"}]}
    response = capture(db, payload)
    drain(db)
    with sqlite3.connect(source) as con:
        con.execute("DELETE FROM source")
    archive.initialize_archive(db)
    saved = archive.read_interpretation(db, identity(response))
    assert saved["raw_snapshot"] == payload
    assert saved["desk_interpretation"]["result"]["evidence_id"] == identity(response)


def test_general_json_response_does_not_archive_or_change_payload(db, monkeypatch):
    raw = {"available": True, "evidence": [], "ai": {"source": "prior"}, "count": 2}
    handler = desk.DeskHandler.__new__(desk.DeskHandler)
    handler.wfile = io.BytesIO()
    handler.send_response = lambda _code: None
    handler.send_header = lambda *_args: None
    handler.end_headers = lambda: None
    monkeypatch.setattr(archive, "capture_response", lambda *_a, **_k: pytest.fail("GET archived"))

    handler._json(200, raw)

    assert json.loads(handler.wfile.getvalue()) == raw
    with sqlite3.connect(db) as con:
        assert con.execute("SELECT count(*) FROM desk_evidence").fetchone()[0] == 0


def handler_get(path):
    handler = desk.DeskHandler.__new__(desk.DeskHandler)
    handler.path = path
    handler.command = "GET"
    handler.wfile = io.BytesIO()
    codes = []
    handler.send_response = codes.append
    handler.send_header = lambda *args: None
    handler.end_headers = lambda: None
    handler.do_GET()
    return codes[0], json.loads(handler.wfile.getvalue())


def test_saved_get_is_read_only_and_does_not_reassemble_sources(db, monkeypatch):
    response = capture(db)
    before = db.read_bytes(), db.stat().st_mtime_ns
    monkeypatch.setattr(desk, "_reader", lambda: pytest.fail("retrieval must not use source reader"))
    monkeypatch.setattr(archive, "initialize_archive", lambda *_: pytest.fail("GET must not migrate"))
    code, out = handler_get(response["desk_evidence"]["snapshot_url"])
    assert code == 200 and out["raw_snapshot"] == {"count": 3}
    assert (db.read_bytes(), db.stat().st_mtime_ns) == before
    assert handler_get("/api/interpretation")[0] == 400


def test_replay_result_uses_existing_completed_report(db, monkeypatch):
    report = {"net_r": 1.2, "start_date": "2026-01-01", "end_date": "2026-01-02"}
    monkeypatch.setattr(desk, "_REPLAY_STATE", {"status": "done", "report": report, "dataset": "fixture"})
    before = (db.read_bytes(), db.stat().st_mtime_ns)
    code, out = handler_get("/api/replay/result")
    assert code == 200 and out["report"] == report
    assert "desk_evidence" not in out and "desk_interpretation" not in out
    assert (db.read_bytes(), db.stat().st_mtime_ns) == before


def test_market_brief_commits_input_before_existing_model_workflow(db, monkeypatch):
    facts = {"schema": "ollama_desk_brief_input.v2", "context_as_of": "2026-01-01",
             "crypto_evidence": {"as_of": "2026-01-01", "crypto": {"core_assets": [{"symbol": "BTCUSDT"}]}}}
    monkeypatch.setattr(sys, "argv", ["ollama_desk_brief", "--data-dir", str(db.parent), "--model", "fake-local"])
    monkeypatch.setattr(producer, "_gather_facts", lambda *_: facts)
    legacy_db = db.parent / "ollama_desk_brief.sqlite3"
    calls = []

    def model(model_name, saved):
        assert saved == facts and saved is not facts
        with sqlite3.connect(legacy_db) as con:
            row = con.execute("SELECT evidence_id,payload_json FROM desk_evidence WHERE panel='market_brief'").fetchone()
            assert row and json.loads(row[1]) == facts
            assert con.execute("SELECT count(*) FROM desk_brief_history").fetchone()[0] == 0
        calls.append(model_name)
        return {**{key: "저장된 관측 해석입니다." for key in producer._OUTPUT_FIELDS},
                "evidence_ids": ["crypto.core_assets"], "schema": "crypto_desk_brief.v2"}

    monkeypatch.setattr(producer, "_brief_with_retries", model)
    assert producer.main() == 0 and calls == ["fake-local"]
    with sqlite3.connect(legacy_db) as con:
        row = con.execute("SELECT evidence_id FROM desk_evidence WHERE panel='market_brief'").fetchone()
        brief = json.loads(con.execute("SELECT brief_json FROM desk_brief").fetchone()[0])
        assert brief["desk_evidence"]["evidence_id"] == row[0]
    saved = archive.read_interpretation(legacy_db, row[0])
    assert saved["desk_interpretation"]["result"]["summary"] == "저장된 관측 해석입니다."


def test_market_model_not_called_when_archive_write_fails(db, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["ollama_desk_brief", "--data-dir", str(db.parent), "--model", "fake"])
    monkeypatch.setattr(producer, "_gather_facts", lambda *_: {"count": 1})
    monkeypatch.setattr(producer, "_brief_with_retries", lambda *_: pytest.fail("model called before persisted input"))

    def fail(*args, **kwargs):
        raise sqlite3.OperationalError("archive unavailable")

    monkeypatch.setattr(producer, "save_evidence", fail)
    with pytest.raises(sqlite3.OperationalError, match="archive unavailable"):
        producer.main()


def test_large_snapshot_has_bounded_persisted_model_excerpt_and_keeps_full_raw(db):
    raw = {"count": 700, "candles": [{"ts": number, "close": number, "note": "관측" * 90} for number in range(700)]}
    response = capture(db, raw)

    def model(prompt, **kwargs):
        meta = json.loads(prompt.split("\nEVIDENCE:\n")[1].split("\nSAVED_SNAPSHOT:\n")[0])
        assert len(prompt.encode("utf-8")) < 40_000
        assert meta["input_truncated"] is True
        assert "/candles" in meta["omitted_refs"]
        with sqlite3.connect(db) as con:
            saved = con.execute("SELECT model_input_json,model_input_digest FROM desk_interpretation_inputs").fetchone()
        assert saved and hashlib.sha256(saved[0].encode()).hexdigest() == saved[1]
        doc = fake_llm(prompt, **kwargs)
        doc["findings"][0] = {"text": "최근 가격은 699입니다.", "refs": ["/candles/699/close"]}
        return doc

    assert drain(db, model)["processed"] == 1
    out = archive.read_interpretation(db, identity(response))
    assert out["raw_snapshot"] == raw
    assert out["desk_interpretation"]["result"]["input_truncated"] is True
    assert out["desk_interpretation"]["result"]["model_input_digest"]


def test_projected_model_cannot_cite_omitted_facts_even_if_raw_contains_them(db):
    raw = {"candles": [{"close": index, "note": "한글" * 200} for index in range(1000)]}
    response = capture(db, raw)

    def model(prompt, **kwargs):
        doc = fake_llm(prompt, **kwargs)
        doc["findings"][0] = {"text": "중간 가격입니다.", "refs": ["/candles/555/close"]}
        return doc

    assert drain(db, model)["errors"]
    state = archive.read_interpretation(db, identity(response))["desk_interpretation"]
    assert state["state"] == "error" and "outside" in state["error"]


def test_future_cutoff_is_explicit_failure_without_falsifying_capture_clock(db):
    out = capture(db, {"count": 1}, cutoff="2099-01-01T00:00:00Z")
    assert out["count"] == 1
    assert out["desk_evidence"]["state"] == "persistence_error"
    assert "source_cutoff_after_capture" in out["desk_evidence"]["error"]


@pytest.mark.parametrize("cutoff", ["2026-01-01", "2026-01-01T12:00:00"])
def test_naive_cutoff_is_rejected_without_timezone_guess(db, cutoff):
    out = capture(db, {"count": 1}, cutoff=cutoff)
    assert out["desk_evidence"]["state"] == "persistence_error"
    assert "source_cutoff_timezone_required" in out["desk_evidence"]["error"]


def test_results_and_previous_carry_original_retrospective_basis(db):
    old = capture(db, {"count": 1}, panel="rejected", cutoff="2026-01-01T00:00:00Z")
    drain(db)
    new = capture(db, {"count": 2}, panel="rejected", cutoff="2026-01-02T00:00:00Z")
    prior = new["desk_interpretation"]["previous"]
    assert prior["captured_at"] == old["desk_evidence"]["captured_at"]
    assert prior["source_cutoff"] == "2026-01-01T00:00:00Z"
    assert prior["analysis"] == "retrospective"
    drain(db)
    result = archive.read_interpretation(db, identity(new))["desk_interpretation"]["result"]
    assert result["source_cutoff"] == "2026-01-02T00:00:00Z"
    assert result["input_digest"] == new["desk_evidence"]["input_digest"]


def test_changed_head_cannot_create_second_inflight_model_for_same_scope(db):
    capture(db, {"count": 1})
    assert archive._claim(db, "trade")
    capture(db, {"count": 2})
    assert drain(db)["processed"] == 0


def test_json_pointer_escaping_and_invalid_indexes():
    raw = {"a/b": {"x~y": [12]}}
    assert archive.resolve_ref(raw, "/a~1b/x~0y/0") == 12
    for ref in ("", "/a~2b", "/a~1b/x~0y/-1", "/a~1b/x~0y/00", "/a~1b/x~0y/1"):
        with pytest.raises(ValueError):
            archive.resolve_ref(raw, ref)


def content_llm(prompt, **kwargs):
    meta_text, raw_text = prompt.split("\nEVIDENCE:\n")[1].split("\nSAVED_SNAPSHOT:\n")
    meta, raw = json.loads(meta_text), json.loads(raw_text)
    assert "ONE source document" in prompt
    assert raw["schema"] == "desk.content.v1"
    assert kwargs["schema"]["properties"]["findings"]["items"]["required"] == ["kind", "text", "refs"]
    return {"input_digest": meta["input_digest"], "summary": "공개된 원문의 한국어 요약입니다.",
            "findings": [
                {"kind": "direction", "text": "시장 방향에 미치는 영향은 미확인입니다.", "refs": ["/title"]},
                {"kind": "condition", "text": "추가 가격 반응 확인이 필요합니다.", "refs": ["/original"]},
                {"kind": "countercase", "text": "반대 근거가 아직 제공되지 않았습니다.", "refs": ["/original"]}],
            "caveats": "제목만 근거로 하며 원문 발췌 범위 밖의 사실은 확인하지 않았습니다."}


def test_individual_content_routes_keep_raw_and_resolve_real_local_results(db, monkeypatch):
    raw = {"news": [{"seq": 7, "title": "ETF inflows slow", "source": "Fixture",
                      "link": "https://example.test/article", "ts": "2026-09-01T00:00:00Z"}],
           "public_figures": {"rows": [{"post_id": "post-1", "display_name": "Official",
                                        "title": "Policy update", "excerpt": "No new decision announced.",
                                        "mapped_assets": ["BTC"], "url": "https://example.test/post"}]}}
    before = json.dumps(raw, sort_keys=True)
    response = capture_content_page(db, "/api/markets", raw)
    news = response["news"][0]
    people = response["public_figures"]["rows"][0]
    assert news["title"] == raw["news"][0]["title"]
    assert news["interpretation"]["state"] == "pending"
    assert news["body_basis"] == "headline_only"
    assert people["body_basis"] == "excerpt"
    assert json.dumps(raw, sort_keys=True) == before
    assert drain(db, content_llm)["processed"] == 2
    refreshed = capture_content_page(db, "/api/markets", raw)["news"][0]
    assert refreshed["evidence_id"] == news["evidence_id"]
    assert refreshed["interpretation"]["summary"] == "공개된 원문의 한국어 요약입니다."
    assert refreshed["detail_url"].endswith(news["evidence_id"])
    detail = archive.read_interpretation(db, news["evidence_id"])
    assert detail["raw_snapshot"]["original"] == raw["news"][0]
    assert detail["raw_snapshot"]["published_at"] == "2026-09-01T00:00:00Z"
    assert {f["kind"] for f in detail["desk_interpretation"]["result"]["findings"]} == {
        "direction", "condition", "countercase"}
    assert drain(db, content_llm)["processed"] == 0


def test_content_source_identity_survives_reordering_but_version_quotes_changed_text(db):
    first = {"post_id": "stable", "display_name": "Public office", "title": "First title"}
    second = {"post_id": "other", "display_name": "Public office", "title": "Other title"}
    def rows(values):
        return capture_content_page(db, "/api/markets", {"public_figures": {"rows": values}})["public_figures"]["rows"]
    a, b = rows([first, second])
    reordered = rows([second, first])
    assert [r["evidence_id"] for r in reordered] == [b["evidence_id"], a["evidence_id"]]
    changed = rows([{**first, "excerpt": "New body excerpt"}])[0]
    assert changed["source_id"] == a["source_id"]
    assert changed["evidence_id"] != a["evidence_id"]
    assert archive.read_interpretation(db, a["evidence_id"])["desk_interpretation"]["superseded"]


def test_wallet_content_ignores_polling_age_but_preserves_capture_and_coverage(db):
    source = {"captured_at": "2026-09-01T00:00:00Z", "cohort_digest": "members",
              "age_seconds": 10, "coverage_ratio": 0.8, "attempted_wallets": 10,
              "successful_wallets": 8, "rows": [{"asset": "BTC", "notional_long_ratio": 0.7}]}
    a = capture_content_page(db, "/api/hyperliquid/cohort", source)["rows"][0]
    b = capture_content_page(db, "/api/hyperliquid/cohort", {**source, "age_seconds": 80})["rows"][0]
    assert a["evidence_id"] == b["evidence_id"]
    raw = archive.read_interpretation(db, a["evidence_id"])["raw_snapshot"]
    assert raw["observation"]["coverage_ratio"] == 0.8
    assert raw["body_basis"] == "observed_snapshot"
    changed = capture_content_page(db, "/api/hyperliquid/cohort", {
        **source, "captured_at": "2026-09-01T00:15:00Z"})["rows"][0]
    assert changed["source_id"] == a["source_id"] and changed["evidence_id"] != a["evidence_id"]


@pytest.mark.parametrize("mutation", ["english", "unsupported_number", "omitted_kind", "missing_title_caveat"])
def test_content_model_failures_remain_visible_without_fabricating_a_summary(db, mutation):
    response = capture_content_page(db, "/api/markets", {"news": [{"title": "Original news"}]})["news"][0]
    def invalid(prompt, **kwargs):
        result = content_llm(prompt, **kwargs)
        if mutation == "english":
            result["summary"] = "English only"
        elif mutation == "unsupported_number":
            result["findings"][0]["text"] = "가격이 999999만큼 상승했습니다."
        elif mutation == "omitted_kind":
            result["findings"][0].pop("kind")
        else:
            result["caveats"] = "관측을 해석했습니다."
        return result
    assert drain(db, invalid)["errors"]
    result = archive.read_interpretation(db, response["evidence_id"])["desk_interpretation"]
    assert result["state"] == "error" and result["result"] is None


def test_rss_preserves_supplied_excerpt_without_an_article_request(monkeypatch):
    from scripts.ops import desk_data
    seen = []
    xml = b'<rss><channel><item><title>Original title</title><link>https://example.test/a</link><description>&lt;p&gt;Existing feed excerpt&lt;/p&gt;</description></item></channel></rss>'
    def open_feed(request, **kwargs):
        seen.append(request.full_url)
        return io.BytesIO(xml)
    monkeypatch.setattr(desk_data.urllib.request, "urlopen", open_feed)
    result = desk_data._news()
    assert result[0]["excerpt"] == "Existing feed excerpt"
    assert result[0]["excerpt_source"] == "rss_description"
    assert seen == [desk_data._NEWS_FEEDS[0][1]]


def test_content_detail_error_and_historical_dates_remain_explicit(db, monkeypatch):
    from datetime import datetime, timedelta, timezone
    captured_at = datetime.now(timezone.utc)
    monkeypatch.setattr(archive, "_now", lambda: captured_at.isoformat())
    first = capture_content_page(db, "/api/markets", {
        "news": [{"title": "Original report", "published_at": "2025-01-01T00:00:00Z"}]})["news"][0]
    assert drain(db, content_llm)["processed"] == 1
    monkeypatch.setattr(archive, "_now", lambda: (captured_at + timedelta(hours=2)).isoformat())
    code, detail = handler_get(first["detail_url"])
    assert code == 200
    assert detail["desk_interpretation"]["state"] == "ready"
    assert detail["raw_snapshot"]["published_at"] == "2025-01-01T00:00:00Z"
    missing = db.parent / "not_initialized.sqlite3"
    monkeypatch.setattr(desk, "_interpretation_db_path", lambda: missing)
    failed = capture_content_page(missing, "/api/markets", {"news": [{"title": "Still visible"}]})["news"][0]
    assert failed["title"] == "Still visible" and failed["evidence_id"] is None
    assert failed["interpretation"]["state"] == "persistence_error"
    assert failed["interpretation"]["summary"] is None and not missing.exists()


def test_history_routes_project_reader_only_without_model_or_capture(db, monkeypatch):
    from types import SimpleNamespace
    calls = []
    macro = {"available": True, "series": [{"kind": "cpi", "points": [{"period": "2020-01", "actual": 2}]}],
             "note": "수정된 최신 역사자료이며 발표시점에 알려진 값이 아닙니다."}
    whales = {"available": True, "history": [{"asset": "BTC", "net_notional": 12}],
              "note": "가격과 모집단 변화가 포함되며 자금 유입이 아닙니다."}
    def read(kind, result):
        calls.append(kind)
        return result
    reader = SimpleNamespace(macro_history=lambda: read("macro", macro),
                             hyperliquid_history=lambda: read("whales", whales))
    monkeypatch.setattr(desk, "_reader", lambda: reader)
    monkeypatch.setattr(desk, "_cached", lambda key, fn: fn())
    before = db.read_bytes()
    assert handler_get("/api/macro/history") == (200, macro)
    assert handler_get("/api/hyperliquid/history") == (200, whales)
    assert calls == ["macro", "whales"] and db.read_bytes() == before


def test_existing_brief_producer_drains_individual_documents_without_new_worker(db, monkeypatch):
    row = capture_content_page(db, "/api/markets", {"news": [{"title": "Stored document"}]})["news"][0]
    monkeypatch.setattr(sys, "argv", [
        "ollama_desk_brief", "--content-only", "--content-store", str(db), "--model", "fake-local"
    ])
    monkeypatch.setattr(producer, "generate_json", content_llm)
    # Deliberately no market evidence: this isolates the existing drain and proves
    # document work does not require price collection or a second model worker.
    monkeypatch.setattr(producer, "_gather_facts", lambda *_: {"crypto_evidence": {}})
    monkeypatch.setattr(producer, "_brief_with_retries", lambda *_: pytest.fail("no market generation expected"))
    assert producer.main() == 0
    result = archive.read_interpretation(db, row["evidence_id"])["desk_interpretation"]
    assert result["state"] == "ready" and result["result"]["model"] == "fake-local"


def test_market_page_embeds_history_and_merges_only_matching_observed_surveys(db, monkeypatch):
    from types import SimpleNamespace
    from scripts.ops import desk_data
    point = {"period": "2026-07", "actual": 2.7, "previous": 2.6,
             "survey_consensus": None, "previous_initial": None, "previous_revised": None}
    history = {"available": True, "series": [{"kind": "CPI", "unit": "% YoY", "points": [point]}]}
    release = {"kind": "CPI", "reference_period": "2026-07", "unit": "% YoY", "survey_consensus": 2.8,
               "consensus_captured_at_utc": "2026-08-12T12:00:00Z", "released_at_utc": "2026-08-12T12:30:00Z",
               "consensus_source": "survey fixture", "event_id": "US:BLS:CPI:2026-07"}
    mismatched = [{**release, **change} for change in (
        {"unit": "% MoM", "survey_consensus": 9}, {"reference_period": "2026-06", "survey_consensus": 8},
        {"kind": "CORE_CPI_MOM", "survey_consensus": 7},
        {"consensus_captured_at_utc": "2026-08-12T13:00:00Z", "survey_consensus": 6})]
    assert desk_data.macro_history_with_releases(history, mismatched)["series"][0]["points"][0]["survey_consensus"] is None
    monkeypatch.setitem(sys.modules, "desk_data", desk_data)
    monkeypatch.setattr(desk_data, "markets_payload", lambda reader: {"news": [], "macro_releases": {"rows": [release, *mismatched]}})
    monkeypatch.setattr(desk_data, "bot_news", lambda reader: None)
    monkeypatch.setattr(desk, "_reader", lambda: SimpleNamespace(macro_history=lambda: history))
    monkeypatch.setattr(desk, "_cached", lambda key, fn: fn())
    code, payload = handler_get("/api/markets")
    merged = payload["macro_history"]["series"][0]["points"][0]
    assert code == 200 and merged["survey_consensus"] == 2.8
    assert merged["consensus_event_id"] == release["event_id"]
    assert merged["previous"] == 2.6 and merged["previous_initial"] is None and merged["previous_revised"] is None
    assert "같은 수집 vintage" in payload["macro_history"]["previous_basis"]
    assert point["survey_consensus"] is None
    legacy_unit = desk_data.macro_history_with_releases(history, [{**release, "unit": "%"}])["series"][0]["points"][0]
    assert legacy_unit["survey_consensus"] == 2.8 and legacy_unit["consensus_rate_basis"] == "% YoY"
    assert legacy_unit["consensus_source_unit"] == "%" and "surprise" not in legacy_unit
    core = {"series": [{"kind": "CORE_CPI_MOM", "unit": "% MoM", "points": [point]}]}
    core_release = {**release, "kind": "CORE_CPI_MOM", "unit": "%", "survey_consensus": 0.3}
    matched_core = desk_data.macro_history_with_releases(core, [core_release])["series"][0]["points"][0]
    assert matched_core["survey_consensus"] == 0.3 and matched_core["consensus_rate_basis"] == "% MoM"


def test_cohort_page_embeds_full_chart_history_without_automatic_model_capture(db, monkeypatch):
    from types import SimpleNamespace
    points = [{"asset": asset, "captured_at": f"2026-09-{day:02}T00:00:00Z",
               "net_notional": day, "cohort_digest": "members", "coverage_ratio": 0.8,
               "same_cohort_as_previous": day != 5}
              for day in range(1, 13) for asset in ("BTC", "ETH")]
    history = {"available": True, "capture_count": 12, "history": points,
               "note": "명목 변화에는 가격과 모집단 변화가 포함되며 유입량이 아닙니다."}
    cohort = {"captured_at": "2026-09-09T00:00:00Z", "cohort_digest": "members",
              "rows": [{"asset": "BTC", "net_notional": 9}]}
    monkeypatch.setattr(desk, "_reader", lambda: SimpleNamespace(
        hyperliquid_cohort=lambda: cohort, hyperliquid_history=lambda **_kwargs: history))
    monkeypatch.setattr(desk, "_cached", lambda key, fn: fn())
    monkeypatch.setattr(desk, "_lane_freshness", lambda lane: {})
    code, payload = handler_get("/api/hyperliquid/cohort")
    assert code == 200 and payload["history"] == points and payload["history_meta"]["capture_count"] == 12
    assert "history" not in payload["history_meta"] and "history" not in cohort
    assert all("evidence_id" not in row for row in payload["rows"])
    with sqlite3.connect(db) as con:
        assert con.execute("SELECT count(*) FROM desk_evidence").fetchone()[0] == 0


def test_failed_content_retries_on_existing_next_drain_but_ready_content_does_not(db):
    item = capture_content_page(db, "/api/markets", {"news": [{"title": "Retryable source"}]})["news"][0]
    def offline(*args, **kwargs):
        raise RuntimeError("fake local model unavailable")
    assert drain(db, offline)["errors"]
    assert archive.read_interpretation(db, item["evidence_id"])["desk_interpretation"]["state"] == "error"
    assert drain(db, content_llm)["processed"] == 1
    assert drain(db, content_llm)["processed"] == 0
    result = archive.read_interpretation(db, item["evidence_id"])["desk_interpretation"]
    assert result["state"] == "ready" and result["result"]["summary"]
    with sqlite3.connect(db) as con:
        assert con.execute("SELECT status FROM desk_interpretation_results WHERE evidence_id=? ORDER BY seq", (item["evidence_id"],)).fetchall() == [("error",), ("ready",)]


def test_schema_refs_repair_and_local_diagnostics_share_call_budget(db):
    item = capture_content_page(db, "/api/markets", {"news": [{"title": "Source document"}]})["news"][0]
    calls = []
    def repaired(prompt, **kwargs):
        calls.append(kwargs)
        answer = content_llm(prompt, **kwargs)
        refs = kwargs["schema"]["properties"]["findings"]["items"]["properties"]["refs"]["items"]["enum"]
        assert "/title" in refs and "/invented" not in refs
        assert kwargs["timeout"] == 90 and kwargs["num_predict"] == 1800
        if len(calls) == 1:
            answer["findings"][0]["refs"] = ["/invented"]
        else:
            assert "VALIDATION FEEDBACK" in prompt
        return answer
    assert drain(db, repaired, limit=2) == {"processed": 1, "errors": []}
    assert len(calls) == 2
    with sqlite3.connect(db) as con:
        row = con.execute("SELECT error,response_json FROM desk_interpretation_diagnostics").fetchone()
        assert "outside" in row[0] and "/invented" in row[1]
        with pytest.raises(sqlite3.IntegrityError):
            con.execute("DELETE FROM desk_interpretation_diagnostics")
    response = archive.read_interpretation(db, item["evidence_id"])
    assert "response_json" not in json.dumps(response)
    assert response["desk_interpretation"]["state"] == "ready"


def test_repair_cannot_exceed_total_call_budget(db):
    capture_content_page(db, "/api/markets", {"news": [{"title": "Source document"}]})
    calls = []
    def invalid(prompt, **kwargs):
        calls.append(prompt)
        result = content_llm(prompt, **kwargs)
        result["summary"] = "관측되지 않은 수치 999999입니다."
        return result
    assert drain(db, invalid, limit=1)["processed"] == 0
    assert len(calls) == 1


def test_failed_person_receives_slot_despite_new_snapshot_backlog(db):
    person = capture_content_page(db, "/api/markets", {"public_figures": {"rows": [
        {"post_id": "person-1", "title": "Public policy statement"}]}})["public_figures"]["rows"][0]
    archive.record_result(db, person["evidence_id"], model="fake", error=ValueError("previous failure"))
    for i in range(8):
        capture_content_page(db, "/api/markets", {"news": [{"seq": i, "title": "New statement"}]})
    assert drain(db, content_llm, limit=2)["processed"] == 2
    assert archive.read_interpretation(db, person["evidence_id"])["desk_interpretation"]["state"] == "ready"


def test_whale_latest_asset_replaces_legacy_heads_without_deleting_evidence(db):
    from scripts.ops.desk_data import briefing_content_snapshot
    legacy = []
    for i in range(4):
        raw = briefing_content_snapshot("whales", {"asset": "BTC", "wallet_count": i}, context={"cohort_digest": str(i)})
        legacy.append(archive.save_evidence(db, raw, scope="content:" + raw["source_id"], panel="briefing_content", source_ref="legacy"))
    # Existing cohort-specific heads are coalesced even before a new capture.
    assert drain(db, content_llm)["processed"] == 1
    assert archive.read_interpretation(db, legacy[-1])["desk_interpretation"]["state"] == "ready"
    assert drain(db, content_llm)["processed"] == 0
    for cohort in ["new-a", "new-b"]:
        raw = briefing_content_snapshot("whales", {"asset": "BTC"}, context={"cohort_digest": cohort})
        archive.capture_content(db, raw)
    assert drain(db, content_llm)["processed"] == 1
    with sqlite3.connect(db) as con:
        assert con.execute("SELECT count(*) FROM desk_evidence WHERE panel='briefing_content'").fetchone()[0] == 6
        assert con.execute("SELECT count(*) FROM desk_evidence_heads WHERE scope='content:whales:BTC'").fetchone()[0] == 1


def test_source_rotation_serves_whale_despite_people_backlog_and_moving_head(db):
    from scripts.ops.desk_data import briefing_content_snapshot
    for i in range(8):
        archive.capture_content(db, briefing_content_snapshot("people", {"post_id": str(i), "title": "Public statement"}))
    context = {"cohort_digest": "same", "captured_at": "2026-09-10T01:00:00Z", "coverage_ratio": 1,
               "history": [{"asset": "BTC", "captured_at": "2026-09-10T00:00:00Z", "net_notional": -12,
                            "same_cohort_as_previous": True, "coverage_ratio": 1}],
               "history_meta": {"available": True, "note": "모집단과 가격 변화 포함"}}
    archive.capture_content(db, briefing_content_snapshot("whales", {"asset": "BTC", "net_notional": -10}, context=context))
    seen = []
    def model(prompt, **kwargs):
        raw = json.loads(prompt.split("\nSAVED_SNAPSHOT:\n")[1]);seen.append(raw["kind"])
        assert "observable future" in prompt
        assert "중립·직접 연관 미확인" in prompt
        assert "do not force a bullish/bearish view" in prompt
        if len(seen) == 1:
            archive.capture_content(db, briefing_content_snapshot("whales", {"asset": "BTC", "net_notional": -8}, context=context))
        if raw["kind"] == "whales":
            assert raw["original"]["net_notional"] == -8
            assert raw["observation"]["recent_history"][0]["net_notional"] == -12
            assert "do not convert billion" in prompt
            assert "without calculating new differences" in prompt
            assert "name BOTH saved observation timestamps" in prompt
            assert "immediately previous observation" in prompt
            assert "not a continuous same-wallet trend or flow" in prompt
            assert "/observation" in kwargs["schema"]["properties"]["findings"]["items"]["properties"]["refs"]["items"]["enum"]
        return content_llm(prompt, **kwargs)
    assert drain(db, model, limit=2)["processed"] == 2
    assert seen == ["people", "whales"]


def test_grounded_calendar_translation_and_timestamp_formatting_are_not_new_numbers():
    from decimal import Decimal
    assert archive._numbers("2026년 7월 20일 및 7월 29일") <= archive._numbers("July 20 and July 29, 2026")
    assert archive._numbers("13:30:08 시점") <= archive._numbers("2026-09-10T13:30:08.092066+00:00")
    assert Decimal(7) not in archive._numbers("July discussion without a dated day")
    assert Decimal(2) not in archive._numbers("February 31")
    assert Decimal(13) not in archive._numbers("2026-99-10T13:30:08Z")
    assert not archive._numbers("0.3540") <= archive._numbers("0.35400647210009184")
    assert not archive._numbers("20억") <= archive._numbers("2 billion")


def test_removed_whale_asset_does_not_take_current_population_slot(db):
    from scripts.ops.desk_data import briefing_content_snapshot

    def whale(asset, observed):
        return archive.capture_content(db, briefing_content_snapshot(
            "whales", {"asset": asset, "net_notional": 10},
            context={"captured_at": observed, "cohort_digest": "same-wallet-population"}))

    removed = whale("REMOVED", "2026-09-10T01:00:00Z")
    current = whale("CURRENT", "2026-09-10T02:00:00Z")
    # A delayed historical capture must not become the current population.
    historical = whale("HISTORICAL", "2026-09-09T23:00:00Z")
    seen = []

    def model(prompt, **kwargs):
        seen.append(json.loads(prompt.split("\nSAVED_SNAPSHOT:\n")[1])["original"]["asset"])
        return content_llm(prompt, **kwargs)

    assert drain(db, model, limit=1) == {"processed": 1, "errors": []}
    assert seen == ["CURRENT"]
    assert archive.read_interpretation(db, current["evidence_id"])["desk_interpretation"]["state"] == "ready"
    for old in [removed, historical]:
        detail = archive.read_interpretation(db, old["evidence_id"])
        assert detail["available"] is True
        assert detail["raw_snapshot"]["original"]["asset"] in {"REMOVED", "HISTORICAL"}
    assert drain(db, model, limit=1)["processed"] == 0


def test_current_whale_priority_keeps_refreshed_large_asset_ahead_of_tiny_backlog(db):
    from scripts.ops.desk_data import briefing_content_snapshot

    def capture_asset(asset, notional, time):
        archive.capture_content(db, briefing_content_snapshot("whales",
            {"asset": asset, "long_notional": notional, "short_notional": 0},
            context={"captured_at": time, "cohort_digest": "same"}))

    seen = []
    def model(prompt, **kwargs):
        seen.append(json.loads(prompt.split("\nSAVED_SNAPSHOT:\n")[1])["original"]["asset"])
        return content_llm(prompt, **kwargs)

    for asset, size in [("SMALL", 1), ("LARGE", 100)]:
        capture_asset(asset, size, "2026-09-10T01:00:00Z")
    assert drain(db, model, limit=1)["processed"] == 1
    assert seen == ["LARGE"]
    for asset, size in [("SMALL", 2), ("LARGE", 110)]:
        capture_asset(asset, size, "2026-09-10T02:00:00Z")
    assert drain(db, model, limit=1)["processed"] == 1
    assert seen == ["LARGE", "LARGE"]


def test_batch_reserves_latest_documents_two_large_whales_and_aged_work_before_repair(db):
    from scripts.ops.desk_data import briefing_content_snapshot
    capture(db, {"count": 3}, scope="aged-page", panel="observe")
    for kind in ["people", "news"]:
        # Backfill insertion order must not outrank a newer publication.
        for identity, published in [("latest", "2026-09-10T02:00:00Z"),
                                    ("backfill", "2026-09-09T02:00:00Z")]:
            archive.capture_content(db, briefing_content_snapshot(kind,
                {"post_id": kind + identity, "source_id": kind + identity,
                 "title": identity, "published_at": published}))
    for asset, size in [("TINY", 1), ("SECOND", 50), ("LARGEST", 100)]:
        archive.capture_content(db, briefing_content_snapshot("whales",
            {"asset": asset, "long_notional": size, "short_notional": 0},
            context={"captured_at": "2026-09-10T02:00:00Z", "cohort_digest": "same"}))
    seen = []

    def model(prompt, **kwargs):
        raw = json.loads(prompt.split("\nSAVED_SNAPSHOT:\n")[1])
        if raw.get("kind"):
            seen.append((raw["kind"], raw["original"].get("asset") or raw["title"]))
            result = content_llm(prompt, **kwargs)
            if raw["kind"] == "people":
                result["findings"][0]["refs"] = ["/not-retained"]
            return result
        seen.append(("page", "aged-page"))
        return fake_llm(prompt, **kwargs)

    result = drain(db, model, limit=5)
    assert result["processed"] == 4 and len(result["errors"]) == 1
    assert seen == [("people", "latest"), ("whales", "LARGEST"),
                    ("news", "latest"), ("whales", "SECOND"), ("page", "aged-page")]
    # Spare source slots flow through to waiting work on the next batch.
    assert drain(db, content_llm, limit=5)["processed"] >= 2
