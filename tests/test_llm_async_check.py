"""Tests for utils/llm_async_check.py — fire-and-forget + asyncio variants."""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest

import trade.learn.ai_native.llm_advisor as adv
import utils.llm_async_check as ac


@pytest.fixture
def patched_log(monkeypatch, tmp_path):
    p = tmp_path / "log.jsonl"
    monkeypatch.setattr(adv, "_LLM_LOG_PATH", p)
    monkeypatch.setattr(adv, "_LLM_ENABLED", True)
    monkeypatch.setattr(ac, "_ENTRY_PC_ENABLED", True)
    monkeypatch.setattr(ac, "_EXIT_SANITY_ENABLED", True)
    monkeypatch.setenv("CRYPTO_LLM_ENTRY_PC_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_LLM_EXIT_SANITY_ENABLED", "1")
    return p


def _mock_ollama(monkeypatch, response: str):
    def _fake(prompt, model=None, timeout_s=None, num_predict=200, temperature=0.2):
        return response

    monkeypatch.setattr(adv, "_ollama_generate", _fake)


def test_entry_post_check_fire_and_forget_returns_thread(monkeypatch, patched_log):
    _mock_ollama(monkeypatch, "VERDICT: APPROVE\nCONFIDENCE: 0.9\nREASON: ok\n")
    th = ac.run_entry_post_check(
        symbol="BTCUSDT",
        signal_meta={"side": "long", "entry_price": 1.0, "stop_loss": 0.9,
                     "take_profit_1": 1.2},
        market_meta={"regime": "bull"},
        join=True, join_timeout=5.0,
    )
    assert th is not None
    assert not th.is_alive()  # joined
    # jsonl 기록 확인
    rows = [json.loads(l) for l in patched_log.read_text().splitlines() if l]
    assert any(r["context"] == "entry_sanity" for r in rows)


def test_entry_post_check_disabled_returns_none(monkeypatch, patched_log):
    monkeypatch.setenv("CRYPTO_LLM_ENTRY_PC_ENABLED", "0")
    th = ac.run_entry_post_check(symbol="X", signal_meta={})
    assert th is None


def test_exit_post_check_fire_and_forget(monkeypatch, patched_log):
    _mock_ollama(monkeypatch, "VERDICT: APPROVE\nCONFIDENCE: 0.8\nREASON: ok\n")
    th = ac.run_exit_post_check(
        symbol="ETHUSDT",
        exit_reason="TP1_HIT",
        position_meta={"side": "long", "pnl_pct": 0.01},
        join=True, join_timeout=5.0,
    )
    assert th is not None
    rows = [json.loads(l) for l in patched_log.read_text().splitlines() if l]
    assert any(r["context"] == "exit_sanity" for r in rows)


def test_exit_post_check_disabled(monkeypatch, patched_log):
    monkeypatch.setenv("CRYPTO_LLM_EXIT_SANITY_ENABLED", "0")
    th = ac.run_exit_post_check(
        symbol="X", exit_reason="HARD_SL_HIT", position_meta={},
    )
    assert th is None


def test_latency_zero_for_caller(monkeypatch, patched_log):
    """fire-and-forget 은 caller 입장에서 즉시 (~0s) return — Ollama가 felt slow 해도."""
    def _slow(*a, **kw):
        time.sleep(2.0)
        return "VERDICT: APPROVE\nCONFIDENCE: 0.5\nREASON: x\n"

    monkeypatch.setattr(adv, "_ollama_generate", _slow)

    t0 = time.time()
    th = ac.run_entry_post_check(symbol="X", signal_meta={"side": "long"})
    elapsed = time.time() - t0
    assert elapsed < 0.5  # caller blocked << 0.5s
    assert th is not None
    th.join(timeout=5.0)


def test_blocking_exit_sanity_returns_verdict(monkeypatch, patched_log):
    _mock_ollama(monkeypatch, "VERDICT: REJECT\nCONFIDENCE: 0.8\nREASON: noise wick\n")
    v = ac.ask_exit_sanity_blocking(
        "BTCUSDT", "HARD_SL_HIT",
        {"side": "long", "entry_price": 100, "current_price": 97, "pnl_pct": -0.03},
    )
    assert v is not None
    assert v.approve is False
    assert v.fallback is False


def test_blocking_exit_sanity_disabled_returns_none(monkeypatch, patched_log):
    monkeypatch.setenv("CRYPTO_LLM_EXIT_SANITY_ENABLED", "0")
    v = ac.ask_exit_sanity_blocking("X", "TP1_HIT", {})
    assert v is None


def test_async_entry_post_check(monkeypatch, patched_log):
    _mock_ollama(monkeypatch, "VERDICT: APPROVE\nCONFIDENCE: 0.7\nREASON: ok\n")

    async def _run():
        await ac.run_entry_post_check_async(
            symbol="ASYNC", signal_meta={"side": "long"},
        )

    asyncio.run(_run())
    rows = [json.loads(l) for l in patched_log.read_text().splitlines() if l]
    assert any(r["symbol"] == "ASYNC" for r in rows)


def test_async_exit_post_check(monkeypatch, patched_log):
    _mock_ollama(monkeypatch, "VERDICT: APPROVE\nCONFIDENCE: 0.6\nREASON: ok\n")

    async def _run():
        await ac.run_exit_post_check_async(
            symbol="ASX", exit_reason="TIME_STOP", position_meta={},
        )

    asyncio.run(_run())
    rows = [json.loads(l) for l in patched_log.read_text().splitlines() if l]
    assert any(r["symbol"] == "ASX" for r in rows)


def test_thread_exception_absorbed(monkeypatch, patched_log):
    """ask_entry_sanity_check 가 raise 해도 caller 영향 없음."""
    def _boom(*a, **kw):
        raise RuntimeError("ollama boom")

    monkeypatch.setattr(adv, "_ollama_generate", _boom)
    th = ac.run_entry_post_check(symbol="X", signal_meta={"side": "long"},
                                  join=True, join_timeout=5.0)
    # 호출 자체는 성공 (예외는 advisor 내부 graceful fallback 처리됨)
    assert th is not None


def test_retention_prune_via_logging(monkeypatch, tmp_path):
    """_log_verdict 가 _LOG_PRUNE_INTERVAL 호출마다 자동 prune 트리거."""
    p = tmp_path / "log.jsonl"
    monkeypatch.setattr(adv, "_LLM_LOG_PATH", p)
    monkeypatch.setattr(adv, "_LLM_ENABLED", True)
    monkeypatch.setattr(adv, "_LOG_PRUNE_INTERVAL", 2)
    monkeypatch.setattr(adv, "_LOG_RETENTION_DAYS", 1)
    monkeypatch.setattr(adv, "_log_call_counter", 0)
    # pre-seed old entry
    old_ts = time.time() - 10 * 86400.0
    with p.open("w") as f:
        f.write(json.dumps({"ts": old_ts, "context": "old"}) + "\n")

    def _fake(prompt, model=None, timeout_s=None, num_predict=200, temperature=0.2):
        return "VERDICT: APPROVE\nCONFIDENCE: 0.5\nREASON: x\n"

    monkeypatch.setattr(adv, "_ollama_generate", _fake)

    # 2회 호출 = _LOG_PRUNE_INTERVAL 도달
    adv.ask_entry_sanity_check("A", {"side": "long"})
    adv.ask_entry_sanity_check("B", {"side": "long"})
    # 결과: old entry 가 prune 되어 있어야 함
    lines = [json.loads(l) for l in p.read_text().splitlines() if l]
    assert not any(r.get("context") == "old" for r in lines)
