"""P0 Fee-adjusted 손익분기 승률 게이트 검증.

근거: pre-fee EV +0.024% 인데 왕복 수수료 0.08% 가 EV 를 −0.056% 로 뒤집음.
게이트는 신호 RR + 수수료만으로 손익분기 승률 p*=(risk+cost)/(reward+risk) 산출,
상한 초과 시 진입 차단. default OFF (회귀 안전).
"""
from __future__ import annotations

import pytest

from engine.risk.risk.fee_edge_gate import evaluate_fee_edge, is_fee_edge_gate_enabled


class _Sig:
    """entry/tp1/sl 만 보유한 경량 신호 스텁."""

    def __init__(self, entry, tp1, sl):
        self.entry_price = entry
        self.take_profit_1 = tp1
        self.stop_loss = sl
        self.symbol = "BTCUSDT"
        self.side = "long" if tp1 >= entry else "short"


FEE = 0.0004  # settings.fee_rate (편도 0.04%, 왕복 0.08%)


def test_enabled_by_default(monkeypatch):
    # 2026-05-29 주인님 지시 — 기존 출혈문제 해결 IMP default ON.
    monkeypatch.delenv("CRYPTO_FEE_EDGE_GATE_ENABLED", raising=False)
    assert is_fee_edge_gate_enabled() is True


def test_explicit_off_disables(monkeypatch):
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "0")
    assert is_fee_edge_gate_enabled() is False
    # tier1-like 음수기대 신호여도 OFF 면 통과
    block, reason = evaluate_fee_edge(_Sig(100.0, 100.6, 99.6), FEE)
    assert block is False
    assert reason == "fee_edge_disabled"


def test_blocks_tier1_like_negative_ev(monkeypatch):
    """reward 0.6% / risk 0.4% / cost ~0.13% → p*=0.48+ > ceiling 0.45 → 차단.

    실측 tier1 funding_cliff (TP 0.6% / SL 0.4%) 와 동일 기하. 승률 47.3% 와 일치.
    """
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_FEE_EDGE_BREAKEVEN_CEILING", raising=False)
    monkeypatch.delenv("CRYPTO_FEE_EDGE_SLIPPAGE_BUFFER", raising=False)
    block, reason = evaluate_fee_edge(_Sig(100.0, 100.6, 99.6), FEE)
    assert block is True
    assert "breakeven_wr=" in reason


def test_allows_good_rr(monkeypatch):
    """reward 1.2% / risk 0.4% → p* ≈ 0.30 < ceiling → 통과."""
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "1")
    block, reason = evaluate_fee_edge(_Sig(100.0, 101.2, 99.6), FEE)
    assert block is False
    assert "ok" in reason


def test_short_side_symmetry(monkeypatch):
    """숏: tp1<entry, sl>entry. abs 거리로 동일하게 평가."""
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "1")
    # reward 0.6% (하락 목표) / risk 0.4% (상승 손절) → 롱과 동일하게 차단
    block, _ = evaluate_fee_edge(_Sig(100.0, 99.4, 100.4), FEE)
    assert block is True


def test_fail_closed_on_missing_data(monkeypatch):
    """IMP-309 S1: entry/tp/sl 결측·비정상 → fail-CLOSED(차단). RiskEngine 이 TP 미검증이라
    fee_edge 가 막지 않으면 비정상 geometry 가 그대로 진입."""
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "1")
    block, reason = evaluate_fee_edge(_Sig(0.0, 100.6, 99.6), FEE)
    assert block is True
    assert "invalid_geometry_blocked" in reason


def test_fail_closed_on_degenerate_geometry(monkeypatch):
    """IMP-309 S1: reward 또는 risk 가 0 (tp1==entry 등) = 명백한 음수기대 → 차단."""
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "1")
    block, reason = evaluate_fee_edge(_Sig(100.0, 100.0, 99.6), FEE)
    assert block is True
    assert "invalid_geometry_blocked" in reason


def test_fail_closed_on_nan_tp(monkeypatch):
    """IMP-309 S1: NaN TP → _coerce_float 가 0 으로 흡수 → degenerate → 차단(이전엔 NaN 비교가
    모든 검사를 조용히 통과시켜 fail-open)."""
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "1")
    block, reason = evaluate_fee_edge(_Sig(100.0, float("nan"), 99.6), FEE)
    assert block is True
    assert "invalid_geometry_blocked" in reason


