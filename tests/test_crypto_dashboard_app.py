"""Tests for ``dashboard/crypto_reader.py`` — the desk's read-only data layer.

The FastAPI web shell (``dashboard/app.py`` + ``templates/index.html``, :9102) was **deleted**
on 2026-08-17 (slice U-i); its tests went with it. What remains — and what these tests cover —
is the reader that the desk (:9103) and the local LLM scripts import in-process: honest offline
fallback (no export → never raises), corrupt / wrong-schema files (→ offline), V3 durable store
projections, and the process probe. Uses tmp_path only — never reads or writes the real data file.
"""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

import pytest

from dashboard.crypto_reader import CRYPTO_DASHBOARD_SCHEMA, CryptoReader


@pytest.fixture(autouse=True)
def _isolate_v3_env(monkeypatch, tmp_path):
    """Point V3 store env at nonexistent tmp paths so no test reads the live repo DB.

    The offline path now builds focus cards from the V3 runtime store (``_v3_observe_panel``);
    without this, an unrelated offline ``state()`` test would read the real
    ``data/auto_trade_runtime/*.sqlite3``, breaking this module's invariant ("uses tmp_path only
    — never reads the real data file"). Tests exercising the V3 read override these via setenv
    (the autouse fixture runs first, so a per-test setenv wins).
    """
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(tmp_path / "_iso_runtime.sqlite3"))
    monkeypatch.setenv("CRYPTO_V3_OBSERVATIONS_DB", str(tmp_path / "_iso_obs.sqlite3"))
    monkeypatch.setenv(
        "CRYPTO_V3_OBS_SNAPSHOTS_DB", str(tmp_path / "_iso_obs_snapshots.sqlite3")
    )
    monkeypatch.setenv("CRYPTO_V3_MACRO_DB", str(tmp_path / "_iso_macro.sqlite3"))
    monkeypatch.setenv("CRYPTO_V3_OLLAMA_REVIEWS_DB", str(tmp_path / "_iso_ollama.sqlite3"))
    monkeypatch.setenv("CRYPTO_V3_OLLAMA_SHADOW_DB", str(tmp_path / "_iso_shadow.sqlite3"))
    monkeypatch.setenv("CRYPTO_V3_OLLAMA_DESK_DB", str(tmp_path / "_iso_desk.sqlite3"))
    monkeypatch.setenv("CRYPTO_V3_SOCIAL_DB", str(tmp_path / "_iso_social.sqlite3"))


def _valid_state() -> dict:
    return {
        "schema_version": CRYPTO_DASHBOARD_SCHEMA,
        "generated_at_utc": "2026-05-31T10:00:00+00:00",
        "status": {
            "today_usdt": 1.25, "total_usdt": -2.9, "starting_balance": 5000.0,
            "current_balance": 4985.5, "balance_source": "testnet_api",
            "total_trade_count": 50, "win_trade_count": 11, "win_rate": 22.0,
            "daily": [{"date": "2026-05-31", "pnl": 1.25, "cumulative": -2.9, "count": 3}],
            "entry_algorithms": [], "entry_algorithm_meta": {},
            "recent_trades": [
                {"ts": "2026-05-31T09:30:00+00:00", "symbol": "BTCUSDT", "direction": "LONG",
                 "entry_price": 68000.0, "exit_price": 68500.0, "qty": 0.01,
                 "pnl": 5.0, "net_pnl": 4.6, "signal_engine": "Day15m", "close_type": "tp1"},
            ],
            "open_positions": [],
        },
        "system": {
            "loop_running": True, "pid": 123, "kill_switch_active": False,
            "trading_mode": "aggressive", "active_preset": "TRIPLE_CROWN",
            "updated_at_utc": "2026-05-31T10:00:00+00:00",
        },
        "diagnostics": {"block_counts": {"fee_edge_blocked": 1013}, "rs_leaders": []},
        "alerts": [
            {"severity": "warning", "code": "entries_gated", "message": "..."},
            {"severity": "warning", "code": "low_winrate", "message": "..."},
        ],
        "analysis": {
            "gates": {"total_blocks": 1823},
            "ai": {"by_action": [{"action": "TIGHTEN_SL", "count": 4}], "total": 5},
            "shadow": {"closed": 7},
            "policy_lab": {"candidates": [{"symbol": "BNBUSDT"}]},
        },
    }


# ─── reader unit (no fastapi needed) ────────────────────────────────────────

def test_reader_offline_when_missing(tmp_path):
    r = CryptoReader(tmp_path / "nope.json")
    st = r.state()
    assert st["schema_version"] == CRYPTO_DASHBOARD_SCHEMA
    assert st["system"]["loop_running"] is False
    assert any(a["code"] == "crypto_offline" for a in st["alerts"])
    # offline shape carries the v2 sub-objects so the UI renders gracefully
    assert st["status"]["recent_trades"] == []
    assert st["analysis"]["gates"]["total_blocks"] == 0


def test_reader_corrupt_falls_back(tmp_path):
    p = tmp_path / "crypto_dashboard.json"
    p.write_text("{ not json", encoding="utf-8")
    st = CryptoReader(p).state()
    assert st["system"]["loop_running"] is False
    assert any(a["code"] == "crypto_offline" for a in st["alerts"])


def test_reader_wrong_schema_falls_back(tmp_path):
    p = tmp_path / "crypto_dashboard.json"
    p.write_text(json.dumps({"schema_version": "crypto_dashboard.v999"}), encoding="utf-8")
    st = CryptoReader(p).state()
    assert st["system"]["loop_running"] is False
    assert any(a["code"] == "crypto_offline" for a in st["alerts"])


def test_reader_valid(tmp_path):
    p = tmp_path / "crypto_dashboard.json"
    p.write_text(json.dumps(_valid_state()), encoding="utf-8")
    r = CryptoReader(p)
    st = r.state()
    assert st["status"]["total_trade_count"] == 50
    assert st["status"]["recent_trades"][0]["symbol"] == "BTCUSDT"
    assert st["diagnostics"]["block_counts"]["fee_edge_blocked"] == 1013
    assert r.alerts()[0]["code"] == "entries_gated"
    assert r.analysis()["gates"]["total_blocks"] == 1823


def test_analysis_offline_when_missing(tmp_path):
    a = CryptoReader(tmp_path / "nope.json").analysis()
    assert a["ai"]["total"] == 0
    assert a["shadow"]["recent"] == []
    assert a["policy_lab"]["candidates"] == []
    # Ollama 복기 store 부재 → 빈 shape (패널 "Ollama 분석 대기"), 절대 raise 안 함
    assert a["reviews"] == {"reviews": [], "signal_aggregate": []}


def _make_ollama_store(path: Path, rows: list[tuple]) -> None:
    """rows = (symbol, side, engine, net_r, signal_quality_score, exit_timing_score, note)."""
    con = sqlite3.connect(str(path))
    con.execute(
        "CREATE TABLE ollama_reviews (position_id TEXT PRIMARY KEY, symbol TEXT, side TEXT, "
        "engine TEXT, regime TEXT, net_r REAL, verdict TEXT, regret_kind TEXT, "
        "signal_quality_score REAL, exit_timing_score REAL, note TEXT, model TEXT, "
        "closed_at TEXT, reviewed_at TEXT)"
    )
    for i, (sym, side, eng, r, sq, et, note) in enumerate(rows):
        con.execute(
            "INSERT INTO ollama_reviews VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (f"p{i}", sym, side, eng, "trend", r, "ok", None, sq, et, note,
             "qwen2.5:14b", None, f"2026-07-23T0{i}:00:00+00:00"),
        )
    con.commit()
    con.close()


def test_ollama_reviews_reach_both_consumers(tmp_path, monkeypatch):
    """SSOT 계약: reviews 는 state().analysis(자연 갱신 /api/crypto 소비) 와 analysis()
    (/api/crypto/analysis) **둘 다** 실려야 한다 — 소비자 하나만 배선하는 함정 방지
    ([[feedback_wiring_to_consumer_and_live_over_review]] §1·§2)."""
    store = tmp_path / "ollama_reviews.sqlite3"
    _make_ollama_store(store, [
        ("BTCUSDT", "long", "A5_htf_day_pullback", 0.58, 80.0, 30.0, "추세 살아있는데 조기청산"),
        ("ETHUSDT", "long", "A5_htf_day_pullback", 0.47, 70.0, 20.0, "추세 약화되는데 청산"),
        ("SOLUSDT", "short", "A6_breakdown_short_swing", -0.95, 40.0, 25.0, "역추세 진입 약함"),
    ])
    monkeypatch.setenv("CRYPTO_V3_OLLAMA_REVIEWS_DB", str(store))
    reader = CryptoReader(tmp_path / "nope.json")  # offline snapshot — reviews still inject

    for label, rv in (("analysis()", reader.analysis()["reviews"]),
                      ("state().analysis", reader.state()["analysis"]["reviews"])):
        assert len(rv["reviews"]) == 3, f"{label} lost individual reviews"
        # aggregate: A5 두 건 병합 → n=2, 합산 PnL, 평균 점수
        a5 = next(a for a in rv["signal_aggregate"] if a["signal"] == "A5_htf_day_pullback")
        assert a5["n"] == 2 and round(a5["total_pnl"], 2) == 1.05, f"{label} agg wrong"
        assert a5["avg_signal_quality"] == 75.0 and a5["avg_exit_timing"] == 25.0, f"{label} avg wrong"
        # 봇 값(net_r) 인용 · direction 대문자 정규화
        one = next(x for x in rv["reviews"] if x["symbol"] == "SOLUSDT")
        assert one["direction"] == "SHORT" and one["pnl"] == -0.95
        assert one["review"]["lesson"] == "역추세 진입 약함"


def _make_shadow_store(path: Path, rows: list[tuple]) -> None:
    """rows = (decision_id, symbol, side, situation, bot_action, llm_action, confidence,
    agrees, clamp_source, rationale)."""
    con = sqlite3.connect(str(path))
    con.execute(
        "CREATE TABLE manage_shadow (decision_id TEXT PRIMARY KEY, position_id TEXT, symbol TEXT, "
        "side TEXT, engine TEXT, regime TEXT, situation TEXT, bot_action TEXT, llm_action TEXT, "
        "confidence REAL, agrees INTEGER, clamp_source TEXT, favorable_r REAL, rationale TEXT, "
        "model TEXT, observed_at TEXT, reviewed_at TEXT)"
    )
    for i, (did, sym, side, sit, ba, la, conf, agr, clamp, note) in enumerate(rows):
        con.execute(
            "INSERT INTO manage_shadow VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (did, f"pos:{sym}:{side}", sym, side, "A5", "trend", sit, ba, la, conf, agr, clamp,
             0.4, note, "qwen2.5:14b", None, f"2026-07-23T0{i}:00:00+00:00"),
        )
    con.commit()
    con.close()


def test_manage_shadow_reaches_both_consumers(tmp_path, monkeypatch):
    """SSOT 계약: ai(관리 섀도우) 는 state().analysis(자연 갱신) 와 analysis() 둘 다 실려야 한다
    — reviews 와 동형의 소비자-이원화 방지. renderAi shape(total/by_action/dry_run/success/
    fallback/by_tier/recent) 정합도 검증."""
    store = tmp_path / "ollama_manage_shadow.sqlite3"
    _make_shadow_store(store, [
        # decision, symbol, side, situation, bot_action, llm_action, confidence, agrees, clamp, note
        ("d1", "BTCUSDT", "long", "trend_alive", "hold", "hold", 0.8, 1, "LLM_CLAMPED", "추세 홀드"),
        ("d2", "SOLUSDT", "short", "signal_decay", "partial_exit", "full_exit", 0.6, 0,
         "LLM_CLAMPED", "신호 죽어 전량 청산"),
        ("d3", "DOGEUSDT", "short", "no_material_change", "hold", "add_partial", 0.5, 0,
         "DETERMINISTIC_FALLBACK", "불타기 제안"),  # 위험 완화 → clamp 차단
    ])
    monkeypatch.setenv("CRYPTO_V3_OLLAMA_SHADOW_DB", str(store))
    reader = CryptoReader(tmp_path / "nope.json")

    for label, ai in (("analysis()", reader.analysis()["ai"]),
                      ("state().analysis", reader.state()["analysis"]["ai"])):
        assert ai["total"] == 3, f"{label} total wrong"
        assert ai["dry_run"] == {"true": 3, "false": 0}, f"{label} 섀도우는 전부 관측"
        assert ai["success"]["true"] == 1, f"{label} 봇동의 1건"
        assert ai["fallback"]["true"] == 1, f"{label} clamp 차단 1건"
        # by_action: 3개 서로 다른 액션 → 각 count=1
        acts = {a["action"]: a for a in ai["by_action"]}
        assert acts["add_partial"]["fallback_rate"] == 100.0, f"{label} add_partial 전부 차단"
        assert acts["hold"]["success_rate"] == 100.0, f"{label} hold 봇동의"
        # recent: 최신순, 봇 액션이 reason 에 인용, 섀도우 dry_run
        assert ai["recent"][0]["dry_run"] is True
        assert "봇:" in ai["recent"][0]["reason"]


def test_manage_shadow_offline_empty_when_missing(tmp_path):
    """store 부재 → 빈 shape(total=0 → 패널 '로그 없음'), 절대 raise 안 함."""
    ai = CryptoReader(tmp_path / "nope.json").analysis()["ai"]
    assert ai["total"] == 0 and ai["by_action"] == [] and ai["recent"] == []


def test_macro_calendar_kst_shape():
    """봇 매크로 캘린더 → KST 달력 데이터. crypto_reader 의 sys.path 삽입 덕에 auto_trade
    import 가 되어 events 가 채워짐(프로덕션 PYTHONPATH 부재서 [] 로 조용히 비던 버그 회귀 잠금).
    FOMC(UTC 18:00) → KST 03:00 익일 변환이 핵심 불변식."""
    from datetime import datetime, timezone

    from dashboard.crypto_reader import _build_macro_calendar

    now = datetime(2026, 7, 23, 5, 0, tzinfo=timezone.utc)  # = KST 2026-07-23 14:00
    cal = _build_macro_calendar(now)
    assert cal["today_kst"] == "2026-07-23"
    assert cal["months"] == ["2026-07", "2026-08"]  # 이번 달 + 다음 달(KST)
    assert cal["runway_days"] and cal["runway_days"] > 0
    assert cal["events"], "이벤트 비어있음 — auto_trade import 실패(sys.path 회귀)"
    for e in cal["events"]:
        assert len(e["iso"]) == 10 and e["iso"][4] == "-"  # YYYY-MM-DD
        assert ":" in e["time"] and e["kind"] in ("FOMC", "CPI", "NFP")
        assert isinstance(e["d_days"], int) and e["d_days"] >= 0
    # FOMC = 14:00 ET → KST 익일 새벽(하루 넘어감). ET DST 반영: 여름(EDT)=03:00, 겨울(EST)=04:00.
    # 이 변환이 틀리면 달력 셀이 하루 어긋난다(UTC 날짜로 찍는 버그).
    fomcs = [e for e in cal["events"] if e["kind"] == "FOMC"]
    assert fomcs and all(e["time"] in ("03:00", "04:00") for e in fomcs)


def test_macro_calendar_reaches_market_brief(tmp_path):
    """calendar 는 market_brief 소비자까지 실려야 한다(store 부재 offline 경로에서도 순수계산 채움)."""
    from dashboard.crypto_reader import _build_market_brief

    mb = _build_market_brief(tmp_path)  # 미장 스토어 부재 → 조기 return 경로
    assert "calendar" in mb and isinstance(mb["calendar"].get("events"), list)
    assert mb["calendar"]["events"], "조기 return 경로에서 calendar 가 비었다"


def _make_desk_store(path: Path, thesis: str) -> None:
    con = sqlite3.connect(str(path))
    con.execute(
        "CREATE TABLE desk_brief (id INTEGER PRIMARY KEY CHECK (id=1), market_thesis TEXT, "
        "us_impact_on_crypto TEXT, event_watch TEXT, caveats TEXT, model TEXT, generated_at TEXT)"
    )
    con.execute("INSERT INTO desk_brief VALUES (1,?,?,?,?,?,?)",
                (thesis, "크립토 함의", "FOMC 주시", "관측 해석 · 매매 미사용",
                 "qwen2.5:14b", "2026-07-23T00:00:00+00:00"))
    con.commit()
    con.close()


def test_desk_brief_reads_store_else_honest_blank(tmp_path, monkeypatch):
    """AI 데스크 해석: store 있으면 채우고(관측 해석), 없으면 정직한 미생성 표기(raise 안 함)."""
    from dashboard.crypto_reader import _build_desk_brief

    # store 부재 → 미생성 폴백(blank_reason 있고 market_thesis None)
    d0 = _build_desk_brief()
    assert d0["market_thesis"] is None and d0["blank_reason"] and "매매 미사용" in d0["blank_reason"]

    # store 존재 → 채워짐(blank_reason None)
    store = tmp_path / "ollama_desk_brief.sqlite3"
    _make_desk_store(store, "위험 선호 국면")
    monkeypatch.setenv("CRYPTO_V3_OLLAMA_DESK_DB", str(store))
    d1 = _build_desk_brief()
    assert d1["market_thesis"] == "위험 선호 국면" and d1["blank_reason"] is None
    assert d1["news_notes"] == [] and d1["model"] == "qwen2.5:14b"


def test_desk_brief_top_level_in_state(tmp_path, monkeypatch):
    """desk_brief 는 state() top-level 소비자(paintDeskBrief)까지 실려야 한다."""
    store = tmp_path / "ollama_desk_brief.sqlite3"
    _make_desk_store(store, "리스크오프")
    monkeypatch.setenv("CRYPTO_V3_OLLAMA_DESK_DB", str(store))
    st = CryptoReader(tmp_path / "nope.json").state()
    assert st["desk_brief"]["market_thesis"] == "리스크오프"


def test_desk_brief_v2_preserves_lineage_freshness_and_last_failure(tmp_path, monkeypatch):
    from datetime import datetime, timezone

    from dashboard.crypto_reader import _build_desk_brief
    from scripts.llm.ollama_desk_brief import _ensure_store

    store = tmp_path / "ollama_desk_brief.sqlite3"
    now = datetime.now(timezone.utc).isoformat()
    document = {
        "schema": "crypto_desk_brief.v2",
        "market_thesis": "크립토 반등, 전환 미확인",
        "crypto_state": "BTC 우위",
        "structure_read": "지지 98,000 · 저항 105,000",
        "tactical_plan": "리테스트 대기",
        "catalyst_watch": "CPI 주시",
        "risk_watch": "저항 추격 포모 경계",
        "us_impact_on_crypto": "미장 약세 부담",
        "caveats": "관측 전용",
        "evidence_ids": ["btc.live", "btc.structure"],
    }
    con = _ensure_store(store)
    con.execute(
        "INSERT INTO desk_brief "
        "(id,market_thesis,us_impact_on_crypto,event_watch,caveats,model,generated_at,brief_json,input_digest,input_as_of,schema_version) "
        "VALUES (1,?,?,?,?,?,?,?,?,?,?)",
        (document["market_thesis"], document["us_impact_on_crypto"], document["catalyst_watch"],
         document["caveats"], "qwen2.5:14b", now, json.dumps(document, ensure_ascii=False),
         "a" * 64, now, document["schema"]),
    )
    con.execute(
        "INSERT INTO desk_brief_attempts "
        "(attempted_at,input_digest,input_as_of,model,status,error_code,error_detail) "
        "VALUES (?,?,?,?, 'ERROR', ?, ?)",
        (now, "b" * 64, now, "qwen2.5:14b", "ValueError", "unknown evidence_id"),
    )
    con.commit()
    con.close()
    monkeypatch.setenv("CRYPTO_V3_OLLAMA_DESK_DB", str(store))

    brief = _build_desk_brief()

    assert brief["schema"] == "crypto_desk_brief.v2"
    assert brief["structure_read"] == "지지 98,000 · 저항 105,000"
    assert brief["tactical_plan"] == "리테스트 대기"
    assert brief["input_digest"] == "a" * 64
    assert brief["evidence_ids"] == ["btc.live", "btc.structure"]
    assert brief["stale"] is False
    assert brief["last_error"]["code"] == "ValueError"


def _make_social_store(path: Path, fng: int, fng_prev: int, trending: list[tuple]) -> None:
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE social_sentiment (id INTEGER PRIMARY KEY CHECK (id=1), fng_value INTEGER, "
                "fng_class TEXT, fng_prev INTEGER, source TEXT, fetched_at TEXT)")
    con.execute("CREATE TABLE social_trending (rank INTEGER PRIMARY KEY, symbol TEXT, name TEXT, "
                "market_cap_rank INTEGER, fetched_at TEXT)")
    con.execute("INSERT INTO social_sentiment VALUES (1,?,?,?,?,?)",
                (fng, "Fear", fng_prev, "alternative.me", "2026-07-23T00:00:00+00:00"))
    for rank, sym, name, mcr in trending:
        con.execute("INSERT INTO social_trending VALUES (?,?,?,?,?)",
                    (rank, sym, name, mcr, "2026-07-23T00:00:00+00:00"))
    con.commit()
    con.close()


def test_social_feed_reads_store_and_computes_change(tmp_path, monkeypatch):
    """소셜 피드: store 있으면 sentiment(fng_change 산출)+trending 채우고, 없으면 None(패널 미배선 폴백).
    market_brief 소비자까지 도달 검증(매매 미사용 관측 피드)."""
    from dashboard.crypto_reader import _build_market_brief, _read_social_feed

    assert _read_social_feed() is None  # store 부재(격리 env) → None

    store = tmp_path / "social_observations.sqlite3"
    _make_social_store(store, 33, 25, [(1, "ADA", "Cardano", 18), (2, "ONDO", "Ondo", 41)])
    monkeypatch.setenv("CRYPTO_V3_SOCIAL_DB", str(store))
    soc = _read_social_feed()
    assert soc["sentiment"]["fng_value"] == 33 and soc["sentiment"]["fng_change"] == 8  # 33-25
    assert soc["sentiment"]["fng_class"] == "Fear"
    assert [t["symbol"] for t in soc["trending"]] == ["ADA", "ONDO"]
    # market_brief 소비자까지 실림
    mb = _build_market_brief(tmp_path)
    assert mb["social"]["sentiment"]["fng_value"] == 33


