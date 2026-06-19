"""IMP-284 MVP③-A — 순수 LadderPlan 생성기 테스트."""
from __future__ import annotations

import pytest

from engine.execute.execution.ladder_plan import build_ladder_plan, is_ladder_eligible
from engine.decide.signal.trend_pullback import TradeSignal


def _sig(engine="FibonacciPullback", side="long", entry=100.0):
    return TradeSignal(symbol="BTCUSDT", side=side, entry_price=entry, stop_loss=99.0,
                       take_profit_1=101.0, take_profit_2=102.0, reason="t", engine_name=engine)


@pytest.fixture(autouse=True)
def _ladder_env(monkeypatch):
    monkeypatch.setenv("CRYPTO_LADDER_ENTRY_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_LADDER_ENTRY_ENGINES", raising=False)
    monkeypatch.setenv("CRYPTO_LADDER_LEG2_RISK_FRACTION", "0.33")
    monkeypatch.setenv("CRYPTO_LADDER_LEG_WEIGHTS", "0.5,0.5")
    # IMP-324: 구조 leg2(피보/스윙) 가 기본. 캔들 없는 기존 fixed-fraction 테스트는
    # fallback 명시 허용으로 leg2=fraction 검증(구조후보 있으면 priority 상 구조가 우선).
    monkeypatch.setenv("CRYPTO_LADDER_LEG2_ALLOW_FIXED_FALLBACK", "1")


def test_disabled_by_default(monkeypatch):
    monkeypatch.setenv("CRYPTO_LADDER_ENTRY_ENABLED", "0")
    assert is_ladder_eligible("FibonacciPullback") is False
    p = build_ladder_plan(signal=_sig(), structural_sl=98.0, equity=10000, risk_pct=0.01,
                          combined_mult=1.0)
    assert not p.eligible and p.reason == "ladder_disabled"


def test_momentum_engine_not_whitelisted():
    # Breakdown(돌파형) → plan 미생성(단발 유지)
    p = build_ladder_plan(signal=_sig(engine="Breakdown"), structural_sl=98.0,
                          equity=10000, risk_pct=0.01, combined_mult=1.0)
    assert not p.eligible and p.reason == "engine_not_whitelisted"


def test_meanrev_engine_builds_2leg():
    # 캔들 없음 + ALLOW_FIXED_FALLBACK(fixture) → leg2=fixed fraction (구조후보 없을 때).
    p = build_ladder_plan(signal=_sig(engine="FibonacciPullback", entry=100.0), structural_sl=98.0,
                          equity=10000, risk_pct=0.01, combined_mult=1.0)
    assert p.eligible and len(p.legs) == 2
    # leg2 = 100 - (100-98)*0.33 = 99.34 (fixed_fraction fallback, 눌림 지정가)
    assert p.legs[1].entry_price == pytest.approx(99.34)
    assert p.legs[0].kind == "leg1" and p.legs[1].kind == "leg2"
    # 핵심 불변식: 풀체결 총 risk == budget (= 10000*0.01*1.0 = 100)
    assert p.total_risk == pytest.approx(100.0)
    assert p.budget == pytest.approx(100.0)
    # leg2(99.34, sl까지 1.34) 가 leg1(100, sl까지 2.0)보다 risk_dist 작음 → qty 큼
    assert p.legs[1].qty > p.legs[0].qty


def test_short_side_leg2_above():
    p = build_ladder_plan(signal=_sig(engine="FibonacciPullback", side="short", entry=100.0),
                          structural_sl=102.0, equity=10000, risk_pct=0.01, combined_mult=1.0)
    assert p.eligible
    # 숏 leg2 = 100 + (102-100)*0.33 = 100.66
    assert p.legs[1].entry_price == pytest.approx(100.66)
    assert p.total_risk == pytest.approx(100.0)


def test_sl_wrong_side_rejected():
    # 롱인데 structural_sl 이 entry 위 → 무효
    p = build_ladder_plan(signal=_sig(side="long", entry=100.0), structural_sl=101.0,
                          equity=10000, risk_pct=0.01, combined_mult=1.0)
    assert not p.eligible and p.reason == "sl_wrong_side"


def test_env_engine_override(monkeypatch):
    monkeypatch.setenv("CRYPTO_LADDER_ENTRY_ENGINES", "Breakdown,Day5m")
    assert is_ladder_eligible("Breakdown") is True
    assert is_ladder_eligible("Scalp3m") is False  # 더 이상 기본목록 아님


