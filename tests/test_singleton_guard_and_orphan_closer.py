"""근본 원인 수정 단위테스트 (2026-05-24).

- singleton_guard: lock 파일 + PID alive 검사 + stale 정리 + atomic write
- orphan_closer: trade_log 미청산 opener 중 거래소 없는 종목 auto-close
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from engine.learn.review.orphan_closer import (
    auto_close_orphans,
    find_open_orphans,
    is_apply_enabled as orphan_apply_enabled,
    is_enabled as orphan_enabled,
)
from engine.infra.state.singleton_guard import (
    _pid_alive,
    _read_lock,
    _write_lock_atomic,
    is_enabled,
    lock_path,
)


# ── singleton_guard ────────────────────────────────────────────────────────


def test_is_enabled_default(monkeypatch):
    monkeypatch.delenv("CRYPTO_SINGLETON_GUARD_ENABLED", raising=False)
    assert is_enabled() is True


def test_is_enabled_off(monkeypatch):
    monkeypatch.setenv("CRYPTO_SINGLETON_GUARD_ENABLED", "0")
    assert is_enabled() is False


def test_lock_path_env(monkeypatch, tmp_path):
    p = tmp_path / "x.lock"
    monkeypatch.setenv("CRYPTO_SINGLETON_LOCK_PATH", str(p))
    assert lock_path() == p


def test_pid_alive_current_process():
    assert _pid_alive(os.getpid()) is True


def test_pid_alive_invalid():
    # PID 99999999 = 거의 확실히 없음
    assert _pid_alive(99999999) is False


def test_pid_alive_zero():
    assert _pid_alive(0) is False


def test_write_lock_atomic_success(tmp_path):
    p = tmp_path / "test.lock"
    assert _write_lock_atomic(p, 12345) is True
    assert _read_lock(p) == 12345


def test_write_lock_atomic_already_exists(tmp_path):
    p = tmp_path / "test.lock"
    p.write_text("999")
    # 이미 존재 → False
    assert _write_lock_atomic(p, 12345) is False
    # 기존 값 보존
    assert _read_lock(p) == 999


def test_read_lock_missing(tmp_path):
    assert _read_lock(tmp_path / "missing.lock") is None


def test_read_lock_corrupt(tmp_path):
    p = tmp_path / "bad.lock"
    p.write_text("not_a_number")
    assert _read_lock(p) is None


# ── orphan_closer ─────────────────────────────────────────────────────────


def _make_trade_log(path: Path, records: list[dict]):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(records))


def test_orphan_enabled_default(monkeypatch):
    monkeypatch.delenv("CRYPTO_ORPHAN_AUTO_CLOSE", raising=False)
    assert orphan_enabled() is True


def test_orphan_explicit_off(monkeypatch):
    monkeypatch.setenv("CRYPTO_ORPHAN_AUTO_CLOSE", "0")
    assert orphan_enabled() is False


def test_orphan_enabled_truthy(monkeypatch):
    monkeypatch.setenv("CRYPTO_ORPHAN_AUTO_CLOSE", "1")
    assert orphan_enabled() is True
    assert orphan_apply_enabled() is False


def test_orphan_apply_requires_manual_confirmation(monkeypatch):
    monkeypatch.setenv("CRYPTO_ORPHAN_AUTO_CLOSE", "1")
    monkeypatch.setenv("CRYPTO_ORPHAN_AUTO_CLOSE_APPLY", "1")
    monkeypatch.setenv(
        "CRYPTO_ORPHAN_AUTO_CLOSE_CONFIRM",
        "manual-reconciliation-approved",
    )
    assert orphan_apply_enabled() is True


def test_find_open_orphans_missing_file(tmp_path):
    p = tmp_path / "missing.json"
    out = find_open_orphans(p, ["BTCUSDT"])
    assert out == []


def test_find_open_orphans_basic(tmp_path):
    p = tmp_path / "trade_log.json"
    _make_trade_log(p, [
        {"id": "1", "symbol": "SOLUSDT", "side": "SELL", "direction": "SHORT",
         "qty": 1.0, "price": 100.0, "pair_id": None},
        {"id": "2", "symbol": "BTCUSDT", "side": "BUY", "direction": "LONG",
         "qty": 0.05, "price": 67000.0, "pair_id": None},
    ])
    # 거래소엔 BTCUSDT 만 있음 → SOLUSDT 가 orphan
    out = find_open_orphans(p, ["BTCUSDT"])
    assert len(out) == 1
    assert out[0]["symbol"] == "SOLUSDT"


def test_find_open_orphans_skips_paired(tmp_path):
    p = tmp_path / "trade_log.json"
    _make_trade_log(p, [
        {"id": "1", "symbol": "SOLUSDT", "side": "SELL", "direction": "SHORT",
         "qty": 1.0, "price": 100.0, "pair_id": None},
        # close 라인 — pair_id="1" → opener 1 매칭됨 (orphan 아님)
        {"id": "2", "symbol": "SOLUSDT", "side": "BUY", "direction": "SHORT",
         "qty": 1.0, "price": 99.0, "pair_id": "1"},
    ])
    out = find_open_orphans(p, [])
    assert out == []


def test_find_open_orphans_multiple_unmatched(tmp_path):
    p = tmp_path / "trade_log.json"
    _make_trade_log(p, [
        {"id": str(i), "symbol": "SOLUSDT", "side": "SELL", "direction": "SHORT",
         "qty": 1.0, "price": 100.0, "pair_id": None}
        for i in range(4)
    ])
    out = find_open_orphans(p, [])
    # 4건 모두 orphan
    assert len(out) == 4


def test_auto_close_disabled_returns_zero(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_ORPHAN_AUTO_CLOSE", "0")
    _make_trade_log(tmp_path / "log.json", [
        {"id": "1", "symbol": "SOLUSDT", "side": "SELL", "direction": "SHORT",
         "qty": 1.0, "price": 100.0, "pair_id": None},
    ])

    class _MockLogger:
        def __init__(self):
            self.calls = []

        def log_trade(self, **kw):
            self.calls.append(kw)

    ml = _MockLogger()
    out = auto_close_orphans(ml, ["BTCUSDT"], trade_log_path=tmp_path / "log.json")
    assert out == 0   # disabled
    assert ml.calls == []


def test_auto_close_enabled_without_apply_is_advisory_only(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_ORPHAN_AUTO_CLOSE", "1")
    _make_trade_log(tmp_path / "log.json", [
        {"id": "1", "symbol": "SOLUSDT", "side": "SELL", "direction": "SHORT",
         "qty": 1.0, "price": 100.0, "pair_id": None},
        {"id": "2", "symbol": "BTCUSDT", "side": "BUY", "direction": "LONG",
         "qty": 0.05, "price": 67000.0, "pair_id": None},
    ])

    class _MockLogger:
        def __init__(self):
            self.calls = []

        def log_trade(self, **kw):
            self.calls.append(kw)

    ml = _MockLogger()
    n = auto_close_orphans(
        ml, ["BTCUSDT"], mark_prices={"SOLUSDT": 105.0},
        trade_log_path=tmp_path / "log.json",
    )
    assert n == 0
    assert ml.calls == []


def test_auto_close_apply_records_after_manual_confirmation(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_ORPHAN_AUTO_CLOSE", "1")
    monkeypatch.setenv("CRYPTO_ORPHAN_AUTO_CLOSE_APPLY", "1")
    monkeypatch.setenv(
        "CRYPTO_ORPHAN_AUTO_CLOSE_CONFIRM",
        "manual-reconciliation-approved",
    )
    _make_trade_log(tmp_path / "log.json", [
        {"id": "1", "symbol": "SOLUSDT", "side": "SELL", "direction": "SHORT",
         "qty": 1.0, "price": 100.0, "pair_id": None},
        {"id": "2", "symbol": "BTCUSDT", "side": "BUY", "direction": "LONG",
         "qty": 0.05, "price": 67000.0, "pair_id": None},
    ])

    class _MockLogger:
        def __init__(self):
            self.calls = []

        def log_trade(self, **kw):
            self.calls.append(kw)

    ml = _MockLogger()
    n = auto_close_orphans(
        ml, ["BTCUSDT"], mark_prices={"SOLUSDT": 105.0},
        trade_log_path=tmp_path / "log.json",
    )
    assert n == 1
    assert len(ml.calls) == 1
    call = ml.calls[0]
    assert call["symbol"] == "SOLUSDT"
    assert call["direction"] == "SHORT"
    assert call["side"] == "BUY"   # SHORT 청산 = BUY
    assert call["price"] == 105.0   # mark price 사용
    assert call["note"] == "orphan_auto_close"


def test_auto_close_fallback_entry_price(tmp_path, monkeypatch):
    """mark_prices 없으면 entry_price 사용."""
    monkeypatch.setenv("CRYPTO_ORPHAN_AUTO_CLOSE", "1")
    monkeypatch.setenv("CRYPTO_ORPHAN_AUTO_CLOSE_APPLY", "1")
    monkeypatch.setenv(
        "CRYPTO_ORPHAN_AUTO_CLOSE_CONFIRM",
        "manual-reconciliation-approved",
    )
    _make_trade_log(tmp_path / "log.json", [
        {"id": "1", "symbol": "XRPUSDT", "side": "SELL", "direction": "SHORT",
         "qty": 100.0, "price": 0.5, "pair_id": None},
    ])

    class _MockLogger:
        calls: list = []

        def log_trade(self, **kw):
            self.calls.append(kw)

    ml = _MockLogger()
    n = auto_close_orphans(ml, [], trade_log_path=tmp_path / "log.json")
    assert n == 1
    assert ml.calls[0]["price"] == 0.5   # entry fallback


def test_auto_close_handles_module_function(tmp_path, monkeypatch):
    """trade_logger 가 module level log_trade 함수도 지원."""
    monkeypatch.setenv("CRYPTO_ORPHAN_AUTO_CLOSE", "1")
    monkeypatch.setenv("CRYPTO_ORPHAN_AUTO_CLOSE_APPLY", "1")
    monkeypatch.setenv(
        "CRYPTO_ORPHAN_AUTO_CLOSE_CONFIRM",
        "manual-reconciliation-approved",
    )
    _make_trade_log(tmp_path / "log.json", [
        {"id": "1", "symbol": "DOGEUSDT", "side": "BUY", "direction": "LONG",
         "qty": 1000.0, "price": 0.1, "pair_id": None},
    ])

    class _ModuleMock:
        """function 같은 모듈 객체."""
        calls = []
        def log_trade(self, **kw):
            self.calls.append(kw)

    mod = _ModuleMock()
    n = auto_close_orphans(mod, [], trade_log_path=tmp_path / "log.json")
    assert n == 1


def test_auto_close_skips_invalid_qty(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_ORPHAN_AUTO_CLOSE", "1")
    monkeypatch.setenv("CRYPTO_ORPHAN_AUTO_CLOSE_APPLY", "1")
    monkeypatch.setenv(
        "CRYPTO_ORPHAN_AUTO_CLOSE_CONFIRM",
        "manual-reconciliation-approved",
    )
    _make_trade_log(tmp_path / "log.json", [
        {"id": "1", "symbol": "SOLUSDT", "side": "SELL", "direction": "SHORT",
         "qty": 0.0, "price": 100.0, "pair_id": None},  # qty 0
        {"id": "2", "symbol": "BTCUSDT", "side": "BUY", "direction": "LONG",
         "qty": 0.05, "price": 0, "pair_id": None},  # price 0
    ])

    class _ML:
        calls = []
        def log_trade(self, **kw):
            self.calls.append(kw)

    ml = _ML()
    n = auto_close_orphans(ml, [], trade_log_path=tmp_path / "log.json")
    assert n == 0
