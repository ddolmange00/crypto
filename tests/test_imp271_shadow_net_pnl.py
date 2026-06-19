"""IMP-271 — shadow net PnL (수수료+슬리피지 반영) tests."""
from __future__ import annotations

import importlib
import json
import os
from pathlib import Path

import engine.learn.review.shadow_runner as sr


def _fresh(tmp_path, monkeypatch, cost=None):
    importlib.reload(sr)
    monkeypatch.setattr(sr, "_SHADOW_PATH", tmp_path / "s.jsonl")
    # IMP-278: net-on-sl/tp-close 검증은 legacy 경로(raw sl/tp 조기청산) → legacy 모드 고정.
    monkeypatch.setenv("CRYPTO_SHADOW_HORIZON_MODE", "0")
    if cost is None:
        monkeypatch.delenv("CRYPTO_SHADOW_ROUNDTRIP_COST_PCT", raising=False)
    else:
        monkeypatch.setenv("CRYPTO_SHADOW_ROUNDTRIP_COST_PCT", str(cost))
    return sr


def test_cost_default():
    importlib.reload(sr)
    os.environ.pop("CRYPTO_SHADOW_ROUNDTRIP_COST_PCT", None)
    assert sr._round_trip_cost_pct() == 0.13


def test_cost_env_override(monkeypatch):
    monkeypatch.setenv("CRYPTO_SHADOW_ROUNDTRIP_COST_PCT", "0.20")
    importlib.reload(sr)
    assert sr._round_trip_cost_pct() == 0.20


def test_cost_invalid_falls_back(monkeypatch):
    monkeypatch.setenv("CRYPTO_SHADOW_ROUNDTRIP_COST_PCT", "abc")
    importlib.reload(sr)
    assert sr._round_trip_cost_pct() == 0.13
    monkeypatch.setenv("CRYPTO_SHADOW_ROUNDTRIP_COST_PCT", "-1")
    importlib.reload(sr)
    assert sr._round_trip_cost_pct() == 0.13


def test_refresh_close_writes_net(tmp_path, monkeypatch):
    m = _fresh(tmp_path, monkeypatch)
    sid = m.log_blocked_opportunity(
        symbol="FILUSDT", side="short", score=10, would_entry_price=1.0,
        block_reason="rvol low", source="alt_gate",
        stop_loss=1.02, take_profit_1=0.97, take_profit_2=0.94, regime="down_trend",
    )
    closed = m.refresh_open_shadow_signals(mark_prices={"FILUSDT": 0.97})
    assert len(closed) == 1
    rows = [json.loads(l) for l in (tmp_path / "s.jsonl").read_text().splitlines() if l.strip()]
    rec = [r for r in rows if r["id"] == sid][0]
    assert rec["close_reason"] == "would_tp1"
    assert abs(rec["would_pnl_pct"] - 3.0) < 1e-6           # gross
    assert abs(rec["would_net_pnl_pct"] - 2.87) < 1e-6      # net = gross - 0.13


def test_close_shadow_signal_writes_net(tmp_path, monkeypatch):
    m = _fresh(tmp_path, monkeypatch)
    # log_shadow_signal (preset_shadow) 경로로 열고 close_shadow_signal 직접 호출
    sid = m.log_blocked_opportunity(
        symbol="ADAUSDT", side="long", score=20, would_entry_price=100.0,
        block_reason="x", source="alt_gate",
        stop_loss=99.0, take_profit_1=102.0, take_profit_2=104.0,
    )
    ok = m.close_shadow_signal(sid, exit_price=102.0)  # long +2% gross
    assert ok
    rows = [json.loads(l) for l in (tmp_path / "s.jsonl").read_text().splitlines() if l.strip()]
    rec = [r for r in rows if r["id"] == sid][0]
    assert abs(rec["would_pnl_pct"] - 2.0) < 1e-6
    assert abs(rec["would_net_pnl_pct"] - 1.87) < 1e-6


def test_net_respects_custom_cost(tmp_path, monkeypatch):
    m = _fresh(tmp_path, monkeypatch, cost=0.30)
    sid = m.log_blocked_opportunity(
        symbol="FILUSDT", side="short", score=10, would_entry_price=1.0,
        block_reason="x", source="alt_gate",
        stop_loss=1.02, take_profit_1=0.97, take_profit_2=0.94,
    )
    m.refresh_open_shadow_signals(mark_prices={"FILUSDT": 0.97})
    rows = [json.loads(l) for l in (tmp_path / "s.jsonl").read_text().splitlines() if l.strip()]
    rec = [r for r in rows if r["id"] == sid][0]
    assert abs(rec["would_net_pnl_pct"] - (3.0 - 0.30)) < 1e-6
