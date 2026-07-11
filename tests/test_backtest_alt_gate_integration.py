"""Phase 4-A: simulator alt_gate parity tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import List

import pytest

from engine.infra.backtest import simulator as sim_mod
from engine.infra.backtest.metrics import compute_metrics
from engine.infra.backtest.report import print_report
from engine.infra.backtest.simulator import BacktestConfig, BacktestSimulator
from engine.observe.scanner.market_data import Candle
from engine.decide.signal.alt_gate import AltGateResult
from trade.strategy.engines.trend_pullback import TradeSignal


_START = datetime(2026, 1, 1, tzinfo=timezone.utc)
_MINUTES_BY_INTERVAL = {
    "1m": 1,
    "5m": 5,
    "15m": 15,
    "30m": 30,
    "1h": 60,
    "4h": 240,
    "1d": 1440,
    "1w": 10080,
}


class _OneShotEngine:
    def __init__(self, score: int = 95) -> None:
        self._score = score
        self._used = False

    def evaluate(self, snapshot):
        if self._used:
            return None
        self._used = True
        entry = snapshot.mark_price
        # P4 Slice-1: RR=(1.03-1)/(1-0.98)=1.5 (+EV). 구 tp1=1.005(RR 0.25)는 always-on EV
        # 게이트(is_negative_ev)에 -EV 로 걸려 진입이 제외됨 → 본 alt_gate 테스트 취지(alt_gate
        # 거동)를 유지하려면 시그널이 EV 게이트를 통과해야 하므로 +EV geometry 로 갱신.
        return TradeSignal(
            symbol=snapshot.symbol,
            side="long",
            entry_price=entry,
            stop_loss=entry * 0.98,
            take_profit_1=entry * 1.03,
            take_profit_2=entry * 1.06,
            reason="one-shot test signal",
            analysis_score=self._score,
            analysis_verdict="test",
            engine_name="OneShotEngine",
            trade_style="scalp",
        )


def _candles(symbol: str, interval: str, years: int) -> List[Candle]:
    del years
    minutes = _MINUTES_BY_INTERVAL[interval]
    base = 50_000.0 if symbol.upper() == "BTCUSDT" else 100.0
    out: List[Candle] = []
    for i in range(130):
        ts = _START + timedelta(minutes=minutes * i)
        close = base * (1.0 + i * 0.0002)
        out.append(
            Candle(
                timestamp=ts,
                open=close * 0.999,
                high=close * 1.02,
                low=close * 0.98,
                close=close,
                volume=10_000.0 + i,
            )
        )
    return out


@pytest.fixture
def one_shot_simulator(monkeypatch):
    monkeypatch.setattr(sim_mod, "load_candles", _candles)
    simulator = BacktestSimulator()
    simulator._engines = [_OneShotEngine()]
    return simulator


def test_backtest_alt_gate_blocks_entry(monkeypatch, one_shot_simulator):
    calls = []

    def _blocked(signal, snapshot, btc_snapshot):
        calls.append((signal, snapshot, btc_snapshot))
        return AltGateResult(
            symbol=signal.symbol,
            tier="small_alt",
            passed=False,
            block_reason="test_gate_block",
        )

    monkeypatch.setattr(sim_mod, "evaluate_alt_gate", _blocked)

    trades = one_shot_simulator.run(
        BacktestConfig(symbol="AVAXUSDT", primary_tf="15m", apply_alt_gate=True)
    )

    assert calls
    assert trades == []
    assert one_shot_simulator.get_last_gate_rejections() == {"test_gate_block": 1}


def test_backtest_alt_gate_can_be_disabled(monkeypatch, one_shot_simulator):
    def _should_not_run(*_args, **_kwargs):
        raise AssertionError("alt_gate should not run when apply_alt_gate=False")

    monkeypatch.setattr(sim_mod, "evaluate_alt_gate", _should_not_run)

    trades = one_shot_simulator.run(
        BacktestConfig(symbol="AVAXUSDT", primary_tf="15m", apply_alt_gate=False)
    )

    assert len(trades) >= 1


def test_backtest_alt_gate_passes_time_aligned_btc_reference(monkeypatch):
    monkeypatch.setattr(sim_mod, "load_candles", _candles)
    captured = {}

    def _passes(signal, snapshot, btc_snapshot):
        captured["signal"] = signal
        captured["snapshot"] = snapshot
        captured["btc_snapshot"] = btc_snapshot
        return AltGateResult(
            symbol=signal.symbol,
            tier="major_alt",
            passed=True,
            block_reason="",
        )

    monkeypatch.setattr(sim_mod, "evaluate_alt_gate", _passes)
    simulator = BacktestSimulator()
    simulator._engines = [_OneShotEngine()]

    trades = simulator.run(
        BacktestConfig(symbol="ETHUSDT", primary_tf="15m", apply_alt_gate=True)
    )

    assert len(trades) >= 1
    assert captured["btc_snapshot"] is not None
    assert captured["btc_snapshot"].symbol == "BTCUSDT"
    assert (
        captured["btc_snapshot"].candles_15m[-1].timestamp
        <= captured["snapshot"].candles_15m[-1].timestamp
    )


def test_backtest_alt_gate_exception_skips_entry(monkeypatch, one_shot_simulator):
    def _raises(*_args, **_kwargs):
        raise RuntimeError("gate crash")

    monkeypatch.setattr(sim_mod, "evaluate_alt_gate", _raises)

    trades = one_shot_simulator.run(
        BacktestConfig(symbol="AVAXUSDT", primary_tf="15m", apply_alt_gate=True)
    )

    assert trades == []
    assert one_shot_simulator.get_last_gate_rejections() == {"alt_gate_error:RuntimeError": 1}


def test_backtest_report_prints_alt_gate_rejections(capsys):
    config = BacktestConfig(symbol="AVAXUSDT", primary_tf="15m", apply_alt_gate=True)
    metrics = compute_metrics([], config.initial_balance)

    print_report(metrics, config, [], {"test_gate_block": 2})

    out = capsys.readouterr().out
    assert "Alt-gate      : on" in out
    assert "Alt-gate skips: 2" in out
    assert "test_gate_block" in out