# ─── V3 manage-decision journal direct read (learning.sqlite3, read-only) ────
# The V3 runtime writes durable manage decisions to ``manage_decisions``; the dashboard opens the
# DB read-only and quotes it. These tests build a schema-accurate journal (no auto_trade import —
# mirrors the reader's stdlib-only decoupling) and assert honest fallbacks + verbatim projection.

def _v3_record(decision_id, position_id, observed_at, situation, action, **kw):
    """One ManageDecisionRecord-shaped payload (matches auto_trade.position.journal schema)."""
    return {
        "decision_id": decision_id, "position_id": position_id,
        "frame_id": "f-" + decision_id, "observed_at": observed_at, "position_version": 1,
        "situation": situation, "action": action, "route": kw.get("route", "NONE"),
        "reason": kw.get("reason", "elected"),
        "suppressed_situations": kw.get("suppressed", []),
        "favorable_r": kw.get("favorable_r"), "max_favorable_r": kw.get("max_favorable_r"),
        "directive_action": kw.get("directive_action"), "directive_quantity": None,
        "directive_close_position": kw.get("directive_close_position"),
        "directive_stop_price": kw.get("directive_stop_price"),
        "directive_residual_quantity": None, "directive_full_close": kw.get("directive_full_close"),
        "add_planned_leg_id": kw.get("add_planned_leg_id"),
        "add_band_low": kw.get("add_band_low"), "add_band_high": kw.get("add_band_high"),
    }


def _make_v3_journal(path, records):
    """Create a learning.sqlite3-shaped DB with the real manage_decisions columns + given rows."""
    conn = sqlite3.connect(str(path))
    conn.execute(
        "CREATE TABLE manage_decisions (decision_id TEXT PRIMARY KEY, position_id TEXT NOT NULL, "
        "observed_at TEXT NOT NULL, payload_digest TEXT NOT NULL, record_json TEXT NOT NULL, seq INTEGER)"
    )
    for i, rec in enumerate(records, start=1):
        conn.execute(
            "INSERT INTO manage_decisions (decision_id, position_id, observed_at, payload_digest, "
            "record_json, seq) VALUES (?, ?, ?, ?, ?, ?)",
            (rec["decision_id"], rec["position_id"], rec["observed_at"],
             "digest%d" % i, json.dumps(rec), i),
        )
    conn.commit()
    conn.close()


def test_v3_decisions_missing_db(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_V3_LEARNING_DB", str(tmp_path / "learning.sqlite3"))
    d = CryptoReader(tmp_path / "x.json").v3_decisions()
    assert d["available"] is False and d["count"] == 0 and d["decisions"] == []
    assert "runtime 대기" in d["reason"]


def test_v3_decisions_empty_db(tmp_path, monkeypatch):
    db = tmp_path / "learning.sqlite3"
    _make_v3_journal(db, [])
    monkeypatch.setenv("CRYPTO_V3_LEARNING_DB", str(db))
    d = CryptoReader(tmp_path / "x.json").v3_decisions()
    assert d["available"] is True and d["count"] == 0 and d["decisions"] == []
    assert "기록 없음" in d["reason"]


def test_v3_decisions_with_rows_newest_first_verbatim(tmp_path, monkeypatch):
    db = tmp_path / "learning.sqlite3"
    _make_v3_journal(db, [
        _v3_record("d1", "pos-BTC", "2026-07-20T01:00:00+00:00", "TP1_REACHED", "REDUCE",
                   route="RISK_REDUCING", reason="tp1 partial", favorable_r=1.2, max_favorable_r=1.5,
                   suppressed=["REGIME_TRANSITION"], directive_action="Reduce", directive_stop_price=95.0),
        _v3_record("d2", "pos-BTC", "2026-07-20T02:00:00+00:00", "TREND_ALIVE", "HOLD",
                   reason="hold", favorable_r=1.8, max_favorable_r=2.0),
    ])
    monkeypatch.setenv("CRYPTO_V3_LEARNING_DB", str(db))
    d = CryptoReader(tmp_path / "x.json").v3_decisions()
    assert d["available"] is True and d["count"] == 2 and d["reason"] is None
    # durable seq desc → newest (d2) first
    assert d["decisions"][0]["situation"] == "TREND_ALIVE" and d["decisions"][0]["action"] == "HOLD"
    first = d["decisions"][1]
    assert first["situation"] == "TP1_REACHED" and first["action"] == "REDUCE"
    assert first["route"] == "RISK_REDUCING" and first["reason"] == "tp1 partial"
    assert first["suppressed"] == ["REGIME_TRANSITION"]
    assert first["favorable_r"] == 1.2 and first["max_favorable_r"] == 1.5
    assert first["directive_action"] == "Reduce" and first["directive_stop_price"] == 95.0


def test_v3_decisions_corrupt_db_fail_soft(tmp_path, monkeypatch):
    db = tmp_path / "learning.sqlite3"
    db.write_text("not a sqlite file at all", encoding="utf-8")
    monkeypatch.setenv("CRYPTO_V3_LEARNING_DB", str(db))
    d = CryptoReader(tmp_path / "x.json").v3_decisions()  # must not raise
    assert d["available"] is False and d["decisions"] == [] and d["count"] == 0


def test_v3_decisions_missing_table_fail_soft(tmp_path, monkeypatch):
    db = tmp_path / "learning.sqlite3"
    conn = sqlite3.connect(str(db)); conn.execute("CREATE TABLE other(x)"); conn.commit(); conn.close()
    monkeypatch.setenv("CRYPTO_V3_LEARNING_DB", str(db))
    d = CryptoReader(tmp_path / "x.json").v3_decisions()  # must not raise
    assert d["available"] is False and d["decisions"] == []


def test_v3_decisions_limit_and_read_only_no_write(tmp_path, monkeypatch):
    db = tmp_path / "learning.sqlite3"
    _make_v3_journal(db, [
        _v3_record("d%d" % i, "pos", "2026-07-20T0%d:00:00+00:00" % (i % 10), "S", "HOLD")
        for i in range(5)
    ])
    monkeypatch.setenv("CRYPTO_V3_LEARNING_DB", str(db))
    before = db.read_bytes()
    d = CryptoReader(tmp_path / "x.json").v3_decisions(limit=2)
    assert d["count"] == 2  # limit honored
    # read-only proof: mode=ro left the DB file byte-identical and created no -wal/-shm sidecar
    assert db.read_bytes() == before
    assert not (tmp_path / "learning.sqlite3-wal").exists()


# ─── V3 shadow-account direct read (runtime.sqlite3 effect store, read-only) ──
# The V2 bot was retired at the 2026-07-20 cutover; the core trading panels now quote the V3
# runtime's durable effect store directly. These tests build an effect-store-shaped DB (real
# tables/columns from auto_trade.storage.effect_store — no auto_trade import, mirroring the reader)
# and assert honest fallbacks, protective-stop join, exit/daily/summary arithmetic, read-only.

def _make_v3_runtime(
    path, *, state=None, positions=(), fills=(), order_facts=(), outbox=(), projections=(),
    scenarios=(), scenario_legs=(), binding_telemetry=(),
):
    """Create a runtime.sqlite3-shaped DB with the effect-store columns the reader SELECTs."""
    conn = sqlite3.connect(str(path))
    conn.executescript(
        """
        CREATE TABLE shadow_account_state (
            singleton_id INTEGER PRIMARY KEY, seed_equity REAL, cash_balance REAL,
            realized_pnl REAL, fees_paid REAL, utc_day TEXT);
        CREATE TABLE shadow_account_positions (
            position_id TEXT PRIMARY KEY, symbol TEXT, side TEXT, quantity REAL,
            average_entry_price REAL, position_version INTEGER, peak_favorable_price REAL,
            tp1_consumed_at TEXT);
        CREATE TABLE shadow_account_fills (
            event_id TEXT PRIMARY KEY, position_id TEXT, action TEXT, side TEXT, quantity REAL,
            price REAL, realized_pnl REAL, net_pnl REAL, net_r REAL, fee_quote REAL,
            observed_at TEXT, initial_risk_cash REAL);
        CREATE TABLE execution_order_facts (
            client_order_id TEXT PRIMARY KEY, scenario_id TEXT, leg_id TEXT, symbol TEXT,
            position_side TEXT, leverage INTEGER, style TEXT, strategy_id TEXT, order_kind TEXT,
            stop_price REAL, take_profit_price REAL, working_type TEXT);
        CREATE TABLE effect_outbox (client_order_id TEXT PRIMARY KEY, action TEXT);
        CREATE TABLE execution_projections (client_order_id TEXT PRIMARY KEY, status TEXT);
        CREATE TABLE scenarios (
            scenario_id TEXT PRIMARY KEY, candidate_json TEXT, created_at TEXT,
            expires_at TEXT, status TEXT);
        CREATE TABLE scenario_legs (
            scenario_id TEXT, leg_id TEXT, runtime_json TEXT, revision INTEGER);
        CREATE TABLE binding_telemetry (
            id INTEGER PRIMARY KEY, cell_key TEXT, decision TEXT, reasons TEXT,
            arming_state TEXT, observed_at TEXT);
        """
    )
    for i, bt in enumerate(binding_telemetry):
        conn.execute(
            "INSERT INTO binding_telemetry (id, cell_key, decision, reasons, arming_state, "
            "observed_at) VALUES (?,?,?,?,?,?)",
            (bt.get("id", i + 1), bt["cell_key"], bt["decision"], bt.get("reasons"),
             bt.get("arming_state"), bt.get("observed_at")),
        )
    for s in scenarios:
        conn.execute(
            "INSERT INTO scenarios (scenario_id, candidate_json, created_at, expires_at, status) "
            "VALUES (?,?,?,?,?)",
            (s["scenario_id"], s["candidate_json"], s.get("created_at"),
             s.get("expires_at"), s.get("status", "active")),
        )
    for lg in scenario_legs:
        conn.execute(
            "INSERT INTO scenario_legs (scenario_id, leg_id, runtime_json, revision) "
            "VALUES (?,?,?,?)",
            (lg["scenario_id"], lg["leg_id"], lg.get("runtime_json", "{}"), lg.get("revision", 0)),
        )
    if state is not None:
        conn.execute(
            "INSERT INTO shadow_account_state (singleton_id, seed_equity, cash_balance, "
            "realized_pnl, fees_paid, utc_day) VALUES (1,?,?,?,?,?)",
            (state["seed_equity"], state["cash_balance"], state["realized_pnl"],
             state["fees_paid"], state.get("utc_day")),
        )
    for i, p in enumerate(positions):
        conn.execute(
            "INSERT INTO shadow_account_positions (position_id, symbol, side, quantity, "
            "average_entry_price, position_version, peak_favorable_price) VALUES (?,?,?,?,?,?,?)",
            (p["position_id"], p["symbol"], p["side"], p["quantity"], p["average_entry_price"],
             p.get("position_version", 0), p.get("peak_favorable_price")),
        )
    for i, f in enumerate(fills):
        conn.execute(
            "INSERT INTO shadow_account_fills (event_id, position_id, action, side, quantity, "
            "price, realized_pnl, net_pnl, net_r, fee_quote, observed_at, initial_risk_cash) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            ("ev%d" % i, f["position_id"], f["action"], f["side"], f["quantity"], f["price"],
             f.get("realized_pnl", 0.0), f.get("net_pnl"), f.get("net_r"),
             f.get("fee_quote", 0.0), f["observed_at"], f.get("initial_risk_cash")),
        )
    for of in order_facts:
        conn.execute(
            "INSERT INTO execution_order_facts (client_order_id, scenario_id, leg_id, symbol, "
            "position_side, leverage, style, strategy_id, order_kind, stop_price, "
            "take_profit_price, working_type) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (of["client_order_id"], of["scenario_id"], of["leg_id"], of["symbol"],
             of["position_side"], of.get("leverage", 1), of.get("style"), of.get("strategy_id"),
             of.get("order_kind", "market"), of.get("stop_price"), of.get("take_profit_price"),
             of.get("working_type", "CONTRACT_PRICE")),
        )
    for co, action in outbox:
        conn.execute("INSERT INTO effect_outbox (client_order_id, action) VALUES (?,?)", (co, action))
    for co, status in projections:
        conn.execute(
            "INSERT INTO execution_projections (client_order_id, status) VALUES (?,?)", (co, status)
        )
    conn.commit()
    conn.close()


def test_v3_account_missing_db(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(tmp_path / "runtime.sqlite3"))
    a = CryptoReader(tmp_path / "x.json").v3_account()
    assert a["available"] is False and a["open_positions"] == [] and a["exits"] == []
    assert "runtime 대기" in a["reason"]
    assert a["curve_meta"]["cutover_date"] == "2026-07-20"


def test_v3_account_empty_store(tmp_path, monkeypatch):
    db = tmp_path / "runtime.sqlite3"
    _make_v3_runtime(db, state={"seed_equity": 10000.0, "cash_balance": 10000.0,
                                "realized_pnl": 0.0, "fees_paid": 0.0, "utc_day": "2026-07-20"})
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    a = CryptoReader(tmp_path / "x.json").v3_account()
    assert a["available"] is True
    assert a["open_positions"] == [] and a["exits"] == [] and a["daily"] == []
    assert a["summary"]["total_closed"] == 0 and a["summary"]["win_rate"] is None
    assert a["account"]["seed"] == 10000.0 and a["account"]["balance"] == 10000.0
    assert "기록 없음" in a["reason"]


def test_v3_account_open_position_with_protective_stop(tmp_path, monkeypatch):
    db = tmp_path / "runtime.sqlite3"
    pid = "sc1:leg1:BTCUSDT:long"
    _make_v3_runtime(
        db,
        state={"seed_equity": 10000.0, "cash_balance": 9800.0, "realized_pnl": 0.0,
               "fees_paid": 5.0, "utc_day": "2026-07-20"},
        positions=[{"position_id": pid, "symbol": "BTCUSDT", "side": "long", "quantity": 0.5,
                    "average_entry_price": 100.0, "position_version": 1,
                    "peak_favorable_price": 108.0}],
        order_facts=[
            {"client_order_id": "e1", "scenario_id": "sc1", "leg_id": "leg1", "symbol": "BTCUSDT",
             "position_side": "long", "leverage": 5, "style": "swing", "strategy_id": "EngX",
             "order_kind": "market"},
            {"client_order_id": "p_stop", "scenario_id": "sc1", "leg_id": "leg1",
             "symbol": "BTCUSDT", "position_side": "long", "order_kind": "stop_market",
             "stop_price": 90.0, "working_type": "CONTRACT_PRICE"},
            {"client_order_id": "p_tp", "scenario_id": "sc1", "leg_id": "leg1", "symbol": "BTCUSDT",
             "position_side": "long", "order_kind": "take_profit_market", "take_profit_price": 130.0,
             "working_type": "CONTRACT_PRICE"},
        ],
        outbox=[("e1", "entry"), ("p_stop", "protect"), ("p_tp", "protect")],
        projections=[("p_stop", "new"), ("p_tp", "new")],
        fills=[{"position_id": pid, "action": "entry", "side": "long", "quantity": 0.5,
                "price": 100.0, "observed_at": "2026-07-20T00:00:00+00:00"}],
    )
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    a = CryptoReader(tmp_path / "x.json").v3_account()
    assert a["available"] is True and len(a["open_positions"]) == 1
    p = a["open_positions"][0]
    assert p["symbol"] == "BTCUSDT" and p["direction"] == "LONG" and p["qty"] == 0.5
    assert p["entry_price"] == 100.0            # average_entry_price from the position row
    assert p["stop_loss"] == 90.0               # active CONTRACT_PRICE stop leg
    assert p["take_profit_1"] == 130.0          # active CONTRACT_PRICE tp leg
    assert p["leverage"] == 5 and p["trade_style"] == "swing" and p["signal_engine"] == "EngX"
    assert p["hold_min"] is not None            # derived from the entry fill time


def test_v3_account_canceled_protection_not_shown(tmp_path, monkeypatch):
    """A canceled protective leg must NOT surface as a live stop (status filter correctness)."""
    db = tmp_path / "runtime.sqlite3"
    pid = "sc9:leg1:ETHUSDT:short"
    _make_v3_runtime(
        db,
        state={"seed_equity": 10000.0, "cash_balance": 9900.0, "realized_pnl": 0.0,
               "fees_paid": 1.0, "utc_day": "2026-07-20"},
        positions=[{"position_id": pid, "symbol": "ETHUSDT", "side": "short", "quantity": 2.0,
                    "average_entry_price": 2000.0, "position_version": 0}],
        order_facts=[
            {"client_order_id": "e9", "scenario_id": "sc9", "leg_id": "leg1", "symbol": "ETHUSDT",
             "position_side": "short", "leverage": 3, "style": "scalp", "strategy_id": "EngY"},
            {"client_order_id": "p9", "scenario_id": "sc9", "leg_id": "leg1", "symbol": "ETHUSDT",
             "position_side": "short", "order_kind": "stop_market", "stop_price": 2100.0,
             "working_type": "CONTRACT_PRICE"},
        ],
        outbox=[("e9", "entry"), ("p9", "protect")],
        projections=[("p9", "canceled")],  # not NEW/PARTIALLY_FILLED → excluded
        fills=[{"position_id": pid, "action": "entry", "side": "short", "quantity": 2.0,
                "price": 2000.0, "observed_at": "2026-07-20T00:00:00+00:00"}],
    )
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    p = CryptoReader(tmp_path / "x.json").v3_account()["open_positions"][0]
    assert p["stop_loss"] is None and p["take_profit_1"] is None


# ─── V3 open-position 도면(설계 좌표) 조인 — scenarios.candidate_json read-only join ──
# The bot enters ONLY from a scenario (position_id first segment = scenario_id). The card must
# quote that scenario's blueprint coordinates (entry band / design SL+anchor / design TP+anchor)
# and distinguish design SL from the live protective stop. Blank fields → reason, never silent.

def _doge_candidate():
    """A live-shaped candidate_json (keys verbatim from runtime.sqlite3) for the join tests."""
    return json.dumps({
        "symbol": "DOGEUSDT", "side": "short", "style": "scalp",
        "strategy_id": "A6", "blueprint_id": "a6-breakdown",
        "legs": [{"leg_id": "leg1", "allocation_frac": 1.0,
                  "band": {"low": 0.07213, "high": 0.07256, "reference": 0.07234}}],
        "invalidation": {"boundary": 0.07306, "observation_rule": "a6_recovers_breakdown_stop",
                         "anchor_id": "DOGEUSDT:a6-breakdown:stop"},
        "payoff": {"targets": [{"target_id": "tp1",
                                "band": {"low": 0.07207, "high": 0.07208, "reference": 0.072077},
                                "exit_frac": 1.0, "anchor_id": "DOGEUSDT:3m:vpvr_hvn:0dd0"}]},
        "market_overlays": ["vol_shock"],
    })


def test_v3_account_plan_joined_from_scenario(tmp_path, monkeypatch):
    """Open position joins its scenario blueprint → design entry/SL/TP populated; TP canceled →
    honest live-TP note (not a silent blank); design SL surfaced separately from live SL."""
    db = tmp_path / "runtime.sqlite3"
    sid = "scenario-8f120afb085653438844"
    pid = f"{sid}:leg1:DOGEUSDT:short"
    _make_v3_runtime(
        db,
        state={"seed_equity": 10000.0, "cash_balance": 9900.0, "realized_pnl": 0.0,
               "fees_paid": 1.0, "utc_day": "2026-07-20"},
        positions=[{"position_id": pid, "symbol": "DOGEUSDT", "side": "short", "quantity": 100.0,
                    "average_entry_price": 0.0721, "position_version": 1}],
        order_facts=[
            {"client_order_id": "e1", "scenario_id": sid, "leg_id": "leg1", "symbol": "DOGEUSDT",
             "position_side": "short", "leverage": 5, "style": "scalp", "strategy_id": "A6"},
            # live protective stop re-armed at a trailed price (differs from design 0.07306)
            {"client_order_id": "p_stop", "scenario_id": sid, "leg_id": "leg1",
             "symbol": "DOGEUSDT", "position_side": "short", "order_kind": "stop_market",
             "stop_price": 0.07290, "working_type": "CONTRACT_PRICE"},
            # a TP leg WAS placed then canceled → live TP absent but historically present
            {"client_order_id": "p_tp", "scenario_id": sid, "leg_id": "leg1", "symbol": "DOGEUSDT",
             "position_side": "short", "order_kind": "take_profit_market",
             "take_profit_price": 0.072077, "working_type": "CONTRACT_PRICE"},
        ],
        outbox=[("e1", "entry"), ("p_stop", "protect"), ("p_tp", "protect")],
        projections=[("p_stop", "new"), ("p_tp", "canceled")],
        fills=[{"position_id": pid, "action": "entry", "side": "short", "quantity": 100.0,
                "price": 0.0721, "observed_at": "2026-07-20T00:00:00+00:00"}],
        scenarios=[{"scenario_id": sid, "candidate_json": _doge_candidate(),
                    "expires_at": "2026-07-20T21:15:00+00:00", "status": "active"}],
        scenario_legs=[{"scenario_id": sid, "leg_id": "leg1",
                        "runtime_json": json.dumps({"state": "intent_emitted"})}],
    )
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    p = CryptoReader(tmp_path / "x.json").v3_account()["open_positions"][0]
    plan = p["plan"]
    assert plan is not None and p["plan_reason"] is None
    assert plan["enter1"] == 0.07234 and plan["enter1_low"] == 0.07213
    assert plan["sl"] == 0.07306 and p["design_sl"] == 0.07306            # design SL
    assert p["stop_loss"] == 0.07290                                     # live SL (trailed)
    assert plan["sl_anchor"] == "DOGEUSDT:a6-breakdown:stop"
    assert plan["plan_source"] == "a6_recovers_breakdown_stop"
    assert plan["targets"][0]["price"] == 0.072077
    assert plan["targets"][0]["anchor_id"] == "DOGEUSDT:3m:vpvr_hvn:0dd0"
    assert p["queue_state"] == "intent_emitted"
    # live TP canceled → honest note, not a silent blank
    assert p["take_profit_1"] is None
    assert "취소" in p["live_tp_note"]
    # brief cross-references design vs live SL divergence (no-retreat trail)
    assert "no-retreat" in p["plan_brief"] and "도면 진입 밴드" in p["plan_brief"]


