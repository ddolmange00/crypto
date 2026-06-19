"""IMP-005 CVD Accumulator 단위 테스트."""
from __future__ import annotations

import pytest

from engine.observe.scanner.cvd_accumulator import (
    CvdAccumulator,
    CvdBucket,
    get_global_accumulator,
    reset_global_accumulator,
)


# ─────────────────────────────────────────────────────────────────────────────
# Bucket 누적 정확성
# ─────────────────────────────────────────────────────────────────────────────


def test_add_trade_taker_buy_increments_buy_volume():
    """is_buyer_maker=False → taker buy → buy_volume + qty."""
    acc = CvdAccumulator()
    acc.add_trade("BTCUSDT", price=50000, qty=2.0, is_buyer_maker=False, ts_ms=1_000_000)
    deltas = acc.get_bucket_deltas("BTCUSDT", bucket_size_ms=900_000, count=1)
    assert deltas == [2.0]


def test_add_trade_taker_sell_increments_sell_volume():
    """is_buyer_maker=True → taker sell → sell_volume + qty → delta 음수."""
    acc = CvdAccumulator()
    acc.add_trade("BTCUSDT", price=50000, qty=3.0, is_buyer_maker=True, ts_ms=1_000_000)
    deltas = acc.get_bucket_deltas("BTCUSDT", bucket_size_ms=900_000, count=1)
    assert deltas == [-3.0]


def test_zero_or_negative_qty_ignored():
    """qty<=0인 trade는 누적 X."""
    acc = CvdAccumulator()
    acc.add_trade("BTCUSDT", price=50000, qty=0.0, is_buyer_maker=False, ts_ms=1_000_000)
    acc.add_trade("BTCUSDT", price=50000, qty=-1.0, is_buyer_maker=False, ts_ms=1_000_000)
    deltas = acc.get_bucket_deltas("BTCUSDT", bucket_size_ms=900_000, count=10)
    assert deltas == []


def test_multiple_trades_same_bucket():
    """같은 bucket 내 여러 trade → 합산."""
    acc = CvdAccumulator()
    base_ts = 1_700_000_000_000  # 임의 ms
    acc.add_trade("BTCUSDT", 50000, 1.0, False, base_ts)         # +1
    acc.add_trade("BTCUSDT", 50100, 0.5, True, base_ts + 1000)   # -0.5
    acc.add_trade("BTCUSDT", 50200, 2.0, False, base_ts + 2000)  # +2
    deltas = acc.get_bucket_deltas("BTCUSDT", 900_000, 1)
    assert deltas == [pytest.approx(2.5)]


def test_trades_split_across_buckets():
    """bucket 경계를 넘는 trade들 → 각 bucket에 분리."""
    acc = CvdAccumulator()
    # 15분 = 900_000 ms 경계
    bucket1_start = 900_000 * 100
    bucket2_start = 900_000 * 101
    acc.add_trade("BTCUSDT", 50000, 1.0, False, bucket1_start + 100)
    acc.add_trade("BTCUSDT", 50000, 0.5, True, bucket1_start + 200)  # bucket1: +0.5
    acc.add_trade("BTCUSDT", 50000, 3.0, False, bucket2_start + 100)  # bucket2: +3.0
    deltas = acc.get_bucket_deltas("BTCUSDT", 900_000, 10)
    assert deltas == [pytest.approx(0.5), pytest.approx(3.0)]


def test_cumulative_cvd():
    """get_cumulative_cvd → delta 누적합 시계열."""
    acc = CvdAccumulator()
    # 3개 bucket: +1, -0.5, +2 → 누적 [1, 0.5, 2.5]
    base = 900_000 * 1000
    acc.add_trade("BTCUSDT", 50000, 1.0, False, base)
    acc.add_trade("BTCUSDT", 50000, 0.5, True, base + 900_000)
    acc.add_trade("BTCUSDT", 50000, 2.0, False, base + 1_800_000)
    cumulative = acc.get_cumulative_cvd("BTCUSDT", 900_000, 10)
    assert cumulative == [pytest.approx(1.0), pytest.approx(0.5), pytest.approx(2.5)]


# ─────────────────────────────────────────────────────────────────────────────
# Bucket size + 메모리
# ─────────────────────────────────────────────────────────────────────────────


def test_multiple_bucket_sizes_independent():
    """동일 trade가 15m + 1h bucket 둘 다에 누적."""
    acc = CvdAccumulator()
    acc.add_trade("BTCUSDT", 50000, 1.0, False, 900_000 * 100, bucket_sizes_ms=[900_000, 3_600_000])
    d_15m = acc.get_bucket_deltas("BTCUSDT", 900_000, 1)
    d_1h = acc.get_bucket_deltas("BTCUSDT", 3_600_000, 1)
    assert d_15m == [1.0]
    assert d_1h == [1.0]


