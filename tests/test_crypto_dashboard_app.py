"""Tests for the crypto bot's own read-only dashboard.

The bot exports a ``crypto_dashboard.v2`` JSON; the dashboard reads it via CryptoReader and
serves it over a FastAPI app. Coverage: honest offline fallback (no export → never raises),
corrupt / wrong-schema files (→ offline), and the app building + /api/crypto returning the
reader state. Uses tmp_path only — never reads or writes the real data file.
"""
from __future__ import annotations

import json
import sqlite3

import pytest

from dashboard.crypto_reader import CRYPTO_DASHBOARD_SCHEMA, CryptoReader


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


# ─── app (needs fastapi; skips cleanly if the dep is not yet installed) ──────

def test_create_app_and_api_crypto(tmp_path):
    pytest.importorskip("fastapi", reason="fastapi/uvicorn not installed in crypto venv yet")
    from fastapi.testclient import TestClient

    from dashboard.app import create_app

    p = tmp_path / "crypto_dashboard.json"
    p.write_text(json.dumps(_valid_state()), encoding="utf-8")
    client = TestClient(create_app(str(p)))

    body = client.get("/api/crypto").json()
    assert body["status"]["total_trade_count"] == 50
    assert body["status"]["current_balance"] == 4985.5
    assert {a["code"] for a in client.get("/api/crypto/alerts").json()} == {"entries_gated", "low_winrate"}
    assert client.get("/api/crypto/analysis").json()["gates"]["total_blocks"] == 1823

    # honest offline when the export file is absent
    off = TestClient(create_app(str(tmp_path / "missing.json")))
    assert off.get("/api/crypto").json()["system"]["loop_running"] is False

    # index serves the crypto-only page (three CRYPTO-labelled tabs, no trade controls)
    r = client.get("/")
    assert r.status_code == 200
    assert "크립토 매매현황" in r.text
    assert "크립토 핵심 진단" in r.text
    assert "크립토 자세한 진단" in r.text
    html = r.text.lower()
    assert "<form" not in html
    assert 'method="post"' not in html


def test_crypto_routes_read_only(tmp_path):
    pytest.importorskip("fastapi", reason="fastapi/uvicorn not installed in crypto venv yet")
    from fastapi.testclient import TestClient

    from dashboard.app import create_app

    client = TestClient(create_app(str(tmp_path / "x.json")))
    assert client.post("/api/crypto").status_code == 405
    assert client.post("/api/crypto/alerts").status_code == 405
    assert client.post("/api/crypto/analysis").status_code == 405


# ─── V3 manage-decision journal direct read (learning.sqlite3, read-only) ────
# The V3 runtime writes durable manage decisions to ``manage_decisions``; the dashboard opens the
# DB read-only and quotes it. These tests build a schema-accurate journal (no auto_trade import —
# mirrors the reader's stdlib-only decoupling) and assert honest fallbacks + verbatim projection.

def _v3_record(decision_id, position_id, observed_at, situation, action, **kw):
    """One ManageDecisionRecord-shaped payload (matches auto_trade.manage.journal schema)."""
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


def test_v3_decisions_api_and_read_only(tmp_path, monkeypatch):
    pytest.importorskip("fastapi", reason="fastapi/uvicorn not installed in crypto venv yet")
    from fastapi.testclient import TestClient

    from dashboard.app import create_app

    db = tmp_path / "learning.sqlite3"
    _make_v3_journal(db, [
        _v3_record("d1", "pos-ETH", "2026-07-20T01:00:00+00:00", "TP1_REACHED", "REDUCE",
                   directive_action="Reduce", directive_stop_price=1800.0),
    ])
    monkeypatch.setenv("CRYPTO_V3_LEARNING_DB", str(db))
    client = TestClient(create_app(str(tmp_path / "x.json")))
    body = client.get("/api/crypto/v3_decisions").json()
    assert body["available"] is True and body["count"] == 1
    assert body["decisions"][0]["action"] == "REDUCE"
    assert body["decisions"][0]["directive_stop_price"] == 1800.0
    # read-only by construction (no write route)
    assert client.post("/api/crypto/v3_decisions").status_code == 405


def test_index_has_v3_decision_panel(tmp_path):
    pytest.importorskip("fastapi", reason="fastapi/uvicorn not installed in crypto venv yet")
    from fastapi.testclient import TestClient

    from dashboard.app import create_app

    client = TestClient(create_app(str(tmp_path / "x.json")))
    html = client.get("/").text
    assert "V3 관리 판정 저널" in html
    assert "ccV3Decisions" in html
    assert "/api/crypto/v3_decisions" in html