def test_v3_account_surfaces_a_legacy_parents_campaign_disposition(tmp_path, monkeypatch):
    """U3: 레거시(캠페인 원장 이전) 부모의 durable 영수증에 **소비자**가 생겼는지.

    ``exposure_legacy_parents_v1`` 는 생산자만 있고 화면에서 읽히지 않았다(§3-O①: 생산자만
    만들고 끝내지 않는다). 이 라벨이 없으면 데스크에서 그 포지션은 그냥 "캠페인 카드가 없는
    포지션"으로 보이고, 그 처분이 조용한 빈칸이 된다.
    """
    import sqlite3 as _sqlite3

    db = tmp_path / "runtime.sqlite3"
    sid = "scenario-8f120afb085653438844"
    pid = f"{sid}:leg1:DOGEUSDT:short"
    _make_v3_runtime(
        db,
        state={"seed_equity": 10000.0, "cash_balance": 9900.0, "realized_pnl": 0.0,
               "fees_paid": 1.0, "utc_day": "2026-07-20"},
        positions=[{"position_id": pid, "symbol": "DOGEUSDT", "side": "short", "quantity": 100.0,
                    "average_entry_price": 0.0721, "position_version": 1}],
        order_facts=[
            {"client_order_id": "e1", "scenario_id": sid, "leg_id": "leg1", "symbol": "DOGEUSDT",
             "position_side": "short", "leverage": 5, "style": "scalp", "strategy_id": "A6"},
        ],
        outbox=[("e1", "entry")],
        projections=[],
        fills=[{"position_id": pid, "action": "entry", "side": "short", "quantity": 100.0,
                "price": 0.0721, "observed_at": "2026-07-20T00:00:00+00:00"}],
        scenarios=[{"scenario_id": sid, "candidate_json": _doge_candidate(),
                    "expires_at": "2026-07-20T21:15:00+00:00", "status": "active"}],
        scenario_legs=[{"scenario_id": sid, "leg_id": "leg1",
                        "runtime_json": json.dumps({"state": "intent_emitted"})}],
    )
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))

    # Table absent (pre-DX04 schema): that is a "cannot judge" fact, not a silent blank —
    # and no attribution label is invented for it (추정 금지).
    absent = CryptoReader(tmp_path / "x.json").v3_account()["open_positions"][0][
        "campaign_reason"
    ]
    assert absent is not None and "판정 불가" in absent and "legacy_unattributed" not in absent

    with _sqlite3.connect(db) as connection:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS exposure_legacy_parents_v1 ("
            "parent_position_id TEXT PRIMARY KEY, symbol TEXT NOT NULL, side TEXT NOT NULL,"
            "position_version INTEGER, provenance TEXT NOT NULL, observed_at REAL NOT NULL)"
        )
    # Readable but empty = genuinely no legacy attribution for this parent = clean blank.
    assert CryptoReader(tmp_path / "x.json").v3_account()["open_positions"][0][
        "campaign_reason"
    ] is None
    with _sqlite3.connect(db) as connection:
        connection.execute(
            "INSERT INTO exposure_legacy_parents_v1 VALUES (?,?,?,?,?,?)",
            (pid, "DOGEUSDT", "short", 1, "legacy_unattributed", 0.0),
        )

    reason = CryptoReader(tmp_path / "x.json").v3_account()["open_positions"][0][
        "campaign_reason"
    ]
    assert reason and "legacy_unattributed" in reason and "pre-campaign" in reason

    # A7 ⑦: an unreadable table must surface a REASON, never a silent blank — otherwise
    # "no attribution" and "could not read the attribution" look identical on the desk.
    with _sqlite3.connect(db) as connection:
        connection.execute("DROP TABLE exposure_legacy_parents_v1")
    faulted = CryptoReader(tmp_path / "x.json").v3_account()["open_positions"][0][
        "campaign_reason"
    ]
    assert faulted is not None and "판정 불가" in faulted


def test_v3_account_live_tp_never_placed_note(tmp_path, monkeypatch):
    """No TP protective leg ever existed → note says '주문 없음', distinct from 'canceled'."""
    db = tmp_path / "runtime.sqlite3"
    sid = "scenario-abc"
    pid = f"{sid}:leg1:SOLUSDT:long"
    _make_v3_runtime(
        db,
        state={"seed_equity": 10000.0, "cash_balance": 9900.0, "realized_pnl": 0.0,
               "fees_paid": 1.0, "utc_day": "2026-07-20"},
        positions=[{"position_id": pid, "symbol": "SOLUSDT", "side": "long", "quantity": 10.0,
                    "average_entry_price": 77.6, "position_version": 1}],
        order_facts=[
            {"client_order_id": "e1", "scenario_id": sid, "leg_id": "leg1", "symbol": "SOLUSDT",
             "position_side": "long", "leverage": 3, "style": "scalp", "strategy_id": "A5"},
            {"client_order_id": "p_stop", "scenario_id": sid, "leg_id": "leg1", "symbol": "SOLUSDT",
             "position_side": "long", "order_kind": "stop_market", "stop_price": 77.13,
             "working_type": "CONTRACT_PRICE"},
        ],
        outbox=[("e1", "entry"), ("p_stop", "protect")],
        projections=[("p_stop", "new")],
        fills=[{"position_id": pid, "action": "entry", "side": "long", "quantity": 10.0,
                "price": 77.6, "observed_at": "2026-07-20T00:00:00+00:00"}],
        scenarios=[{"scenario_id": sid, "candidate_json": json.dumps({
            "symbol": "SOLUSDT", "side": "long", "strategy_id": "A5",
            "legs": [{"leg_id": "leg1", "band": {"low": 77.5, "high": 77.6, "reference": 77.55}}],
            "invalidation": {"boundary": 77.13, "observation_rule": "a5_breaks_pullback"},
            "payoff": {"targets": []}}),
            "status": "active"}],
    )
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    p = CryptoReader(tmp_path / "x.json").v3_account()["open_positions"][0]
    assert p["take_profit_1"] is None and "없음" in p["live_tp_note"]
    assert p["plan"]["enter1"] == 77.55


def test_v3_account_plan_reason_when_scenario_missing(tmp_path, monkeypatch):
    """Scenario expired/pruned → design fields carry a reason, never a silent blank."""
    db = tmp_path / "runtime.sqlite3"
    sid = "scenario-gone"
    pid = f"{sid}:leg1:BTCUSDT:long"
    _make_v3_runtime(
        db,
        state={"seed_equity": 10000.0, "cash_balance": 9900.0, "realized_pnl": 0.0,
               "fees_paid": 1.0, "utc_day": "2026-07-20"},
        positions=[{"position_id": pid, "symbol": "BTCUSDT", "side": "long", "quantity": 0.1,
                    "average_entry_price": 65000.0, "position_version": 1}],
        order_facts=[{"client_order_id": "e1", "scenario_id": sid, "leg_id": "leg1",
                      "symbol": "BTCUSDT", "position_side": "long", "leverage": 5,
                      "style": "swing", "strategy_id": "A5"}],
        outbox=[("e1", "entry")],
        fills=[{"position_id": pid, "action": "entry", "side": "long", "quantity": 0.1,
                "price": 65000.0, "observed_at": "2026-07-20T00:00:00+00:00"}],
        # scenarios table present but this scenario absent (pruned)
    )
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    p = CryptoReader(tmp_path / "x.json").v3_account()["open_positions"][0]
    assert p["plan"] is None
    assert p["plan_reason"] and "만료" in p["plan_reason"]


# ─── 2차 진입(ladder/ADD) 계획 정직 3분류 — 대표님 2026-07-21 "2차매수 구간이라도 나와줘야" ──
# enter2 를 조용히 "—" 로 두면 "설계상 단일 없음" 과 "예약했으나 구간 미정" 을 구분 못 한다.
# 세 분기(single / reserve_only / planned_band)가 봇 도면(allocation·legs)을 그대로 인용하는지 검증.

def _add_plan_scenario(tmp_path, monkeypatch, *, candidate: str):
    """A single open position joined to a scenario carrying ``candidate`` → return its plan.add_plan."""
    db = tmp_path / "runtime.sqlite3"
    sid = "scenario-addplan-0001"
    pid = f"{sid}:leg1:DOGEUSDT:short"
    _make_v3_runtime(
        db,
        state={"seed_equity": 10000.0, "cash_balance": 9900.0, "realized_pnl": 0.0,
               "fees_paid": 1.0, "utc_day": "2026-07-20"},
        positions=[{"position_id": pid, "symbol": "DOGEUSDT", "side": "short", "quantity": 100.0,
                    "average_entry_price": 0.0721, "position_version": 1}],
        order_facts=[{"client_order_id": "e1", "scenario_id": sid, "leg_id": "leg1",
                      "symbol": "DOGEUSDT", "position_side": "short", "leverage": 5,
                      "style": "swing", "strategy_id": "A6"}],
        outbox=[("e1", "entry")],
        fills=[{"position_id": pid, "action": "entry", "side": "short", "quantity": 100.0,
                "price": 0.0721, "observed_at": "2026-07-20T00:00:00+00:00"}],
        scenarios=[{"scenario_id": sid, "candidate_json": candidate, "status": "active"}],
    )
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    p = CryptoReader(tmp_path / "x.json").v3_account()["open_positions"][0]
    return p, p["plan"]["add_plan"]


def test_v3_add_plan_single_entry_quotes_reason(tmp_path, monkeypatch):
    """A6-shaped single entry (add_reserve_frac=0, one leg) → kind 'single' + reason verbatim,
    never a bare '—' (대표님이 '단일이라 없음' 임을 읽을 수 있게)."""
    cand = json.dumps({
        "symbol": "DOGEUSDT", "side": "short", "strategy_id": "A6",
        "legs": [{"leg_id": "leg1", "role": "leg1", "allocation_frac": 1.0,
                  "band": {"low": 0.07175, "high": 0.07222, "reference": 0.07198}}],
        "allocation": {"add_reserve_frac": 0.0, "leg_fractions": {"leg1": 1.0},
                       "reason": "single closed-bar dead-cat breakdown entry"},
        "invalidation": {"boundary": 0.07306},
        "payoff": {"targets": [{"target_id": "tp1", "band": {"reference": 0.0717},
                                "exit_frac": 1.0}]},
    })
    p, ap = _add_plan_scenario(tmp_path, monkeypatch, candidate=cand)
    assert ap["kind"] == "single"
    assert "단일 진입" in ap["note"] and "single closed-bar" in ap["note"]
    assert ap["band_low"] is None and ap["reserve_frac"] == 0.0
    # 도면 TP2 정직 표기(단일 청산 100%) — brief 에도 실린다.
    assert p["plan"]["tp_plan_note"] == "도면 TP2 없음 — 단일 청산 100%"
    assert "단일 청산" in p["plan_brief"] and "단일 진입" in p["plan_brief"]


def test_v3_add_plan_reserve_only_no_band(tmp_path, monkeypatch):
    """L1-shaped reserve (add_reserve_frac>0 but NO 2nd leg band in 도면) → kind 'reserve_only':
    예약 사실 + '구간 미확정·동적 산출' 을 정직히 밝힌다(예약 O 인데 '없음' 으로 숨기지 않는다)."""
    cand = json.dumps({
        "symbol": "DOGEUSDT", "side": "short", "strategy_id": "L1_fvg_reclaim_day",
        "legs": [{"leg_id": "leg1", "role": "leg1", "allocation_frac": 0.9,
                  "band": {"low": 0.072, "high": 0.0722, "reference": 0.0721}}],
        "allocation": {"add_reserve_frac": 0.1, "leg_fractions": {"leg1": 0.9},
                       "reason": "single strategy-owned FVG reclaim entry"},
        "invalidation": {"boundary": 0.0731},
        "payoff": {"targets": [{"band": {"reference": 0.0717}, "exit_frac": 0.5},
                               {"band": {"reference": 0.0714}, "exit_frac": 0.5}]},
    })
    p, ap = _add_plan_scenario(tmp_path, monkeypatch, candidate=cand)
    assert ap["kind"] == "reserve_only"
    assert ap["reserve_frac"] == 0.1 and ap["reserve_pct"] == "10%"
    assert "예약 10%" in ap["note"] and "동적 산출" in ap["note"]
    assert ap["band_low"] is None  # 도면에 구간이 없음을 좌표로도 확정
    # 타깃 2개 → TP2 note 없음(brief 가 좌표 전부 인용)
    assert p["plan"]["tp_plan_note"] is None


def test_v3_add_plan_planned_band_ladder(tmp_path, monkeypatch):
    """A 도면 with a 2nd leg (role 'add') carrying a concrete band → kind 'planned_band' with the
    band coordinates + LADDER 조건, so 대표님이 '어디서 2차매수' 를 볼 수 있다."""
    cand = json.dumps({
        "symbol": "DOGEUSDT", "side": "short", "strategy_id": "LADDER_X",
        "legs": [
            {"leg_id": "leg1", "role": "leg1", "allocation_frac": 0.7,
             "band": {"low": 0.072, "high": 0.0722, "reference": 0.0721}},
            {"leg_id": "add1", "role": "add", "allocation_frac": 0.2,
             "band": {"low": 0.0730, "high": 0.0732, "reference": 0.0731}},
        ],
        "allocation": {"add_reserve_frac": 0.2, "leg_fractions": {"leg1": 0.7},
                       "reason": "planned ladder scale-in"},
        "invalidation": {"boundary": 0.0740},
        "payoff": {"targets": [{"band": {"reference": 0.0710}, "exit_frac": 1.0}]},
    })
    p, ap = _add_plan_scenario(tmp_path, monkeypatch, candidate=cand)
    assert ap["kind"] == "planned_band"
    assert ap["band_low"] == 0.0730 and ap["band_high"] == 0.0732 and ap["role"] == "add"
    assert "2차 진입 구간" in ap["note"] and "예약 20%" in ap["note"] and "확인봉" in ap["note"]
    assert ap["note"] in p["plan_brief"]


def test_v3_account_exits_daily_summary(tmp_path, monkeypatch):
    db = tmp_path / "runtime.sqlite3"
    pid = "sc2:leg1:XRPUSDT:short"
    _make_v3_runtime(
        db,
        state={"seed_equity": 10000.0, "cash_balance": 9950.0, "realized_pnl": -40.0,
               "fees_paid": 10.0, "utc_day": "2026-07-20"},
        order_facts=[{"client_order_id": "e2", "scenario_id": "sc2", "leg_id": "leg1",
                      "symbol": "XRPUSDT", "position_side": "short", "leverage": 4,
                      "style": "scalp", "strategy_id": "RF6"}],
        outbox=[("e2", "entry")],
        fills=[
            {"position_id": pid, "action": "entry", "side": "short", "quantity": 100.0,
             "price": 1.10, "observed_at": "2026-07-20T00:00:00+00:00"},
            {"position_id": pid, "action": "reduce", "side": "short", "quantity": 100.0,
             "price": 1.09, "realized_pnl": 1.0, "net_pnl": 0.6, "net_r": 1.5,
             "fee_quote": 0.4, "observed_at": "2026-07-20T01:00:00+00:00"},
            {"position_id": "sc3:leg1:BTCUSDT:long", "action": "reduce", "side": "long",
             "quantity": 0.1, "price": 95.0, "realized_pnl": -5.0, "net_pnl": -5.5, "net_r": -1.1,
             "fee_quote": 0.5, "observed_at": "2026-07-21T02:00:00+00:00"},
        ],
    )
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    a = CryptoReader(tmp_path / "x.json").v3_account()
    # exits newest-first, entry/add excluded
    assert len(a["exits"]) == 2
    assert a["exits"][0]["symbol"] == "BTCUSDT" and a["exits"][0]["net_pnl"] == -5.5
    xrp = a["exits"][1]
    assert xrp["symbol"] == "XRPUSDT" and xrp["direction"] == "SHORT"
    assert xrp["entry_price"] == 1.10 and xrp["exit_price"] == 1.09   # entry price joined from entry fill
    assert xrp["net_pnl"] == 0.6 and xrp["r_multiple"] == 1.5
    assert xrp["leverage"] == 4 and xrp["signal_engine"] == "RF6"
    assert xrp["hold_min"] == 60.0
    # daily curve (ascending) with running cumulative
    assert a["daily"] == [
        {"date": "2026-07-20", "pnl": 0.6, "cumulative": 0.6, "count": 1},
        {"date": "2026-07-21", "pnl": -5.5, "cumulative": -4.9, "count": 1},
    ]
    # summary: 2 closed, 1 win (0.6>0), 50% wr, avg_r mean(1.5,-1.1)=0.2
    s = a["summary"]
    assert s["total_closed"] == 2 and s["win_count"] == 1 and s["win_rate"] == 50.0
    assert abs(s["avg_r"] - 0.2) < 1e-9 and s["total_realized_net"] == -4.9


def test_v3_account_corrupt_fail_soft(tmp_path, monkeypatch):
    db = tmp_path / "runtime.sqlite3"
    db.write_text("not a sqlite file", encoding="utf-8")
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    a = CryptoReader(tmp_path / "x.json").v3_account()   # must not raise
    assert a["available"] is False and a["open_positions"] == [] and a["exits"] == []


def test_v3_account_missing_table_fail_soft(tmp_path, monkeypatch):
    db = tmp_path / "runtime.sqlite3"
    conn = sqlite3.connect(str(db)); conn.execute("CREATE TABLE other(x)"); conn.commit(); conn.close()
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    a = CryptoReader(tmp_path / "x.json").v3_account()   # must not raise
    assert a["available"] is False and a["daily"] == []


def test_v3_account_read_only_no_write(tmp_path, monkeypatch):
    db = tmp_path / "runtime.sqlite3"
    _make_v3_runtime(db, state={"seed_equity": 10000.0, "cash_balance": 10000.0,
                                "realized_pnl": 0.0, "fees_paid": 0.0, "utc_day": "2026-07-20"})
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    before = db.read_bytes()
    CryptoReader(tmp_path / "x.json").v3_account()
    # read-only proof: mode=ro left the DB byte-identical and created no -wal sidecar
    assert db.read_bytes() == before
    assert not (tmp_path / "runtime.sqlite3-wal").exists()


# ─── 성장추세 패널 = V3 직독 (2026-07-21 재배선) ────────────────────────────────
# 사고: `renderGrowth` 가 죽은 V2 export 의 `c.status.growth` 를 읽어, 원장에 net_r 101건이
# 있는데도 "성장 시계열 데이터 없음 · net-R 표본 0" 을 표시했다(헤더 pill 과 동일 유형의
# 미재배선). 아래 테스트는 세 곡선이 V3 effect store 사실에서 실제로 산출되는지 못 박는다.

def test_v3_account_growth_curve_and_drawdown(tmp_path, monkeypatch):
    """성장곡선 = 시드 대비 누적 실현손익 %, 낙폭 = 고점 대비 — 순수 산술."""
    db = tmp_path / "runtime.sqlite3"
    pid = "sc1:leg1:BTCUSDT:long"
    _make_v3_runtime(
        db,
        state={"seed_equity": 1000.0, "cash_balance": 1050.0, "realized_pnl": 50.0,
               "fees_paid": 0.0, "utc_day": "2026-07-21"},
        fills=[
            {"position_id": pid, "action": "entry", "side": "long", "quantity": 10.0,
             "price": 100.0, "observed_at": "2026-07-20T00:00:00+00:00"},
            {"position_id": pid, "action": "reduce", "side": "long", "quantity": 5.0,
             "price": 110.0, "net_pnl": 50.0, "net_r": 1.0,
             "observed_at": "2026-07-20T01:00:00+00:00"},
            {"position_id": pid, "action": "reduce", "side": "long", "quantity": 5.0,
             "price": 90.0, "net_pnl": -80.0, "net_r": -1.6,
             "observed_at": "2026-07-21T01:00:00+00:00"},
        ],
    )
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    g = CryptoReader(tmp_path / "x.json").v3_account()["growth"]
    # day1 +50/1000 = +5%, day2 cum -30/1000 = -3%
    assert [c["growth_pct"] for c in g["curve"]] == [5.0, -3.0]
    assert [c["equity"] for c in g["curve"]] == [1050.0, 970.0]
    # 낙폭: day1 은 신고점(0%), day2 는 1050 → 970 = -7.619%
    assert g["underwater"][0]["drawdown_pct"] == 0.0
    assert abs(g["underwater"][1]["drawdown_pct"] - (-7.619)) < 0.001
    assert g["meta"]["max_drawdown_pct"] == g["underwater"][1]["drawdown_pct"]
    assert g["meta"]["growth_final_pct"] == -3.0


def test_v3_account_growth_is_not_labelled_twr(tmp_path, monkeypatch):
    """0-A: 일별 시가평가 자본이 없어 TWR 을 정의대로 못 내므로 TWR 이라 부르지 않는다."""
    db = tmp_path / "runtime.sqlite3"
    _make_v3_runtime(db, state={"seed_equity": 1000.0, "cash_balance": 1000.0,
                                "realized_pnl": 0.0, "fees_paid": 0.0, "utc_day": "2026-07-21"})
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    meta = CryptoReader(tmp_path / "x.json").v3_account()["growth"]["meta"]
    assert meta["label"] == "시드 대비 누적 실현손익"
    assert "TWR 아님" in meta["not_twr_note"]
    assert "twr" not in {k.lower() for k in meta if k != "not_twr_note"}


