"""fade_geometry.fade_sl_tp 거동 lock — 4 fade 엔진(basis/crowd/spot_perp/max_pain) SL/TP SSOT.

레벨 SSOT 수렴 1-c: 4엔진 byte-identical 복붙 → 단일 헬퍼. 부호 정합·극단 보장·None 케이스 lock.
"""
from trade.strategy.engines.setup_primitives import fade_sl_tp


class _C:
    def __init__(self, c, h, l):
        self.close = c
        self.high = h
        self.low = l


class _Snap:
    symbol = "BTCUSDT"
    regime = "neutral"
    vol_state = None


def test_fade_sl_tp_long_sign_order():
    """long: sl < entry < tp1 <= tp2 (부호 정합)."""
    r = fade_sl_tp(_Snap(), [_C(100.0, 101.0, 99.0)], atr_value=2.0, side="long")
    assert r is not None
    sl, tp1, tp2 = r
    assert sl < 100.0 < tp1 <= tp2


def test_fade_sl_tp_short_sign_order():
    """short: tp2 <= tp1 < entry < sl."""
    r = fade_sl_tp(_Snap(), [_C(100.0, 101.0, 99.0)], atr_value=2.0, side="short")
    assert r is not None
    sl, tp1, tp2 = r
    assert tp2 <= tp1 < 100.0 < sl


def test_fade_sl_tp_sl_extends_to_candle_extreme():
    """SL = 신호캔들 극단 너머 보장(min/max) — wick 안쪽이면 그쪽으로 확장(노이즈 손절 회피)."""
    # long: last_low=95 가 entry-sl_mult*atr 보다 낮으면 SL=last_low-0.10*atr
    sl, _, _ = fade_sl_tp(_Snap(), [_C(100.0, 101.0, 95.0)], atr_value=2.0, side="long")
    # SL 은 두 후보 중 더 낮은(넓은) 쪽 ≤ 95 - 0.10*2 = 94.8
    assert sl <= 95.0 - 0.10 * 2.0 + 1e-9


def test_fade_sl_tp_zero_risk_returns_none():
    """risk<=0(atr=0 이고 캔들 극단이 entry와 동일) → None."""
    r = fade_sl_tp(_Snap(), [_C(100.0, 100.0, 100.0)], atr_value=0.0, side="long")
    assert r is None
