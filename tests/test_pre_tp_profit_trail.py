"""IMP(2026-06-01, 방식교체 2026-07-08) — pre-TP 결정론 **구조 스윙로우** 이익 트레일 단위 테스트.

대표님 2026-07-08: 구 `mark ∓ ATR×mult`(mark-추종 "팍 쪼임") 삭제 → 최근 스윙 극값 ∓ ATR버퍼
(structural_stop.compute_structural_trail_candidate SSOT). trigger_r(0.5/1.0R)·ratchet·tp1 gate 는 불변.
"""
from __future__ import annotations

import pytest

from trade.manage.pre_tp_profit_trail import apply_pre_tp_profit_trail
from trade.execute.base import PositionSide

# structural_stop SSOT 상수(테스트 기대값 유도) — CRYPTO_STRUCTURAL_STOP_ATR_BUFFER 기본 0.25.
_ATR_BUFFER = 0.25


def _pos(side=PositionSide.LONG, entry=100.0, sl=99.0, init_sl=99.0, tp1_hit=False, style=None):
    return type("P", (), {
        "side": side, "entry_price": entry, "stop_loss": sl,
        "initial_stop_loss": init_sl, "tp1_hit": tp1_hit, "symbol": "BTCUSDT",
        "opened_at": None, "trade_style": style,
    })()


def _candles(low, high=None, n=45):
    """스윙 극값이 명확한 캔들 n개 — 롱 트레일=min(low), 숏=max(high). n≥swing lookback(40)."""
    high = 105.0 if high is None else high
    _C = type("C", (), {})
    out = []
    for _ in range(n):
        c = _C()
        c.low = low
        c.high = high
        c.open = c.close = (low + high) / 2.0
        out.append(c)
    return tuple(out)


@pytest.fixture(autouse=True)
def _trail_env(monkeypatch):
    monkeypatch.setenv("CRYPTO_PRE_TP_PROFIT_TRAIL_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_PRE_TP_TRAIL_TRIGGER_R", "0.5")
    # 스윙 lookback(10)·ATR버퍼(0.25)는 structural_stop SSOT default(별도 env 미설정).
    # early-guard 는 conftest 가 OFF → allow_sl_tighten True (트레일 통과)


def test_disabled_noop(monkeypatch):
    monkeypatch.setenv("CRYPTO_PRE_TP_PROFIT_TRAIL_ENABLED", "0")
    p = _pos(sl=99.0)
    assert apply_pre_tp_profit_trail(p, mark=101.0, atr=0.5, candles=_candles(low=100.2)) is False
    assert p.stop_loss == 99.0


def test_below_trigger_no_trail():
    # 롱 entry100 init_sl99(risk1). mark=100.3 → +0.3R < 0.5 → 트레일 안 함(구조 산출 前 gate)
    p = _pos(entry=100.0, sl=99.0, init_sl=99.0)
    assert apply_pre_tp_profit_trail(p, mark=100.3, atr=0.2, candles=_candles(low=100.2)) is False
    assert p.stop_loss == 99.0


def test_long_trails_to_swing_low_when_in_profit():
    # +0.8R(>=0.5). scalp(default) width_mult 1.0 → SL = swing_low(100.5) - atr(0.1)*0.25 = 100.475.
    p = _pos(entry=100.0, sl=99.0, init_sl=99.0)
    atr = 0.1
    assert apply_pre_tp_profit_trail(p, mark=100.8, atr=atr, candles=_candles(low=100.5)) is True
    assert p.stop_loss == pytest.approx(100.5 - atr * _ATR_BUFFER)  # 새 지지선 위 버퍼로 상향


def test_short_trails_to_swing_high():
    # 숏 entry100 init_sl101(risk1). mark=99.2 → +0.8R. SL = swing_high(99.8) + atr(0.1)*0.25 = 99.825
    p = _pos(side=PositionSide.SHORT, entry=100.0, sl=101.0, init_sl=101.0)
    atr = 0.1
    assert apply_pre_tp_profit_trail(p, mark=99.2, atr=atr, candles=_candles(low=98.0, high=99.8)) is True
    assert p.stop_loss == pytest.approx(99.8 + atr * _ATR_BUFFER)


