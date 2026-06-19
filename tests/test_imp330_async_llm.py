"""IMP-330: monitor 동기 분리 — 비동기 LLM worker queue/pop + stale guard.

propose(LLM)를 worker thread 로 분리해 monitor 빠른 루프(SL/TP 집행)가 LLM 동기
대기에 막히지 않게 한다. 여기서는 queue/pop 의 stale guard 단위 동작을 검증한다
(worker→result→pop 의 1회성·max_age·opened_at 재진입 차단).
"""
from __future__ import annotations

import time
from unittest.mock import MagicMock

from engine.learn.ai_native.orchestrator import AINativeOrchestrator


def _orch() -> AINativeOrchestrator:
    return AINativeOrchestrator(MagicMock())


def test_pop_roundtrip_and_one_shot():
    o = _orch()
    pos = MagicMock()
    pos.opened_at = "2026-06-03T16:00:00"
    o._eval_results[("BTCUSDT", "LONG")] = ("RESP", pos.opened_at, time.time())
    assert o.pop_ready_proposal("BTCUSDT", "LONG", pos) == "RESP"
    # 1회성 — 재pop 은 None (중복 적용 방지)
    assert o.pop_ready_proposal("BTCUSDT", "LONG", pos) is None


def test_pop_stale_max_age_drops():
    o = _orch()
    pos = MagicMock()
    pos.opened_at = "t"
    o._eval_results[("BTCUSDT", "LONG")] = ("RESP", "t", time.time() - 100.0)
    assert o.pop_ready_proposal("BTCUSDT", "LONG", pos, max_age_sec=15.0) is None


def test_pop_stale_opened_at_mismatch_drops():
    """재진입(opened_at 다름) 시 옛 제안을 새 포지션에 적용하지 않는다 (codex S1 guard)."""
    o = _orch()
    pos_new = MagicMock()
    pos_new.opened_at = "new"
    o._eval_results[("BTCUSDT", "LONG")] = ("RESP", "old", time.time())
    assert o.pop_ready_proposal("BTCUSDT", "LONG", pos_new) is None


def test_pop_empty_returns_none():
    o = _orch()
    assert o.pop_ready_proposal("BTCUSDT", "LONG", MagicMock()) is None


def test_enqueue_nonblocking_full_drops():
    """큐 full 이면 enqueue 가 False(drop) — SL 집행을 막지 않는다(non-blocking)."""
    o = _orch()
    for _ in range(64):  # maxsize=64
        o._eval_queue.put_nowait((None, {}))
    assert o.enqueue_position_eval(MagicMock()) is False


def test_enqueue_accepts_when_room():
    o = _orch()
    assert o.enqueue_position_eval(MagicMock()) is True
    assert o._eval_queue.qsize() == 1


def test_imp330_s1_2_enqueue_carries_timestamp():
    """S1-2: enqueue task 에 enqueue 시각이 실린다(3-tuple) — 신선도 판정의 기준."""
    o = _orch()
    t0 = time.time()
    o.enqueue_position_eval(MagicMock())
    item = o._eval_queue.get_nowait()
    assert len(item) == 3
    _position, _kwargs, enq_ts = item
    assert isinstance(enq_ts, float)
    assert enq_ts >= t0


def test_imp330_s1_2_worker_stores_enqueue_time_not_completion(monkeypatch):
    """S1-2 회귀방지: worker 가 결과에 'enqueue 시각'을 저장한다(완료 시각 아님).
    backlog 로 enqueue→완료 사이 지연이 커도 pop 의 max_age 가 snapshot(데이터) 신선도
    기준으로 stale 을 잡도록 — 완료 시각을 저장하면 옛 제안이 '방금 완료'로 통과해버린다."""
    o = _orch()
    pos = MagicMock()
    pos.opened_at = "x"
    pos.symbol = "BTCUSDT"
    pos.side = "LONG"

    def _slow_propose(position, **kw):  # 완료 시각이 enqueue 보다 확실히 늦도록
        time.sleep(0.06)
        return "RESP"

    monkeypatch.setattr(o, "propose_position_action", _slow_propose)
    enq_before = time.time()
    o.enqueue_position_eval(pos)
    enq_after = time.time()
    o.start_eval_worker()
    deadline = time.time() + 2.0
    while time.time() < deadline:
        with o._eval_results_lock:
            if ("BTCUSDT", "LONG") in o._eval_results:
                break
        time.sleep(0.01)
    o.stop_eval_worker()
    with o._eval_results_lock:
        item = o._eval_results.get(("BTCUSDT", "LONG"))
    assert item is not None, "worker 가 결과를 저장하지 못함"
    _resp, _opened, stored_ts = item
    # 저장된 ts 는 enqueue 구간 안 (완료 시각 enq+0.06 이 아님)
    assert enq_before <= stored_ts <= enq_after