def test_v3_account_growth_rolling_needs_full_window_and_excludes_dust(tmp_path, monkeypatch):
    """표본<20 이면 롤링 곡선을 만들지 않고 표본 수만 정직 보고. 먼지 체결은 표본에서 제외."""
    db = tmp_path / "runtime.sqlite3"
    pid = "sc1:leg1:BTCUSDT:long"
    fills = [{"position_id": pid, "action": "entry", "side": "long", "quantity": 100.0,
              "price": 100.0, "observed_at": "2026-07-20T00:00:00+00:00"}]
    # 25 정상 청산(net_r=1.0) + 5 먼지 청산(qty < 100*1e-4, net_r=-9.0)
    for i in range(25):
        fills.append({"position_id": pid, "action": "reduce", "side": "long", "quantity": 1.0,
                      "price": 101.0, "net_pnl": 1.0, "net_r": 1.0,
                      "observed_at": f"2026-07-20T{i:02d}:00:00+00:00"})
    for i in range(5):
        fills.append({"position_id": pid, "action": "reduce", "side": "long", "quantity": 1e-6,
                      "price": 101.0, "net_pnl": 0.0, "net_r": -9.0,
                      "observed_at": f"2026-07-21T{i:02d}:00:00+00:00"})
    _make_v3_runtime(db, state={"seed_equity": 1000.0, "cash_balance": 1025.0,
                                "realized_pnl": 25.0, "fees_paid": 0.0, "utc_day": "2026-07-21"},
                     fills=fills)
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    g = CryptoReader(tmp_path / "x.json").v3_account()["growth"]
    assert g["meta"]["n_trades_net_r"] == 25            # 먼지 5건 제외
    assert g["meta"]["dust_excluded"] is True
    assert len(g["rolling_net_r"]) == 25 - 20 + 1       # 창 20 → 6점
    # 먼지의 net_r=-9.0 이 섞였다면 평균이 1.0 일 수 없다
    assert all(abs(p["rolling_net_r"] - 1.0) < 1e-9 for p in g["rolling_net_r"])

    # 표본이 창보다 적으면 곡선 없음 + 표본 수 보고 (짧은 창으로 몰래 대체하지 않는다)
    db2 = tmp_path / "runtime2.sqlite3"
    _make_v3_runtime(db2, state={"seed_equity": 1000.0, "cash_balance": 1000.0,
                                 "realized_pnl": 0.0, "fees_paid": 0.0, "utc_day": "2026-07-21"},
                     fills=fills[:6])
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db2))
    g2 = CryptoReader(tmp_path / "x.json").v3_account()["growth"]
    assert g2["rolling_net_r"] == [] and g2["meta"]["rolling_ready"] is False
    assert g2["meta"]["n_trades_net_r"] == 5 and g2["meta"]["rolling_window"] == 20


def test_v3_account_growth_alpha_states_reason_when_no_btc(tmp_path, monkeypatch):
    """알파 미산출이면 막연한 '대기' 가 아니라 **사유**를 실어 보낸다(대표님 2026-07-21)."""
    db = tmp_path / "runtime.sqlite3"
    pid = "sc1:leg1:BTCUSDT:long"
    _make_v3_runtime(
        db,
        state={"seed_equity": 1000.0, "cash_balance": 1050.0, "realized_pnl": 50.0,
               "fees_paid": 0.0, "utc_day": "2026-07-20"},
        fills=[
            {"position_id": pid, "action": "entry", "side": "long", "quantity": 10.0,
             "price": 100.0, "observed_at": "2026-07-20T00:00:00+00:00"},
            {"position_id": pid, "action": "reduce", "side": "long", "quantity": 10.0,
             "price": 110.0, "net_pnl": 50.0, "net_r": 1.0,
             "observed_at": "2026-07-20T01:00:00+00:00"},
        ],
    )
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    monkeypatch.setenv("CRYPTO_V3_OBSERVATIONS_DB", str(tmp_path / "nope.sqlite3"))
    meta = CryptoReader(tmp_path / "x.json").v3_account()["growth"]["meta"]
    assert meta["alpha_vs_btc_pct"] is None
    assert meta["alpha_blank_reason"] and "관측 원장 없음" in meta["alpha_blank_reason"]
    assert meta["btc_final_pct"] is None


def test_v3_account_growth_alpha_from_observed_btc_marks(tmp_path, monkeypatch):
    """BTC 벤치마크는 봇이 01 observe 에서 기록한 마크가로만 만든다(외부 재조회 0)."""
    import time as _time

    db = tmp_path / "runtime.sqlite3"
    pid = "sc1:leg1:ETHUSDT:long"
    day = "2026-07-20"
    _make_v3_runtime(
        db,
        state={"seed_equity": 1000.0, "cash_balance": 1050.0, "realized_pnl": 50.0,
               "fees_paid": 0.0, "utc_day": day},
        fills=[
            {"position_id": pid, "action": "entry", "side": "long", "quantity": 10.0,
             "price": 100.0, "observed_at": f"{day}T00:00:00+00:00"},
            {"position_id": pid, "action": "reduce", "side": "long", "quantity": 10.0,
             "price": 110.0, "net_pnl": 50.0, "net_r": 1.0,
             "observed_at": f"{day}T01:00:00+00:00"},
        ],
    )
    # 성장곡선의 시작일(= 첫 청산일)과 같은 UTC 날짜에 BTC 마크 2개: 100 → 110 (+10%)
    from datetime import datetime, timezone
    base = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()
    obs = tmp_path / "observations.sqlite3"
    con = sqlite3.connect(obs)
    con.execute("CREATE TABLE flow_observations (seq INTEGER PRIMARY KEY AUTOINCREMENT, "
                "symbol TEXT NOT NULL, observed_at REAL NOT NULL, open_interest REAL, "
                "mark_price REAL, taker_ratio REAL, taker_event_time REAL, "
                "funding_rate REAL, funding_event_time REAL)")
    con.executemany("INSERT INTO flow_observations (symbol, observed_at, mark_price) VALUES (?,?,?)",
                    [("BTCUSDT", base + 3600, 100.0), ("BTCUSDT", base + 7200, 110.0)])
    con.commit()
    con.close()
    del _time
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    monkeypatch.setenv("CRYPTO_V3_OBSERVATIONS_DB", str(obs))
    g = CryptoReader(tmp_path / "x.json").v3_account()["growth"]
    assert g["benchmark_btc"][-1]["btc_cum_pct"] == 10.0
    assert g["benchmark_btc"][0]["basis_price"] == 100.0     # 기준점 숨기지 않음
    # 내 성장 +5% - BTC +10% = 알파 -5%
    assert g["meta"]["growth_final_pct"] == 5.0
    assert g["meta"]["alpha_vs_btc_pct"] == -5.0
    assert g["meta"]["alpha_blank_reason"] is None


# ─── 재발 방지 SSOT: 템플릿이 읽는 /api/crypto 키는 실제로 생산되는 키여야 한다 ──────
# 2026-07-21 까지 같은 사고가 두 번 났다(헤더 pill · 성장추세). 근본 = V2 export 가
# cutover 로 소멸했는데 템플릿이 **존재하지도 않는 키**를 계속 읽어, `|| {}` 폴백이
# 조용히 빈 객체를 돌려주고 화면은 "데이터 없음"(= 정상적 빈 상태처럼 보이는 거짓말)을
# 그렸다는 것. 아래 표가 SSOT 다 — 템플릿에서 읽는 모든 `/api/crypto` 키는
#   (a) `_offline_state()`/`_offline_status()` 가 실제로 생산하는 키(= honest blank_reason 동반)이거나
#   (b) 아래 DEAD_V2_SHELL 에 등재된 "생산자 삭제 · 접힌 shell + offline-note" 이거나
# 둘 중 하나여야 한다. 새 패널이 죽은 키를 읽으면 이 테스트가 즉시 깨진다.

#: 화면 코드에서 `c.` 로 시작하지만 /api/crypto 페이로드가 아닌 지역 변수(테이블 컬럼 객체 등).
_NOT_PAYLOAD = {"num", "key", "render", "cls", "label", "count"}

#: 생산자가 V2 purge(5dbc104)로 삭제됐고 V3 대체 소스가 없는 키.
#: 화면은 반드시 접힌 shell + "생산자가 삭제되어 데이터가 없습니다" 안내와 함께 그린다.
DEAD_V2_SHELL = {
    "changelog": "빌드 stamp 생산자 삭제 — V3 대체 없음",
    "gate_ab": "차단신호 반사실 손익 생산자 삭제 — V3 는 차단 '사유' 만 보유(진입 차단 TOP 이 라이브)",
    "paired_ab": "CRYPTO_AB_SHADOW_PRESETS 페어 러너 삭제 — V3 대체 없음",
    "edge_observe": "V2 export 전용 — V3 대체 없음",
}
#: `c.status.<key>` 중첩 읽기의 dead shell.
DEAD_V2_STATUS_SHELL = {"epochs": "epoch 코호트 집계 생산자 삭제 — V3 대체 없음"}


# ═══ 시가평가(mark-to-market) 자산곡선 (2026-07-21 신설) ═════════════════════════
# 대표님 지적: 직전 슬라이스는 TWR 을 못 만든다며 라벨만 바꿨고, 곡선의 진짜 결함(미실현이
# 안 들어감)은 그대로였다. 아래 테스트는 곡선이 실제로 미실현을 반영하는지, 봇 durable 값과
# 재구성이 일치하는지, TWR 판정이 입출금 0 실측으로 나오는지를 못 박는다.

def _make_obs(path, rows):
    """flow_observations 스키마의 관측 DB 생성 — rows = [(symbol, epoch_sec, mark), ...]."""
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE flow_observations (seq INTEGER PRIMARY KEY AUTOINCREMENT, "
                "symbol TEXT NOT NULL, observed_at REAL NOT NULL, open_interest REAL, "
                "mark_price REAL, taker_ratio REAL, taker_event_time REAL, "
                "funding_rate REAL, funding_event_time REAL)")
    con.executemany(
        "INSERT INTO flow_observations (symbol, observed_at, mark_price) VALUES (?,?,?)", rows)
    con.commit()
    con.close()


def _mtm_fixture(tmp_path, monkeypatch):
    """열린 롱 포지션 1개 + 마크 시계열 → 시가평가 곡선이 미실현을 반영해야 한다."""
    from datetime import datetime, timezone
    day = "2026-07-20"
    base = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()
    db = tmp_path / "runtime.sqlite3"
    pid = "sc1:leg1:ETHUSDT:long"
    # 진입 10@100, 수수료 2. 청산 없음 → 실현손익 0, 현금 = 1000 − 2 = 998.
    # 마크가 100 → 120 이동 → 미실현 = 10 × (120 − 100) = +200. equity = 998 + 200 = 1198.
    _make_v3_runtime(
        db,
        state={"seed_equity": 1000.0, "cash_balance": 998.0, "realized_pnl": 0.0,
               "fees_paid": 2.0, "utc_day": day},
        positions=[{"position_id": pid, "symbol": "ETHUSDT", "side": "long",
                    "quantity": 10.0, "average_entry_price": 100.0}],
        order_facts=[{"client_order_id": "e1", "scenario_id": "sc1", "leg_id": "leg1",
                      "symbol": "ETHUSDT", "position_side": "long", "leverage": 1,
                      "style": "swing", "strategy_id": "A"}],
        outbox=[("e1", "entry")],
        fills=[{"position_id": pid, "action": "entry", "side": "long", "quantity": 10.0,
                "price": 100.0, "fee_quote": 2.0, "observed_at": f"{day}T00:00:00+00:00"}],
    )
    # last_equity 컬럼을 붙여 재구성 대조에 쓰이게 한다(스키마 세대차 fail-soft 검증도 겸)
    con = sqlite3.connect(db)
    con.execute("ALTER TABLE shadow_account_state ADD COLUMN last_equity REAL")
    con.execute("UPDATE shadow_account_state SET last_equity = 1198.0 WHERE singleton_id = 1")
    con.commit()
    con.close()
    obs = tmp_path / "observations.sqlite3"
    _make_obs(obs, [("ETHUSDT", base - 60, 100.0), ("ETHUSDT", base + 1800, 110.0),
                    ("ETHUSDT", base + 3600, 120.0)])
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    monkeypatch.setenv("CRYPTO_V3_OBSERVATIONS_DB", str(obs))
    return db, obs


def test_mtm_curve_reflects_unrealized(tmp_path, monkeypatch):
    _mtm_fixture(tmp_path, monkeypatch)
    mtm = CryptoReader(tmp_path / "x.json").v3_account()["mtm"]
    assert mtm["meta"]["available"] is True
    last = mtm["curve"][-1]
    # 시가평가 자산 = 1198 (실현 곡선 998 과 다르다 = 미실현 200 이 반영됐다)
    assert abs(last["equity"] - 1198.0) < 1e-6
    assert abs(last["realized_equity"] - 998.0) < 1e-6
    assert abs(last["unrealized"] - 200.0) < 1e-6
    assert abs(mtm["meta"]["final_equity_pct"] - 19.8) < 1e-4     # +19.8%
    assert abs(mtm["meta"]["final_realized_pct"] - (-0.2)) < 1e-4  # 실현만이면 −0.2%
    assert mtm["meta"]["unrealized_now"] > 0


def test_mtm_reconstruction_verifies_against_durable(tmp_path, monkeypatch):
    """체결 재생 결과가 봇 durable 값과 일치해야 verified — 잔차를 그대로 노출한다."""
    _mtm_fixture(tmp_path, monkeypatch)
    rc = CryptoReader(tmp_path / "x.json").v3_account()["mtm"]["reconstruction_check"]
    assert rc["verified"] is True
    assert rc["cash"]["ok"] is True and rc["cash"]["residual"] <= rc["tolerance"]
    assert rc["positions"][0]["match"] is True
    assert abs(rc["positions"][0]["qty_residual"]) <= rc["tolerance"]


def test_mtm_twr_computable_when_no_external_flow(tmp_path, monkeypatch):
    """입출금 0 실측(현금 재생 잔차 0) → TWR 계산 가능 + 시가평가 수익률과 동일."""
    _mtm_fixture(tmp_path, monkeypatch)
    tw = CryptoReader(tmp_path / "x.json").v3_account()["mtm"]["twr"]
    assert tw["computable"] is True
    assert tw["value_pct"] is not None
    assert "계산 가능" in tw["verdict"]
    assert tw["external_flow_residual"] <= 1e-6


def test_mtm_drawdown_marks_higher_than_realized(tmp_path, monkeypatch):
    """열린 손실이 있으면 시가평가 낙폭 ≤ 실현 낙폭(더 깊게 잡는다)."""
    from datetime import datetime, timezone
    day = "2026-07-20"
    base = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()
    db = tmp_path / "runtime.sqlite3"
    pid = "sc1:leg1:ETHUSDT:long"
    _make_v3_runtime(
        db,
        state={"seed_equity": 1000.0, "cash_balance": 1000.0, "realized_pnl": 0.0,
               "fees_paid": 0.0, "utc_day": day},
        positions=[{"position_id": pid, "symbol": "ETHUSDT", "side": "long",
                    "quantity": 10.0, "average_entry_price": 100.0}],
        fills=[{"position_id": pid, "action": "entry", "side": "long", "quantity": 10.0,
                "price": 100.0, "observed_at": f"{day}T00:00:00+00:00"}],
    )
    obs = tmp_path / "observations.sqlite3"
    # 마크가 100 → 90 하락(미실현 −100) → 시가평가 낙폭이 생긴다. 실현은 0 이라 낙폭 0.
    _make_obs(obs, [("ETHUSDT", base - 60, 100.0), ("ETHUSDT", base + 1800, 90.0)])
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    monkeypatch.setenv("CRYPTO_V3_OBSERVATIONS_DB", str(obs))
    meta = CryptoReader(tmp_path / "x.json").v3_account()["mtm"]["meta"]
    assert meta["max_drawdown_pct"] < 0                               # 시가평가는 낙폭을 잡는다
    assert meta["max_drawdown_pct"] <= meta["realized_basis_max_drawdown_pct"]


def test_mtm_blank_reason_when_no_marks(tmp_path, monkeypatch):
    """마크 시계열이 없으면 미실현을 지어내지 않고 사유를 남긴다."""
    db = tmp_path / "runtime.sqlite3"
    pid = "sc1:leg1:ETHUSDT:long"
    _make_v3_runtime(
        db,
        state={"seed_equity": 1000.0, "cash_balance": 1000.0, "realized_pnl": 0.0,
               "fees_paid": 0.0, "utc_day": "2026-07-20"},
        positions=[{"position_id": pid, "symbol": "ETHUSDT", "side": "long",
                    "quantity": 10.0, "average_entry_price": 100.0}],
        fills=[{"position_id": pid, "action": "entry", "side": "long", "quantity": 10.0,
                "price": 100.0, "observed_at": "2026-07-20T00:00:00+00:00"}],
    )
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    monkeypatch.setenv("CRYPTO_V3_OBSERVATIONS_DB", str(tmp_path / "nope.sqlite3"))
    mtm = CryptoReader(tmp_path / "x.json").v3_account()["mtm"]
    assert mtm["meta"]["available"] is False
    assert mtm["meta"]["reason"]        # 사유 문자열이 있다


# ═══ 관리자 패널 (2026-07-21 신설) ══════════════════════════════════════════════

def test_v3_admin_recurrence_and_implementation(tmp_path, monkeypatch):
    """관리자 패널: 재발 감사 항목이 판정 기준을 들고 있고, 구현 상태를 실측한다."""
    db = tmp_path / "runtime.sqlite3"
    _make_v3_runtime(db, state={"seed_equity": 10000.0, "cash_balance": 10000.0,
                                "realized_pnl": 0.0, "fees_paid": 0.0, "utc_day": "2026-07-20"})
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    adm = CryptoReader(tmp_path / "x.json").v3_admin()
    keys = {c["key"] for c in adm["recurrence"]["checks"]}
    assert {"dust_fills", "reducer_kill_trip", "all_symbols_unusable", "kill_latch_stuck"} <= keys
    for c in adm["recurrence"]["checks"]:
        assert c["criterion"] and c["source"]        # 판정 기준·소스 명시(블랙박스 금지)
        assert c["verdict"] in ("정상", "재발", "주의", "미확인")
    # 구현 상태: 미장·이벤트 축은 미구현으로 정직하게 나와야 한다
    labels = {a["label"]: a["status"] for a in adm["implementation"]["axes"]}
    assert any("미장" in k or "지수" in k for k in labels)
    for k, v in labels.items():
        if "미장" in k or "지수" in k or "이벤트" in k:
            assert v == "미구현"
    # 프로세스 감시 구획: 소유 전수 판정이 살아 있고 카운트를 들고 온다(구조 계약).
    pr = adm["processes"]
    assert pr["available"] is True
    assert set(pr["counts"]) == {"bot", "claude"}
    assert pr["self_pid"] == os.getpid()
    assert "consistency" in pr and pr["consistency"]["verdict"] in ("정상", "경고")
    # U-i 은퇴 완료: 삭제된 :9102 표면을 세는 구획이 남아 있으면 화면이 유령을 보고한다.
    assert "dashboard" not in pr and "dashboard" not in pr["counts"]


# ── 프로세스 감시: 정본/좀비/유령 판정 (순수 분류기 시뮬 — 2026-07-21) ──────────

def test_process_classifier_healthy_single_of_each():
    """봇1(lock 일치)·claude1 = 전 항목 정상, 정합성 정상."""
    from dashboard.crypto_reader import _classify_processes
    out = _classify_processes(
        bots=[{"pid": 100, "cwd": "/r", "proofs": ["cwd", "lock"]}],
        claudes=[{"pid": 300, "cwd": "/r", "worktree": False}],
        lock_pid=100, self_pid=999,
    )
    assert out["counts"] == {"bot": 1, "claude": 1}
    assert out["bot"]["verdict"] == "정상" and out["bot"]["processes"][0]["is_canonical"] is True
    assert out["claude"]["verdict"] == "정상"
    assert out["consistency"]["verdict"] == "정상"
    assert out["consistency"]["line"].endswith("= 정상")


def test_process_classifier_detects_zombie_bot():
    """봇 2개 + lock 이 하나만 가리킴 → 나머지는 좀비/유령, 정합성 경고."""
    from dashboard.crypto_reader import _classify_processes
    out = _classify_processes(
        bots=[{"pid": 100, "cwd": "/r", "proofs": ["cwd", "lock"]},
              {"pid": 101, "cwd": "/r", "proofs": ["cwd"]}],
        claudes=[], lock_pid=100, self_pid=999,
    )
    assert out["bot"]["verdict"] == "좀비"
    assert out["bot"]["zombie_pids"] == [101]
    canon = {p["pid"]: p["is_canonical"] for p in out["bot"]["processes"]}
    assert canon == {100: True, 101: False}
    assert out["consistency"]["verdict"] == "경고"
    assert any("좀비" in w or "유령" in w for w in out["consistency"]["warnings"])


def test_process_classifier_flags_forgotten_claude_sessions():
    """이 프로젝트 대상 claude 세션 2개 이상 → 잊힌 세션 경고(2026-07-20 사고 재발 방지)."""
    from dashboard.crypto_reader import _classify_processes
    out = _classify_processes(
        bots=[{"pid": 100, "cwd": "/r", "proofs": ["lock"]}],
        claudes=[{"pid": 300, "cwd": "/r", "worktree": False},
                 {"pid": 8935, "cwd": "/r", "worktree": False}],
        lock_pid=100, self_pid=999,
    )
    assert out["claude"]["verdict"] == "주의"
    assert "잊힌 세션 확인 필요" in out["claude"]["detail"]
    assert out["consistency"]["verdict"] == "경고"


def test_process_classifier_bot_down_and_missing_lock():
    """봇 0개 → 미가동. 봇 있으나 lock 미확인 → 주의(정본 표식 없음)."""
    from dashboard.crypto_reader import _classify_processes
    down = _classify_processes([], [], None, 999)
    assert down["bot"]["verdict"] == "미가동" and down["counts"]["bot"] == 0
    nolock = _classify_processes(
        bots=[{"pid": 100, "cwd": "/r", "proofs": ["cwd"]}],
        claudes=[], lock_pid=None, self_pid=999,
    )
    assert nolock["bot"]["verdict"] == "주의"