def test_imp331_swing_no_trail_at_0_8r():
    """IMP-331: swing 은 trigger 1.0R — 0.8R(scalp 면 발동)에선 미발동(구조 산출 前 gate).
    ETH 사고(0.99R 본절 당김→반등 청산) 정확히 방지: 초기 SL 유지."""
    p = _pos(entry=100.0, sl=99.0, init_sl=99.0, style="swing")
    assert apply_pre_tp_profit_trail(p, mark=100.8, atr=0.1, candles=_candles(low=100.5)) is False
    assert p.stop_loss == 99.0


def test_imp331_swing_enum_runtime_recognized():
    """codex S1 회귀방지: 런타임 Position.trade_style 은 TradeStyle.SWING **enum**.
    enum 미인식 시 scalp 0.5R 로 빠져 0.8R 에 발동하던 버그 — enum 도 1.0R trigger 인식 박제."""
    from trade.execute.base import TradeStyle
    p = _pos(entry=100.0, sl=99.0, init_sl=99.0, style=TradeStyle.SWING)
    assert apply_pre_tp_profit_trail(p, mark=100.8, atr=0.1, candles=_candles(low=100.5)) is False
    assert p.stop_loss == 99.0


def test_tp1_hit_noop_chandelier_territory():
    p = _pos(entry=100.0, sl=99.0, init_sl=99.0, tp1_hit=True)
    assert apply_pre_tp_profit_trail(p, mark=100.8, atr=0.1, candles=_candles(low=100.5)) is False


def test_ratchet_only_never_loosens():
    # 이미 SL 100.7 인데 구조 후보 100.475 (더 낮음=완화) → ratchet 거부
    p = _pos(entry=100.0, sl=100.7, init_sl=99.0)
    assert apply_pre_tp_profit_trail(p, mark=100.8, atr=0.1, candles=_candles(low=100.5)) is False
    assert p.stop_loss == 100.7


def test_no_candles_atr_peak_backup_not_mark_follow(monkeypatch):
    """B-WOT: 캔들 미공급 → 구조 None → peak-ATR 백업(mark-follow 아님).

    mult=2.0 default · peak≈mark(100.8) → cand=100.8−0.2=100.6 (구조 없을 때 room 확보).
    구 mark∓ATR 단독 "팍 쪼임" 재도입 아님 — peak 앵커 + wider-of-two SSOT.
    """
    monkeypatch.delenv("CRYPTO_PRE_TP_WOT_ATR_MULT", raising=False)
    p = _pos(entry=100.0, sl=99.0, init_sl=99.0)
    assert apply_pre_tp_profit_trail(p, mark=100.8, atr=0.1, candles=None) is True
    assert p.stop_loss == pytest.approx(100.8 - 0.1 * 2.0)


def test_insufficient_candles_atr_peak_backup(monkeypatch):
    """스윙 lookback 미만 → 구조 불가 → peak-ATR 백업(B-WOT 구조 불명확 분기)."""
    monkeypatch.delenv("CRYPTO_PRE_TP_WOT_ATR_MULT", raising=False)
    p = _pos(entry=100.0, sl=99.0, init_sl=99.0)
    assert apply_pre_tp_profit_trail(p, mark=100.8, atr=0.1, candles=_candles(low=100.5, n=5)) is True
    assert p.stop_loss == pytest.approx(100.8 - 0.1 * 2.0)


def test_long_candidate_stays_below_mark():
    """quant REFUTE 보완: 롱 구조 candidate 는 mark 아래여야(SL>mark=즉시 스톱아웃 방지).
    이익구간 + swing_low≤mark 이면 cand=swing-buf<mark 보장 — 명시 박제."""
    p = _pos(entry=100.0, sl=99.0, init_sl=99.0)
    mark = 100.8
    assert apply_pre_tp_profit_trail(p, mark=mark, atr=0.1, candles=_candles(low=100.5)) is True
    assert p.stop_loss < mark  # SL 은 mark 아래(정상 트레일링)


def test_invalid_atr_noop():
    p = _pos(entry=100.0, sl=99.0, init_sl=99.0)
    assert apply_pre_tp_profit_trail(p, mark=100.8, atr=None, candles=_candles(low=100.5)) is False
    assert apply_pre_tp_profit_trail(p, mark=100.8, atr=0.0, candles=_candles(low=100.5)) is False
