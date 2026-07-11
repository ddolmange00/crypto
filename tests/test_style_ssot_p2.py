"""STYLE OWNER 고정 (signal-owns, TF_STYLE_SR_REDESIGN) — executor.execute_signal 실경로.

TF_STYLE_SR_REDESIGN(2026-06-14, 대표님 지시): 매매'방식' env 토글 폐기. 구식 grade collapse
삭제(외부백업), resolve_trade_style(신호-owns)를 **고정**으로 박음 — CRYPTO_STYLE_SSOT_ENABLED
토글 없음.

핀(토글 제거 후 항상 신호-owns):
 - B등급 swing-의도 → SWING 보존(60분 scalp 강등 폐기) + 낮은 swing leverage(3x<scalp5x).
 - A+ scalp-의도 → SCALP 유지(grade 가 horizon 안 올림).
 - day-의도 → DAY 유입(day leverage 8/6/4·타임스톱 240·swing-측 트레일).
 - horizon 미선언(garbage) → fail-closed 차단(조용한 scalp 상속 없음). 생략은 default 'scalp' 안전.
"""
from __future__ import annotations

import pytest

from config.settings import PAPER_MODE, Settings
from engine.execute.execution.base import TradeStyle
from engine.execute.execution.executor import Executor
from engine.execute.execution.paper_broker import PaperBroker
from engine.risk.risk.risk_engine import RiskContext, RiskEngine
from trade.strategy.engines.trend_pullback import TradeSignal


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    # style 결정만 격리 — 진입을 막을 수 있는 보조 게이트 OFF.
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_LOW_VOL_ENTRY_GATE_ENABLED", "0")


def _signal(style, score):
    return TradeSignal(
        symbol="BTCUSDT", side="long", entry_price=100.0, stop_loss=95.0,
        take_profit_1=105.0, take_profit_2=110.0,
        reason="t", analysis_score=score, trade_style=style,
    )


def _run(style, score):
    settings = Settings(mode=PAPER_MODE).validate()
    broker = PaperBroker(settings)
    ex = Executor(settings, broker, RiskEngine(settings))
    ctx = RiskContext(
        equity=broker.cash_balance, open_positions=broker.positions,
        mark_prices={"BTCUSDT": 100.0},
    )
    report = ex.execute_signal(_signal(style, score), ctx)
    return broker, report


# ── 신호-owns 고정: B-swing 보존(강등 폐기) ──
def test_b_swing_preserved_always():
    broker, report = _run("swing", 65)   # 65 → GRADE_B
    assert report.status == "filled"
    pos = broker.positions["BTCUSDT"]
    assert pos.trade_style == TradeStyle.SWING   # ⭐ 더 이상 scalp 강등 없음(토글 제거, 고정)
    assert pos.leverage == 3                       # swing B = 3x (grade 직교 → 낮은 risk)


def test_a_plus_scalp_stays_scalp():
    # A+ scalp 의도 → scalp 유지(grade 가 swing 으로 안 올림 = horizon 직교).
    broker, report = _run("scalp", 85)
    assert report.status == "filled"
    assert broker.positions["BTCUSDT"].trade_style == TradeStyle.SCALP


# ── day-의도 → DAY 유입(P1 enum + day leverage) ──
def test_day_signal_enters_day():
    broker, report = _run("day", 85)   # A+ day
    assert report.status == "filled"
    pos = broker.positions["BTCUSDT"]
    assert pos.trade_style == TradeStyle.DAY
    assert pos.leverage == 8            # day A+ = 8x (보간 TBD-data, risk-monotone scalp10>day8>swing5)


# ── 미선언(garbage) → fail-closed 차단(조용한 scalp 상속 없음) ──
def test_garbage_style_fail_closed():
    broker, report = _run("intraday", 85)   # invalid horizon
    assert report.status == "blocked"
    assert "trade_style" in str(report.reason)
    assert "BTCUSDT" not in broker.positions   # 진입 안 됨


def test_omitted_style_defaults_scalp_safe():
    # trade_style 생략 → TradeSignal dataclass default='scalp' → 차단 아님(안전).
    sig = TradeSignal(
        symbol="BTCUSDT", side="long", entry_price=100.0, stop_loss=95.0,
        take_profit_1=105.0, take_profit_2=110.0, reason="t", analysis_score=85,
    )
    settings = Settings(mode=PAPER_MODE).validate()
    broker = PaperBroker(settings)
    ex = Executor(settings, broker, RiskEngine(settings))
    ctx = RiskContext(equity=broker.cash_balance, open_positions=broker.positions,
                      mark_prices={"BTCUSDT": 100.0})
    report = ex.execute_signal(sig, ctx)
    assert report.status == "filled"
    assert broker.positions["BTCUSDT"].trade_style == TradeStyle.SCALP
