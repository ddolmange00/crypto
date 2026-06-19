"""IMP(2026-06-01) — pre-TP 결정론 이익 트레일 단위 테스트."""
from __future__ import annotations

import pytest

from engine.execute.execution.pre_tp_profit_trail import apply_pre_tp_profit_trail
from engine.execute.execution.base import PositionSide


def _pos(side=PositionSide.LONG, entry=100.0, sl=99.0, init_sl=99.0, tp1_hit=False):
    return type("P", (), {
        "side": side, "entry_price": entry, "stop_loss": sl,
        "initial_stop_loss": init_sl, "tp1_hit": tp1_hit, "symbol": "BTCUSDT",
        "opened_at": None,
    })()


@pytest.fixture(autouse=True)
def _trail_env(monkeypatch):
    monkeypatch.setenv("CRYPTO_PRE_TP_PROFIT_TRAIL_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_PRE_TP_TRAIL_TRIGGER_R", "0.5")
    monkeypatch.setenv("CRYPTO_PRE_TP_TRAIL_ATR_MULT", "2.0")
    # early-guard 는 conftest 가 OFF → allow_sl_tighten True (트레일 통과)


def test_disabled_noop(monkeypatch):
    monkeypatch.setenv("CRYPTO_PRE_TP_PROFIT_TRAIL_ENABLED", "0")
    p = _pos(sl=99.0)
    assert apply_pre_tp_profit_trail(p, mark=101.0, atr=0.5) is False
    assert p.stop_loss == 99.0


def test_below_trigger_no_trail():
    # 롱 entry100 init_sl99(risk1). mark=100.3 → +0.3R < 0.5 → 트레일 안 함(노이즈 보호)
    p = _pos(entry=100.0, sl=99.0, init_sl=99.0)
    assert apply_pre_tp_profit_trail(p, mark=100.3, atr=0.2) is False
    assert p.stop_loss == 99.0


def test_long_trails_up_when_in_profit():
    # +0.8R(>=0.5) → SL 을 mark - atr*2 = 100.8 - 0.2 = 100.6 으로 트레일(이익측·ratchet)
    p = _pos(entry=100.0, sl=99.0, init_sl=99.0)
    assert apply_pre_tp_profit_trail(p, mark=100.8, atr=0.1) is True
    assert p.stop_loss == pytest.approx(100.6)  # 중간이익 잠금


def test_imp331_swing_no_trail_at_0_8r():
    """IMP-331: swing 은 trigger 1.0R — 0.8R(scalp 면 발동)에선 미발동.
    ETH 사고(0.99R 본절 당김→반등 청산) 정확히 방지: 초기 SL 유지."""
    p = _pos(entry=100.0, sl=99.0, init_sl=99.0)
    p.trade_style = "swing"  # swing → trigger 1.0 (코드 default, _SWING env 미설정)
    assert apply_pre_tp_profit_trail(p, mark=100.8, atr=0.1) is False  # 0.8R<1.0 → 미발동
    assert p.stop_loss == 99.0  # 초기 SL 유지(노이즈 반등에도 본절 안 털림)


def test_imp331_swing_trails_wider_at_1r():
    """swing 1.0R 도달 시 발동하되 atr_mult 3.0(넓게) → scalp(2.0)보다 SL 여유."""
    p = _pos(entry=100.0, sl=99.0, init_sl=99.0)
    p.trade_style = "swing"
    # mark 101.0 → +1.0R ≥ swing 1.0 → 발동. SL = 101.0 - atr(0.1)*3.0 = 100.7 (scalp 면 100.8)
    assert apply_pre_tp_profit_trail(p, mark=101.0, atr=0.1) is True
    assert p.stop_loss == pytest.approx(100.7)


def test_imp331_swing_enum_runtime_recognized():
    """codex S1 회귀방지: 런타임 Position.trade_style 은 TradeStyle.SWING **enum**.
    str(enum)='TradeStyle.SWING'≠'swing' 라 enum 미인식 시 scalp 0.5R 로 빠져 swing
    보호가 런타임에서 안 먹는 버그였음 — enum 도 차등 적용되는지 박제."""
    from engine.execute.execution.base import TradeStyle
    p = _pos(entry=100.0, sl=99.0, init_sl=99.0)
    p.trade_style = TradeStyle.SWING  # 런타임 실제 enum
    # 0.8R < swing 1.0 → 미발동 (enum 미인식이면 scalp 0.5 로 발동했을 것)
    assert apply_pre_tp_profit_trail(p, mark=100.8, atr=0.1) is False
    assert p.stop_loss == 99.0


def test_short_trails_down():
    # 숏 entry100 init_sl101(risk1). mark=99.2 → +0.8R → SL = 99.2 + 0.2 = 99.4
    p = _pos(side=PositionSide.SHORT, entry=100.0, sl=101.0, init_sl=101.0)
    assert apply_pre_tp_profit_trail(p, mark=99.2, atr=0.1) is True
    assert p.stop_loss == pytest.approx(99.4)


def test_tp1_hit_noop_chandelier_territory():
    p = _pos(entry=100.0, sl=99.0, init_sl=99.0, tp1_hit=True)
    assert apply_pre_tp_profit_trail(p, mark=100.8, atr=0.1) is False


def test_ratchet_only_never_loosens():
    # 이미 SL 100.7 인데 후보 100.6 (더 낮음=완화) → ratchet 거부
    p = _pos(entry=100.0, sl=100.7, init_sl=99.0)
    assert apply_pre_tp_profit_trail(p, mark=100.8, atr=0.1) is False
    assert p.stop_loss == 100.7


def test_invalid_atr_noop():
    p = _pos(entry=100.0, sl=99.0, init_sl=99.0)
    assert apply_pre_tp_profit_trail(p, mark=100.8, atr=None) is False
    assert apply_pre_tp_profit_trail(p, mark=100.8, atr=0.0) is False
