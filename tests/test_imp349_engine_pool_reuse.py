"""IMP-349 — 시그널 엔진 풀 캐싱 + scan 직렬화 락.

검증:
- _signal_engine_pool_reuse_enabled 플래그 파싱(default ON / OFF 토큰)
- _run_scan_once 래퍼: 데몬=blocking 실행, 수동 try_lock=busy 시 skip(None), impl 위임
- 락 점유 중 try_lock 호출은 impl 미실행
"""
from __future__ import annotations

import threading
import time

import bot_app.scan as bot  # P8 Tier5b: scan core(_run_scan_once/_impl)가 bot_scan 로 이동(patch 네임스페이스 정합)


def test_pool_reuse_flag_default_on(monkeypatch):
    monkeypatch.delenv("CRYPTO_SIGNAL_ENGINE_POOL_REUSE", raising=False)
    assert bot._signal_engine_pool_reuse_enabled() is True


def test_pool_reuse_flag_off_tokens(monkeypatch):
    for tok in ("0", "false", "no", "off", "OFF", "False"):
        monkeypatch.setenv("CRYPTO_SIGNAL_ENGINE_POOL_REUSE", tok)
        assert bot._signal_engine_pool_reuse_enabled() is False, tok
    for tok in ("1", "true", "yes", "on"):
        monkeypatch.setenv("CRYPTO_SIGNAL_ENGINE_POOL_REUSE", tok)
        assert bot._signal_engine_pool_reuse_enabled() is True, tok


def test_scan_wrapper_delegates_to_impl(monkeypatch):
    calls = []
    monkeypatch.setattr(bot, "_run_scan_once_impl", lambda: calls.append(1) or "OK")
    assert bot._run_scan_once() == "OK"
    assert calls == [1]


def test_scan_wrapper_try_lock_skips_when_busy(monkeypatch):
    """락이 점유 중이면 try_lock=True 호출은 impl 미실행하고 None 반환(메인스레드 블로킹 방지)."""
    impl_calls = []
    monkeypatch.setattr(bot, "_run_scan_once_impl", lambda: impl_calls.append(1) or "ran")

    # 다른 스레드가 락을 잡고 잠시 보유
    holding = threading.Event()
    release = threading.Event()

    def _holder():
        bot._scan_execution_lock.acquire()
        holding.set()
        release.wait(2.0)
        bot._scan_execution_lock.release()

    t = threading.Thread(target=_holder)
    t.start()
    try:
        assert holding.wait(2.0)
        # 락 점유 중 → try_lock 은 skip
        assert bot._run_scan_once(try_lock=True) is None
        assert impl_calls == []          # impl 미실행
    finally:
        release.set()
        t.join(2.0)

    # 락 해제 후엔 정상 실행
    assert bot._run_scan_once(try_lock=True) == "ran"
    assert impl_calls == [1]


def test_scan_wrapper_blocking_waits_for_lock(monkeypatch):
    """blocking(데몬) 호출은 락이 풀릴 때까지 기다렸다가 실행(skip 안 함)."""
    impl_calls = []
    monkeypatch.setattr(bot, "_run_scan_once_impl", lambda: impl_calls.append(1) or "ran")

    bot._scan_execution_lock.acquire()
    result_box = {}

    def _blocking_call():
        result_box["r"] = bot._run_scan_once()  # try_lock=False → blocking

    t = threading.Thread(target=_blocking_call)
    t.start()
    time.sleep(0.2)
    assert impl_calls == []               # 아직 락 점유 → 대기 중
    bot._scan_execution_lock.release()
    t.join(2.0)
    assert result_box["r"] == "ran"
    assert impl_calls == [1]