def test_fail_closed_on_wrong_side_tp(monkeypatch):
    """IMP-309 S1(2차): long 인데 tp1<entry(손실 방향 TP) → abs() 가 reward>0 으로 오인하던 것
    side-aware 검증으로 차단. (short 인데 tp1>entry 도 동일)."""
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "1")
    long_wrong = _Sig(100.0, 99.0, 99.6); long_wrong.side = "long"   # tp1 below entry
    block, reason = evaluate_fee_edge(long_wrong, FEE)
    assert block is True and "invalid_geometry_blocked" in reason
    short_wrong = _Sig(100.0, 101.0, 100.4); short_wrong.side = "short"  # tp1 above entry
    block2, _ = evaluate_fee_edge(short_wrong, FEE)
    assert block2 is True


def test_disabled_still_allows(monkeypatch):
    """게이트 OFF 시엔 비정상이어도 통과(게이트 자체 비활성 — 다른 방어가 담당)."""
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "0")
    block, reason = evaluate_fee_edge(_Sig(100.0, 100.0, 99.6), FEE)
    assert block is False and reason == "fee_edge_disabled"


def test_ceiling_env_override(monkeypatch):
    """ceiling 을 0.50 으로 올리면 tier1-like(p*≈0.48) 가 통과로 전환."""
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_FEE_EDGE_BREAKEVEN_CEILING", "0.50")
    monkeypatch.setenv("CRYPTO_FEE_EDGE_SLIPPAGE_BUFFER", "0.0")
    block, reason = evaluate_fee_edge(_Sig(100.0, 100.6, 99.6), FEE)
    # cost=0.08% only → p*=(0.004+0.0008)/(0.006+0.004)=0.48 < 0.50 → 통과
    assert block is False


def test_invalid_ceiling_falls_back(monkeypatch):
    """범위 밖 ceiling → default 0.45 보정 → 차단 동작 유지."""
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_FEE_EDGE_BREAKEVEN_CEILING", "9.9")
    block, _ = evaluate_fee_edge(_Sig(100.0, 100.6, 99.6), FEE)
    assert block is True


# ── 통합: 실제 Executor.execute_signal 경로에서 게이트 작동 검증 ──────────────

def _tier1_like_signal():
    from trade.strategy.engines.trend_pullback import TradeSignal
    # tier1 funding_cliff 기하: reward 0.6% / risk 0.4% → p*≈0.53 > ceiling 0.45
    return TradeSignal(
        symbol="BTCUSDT", side="long", entry_price=100.0,
        stop_loss=99.6, take_profit_1=100.6, take_profit_2=101.2,
        reason="tier1-like", analysis_score=85,  # A+ → grade 통과
    )


def _executor_and_context(tmp_path):
    from config.settings import Settings
    from engine.execute.execution.executor import Executor
    from engine.execute.execution.paper_broker import PaperBroker
    from engine.risk.risk.risk_engine import RiskContext, RiskEngine
    settings = Settings(paper_order_log=tmp_path / "orders.jsonl").validate()
    broker = PaperBroker(settings)
    executor = Executor(settings, broker, RiskEngine(settings))
    context = RiskContext(
        equity=broker.cash_balance,
        open_positions=broker.positions,
        mark_prices={"BTCUSDT": 100.0},
    )
    return executor, context


def test_executor_blocks_when_gate_on(monkeypatch, tmp_path):
    """게이트 ON → tier1-like 음수기대 신호가 execute_signal 에서 차단."""
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "1")
    executor, context = _executor_and_context(tmp_path)
    report = executor.execute_signal(_tier1_like_signal(), context)
    assert report.status == "blocked"
    assert "fee_edge" in report.reason


def test_executor_no_fee_block_when_gate_off(monkeypatch, tmp_path):
    """게이트 OFF → 동일 신호가 fee_edge 사유로는 차단되지 않음."""
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "0")
    executor, context = _executor_and_context(tmp_path)
    report = executor.execute_signal(_tier1_like_signal(), context)
    assert "fee_edge" not in (report.reason or "")
