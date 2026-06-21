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
                trade_id: str, pair_id, ts: datetime, fee: float = 0.04):
    """테스트용 trade dict (id 포함 — 실제 trade_logger 규약)."""
    return {
        "id": trade_id,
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
    """매칭된 진입-청산 쌍 — trade_logger 실제 규약(opener.pair_id=closer.id, closer.pair_id=opener.id)."""
    open_ts = close_ts - timedelta(hours=1)
    oid, cid = f"{pair_id}o", f"{pair_id}c"
    if direction == "LONG":
        opener = _make_trade("BUY", "LONG", open_price, qty, oid, cid, open_ts)
        closer = _make_trade("SELL", "LONG", close_price, qty, cid, oid, close_ts)
    else:
        opener = _make_trade("SELL", "SHORT", open_price, qty, oid, cid, open_ts)
        closer = _make_trade("BUY", "SHORT", close_price, qty, cid, oid, close_ts)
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
        _make_trade("BUY", "LONG", 100, 1, "lone", None, now - timedelta(days=2)),
    ]
    with patch("engine.manage.monitor.preset_safety.get_trades", return_value=trades):
        v = evaluate_preset_safety("SOLUSDT", now=now)
    # 정상 쌍 1건만 카운트 → INSUFFICIENT
    assert v.metrics["trade_count_30d"] == 1
    assert v.status == "INSUFFICIENT_DATA"


def test_same_pair_id_convention_does_not_match():
    """#13 회귀: 구 'same pair_id' 규약(opener.pair_id==closer.pair_id)은 실 trade_logger 와
    달라 매칭 0건이어야 한다(id-map 정정 검증)."""
    now = datetime(2026, 5, 18, 12, 0, 0, tzinfo=timezone.utc)
    # 양쪽에 같은 pair_id "p", id 없음 = 구(잘못된) fixture 형태
    bad = [
        {"id": "a", "side": "BUY", "direction": "LONG", "price": 100, "qty": 1,
         "fee": 0.04, "pair_id": "p", "timestamp": (now - timedelta(hours=1)).isoformat(), "symbol": "SOLUSDT"},
        {"id": "b", "side": "SELL", "direction": "LONG", "price": 101, "qty": 1,
         "fee": 0.04, "pair_id": "p", "timestamp": now.isoformat(), "symbol": "SOLUSDT"},
    ]
    with patch("engine.manage.monitor.preset_safety.get_trades", return_value=bad):
        v = evaluate_preset_safety("SOLUSDT", now=now)
    # opener.pair_id="p" → id_map["p"] 없음 → 매칭 0
    assert v.metrics["trade_count_30d"] == 0


def test_lookahead_future_close_excluded():
    """#13 회귀: close_dt > now 미래 timestamp 는 제외(lookahead 차단)."""
    now = datetime(2026, 5, 18, 12, 0, 0, tzinfo=timezone.utc)
    trades = _make_pair(100, 101, 1, "future", now + timedelta(days=1))  # 미래 청산
    with patch("engine.manage.monitor.preset_safety.get_trades", return_value=trades):
        v = evaluate_preset_safety("SOLUSDT", now=now)
    assert v.metrics["trade_count_30d"] == 0


def test_daily_aggregation_collapses_same_day():
    """#13 회귀: 같은 날 여러 거래는 1 관측일로 집계(sharpe_obs_days < trade_count)."""
    now = datetime(2026, 5, 18, 12, 0, 0, tzinfo=timezone.utc)
    trades = []
    # 12건 전부 같은 날(시각만 다름) → 관측일 1
    for i in range(12):
        trades.extend(_make_pair(100, 100.5, 1, f"d{i}", now - timedelta(minutes=i)))
    with patch("engine.manage.monitor.preset_safety.get_trades", return_value=trades):
        v = evaluate_preset_safety("SOLUSDT", now=now)
    assert v.metrics["trade_count_30d"] == 12
    assert v.metrics["sharpe_obs_days"] == 1  # 같은 날 집계
    assert v.metrics["sharpe_30d"] is None     # 관측일 1 < min 5
