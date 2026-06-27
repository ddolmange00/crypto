"""tests/test_crypto_ledger_audit.py — Phase C ledger audit 검증.

5 검출 항목 각각 + apply_fix + dry-run + 빈 입력 = 7+ cases.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from scripts.diagnostics.crypto_ledger_audit import (
    detect_duplicate_active_position,
    detect_mode_mismatch,
    detect_orphan_position,
    detect_size_mismatch,
    detect_stale_position,
    run_audit,
)


def _write_json(path: Path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def _opener(symbol="BTCUSDT", direction="LONG", ts_offset_h=0, qty=0.1, price=50000.0,
            signal="TrendPullbackSignalEngine", mode="binance_virtual", tid=None):
    side = "BUY" if direction == "LONG" else "SELL"
    ts = (datetime.now(timezone.utc) - timedelta(hours=ts_offset_h)).isoformat(timespec="seconds")
    return {
        "id": tid or f"o_{symbol}_{ts_offset_h}_{direction}",
        "ts": ts,
        "symbol": symbol,
        "side": side,
        "direction": direction,
        "qty": qty,
        "price": price,
        "signal": signal,
        "mode": mode,
        "pair_id": None,
    }


def _closer(opener, exit_price=51000.0, mode=None, tid=None, ts_offset_h=0):
    direction = opener["direction"]
    side = "SELL" if direction == "LONG" else "BUY"
    ts = (datetime.now(timezone.utc) - timedelta(hours=ts_offset_h)).isoformat(timespec="seconds")
    return {
        "id": tid or f"c_{opener['id']}",
        "ts": ts,
        "symbol": opener["symbol"],
        "side": side,
        "direction": direction,
        "qty": opener["qty"],
        "price": exit_price,
        "signal": "",
        "mode": mode if mode is not None else opener["mode"],
        "pair_id": opener["id"],
    }


# ── 검출 ──────────────────────────────────────────────────────────────────────


def test_orphan_position_trade_without_state(tmp_path):
    log = tmp_path / "trade_log.json"
    state = tmp_path / "position_state.json"
    _write_json(log, [_opener(symbol="BTCUSDT")])
    _write_json(state, {"positions": {}})  # empty state
    result = run_audit(log_path=log, position_state_path=state)
    assert result["issues"]["orphan_position"] >= 1
    types = {o["type"] for o in result["details"]["orphan_samples"]}
    assert "trade_without_state" in types


def test_orphan_position_state_without_trade(tmp_path):
    log = tmp_path / "trade_log.json"
    state = tmp_path / "position_state.json"
    _write_json(log, [])
    _write_json(state, {
        "positions": {
            "ETHUSDT": {
                "symbol": "ETHUSDT", "side": "long", "quantity": 1.0,
                "avg_entry": 3000.0, "updated_at": "2026-05-23T00:00:00+00:00",
            }
        }
    })
    result = run_audit(log_path=log, position_state_path=state)
    types = {o["type"] for o in result["details"]["orphan_samples"]}
    assert "state_without_trade" in types


def test_stale_position_detection(tmp_path):
    log = tmp_path / "trade_log.json"
    state = tmp_path / "position_state.json"
    # 48h 미청산 swing — threshold 24h 초과
    op_stale = _opener(symbol="BTCUSDT", ts_offset_h=48)
    op_stale["style"] = "SWING"
    op_fresh = _opener(symbol="ETHUSDT", ts_offset_h=2, tid="o_fresh")
    op_fresh["style"] = "SWING"
    _write_json(log, [op_stale, op_fresh])
    _write_json(state, {"positions": {}})
    result = run_audit(log_path=log, position_state_path=state)
    assert result["issues"]["stale_position"] == 1
    assert result["details"]["stale_samples"][0]["symbol"] == "BTCUSDT"


def test_duplicate_active_position(tmp_path):
    log = tmp_path / "trade_log.json"
    state = tmp_path / "position_state.json"
    # 같은 symbol+direction opener 3개
    trades = [
        _opener(symbol="BTCUSDT", tid="o1"),
        _opener(symbol="BTCUSDT", tid="o2"),
        _opener(symbol="BTCUSDT", tid="o3"),
    ]
    _write_json(log, trades)
    _write_json(state, {"positions": {}})
    result = run_audit(log_path=log, position_state_path=state)
    assert result["issues"]["duplicate_active_position"] == 1
    top5 = result["details"]["duplicate_active_position_top5"]
    assert top5["BTCUSDT:LONG"] == 3


def test_mode_mismatch(tmp_path):
    log = tmp_path / "trade_log.json"
    state = tmp_path / "position_state.json"
    op = _opener(mode="binance_virtual")
    cl = _closer(op, mode="paper")  # mode 다름
    # opener pair_id 매칭하려면 closer 처리 후 opener.pair_id set
    op["pair_id"] = cl["id"]
    _write_json(log, [op, cl])
    _write_json(state, {"positions": {}})
    result = run_audit(log_path=log, position_state_path=state)
    assert result["issues"]["mode_mismatch"] == 1


def test_size_mismatch(tmp_path):
    log = tmp_path / "trade_log.json"
    state = tmp_path / "position_state.json"
    op = _opener(symbol="BTCUSDT", qty=0.1, price=50000.0)
    _write_json(log, [op])
    _write_json(state, {
        "positions": {
            "BTCUSDT": {
                "symbol": "BTCUSDT", "side": "long", "quantity": 0.5,  # opener 0.1 vs state 0.5
                "avg_entry": 50000.0, "updated_at": "2026-05-23T00:00:00+00:00",
            }
        }
    })
    result = run_audit(log_path=log, position_state_path=state)
    assert result["issues"]["size_mismatch"] == 1


def test_ledger_only_stale_classification(tmp_path):
    """2026-06-01 BNB 사고 재현: broker==state(3.22) 인데 trade_log opener 만
    stale(3.15). broker/state 가 실행 truth 로 일치하므로 size_mismatch(S1) 가
    아니라 ledger_only_stale(S2 데이터전용) 로 분류돼야 한다."""
    log = tmp_path / "trade_log.json"
    state = tmp_path / "position_state.json"
    op = _opener(symbol="BNBUSDT", qty=3.15, price=714.11)  # stale opener
    _write_json(log, [op])
    _write_json(state, {
        "positions": {
            "BNBUSDT": {
                "symbol": "BNBUSDT", "side": "long", "quantity": 3.22,
                "avg_entry": 699.34, "updated_at": "2026-06-01T19:48:21+09:00",
            }
        }
    })
    broker = {"BNBUSDT": {"symbol": "BNBUSDT", "quantity": 3.22, "side": "long"}}
    result = run_audit(log_path=log, position_state_path=state, broker_positions=broker)
    assert result["issues"]["ledger_only_stale"] == 1
    assert result["issues"]["size_mismatch"] == 0
    sample = result["details"]["ledger_only_stale_samples"][0]
    assert sample["category"] == "ledger_only_stale"
    assert sample["opener_qty"] == 3.15
    assert sample["broker_qty"] == 3.22


def test_size_mismatch_kept_when_broker_state_diverge(tmp_path):
    """broker(3.22) 와 state(3.50) 가 서로 갈리면 실행 정합 우려 →
    ledger_only_stale 가 아니라 size_mismatch 로 유지돼야 한다."""
    log = tmp_path / "trade_log.json"
    state = tmp_path / "position_state.json"
    op = _opener(symbol="BNBUSDT", qty=3.15, price=714.11)
    _write_json(log, [op])
    _write_json(state, {
        "positions": {
            "BNBUSDT": {
                "symbol": "BNBUSDT", "side": "long", "quantity": 3.50,
                "avg_entry": 699.34, "updated_at": "2026-06-01T19:48:21+09:00",
            }
        }
    })
    broker = {"BNBUSDT": {"symbol": "BNBUSDT", "quantity": 3.22, "side": "long"}}
    result = run_audit(log_path=log, position_state_path=state, broker_positions=broker)
    assert result["issues"]["size_mismatch"] == 1
    assert result["issues"]["ledger_only_stale"] == 0


def test_side_conflict_blocks_ledger_only_stale(tmp_path):
    """Codex S1 가드: broker(long)·state(short) 가 같은 qty(3.22) 라도 side 가
    갈리면 실행 정합 우려 → ledger_only_stale(S2) 로 다운그레이드 금지, size_mismatch 유지."""
    log = tmp_path / "trade_log.json"
    state = tmp_path / "position_state.json"
    op = _opener(symbol="BNBUSDT", direction="LONG", qty=3.15, price=714.11)
    _write_json(log, [op])
    _write_json(state, {
        "positions": {
            "BNBUSDT": {
                "symbol": "BNBUSDT", "side": "short", "quantity": 3.22,
                "avg_entry": 699.34, "updated_at": "2026-06-01T19:48:21+09:00",
            }
        }
    })
    broker = {"BNBUSDT": {"symbol": "BNBUSDT", "quantity": 3.22, "side": "long"}}
    result = run_audit(log_path=log, position_state_path=state, broker_positions=broker)
    assert result["issues"]["ledger_only_stale"] == 0
    assert result["issues"]["size_mismatch"] == 1


def test_apply_fix_state_without_trade(tmp_path):
    log = tmp_path / "trade_log.json"
    state = tmp_path / "position_state.json"
    _write_json(log, [])
    _write_json(state, {
        "positions": {
            "STALEUSDT": {
                "symbol": "STALEUSDT", "side": "long", "quantity": 1.0,
                "avg_entry": 100.0, "updated_at": "2026-05-23T00:00:00+00:00",
            }
        }
    })
    result = run_audit(log_path=log, position_state_path=state, apply_fix=True)
    assert result["applied"] is True
    assert result["fixed"]["state_without_trade_removed"] == 1
    # 백업 생성
    backups = list(tmp_path.glob("position_state.bak_audit_*.json"))
    assert len(backups) == 1
    # 실제 state 비워졌는지 확인
    new_state = json.loads(state.read_text(encoding="utf-8"))
    assert new_state["positions"] == {}


def test_dry_run_does_not_modify(tmp_path):
    log = tmp_path / "trade_log.json"
    state = tmp_path / "position_state.json"
    state_payload = {
        "positions": {
            "STALEUSDT": {
                "symbol": "STALEUSDT", "side": "long", "quantity": 1.0,
                "avg_entry": 100.0, "updated_at": "2026-05-23T00:00:00+00:00",
            }
        }
    }
    _write_json(log, [])
    _write_json(state, state_payload)
    result = run_audit(log_path=log, position_state_path=state, apply_fix=False)
    assert result["applied"] is False
    # 파일 변경 없음
    assert json.loads(state.read_text(encoding="utf-8")) == state_payload


def test_empty_inputs_no_error(tmp_path):
    log = tmp_path / "trade_log.json"
    state = tmp_path / "position_state.json"
    result = run_audit(log_path=log, position_state_path=state)
    assert "error" in result
    assert result["total_trades"] == 0


def test_broker_cross_check_detects_broker_without_state(tmp_path):
    log = tmp_path / "trade_log.json"
    state = tmp_path / "position_state.json"
    _write_json(log, [])
    _write_json(state, {"positions": {}})

    class FakePos:
        quantity = 0.1

    broker_positions = {"SOLUSDT": FakePos()}
    result = run_audit(
        log_path=log,
        position_state_path=state,
        broker_positions=broker_positions,
    )
    types = {o["type"] for o in result["details"]["orphan_samples"]}
    assert "broker_without_state" in types


def test_broker_cross_check_detects_broker_without_trade(tmp_path):
    log = tmp_path / "trade_log.json"
    state = tmp_path / "position_state.json"
    _write_json(log, [])
    _write_json(state, {
        "positions": {
            "SOLUSDT": {
                "symbol": "SOLUSDT", "side": "long", "quantity": 0.01,
                "avg_entry": 85.92, "updated_at": "2026-05-25T23:04:35+09:00",
            }
        }
    })

    broker_positions = {"SOLUSDT": {"quantity": 0.01}}
    result = run_audit(
        log_path=log,
        position_state_path=state,
        broker_positions=broker_positions,
    )
    types = {o["type"] for o in result["details"]["orphan_samples"]}
    assert "broker_without_trade" in types
    assert result["broker_position_records"] == 1