def test_process_probe_live_reuses_ctl_and_excludes_foreign_projects():
    """라이브 probe 는 crypto_ctl 판정을 재사용하고, 반환된 프로세스 cwd 는 전부 이 프로젝트다.

    (타 프로젝트 오탐 방지 증명 — 다른 프로젝트 세션이 섞여 있어도 cwd 로 배제된다.)

    회귀 가드(U-i): ``crypto_ctl`` 에서 dash 타깃이 사라졌으므로, probe 가 아직 그것을 부르면
    광범위 except 가 **프로세스 구획 전체**를 available=False 로 떨어뜨린다 — 데스크의 봇 생존
    표시가 통째로 '미확인'이 되는 잠재 결합이었다. available=True 가 그 회귀를 잡는다.
    """
    from dashboard.crypto_reader import _process_probe, _v3_runtime_db_path, _CTL_PATH
    from config.settings import PROJECT_ROOT
    root = str(Path(PROJECT_ROOT).resolve())
    out = _process_probe(_v3_runtime_db_path())
    assert out["available"] is True, out.get("reason")
    assert out["ctl_source"] == str(_CTL_PATH)      # crypto_ctl 재사용(이원화 없음)
    for section in ("bot", "claude"):
        for proc in out[section]["processes"]:
            cwd = proc.get("cwd")
            if cwd:                                  # cwd 가 확인된 프로세스는 반드시 이 프로젝트
                assert cwd == root or cwd.startswith(root + os.sep)


def test_v3_admin_dust_audit_partitions_by_fix_time(tmp_path, monkeypatch):
    """먼지 감사: 수정 시각 전/후로 나눠 세고, 수정 후 0 이면 '정상'."""
    db = tmp_path / "runtime.sqlite3"
    pid = "sc1:leg1:ETHUSDT:long"
    _make_v3_runtime(
        db,
        state={"seed_equity": 10000.0, "cash_balance": 10000.0, "realized_pnl": 0.0,
               "fees_paid": 0.0, "utc_day": "2026-07-20"},
        fills=[
            {"position_id": pid, "action": "entry", "side": "long", "quantity": 100.0,
             "price": 100.0, "observed_at": "2026-07-20T00:00:00+00:00"},
            # 개시 100 × 1e-4 = 0.01 미만인 먼지 청산 — 수정 시각(2026-07-20T18:14:51) 이전
            {"position_id": pid, "action": "reduce", "side": "long", "quantity": 0.001,
             "price": 100.0, "observed_at": "2026-07-20T10:00:00+00:00"},
        ],
    )
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    checks = {c["key"]: c for c in CryptoReader(tmp_path / "x.json").v3_admin()["recurrence"]["checks"]}
    dust = checks["dust_fills"]
    assert dust["count_before_fix"] == 1        # 수정 전 먼지 1건
    assert dust["count_after_fix"] == 0
    assert dust["verdict"] == "정상"


def test_v3_admin_kill_latch_reads_live_authority(tmp_path, monkeypatch):
    """kill 래치 항목은 authority_versions 를 읽어 현재 상태를 판정한다(비활성 → 정상)."""
    db = tmp_path / "runtime.sqlite3"
    _make_v3_runtime(db, state={"seed_equity": 10000.0, "cash_balance": 10000.0,
                                "realized_pnl": 0.0, "fees_paid": 0.0, "utc_day": "2026-07-20"})
    # authority_versions 없으면 _read_v3_kill 이 fail-soft — 있는 경우를 만든다
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE authority_versions (singleton_id INTEGER PRIMARY KEY, "
                "kill_entries INTEGER, kill_epoch INTEGER, kill_reason TEXT)")
    con.execute("INSERT INTO authority_versions (singleton_id, kill_entries, kill_epoch, "
                "kill_reason) VALUES (1, 0, 5, '')")
    con.commit()
    con.close()
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    checks = {c["key"]: c for c in CryptoReader(tmp_path / "x.json").v3_admin()["recurrence"]["checks"]}
    assert checks["kill_latch_stuck"]["verdict"] == "정상"


def test_kill_effect_text_mirrors_the_bot_flatten_policy():
    """S2 (2026-07-27): 화면 문구가 봇 거동과 반대면 대표님이 "포지션 유지 중"으로 오독한다.

    ``effect`` 는 활성 킬이면 무조건 "신규 진입 전면 차단(리스크-감소 청산…은 계속 허용)" 한 문장이었다.
    재무 축이 청산 권한을 갖는 순간 거짓말이 된다 — 이제 봇의 처분 정책(SSOT)에 물어서 갈린다
    (대시보드=봇 사고의 거울: 독자 재판정 0).
    """
    from auto_trade.storage.kill import reason_demands_flatten
    from dashboard.crypto_reader import _kill_effect_text

    assert _kill_effect_text(False, "", "") == "신규 진입 허용"
    for kill_reason, manual_reason in (
        ("drawdown:limit", ""),  # 관찰 전용 — 청산 권한 없음
        ("entry_rate:9/10m", ""),  # code-hard veto
        ("daily_loss:2026-07-27", ""),  # 청산함
        ("", "manual:panic"),  # 청산함
    ):
        text = _kill_effect_text(True, kill_reason, manual_reason)
        flattens = reason_demands_flatten(manual_reason) or reason_demands_flatten(
            kill_reason
        )
        assert ("전 포지션 청산" in text) is flattens
        assert "신규 진입 전면 차단" in text


def test_ctl_kill_judgement_asks_the_bot_policy_not_a_local_string():
    """S2 (2026-07-27): `./ctl status` 도 모든 kill 을 "진입 차단"으로만 설명하던 잔여 표면.

    운영자가 제일 먼저 보는 화면이라 여기서 거짓말하면 청산 중인 계좌를 방치하게 된다. 판정은
    ``auto_trade.storage.kill.reason_demands_flatten`` 하나뿐이고(문자열 복제 0), 봇 모듈을 못 읽으면
    **미확인**으로 남긴다 — 추정하지 않는다.
    """
    import importlib.util

    from auto_trade.storage.kill import reason_demands_flatten

    spec = importlib.util.spec_from_file_location(
        "crypto_ctl_probe", Path("scripts/ops/crypto_ctl.py")
    )
    ctl = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ctl)

    assert ctl.kill_flattens(None) is False
    assert (
        ctl.kill_flattens(
            {"kill_entries": 0, "kill_epoch": 1, "kill_reason": "", "manual_reason": ""}
        )
        is False
    )
    for kill_reason, manual_reason in (
        ("daily_loss:2026-07-27", ""),
        ("drawdown:limit", ""),
        ("entry_rate:9/10m", ""),
        ("", "manual:panic"),
    ):
        state = {
            "kill_entries": 1,
            "kill_epoch": 1,
            "kill_reason": kill_reason,
            "manual_reason": manual_reason,
        }
        assert ctl.kill_flattens(state) is (
            reason_demands_flatten(manual_reason) or reason_demands_flatten(kill_reason)
        )
    # 두 축을 모두 읽는다: manual 축만 활성이어도(metric 축은 빈 문자열) 청산 판정이 나와야 한다
    # (#1 축 분리 — 구 kill_state() 는 kill_reason 만 select 해서 manual 청산을 못 봤다).
    assert ctl.kill_flattens(
        {"kill_entries": 1, "kill_epoch": 1, "kill_reason": "", "manual_reason": "manual:x"}
    ) is True


