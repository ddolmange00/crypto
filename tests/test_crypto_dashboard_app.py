"""Tests for the crypto bot's own read-only dashboard.

The bot exports a ``crypto_dashboard.v2`` JSON; the dashboard reads it via CryptoReader and
serves it over a FastAPI app. Coverage: honest offline fallback (no export → never raises),
corrupt / wrong-schema files (→ offline), and the app building + /api/crypto returning the
reader state. Uses tmp_path only — never reads or writes the real data file.
"""
from __future__ import annotations

import json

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
