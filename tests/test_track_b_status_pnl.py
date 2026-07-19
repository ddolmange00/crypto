"""Track B (2026-06-01): /status 누적 손익 (realized 오늘 / unrealized / total).

position_reconstructor SSOT 경유. fail-soft.
"""
from __future__ import annotations

from types import SimpleNamespace

import bot_app.status as bot  # P8 Tier2: status 빌더가 bot_status 로 이동(monkeypatch 네임스페이스 정합)
from trade.execute.base import Position, PositionSide
from trade.infra.common.time_utils import today_kst


def _opener(oid, pair_id):
    return {
        "id": oid, "ts": f"{today_kst()}T01:00:00+09:00", "symbol": "BTCUSDT",
        "side": "BUY", "direction": "LONG", "qty": 2.0, "price": 100.0,
        "signal": "Scalp3m", "note": "open", "pair_id": pair_id,
        "stop_loss": 95.0, "initial_entry_price": 100.0, "initial_stop_loss": 95.0,
        "fee": 0.0,
    }


def _closer(cid, oid):
    return {
        "id": cid, "ts": f"{today_kst()}T02:00:00+09:00", "symbol": "BTCUSDT",
        "side": "SELL", "direction": "LONG", "qty": 2.0, "price": 110.0,
        "note": "full_close", "pair_id": oid, "fee": 0.0,
    }


class _TL:
    def __init__(self, trades):
        self._trades = trades

    def get_trades(self, symbol=None):
        return list(self._trades)


def _open_position():
    return Position(
        symbol="ETHUSDT", quantity=2.0, entry_price=100.0, leverage=3,
        side=PositionSide.LONG, stop_loss=95.0,
    )


def test_pnl_summary_realized_unrealized_total(monkeypatch):
    trades = [_opener("o1", pair_id="c1"), _closer("c1", "o1")]
    tl = _TL(trades)
    broker = SimpleNamespace(positions={"ETHUSDT": _open_position()}, cash_balance=5000.0)
    monkeypatch.setattr(bot, "_get_valuation_price", lambda sym: 105.0, raising=False)

    out = bot._build_pnl_summary(broker, tl)

    # realized: gross (110-100)*2 = +20.00, fee 0 → net +20.00 (1건)
    assert "실현(오늘)" in out and "+20.00 USDT" in out and "(1건)" in out
    # unrealized: (105-100)*2 = +10.00
    assert "미실현(오픈)" in out and "+10.00 USDT" in out
    # total = 30.00
    assert "합계" in out and "+30.00 USDT" in out


def test_pnl_summary_no_trades_zero_realized(monkeypatch):
    broker = SimpleNamespace(positions={"ETHUSDT": _open_position()}, cash_balance=5000.0)
    monkeypatch.setattr(bot, "_get_valuation_price", lambda sym: 98.0, raising=False)

    out = bot._build_pnl_summary(broker, _TL([]))

    assert "실현(오늘): <b>+0.00 USDT</b> (0건)" in out
    # unrealized: (98-100)*2 = -4.00
    assert "-4.00 USDT" in out


def test_pnl_summary_fail_soft_returns_empty(monkeypatch):
    # broker.positions 접근 시 예외 → "" 반환 (status 깨지지 않음)
    class _Boom:
        @property
        def positions(self):
            raise RuntimeError("boom")

    out = bot._build_pnl_summary(_Boom(), _TL([]))
    assert out == ""


def test_daily_digest_summarizes_closed_cohort(monkeypatch):
    # S5(2026-07-19): 일일 결산 — target_date 청산 코호트(승/패/net R/P&L) 요약.
    trades = [_opener("o1", pair_id="c1"), _closer("c1", "o1")]
    broker = SimpleNamespace(positions={"ETHUSDT": _open_position()}, cash_balance=5000.0)
    monkeypatch.setattr("trade.risk.kill_switch.is_kill_active", lambda: False, raising=False)

    out = bot._build_daily_digest(broker, _TL(trades), today_kst())

    assert "일일 결산" in out and today_kst() in out
    # 1건 청산, win(110>100), net R 표본 존재
    assert "청산 완료: <b>1건</b>" in out and "승 1" in out and "패 0" in out
    assert "실현 P&L" in out and "+20.00 USDT" in out
    assert "합계 net R" in out
    assert "활성 포지션: 1개" in out
    assert "킬스위치" in out and "OFF" in out


def test_daily_digest_no_trades_message(monkeypatch):
    broker = SimpleNamespace(positions={}, cash_balance=5000.0)
    monkeypatch.setattr("trade.risk.kill_switch.is_kill_active", lambda: False, raising=False)

    out = bot._build_daily_digest(broker, _TL([]), today_kst())

    assert "체결·청산된 매매가 없습니다." in out
    assert "활성 포지션: 0개" in out


def test_daily_digest_fail_soft_returns_empty():
    class _Boom:
        def get_trades(self, symbol=None):
            raise RuntimeError("boom")

    out = bot._build_daily_digest(SimpleNamespace(positions={}), _Boom(), today_kst())
    assert out == ""


def test_status_message_includes_pnl_block(monkeypatch):
    trades = [_opener("o1", pair_id="c1"), _closer("c1", "o1")]
    monkeypatch.setattr(bot._state, "broker",
                        SimpleNamespace(positions={}, cash_balance=5000.0), raising=False)
    monkeypatch.setattr(bot._state, "trade_logger", _TL(trades), raising=False)
    monkeypatch.setattr(bot._state, "settings",
                        SimpleNamespace(mode="binance_virtual", symbols=["BTCUSDT"]),
                        raising=False)
    monkeypatch.setattr(bot, "_get_valuation_price", lambda sym: None, raising=False)

    out = bot._build_status_message()
    assert "💵 <b>손익</b>" in out
    assert "실현(오늘)" in out
