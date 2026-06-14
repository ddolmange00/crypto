"""P1 — TradeStyle.DAY 1급화 (TF_STYLE_SR_REDESIGN P1, 2026-06-14).

핀:
 - DAY enum 존재 + value "day", TradeStyle("day")==TradeStyle.DAY (disk-recovery crash-fix).
 - Position(trade_style="day") 가 ValueError 없이 enum 정규화(base.py:248) — P0 이전엔 crash.
 - scalp/swing 불변(byte-identical) — DAY 추가가 기존 두 값을 안 건드림.
 - DAY 는 P1 단계에서 live 미유입(grade_resolves_to_style 가 scalp/swing 으로만 collapse) —
   이 테스트는 enum 계약만 격리 검증(행동 변화 없음).
"""
import pytest

from engine.execution.base import Position, PositionSide, TradeStyle


# ── enum 계약 ──
def test_day_member_exists():
    assert TradeStyle.DAY.value == "day"


def test_day_str_lookup_no_longer_raises():
    # P0 이전: TradeStyle("day") → ValueError (paper_broker:578 disk-recovery crash 경로).
    assert TradeStyle("day") is TradeStyle.DAY


def test_three_tier_complete():
    assert {s.value for s in TradeStyle} == {"scalp", "day", "swing"}


def test_scalp_swing_unchanged():
    # byte-identical: 기존 두 값은 그대로.
    assert TradeStyle("scalp") is TradeStyle.SCALP
    assert TradeStyle("swing") is TradeStyle.SWING


# ── Position 정규화(base.py __post_init__ str→enum) ──
def _pos(style):
    return Position(
        symbol="BTCUSDT", quantity=0.01, entry_price=100000.0, leverage=5,
        side=PositionSide.LONG, stop_loss=99000.0, take_profit_1=101000.0,
        take_profit_2=102000.0, trade_style=style,
    )


def test_position_accepts_day_str():
    p = _pos("day")
    assert isinstance(p.trade_style, TradeStyle)
    assert p.trade_style is TradeStyle.DAY
    assert p.trade_style.value == "day"   # 학습레코드 .value 경로


def test_position_rejects_garbage_style():
    with pytest.raises(ValueError):
        _pos("intraday")
