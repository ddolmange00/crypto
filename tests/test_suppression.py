"""tests/test_suppression.py — Phase C per-engine auto-deprecate 검증."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from engine.suppression import (
    EngineSuppressionTracker,
    should_suppress,
)


def _ts(offset_days=0):
    return (datetime.now(timezone.utc) - timedelta(days=offset_days)).isoformat(
        timespec="seconds"
    )


def _make_pair(symbol, direction, signal, op_price, cl_price, ts_offset_days,
               mode="binance_virtual", pid_suffix=""):
    side_open = "BUY" if direction == "LONG" else "SELL"
    side_close = "SELL" if direction == "LONG" else "BUY"
    oid = f"o_{symbol}_{ts_offset_days}_{signal}{pid_suffix}"
    cid = f"c_{symbol}_{ts_offset_days}_{signal}{pid_suffix}"
    opener = {
        "id": oid, "ts": _ts(ts_offset_days), "symbol": symbol, "side": side_open,
        "direction": direction, "qty": 0.1, "price": op_price, "signal": signal,
        "mode": mode, "pair_id": cid,
    }
    closer = {
        "id": cid, "ts": _ts(max(0, ts_offset_days - 1)), "symbol": symbol,
        "side": side_close, "direction": direction, "qty": 0.1, "price": cl_price,
        "signal": "", "mode": mode, "pair_id": oid,
    }
    return [opener, closer]


def _write_log(path: Path, trades):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(trades), encoding="utf-8")


def test_suppress_when_negative_alpha_over_window(tmp_path):
    log = tmp_path / "trade_log.json"
    trades = []
    # 12개 손실 pair (LONG: 진입 100 → 청산 95 = -5%)
    for i in range(12):
        trades.extend(_make_pair("BTCUSDT", "LONG", "BadEngine", 100, 95, ts_offset_days=i, pid_suffix=f"_{i}"))
    _write_log(log, trades)
    tracker = EngineSuppressionTracker(
        trade_log_path=log, window_days=30, min_trades=10
    )
    result = tracker.evaluate("BadEngine")
    assert result.suppressed is True
    assert result.trade_count == 12
    assert result.net_pnl_pct < 0


def test_no_suppress_when_positive_alpha(tmp_path):
    log = tmp_path / "trade_log.json"
    trades = []
    for i in range(12):
        # LONG: 100 → 105 = +5%
        trades.extend(_make_pair("BTCUSDT", "LONG", "GoodEngine", 100, 105, ts_offset_days=i, pid_suffix=f"_{i}"))
    _write_log(log, trades)
    tracker = EngineSuppressionTracker(
        trade_log_path=log, window_days=30, min_trades=10
    )
    result = tracker.evaluate("GoodEngine")
    assert result.suppressed is False
    assert result.net_pnl_pct > 0


def test_min_trades_guard(tmp_path):
    """표본 < min_trades → 통계 불충분, suppress X."""
    log = tmp_path / "trade_log.json"
    trades = []
    for i in range(3):
        trades.extend(_make_pair("BTCUSDT", "LONG", "NewEngine", 100, 90, ts_offset_days=i, pid_suffix=f"_{i}"))
    _write_log(log, trades)
    tracker = EngineSuppressionTracker(
        trade_log_path=log, window_days=30, min_trades=10
    )
    result = tracker.evaluate("NewEngine")
    assert result.suppressed is False
    assert "insufficient samples" in result.reason


def test_recovery_outside_window(tmp_path):
    """윈도우 밖 손실 → 윈도우 내 거래만 평가 → suppress 해제."""
    log = tmp_path / "trade_log.json"
    trades = []
    # 윈도우(30d) 밖 — 60일 전 손실 10건
    for i in range(10):
        trades.extend(_make_pair("BTCUSDT", "LONG", "RecoveringEngine", 100, 90, ts_offset_days=60 + i, pid_suffix=f"_old_{i}"))
    # 윈도우 내 — 최근 12건 이익
    for i in range(12):
        trades.extend(_make_pair("BTCUSDT", "LONG", "RecoveringEngine", 100, 105, ts_offset_days=i, pid_suffix=f"_new_{i}"))
    _write_log(log, trades)
    tracker = EngineSuppressionTracker(
        trade_log_path=log, window_days=30, min_trades=10
    )
    result = tracker.evaluate("RecoveringEngine")
    assert result.suppressed is False
    assert result.trade_count == 12
    assert result.net_pnl_pct > 0


def test_no_trade_history(tmp_path):
    log = tmp_path / "trade_log.json"
    _write_log(log, [])
    tracker = EngineSuppressionTracker(trade_log_path=log)
    result = tracker.evaluate("AnyEngine")
    assert result.suppressed is False
    assert "no trade history" in result.reason


def test_env_disabled(tmp_path, monkeypatch):
    log = tmp_path / "trade_log.json"
    trades = []
    for i in range(12):
        trades.extend(_make_pair("BTCUSDT", "LONG", "BadEngine", 100, 95, ts_offset_days=i, pid_suffix=f"_{i}"))
    _write_log(log, trades)
    monkeypatch.setenv("CRYPTO_SUPPRESSION_ENABLED", "0")
    tracker = EngineSuppressionTracker(trade_log_path=log, window_days=30, min_trades=10)
    result = tracker.evaluate("BadEngine")
    assert result.suppressed is False
    assert "disabled" in result.reason


def test_short_direction_pnl_correct(tmp_path):
    """SHORT: 진입 100 → 청산 95 = +5% (정상 익절). 부호 검증."""
    log = tmp_path / "trade_log.json"
    trades = []
    for i in range(12):
        trades.extend(_make_pair("BTCUSDT", "SHORT", "ShortEngine", 100, 95, ts_offset_days=i, pid_suffix=f"_{i}"))
    _write_log(log, trades)
    tracker = EngineSuppressionTracker(trade_log_path=log, window_days=30, min_trades=10)
    result = tracker.evaluate("ShortEngine")
    assert result.suppressed is False
    assert result.net_pnl_pct > 0


def test_should_suppress_helper(tmp_path, monkeypatch):
    """모듈 레벨 helper — default trade_log path 사용 가정. 빈 환경에서 False."""
    # default path 가 비어있는 환경 → no trade history → not suppressed
    monkeypatch.setenv("CRYPTO_SUPPRESSION_ENABLED", "1")
    suppressed, reason = should_suppress("NonexistentEngine")
    # 실제 운영 trade_log 가 있을 수 있으나 NonexistentEngine 매칭 trade 없음
    assert suppressed is False
    assert isinstance(reason, str)
