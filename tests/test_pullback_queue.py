"""R3-② SEQ QUEUE_PULLBACK in-process 풀백 대기큐 (observe) — pullback_queue.py.

핀: (1) default ON → observe queue records/evaluates without orders; explicit 0 opts out. (2) ON 시 R-relative target/
runaway 산출 정확. (3) watcher 가 reached/runaway/expired 를 올바르게 판정하고 해소 record 제거.
(4) 중복 enqueue 방지(첫 ts 보존). (5) 진입/주문 절대 안 함(observe — 반환값은 outcome dict 만).
"""
from datetime import datetime, timedelta, timezone

import pytest

from engine.execute.execution import pullback_queue as pbq


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    # 큐 상태 파일을 tmp 로 격리 + 매 테스트 초기화.
    monkeypatch.setattr(pbq, "_STATE_PATH", tmp_path / "pullback_queue.json")
    pbq.reset_state()
    yield
    pbq.reset_state()


def test_default_on_observes_without_orders(monkeypatch):
    monkeypatch.delenv("CRYPTO_PULLBACK_QUEUE_ENABLED", raising=False)
    assert pbq.is_pullback_queue_enabled() is True
    assert pbq.enqueue("BTCUSDT", "long", "Eng", 100.0, 95.0) is not None
    assert pbq.evaluate_pass(lambda s: 99.0) == []


def test_explicit_disable_is_noop(monkeypatch):
    monkeypatch.setenv("CRYPTO_PULLBACK_QUEUE_ENABLED", "0")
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
    # malformed SL direction (long stop above entry / short stop below) → None.
    assert pbq.compute_levels("long", 100.0, 105.0, k=0.5, runaway_k=1.0) is None
    assert pbq.compute_levels("short", 100.0, 95.0, k=0.5, runaway_k=1.0) is None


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
    assert pbq.evaluate_pass(lambda s: None) == []   # held (within TTL)
    assert pbq.evaluate_pass(lambda s: 95.0)[0]["outcome"] == "reached"


# ── deep-review 2026-06-11 회귀 ──
def test_crash_below_stop_is_invalidated_not_reached(monkeypatch):
    # long entry 100 stop 90 → 폭락 85(stop 아래)는 'reached'(호기)가 아니라 'invalidated'.
    _enable(monkeypatch)
    pbq.enqueue("BTCUSDT", "long", "Eng", 100.0, 90.0)
    out = pbq.evaluate_pass(lambda s: 85.0)
    assert out[0]["outcome"] == "invalidated"
    # short entry 100 stop 110 → 급등 115(stop 위)도 invalidated.
    pbq.enqueue("ETHUSDT", "short", "Eng", 100.0, 110.0)
    out = pbq.evaluate_pass(lambda s: 115.0)
    assert out[0]["outcome"] == "invalidated"


def test_ttl_fires_without_mark(monkeypatch):
    # mark 영구부재여도 TTL 경과 시 expired 로 해소(무한증식 차단).
    _enable(monkeypatch)
    monkeypatch.setenv("CRYPTO_PULLBACK_QUEUE_TTL_MIN", "30")
    past = datetime.now(timezone.utc) - timedelta(minutes=31)
    pbq.enqueue("BTCUSDT", "long", "Eng", 100.0, 90.0, now=past)
    out = pbq.evaluate_pass(lambda s: None)   # mark 부재
    assert out[0]["outcome"] == "expired"
    assert pbq.evaluate_pass(lambda s: None) == []  # 큐 비워짐


def test_save_failure_does_not_emit_outcomes(monkeypatch):
    # _save 실패 시 outcome 미커밋 → 다음 pass 재방출(이중카운트) 차단.
    _enable(monkeypatch)
    pbq.enqueue("BTCUSDT", "long", "Eng", 100.0, 90.0)
    _real_save = pbq._save
    pbq._save = lambda recs: False  # 저장 실패 시뮬
    try:
        assert pbq.evaluate_pass(lambda s: 95.0) == []   # save 실패 → outcome 버림
    finally:
        pbq._save = _real_save
    # save 복구 후 record 가 여전히 살아있어 한 번만 집계됨(이중카운트 없음).
    out = pbq.evaluate_pass(lambda s: 95.0)
    assert len(out) == 1 and out[0]["outcome"] == "reached"


def test_corrupt_ts_is_evicted(monkeypatch):
    _enable(monkeypatch)
    pbq.enqueue("BTCUSDT", "long", "Eng", 100.0, 90.0)
    # 큐 파일의 ts 를 손상시킴.
    import json as _json
    recs = _json.loads(pbq._STATE_PATH.read_text())
    recs[0]["enqueue_ts"] = "not-a-timestamp"
    pbq._STATE_PATH.write_text(_json.dumps(recs))
    out = pbq.evaluate_pass(lambda s: 100.0)  # no-man's mark
    assert out[0]["outcome"] == "expired"  # corrupt → evict
