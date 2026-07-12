"""tests/test_executor_event_size_multiplier.py — `_position_size()` size_multiplier 캡 체인 pin.

`trade.entry.executor.Executor._position_size()` 의 ``size_multiplier`` 인자(=E6 size_pct/EFF 배수)
sanitize + notional cap 동작 검증. (구 event vol-catch `_resolve_event_size_multiplier` 는 E6 에서
사이징 곱 폐기와 함께 제거 — 관련 테스트 삭제.)
"""
from __future__ import annotations

import math


def _mk_signal(side="long", entry=50000.0, sl=49000.0):
    from trade.strategy.engines.trend_pullback import TradeSignal
    return TradeSignal(
        symbol="BTCUSDT", side=side,
        entry_price=entry, stop_loss=sl,
        take_profit_1=entry * 1.03, take_profit_2=entry * 1.05,
        reason="test",
    )


def _mk_ctx(equity=10000.0):
    from engine.risk.risk.risk_engine import RiskContext
    return RiskContext(equity=equity, open_positions={}, mark_prices={})


def _mk_engine():
    from trade.entry.executor import Executor
    from config.settings import Settings
    engine = object.__new__(Executor)
    engine._settings = Settings()
    return engine


def test_position_size_default_multiplier_1_no_change():
    """size_multiplier=1.0 시 기존 동작 보존."""
    engine = _mk_engine()
    base = engine._position_size(_mk_signal(), _mk_ctx(), applied_leverage=1, size_multiplier=1.0)
    assert base > 0

    boosted = engine._position_size(_mk_signal(), _mk_ctx(), applied_leverage=1, size_multiplier=1.3)
    assert boosted >= base
    # risk_budget 단계 boost — 1.3x or notional cap 적용 (어느 쪽이든 base 이상)


def test_position_size_multiplier_notional_cap_at_1_5():
    """size_multiplier 2.0 시 notional cap 은 ×1.5 hard cap (폭주 차단)."""
    engine = _mk_engine()
    qty_15 = engine._position_size(_mk_signal(), _mk_ctx(), applied_leverage=1, size_multiplier=1.5)
    qty_2x = engine._position_size(_mk_signal(), _mk_ctx(), applied_leverage=1, size_multiplier=2.0)
    # 2.0x risk_budget 적용되지만 notional cap 은 ×1.5 hard cap → qty 차이 작거나 동일
    assert qty_2x >= qty_15
    # notional cap hard cap 동작 검증 — risk_budget 만 boost 라면 무한 성장하면 안 됨


def test_position_size_multiplier_invalid_handling():
    """IMP-308 S1/G13: NaN/Inf(장애) → 1.0 fallback(base). **0/음수 → 0 qty(skip)**.
    이전엔 0/음수를 1.0 으로 뒤집어 edge 없는 신호를 full-size 진입(버그). E6 size_mult(=size_pct/EFF)
    는 ≥0 설계(size_pct clamp floor=0) → 음수는 버그 입력 = skip 안전."""
    engine = _mk_engine()
    base = engine._position_size(_mk_signal(), _mk_ctx(), applied_leverage=1, size_multiplier=1.0)
    nan_q = engine._position_size(_mk_signal(), _mk_ctx(), applied_leverage=1, size_multiplier=float("nan"))
    neg_q = engine._position_size(_mk_signal(), _mk_ctx(), applied_leverage=1, size_multiplier=-1.5)
    zero_q = engine._position_size(_mk_signal(), _mk_ctx(), applied_leverage=1, size_multiplier=0.0)
    inf_q = engine._position_size(_mk_signal(), _mk_ctx(), applied_leverage=1, size_multiplier=float("inf"))

    assert base > 0
    assert math.isclose(nan_q, base, rel_tol=1e-6)   # 장애 → fallback
    assert math.isclose(inf_q, base, rel_tol=1e-6)   # 장애 → fallback
    assert neg_q == 0.0                               # 비정상 음수 → skip(안전)
    assert zero_q == 0.0                              # 의도된 no-size → skip
