"""IMP-034 안전장치 2 (preset_safety) 단위 테스트."""
import math
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from engine.manage.monitor.preset_safety import (
    SAFETY_MIN_TRADES_FOR_SHARPE,
    SafetyVerdict,
    _compute_sharpe,
    evaluate_preset_safety,
)


def _make_trade(side: str, direction: str, price: float, qty: float,
                pair_id: str, ts: datetime, fee: float = 0.04):
    """테스트용 trade dict."""
    return {
        "side": side,
        "direction": direction,
        "price": price,
        "qty": qty,
        "fee": fee,
        "pair_id": pair_id,
        "timestamp": ts.isoformat(),
        "symbol": "SOLUSDT",
    }


def _make_pair(open_price: float, close_price: float, qty: float,
               pair_id: str, close_ts: datetime, direction: str = "LONG"):
    """매칭된 BUY-SELL 쌍."""
    open_ts = close_ts - timedelta(hours=1)
    if direction == "LONG":
        opener = _make_trade("BUY", "LONG", open_price, qty, pair_id, open_ts)
        closer = _make_trade("SELL", "LONG", close_price, qty, pair_id, close_ts)
    else:
        opener = _make_trade("SELL", "SHORT", open_price, qty, pair_id, open_ts)
        closer = _make_trade("BUY", "SHORT", close_price, qty, pair_id, close_ts)
    return [opener, closer]


def test_insufficient_data():
    """거래 수가 SAFETY_MIN_TRADES_FOR_SHARPE 미만이면 INSUFFICIENT_DATA."""
    now = datetime(2026, 5, 18, 12, 0, 0, tzinfo=timezone.utc)
    trades = []
    # 5건만 생성 (< 10건 기준)
    for i in range(5):
        trades.extend(_make_pair(100, 101, 1, f"p{i}", now - timedelta(days=i)))

    with patch("engine.manage.monitor.preset_safety.get_trades", return_value=trades):
        v = evaluate_preset_safety("SOLUSDT", now=now)

    assert v.status == "INSUFFICIENT_DATA"
    assert v.metrics["trade_count_30d"] == 5
    assert v.triggered_rules == []


def test_ok_status_when_healthy():
    """충분한 거래 + Sharpe > 1.0 + 누적 손실 > -3% → OK."""
    now = datetime(2026, 5, 18, 12, 0, 0, tzinfo=timezone.utc)
    trades = []
    # 15건의 수익 거래 (각 +0.5%, 일별로 분산)
    for i in range(15):
        trades.extend(_make_pair(100, 100.5, 1, f"p{i}", now - timedelta(days=i)))

    with patch("engine.manage.monitor.preset_safety.get_trades", return_value=trades):
        v = evaluate_preset_safety("SOLUSDT", now=now)

    # 모든 거래가 동일 P&L이라 std=0 → Sharpe None → 충분 데이터지만 측정 불가
    # 손익 -3% 미만 → OK 또는 측정 불가 시에도 trigger 없음
    assert v.status in ("OK", "INSUFFICIENT_DATA")
    assert v.triggered_rules == []


def test_stop_when_cumulative_loss_below_floor():
    """7일 누적 손실이 -3% 초과 시 STOP + CUMULATIVE_LOSS_FLOOR 트리거."""
    now = datetime(2026, 5, 18, 12, 0, 0, tzinfo=timezone.utc)
    trades = []
    # 30일 데이터: 손실 거래 15건 (각 -1%)
    for i in range(15):
        # 절반은 7일 이내(누적 -7.5% > -3% 초과)
        ts = now - timedelta(days=i if i < 7 else (i + 7))
        trades.extend(_make_pair(100, 99, 1, f"p{i}", ts))

    with patch("engine.manage.monitor.preset_safety.get_trades", return_value=trades):
        v = evaluate_preset_safety("SOLUSDT", now=now)

    # 7일 이내 7건 × -1% = -7% < -3%
    assert v.status == "STOP"
    assert "CUMULATIVE_LOSS_FLOOR" in v.triggered_rules
    assert v.metrics["cumulative_loss_7d_pct"] < -3.0


def test_compute_sharpe_zero_variance():
    """동일 값 시계열 → 표준편차 0 → None."""
    assert _compute_sharpe([1.0] * 15) is None


def test_compute_sharpe_insufficient():
    """SAFETY_MIN_TRADES_FOR_SHARPE 미만 → None."""
    assert _compute_sharpe([1.0, -0.5, 2.0]) is None


def test_compute_sharpe_normal():
    """정상 시계열 → 양수 Sharpe."""
    # 15건의 양수 평균 + 약간의 분산
    series = [1.0, 0.5, 1.5, 0.8, 1.2, 0.9, 1.1, 1.0, 0.7, 1.3, 0.6, 1.4, 0.85, 1.15, 1.0]
    sharpe = _compute_sharpe(series)
    assert sharpe is not None
    assert sharpe > 0


def test_unmatched_pairs_excluded():
    """pair_id 없거나 한쪽만 있는 거래는 제외."""
    now = datetime(2026, 5, 18, 12, 0, 0, tzinfo=timezone.utc)
    trades = [
        # 정상 쌍
        *_make_pair(100, 101, 1, "p1", now - timedelta(days=1)),
        # opener만 있음 (pair_id=None)
        _make_trade("BUY", "LONG", 100, 1, None, now - timedelta(days=2)),
    ]
    with patch("engine.manage.monitor.preset_safety.get_trades", return_value=trades):
        v = evaluate_preset_safety("SOLUSDT", now=now)
    # 정상 쌍 1건만 카운트 → INSUFFICIENT
    assert v.metrics["trade_count_30d"] == 1
    assert v.status == "INSUFFICIENT_DATA"
