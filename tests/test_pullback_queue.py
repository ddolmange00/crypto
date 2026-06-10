"""R3-② SEQ QUEUE_PULLBACK in-process 풀백 대기큐 (observe) — pullback_queue.py.

핀: (1) default OFF → enqueue/evaluate no-op (byte-identical). (2) ON 시 R-relative target/
runaway 산출 정확. (3) watcher 가 reached/runaway/expired 를 올바르게 판정하고 해소 record 제거.
(4) 중복 enqueue 방지(첫 ts 보존). (5) 진입/주문 절대 안 함(observe — 반환값은 outcome dict 만).
"""
from datetime import datetime, timedelta, timezone

import pytest

from engine.execution import pullback_queue as pbq


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    # 큐 상태 파일을 tmp 로 격리 + 매 테스트 초기화.
    monkeypatch.setattr(pbq, "_STATE_PATH", tmp_path / "pullback_queue.json")
    pbq.reset_state()
    yield
    pbq.reset_state()


def test_disabled_by_default_is_noop(monkeypatch):
    monkeypatch.delenv("CRYPTO_PULLBACK_QUEUE_ENABLED", raising=False)
    assert pbq.is_pullback_queue_enabled() is False
    assert pbq.enqueue("BTCUSDT", "long", "Eng", 100.0, 95.0) is None
    assert pbq.evaluate_pass(lambda s: 100.0) == []


def test_compute_levels_long_and_short():
    # long: target below entry (pull back toward stop), runaway above.
    t, r = pbq.compute_levels("long", 100.0, 90.0, k=0.5, runaway_k=1.0)
    assert t == 95.0 and r == 110.0  # entry-0.5*R, entry+1.0*R ; R=10
    # short: mirror.
    t, r = pbq.compute_levels("short", 100.0, 110.0, k=0.5, runaway_k=1.0)
    assert t == 105.0 and r == 90.0
    # degenerate (entry==stop) → None.
    assert pbq.compute_levels("long", 100.0, 100.0, k=0.5, runaway_k=1.0) is None


def _enable(monkeypatch):
    monkeypatch.setenv("CRYPTO_PULLBACK_QUEUE_ENABLED", "1")


def test_enqueue_then_reached(monkeypatch):
    _enable(monkeypatch)
    rec = pbq.enqueue("BTCUSDT", "long", "Eng", 100.0, 90.0)
    assert rec is not None and rec.target_level == 95.0
    # mark dipped to target → reached (would_enter).
    out = pbq.evaluate_pass(lambda s: 95.0)
    assert len(out) == 1 and out[0]["outcome"] == "reached"
    # record consumed.
    assert pbq.evaluate_pass(lambda s: 95.0) == []


def test_runaway_when_price_ran_the_signal_way(monkeypatch):
    _enable(monkeypatch)
    pbq.enqueue("ETHUSDT", "long", "Eng", 100.0, 90.0)  # runaway=110
    out = pbq.evaluate_pass(lambda s: 111.0)
    assert out[0]["outcome"] == "runaway"


def test_expired_after_ttl(monkeypatch):
    _enable(monkeypatch)
    monkeypatch.setenv("CRYPTO_PULLBACK_QUEUE_TTL_MIN", "30")
    past = datetime.now(timezone.utc) - timedelta(minutes=31)
    pbq.enqueue("BTCUSDT", "long", "Eng", 100.0, 90.0, now=past)
    # mark between target(95) and runaway(110) → neither reached nor runaway, but TTL passed.
    out = pbq.evaluate_pass(lambda s: 100.0)
    assert out[0]["outcome"] == "expired"


def test_pending_held_when_no_resolution(monkeypatch):
    _enable(monkeypatch)
    pbq.enqueue("BTCUSDT", "long", "Eng", 100.0, 90.0)
    # mark in no-man's land, within TTL → held, no outcome.
    assert pbq.evaluate_pass(lambda s: 100.0) == []
    # still queued.
    assert pbq.evaluate_pass(lambda s: 95.0)[0]["outcome"] == "reached"


def test_duplicate_enqueue_preserves_first(monkeypatch):
    _enable(monkeypatch)
    r1 = pbq.enqueue("BTCUSDT", "long", "Eng", 100.0, 90.0)
    r2 = pbq.enqueue("BTCUSDT", "long", "Eng", 101.0, 91.0)  # same key → ignored
    assert r1 is not None and r2 is None


def test_mark_unavailable_holds_record(monkeypatch):
    _enable(monkeypatch)
    pbq.enqueue("BTCUSDT", "long", "Eng", 100.0, 90.0)
    assert pbq.evaluate_pass(lambda s: None) == []   # held
    assert pbq.evaluate_pass(lambda s: 95.0)[0]["outcome"] == "reached"
