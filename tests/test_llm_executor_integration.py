"""Executor → LLM entry post-check 결선 검증.

- 진입 path 직접 차단 X (LLM 결과 무관 status=filled 보장)
- fire-and-forget — latency 영향 0
- env 비활성 시 wire-in skip
- LLM 호출 자체 fail 시 graceful (filled 그대로)
"""
from __future__ import annotations

import time

import pytest

from config.settings import Settings
from engine.execute.execution.executor import Executor
from engine.execute.execution.paper_broker import PaperBroker
from engine.risk.risk.risk_engine import RiskContext, RiskEngine
from trade.strategy.engines.trend_pullback import TradeSignal

import engine.llm_advisor as adv
import utils.llm_async_check as ac


@pytest.fixture(autouse=True)
def _disable_new_entry_gates(monkeypatch):
    # LLM post-check 결선 검증은 fill 발생을 전제. 2026-05-29 default-ON 전환된
    # fee_edge/stop_floor 게이트가 RR=1 테스트 신호를 차단하지 않도록 OFF 고정.
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "0")


@pytest.fixture
def patched_log(monkeypatch, tmp_path):
    p = tmp_path / "log.jsonl"
    monkeypatch.setattr(adv, "_LLM_LOG_PATH", p)
    monkeypatch.setattr(adv, "_LLM_ENABLED", True)
    monkeypatch.setattr(ac, "_ENTRY_PC_ENABLED", True)
    monkeypatch.setenv("CRYPTO_LLM_ENTRY_PC_ENABLED", "1")
    # 첫 호출 flag 리셋 (다른 테스트와 격리)
    monkeypatch.setattr(ac, "_first_entry_logged", False)
    return p


def _make_signal(score: float = 85, **kw):
    base = dict(
        symbol="BTCUSDT",
        side="long",
        entry_price=100,
        stop_loss=95,
        take_profit_1=105,
        take_profit_2=110,
        reason="test",
        analysis_score=score,
    )
    base.update(kw)
    return TradeSignal(**base)


def test_executor_fires_llm_post_check_on_fill(monkeypatch, tmp_path, patched_log):
    """발주 FILLED → LLM thread 발사 + jsonl 한 줄 기록."""
    seen = {"calls": 0}

    def _fake(prompt, model=None, timeout_s=None, num_predict=200, temperature=0.2):
        seen["calls"] += 1
        return "VERDICT: APPROVE\nCONFIDENCE: 0.85\nREASON: ok\n"

    monkeypatch.setattr(adv, "_ollama_generate", _fake)

    settings = Settings(paper_order_log=tmp_path / "orders.jsonl").validate()
    broker = PaperBroker(settings)
    executor = Executor(settings, broker, RiskEngine(settings))
    ctx = RiskContext(
        equity=broker.cash_balance,
        open_positions=broker.positions,
        mark_prices={"BTCUSDT": 100},
    )
    report = executor.execute_signal(_make_signal(), ctx)
    assert report.status == "filled"
    # daemon thread 가 완료할 시간 부여.
    for _ in range(20):
        if seen["calls"] >= 1:
            break
        time.sleep(0.1)
    assert seen["calls"] == 1


def test_executor_latency_unaffected_by_slow_ollama(monkeypatch, tmp_path, patched_log):
    """Ollama 가 2초 걸려도 executor.execute_signal 은 즉시 return (~ms)."""
    def _slow(prompt, **kw):
        time.sleep(2.0)
        return "VERDICT: APPROVE\nCONFIDENCE: 0.5\nREASON: ok\n"

    monkeypatch.setattr(adv, "_ollama_generate", _slow)

    settings = Settings(paper_order_log=tmp_path / "orders.jsonl").validate()
    broker = PaperBroker(settings)
    executor = Executor(settings, broker, RiskEngine(settings))
    ctx = RiskContext(
        equity=broker.cash_balance,
        open_positions=broker.positions,
        mark_prices={"BTCUSDT": 100},
    )
    t0 = time.time()
    report = executor.execute_signal(_make_signal(), ctx)
    elapsed = time.time() - t0
    assert report.status == "filled"
    assert elapsed < 0.5, f"executor.execute_signal blocked {elapsed:.2f}s (latency leak)"