def test_max_buckets_fifo_eviction():
    """max_buckets 초과 시 오래된 bucket FIFO eviction."""
    acc = CvdAccumulator(max_buckets_per_symbol=3)
    for i in range(5):
        acc.add_trade("BTCUSDT", 50000, 1.0, False, 900_000 * (1000 + i))
    deltas = acc.get_bucket_deltas("BTCUSDT", 900_000, 10)
    # 마지막 3개만 보존
    assert len(deltas) == 3
    assert acc.get_bucket_count("BTCUSDT", 900_000) == 3


def test_symbol_isolation():
    """다른 심볼의 데이터 섞이지 않음."""
    acc = CvdAccumulator()
    acc.add_trade("BTCUSDT", 50000, 1.0, False, 1_000_000)
    acc.add_trade("ETHUSDT", 3000, 5.0, True, 1_000_000)
    assert acc.get_bucket_deltas("BTCUSDT", 900_000, 1) == [1.0]
    assert acc.get_bucket_deltas("ETHUSDT", 900_000, 1) == [-5.0]
    assert acc.get_bucket_deltas("SOLUSDT", 900_000, 1) == []


def test_case_insensitive_symbol():
    """심볼 대소문자 무관."""
    acc = CvdAccumulator()
    acc.add_trade("btcusdt", 50000, 1.0, False, 1_000_000)
    assert acc.get_bucket_deltas("BTCUSDT", 900_000, 1) == [1.0]
    assert acc.get_bucket_deltas("BTCusdt", 900_000, 1) == [1.0]


def test_clear():
    """clear() — 전체 또는 심볼별."""
    acc = CvdAccumulator()
    acc.add_trade("BTCUSDT", 50000, 1.0, False, 1_000_000)
    acc.add_trade("ETHUSDT", 3000, 1.0, False, 1_000_000)
    acc.clear("BTCUSDT")
    assert acc.get_bucket_deltas("BTCUSDT", 900_000, 1) == []
    assert acc.get_bucket_deltas("ETHUSDT", 900_000, 1) == [1.0]
    acc.clear()
    assert acc.get_bucket_deltas("ETHUSDT", 900_000, 1) == []


# ─────────────────────────────────────────────────────────────────────────────
# 글로벌 싱글톤
# ─────────────────────────────────────────────────────────────────────────────


def test_global_accumulator_singleton():
    """get_global_accumulator() 동일 인스턴스 반환."""
    reset_global_accumulator()
    a1 = get_global_accumulator()
    a2 = get_global_accumulator()
    assert a1 is a2


def test_global_accumulator_reset():
    """reset_global_accumulator() 후 새 인스턴스."""
    a1 = get_global_accumulator()
    reset_global_accumulator()
    a2 = get_global_accumulator()
    assert a1 is not a2


# ─────────────────────────────────────────────────────────────────────────────
# cvd_values 통합 — WS 데이터 부족 시 OHLCV fallback
# ─────────────────────────────────────────────────────────────────────────────


def _make_candle(open_price: float, close_price: float, volume: float):
    """간단한 candle stub."""
    class _C:
        pass
    c = _C()
    c.open = open_price
    c.close = close_price
    c.volume = volume
    c.high = max(open_price, close_price)
    c.low = min(open_price, close_price)
    return c


def test_cvd_values_default_ohlcv_path():
    """use_ws=False → OHLCV 근사 경로 (기존 동작)."""
    from engine.observe.analysis.order_flow import cvd_values
    candles = [
        _make_candle(100, 101, 5),   # 양봉 → +5
        _make_candle(101, 100, 3),   # 음봉 → -3
        _make_candle(100, 100, 2),   # 도지 → 0
    ]
    cumulative = cvd_values(candles, use_ws=False)
    assert cumulative == [5.0, 2.0, 2.0]


def test_cvd_values_ws_fallback_when_insufficient():
    """use_ws=True지만 accumulator에 데이터 부족 → OHLCV fallback."""
    from engine.observe.analysis.order_flow import cvd_values
    reset_global_accumulator()  # WS 데이터 0건 보장
    candles = [
        _make_candle(100, 101, 5),
        _make_candle(101, 100, 3),
    ]
    cumulative = cvd_values(candles, use_ws=True, symbol="BTCUSDT")
    # OHLCV fallback → [5, 2]
    assert cumulative == [5.0, 2.0]


def test_cvd_values_ws_used_when_sufficient():
    """use_ws=True + accumulator에 충분한 데이터 → WS CVD 사용."""
    from engine.observe.analysis.order_flow import cvd_values
    reset_global_accumulator()
    acc = get_global_accumulator()
    # 5개 bucket × +1.0
    base = 900_000 * 1000
    for i in range(5):
        acc.add_trade("BTCUSDT", 50000, 1.0, False, base + i * 900_000)

    candles = [_make_candle(100, 101, 5) for _ in range(5)]
    cumulative = cvd_values(candles, use_ws=True, symbol="BTCUSDT", bucket_size_ms=900_000)
    # WS CVD: 누적 [1, 2, 3, 4, 5]. OHLCV였다면 [5, 10, 15, 20, 25]
    assert cumulative == [pytest.approx(1.0), pytest.approx(2.0), pytest.approx(3.0),
                         pytest.approx(4.0), pytest.approx(5.0)]
