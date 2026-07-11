"""tests/test_mixing_consumer.py — W2-S5 결합기 소비부(executor) 핀.

pure-math 결합기(test_mixing.py)와 분리 — 여기는 executor 배선 검증(Executor/PaperBroker/RiskEngine 의존).

- surgery #1 (risk-cap 클램프): 사이징 배수>1.0 risk-binding → RiskEngine 리젝 대신 cap-사이즈 진입.
  cap 이하 배수(≤1.0)는 무영향(byte-identical) 유지.
- surgery #4③ (게이트0): CRYPTO_MIXING_ENABLED=0 → carry(consensus_size_mult) 있어도 consensus_factor 미적용.
- surgery #2 (소비 seam 재클램프): 손상 carry(범위 밖/음수) → [MIN,MAX] 재클램프 / 중립.

harness = test_r4_5_symbol_risk_mult_sizing 동형(fee_edge/stop_floor OFF, notional/abs cap 완화 → risk-binding).
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from config.settings import Settings
from engine.execute.execution.executor import Executor
from engine.execute.execution.paper_broker import PaperBroker
from engine.risk.risk.risk_engine import RiskContext, RiskEngine
from trade.strategy.engines.trend_pullback import TradeSignal

_RISK_PER_UNIT = 5.0   # entry 100 − sl 95


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "0")


def _settings(tmp_path):
    return Settings(
        paper_order_log=tmp_path / "o.jsonl", max_abs_notional_pct=0.0,
        max_order_notional_pct=0.99, max_single_symbol_pct=0.99,
        symbol_risk_multiplier=None,
    ).validate()


def _sig(mult=1.0):
    return TradeSignal(
        symbol="ETHUSDT", side="long", entry_price=100.0, stop_loss=95.0,
        take_profit_1=105.0, take_profit_2=110.0, reason="t", analysis_score=85,
        consensus_size_mult=mult,
    )


def _run(settings, monkeypatch, combined_mult):
    """combined_mult 을 강제 주입(_compute_combined_mult monkeypatch)하고 execute_signal → (broker, report, equity)."""
    broker = PaperBroker(settings)
    ex = Executor(settings, broker, RiskEngine(settings))
    monkeypatch.setattr(ex, "_compute_combined_mult", lambda *a, **k: combined_mult)
    equity = broker.cash_balance
    ctx = RiskContext(
        equity=equity, open_positions=broker.positions, mark_prices={"ETHUSDT": 100.0},
    )
    report = ex.execute_signal(_sig(), ctx)
    return broker, report, equity


# ══════════════════════════════════════════════════════════════════════════════════════════
# surgery #1 — risk-cap 클램프 (리젝 → cap-사이즈 진입)
# ══════════════════════════════════════════════════════════════════════════════════════════
def test_risk_binding_boost_fills_at_cap_not_rejected(tmp_path, monkeypatch):
    """배수 1.5× risk-binding → 리젝 대신 cap-사이즈 진입(구 거동=blocked 'Order risk exceeds per-trade risk cap')."""
    settings = _settings(tmp_path)
    broker_base, rep_base, _eq = _run(settings, monkeypatch, 1.0)
    broker_boost, rep_boost, equity = _run(settings, monkeypatch, 1.5)
    assert rep_base.status == "filled"
    assert rep_boost.status == "filled"                       # 핵심: 리젝 아님
    qty_base = broker_base.positions["ETHUSDT"].quantity
    qty_boost = broker_boost.positions["ETHUSDT"].quantity
    assert qty_boost == pytest.approx(qty_base)               # cap 상당으로 클램프(45 아님, 부스트 상방=cap)
    # cap-사이즈 risk ≤ per-trade risk cap → RiskEngine 통과 근거(equity×effective×sym_mult, sym_mult=1.0).
    risk_cap = equity * settings.effective_max_risk_per_trade_pct
    assert qty_boost * _RISK_PER_UNIT <= risk_cap + 1e-6


def test_boost_under_cap_is_byte_identical(tmp_path, monkeypatch):
    """cap 이하 배수(0.8)는 완전 적용(클램프 무영향, byte-identical): qty = cap_qty × 0.8."""
    settings = _settings(tmp_path)
    broker_base, rep_base, _eq = _run(settings, monkeypatch, 1.0)
    broker_under, rep_under, _eq2 = _run(settings, monkeypatch, 0.8)
    assert rep_under.status == "filled"
    qty_base = broker_base.positions["ETHUSDT"].quantity
    qty_under = broker_under.positions["ETHUSDT"].quantity
    assert qty_under == pytest.approx(qty_base * 0.8)


# ══════════════════════════════════════════════════════════════════════════════════════════
# surgery #4③ / #2 — 게이트0 + 소비 seam 재클램프 (_compute_combined_mult 직접 — clamp 와 격리)
# ══════════════════════════════════════════════════════════════════════════════════════════
def _bare_engine(settings):
    ex = object.__new__(Executor)
    ex._settings = settings
    ex._journal = None
    return ex


def _cm(ex, signal, ctx):
    grade = SimpleNamespace(grade="B")
    return ex._compute_combined_mult(signal, ctx, None, grade, 1.0, 1.0, [])


@pytest.fixture
def _cm_env(monkeypatch):
    """consensus 외 배수를 결정적 1.0 로 고정(event/kelly OFF, IMP-378 clamp·mixing 경계 default)."""
    monkeypatch.setenv("CRYPTO_EVENT_GATE_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_KELLY_ENABLED", "0")
    for k in ("CRYPTO_COMBINED_MULT_CAP", "CRYPTO_COMBINED_MULT_FLOOR",
              "CRYPTO_MIXING_CONSENSUS_MULT_MIN", "CRYPTO_MIXING_CONSENSUS_MULT_MAX"):
        monkeypatch.delenv(k, raising=False)


def test_mixing_gate_off_ignores_carry(_cm_env, monkeypatch):
    """CRYPTO_MIXING_ENABLED=0 → carry(1.3) 있어도 consensus_factor=1.0(combined_mult byte-identical to 중립).
    ON → ×1.3 적용(게이트 실동작 대조)."""
    ex = _bare_engine(Settings())
    ctx = RiskContext(equity=10000.0, open_positions={}, mark_prices={})
    cm_neutral = _cm(ex, _sig(1.0), ctx)
    monkeypatch.setenv("CRYPTO_MIXING_ENABLED", "0")
    cm_off = _cm(ex, _sig(1.3), ctx)
    assert cm_off == pytest.approx(cm_neutral)              # 게이트 OFF: carry 무시(byte-identical)
    monkeypatch.setenv("CRYPTO_MIXING_ENABLED", "1")
    cm_on = _cm(ex, _sig(1.3), ctx)
    assert cm_on == pytest.approx(cm_neutral * 1.3)         # 게이트 ON: ×1.3 적용


def test_mixing_consumer_reclamps_corrupt_carry(_cm_env, monkeypatch):
    """소비 seam 재클램프: 손상 carry(범위 밖 99 → MAX, 음수 −5 → 중립)."""
    monkeypatch.setenv("CRYPTO_MIXING_ENABLED", "1")
    ex = _bare_engine(Settings())
    ctx = RiskContext(equity=10000.0, open_positions={}, mark_prices={})
    cm_neutral = _cm(ex, _sig(1.0), ctx)
    cm_corrupt = _cm(ex, _sig(99.0), ctx)
    assert cm_corrupt == pytest.approx(cm_neutral * 1.5)    # 99 → MAX(1.5), 폭주 차단
    cm_neg = _cm(ex, _sig(-5.0), ctx)
    assert cm_neg == pytest.approx(cm_neutral)              # 음수 → 중립 1.0
