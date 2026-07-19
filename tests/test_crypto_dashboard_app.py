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

    # index serves the V3 trading desk (light theme, versioned, no trade controls)
    r = client.get("/")
    assert r.status_code == 200
    assert "CRYPTO V3" in r.text          # V3 desk title
    assert "V3.0" in r.text               # version is shown (대표님 요구: 버전 명시)
    assert "보유 포지션" in r.text          # open-positions panel
    assert "관리 판정" in r.text            # manage-decision panel
    html = r.text.lower()
    assert "color-scheme: light" in html  # light/white theme (대표님 요구: 흰 배경)
    assert "<form" not in html            # read-only: no mutation controls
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
    assert "관리 판정" in html                      # V3 manage-decision panel
    assert "/api/crypto/v3_decisions" in html      # frontend fetches the V3 decision plane


# ─── V3 shadow-account direct read (runtime.sqlite3 effect store, read-only) ──
# The V2 bot was retired at the 2026-07-20 cutover; the core trading panels now quote the V3
# runtime's durable effect store directly. These tests build an effect-store-shaped DB (real
# tables/columns from auto_trade.infra.effect_store — no auto_trade import, mirroring the reader)
# and assert honest fallbacks, protective-stop join, exit/daily/summary arithmetic, read-only.

def _make_v3_runtime(
    path, *, state=None, positions=(), fills=(), order_facts=(), outbox=(), projections=(),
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
            observed_at TEXT);
        CREATE TABLE execution_order_facts (
            client_order_id TEXT PRIMARY KEY, scenario_id TEXT, leg_id TEXT, symbol TEXT,
            position_side TEXT, leverage INTEGER, style TEXT, strategy_id TEXT, order_kind TEXT,
            stop_price REAL, take_profit_price REAL, working_type TEXT);
        CREATE TABLE effect_outbox (client_order_id TEXT PRIMARY KEY, action TEXT);
        CREATE TABLE execution_projections (client_order_id TEXT PRIMARY KEY, status TEXT);
        """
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
            "price, realized_pnl, net_pnl, net_r, fee_quote, observed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("ev%d" % i, f["position_id"], f["action"], f["side"], f["quantity"], f["price"],
             f.get("realized_pnl", 0.0), f.get("net_pnl"), f.get("net_r"),
             f.get("fee_quote", 0.0), f["observed_at"]),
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


def test_v3_account_api_and_read_only(tmp_path, monkeypatch):
    pytest.importorskip("fastapi", reason="fastapi/uvicorn not installed in crypto venv yet")
    from fastapi.testclient import TestClient

    from dashboard.app import create_app

    db = tmp_path / "runtime.sqlite3"
    pid = "sc2:leg1:XRPUSDT:short"
    _make_v3_runtime(
        db,
        state={"seed_equity": 10000.0, "cash_balance": 9939.0, "realized_pnl": -44.0,
               "fees_paid": 16.0, "utc_day": "2026-07-20"},
        order_facts=[{"client_order_id": "e2", "scenario_id": "sc2", "leg_id": "leg1",
                      "symbol": "XRPUSDT", "position_side": "short", "leverage": 4,
                      "style": "scalp", "strategy_id": "RF6"}],
        outbox=[("e2", "entry")],
        fills=[
            {"position_id": pid, "action": "entry", "side": "short", "quantity": 100.0,
             "price": 1.10, "observed_at": "2026-07-20T00:00:00+00:00"},
            {"position_id": pid, "action": "reduce", "side": "short", "quantity": 100.0,
             "price": 1.09, "realized_pnl": -44.0, "net_pnl": -60.0, "net_r": -1.2,
             "fee_quote": 8.0, "observed_at": "2026-07-20T00:30:00+00:00"},
        ],
    )
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(db))
    client = TestClient(create_app(str(tmp_path / "x.json")))
    body = client.get("/api/crypto/v3_account").json()
    assert body["available"] is True
    assert body["exits"][0]["symbol"] == "XRPUSDT" and body["exits"][0]["net_pnl"] == -60.0
    assert body["summary"]["total_closed"] == 1 and body["account"]["balance"] == 9939.0
    assert body["curve_meta"]["boundary"] == "v2_v3"
    # read-only by construction (no write route)
    assert client.post("/api/crypto/v3_account").status_code == 405


def test_index_has_v3_account_panel(tmp_path):
    pytest.importorskip("fastapi", reason="fastapi/uvicorn not installed in crypto venv yet")
    from fastapi.testclient import TestClient

    from dashboard.app import create_app

    html = TestClient(create_app(str(tmp_path / "x.json"))).get("/").text
    assert "/api/crypto/v3_account" in html          # frontend fetches the V3 account plane
    assert "성과" in html                             # cumulative realized-PnL performance panel
    assert "paper-shadow" in html                    # venue label (V3 shadow @ mainnet)
