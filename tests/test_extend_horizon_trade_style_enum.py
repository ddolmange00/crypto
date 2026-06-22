"""deep-review S1 (2026-06-11): EXTEND_HORIZON/DOWNGRADE_HORIZON 이 Position.trade_style
enum 불변식을 raw str 로 깨뜨려 청산 학습레코드의 style 귀속이 None 으로 유실되던 결함 교정.

핀: 실제 Position(enum) 에 EXTEND_HORIZON/DOWNGRADE_HORIZON 실행 후 trade_style 이 여전히
TradeStyle enum 이고 .value 가 정상 동작(학습레코드 경로 position_monitor.py:1482 와 동일).
"""
import pytest

from engine.learn.ai_native.action_executor import ActionExecutor
from engine.learn.ai_native.schemas import LLMReviewResponse
from engine.execute.execution.base import Position, PositionSide, TradeStyle


def _resp(action, params):
    return LLMReviewResponse(
        action=action, confidence=0.8, reasoning="t", params=params,
        next_review_in_min=10, risk_flags=[], llm_model="m", llm_latency_ms=1.0, fallback=False,
    )


def _real_pos(style):
    return Position(
        symbol="BTCUSDT", quantity=0.01, entry_price=100000.0, leverage=5,
        side=PositionSide.LONG, stop_loss=99000.0, take_profit_1=101000.0,
        take_profit_2=102000.0, trade_style=style,
    )


@pytest.fixture
def _ex(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_DRY_RUN", "0")
    return ActionExecutor(broker=None, kill_switch_check=lambda action: False)


def test_extend_horizon_keeps_trade_style_enum(_ex):
    pos = _real_pos(TradeStyle.SCALP)
    _ex.execute(_resp("EXTEND_HORIZON", {"new_tp2": 103000.0}), pos, current_price=100500.0)
    # 핵심: raw str 아니라 TradeStyle enum 이어야 .value 가 학습레코드에 보존됨.
    # S4: 한 칸 사다리 — scalp→day(구식 2칸 점프 →swing 폐기, day 보존).
    assert isinstance(pos.trade_style, TradeStyle)
    assert pos.trade_style == TradeStyle.DAY
    assert getattr(getattr(pos, "trade_style", None), "value", None) == "day"  # 학습레코드 경로


def test_downgrade_horizon_keeps_trade_style_enum(_ex):
    pos = _real_pos(TradeStyle.SWING)
    _ex.execute(_resp("DOWNGRADE_HORIZON", {"new_tp1": 100800.0}), pos, current_price=100500.0)
    # S4: 한 칸 사다리 — swing→day(구식 2칸 점프 →scalp 폐기).
    assert isinstance(pos.trade_style, TradeStyle)
    assert pos.trade_style == TradeStyle.DAY
    assert getattr(getattr(pos, "trade_style", None), "value", None) == "day"


def test_s4_day_extends_to_swing(_ex):
    """S4: DAY 포지션 EXTEND → swing(한 칸). 구식엔 day 가 EXTEND 타겟에 없어 항상 swing 직행."""
    pos = _real_pos(TradeStyle.DAY)
    _ex.execute(_resp("EXTEND_HORIZON", {"new_tp2": 103000.0}), pos, current_price=100500.0)
    assert pos.trade_style == TradeStyle.SWING


def test_s4_day_downgrades_to_scalp(_ex):
    """S4: DAY 포지션 DOWNGRADE → scalp(한 칸)."""
    pos = _real_pos(TradeStyle.DAY)
    _ex.execute(_resp("DOWNGRADE_HORIZON", {"new_tp1": 100800.0}), pos, current_price=100500.0)
    assert pos.trade_style == TradeStyle.SCALP


def _pos_with_engine(engine):
    return Position(
        symbol="BTCUSDT", quantity=0.01, entry_price=100000.0, leverage=5,
        side=PositionSide.LONG, stop_loss=99000.0, take_profit_1=101000.0,
        take_profit_2=102000.0, trade_style=TradeStyle.SCALP, signal_engine=engine,
    )


def test_r4_2_extend_horizon_denied_for_deny_set_engine(_ex):
    # R4-2: 역추세/MR/초단타 엔진은 LLM EXTEND_HORIZON 도 구조경로(dynamic_tp_reanchor)와 동일 차단.
    pos = _pos_with_engine("FundingContrarian")  # _TP_EXTEND_DENY 멤버
    res = _ex.execute(_resp("EXTEND_HORIZON", {"new_tp2": 103000.0}), pos, current_price=100500.0)
    assert res.success is False
    assert "tp_extend_denied" in str(res.reason)
    assert pos.take_profit_2 == 102000.0          # TP2 불변(연장 차단)
    assert pos.trade_style == TradeStyle.SCALP     # style 도 swing 으로 안 바뀜


def test_r4_2_extend_horizon_allowed_for_trend_engine(_ex):
    # 추세 엔진(deny-set 아님)은 기존대로 연장 허용 — 차단이 과하지 않음(무회귀).
    pos = _pos_with_engine("TrendPullback")
    res = _ex.execute(_resp("EXTEND_HORIZON", {"new_tp2": 103000.0}), pos, current_price=100500.0)
    assert res.success is True
    assert pos.take_profit_2 == 103000.0          # 연장 적용
    assert pos.trade_style == TradeStyle.DAY       # S4: scalp→day(한 칸)
