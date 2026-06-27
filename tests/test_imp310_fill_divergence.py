"""IMP-310: 체결-트리거 괴리(fill_vs_trigger_bps) 측정 — helper + log_trade auto-derive + report.

검증 축:
- compute_fill_vs_trigger_bps 순수 함수 (부호·None·0·invalid)
- log_trade 가 close 에서 trigger_price 만 받아도 fill_vs_trigger_bps 자동 산출 (SSOT)
- 명시 fill_vs_trigger_bps 는 존중(덮어쓰기 X), open/무trigger close 는 미산출
- fill_divergence_report.build_report 집계 정확성 (read-only)
"""
from __future__ import annotations

import json
from pathlib import Path

from engine.learn.review.trade_logger import TradeLogger, compute_fill_vs_trigger_bps


# ── helper ────────────────────────────────────────────────────────────────────

def test_helper_positive_divergence():
    # 71192.1 / 71100 - 1 = +12.95 bps (2026-06-02 인시던트값)
    assert abs(compute_fill_vs_trigger_bps(71192.1, 71100.0) - 12.954) < 0.01


def test_helper_negative_divergence():
    assert compute_fill_vs_trigger_bps(99.0, 100.0) < 0  # 체결가 < 트리거 → 음수


def test_helper_none_and_zero_trigger():
    assert compute_fill_vs_trigger_bps(100.0, None) is None
    assert compute_fill_vs_trigger_bps(100.0, 0.0) is None
    assert compute_fill_vs_trigger_bps(100.0, -5.0) is None


def test_helper_invalid_inputs():
    assert compute_fill_vs_trigger_bps("x", 100.0) is None  # type: ignore[arg-type]


def test_helper_rejects_naninf():
    # 손상 레코드(NaN/Inf) → None (통계 오염 방지, Codex S3)
    assert compute_fill_vs_trigger_bps(float("inf"), 100.0) is None
    assert compute_fill_vs_trigger_bps(float("nan"), 100.0) is None
    assert compute_fill_vs_trigger_bps(100.0, float("inf")) is None


# ── log_trade auto-derive ─────────────────────────────────────────────────────

def _tl(tmp_path: Path) -> TradeLogger:
    return TradeLogger(log_path=tmp_path / "test_log.json")


def test_log_trade_autoderive_on_close(tmp_path):
    """LONG close 에 trigger_price 만 주면 fill_vs_trigger_bps 자동 산출."""
    tl = _tl(tmp_path)
    tl.log_trade(symbol="BTCUSDT", side="BUY", direction="LONG", qty=1.0, price=70000.0)
    tl.log_trade(
        symbol="BTCUSDT", side="SELL", direction="LONG", qty=1.0, price=70763.503,
        note="full_close", exit_reason="TRAILING_SL_HIT", trigger_price=70314.5,
    )
    closer = [t for t in tl.get_trades() if t.get("note") == "full_close"][0]
    assert closer["trigger_price"] == 70314.5
    assert abs(closer["fill_vs_trigger_bps"] - 63.856) < 0.01


def test_log_trade_short_close_autoderive(tmp_path):
    """SHORT close(BUY) 도 자동 산출."""
    tl = _tl(tmp_path)
    tl.log_trade(symbol="ETHUSDT", side="SELL", direction="SHORT", qty=1.0, price=2000.0)
    tl.log_trade(
        symbol="ETHUSDT", side="BUY", direction="SHORT", qty=1.0, price=1984.47,
        note="full_close", exit_reason="HARD_SL_HIT", trigger_price=1985.52,
    )
    closer = [t for t in tl.get_trades() if t.get("note") == "full_close"][0]
    assert "fill_vs_trigger_bps" in closer
    assert closer["fill_vs_trigger_bps"] < 0  # 체결가 < 트리거


def test_log_trade_explicit_bps_honored(tmp_path):
    """명시 fill_vs_trigger_bps 는 auto-derive 가 덮어쓰지 않음."""
    tl = _tl(tmp_path)
    tl.log_trade(symbol="BTCUSDT", side="BUY", direction="LONG", qty=1.0, price=70000.0)
    tl.log_trade(
        symbol="BTCUSDT", side="SELL", direction="LONG", qty=1.0, price=70763.503,
        note="full_close", exit_reason="TRAILING_SL_HIT",
        trigger_price=70314.5, fill_vs_trigger_bps=999.0,
    )
    closer = [t for t in tl.get_trades() if t.get("note") == "full_close"][0]
    assert closer["fill_vs_trigger_bps"] == 999.0  # 명시값 보존


