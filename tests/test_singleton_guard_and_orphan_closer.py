"""근본 원인 수정 단위테스트 (2026-05-24, 2026-06-22 flock 재설계).

- singleton_guard: fcntl.flock(LOCK_EX|LOCK_NB) 더블인스턴스 차단 — lock 파일 unlink 안 함,
  fd 를 프로세스 생존 동안 보유, OS 가 사망 시 flock 자동 해제(stale 정리·O_EXCL 불필요).
  동시 N 프로세스 acquire → 정확히 1개만 성공을 서브프로세스 stress(barrier 동기화)로 검증.
- orphan_closer: trade_log 미청산 opener 중 거래소 없는 종목 auto-close
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from engine.learn.review.orphan_closer import (
    auto_close_orphans,
    find_open_orphans,
    is_apply_enabled as orphan_apply_enabled,
    is_enabled as orphan_enabled,
)
from engine.infra.state.singleton_guard import (
    _read_lock,
    is_enabled,
    lock_path,
)

try:
    import fcntl  # noqa: F401  (POSIX flock 가용성 — 스트레스 테스트 skip 판정용)
    _HAS_FCNTL = True
except ImportError:  # pragma: no cover - non-POSIX
    _HAS_FCNTL = False

_REPO_ROOT = Path(__file__).resolve().parents[1]

# 자식 프로세스: singleton_guard 만 import(가벼운 의존) 후 acquire 시도.
#   - 락 획득 성공 → "ACQUIRED" 출력 + SG_HOLD_SEC 동안 보유 후 exit 0
#   - 다른 인스턴스 보유 → acquire_or_exit 가 sys.exit(2)
#   - guard 비활성(env=0) → None 반환 → "DISABLED" 출력 + exit 3
_CHILD_SCRIPT = textwrap.dedent(
    """
    import os, sys, time
    from engine.infra.state.singleton_guard import acquire_or_exit
    # barrier: 모든 워커가 import 를 끝낸 뒤 동시에 acquire 를 호출하도록 동기화(최대 contention).
    _bar = os.environ.get("SG_BARRIER")
    if _bar:
        _deadline = time.time() + 10.0
        while not os.path.exists(_bar):
            if time.time() > _deadline:
                print("BARRIER_TIMEOUT", flush=True)
                sys.exit(4)
            time.sleep(0.003)
    r = acquire_or_exit()
    if r is None:
        print("DISABLED", flush=True)
        sys.exit(3)
    print("ACQUIRED", flush=True)
    time.sleep(float(os.environ.get("SG_HOLD_SEC", "1.5")))
    sys.exit(0)
    """
)


def _spawn_singleton_child(lock_file, hold_sec=1.5, enabled=True, barrier=None):
    """singleton_guard.acquire_or_exit 를 호출하는 자식 프로세스 1개 기동(Popen).

    barrier 지정 시 자식은 그 파일이 생길 때까지 대기 후 acquire — 동시 호출 동기화용.
    """
    env = dict(os.environ)
    env["CRYPTO_SINGLETON_LOCK_PATH"] = str(lock_file)
    env["CRYPTO_SINGLETON_GUARD_ENABLED"] = "1" if enabled else "0"
    env["SG_HOLD_SEC"] = str(hold_sec)
    if barrier is not None:
        env["SG_BARRIER"] = str(barrier)
    env["PYTHONPATH"] = str(_REPO_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.Popen(
        [sys.executable, "-c", _CHILD_SCRIPT],
        cwd=str(_REPO_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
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


def test_lock_path_default_not_world_writable_tmp(monkeypatch):
    """기본 lock 은 절대경로 + world-writable /tmp 밖(Codex 019eeebc S0/S1: tmp-cleaner·심링크 회피)."""
    monkeypatch.delenv("CRYPTO_SINGLETON_LOCK_PATH", raising=False)
    lp = lock_path()
    assert lp.is_absolute()
    assert not str(lp).startswith("/tmp/"), f"기본 lock 이 /tmp 에 있으면 안 됨: {lp}"


# ── flock 기반 더블인스턴스 차단 (2026-06-22 재설계: O_EXCL+unlink TOCTOU → flock) ──
#
# 핵심 불변식: 동시 N 프로세스가 같은 lock 을 acquire 해도 **정확히 1개만** 성공한다.
# flock 은 fd 에 묶여 프로세스 사망 시 OS 가 자동 해제 → stale-lock false-block 도 없다.
# NFS 등 일부 네트워크 FS 는 flock 미보장 — lock 경로는 로컬(/tmp·tmp_path)이어야 한다.


@pytest.mark.skipif(not _HAS_FCNTL, reason="flock requires POSIX fcntl")
def test_singleton_concurrent_only_one_acquires(tmp_path):
    """barrier 동기화 + stale-PID 사전주입 동시 N 프로세스 → 정확히 1개만 acquire.

    원래 버그(두 봇이 같은 stale lock 을 읽고 동시 진행 = 더블인스턴스)를 직접 재현·반증한다:
    lock 파일에 죽은 PID 를 미리 심고(stale-simultaneous 전제), barrier 로 모든 워커의 acquire
    호출을 동시화해 contention 창을 최대화한다. flock 은 파일 내용과 무관하므로 stale PID 는 무력.
    (Codex 019eeebc S2: 단일 wave·비동기 stress 는 false-green 가능 → barrier·preseed·다회 반복.)
    """
    lock = tmp_path / "concurrent.lock"
    n = 6
    for iteration in range(2):
        # stale lock 사전주입 — 죽은 PID(원래 TOCTOU 의 전제). flock 으로 무력화돼야 한다.
        lock.write_text("999999\n")
        barrier = tmp_path / f"go_{iteration}"
        procs = [
            _spawn_singleton_child(lock, hold_sec=1.0, barrier=barrier)
            for _ in range(n)
        ]
        # 모든 자식이 import 를 끝내고 barrier spin 에 들어갈 시간을 준 뒤 일제 release.
        time.sleep(0.6)
        barrier.write_text("go")

        results = []
        for p in procs:
            out, _err = p.communicate(timeout=30)
            results.append((p.returncode, (out or "").strip()))

        acquired = [r for r in results if r[0] == 0 and "ACQUIRED" in r[1]]
        blocked = [r for r in results if r[0] == 2]
        assert len(acquired) == 1, f"[iter {iteration}] 정확히 1개 acquire 여야 함: {results}"
        assert len(blocked) == n - 1, f"[iter {iteration}] {n - 1}개 차단이어야 함: {results}"


@pytest.mark.skipif(not _HAS_FCNTL, reason="flock requires POSIX fcntl")
def test_singleton_released_on_clean_exit(tmp_path):
    """정상 종료 시 락 해제 → 다음 기동이 false-block 없이 acquire.

    lock 파일은 unlink 하지 않으므로 파일은 남지만(이전 PID 보유) flock 은 풀려 있어야 한다.
    """
    lock = tmp_path / "clean.lock"
    a = _spawn_singleton_child(lock, hold_sec=0.0)
    out_a, _ = a.communicate(timeout=30)
    assert a.returncode == 0 and "ACQUIRED" in out_a

    assert lock.exists(), "정상 종료 후에도 lock 파일은 rendezvous inode 로 유지되어야 함"

    b = _spawn_singleton_child(lock, hold_sec=0.0)
    out_b, _ = b.communicate(timeout=30)
    assert b.returncode == 0 and "ACQUIRED" in out_b, "정상종료 후 stale-lock false-block 발생"


@pytest.mark.skipif(not _HAS_FCNTL, reason="flock requires POSIX fcntl")
def test_singleton_released_on_sigkill(tmp_path):
    """SIGKILL(atexit·flock LOCK_UN 미실행)에도 OS 가 flock 자동 해제 → 다음 기동 acquire 성공.

    이것이 stale-lock 정리 로직을 제거할 수 있는 근거(OS-level 자동해제)다.
    """
    lock = tmp_path / "sigkill.lock"
    a = _spawn_singleton_child(lock, hold_sec=30.0)
    line = a.stdout.readline()  # 락 획득 확인까지 블록
    assert "ACQUIRED" in line, f"홀더가 락을 못 잡음: {line!r}"

    a.kill()  # SIGKILL — 클린업 핸들러 우회
    a.wait(timeout=10)

    b = _spawn_singleton_child(lock, hold_sec=0.0)
    out_b, _ = b.communicate(timeout=30)
    assert b.returncode == 0 and "ACQUIRED" in out_b, "SIGKILL 후 OS 자동해제가 안 됨(stale block)"


@pytest.mark.skipif(not _HAS_FCNTL, reason="flock requires POSIX fcntl")
def test_singleton_disabled_creates_no_lock(tmp_path):
    """guard 비활성(env=0) → None 반환, lock 파일 미생성."""
    lock = tmp_path / "disabled.lock"
    a = _spawn_singleton_child(lock, hold_sec=0.0, enabled=False)
    out_a, _ = a.communicate(timeout=30)
    assert a.returncode == 3 and "DISABLED" in out_a
    assert not lock.exists(), "비활성 시 lock 파일을 만들면 안 됨"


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