def test_executor_does_not_block_on_llm_reject(monkeypatch, tmp_path, patched_log):
    """LLM REJECT 라도 진입 path 차단 절대 X."""
    def _reject(prompt, **kw):
        return "VERDICT: REJECT\nCONFIDENCE: 0.95\nREASON: bad setup\n"

    monkeypatch.setattr(adv, "_ollama_generate", _reject)

    settings = Settings(paper_order_log=tmp_path / "orders.jsonl").validate()
    broker = PaperBroker(settings)
    executor = Executor(settings, broker, RiskEngine(settings))
    ctx = RiskContext(
        equity=broker.cash_balance,
        open_positions=broker.positions,
        mark_prices={"BTCUSDT": 100},
    )
    report = executor.execute_signal(_make_signal(), ctx)
    assert report.status == "filled"
    assert "BTCUSDT" in broker.positions


def test_executor_disabled_env_skips_llm(monkeypatch, tmp_path, patched_log):
    monkeypatch.setenv("CRYPTO_LLM_ENTRY_PC_ENABLED", "0")
    seen = {"calls": 0}

    def _fake(prompt, **kw):
        seen["calls"] += 1
        return "VERDICT: APPROVE\nCONFIDENCE: 0.5\nREASON: ok\n"

    monkeypatch.setattr(adv, "_ollama_generate", _fake)

    settings = Settings(paper_order_log=tmp_path / "orders.jsonl").validate()
    broker = PaperBroker(settings)
    executor = Executor(settings, broker, RiskEngine(settings))
    ctx = RiskContext(
        equity=broker.cash_balance,
        open_positions=broker.positions,
        mark_prices={"BTCUSDT": 100},
    )
    report = executor.execute_signal(_make_signal(), ctx)
    assert report.status == "filled"
    time.sleep(0.3)
    assert seen["calls"] == 0


def test_executor_llm_failure_graceful(monkeypatch, tmp_path, patched_log):
    """Ollama raise → executor 영향 0 (filled)."""
    def _boom(prompt, **kw):
        raise RuntimeError("ollama down")

    monkeypatch.setattr(adv, "_ollama_generate", _boom)

    settings = Settings(paper_order_log=tmp_path / "orders.jsonl").validate()
    broker = PaperBroker(settings)
    executor = Executor(settings, broker, RiskEngine(settings))
    ctx = RiskContext(
        equity=broker.cash_balance,
        open_positions=broker.positions,
        mark_prices={"BTCUSDT": 100},
    )
    report = executor.execute_signal(_make_signal(), ctx)
    assert report.status == "filled"


def test_executor_blocked_signal_does_not_fire_llm(monkeypatch, tmp_path, patched_log):
    """차단된 진입(invalid SL 등 진짜 -EV/safety 블록)에는 LLM 호출 발생 안 함.
    P1a(2026-06-29): 구 'grade C 차단' 은 폐기됨(C=scout 진입) → 차단 사례를 invalid SL(롱인데 SL>entry)로 교체."""
    seen = {"calls": 0}

    def _fake(prompt, **kw):
        seen["calls"] += 1
        return "VERDICT: APPROVE\nCONFIDENCE: 0.5\nREASON: ok\n"

    monkeypatch.setattr(adv, "_ollama_generate", _fake)

    settings = Settings(paper_order_log=tmp_path / "orders.jsonl").validate()
    broker = PaperBroker(settings)
    executor = Executor(settings, broker, RiskEngine(settings))
    ctx = RiskContext(
        equity=broker.cash_balance,
        open_positions=broker.positions,
        mark_prices={"BTCUSDT": 100},
    )
    # invalid SL(롱 entry 100·SL 105=위쪽=무효) → executor 진짜 차단(grade 무관). P1a: grade C 는 더이상 차단 아님.
    report = executor.execute_signal(_make_signal(score=85, stop_loss=105), ctx)
    assert report.status == "blocked"
    time.sleep(0.3)
    assert seen["calls"] == 0