def test_logs_tail_masks_secrets_and_bounds_window(tmp_path, monkeypatch):
    """로그 tail: 크레덴셜 형태 마스킹 + 필터 + allowlist 경로."""
    logdir = tmp_path / "logs"
    logdir.mkdir()
    # 생산자 포맷을 하드코딩하지 않는다: 봇이 실제로 쓰는 포맷(``app.__main__._LOG_FORMAT``)으로
    # 줄을 만들어 넣는다 — 포맷이 바뀌면 이 테스트가 **자동으로** 깨져야 한다(구 판정은 구 포맷을
    # 박아둔 탓에 소비자가 전멸해도 초록이었다 — safety REFUTE 2026-09-03 채택, §3-O②).
    import logging as _logging
    import sys as _sys
    import time as _time

    _sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "00_auto_trade" / "src"))
    from auto_trade.app.__main__ import _LOG_DATEFMT, _LOG_FORMAT

    _formatter = _logging.Formatter(_LOG_FORMAT, datefmt=_LOG_DATEFMT)
    _formatter.converter = _time.gmtime

    def _line(level: int, name: str, message: str) -> str:
        return _formatter.format(
            _logging.LogRecord(name, level, __file__, 1, message, None, None)
        )

    (logdir / "v3_runtime.log").write_text(
        "\n".join(
            [
                # 구 포맷 줄(2026-09-03 이전 실행분) — append 로그라 같은 파일에 공존한다.
                "INFO:auto_trade.app.loops.scan_loop:legacy scan line",
                _line(_logging.INFO, "auto_trade.app.loops.scan_loop", "scan tick ok"),
                _line(_logging.WARNING, "auto_trade.app.ticks", "kill tick trouble"),
                _line(_logging.INFO, "auth", "token=SUPERSECRETVALUE123456 sent"),
                _line(
                    _logging.INFO,
                    "auth",
                    "bot123456789:AAHfakeTelegramTokenPayloadXYZ used",
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    # _read_log_tail 은 경로를 인자로 받으므로 임시 로그 파일을 직접 넘겨 검증한다.
    from dashboard.crypto_reader import _read_log_tail, _mask_secrets
    out = _read_log_tail(logdir / "v3_runtime.log", 100, None, None)
    assert out["available"] is True
    joined = "\n".join(out["lines"])
    assert "SUPERSECRETVALUE123456" not in joined      # key=value 마스킹
    assert "AAHfakeTelegramTokenPayloadXYZ" not in joined  # 봇 토큰 마스킹
    assert "scan tick ok" in joined                    # 일반 줄은 보존
    # 진단용 해시(64 hex)는 크레덴셜이 아니므로 보존
    h = "5fd947994281f12f8ff1b673823bbf5f59fc4e46d14e46200c671fdcd5e9c806"
    assert _mask_secrets(f"bracket:{h}") == f"bracket:{h}"
    # 레벨 필터
    warn = _read_log_tail(logdir / "v3_runtime.log", 100, "WARNING", None)
    assert warn["returned"] == 1 and "kill tick trouble" in warn["lines"][0]
    # 구 포맷 줄도 같은 필터로 잡힌다(append 로그의 공존 구간 — 한쪽만 되면 절반이 침묵한다).
    info = _read_log_tail(logdir / "v3_runtime.log", 100, "INFO", None)
    joined_info = "\n".join(info["lines"])
    assert "legacy scan line" in joined_info and "scan tick ok" in joined_info


def test_logs_path_is_allowlisted_no_traversal(tmp_path):
    """name 쿼리는 allowlist 키로만 해석 — 경로 순회가 성립하지 않는다."""
    from dashboard.crypto_reader import _log_path
    p1 = _log_path("../../.env")
    p2 = _log_path("runtime")
    assert p1 == p2                                     # 알 수 없는 키 → runtime 로 폴백
    assert p1.name == "v3_runtime.log"
    assert _log_path("dashboard").name == "dashboard.log"


# ─── V3 집중관찰 카드 (관찰 탭 focus 카드 — runtime.sqlite3 활성 시나리오 직독) ──────
# 카드가 빈칸이던 근본 원인 = 소스가 '죽은 V2 by_symbol' 폴백이었다(V2 export purge). 봇은 실제로
# 심볼별 활성 시나리오를 들고 있으므로 카드를 V3 원장에서 직접 조립한다(대표님 지적: "왜 카드가
# 빈칸인지 해결해"). 아래 테스트는 조립·좌표 인용·RR 산술·게이트 조인·정직한 폴백을 잠근다.

def _candidate(symbol, side, style, strat, *, e_ref, e_lo, e_hi, sl, tp,
               claim="thesis claim", expected="expected path",
               eligibility=("closed_bar_data_healthy",), overlays=()):
    return json.dumps({
        "symbol": symbol, "side": side, "style": style,
        "strategy_id": strat, "blueprint_id": strat + "_V1",
        "legs": [{
            "leg_id": "leg1", "allocation_frac": 1.0,
            "band": {"low": e_lo, "high": e_hi, "reference": e_ref},
            "trigger": {"event": "retest_limit", "confirmation": "mark_inside", "timeframe": "15m"},
        }],
        "invalidation": {"boundary": sl, "observation_rule": "closed_bar_recovers_stop",
                         "anchor_id": symbol + ":stop", "noise_buffer": 0.0},
        "payoff": {"targets": [{"target_id": "tp1", "exit_frac": 1.0,
                                "band": {"low": tp, "high": tp, "reference": tp},
                                "anchor_id": symbol + ":tp1"}],
                   "max_holding_seconds": 3600, "runner_policy": "none"},
        "thesis_plan": {"claim": claim, "expected_path": expected,
                        "eligibility_conditions": list(eligibility), "disqualifiers": []},
        "market_overlays": list(overlays),
    })


def _make_v3_observations(path, marks):
    """flow_observations-shaped DB (reader SELECTs symbol/observed_at/mark_price)."""
    import time
    conn = sqlite3.connect(str(path))
    conn.execute(
        "CREATE TABLE flow_observations (symbol TEXT, observed_at REAL, mark_price REAL, "
        "open_interest REAL, taker_buy_ratio REAL, taker_event_time REAL, funding_rate REAL, "
        "funding_event_time REAL)"
    )
    now = time.time()
    for sym, mk in marks.items():
        conn.execute(
            "INSERT INTO flow_observations (symbol, observed_at, mark_price) VALUES (?,?,?)",
            (sym, now, mk),
        )
    conn.commit()
    conn.close()


def test_v3_observe_panel_builds_cards_from_active_scenarios(tmp_path, monkeypatch):
    db = tmp_path / "runtime.sqlite3"
    obs = tmp_path / "observations.sqlite3"
    _make_v3_runtime(
        db,
        positions=[{"position_id": "scnBTC:leg1:BTCUSDT:long", "symbol": "BTCUSDT",
                    "side": "long", "quantity": 0.1, "average_entry_price": 65100.0}],
        scenarios=[
            {"scenario_id": "scnBTC", "candidate_json": _candidate(
                "BTCUSDT", "long", "swing", "S_BTC",
                e_ref=65000.0, e_lo=64900.0, e_hi=65100.0, sl=64000.0, tp=67000.0,
                eligibility=("closed_bar_data_healthy", "risk_overlays_absent"),
                overlays=("vol_shock",)),
             "created_at": "2026-07-20T20:00:00+00:00",
             "expires_at": "2026-07-20T22:00:00+00:00", "status": "active"},
            {"scenario_id": "scnETH", "candidate_json": _candidate(
                "ETHUSDT", "short", "day", "S_ETH",
                e_ref=2000.0, e_lo=1995.0, e_hi=2005.0, sl=2050.0, tp=1900.0),
             "created_at": "2026-07-20T20:05:00+00:00",
             "expires_at": "2026-07-20T21:00:00+00:00", "status": "active"},
        ],
        scenario_legs=[
            {"scenario_id": "scnBTC", "leg_id": "leg1",
             "runtime_json": json.dumps({"state": "intent_emitted"}), "revision": 1},
            {"scenario_id": "scnETH", "leg_id": "leg1",
             "runtime_json": json.dumps({"state": "waiting"}), "revision": 0},
        ],
        binding_telemetry=[
            {"id": 1, "cell_key": json.dumps(
                {"regime": "trend", "side": "long", "strategy_id": "S_BTC", "style": "swing"}),
             "decision": "deny", "reasons": json.dumps(["symbol_position_exists"])},
        ],
    )
    _make_v3_observations(obs, {"BTCUSDT": 65200.0, "ETHUSDT": 1990.0})
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    monkeypatch.setenv("CRYPTO_V3_OBSERVATIONS_DB", str(obs))

    op = CryptoReader(tmp_path / "nope.json").state()["observe_panel"]
    assert op["v3_source"] is True
    assert op["n"] == 2  # BTC + ETH live; other 4 focus symbols are empty slots
    by = {c["symbol"]: c for c in op["by_symbol"]}

    btc = by["BTCUSDT"]
    assert btc["v3_source"] is True and btc["empty_slot"] is False
    assert btc["side"] == "long" and btc["trade_style"] == "swing" and btc["engine"] == "S_BTC"
    assert btc["status"] == "진입 의도 발화"           # leg state → Korean
    assert btc["plan"]["enter1"] == 65000.0 and btc["plan"]["sl"] == 64000.0
    assert btc["plan"]["tp1"] == 67000.0
    assert btc["plan"]["plan_rr"] == 2.0               # (67000-65000)/(65000-64000) 산술
    assert btc["plan"]["has_plan"] is True
    assert btc["enter1"] == 65000.0 and btc["sl"] == 64000.0   # top-level ladder 미러
    assert btc["current"] == 65200.0                   # observations 마크 인용
    assert btc["thesis"] == ["thesis claim", "expected path"]
    assert btc["v3_regime"] == "trend"                 # (strategy_id, side) 전략 셀 조인
    assert btc["held_position"] is True                # 심볼 단위로 확정한 보유(오귀속 방지)
    labels = [r["label"] for r in btc["reason"]]
    assert "closed_bar_data_healthy" in labels
    assert any("오버레이" in x for x in labels)          # market_overlays → 근거 칩
    assert any("이미 보유" in x for x in labels)          # 보유 억제는 symbol 단위 사실

    eth = by["ETHUSDT"]
    assert eth["side"] == "short" and eth["status"] == "트리거 대기"
    assert eth["plan"]["plan_rr"] == 2.0               # short: (2000-1900)/(2050-2000)
    assert eth["v3_regime"] is None                    # 매칭 셀 없음 → 정직하게 None
    assert eth["held_position"] is False               # 미보유 → 억제 칩 없음
    assert not any("이미 보유" in r["label"] for r in eth["reason"])

    # 활성 시나리오 없는 심볼은 정직한 빈 슬롯(날조 금지)
    sol = by["SOLUSDT"]
    assert sol["empty_slot"] is True and sol["status"] == "활성 시나리오 없음"


def test_v3_observe_panel_expired_scenario_flagged_not_hidden(tmp_path, monkeypatch):
    """만료된 활성 시나리오는 활성처럼 숨기지 않고 `scenario_expired`+음수 TTL 로 정직 신고한다.

    대표님 지적(SOL): status='active' 이지만 expires_at 이 이미 지난 도면을 카드가 활성처럼 표기.
    ISO expires_at 을 정확히 파싱해 TTL(만료 몇 분 전)을 계산하고, 만료 여부를 명시적으로 노출한다.
    실 now 에 의존하지 않도록 과거/미래 극단값으로 결정론화한다(2020=만료, 2099=신선).
    """
    db = tmp_path / "runtime.sqlite3"
    obs = tmp_path / "observations.sqlite3"
    _make_v3_runtime(
        db,
        # SOL: 활성이지만 만료된 도면 + 보유 포지션(진입 근거는 소멸했으나 관리 계층이 보유 관장).
        positions=[{"position_id": "scnSOL:leg1:SOLUSDT:long", "symbol": "SOLUSDT",
                    "side": "long", "quantity": 5.0, "average_entry_price": 150.0}],
        scenarios=[
            {"scenario_id": "scnSOL", "candidate_json": _candidate(
                "SOLUSDT", "long", "day", "S_SOL",
                e_ref=150.0, e_lo=149.0, e_hi=151.0, sl=145.0, tp=160.0),
             "created_at": "2020-01-01T00:00:00+00:00",
             "expires_at": "2020-01-01T00:15:00+00:00", "status": "active"},
            {"scenario_id": "scnBTC", "candidate_json": _candidate(
                "BTCUSDT", "long", "swing", "S_BTC",
                e_ref=65000.0, e_lo=64900.0, e_hi=65100.0, sl=64000.0, tp=67000.0),
             "created_at": "2099-01-01T00:00:00+00:00",
             "expires_at": "2099-01-01T00:15:00+00:00", "status": "active"},
        ],
        scenario_legs=[
            {"scenario_id": "scnSOL", "leg_id": "leg1",
             "runtime_json": json.dumps({"state": "intent_emitted"}), "revision": 1},
            {"scenario_id": "scnBTC", "leg_id": "leg1",
             "runtime_json": json.dumps({"state": "waiting"}), "revision": 0},
        ],
    )
    _make_v3_observations(obs, {"SOLUSDT": 148.0, "BTCUSDT": 65050.0})
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    monkeypatch.setenv("CRYPTO_V3_OBSERVATIONS_DB", str(obs))

    op = CryptoReader(tmp_path / "nope.json").state()["observe_panel"]
    by = {c["symbol"]: c for c in op["by_symbol"]}

    sol = by["SOLUSDT"]
    # 만료 정직 신고: 활성 시나리오이지만 TTL 은 음수(만료 지남)이고 만료 플래그가 서 있다.
    assert sol["empty_slot"] is False                  # 활성처럼 숨기지 않음(빈 슬롯으로 감추기 X)
    assert sol["scenario_expired"] is True
    assert sol["ttl_min"] is not None and sol["ttl_min"] < 0   # ISO 파싱 성공(epoch 오파싱 아님)
    assert sol["held_position"] is True                # 보유 중 — 관리 계층 관장 대상

    btc = by["BTCUSDT"]
    # 신선한 도면은 만료 아님 — 만료 심볼과 명확히 구분된다.
    assert btc["scenario_expired"] is False
    assert btc["ttl_min"] is not None and btc["ttl_min"] > 0


def test_v3_observe_panel_missing_runtime_honest_dead_source(tmp_path):
    # autouse fixture 가 env 를 존재하지 않는 tmp 경로로 격리 → 런타임 DB 부재.
    op = CryptoReader(tmp_path / "nope.json").state()["observe_panel"]
    assert op.get("v3_source") is not True             # V3 카드 아님
    assert all(c.get("dead_source") for c in op["by_symbol"])  # 정직한 죽은-소스 폴백


def test_plan_rr_arithmetic():
    from dashboard.crypto_reader import _plan_rr
    assert _plan_rr(100, 90, 130, "long") == 3.0       # risk 10 · reward 30
    assert _plan_rr(100, 110, 70, "short") == 3.0      # risk 10 · reward 30
    assert _plan_rr(100, 110, 130, "long") is None     # sl 위 → risk<=0
    assert _plan_rr(100, 90, 100, "long") is None      # reward<=0
    assert _plan_rr(None, 90, 130, "long") is None     # 비수치
    assert _plan_rr(100, 90, 130, "") is None          # side 미상


# ─── V3 관찰 스냅샷 직독 (observation_snapshots.sqlite3, read-only) ────────────────
# 봇은 매 스캔 tick 전 심볼(degraded 포함)의 관찰 요약을 durable store 에 적재한다. 대시보드는 이를
# 직독해 시나리오 유무와 무관하게 모든 심볼의 시장 스토리(현재가·regime·변동성·매물대)를 인용한다.
# 스키마는 auto_trade.storage.observation_snapshots.SqliteObservationSnapshotStore 를 실확인해 복제.

def _make_v3_obs_snapshots(path, rows):
    """Create an observation_snapshots.sqlite3-shaped DB (real columns) and insert rows."""
    conn = sqlite3.connect(str(path))
    conn.executescript(
        """
        CREATE TABLE observation_snapshots (
            seq INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT NOT NULL, observed_at REAL NOT NULL, captured_at REAL NOT NULL,
            frame_id TEXT NOT NULL, mark_price REAL, data_health TEXT NOT NULL,
            regime TEXT NOT NULL, overlays TEXT NOT NULL, condition_evidence TEXT NOT NULL,
            condition_revision INTEGER NOT NULL, level_book_quality TEXT NOT NULL,
            levels_json TEXT NOT NULL, UNIQUE (symbol, observed_at));
        """
    )
    for r in rows:
        conn.execute(
            "INSERT INTO observation_snapshots (symbol, observed_at, captured_at, frame_id, "
            "mark_price, data_health, regime, overlays, condition_evidence, condition_revision, "
            "level_book_quality, levels_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (r["symbol"], r["observed_at"], r.get("captured_at", r["observed_at"]),
             r.get("frame_id", "f1"), r.get("mark_price"), r.get("data_health", "ok"),
             r.get("regime", "trend"), r.get("overlays", ""),
             r.get("condition_evidence", "[]"), r.get("condition_revision", 0),
             r.get("level_book_quality", "valid"), r.get("levels_json", "{}")),
        )
    conn.commit()
    conn.close()


def _obs_evidence(regime="trend", adx="27.30", hurst="0.610", atr="42.5"):
    return json.dumps([
        f"vol_shock off transition=held atr_pct_percentile={atr} in_band(exit50,enter85]",
        "derivative_dislocation abs_funding=0.00012<enter0.003",
        f"regime={regime} adx={adx} hurst={hurst} bars=200",
    ])


def _obs_levels(mark=100.0):
    return json.dumps({
        "mark_price": mark,
        "supports": [{"price": 98.0, "kind": "vpvr_hvn", "role": "support",
                      "strength": 0.7, "timeframe": "1h"}],
        "resistances": [{"price": 105.0, "kind": "vpvr_hvn", "role": "resistance",
                         "strength": 0.6, "timeframe": "4h"}],
        "nodes": [{"price": 99.5, "kind": "vpvr_poc", "role": "node",
                   "strength": 1.0, "timeframe": "1d"}],
    })


def test_v3_obs_snapshots_missing_db(tmp_path, monkeypatch):
    from dashboard.crypto_reader import (
        _read_v3_observation_snapshots, _v3_obs_snapshots_db_path,
    )
    monkeypatch.setenv("CRYPTO_V3_OBS_SNAPSHOTS_DB", str(tmp_path / "nope.sqlite3"))
    by, reason = _read_v3_observation_snapshots(_v3_obs_snapshots_db_path())
    assert by == {}
    assert reason and "축적 중" in reason  # 조용한 빈칸 아님 — 사유 명시


def test_v3_obs_snapshots_empty_db(tmp_path, monkeypatch):
    from dashboard.crypto_reader import (
        _read_v3_observation_snapshots, _v3_obs_snapshots_db_path,
    )
    db = tmp_path / "observation_snapshots.sqlite3"
    _make_v3_obs_snapshots(db, [])
    monkeypatch.setenv("CRYPTO_V3_OBS_SNAPSHOTS_DB", str(db))
    by, reason = _read_v3_observation_snapshots(_v3_obs_snapshots_db_path())
    assert by == {}
    assert reason and "비어 있음" in reason


def test_v3_obs_snapshots_parse_evidence_and_levels(tmp_path, monkeypatch):
    import time
    from dashboard.crypto_reader import (
        _read_v3_observation_snapshots, _v3_obs_snapshots_db_path,
    )
    now = time.time()
    db = tmp_path / "observation_snapshots.sqlite3"
    _make_v3_obs_snapshots(db, [{
        "symbol": "PEPEUSDT", "observed_at": now, "mark_price": 100.0,
        "regime": "trend", "overlays": "derivative_dislocation",
        "condition_evidence": _obs_evidence(), "condition_revision": 3,
        "level_book_quality": "valid", "levels_json": _obs_levels(),
    }])
    monkeypatch.setenv("CRYPTO_V3_OBS_SNAPSHOTS_DB", str(db))
    by, reason = _read_v3_observation_snapshots(_v3_obs_snapshots_db_path())
    assert reason is None
    s = by["PEPEUSDT"]
    # evidence 문자열에 박힌 값을 verbatim 으로 꺼낸다(재계산 0)
    assert s["atr_pct_percentile"] == 42.5
    assert s["adx"] == 27.3
    assert s["hurst"] == 0.61
    assert s["regime"] == "trend" and s["regime_ko"] == "추세"
    assert s["overlays"] == ["derivative_dislocation"]
    assert s["overlays_ko"] == ["파생 괴리(펀딩)"]
    assert s["vol_shock_on"] is False
    # VPVR 매물대 좌표 인용
    assert s["poc"] == 99.5
    assert s["supports"][0]["price"] == 98.0
    assert s["supports"][0]["timeframe"] == "1h"
    assert s["resistances"][0]["price"] == 105.0
    assert s["level_book_quality_ko"] == "정상"
    assert s["condition_revision"] == 3
    assert s["age_min"] is not None and s["age_min"] >= 0


# ── U14: 근거리 레벨 왕복(생산자 app/scan → levels_json → 리더 crypto_reader) ─────────
# 두 쪽이 같은 키를 쓰는지는 문자열 비교가 아니라 **실제 생산자 출력**으로만 확인할 수 있다 —
# 리더 테스트가 자기 손으로 만든 JSON 을 읽으면 생산자가 키를 바꿔도 영원히 초록이다.


def _near_levels_json(mark=100.0):
    """봇 생산자를 실제로 돌려 만든 levels_json (U12 근거리 파티션 포함)."""
    from datetime import timedelta as _td

    from auto_trade.app.loops.scan_loop import _summarize_levels
    from auto_trade.structure.models import (
        Level, LevelBook, LevelBookQuality, LevelEvidence, LevelKind, LevelProvenance, LevelRole,
    )

    watermark = datetime(2026, 7, 1, 5, 0, tzinfo=timezone.utc)
    level = Level(
        id="BTCUSDT:3m:swing:deadbeefdeadbeef",
        symbol="BTCUSDT",
        role=LevelRole.SUPPORT,
        kind=LevelKind.SWING,
        lo=99.47, mid=99.50, hi=99.52,
        base_strength=0.42, uncertainty=0.025,
        evidence=LevelEvidence(touch_count=5, rejection_count=3),
        provenance=(LevelProvenance(
            source="swing_pivot_cluster", timeframe="3m",
            observed_at=watermark - _td(minutes=6),
            confirmed_at=watermark - _td(minutes=3),
            input_frame_id="frame-near",
        ),),
    )
    book = LevelBook(
        symbol="BTCUSDT", frame_id="frame-near", as_of=watermark, watermark=watermark,
        config_fingerprint="fp", supports=(), resistances=(), nodes=(),
        quality=LevelBookQuality.VALID, near_levels=(level,),
    )
    return json.dumps(_summarize_levels(book, mark))


def test_v3_obs_snapshots_read_the_near_levels_the_bot_actually_wrote(tmp_path, monkeypatch):
    """생산자가 실제로 적은 근거리 파티션을 리더가 그대로 읽는다(키 계약 왕복)."""
    import time
    from dashboard.crypto_reader import (
        _read_v3_observation_snapshots, _v3_obs_snapshots_db_path,
    )
    db = tmp_path / "observation_snapshots.sqlite3"
    _make_v3_obs_snapshots(db, [{
        "symbol": "BTCUSDT", "observed_at": time.time(), "mark_price": 100.0,
        "condition_evidence": _obs_evidence(), "levels_json": _near_levels_json(),
    }])
    monkeypatch.setenv("CRYPTO_V3_OBS_SNAPSHOTS_DB", str(db))
    by, _ = _read_v3_observation_snapshots(_v3_obs_snapshots_db_path())
    near = by["BTCUSDT"]["near_levels"]

    assert near["recorded"] is True and near["reason"] is None and near["truncated"] == 0
    row = near["levels"][0]
    assert row["id"] == "BTCUSDT:3m:swing:deadbeefdeadbeef"
    assert (row["low"], row["price"], row["high"]) == (99.47, 99.50, 99.52)
    assert row["role"] == "support" and row["role_ko"] == "지지"
    assert row["timeframe"] == "3m"
    # 게이트가 세는 증거 — 되돌림 수가 여기서 사라지면 "버틴 자리"라는 판독을 재구성할 수 없다.
    assert (row["touch_count"], row["rejection_count"]) == (5, 3)
    assert row["confirmed_at"] == datetime(2026, 7, 1, 4, 57, tzinfo=timezone.utc).timestamp()


def test_v3_obs_snapshots_tell_unrecorded_apart_from_empty_and_from_failure(tmp_path, monkeypatch):
    """구 행('미기록')·빈 판독('없음')·레벨북 실패는 **서로 다른 사실**이라 섞이지 않는다."""
    import time
    from dashboard.crypto_reader import (
        _read_v3_observation_snapshots, _v3_obs_snapshots_db_path,
    )
    now = time.time()
    db = tmp_path / "observation_snapshots.sqlite3"
    _make_v3_obs_snapshots(db, [
        # ① U14 이전 적재분 — 근거리 키 자체가 없다.
        {"symbol": "OLDUSDT", "observed_at": now, "mark_price": 100.0,
         "condition_evidence": _obs_evidence(), "levels_json": _obs_levels()},
        # ② 관측됨 · 실제 0 건.
        {"symbol": "EMPTYUSDT", "observed_at": now, "mark_price": 100.0,
         "condition_evidence": _obs_evidence(),
         "levels_json": json.dumps({"mark_price": 100.0, "supports": [], "resistances": [],
                                    "nodes": [], "structure_abstained_timeframes": [],
                                    "near_levels": [], "near_levels_truncated": 0})},
        # ③ 레벨북 자체가 실패한 프레임(생산자 fail-soft 분기).
        {"symbol": "BROKENUSDT", "observed_at": now, "mark_price": 100.0,
         "condition_evidence": _obs_evidence(),
         "levels_json": json.dumps({"mark_price": 100.0, "supports": [], "resistances": [],
                                    "nodes": [], "structure_abstained_timeframes": [],
                                    "error": "level_build_failed:ValueError"})},
    ])
    monkeypatch.setenv("CRYPTO_V3_OBS_SNAPSHOTS_DB", str(db))
    by, _ = _read_v3_observation_snapshots(_v3_obs_snapshots_db_path())

    old = by["OLDUSDT"]["near_levels"]
    assert old["recorded"] is False and old["levels"] == [] and "기록되지 않" in old["reason"]

    empty = by["EMPTYUSDT"]["near_levels"]
    assert empty["recorded"] is True and empty["levels"] == []
    assert "실제 0건" in empty["reason"]

    broken = by["BROKENUSDT"]["near_levels"]
    assert broken["recorded"] is False and "level_build_failed:ValueError" in broken["reason"]
    # 실패 행은 '구 행'으로 읽히면 안 된다 — 두 사유 문자열이 달라야 화면이 거짓말하지 않는다.
    assert broken["reason"] != old["reason"]


def test_v3_obs_snapshots_null_mark_degraded_still_present(tmp_path, monkeypatch):
    """degraded 심볼(mark None)도 행이 있어 관찰면이 비지 않는다(store 계약)."""
    import time
    from dashboard.crypto_reader import (
        _read_v3_observation_snapshots, _v3_obs_snapshots_db_path,
    )
    db = tmp_path / "observation_snapshots.sqlite3"
    _make_v3_obs_snapshots(db, [{
        "symbol": "SHIBUSDT", "observed_at": time.time(), "mark_price": None,
        "data_health": "mark STALE", "regime": "unknown", "overlays": "",
        "condition_evidence": json.dumps(["vol_shock coverage=insufficient_sample(need>=20_prior)"]),
        "level_book_quality": "degraded", "levels_json": "{}",
    }])
    monkeypatch.setenv("CRYPTO_V3_OBS_SNAPSHOTS_DB", str(db))
    by, _ = _read_v3_observation_snapshots(_v3_obs_snapshots_db_path())
    s = by["SHIBUSDT"]
    assert s["mark_price"] is None            # 지어내지 않음
    assert s["atr_pct_percentile"] is None    # 표본 부족 → None(정직)
    assert s["regime_ko"] == "미상"
    assert s["level_book_quality_ko"] == "저하"


def test_v3_observe_panel_covers_non_focus_observed_symbol(tmp_path, monkeypatch):
    """관찰된 non-focus 알트(개잡코인)도 카드 유니버스에 1카드로 들어간다(대표님 요구)."""
    import time
    from dashboard.crypto_reader import _v3_observe_panel
    obs_db = tmp_path / "observation_snapshots.sqlite3"
    _make_v3_obs_snapshots(obs_db, [
        {"symbol": "BTCUSDT", "observed_at": time.time(), "mark_price": 68000.0,
         "regime": "range", "overlays": "", "condition_evidence": _obs_evidence(regime="range"),
         "level_book_quality": "valid", "levels_json": _obs_levels(mark=68000.0)},
        {"symbol": "PEPEUSDT", "observed_at": time.time(), "mark_price": 0.000012,
         "regime": "trend", "overlays": "vol_shock",
         "condition_evidence": _obs_evidence(), "level_book_quality": "valid",
         "levels_json": _obs_levels(mark=0.000012)},
    ])
    monkeypatch.setenv("CRYPTO_V3_OBS_SNAPSHOTS_DB", str(obs_db))
    # runtime DB 미존재(시나리오 0) — 관찰만으로 카드가 채워져야 한다.
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(tmp_path / "no_runtime.sqlite3"))
    monkeypatch.setenv("CRYPTO_V3_OBSERVATIONS_DB", str(tmp_path / "no_flow.sqlite3"))
    panel = _v3_observe_panel()
    assert panel is not None
    assert "PEPEUSDT" in panel["card_order"]      # non-focus 알트 카드 포함
    assert "PEPEUSDT" in panel["observed_symbols"]
    pepe = next(c for c in panel["by_symbol"] if c["symbol"] == "PEPEUSDT")
    assert pepe["empty_slot"] is True              # 시나리오 없음
    assert pepe["observation"] is not None         # 그래도 관찰 스토리는 있다
    assert pepe["observation"]["regime_ko"] == "추세"
    assert pepe["current"] == 0.000012             # 관찰 마크로 현재가 채움
    btc = next(c for c in panel["by_symbol"] if c["symbol"] == "BTCUSDT")
    assert btc["observation"]["regime_ko"] == "횡보"


def test_v3_observe_panel_none_when_no_obs_and_no_runtime(tmp_path, monkeypatch):
    """관찰·시나리오 둘 다 없으면 None → 호출측이 죽은-소스로 폴백."""
    from dashboard.crypto_reader import _v3_observe_panel
    monkeypatch.setenv("CRYPTO_V3_OBS_SNAPSHOTS_DB", str(tmp_path / "no_obs.sqlite3"))
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(tmp_path / "no_runtime.sqlite3"))
    assert _v3_observe_panel() is None


# ─── 시장 브리핑(market_brief/desk_brief) V3 macro 직독 재배선 ──────────────────
# 근본(§3-N①): 미장 Stage 1 이 라이브 축적 중인데 브리핑이 죽은 V2 export(crypto_dashboard.v2)를
# 소스로 잡아 "V2 폐기 소스 없음"만 표기했다. 이 블록은 macro_observations.sqlite3 직독으로 실데이터를
# 채우고, 부재/빈/손상 store 는 fail-soft(축적 중/기록 없음/읽기 실패)로 정직 표기함을 잠근다.

def _make_v3_macro(db_path, rows):
    """Build a macro_observations.sqlite3 matching infra/macro_observations.py 스키마 + insert rows.

    ``rows`` = list of dicts with keys observed_at/kind/symbol/value/change_pct/prev_close/
    event_time/session_state/freshness (missing → None/default).
    """
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        CREATE TABLE macro_observations (
            seq INTEGER PRIMARY KEY AUTOINCREMENT,
            observed_at REAL NOT NULL, kind TEXT NOT NULL, symbol TEXT NOT NULL,
            value REAL, change_pct REAL, prev_close REAL, event_time REAL,
            session_state TEXT NOT NULL, freshness TEXT NOT NULL,
            UNIQUE (kind, symbol, observed_at)
        )
        """
    )
    for r in rows:
        conn.execute(
            "INSERT INTO macro_observations (observed_at, kind, symbol, value, change_pct, "
            "prev_close, event_time, session_state, freshness) VALUES (?,?,?,?,?,?,?,?,?)",
            (r["observed_at"], r["kind"], r["symbol"], r.get("value"), r.get("change_pct"),
             r.get("prev_close"), r.get("event_time"), r.get("session_state", "CLOSED_OVERNIGHT"),
             r.get("freshness", "SESSION_CLOSED")),
        )
    conn.commit()
    conn.close()


def _macro_row(kind, symbol, value, change_pct=None, obs=1_800_000_000.0,
               session_state="CLOSED_OVERNIGHT", freshness="SESSION_CLOSED"):
    return {"observed_at": obs, "kind": kind, "symbol": symbol, "value": value,
            "change_pct": change_pct, "prev_close": None, "event_time": obs,
            "session_state": session_state, "freshness": freshness}


def test_market_brief_missing_store_honest_not_dead_v2(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_V3_MACRO_DB", str(tmp_path / "macro_observations.sqlite3"))
    mb = CryptoReader(tmp_path / "x.json").state()["market_brief"]
    assert mb["us_indices"] is None
    # 능동 '축적 중' 사유이지, 죽은 V2 문구가 아니다.
    assert "축적" in mb["blank_reason"]
    assert "V2 export" not in mb["blank_reason"] and "폐기" not in mb["blank_reason"]


def test_market_brief_fills_real_data_verbatim(tmp_path, monkeypatch):
    db = tmp_path / "macro_observations.sqlite3"
    _make_v3_macro(db, [
        _macro_row("etf", "SPY", 742.09, -0.1614, session_state="CLOSED_OVERNIGHT"),
        _macro_row("etf", "QQQ", 696.06, 0.105),
        _macro_row("etf", "UUP", 28.39, 0.2118),
        _macro_row("etf", "TLT", 83.89, -0.7454),
        _macro_row("etf", "VIXY", 21.23, -1.94, freshness="FRESH"),
        _macro_row("fred", "VIXCLS", 18.77, None, freshness="FRESH"),
        _macro_row("fred", "DGS10", 4.55, None, freshness="FRESH"),
    ])
    monkeypatch.setenv("CRYPTO_V3_MACRO_DB", str(db))
    mb = CryptoReader(tmp_path / "x.json").state()["market_brief"]
    us = mb["us_indices"]
    assert us is not None
    # 봇 관측값 그대로(재판정·재계산 없음).
    assert us["nasdaq_price"] == 696.06 and us["nasdaq_change_pct"] == 0.105       # QQQ
    assert us["sp500_price"] == 742.09 and us["sp500_change_pct"] == -0.1614       # SPY
    assert us["vix_level"] == 18.77 and us["vix_change_pct"] == -1.94              # VIXCLS level / VIXY change
    assert us["dollar_index_change_pct"] == 0.2118                                 # UUP
    assert us["ten_year_yield_level"] == 4.55 and us["ten_year_yield_change_bps"] is None  # DGS10 level only
    assert us["tlt_change_pct"] == -0.7454
    assert us["market_session"] == "CLOSED_OVERNIGHT"                              # raw UsSessionState
    assert us["freshness"]["VIXY"] == "FRESH" and us["freshness"]["SPY"] == "SESSION_CLOSED"
    assert mb["generated_at_utc"] is not None
    assert mb["blank_reason"] is None


def test_market_brief_contract_frontend_keys_present(tmp_path, monkeypatch):
    """§3-N① 계약 테스트 — 프론트 paintBrief 가 읽는 us_indices 키가 실제 생산되는가."""
    db = tmp_path / "macro_observations.sqlite3"
    _make_v3_macro(db, [_macro_row("etf", "SPY", 700.0, 0.5), _macro_row("fred", "DGS10", 4.5)])
    monkeypatch.setenv("CRYPTO_V3_MACRO_DB", str(db))
    us = CryptoReader(tmp_path / "x.json").state()["market_brief"]["us_indices"]
    for key in ("nasdaq_change_pct", "nasdaq_price", "sp500_change_pct", "sp500_price",
                "vix_level", "vix_change_pct", "dollar_index_change_pct",
                "ten_year_yield_level", "tlt_change_pct", "tlt_price", "market_session", "freshness"):
        assert key in us, f"frontend-consumed key missing: {key}"


def test_market_brief_empty_store_fail_soft(tmp_path, monkeypatch):
    db = tmp_path / "macro_observations.sqlite3"
    _make_v3_macro(db, [])
    monkeypatch.setenv("CRYPTO_V3_MACRO_DB", str(db))
    mb = CryptoReader(tmp_path / "x.json").state()["market_brief"]
    assert mb["us_indices"] is None and "기록 없음" in mb["blank_reason"]


def test_market_brief_corrupt_store_fail_soft(tmp_path, monkeypatch):
    db = tmp_path / "macro_observations.sqlite3"
    db.write_text("not a sqlite file", encoding="utf-8")
    monkeypatch.setenv("CRYPTO_V3_MACRO_DB", str(db))
    mb = CryptoReader(tmp_path / "x.json").state()["market_brief"]  # must not raise
    assert mb["us_indices"] is None and "읽기 실패" in mb["blank_reason"]


def test_market_brief_read_only_no_write(tmp_path, monkeypatch):
    db = tmp_path / "macro_observations.sqlite3"
    _make_v3_macro(db, [_macro_row("etf", "SPY", 742.0, -0.1)])
    monkeypatch.setenv("CRYPTO_V3_MACRO_DB", str(db))
    before = db.read_bytes()
    CryptoReader(tmp_path / "x.json").state()
    assert db.read_bytes() == before
    assert not (tmp_path / "macro_observations.sqlite3-wal").exists()


def test_desk_brief_honest_not_dead_v2(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_V3_MACRO_DB", str(tmp_path / "macro_observations.sqlite3"))
    st = CryptoReader(tmp_path / "x.json").state()
    dbf = st["desk_brief"]
    assert dbf["market_thesis"] is None
    # 생산자(ollama_desk_brief)가 배선된 뒤이므로 "미생성 — 생산자 실행 대기"(관측 해석 전용) 표기.
    assert "생산자" in dbf["blank_reason"] and "매매 미사용" in dbf["blank_reason"]
    assert "V2 export" not in dbf["blank_reason"]
    # 뉴스·방향성도 죽은 V2 문구가 아니라 정직한 미관측/설계 사실.
    # 뉴스는 2026-07-22 에 생산자가 배선되어 실제 스토어를 직독한다 — 스토어가 아직 없는 이 픽스처에서는
    # "후속 배선 예정" 이 아니라 **축적 대기** 사유가 나와야 한다(죽은 소스 문구는 여전히 금지).
    news_reason = st["news"]["blank_reason"]
    assert "스토어" in news_reason and "V2" not in news_reason
    assert st["news"]["items"] == []
    assert "setup 주도" in st["daily_bias"]["blank_reason"]


# ─── 매매 복기(청산 사후분석) — 봇 값 인용 + 산술만, exit-regret verdict 는 exit_reviews 직독 ──
# 재료 = 관리 판정 저널(learning.sqlite3 manage_decisions: 종결 situation·MFE·억눌린 대안) +
# effect store(runtime.sqlite3 shadow_account_fills: 실현 net-R·청산가) + 도면(scenarios) + 봇
# exit-regret verdict(learning.sqlite3 exit_reviews: good/regret/보류·markout, M9-c 라이브 배선).
# 대시보드는 봇이 기록·계산한 값만 인용한다(봇 사고의 거울) — verdict 미성숙 청산은 "판정 대기".

_REVIEW_CAND = json.dumps({
    "strategy_id": "S", "blueprint_id": "BP",
    "legs": [{"leg_id": "leg1", "role": "primary", "allocation_frac": 1.0,
              "band": {"low": 99.0, "high": 101.0, "reference": 100.0}}],
    "invalidation": {"boundary": 95.0, "observation_rule": "close<95", "anchor_id": "sw_low"},
    "payoff": {"targets": [{"target_id": "TP1", "exit_frac": 1.0, "anchor_id": "vpvr",
                            "band": {"low": 104.0, "high": 106.0, "reference": 105.0}}]},
})


def _seed_review_runtime(db):
    """LONG 포지션 1건 전량청산(단일 exit) — 실현 0.5R·MFE 2.5R·도면 TP1 105·청산가 110(도달)."""
    pid = "sc1:leg1:BTCUSDT:long"
    _make_v3_runtime(
        db,
        state={"seed_equity": 10000.0, "cash_balance": 10100.0, "realized_pnl": 100.0,
               "fees_paid": 0.0, "utc_day": "2026-07-20"},
        fills=[
            {"position_id": pid, "action": "entry", "side": "long", "quantity": 1.0,
             "price": 100.0, "realized_pnl": 0.0, "observed_at": "2026-07-20T01:00:00+00:00",
             "initial_risk_cash": 200.0},
            {"position_id": pid, "action": "reduce", "side": "long", "quantity": 1.0,
             "price": 110.0, "realized_pnl": 100.0, "net_pnl": 100.0, "net_r": 0.5,
             "observed_at": "2026-07-20T03:00:00+00:00", "initial_risk_cash": 200.0},
        ],
        scenarios=[{"scenario_id": "sc1", "candidate_json": _REVIEW_CAND}],
    )
    return pid


def test_v3_account_exit_review_quotes_bot_values(tmp_path, monkeypatch):
    db = tmp_path / "runtime.sqlite3"
    pid = _seed_review_runtime(db)
    jrnl = tmp_path / "learning.sqlite3"
    _make_v3_journal(jrnl, [
        _v3_record("d1", pid, "2026-07-20T01:30:00+00:00", "TREND_ALIVE", "HOLD",
                   reason="hold", favorable_r=1.8, max_favorable_r=2.0),
        _v3_record("d2", pid, "2026-07-20T03:00:00+00:00", "TP1_REACHED", "REDUCE",
                   route="RISK_REDUCING", reason="tp1 partial", favorable_r=2.4,
                   max_favorable_r=2.5, suppressed=["REGIME_TRANSITION"]),
    ])
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    monkeypatch.setenv("CRYPTO_V3_LEARNING_DB", str(jrnl))
    a = CryptoReader(tmp_path / "x.json").v3_account()
    assert a["available"] is True
    ex = [e for e in a["exits"] if not e.get("is_dust")]
    assert len(ex) == 1
    rv = ex[0]["review"]
    assert rv["available"] is True
    # 종결 판정 = 마지막 elected 결정(REDUCE @ TP1_REACHED) 원문 인용
    assert rv["terminal_situation"] == "TP1_REACHED"
    assert rv["terminal_reason"] == "tp1 partial"
    assert rv["terminal_route"] == "RISK_REDUCING"
    assert rv["decision_count"] == 2
    # MFE = 레코드 max(2.0, 2.5) = 2.5 (봇 값)
    assert rv["mfe_r"] == 2.5
    # 실현 net-R = Σnet_pnl / Σinitial_risk_cash = 100/200 = 0.5 (봇 net-R 공식)
    assert rv["realized_net_r"] == 0.5
    # Historical R diagnostic stays separate from an unobserved cash-path ratio.
    assert rv["capture_ratio"] is None
    assert abs(rv["legacy_capture_ratio"] - 0.2) < 1e-9
    assert rv["capture_coverage"] == "decision_sampled_r_only"
    assert "미측정" in rv["capture_note"]
    assert rv["has_add"] is False
    # 억눌린 대안(distinct)
    assert rv["suppressed_unique"] == ["REGIME_TRANSITION"]
    # 계획 대비: 도면 TP1 = 105, 청산가 110 → 도달(LONG)
    assert rv["reached_tp"] is True
    assert rv["design_sl"] == 95.0
    assert any(t.get("price") == 105.0 for t in rv["design_targets"])
    # exit_reviews 행이 없으면(verdict 미성숙) verdict None + "판정 대기" 정직 표기
    assert rv["verdict"] is None
    assert "판정 대기" in rv["regret_status"]
    # review_meta 도 정직 표기(exit_reviews 테이블 미생성 → verdicts_available False)
    assert a["review_meta"]["reviews_available"] is True
    assert a["review_meta"]["verdicts_available"] is False
    assert a["review_meta"]["verdict_count"] == 0
    assert "판정 대기" in a["review_meta"]["regret_status"]


@pytest.mark.parametrize("visibility,ratio", [("2026-07-21T00:00:00+00:00", .6),
                                             (None, None),
                                             ("2099-07-21T00:00:00+00:00", None)])
def test_v3_account_quotes_visible_cash_path_without_rewriting_r_diagnostics(
    tmp_path, monkeypatch, visibility, ratio,
):
    db = tmp_path / "runtime.sqlite3"
    pid = _seed_review_runtime(db)
    learning = tmp_path / "learning.sqlite3"
    _make_v3_journal(learning, [
        _v3_record("d1", pid, "2026-07-20T01:30:00+00:00", "TREND_ALIVE", "HOLD",
                   favorable_r=1.8, max_favorable_r=2.5),
    ])
    fields = dict(
        position_id=pid, capture_metric_version="cash_capture.v2", capture_status="available",
        capture_basis="position_lifecycle_net_cash_quote", capture_coverage="sample_grid_complete",
        capture_reason="reconciled_sample_grid", capture_terminal_net_pnl=30., capture_ratio=.6,
        capture_peak_net_pnl=50., capture_path_basis="observed_book_taker_samples",
        capture_knowledge_basis="reconciled_as_of", capture_sample_count=2,
        capture_expected_sample_count=2, capture_max_gap_seconds=300.,
        capture_source_digest="b" * 64, capture_quote_asset="USDT",
    )
    with sqlite3.connect(learning) as con:
        con.execute("CREATE TABLE exit_reviews (position_id TEXT, reviewed_at TEXT, visible_at TEXT, "
                    "payload_json TEXT, verdict TEXT, regret_kind TEXT, markout_final_r REAL)")
        con.execute("INSERT INTO exit_reviews VALUES (?,?,?,?,?,?,?)", (
            pid, "2026-07-21T00:00:00+00:00", visibility, json.dumps(fields), "good", "captured", .1))
    con.close()
    before = learning.read_bytes()
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    monkeypatch.setenv("CRYPTO_V3_LEARNING_DB", str(learning))
    review = CryptoReader(tmp_path / "x.json").v3_account()["exits"][0]["review"]
    assert review["capture_ratio"] == ratio
    assert review["legacy_capture_ratio"] == pytest.approx(.2)
    assert review["realized_net_r"] == .5
    if ratio is not None:
        assert review["capture_coverage"] == "sample_grid_complete"
        assert "관측 사이 최대값은 미확인" in review["capture_note"]
    assert learning.read_bytes() == before


def test_v3_account_exit_review_missing_journal_honest(tmp_path, monkeypatch):
    """관리 판정 저널(learning.sqlite3) 부재 → 복기 재료 없음(정직) · 계정 패널은 죽지 않는다."""
    db = tmp_path / "runtime.sqlite3"
    _seed_review_runtime(db)
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    monkeypatch.setenv("CRYPTO_V3_LEARNING_DB", str(tmp_path / "nope_learning.sqlite3"))
    a = CryptoReader(tmp_path / "x.json").v3_account()
    assert a["available"] is True
    ex = [e for e in a["exits"] if not e.get("is_dust")]
    rv = ex[0]["review"]
    assert rv["available"] is False
    assert rv["reason"] and "learning.sqlite3" in rv["reason"]
    # verdict 도 미성숙(파일 자체 부재) → None + "판정 대기" 정직 표기
    assert rv["verdict"] is None
    assert "판정 대기" in rv["regret_status"]
    assert a["review_meta"]["reviews_available"] is False
    assert a["review_meta"]["verdicts_available"] is False


def test_v3_account_exit_review_add_suppresses_capture(tmp_path, monkeypatch):
    """ADD 포함 포지션 → MFE(진입R)와 실현(블렌드R) 단위 상이 → 캡처율 미산출(정직 사유)."""
    pid = "sc1:leg1:BTCUSDT:long"
    db = tmp_path / "runtime.sqlite3"
    _make_v3_runtime(
        db,
        state={"seed_equity": 10000.0, "cash_balance": 10050.0, "realized_pnl": 50.0,
               "fees_paid": 0.0, "utc_day": "2026-07-20"},
        fills=[
            {"position_id": pid, "action": "entry", "side": "long", "quantity": 1.0,
             "price": 100.0, "observed_at": "2026-07-20T01:00:00+00:00", "initial_risk_cash": 200.0},
            {"position_id": pid, "action": "add", "side": "long", "quantity": 1.0,
             "price": 98.0, "observed_at": "2026-07-20T01:30:00+00:00", "initial_risk_cash": 200.0},
            {"position_id": pid, "action": "reduce", "side": "long", "quantity": 2.0,
             "price": 105.0, "realized_pnl": 50.0, "net_pnl": 50.0, "net_r": 0.125,
             "observed_at": "2026-07-20T03:00:00+00:00", "initial_risk_cash": 400.0},
        ],
        scenarios=[{"scenario_id": "sc1", "candidate_json": _REVIEW_CAND}],
    )
    jrnl = tmp_path / "learning.sqlite3"
    _make_v3_journal(jrnl, [
        _v3_record("d1", pid, "2026-07-20T03:00:00+00:00", "TP1_REACHED", "REDUCE",
                   route="RISK_REDUCING", reason="tp", max_favorable_r=1.5),
    ])
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    monkeypatch.setenv("CRYPTO_V3_LEARNING_DB", str(jrnl))
    a = CryptoReader(tmp_path / "x.json").v3_account()
    ex = [e for e in a["exits"] if not e.get("is_dust")]
    rv = ex[0]["review"]
    assert rv["has_add"] is True
    assert rv["capture_ratio"] is None
    assert "ADD 포함" in rv["capture_note"]
    # 실현 net-R 자체는 산출됨(50/400 = 0.125)
    assert abs(rv["realized_net_r"] - 0.125) < 1e-9


# ─── 봇 exit-regret verdict 소비(exit_reviews 직독 · 봇 판정 인용, 재판정 0) ──────────────
# M9-c 봇 배선: 청산마다 verdict(good/regret/unevaluable)를 learning.sqlite3 exit_reviews 에 durable
# 영속. 대시보드는 그 verdict + markout_final_r 를 그대로 인용하고, 저표본(horizon<6)은 잠정으로
# 정직 구분한다(완전 6-bar 와 동일 취급 금지). 아래 테스트는 스키마-정확한 exit_reviews(실컬럼)로
# 못 박는다 — good/regret/unevaluable, 저표본 신뢰도, verdict 없음 fail-soft, read-only.

def _make_exit_reviews(path, rows):
    """learning.sqlite3-shaped ``exit_reviews`` 테이블(실컬럼) 생성 + 행 삽입(auto_trade import 없음).

    스키마 = ``auto_trade.research.learn.exit_review.SqliteExitReviewStore._initialize`` 실측: 컬럼
    verdict/regret_kind/realized_net_r/markout_final_r + payload_json(그 안에 markout_horizon_bars·
    markout_evaluable·reason). reviewed_at 은 전용 컬럼(payload 에 없음 — conflict 키 제외).
    """
    conn = sqlite3.connect(str(path))
    conn.execute(
        "CREATE TABLE IF NOT EXISTS exit_reviews (position_id TEXT PRIMARY KEY, symbol TEXT NOT NULL, "
        "closed_at TEXT NOT NULL, reviewed_at TEXT NOT NULL, verdict TEXT NOT NULL, "
        "regret_kind TEXT NOT NULL, realized_net_r REAL, markout_final_r REAL, payload_json TEXT NOT NULL)"
    )
    for r in rows:
        payload = {
            "markout_horizon_bars": r.get("markout_horizon_bars", 240),
            "markout_evaluable": r.get("markout_evaluable", True),
            "reason": r.get("reason", "classified from net-R x markout"),
        }
        conn.execute(
            "INSERT INTO exit_reviews (position_id, symbol, closed_at, reviewed_at, verdict, "
            "regret_kind, realized_net_r, markout_final_r, payload_json) VALUES (?,?,?,?,?,?,?,?,?)",
            (r["position_id"], r.get("symbol", "BTCUSDT"),
             r.get("closed_at", "2026-07-20T03:00:00+00:00"),
             r.get("reviewed_at", "2026-07-20T03:30:00+00:00"),
             r["verdict"], r["regret_kind"], r.get("realized_net_r"),
             r.get("markout_final_r"), json.dumps(payload)),
        )
    conn.commit()
    conn.close()


def test_exit_verdict_good_full_horizon_quoted(tmp_path, monkeypatch):
    """good verdict(만기 관측 확정) → 봇 판정·markout 그대로 인용 + '잘한 매매' 라벨 + markout_full.

    horizon 은 2026-07-22 에 6 마크(~3분) -> 240 마크(~2시간)로 넓혔다. 6 마크짜리 관측을
    "확정"이라 부르던 것이 대표님 지적("팔고나서 몇분 찔금 관찰")의 핵심이었다.
    """
    db = tmp_path / "runtime.sqlite3"
    pid = _seed_review_runtime(db)
    jrnl = tmp_path / "learning.sqlite3"
    _make_v3_journal(jrnl, [
        _v3_record("d1", pid, "2026-07-20T03:00:00+00:00", "TP1_REACHED", "REDUCE",
                   route="RISK_REDUCING", reason="tp", max_favorable_r=2.5),
    ])
    _make_exit_reviews(jrnl, [
        {"position_id": pid, "verdict": "good", "regret_kind": "captured",
         "realized_net_r": 0.5, "markout_final_r": 0.10, "markout_horizon_bars": 240},
    ])
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    monkeypatch.setenv("CRYPTO_V3_LEARNING_DB", str(jrnl))
    a = CryptoReader(tmp_path / "x.json").v3_account()
    rv = [e for e in a["exits"] if not e.get("is_dust")][0]["review"]
    vd = rv["verdict"]
    assert vd is not None
    assert vd["verdict"] == "good" and vd["verdict_label"] == "잘한 매매"
    assert vd["verdict_class"] == "good"
    assert vd["regret_kind"] == "captured" and "거의 다 먹음" in vd["regret_label"]
    assert vd["markout_final_r"] == 0.10 and vd["markout_horizon_bars"] == 240
    assert vd["markout_full"] is True and vd["confidence_label"] == "확정(240-bar)"
    assert a["review_meta"]["verdicts_available"] is True
    assert a["review_meta"]["verdict_count"] == 1


def test_exit_verdict_regret_missed_runner_markout(tmp_path, monkeypatch):
    """regret(MISSED_RUNNER) → '아쉬운 부분'(warn) + 청산 후 얼마나 더 갔나(markout_final_r) 인용."""
    db = tmp_path / "runtime.sqlite3"
    pid = _seed_review_runtime(db)
    jrnl = tmp_path / "learning.sqlite3"
    _make_exit_reviews(jrnl, [
        {"position_id": pid, "verdict": "regret", "regret_kind": "missed_runner",
         "realized_net_r": 0.5, "markout_final_r": 1.85, "markout_horizon_bars": 240},
    ])
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    monkeypatch.setenv("CRYPTO_V3_LEARNING_DB", str(jrnl))
    a = CryptoReader(tmp_path / "x.json").v3_account()
    rv = [e for e in a["exits"] if not e.get("is_dust")][0]["review"]
    vd = rv["verdict"]
    assert vd["verdict"] == "regret" and vd["verdict_label"] == "아쉬운 부분"
    assert vd["verdict_class"] == "warn"
    assert "더 갈 수 있었음" in vd["regret_label"]
    assert vd["markout_final_r"] == 1.85 and vd["markout_full"] is True
    # verdict 만 있고 관리결정 저널이 없어도 카드는 살아있다(verdict 숨기지 않음 §3-N).
    assert rv["available"] is False and rv["verdict"] is not None


def test_exit_verdict_unevaluable_labeled(tmp_path, monkeypatch):
    """unevaluable(markout/net-R 부족) → '판정 보류'(muted) + confidence 'markout 부족'."""
    db = tmp_path / "runtime.sqlite3"
    pid = _seed_review_runtime(db)
    jrnl = tmp_path / "learning.sqlite3"
    _make_exit_reviews(jrnl, [
        {"position_id": pid, "verdict": "unevaluable", "regret_kind": "unevaluable",
         "realized_net_r": None, "markout_final_r": None,
         "markout_horizon_bars": 0, "markout_evaluable": False},
    ])
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    monkeypatch.setenv("CRYPTO_V3_LEARNING_DB", str(jrnl))
    a = CryptoReader(tmp_path / "x.json").v3_account()
    vd = [e for e in a["exits"] if not e.get("is_dust")][0]["review"]["verdict"]
    assert vd["verdict"] == "unevaluable" and vd["verdict_label"] == "판정 보류"
    assert vd["verdict_class"] == "muted"
    assert vd["markout_evaluable"] is False and vd["markout_full"] is False
    assert vd["confidence_label"] == "markout 부족"
    assert vd["markout_final_r"] is None


def test_exit_verdict_low_sample_is_tentative(tmp_path, monkeypatch):
    """저표본(horizon 3<6, wait-deadline 조기발화) → 잠정 표기(완전 6-bar 와 구분 · quant S2)."""
    db = tmp_path / "runtime.sqlite3"
    pid = _seed_review_runtime(db)
    jrnl = tmp_path / "learning.sqlite3"
    _make_exit_reviews(jrnl, [
        {"position_id": pid, "verdict": "good", "regret_kind": "correct_invalidation",
         "realized_net_r": -0.4, "markout_final_r": -0.9, "markout_horizon_bars": 3},
    ])
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    monkeypatch.setenv("CRYPTO_V3_LEARNING_DB", str(jrnl))
    a = CryptoReader(tmp_path / "x.json").v3_account()
    vd = [e for e in a["exits"] if not e.get("is_dust")][0]["review"]["verdict"]
    assert vd["markout_horizon_bars"] == 3
    assert vd["markout_full"] is False               # 6-bar 와 동일 취급 안 함
    assert vd["confidence_label"] == "잠정(3-bar)"


def test_exit_verdict_absent_pending_fail_soft(tmp_path, monkeypatch):
    """exit_reviews 행 없음(다른 pid 만 존재) → 해당 청산 verdict None + '판정 대기'(조용한 폴백 아님)."""
    db = tmp_path / "runtime.sqlite3"
    pid = _seed_review_runtime(db)
    jrnl = tmp_path / "learning.sqlite3"
    _make_exit_reviews(jrnl, [
        {"position_id": "other:leg1:ETHUSDT:long", "verdict": "good", "regret_kind": "captured",
         "markout_final_r": 0.1},
    ])
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    monkeypatch.setenv("CRYPTO_V3_LEARNING_DB", str(jrnl))
    a = CryptoReader(tmp_path / "x.json").v3_account()
    rv = [e for e in a["exits"] if not e.get("is_dust")][0]["review"]
    assert rv["verdict"] is None                     # 이 pid 는 verdict 미성숙
    assert "판정 대기" in rv["regret_status"]
    # 테이블 자체는 읽혔으므로 verdicts_available True(다른 pid 는 성숙) — 정직
    assert a["review_meta"]["verdicts_available"] is True


def test_exit_verdict_reader_read_only_no_write(tmp_path, monkeypatch):
    """exit_reviews 직독은 mode=ro — DB byte-identical + WAL sidecar 미생성(라이브 오염 0)."""
    db = tmp_path / "runtime.sqlite3"
    pid = _seed_review_runtime(db)
    jrnl = tmp_path / "learning.sqlite3"
    _make_exit_reviews(jrnl, [
        {"position_id": pid, "verdict": "good", "regret_kind": "captured", "markout_final_r": 0.1},
    ])
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    monkeypatch.setenv("CRYPTO_V3_LEARNING_DB", str(jrnl))
    before = jrnl.read_bytes()
    CryptoReader(tmp_path / "x.json").v3_account()
    assert jrnl.read_bytes() == before
    assert not (tmp_path / "learning.sqlite3-wal").exists()


# ─── 일일 종합 복기(daily review) — 그날 성적·놓친 것·반복 패턴, 봇 데이터 집계·산술만 ──────────
# 대표님 요구: "매매 복기를 매일 종합 — 그날 뭐 걸렀는데 놓친 종목·타이밍까지 복기해 다음날 보완."
# 실소스(2026-07-21 실측): 성적=exit_reviews closed_at KST 일 슬라이스, 진입=shadow_account_fills,
# 놓친 사유=scan_dispositions.sqlite3(durable 분모 원장 — 2026-08-04 로그 파싱 대체, KST 일 슬라이스).
from datetime import datetime, timezone  # noqa: E402
from dashboard.crypto_reader import (  # noqa: E402
    _daily_review_graded, _daily_review_entries, _daily_funnel_from_store,
    _daily_repeat_patterns,
)

_NOW_UTC = datetime(2026, 7, 21, 5, 0, 0, tzinfo=timezone.utc)  # = KST 2026-07-21 14:00 → today


def test_daily_review_graded_kst_day_slice_and_aggregate(tmp_path):
    """exit_reviews 를 closed_at KST 일로 버킷 — 오늘 verdict/regret_kind/net-R/by_symbol/regret_items."""
    jrnl = tmp_path / "learning.sqlite3"
    _make_exit_reviews(jrnl, [
        # 오늘(KST 07-21): good 1, regret 2(missed_runner·premature_stop)
        {"position_id": "s1:leg1:BTCUSDT:long", "symbol": "BTCUSDT",
         "closed_at": "2026-07-20T15:00:00+00:00",  # = KST 07-21 00:00 (경계: 오늘)
         "verdict": "good", "regret_kind": "captured", "realized_net_r": 0.5, "markout_final_r": 0.1},
        {"position_id": "s2:leg1:BTCUSDT:long", "symbol": "BTCUSDT",
         "closed_at": "2026-07-21T02:00:00+00:00",
         "verdict": "regret", "regret_kind": "missed_runner", "realized_net_r": 0.3, "markout_final_r": 1.8},
        {"position_id": "s3:leg1:ETHUSDT:short", "symbol": "ETHUSDT",
         "closed_at": "2026-07-21T02:30:00+00:00",
         "verdict": "regret", "regret_kind": "premature_stop", "realized_net_r": -1.0, "markout_final_r": 0.9},
        # 어제(KST 07-20): 경계 반대편 — 오늘 버킷에 새면 안 됨
        {"position_id": "s4:leg1:BTCUSDT:long", "symbol": "BTCUSDT",
         "closed_at": "2026-07-20T14:59:00+00:00",  # = KST 07-20 23:59 (어제)
         "verdict": "good", "regret_kind": "correct_invalidation", "realized_net_r": -0.5, "markout_final_r": -0.9},
    ])
    g = _daily_review_graded(jrnl, _NOW_UTC)
    assert g["available"] is True and g["kst_day"] == "2026-07-21"
    t = g["today"]
    assert t["count"] == 3 and t["good"] == 1 and t["regret"] == 2 and t["unevaluable"] == 0
    assert t["regret_kinds"] == {"missed_runner": 1, "premature_stop": 1}
    assert t["net_r_sum"] == pytest.approx(-0.2)          # 0.5 + 0.3 - 1.0
    assert t["by_symbol"]["BTCUSDT"]["count"] == 2 and t["by_symbol"]["BTCUSDT"]["good"] == 1
    assert t["by_symbol"]["ETHUSDT"]["regret"] == 1
    assert t["by_symbol"]["ETHUSDT"]["net_r_sum"] == pytest.approx(-1.0)
    kinds = {ri["regret_kind"] for ri in t["regret_items"]}
    assert kinds == {"missed_runner", "premature_stop"} and len(t["regret_items"]) == 2
    # 아쉬운 청산 상세는 봇 markout 을 그대로 인용
    mr = [ri for ri in t["regret_items"] if ri["regret_kind"] == "missed_runner"][0]
    assert mr["markout_final_r"] == pytest.approx(1.8) and mr["symbol"] == "BTCUSDT"
    # recent_days: 오늘 + 어제 두 날 모두 (어제는 count 1)
    days = {d["date"]: d for d in g["recent_days"]}
    assert days["2026-07-21"]["count"] == 3 and days["2026-07-20"]["count"] == 1


def test_daily_review_graded_missing_db_fail_soft(tmp_path):
    """learning.sqlite3 부재 → available False + 사유(절대 raise 안 함)."""
    g = _daily_review_graded(tmp_path / "nope.sqlite3", _NOW_UTC)
    assert g["available"] is False and "미생성" in g["reason"]
    assert g["today"] is None and g["recent_days"] == []


def test_daily_review_graded_empty_day(tmp_path):
    """테이블은 있으나 최근 창에 청산 0 → available True + '기록 없음' 사유(빈날 정직)."""
    jrnl = tmp_path / "learning.sqlite3"
    _make_exit_reviews(jrnl, [])  # 테이블만 생성
    g = _daily_review_graded(jrnl, _NOW_UTC)
    assert g["available"] is True and "기록 없음" in g["reason"]
    assert g["today"]["count"] == 0


def test_daily_review_entries_kst_slice(tmp_path):
    """shadow_account_fills action='entry' 를 KST 일로 버킷 — 오늘 진입 수·심볼."""
    db = tmp_path / "runtime.sqlite3"
    _make_v3_runtime(db, fills=[
        {"position_id": "s1:leg1:BTCUSDT:long", "action": "entry", "side": "long", "quantity": 1.0,
         "price": 100.0, "observed_at": "2026-07-21T02:00:00+00:00", "initial_risk_cash": 200.0},
        {"position_id": "s2:leg1:ETHUSDT:short", "action": "entry", "side": "short", "quantity": 2.0,
         "price": 50.0, "observed_at": "2026-07-21T03:00:00+00:00", "initial_risk_cash": 100.0},
        # reduce 는 진입 아님 → 제외
        {"position_id": "s1:leg1:BTCUSDT:long", "action": "reduce", "side": "long", "quantity": 1.0,
         "price": 110.0, "observed_at": "2026-07-21T04:00:00+00:00", "initial_risk_cash": 200.0},
        # 어제 진입(경계 반대) → 오늘 아님
        {"position_id": "s3:leg1:SOLUSDT:long", "action": "entry", "side": "long", "quantity": 1.0,
         "price": 10.0, "observed_at": "2026-07-20T14:00:00+00:00", "initial_risk_cash": 50.0},
    ])
    en = _daily_review_entries(db, _NOW_UTC)
    assert en["available"] is True
    assert en["today"]["count"] == 2
    assert en["today"]["symbols"] == {"BTCUSDT": 1, "ETHUSDT": 1}
    days = {d["date"]: d["count"] for d in en["recent_days"]}
    assert days["2026-07-21"] == 2 and days["2026-07-20"] == 1


def test_daily_review_entries_missing_db_fail_soft(tmp_path):
    en = _daily_review_entries(tmp_path / "nope.sqlite3", _NOW_UTC)
    assert en["available"] is False and en["today"]["count"] == 0


_LOG_BOOT = "INFO:auto_trade.app.runtime:runtime phase -> reconciling"
_SCAN_LINE_1 = (
    "INFO:auto_trade.app.loops.scan_loop:scan[scan:1]: symbols=6 health=[BTCUSDT=healthy ETHUSDT=healthy "
    "SOLUSDT=healthy XRPUSDT=healthy BNBUSDT=healthy DOGEUSDT=healthy] opinions(cand=3 abstain=99) "
    "materialized=1 deferred=0 rejected=2 stored=1 | materialization=[('materialized:scenario_materialized', 1), "
    "('reject:a5_no_valid_target', 1), ('reject:a6_no_valid_target', 1)] | abstain=[('stale_first', 5)] | "
    "failed_symbols=0 deadline_skipped=[] weapon_errors=0"
)
_SCAN_LINE_2 = (
    "INFO:auto_trade.app.loops.scan_loop:scan[scan:2]: symbols=6 health=[BTCUSDT=healthy ETHUSDT=healthy "
    "SOLUSDT=healthy XRPUSDT=healthy BNBUSDT=healthy DOGEUSDT=healthy] opinions(cand=3 abstain=213) "
    "materialized=1 deferred=0 rejected=1 stored=1 | materialization=[('materialized:scenario_materialized', 1), "
    "('reject:a5_no_valid_target', 2)] | abstain=[('missing_required_evidence', 213), "
    "('no_usable_detection', 198), ('regime_not_allowed', 72), ('unsupported_side', 18)] | "
    "failed_symbols=0 deadline_skipped=[] weapon_errors=0"
)


def _make_scan_dispositions(path, rows):
    """funnel 이 읽는 최소 스키마의 분모 원장 픽스처(run 스팬 압축 형태)."""
    import sqlite3 as _sq
    con = _sq.connect(path)
    con.execute(
        "CREATE TABLE scan_dispositions ("
        " seq INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT, strategy_id TEXT, side TEXT,"
        " disposition TEXT, reason TEXT, first_event_time REAL, last_event_time REAL)"
    )
    for r in rows:
        con.execute(
            "INSERT INTO scan_dispositions"
            " (symbol, strategy_id, side, disposition, reason, first_event_time, last_event_time)"
            " VALUES (?,?,?,?,?,?,?)", r)
    con.commit(); con.close()


def test_daily_funnel_from_store_kst_day_cells(tmp_path):
    """durable 깔때기 = KST 오늘 창과 겹치는 run 의 셀별 **최신** 상태 집계(스캔 횟수 아님)."""
    db = tmp_path / "scan_dispositions.sqlite3"
    day0 = datetime(2026, 7, 20, 15, 0, 0, tzinfo=timezone.utc).timestamp()  # KST 07-21 00:00
    y = day0 - 3600.0     # 어제
    t1, t2 = day0 + 100.0, day0 + 200.0
    _make_scan_dispositions(db, [
        # 셀 A: 어제 run(제외 대상 아님? 창과 안 겹침 → 제외) + 오늘 run(abstain)
        ("BTCUSDT", "s1", "long", "abstain", "missing_required_evidence", y - 100, y),
        ("BTCUSDT", "s1", "long", "abstain", "missing_required_evidence", t1, t2),
        # 셀 B: 오늘 defer
        ("ETHUSDT", "s2", "short", "defer", "required_field_event_stale:x", t1, t2),
        # 셀 C: 오늘 reject
        ("SOLUSDT", "s3", "long", "reject", "unsupported_side", t1, t2),
        # 셀 D: 어제만 — 오늘 창 밖 → universe·집계 제외
        ("XRPUSDT", "s4", "long", "abstain", "no_usable_detection", y - 100, y),
        # 셀 E: 오늘 run 2개 — 최신(reason_q)만 집계돼야 함(셀 단위, run 중복 부풀림 금지)
        ("BNBUSDT", "s5", "long", "abstain", "reason_p", t1, t1 + 10),
        ("BNBUSDT", "s5", "long", "abstain", "reason_q", t2, t2 + 10),
    ])
    f = _daily_funnel_from_store(db, datetime(2026, 7, 21, 5, 0, 0, tzinfo=timezone.utc))
    assert f["available"] is True
    assert f["universe"] == ["BNBUSDT", "BTCUSDT", "ETHUSDT", "SOLUSDT"]  # XRP(어제만) 제외
    assert f["cells_today"] == 4
    top = {c["reason"]: c["count"] for c in f["abstain_top"]}
    assert top == {"missing_required_evidence": 1, "reason_q": 1}          # reason_p 는 구 run — 제외
    assert f["abstain_total"] == 2
    rej = {c["reason"]: c["count"] for c in f["reject_top"]}
    assert rej == {"unsupported_side": 1, "defer:required_field_event_stale:x": 1}
    assert "KST 오늘" in f["source"] and "셀" in f["scope_note"]


def test_daily_funnel_surfaces_structure_conflict_by_symbol_and_weapon(tmp_path):
    """U14: U12 구조 게이트 사유가 **심볼 × 무기 × 방향** 행으로 나온다(합계만으로는 못 묻는 질문).

    같은 GROUP BY 결과의 다른 절단면이므로 기존 ``reject_top`` 합계도 그대로 유지돼야 한다 —
    새 절단면이 기존 집계를 바꾸면 그건 확장이 아니라 이원화다.
    """
    db = tmp_path / "scan_dispositions.sqlite3"
    day0 = datetime(2026, 7, 20, 15, 0, 0, tzinfo=timezone.utc).timestamp()
    t1, t2 = day0 + 100.0, day0 + 200.0
    _make_scan_dispositions(db, [
        ("SOLUSDT", "RF3", "short", "defer", "structure_conflict:held_counter_structure", t1, t2),
        ("SOLUSDT", "A", "long", "defer", "structure_conflict:no_room", t1, t2 + 50),
        ("BTCUSDT", "S", "short", "defer", "structure_conflict:no_room", t1, t2),
        ("BTCUSDT", "B", "long", "abstain", "missing_required_evidence", t1, t2),
    ])
    f = _daily_funnel_from_store(db, datetime(2026, 7, 21, 5, 0, 0, tzinfo=timezone.utc))
    block = f["structure_conflict"]
    assert block["available"] is True and block["reason"] is None
    assert block["cells_total"] == 3 and block["cells_truncated"] == 0
    assert {(c["symbol"], c["strategy_id"], c["side"], c["reason"]) for c in block["cells"]} == {
        ("SOLUSDT", "RF3", "short", "structure_conflict:held_counter_structure"),
        ("SOLUSDT", "A", "long", "structure_conflict:no_room"),
        ("BTCUSDT", "S", "short", "structure_conflict:no_room"),
    }
    # 최신 기록이 앞에 온다(화면이 "방금 무엇이 막혔나"를 먼저 보도록).
    assert block["cells"][0]["strategy_id"] == "A"
    assert {c["reason"]: c["count"] for c in block["codes"]} == {
        "structure_conflict:no_room": 2,
        "structure_conflict:held_counter_structure": 1,
    }
    # 한글 라벨은 ``defer:`` 가 붙은 기존 합계 카드에도 붙는다(원문 코드는 그대로 보존).
    labels = {c["reason"]: c["label"] for c in f["reject_top"]}
    assert labels["defer:structure_conflict:no_room"] == "가려는 방향 앞에 구조가 너무 가까움"
    assert {c["reason"]: c["count"] for c in f["reject_top"]}[
        "defer:structure_conflict:no_room"] == 2


def test_daily_funnel_structure_conflict_zero_is_a_reading_not_a_gap(tmp_path):
    """0 건은 '못 읽었다'가 아니라 '읽었고 0 이었다' — 사유 문자열이 그렇게 말한다(§3-O⑤)."""
    db = tmp_path / "scan_dispositions.sqlite3"
    day0 = datetime(2026, 7, 20, 15, 0, 0, tzinfo=timezone.utc).timestamp()
    _make_scan_dispositions(db, [
        ("BTCUSDT", "B", "long", "abstain", "missing_required_evidence", day0 + 10, day0 + 20),
    ])
    f = _daily_funnel_from_store(db, datetime(2026, 7, 21, 5, 0, 0, tzinfo=timezone.utc))
    block = f["structure_conflict"]
    assert block["available"] is True and block["cells"] == [] and block["cells_total"] == 0
    assert "없음" in block["reason"]

    # 원장 자체가 없으면 그 사유를 그대로 물려받는다(빈 표를 '0 건'으로 위장하지 않는다).
    absent = _daily_funnel_from_store(tmp_path / "absent.sqlite3",
                                      datetime(2026, 7, 21, 5, 0, 0, tzinfo=timezone.utc))
    assert absent["structure_conflict"]["available"] is False
    assert "없음" in absent["structure_conflict"]["reason"]


def test_daily_funnel_missing_store_fail_soft(tmp_path):
    f = _daily_funnel_from_store(tmp_path / "absent.sqlite3",
                                 datetime(2026, 7, 21, 5, 0, 0, tzinfo=timezone.utc))
    assert f["available"] is False and "없음" in f["reason"]
    assert f["abstain_top"] == [] and f["universe"] == []


def test_daily_funnel_empty_day_honest(tmp_path):
    """원장은 있으나 오늘(KST) 창과 겹치는 run 0 → 정직한 빈날 사유(지어내지 않음)."""
    db = tmp_path / "scan_dispositions.sqlite3"
    day0 = datetime(2026, 7, 20, 15, 0, 0, tzinfo=timezone.utc).timestamp()
    _make_scan_dispositions(db, [
        ("BTCUSDT", "s1", "long", "abstain", "x", day0 - 7200, day0 - 3600),  # 어제뿐
    ])
    f = _daily_funnel_from_store(db, datetime(2026, 7, 21, 5, 0, 0, tzinfo=timezone.utc))
    assert f["available"] is False and "오늘" in f["reason"]


def test_daily_repeat_patterns_regret_and_abstain(tmp_path):
    """반복 패턴 = regret_kind(count>=2=반복) + 최다 abstain 사유. 각 항목 source 동반, 훈수 0."""
    graded_today = {"regret_kinds": {"premature_stop": 3, "missed_runner": 1}}
    funnel = {"available": True,
              "abstain_top": [{"reason": "missing_required_evidence",
                               "label": "필수 근거 부족(관측 미충족)", "count": 208}]}
    pats = _daily_repeat_patterns(graded_today, funnel)
    ps = {p["code"]: p for p in pats}
    assert ps["premature_stop"]["repeat"] is True and "반복" in ps["premature_stop"]["detail"]
    assert ps["missed_runner"]["repeat"] is False and "관측" in ps["missed_runner"]["detail"]
    assert ps["missing_required_evidence"]["kind"] == "abstain_reason"
    assert all(p.get("source") for p in pats)            # 거울 도리 — 소스 필수


def test_daily_review_method_zero_entry_and_integration(tmp_path, monkeypatch):
    """daily_review() — 오늘 0진입 종목 = universe − 오늘 진입 심볼(일 슬라이스 결합) + 축 통합."""
    db = tmp_path / "runtime.sqlite3"
    # daily_review 는 KST 일로 버킷한다. 날짜를 하드코딩하면 KST 자정을 넘긴 순간 픽스처가 "어제" 로
    # 빠져 테스트가 깨진다(2026-07-22 00:28 KST 실측 실패 — 하드코딩된 07-21 이 전날이 됨). 지금
    # 이 순간을 쓰면 실행 시각과 무관하게 항상 KST 오늘 버킷에 들어간다.
    _now_iso = datetime.now(timezone.utc).isoformat()
    _make_v3_runtime(db, fills=[
        {"position_id": "s1:leg1:BTCUSDT:long", "action": "entry", "side": "long", "quantity": 1.0,
         "price": 100.0, "observed_at": _now_iso, "initial_risk_cash": 200.0},
    ])
    jrnl = tmp_path / "learning.sqlite3"
    _make_exit_reviews(jrnl, [
        {"position_id": "s1:leg1:BTCUSDT:long", "symbol": "BTCUSDT",
         "closed_at": _now_iso, "verdict": "regret",
         "regret_kind": "premature_stop", "realized_net_r": -0.4, "markout_final_r": 0.5},
    ])
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    monkeypatch.setenv("CRYPTO_V3_LEARNING_DB", str(jrnl))
    # funnel(durable)은 고정 경로라 pure 함수를 monkeypatch 로 제어(universe 6종목 주입)
    import dashboard.crypto_reader as cr
    monkeypatch.setattr(cr, "_daily_funnel_from_store", lambda _p, _now: {
        "available": True, "scope_note": "…", "cells_today": 228,
        "universe": ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT", "DOGEUSDT"],
        "abstain_top": [{"reason": "regime_not_allowed", "label": "레짐이 해당 전략 불허", "count": 72}],
        "reject_top": [], "abstain_total": 72, "source": "scan_dispositions.sqlite3 (KST 오늘)",
    })
    dr = CryptoReader(tmp_path / "x.json").daily_review()
    assert dr["graded"]["available"] is True and dr["entries"]["available"] is True
    assert dr["entries"]["today"]["symbols"] == {"BTCUSDT": 1}
    # BTCUSDT 만 진입 → 나머지 5종목이 0진입(오늘)
    assert dr["missed"]["zero_entry_symbols"] == ["ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT", "DOGEUSDT"]
    assert dr["missed"]["entered_symbols_today"] == ["BTCUSDT"]
    # 반복 패턴에 오늘 regret(premature_stop) + 최다 abstain 이 섞여 나온다
    codes = {p["code"] for p in dr["repeat_patterns"]}
    assert "premature_stop" in codes and "regime_not_allowed" in codes




def test_process_probe_reports_enumeration_unavailable_without_psutil(monkeypatch):
    """Windows + psutil 부재 = ctl._ps_lines() 가 빈 목록 → '봇 0개' 위장(조용한 폴백)이던
    실사고(2026-09-03: 가동 중 봇이 데스크에 '정지'로 방송) 잠금: 열거 불가는 available=False
    + 사유로 보고하고, psutil 없이도 참인 flock 점유 신호(lock_held)를 함께 싣는다."""
    import sys
    from dashboard import crypto_reader as cr

    ctl = cr._load_ctl()
    assert ctl is not None
    monkeypatch.setattr(ctl, "_IS_WINDOWS", True, raising=False)
    monkeypatch.setattr(ctl, "lock_is_held", lambda: True)
    monkeypatch.setitem(sys.modules, "psutil", None)  # import psutil → ImportError

    out = cr._process_probe(cr._v3_runtime_db_path())
    assert out["available"] is False
    assert "psutil" in str(out.get("reason"))
    assert out["counts"] == {"bot": None, "claude": None}  # 0 위장 금지 — 미확인은 None
    assert out["lock_held"] is True
