"""HTFSwingFailureEngine 단위 테스트.

테스트 케이스:
1. test_short_signal_on_swing_high_failure: 4h 스윙 고점 돌파 후 close 복귀 → short
2. test_long_signal_on_swing_low_failure:  4h 스윙 저점 이탈 후 close 복귀 → long
3. test_none_when_no_failure:              돌파 실패 없음 → None
4. test_none_when_insufficient_4h_bars:   4h 봉 부족 → None
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from engine.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.htf_swing_failure_signal import HTFSwingFailureEngine

_NOW = datetime(2026, 5, 17, 12, 0, 0, tzinfo=timezone.utc)

# ── 공통 mock 헬퍼 ────────────────────────────────────────────────────────────

def _mock_analysis(verdict="ALLOW_LONG", score=60, block_long=False, block_short=False):
    mock_vol = MagicMock()
    mock_vol.block_entry = False
    mock_vol.zone = "normal"
    mock_vol.sltp_multiplier = 1.0
    mock_vol.to_dict.return_value = {}

    mock_an = MagicMock()
    mock_an.verdict = verdict
    mock_an.score = score
    mock_an.reasons = ()
    mock_an.volatility = mock_vol
    mock_an.block_long = block_long
    mock_an.block_short = block_short
    mock_an.block_entry = block_long and block_short
    return mock_an


# ── 캔들 빌더 ─────────────────────────────────────────────────────────────────

def _make_flat_candles_4h(base: float, count: int) -> list:
    """flat 구조의 4h 캔들 (스윙 고/저점 명확하게 고정)."""
    candles = []
    for i in range(count):
        ts = _NOW - timedelta(hours=4 * (count - i))
        close = base
        candles.append(Candle(ts, close, close * 1.005, close * 0.995, close, 500.0))
    return candles


def _make_neutral_rsi_15m(base: float, count: int = 60) -> list:
    """RSI ≈ 50 수준의 15m 캔들 (상승/하락 교대 → RSI 필터 통과).

    짝수 봉은 소폭 상승, 홀수 봉은 소폭 하락하여 RSI가 중립(약 50)에 수렴.
    """
    candles = []
    close = base
    for i in range(count):
        ts = _NOW - timedelta(minutes=15 * (count - i))
        if i % 2 == 0:
            close = close * 1.001   # 소폭 상승
        else:
            close = close * 0.999   # 소폭 하락
        candles.append(Candle(ts, close, close * 1.001, close * 0.999, close, 200.0))
    return candles


def _base_snapshot(
    candles_4h,
    candles_15m=None,
    symbol="BTCUSDT",
    mark_price=65000.0,
    funding_rate=0.00005,
):
    _15m = candles_15m or _make_neutral_rsi_15m(mark_price, 60)
    return MarketSnapshot(
        symbol=symbol,
        mark_price=mark_price,
        funding_rate=funding_rate,
        candles_15m=_15m,
        candles_1h=[],   # HTFSwingFailure는 1h 미사용
        candles_4h=candles_4h,
    )


# ── 테스트 ────────────────────────────────────────────────────────────────────

class TestHTFSwingFailureEngine:

    def test_short_signal_on_swing_high_failure(self):
        """4h 스윙 고점 돌파 후 close 복귀 → short 신호 반환."""
        base = 65000.0
        # 1~23봉: base 수준 flat (swing_high = base * 1.005)
        candles_4h = _make_flat_candles_4h(base, 23)

        # 봉 24 (직전 봉, -2): high가 swing_high를 돌파
        swing_h = base * 1.005          # flat 봉들의 high
        prev_high = swing_h * 1.01      # 돌파 성공
        prev_close = swing_h * 1.005    # close는 swing_high 위
        ts_prev = _NOW - timedelta(hours=8)
        candles_4h.append(Candle(ts_prev, prev_close * 0.999, prev_high, prev_close * 0.997, prev_close, 800.0))

        # 봉 25 (현재 봉, -1): close가 swing_high 아래로 복귀 → 돌파 실패
        last_close = swing_h * 0.998    # swing_high 아래 복귀
        ts_last = _NOW - timedelta(hours=4)
        candles_4h.append(Candle(ts_last, last_close * 1.001, last_close * 1.002, last_close * 0.997, last_close, 600.0))

        snap = _base_snapshot(candles_4h=candles_4h, mark_price=last_close)
        engine = HTFSwingFailureEngine()

        with patch(
            "trade.strategy.engines.htf_swing_failure_signal.analyze_snapshot",
            return_value=_mock_analysis(verdict="ALLOW_SHORT", score=60, block_short=False),
        ):
            signal = engine.evaluate(snap)

        assert signal is not None, "short 신호가 생성되어야 합니다"
        assert signal.side == "short"
        assert signal.engine_name == "HTFSwingFailure"
        assert signal.trade_style == "swing"
        assert signal.stop_loss > signal.entry_price, "숏 SL은 진입가 위에 있어야 합니다"
        assert signal.take_profit_1 < signal.entry_price, "숏 TP1은 진입가 아래에 있어야 합니다"
        assert signal.take_profit_2 < signal.take_profit_1, "숏 TP2는 TP1보다 아래에 있어야 합니다"

    def test_same_4h_cooldown_on_persistent_instance(self):
        """IMP-349: **동일 인스턴스**에서 같은 4h 직전봉(prev_4h) 은 1회만 발화(쿨다운).

        엔진 풀 캐싱(_state 싱글톤)으로 인스턴스가 scan 간 보존될 때, _last_4h_ts 쿨다운이
        같은 4h 봉 내 재발화(체인 누적)를 막는다. (매 scan 재생성 시엔 이 state 가 리셋돼
        쿨다운 무력화 — 본 테스트가 보존 거동을 회귀가드.)"""
        base = 65000.0
        candles_4h = _make_flat_candles_4h(base, 23)
        swing_h = base * 1.005
        prev_high = swing_h * 1.01
        prev_close = swing_h * 1.005
        candles_4h.append(Candle(_NOW - timedelta(hours=8), prev_close * 0.999, prev_high,
                                 prev_close * 0.997, prev_close, 800.0))
        last_close = swing_h * 0.998
        candles_4h.append(Candle(_NOW - timedelta(hours=4), last_close * 1.001, last_close * 1.002,
                                 last_close * 0.997, last_close, 600.0))
        snap = _base_snapshot(candles_4h=candles_4h, mark_price=last_close)
        engine = HTFSwingFailureEngine()
        with patch(
            "trade.strategy.engines.htf_swing_failure_signal.analyze_snapshot",
            return_value=_mock_analysis(verdict="ALLOW_SHORT", score=60, block_short=False),
        ):
            first = engine.evaluate(snap)
            second = engine.evaluate(snap)  # 같은 prev_4h → 쿨다운
        assert first is not None, "1회차는 발화"
        assert second is None, "동일 인스턴스·동일 4h봉 2회차는 쿨다운으로 None 이어야 함"

    def test_long_signal_on_swing_low_failure(self):
        """4h 스윙 저점 하향 돌파 후 close 복귀 → long 신호 반환."""
        base = 65000.0
        candles_4h = _make_flat_candles_4h(base, 23)

        # swing_low = base * 0.995 (flat 봉들의 low)
        swing_l = base * 0.995

        # 직전 봉: low가 swing_low를 하향 돌파
        prev_low = swing_l * 0.99      # 하향 돌파
        prev_close = swing_l * 0.995   # close는 swing_low 아래
        ts_prev = _NOW - timedelta(hours=8)
        candles_4h.append(Candle(ts_prev, prev_close * 1.001, prev_close * 1.002, prev_low, prev_close, 800.0))

        # 현재 봉: close가 swing_low 위로 복귀 → 하향 돌파 실패
        last_close = swing_l * 1.002   # swing_low 위 복귀
        ts_last = _NOW - timedelta(hours=4)
        candles_4h.append(Candle(ts_last, last_close * 0.999, last_close * 1.002, last_close * 0.997, last_close, 600.0))

        snap = _base_snapshot(candles_4h=candles_4h, mark_price=last_close)
        engine = HTFSwingFailureEngine()

        with patch(
            "trade.strategy.engines.htf_swing_failure_signal.analyze_snapshot",
            return_value=_mock_analysis(verdict="ALLOW_LONG", score=60, block_long=False),
        ):
            signal = engine.evaluate(snap)

        assert signal is not None, "long 신호가 생성되어야 합니다"
        assert signal.side == "long"
        assert signal.engine_name == "HTFSwingFailure"
        assert signal.trade_style == "swing"
        assert signal.stop_loss < signal.entry_price, "롱 SL은 진입가 아래에 있어야 합니다"
        assert signal.take_profit_1 > signal.entry_price, "롱 TP1은 진입가 위에 있어야 합니다"
        assert signal.take_profit_2 > signal.take_profit_1, "롱 TP2는 TP1보다 위에 있어야 합니다"

    def test_none_when_no_failure(self):
        """돌파 실패 패턴 없음 → None 반환."""
        base = 65000.0
        candles_4h = _make_flat_candles_4h(base, 25)
        # 직전 봉과 현재 봉이 flat 범위 내에 있음 → 돌파 없음

        snap = _base_snapshot(candles_4h=candles_4h, mark_price=base)
        engine = HTFSwingFailureEngine()

        with patch(
            "trade.strategy.engines.htf_swing_failure_signal.analyze_snapshot",
            return_value=_mock_analysis(),
        ):
            signal = engine.evaluate(snap)

        assert signal is None, "돌파 실패 없으면 None을 반환해야 합니다"

    def test_none_when_insufficient_4h_bars(self):
        """4h 봉 부족(MIN=25) → None 반환."""
        base = 65000.0
        candles_4h = _make_flat_candles_4h(base, 20)  # 25봉 미만

        snap = _base_snapshot(candles_4h=candles_4h, mark_price=base)
        engine = HTFSwingFailureEngine()

        # analyze_snapshot은 호출되지 않아야 하지만 mock 유지
        with patch(
            "trade.strategy.engines.htf_swing_failure_signal.analyze_snapshot",
            return_value=_mock_analysis(),
        ):
            signal = engine.evaluate(snap)

        assert signal is None, "4h 봉 부족 시 None을 반환해야 합니다"
