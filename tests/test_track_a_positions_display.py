"""Track A (2026-06-01): /positions 표시 확장 검증.

- 모니터 cycle 생존 헤더 (마지막/다음 예상 체크)
- SWING 승격 이력 표시
- SL/TP 손익률% + 2차진입(추매) 트리거 표시
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import bot_app.commands_state as bot  # P8 Tier7: handle_positions/_get_valuation_price 가 bot_commands_state 로 이동
from trade.execute.base import Position, PositionSide, TradeStyle


def _broker_with(pos: Position):
    return SimpleNamespace(positions={pos.symbol: pos}, cash_balance=5000.0)


def _setup(monkeypatch, pos, *, last_check_ts=None, interval=5, mark=None):
    broker = _broker_with(pos)
    monkeypatch.setattr(bot._state, "broker", broker, raising=False)
    monkeypatch.setattr(bot._state, "trade_logger", None, raising=False)
    monkeypatch.setattr(bot._state, "settings",
                        SimpleNamespace(swing_pyramid_profit_pct=1.0, swing_pyramid_max_legs=2),
                        raising=False)
    monkeypatch.setattr(bot._state, "last_monitor_check_ts", last_check_ts, raising=False)
    monkeypatch.setattr(bot._state, "monitor_interval_seconds", interval, raising=False)
    monkeypatch.setattr(bot, "_get_valuation_price", lambda sym: mark, raising=False)


def _long_pos(**kw) -> Position:
    base = dict(
        symbol="BTCUSDT", quantity=0.01, entry_price=100000.0, leverage=5,
        side=PositionSide.LONG, stop_loss=95000.0,
        take_profit_1=103000.0, take_profit_2=106000.0,
    )
    base.update(kw)
    return Position(**base)


def test_positions_shows_monitor_check_header(monkeypatch):
    import time as _t
    pos = _long_pos()
    _setup(monkeypatch, pos, last_check_ts=_t.time() - 3, interval=5, mark=101000.0)
    out = bot.handle_positions({})
    assert "마지막 체크" in out
    assert "다음 예상 체크" in out


def test_positions_shows_sl_tp_pct(monkeypatch):
    pos = _long_pos()
    _setup(monkeypatch, pos, mark=101000.0)
    out = bot.handle_positions({})
    # SL 95000 = -5.00%, TP1 103000 = +3.00%, TP2 106000 = +6.00%
    assert "🛑 SL" in out and "-5.00%" in out
    assert "🎯 TP1" in out and "+3.00%" in out
    assert "🎯 TP2" in out and "+6.00%" in out


def test_positions_addon_off_shows_unset(monkeypatch):
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "0")  # default ON(2026-07-09) → 명시 OFF 로 미설정 표시 검증
    pos = _long_pos()
    _setup(monkeypatch, pos, mark=101000.0)
    out = bot.handle_positions({})
    assert "추매: 미설정" in out


def test_positions_addon_on_swing_shows_trigger(monkeypatch):
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    pos = _long_pos(trade_style=TradeStyle.SWING,
                    promoted_at=datetime.now(timezone.utc) - timedelta(minutes=12))
    _setup(monkeypatch, pos, mark=100500.0)
    out = bot.handle_positions({})
    # SWING 승격 이력
    assert "SWING ⬆️" in out
    assert "+12분" in out
    # 추매 트리거: R-트리거 SSOT(describe_addon_status, B-PYR 2026-07-14) — 구 %-profit 표시 폐기.
    # signal_engine="" → SCALP_BURST persona (max 1 leg, ≥1.0R). est = entry 100000 + 1.0R × risk 5000.
    assert "추매 1/1차" in out
    assert "≥1.0R + 반등확인" in out
    assert "105,000" in out


def test_positions_scalp_style_label(monkeypatch):
    pos = _long_pos()  # default SCALP
    _setup(monkeypatch, pos, mark=101000.0)
    out = bot.handle_positions({})
    assert "SCALP (단타)" in out


def test_positions_shows_current_price(monkeypatch):
    """주인님 요청(2026-06-05): /positions 에 현재가(mark) + 진입가 대비 % 표시."""
    pos = _long_pos()  # entry 100000
    _setup(monkeypatch, pos, mark=101000.0)
    out = bot.handle_positions({})
    assert "현재가" in out
    assert "101,000.0000" in out      # mark 가격 표시
    assert "(+1.00%)" in out          # 진입가 100000 대비 +1.00%


def test_positions_current_price_unavailable_graceful(monkeypatch):
    """valuation 불가(mark=None)면 '조회 불가' graceful 표시 (NameError/예외 없음)."""
    pos = _long_pos()
    _setup(monkeypatch, pos, mark=None)
    out = bot.handle_positions({})
    assert "현재가" in out
    assert "조회 불가" in out