def test_leg2_fraction_env(monkeypatch):
    monkeypatch.setenv("CRYPTO_LADDER_LEG2_RISK_FRACTION", "0.5")
    p = build_ladder_plan(signal=_sig(entry=100.0), structural_sl=98.0,
                          equity=10000, risk_pct=0.01, combined_mult=1.0)
    # leg2 = 100 - 2*0.5 = 99.0
    assert p.legs[1].entry_price == pytest.approx(99.0)


# ─── MVP③-B: executor 관찰 배선 parity (주문 무변경) ──────────────────────

def _exec_report(tmp_path, ladder_on, monkeypatch, tag):
    monkeypatch.setenv("CRYPTO_LADDER_ENTRY_ENABLED", "1" if ladder_on else "0")
    from config.settings import Settings
    from engine.execute.execution.executor import Executor
    from engine.execute.execution.paper_broker import PaperBroker
    from engine.risk.risk.risk_engine import RiskContext, RiskEngine
    settings = Settings(paper_order_log=tmp_path / f"o_{tag}.jsonl").validate()
    broker = PaperBroker(settings)
    ex = Executor(settings, broker, RiskEngine(settings))
    ctx = RiskContext(equity=broker.cash_balance, open_positions=broker.positions,
                      mark_prices={"BTCUSDT": 100.0})
    sig = TradeSignal(symbol="BTCUSDT", side="long", entry_price=100.0, stop_loss=98.0,
                      take_profit_1=104.0, take_profit_2=106.0, reason="t",
                      engine_name="FibonacciPullback", analysis_score=85)
    return ex.execute_signal(sig, ctx)


def test_executor_ladder_observe_is_parity(tmp_path, monkeypatch):
    """ladder ON(관찰) vs OFF → 동일 status (관찰배선이 주문/사이징 무변경 = parity)."""
    r_off = _exec_report(tmp_path, False, monkeypatch, "off")
    r_on = _exec_report(tmp_path, True, monkeypatch, "on")
    assert r_on.status == r_off.status  # 관찰은 체결 결과를 바꾸지 않음
    assert "ladder" not in (r_on.reason or "").lower()  # ladder 가 차단/간섭 안 함


# ─── IMP-324: leg2 = 구조 지지선(피보/스윙) 배선 ───────────────────────────────

class _Candle:
    def __init__(self, h, l, c):
        self.high = h; self.low = l; self.close = c


class _FL:
    def __init__(self, direction, levels):
        self.direction = direction; self.levels = levels
        self.swing_low = 90.0; self.swing_high = 110.0


def test_leg2_uses_structural_fib_when_candles_present(monkeypatch):
    """구조 후보(피보 골든포켓) 존재 → leg2 = 피보 레벨(고정 0.33 아님). priority 상 구조 우선."""
    import engine.observe.analysis.fibonacci as fib
    # uptrend 골든포켓 0.618=99.34? 명확히 구분되게 0.618=99.0(불변식 통과), 0.5=99.6
    monkeypatch.setattr(fib, "detect_fib_levels", lambda *a, **k: _FL("uptrend", {0.5: 99.6, 0.618: 99.0}))
    candles = tuple(_Candle(100, 100, 100) for _ in range(60))
    p = build_ladder_plan(signal=_sig(engine="FibonacciPullback", entry=100.0), structural_sl=98.0,
                          equity=10000, risk_pct=0.01, combined_mult=1.0, candles_1h=candles)
    assert p.eligible
    # leg2 = 피보 0.618 = 99.0 (fixed_fraction 99.34 아님 = 구조 우선 확인)
    assert p.legs[1].entry_price == pytest.approx(99.0)
    assert p.leg2_placement.selected.strategy == "fib_golden_pocket"
    assert p.total_risk == pytest.approx(100.0)   # risk budget 불변식 유지


def test_no_structural_and_no_fallback_single_leg(monkeypatch):
    """구조 후보 없음(캔들 없음) + fixed fallback OFF → eligible=False(single-leg)."""
    monkeypatch.setenv("CRYPTO_LADDER_LEG2_ALLOW_FIXED_FALLBACK", "0")
    p = build_ladder_plan(signal=_sig(engine="FibonacciPullback", entry=100.0), structural_sl=98.0,
                          equity=10000, risk_pct=0.01, combined_mult=1.0, candles_1h=())
    assert not p.eligible
    assert p.reason.startswith("leg2_placement:")