def test_log_trade_no_trigger_no_field(tmp_path):
    """trigger_price 없으면 fill_vs_trigger_bps 미산출."""
    tl = _tl(tmp_path)
    tl.log_trade(symbol="BTCUSDT", side="BUY", direction="LONG", qty=1.0, price=70000.0)
    tl.log_trade(
        symbol="BTCUSDT", side="SELL", direction="LONG", qty=1.0, price=70500.0,
        note="full_close", exit_reason="TIME_STOP",
    )
    closer = [t for t in tl.get_trades() if t.get("note") == "full_close"][0]
    assert "fill_vs_trigger_bps" not in closer
    assert "trigger_price" not in closer


def test_log_trade_open_no_field(tmp_path):
    """open(BUY) 레코드엔 trigger_price 줘도 fill_vs_trigger_bps 미산출 (close 전용)."""
    tl = _tl(tmp_path)
    tl.log_trade(
        symbol="BTCUSDT", side="BUY", direction="LONG", qty=1.0, price=70000.0,
        trigger_price=69900.0,
    )
    opener = tl.get_trades()[0]
    assert "fill_vs_trigger_bps" not in opener
    assert "trigger_price" not in opener


# ── report ────────────────────────────────────────────────────────────────────

def test_build_report_aggregates(tmp_path):
    from scripts.analysis.fill_divergence_report import build_report

    log = tmp_path / "tl.json"
    records = [
        {"id": "o1", "ts": "2026-06-02T10:00:00+09:00", "symbol": "BTCUSDT",
         "side": "SELL", "direction": "SHORT", "note": "open", "pair_id": None},
        {"id": "c1", "ts": "2026-06-02T11:21:05+09:00", "symbol": "BTCUSDT",
         "side": "BUY", "direction": "SHORT", "note": "full_close",
         "exit_reason": "TRAILING_SL_HIT", "signal": "Day15m",
         "trigger_price": 70314.5, "price": 70763.503, "fill_vs_trigger_bps": 63.856},
        {"id": "c2", "ts": "2026-06-02T12:00:00+09:00", "symbol": "ETHUSDT",
         "side": "BUY", "direction": "SHORT", "note": "full_close",
         "exit_reason": "HARD_SL_HIT", "signal": "Breakdown",
         "trigger_price": 1985.52, "price": 1984.47, "fill_vs_trigger_bps": -5.288},
        # close 인데 측정 미보유 (coverage 분모)
        {"id": "c3", "ts": "2026-06-02T13:00:00+09:00", "symbol": "XRPUSDT",
         "side": "SELL", "direction": "LONG", "note": "full_close",
         "exit_reason": "TIME_STOP", "price": 0.5},
    ]
    log.write_text(json.dumps(records), encoding="utf-8")

    rep = build_report(str(log), flag_bps=10.0)
    assert rep["coverage"]["close_records"] == 3
    assert rep["coverage"]["with_fill_vs_trigger_bps"] == 2
    assert rep["distribution"]["n"] == 2
    assert abs(rep["distribution"]["abs_max"] - 63.856) < 0.01
    # flag |bps|>10 → c1 만 (63.856)
    assert len(rep["flagged"]) == 1
    assert rep["flagged"][0]["symbol"] == "BTCUSDT"
    # exit_reason 그룹: TRAILING_SL_HIT abs_mean 최대
    assert "TRAILING_SL_HIT" in rep["by_exit_reason"]
    assert rep["by_exit_reason"]["TRAILING_SL_HIT"]["n_over_flag"] == 1


def test_build_report_empty(tmp_path):
    from scripts.analysis.fill_divergence_report import build_report

    log = tmp_path / "empty.json"
    log.write_text("[]", encoding="utf-8")
    rep = build_report(str(log))
    assert rep["coverage"]["close_records"] == 0
    assert rep["distribution"] == {}
    assert rep["flagged"] == []
