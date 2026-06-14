"""P2 — STYLE OWNER 전환 (CRYPTO_STYLE_SSOT_ENABLED, TF_STYLE_SR_REDESIGN P2).

핀(executor.execute_signal 실경로):
 - flag OFF(default) → 기존 grade_resolves_to_style collapse = **byte-identical**:
   B등급 swing-의도 → SCALP 강등(현행), A+ scalp → SCALP.
 - flag ON → resolve_trade_style(신호-owns, grade 직교):
   B등급 swing-의도 → **SWING 보존**(60분 scalp 강등 해소) + 낮은 swing leverage(3x<scalp5x).
   A+ scalp → SCALP 유지(ON 이 scalp 를 안 깨뜨림).
 - horizon 미선언(trade_style="") + ON → 진입 차단 X, legacy fail-safe 복귀(엔진은 체결).
"""
from __future__ import annotations

import pytest

from config.settings import PAPER_MODE, Settings
from engine.execution.base import TradeStyle
from engine.execution.executor import Executor
from engine.execution.paper_broker import PaperBroker
from engine.risk.risk_engine import RiskContext, RiskEngine
from engine.signal.trend_pullback import TradeSignal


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


def _run(monkeypatch, style, score, ssot):
    if ssot is None:
        monkeypatch.delenv("CRYPTO_STYLE_SSOT_ENABLED", raising=False)
    else:
        monkeypatch.setenv("CRYPTO_STYLE_SSOT_ENABLED", ssot)
    settings = Settings(mode=PAPER_MODE).validate()
    broker = PaperBroker(settings)
    ex = Executor(settings, broker, RiskEngine(settings))
    ctx = RiskContext(
        equity=broker.cash_balance, open_positions=broker.positions,
        mark_prices={"BTCUSDT": 100.0},
    )
    report = ex.execute_signal(_signal(style, score), ctx)
    return broker, report


# ── OFF(default) = byte-identical legacy collapse ──
def test_off_b_swing_collapses_to_scalp(monkeypatch):
    broker, report = _run(monkeypatch, "swing", 65, ssot=None)   # 65 → GRADE_B
    assert report.status == "filled"
    pos = broker.positions["BTCUSDT"]
    assert pos.trade_style == TradeStyle.SCALP   # 현행: B swing → scalp 강등
    assert pos.leverage == 5                      # scalp B = 5x


def test_off_explicit_0_same_as_default(monkeypatch):
    broker, report = _run(monkeypatch, "swing", 65, ssot="0")
    assert broker.positions["BTCUSDT"].trade_style == TradeStyle.SCALP


# ── ON = signal-owns, B-swing 보존 ──
def test_on_b_swing_preserved(monkeypatch):
    broker, report = _run(monkeypatch, "swing", 65, ssot="1")
    assert report.status == "filled"
    pos = broker.positions["BTCUSDT"]
    assert pos.trade_style == TradeStyle.SWING   # ⭐ 60분 scalp 강등 해소
    assert pos.leverage == 3                      # swing B = 3x (grade 직교 → 더 낮은 risk)


def test_on_scalp_stays_scalp(monkeypatch):
    # A+ scalp 의도 → ON 이어도 scalp(스타일 owner 가 신호 의도 존중 = scalp 안 올림).
    broker, report = _run(monkeypatch, "scalp", 85, ssot="1")
    assert report.status == "filled"
    assert broker.positions["BTCUSDT"].trade_style == TradeStyle.SCALP


# ── ON + horizon 미선언 → fail-safe(차단 X, legacy 복귀) ──
def test_on_unset_style_failsafe_not_blocked(monkeypatch):
    broker, report = _run(monkeypatch, "", 85, ssot="1")  # A+ but no horizon
    assert report.status == "filled"                       # 진입 차단되지 않음
    # legacy fallback: A+ + unset → grade_resolves_to_style → swing
    assert broker.positions["BTCUSDT"].trade_style == TradeStyle.SWING
