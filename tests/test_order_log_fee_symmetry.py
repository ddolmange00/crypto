"""IMP-302: _parse_order_log 진입/청산 fee 대칭 + 진입 fill 히스토리 제외 검증.

구버그: 롱 진입(BUY,pnl=0) skip → 진입 fee 누락(롱 과대) / 숏 진입(sell,pnl=0)만
fee 행으로 거래 히스토리에 노출. 수정: 모든 fill net 일별 합산 + 거래행은 청산만.
"""
from __future__ import annotations

import json

from engine.infra.ops.crypto_dashboard_state import _parse_order_log


def _fill(side, pnl, fee, price, ts="2026-06-01T10:00:00+00:00", sym="BTCUSDT", qty=0.1):
    return {"fill": {"side": side, "realized_pnl": pnl, "fee": fee, "price": price,
                     "quantity": qty, "symbol": sym, "timestamp": ts}}


def _write(tmp_path, fills):
    p = tmp_path / "orders.jsonl"
    p.write_text("\n".join(json.dumps(f) for f in fills), encoding="utf-8")
    return p


def test_long_entry_fee_now_counted_and_not_a_trade_row(tmp_path):
    """롱: 진입(buy,pnl=0,fee0.5) + 청산(sell,pnl=+10,fee0.5)."""
    fills = [
        _fill("buy", 0.0, 0.5, 100.0),
        _fill("sell", 10.0, 0.5, 110.0),
    ]
    trades, daily = [], {}
    _parse_order_log(_write(tmp_path, fills), "binance_virtual", trades, daily)
    # daily net = (0-0.5) + (10-0.5) = 9.0  (진입 fee 포함 = 대칭)
    assert round(sum(daily.values()), 4) == 9.0
    # 거래 히스토리엔 청산 1건만 (진입 fill 제외)
    assert len(trades) == 1
    assert trades[0]["pnl"] == 10.0


def test_short_entry_not_a_trade_row_but_fee_counted(tmp_path):
    """숏: 진입(sell,pnl=0,fee0.5) + 청산(buy,pnl=-3,fee0.5)."""
    fills = [
        _fill("sell", 0.0, 0.5, 100.0),
        _fill("buy", -3.0, 0.5, 103.0),
    ]
    trades, daily = [], {}
    _parse_order_log(_write(tmp_path, fills), "binance_virtual", trades, daily)
    # daily = (0-0.5) + (-3-0.5) = -4.0
    assert round(sum(daily.values()), 4) == -4.0
    # 숏 진입 fill 은 더 이상 거래 행 아님 (구버그=노출)
    assert len(trades) == 1
    assert trades[0]["pnl"] == -3.0


def test_long_short_symmetry(tmp_path):
    """동일 fee 구조의 롱/숏 → 진입 fee 가 양쪽 대칭으로 daily 에 반영."""
    long_fills = [_fill("buy", 0.0, 0.5, 100.0), _fill("sell", 0.0, 0.5, 100.0)]   # 둘 다 pnl0
    s_trades, s_daily = [], {}
    _parse_order_log(_write(tmp_path, long_fills), "binance_virtual", s_trades, s_daily)
    # 진입/청산 모두 pnl0 → daily = -1.0 (fee 2×0.5), 거래행 0
    assert round(sum(s_daily.values()), 4) == -1.0
    assert s_trades == []


def test_daily_count_only_closes(tmp_path):
    fills = [_fill("buy", 0.0, 0.5, 100.0), _fill("sell", 5.0, 0.5, 105.0)]
    trades, daily, count = [], {}, {}
    _parse_order_log(_write(tmp_path, fills), "binance_virtual", trades, daily, count)
    assert sum(count.values()) == 1  # 청산만 카운트(진입 제외)
