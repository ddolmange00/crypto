"""Tests for all 5 signal engines — 조건 충족 시 시그널 생성, 조건 미충족 시 None 반환."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from engine.observe.scanner.market_data import Candle, MarketSnapshot
from engine.observe.analysis.technical import ema_series
from engine.decide.signal.trend_pullback import TrendPullbackSignalEngine
from engine.decide.signal.breakdown_signal import BreakdownSignalEngine
from engine.decide.signal.volatility_contraction import VolatilityContractionSignalEngine
from engine.decide.signal.liquidation_recover import LiquidationRecoverSignalEngine
from engine.decide.signal.funding_flow import FundingFlowSignalEngine


# ── 공통 상수 ─────────────────────────────────────────────────────────────────

_NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


# ── 분석 mock 헬퍼 ────────────────────────────────────────────────────────────

def _mock_analysis(verdict="ALLOW_LONG", score=60, sltp_mult=1.0,
                   block_long=False, block_short=False):
    """analyze_snapshot 반환값을 최소 mock으로 대체."""
    mock_vol = MagicMock()
    mock_vol.block_entry = False
    mock_vol.zone = "normal"
    mock_vol.sltp_multiplier = sltp_mult
    mock_vol.to_dict.return_value = {}

    mock_analysis = MagicMock()
    mock_analysis.verdict = verdict
    mock_analysis.score = score
    mock_analysis.reasons = ()
    mock_analysis.volatility = mock_vol
    mock_analysis.block_long = block_long
    mock_analysis.block_short = block_short
    mock_analysis.block_entry = block_long and block_short
    return mock_analysis


# ── 1h 캔들 헬퍼 ──────────────────────────────────────────────────────────────

def _make_uptrend_candles_1h(base, count=60):
    """EMA(20) > EMA(50)가 보장되는 1h 상승 캔들."""
    candles = []
    for i in range(count):
        ts = _NOW - timedelta(hours=(count - i))
        close = base * (0.97 + 0.06 * i / max(count - 1, 1))
        candles.append(Candle(ts, close*0.999, close*1.002, close*0.997, close, 1000.0))
    return candles


def _make_downtrend_candles_1h(base, count=60):
    """EMA(20) < EMA(50)가 보장되는 1h 하락 캔들."""
    candles = []
    for i in range(count):
        ts = _NOW - timedelta(hours=(count - i))
        close = base * (1.03 - 0.06 * i / max(count - 1, 1))
        candles.append(Candle(ts, close*1.001, close*1.002, close*0.997, close, 1000.0))
    return candles


# ── 15m 캔들 헬퍼 ─────────────────────────────────────────────────────────────

def _make_pullback_reclaim_15m(base, count=35):
    """TrendPullback 패턴: 지그재그로 RSI 65 내외 유지, 마지막 EMA 재돌파."""
    candles = []
    p = base * 0.990
    for i in range(count - 2):
        if i % 3 != 2:
            p = p * 1.002
        else:
            p = p * 0.999
        ts = _NOW - timedelta(minutes=15 * (count - i))
        candles.append(Candle(ts, p*0.999, p*1.002, p*0.997, p, 800.0))

    recent_closes = [c.close for c in candles]
    ema20_now = ema_series(recent_closes, 20)[-1] if len(recent_closes) >= 20 else base

    prev_close = ema20_now * 1.001
    prev_high = prev_close * 1.002
    ts_prev = _NOW - timedelta(minutes=15)
    candles.append(Candle(ts_prev, prev_close*0.999, prev_high, prev_close*0.997, prev_close, 600.0))

    last_close = prev_high * 1.003
    assert last_close > ema20_now
    assert last_close > prev_high
    ts_last = _NOW
    candles.append(Candle(ts_last, last_close*0.999, last_close*1.003, last_close*0.996, last_close, 2000.0))
    return candles


def _make_deadcat_breakdown_15m(base, count=35):
    """Breakdown 패턴: 지그재그 하락으로 RSI 35 내외, 마지막 EMA 이탈."""
    candles = []
    p = base * 1.010
    for i in range(count - 2):
        if i % 3 != 2:
            p = p * 0.998
        else:
            p = p * 1.001
        ts = _NOW - timedelta(minutes=15 * (count - i))
        candles.append(Candle(ts, p*1.001, p*1.002, p*0.997, p, 800.0))

    recent_closes = [c.close for c in candles]
    ema20_now = ema_series(recent_closes, 20)[-1] if len(recent_closes) >= 20 else base

    prev_close = ema20_now * 0.999
    prev_low = prev_close * 0.997
    ts_prev = _NOW - timedelta(minutes=15)
    candles.append(Candle(ts_prev, prev_close*1.001, prev_close*1.002, prev_low, prev_close, 600.0))

    last_close = prev_low * 0.997
    assert last_close < ema20_now
    assert last_close < prev_low
    ts_last = _NOW
    candles.append(Candle(ts_last, last_close*1.002, last_close*1.003, last_close*0.994, last_close, 2000.0))
    return candles


def _base_snapshot(
    symbol="BTCUSDT",
    mark_price=65000.0,
    funding_rate=0.00005,
    candles_15m=None,
    candles_1h=None,
    candles_4h=None,
    open_interest_change_pct=None,
    liquidation_usdt=None,
    us_indices=None,
):
    base = mark_price
    _1h = candles_1h or _make_uptrend_candles_1h(base, 60)
    _15m = candles_15m or _make_pullback_reclaim_15m(base, 35)
    _us = us_indices or {
        "nasdaq_change_pct": 0.35,
        "sp500_change_pct": 0.25,
        "vix_change_pct": -1.5,
        "dollar_index_change_pct": -0.05,
        "ten_year_yield_change_bps": -1.0,
    }
    return MarketSnapshot(
        symbol=symbol,
        mark_price=mark_price,
        funding_rate=funding_rate,
        candles_15m=_15m,
        candles_1h=_1h,
        candles_4h=candles_4h or [],
        open_interest_change_pct=open_interest_change_pct,
        liquidation_usdt=liquidation_usdt,
        us_indices=_us,
    )


# ── TrendPullbackSignalEngine ─────────────────────────────────────────────────

class TestTrendPullbackSignalEngine:

    def test_trend_pullback_signal_generated(self):
        """1h 상승추세 + 15m 눌림 재돌파 + funding_rate < 0.0005 → TradeSignal(side=long)."""
        base = 65000.0
        candles_1h = _make_uptrend_candles_1h(base, 60)
        candles_15m = _make_pullback_reclaim_15m(base, 35)

        snap = _base_snapshot(
            mark_price=candles_15m[-1].close,
            funding_rate=0.0001,
            candles_1h=candles_1h,
            candles_15m=candles_15m,
        )
        engine = TrendPullbackSignalEngine(max_funding_rate=0.0005)

        with patch(
            "engine.decide.signal.trend_pullback.analyze_snapshot",
            return_value=_mock_analysis(verdict="ALLOW_LONG", score=60),
        ):
            signal = engine.evaluate(snap)

        assert signal is not None, "조건 충족 시 시그널 생성 필수"
        assert signal.side == "long"
        assert signal.symbol == "BTCUSDT"
        assert signal.stop_loss < signal.entry_price
        assert signal.take_profit_1 > signal.entry_price

    def test_trend_pullback_blocked_downtrend(self):
        """1h EMA(20) < EMA(50) → None."""
        base = 65000.0
        candles_1h = _make_downtrend_candles_1h(base, 60)
        candles_15m = _make_pullback_reclaim_15m(base, 35)

        snap = _base_snapshot(
            mark_price=candles_15m[-1].close,
            funding_rate=0.0001,
            candles_1h=candles_1h,
            candles_15m=candles_15m,
        )
        engine = TrendPullbackSignalEngine()

        with patch(
            "engine.decide.signal.trend_pullback.analyze_snapshot",
            return_value=_mock_analysis(verdict="ALLOW_LONG", score=60),
        ):
            signal = engine.evaluate(snap)

        assert signal is None

    def test_trend_pullback_blocked_high_funding(self):
        """funding_rate > 0.0005 → None."""
        base = 65000.0
        candles_1h = _make_uptrend_candles_1h(base, 60)
        candles_15m = _make_pullback_reclaim_15m(base, 35)

        snap = _base_snapshot(
            mark_price=candles_15m[-1].close,
            funding_rate=0.0010,
            candles_1h=candles_1h,
            candles_15m=candles_15m,
        )
        engine = TrendPullbackSignalEngine(max_funding_rate=0.0005)

        with patch(
            "engine.decide.signal.trend_pullback.analyze_snapshot",
            return_value=_mock_analysis(verdict="ALLOW_LONG", score=60),
        ):
            signal = engine.evaluate(snap)

        assert signal is None


# ── BreakdownSignalEngine ─────────────────────────────────────────────────────

class TestBreakdownSignalEngine:

    def test_breakdown_signal_generated(self):
        """1h 하락추세 + 15m 데드캣 이탈 → TradeSignal(side=short)."""
        base = 65000.0
        candles_1h = _make_downtrend_candles_1h(base, 60)
        candles_15m = _make_deadcat_breakdown_15m(base, 35)

        snap = _base_snapshot(
            mark_price=candles_15m[-1].close,
            funding_rate=0.0001,
            candles_1h=candles_1h,
            candles_15m=candles_15m,
        )
        engine = BreakdownSignalEngine(max_funding_rate=0.0005)

        # AVOID는 통과 (BLOCK만 차단)
        with patch(
            "engine.decide.signal.breakdown_signal.analyze_snapshot",
            return_value=_mock_analysis(verdict="AVOID", score=40),
        ):
            signal = engine.evaluate(snap)

        assert signal is not None, "하락 조건 충족 시 숏 시그널 생성"
        assert signal.side == "short"
        assert signal.stop_loss > signal.entry_price
        assert signal.take_profit_1 < signal.entry_price

    def test_breakdown_blocked_uptrend(self):
        """1h EMA(20) > EMA(50) → None."""
        base = 65000.0
        candles_1h = _make_uptrend_candles_1h(base, 60)
        candles_15m = _make_deadcat_breakdown_15m(base, 35)

        snap = _base_snapshot(
            mark_price=candles_15m[-1].close,
            funding_rate=0.0001,
            candles_1h=candles_1h,
            candles_15m=candles_15m,
        )
        engine = BreakdownSignalEngine()

        with patch(
            "engine.decide.signal.breakdown_signal.analyze_snapshot",
            return_value=_mock_analysis(verdict="AVOID", score=40),
        ):
            signal = engine.evaluate(snap)

        assert signal is None


# ── VolatilityContractionSignalEngine ────────────────────────────────────────

def _make_uniform_candles_15m(base, count=60):
    """전 구간 동일 변동성(±0.005%) 캔들 — BB squeeze 미충족 보장.

    current_bb_width ≈ avg_bb_width 이므로 _SQUEEZE_RATIO(0.6) 조건 불충족.
    마지막 봉도 BB upper 이내에 위치하도록 설계.
    """
    candles = []
    for i in range(count):
        ts = _NOW - timedelta(minutes=15 * (count - i))
        # ±0.005% 동일 변동성 — squeeze 미발생
        close = base * (1.0 + 0.00005 * ((i % 3) - 1))
        candles.append(Candle(ts, close * 0.9999, close * 1.0001, close * 0.9998, close, 800.0))
    return candles


def _make_bb_squeeze_breakout_15m(base, count=60):
    """BB 스퀴즈 후 상방 돌파."""
    candles = []
    avg_vol = 1000.0
    for i in range(count - 1):
        ts = _NOW - timedelta(minutes=15 * (count - i))
        close = base * (1.0 + 0.00005 * (i % 5 - 2))
        candles.append(Candle(ts, close*0.9999, close*1.0002, close*0.9998, close, avg_vol))
    breakout_close = base * 1.010
    ts_last = _NOW
    candles.append(Candle(ts_last, breakout_close*0.998, breakout_close*1.002, breakout_close*0.996, breakout_close, avg_vol*2.0))
    return candles


def _make_bb_squeeze_breakdown_15m(base, count=60):
    """BB 스퀴즈 후 하방 돌파."""
    candles = []
    avg_vol = 1000.0
    for i in range(count - 1):
        ts = _NOW - timedelta(minutes=15 * (count - i))
        close = base * (1.0 + 0.00005 * (i % 5 - 2))
        candles.append(Candle(ts, close*1.0001, close*1.0002, close*0.9998, close, avg_vol))
    breakdown_close = base * 0.990
    ts_last = _NOW
    candles.append(Candle(ts_last, breakdown_close*1.002, breakdown_close*1.003, breakdown_close*0.994, breakdown_close, avg_vol*2.0))
    return candles


def _make_tight_squeeze_candles_15m(base, count=60):
    """BB 스퀴즈 조건 확실히 충족하는 캔들.

    0..19봉  : 정적 구간 (squeeze 계산 범위 밖)
    20..39봉 : 매우 넓은 변동폭 → _bb_squeeze lookback avg_width 높임
    40..58봉 : 매우 좁은 레인지 → current_bb width 낮춤 → squeeze=True
    마지막 봉: BB upper 상방 돌파 + 거래량 급증
    """
    from engine.decide.signal.volatility_contraction import _bollinger_bands as _bb
    candles = []
    # 0..19봉: 정적
    for i in range(20):
        ts = _NOW - timedelta(minutes=15 * (count - i))
        close = base
        candles.append(Candle(ts, close * 0.999, close * 1.001, close * 0.998, close, 500.0))
    # 20..39봉: 넓은 변동 (±5%)
    for i in range(20, 40):
        ts = _NOW - timedelta(minutes=15 * (count - i))
        close = base * (1.0 + 0.05 * ((i % 2) * 2 - 1))
        candles.append(Candle(ts, close * 0.99, close * 1.01, close * 0.98, close, 800.0))
    # 40..58봉: 매우 좁은 레인지
    for i in range(40, count - 1):
        ts = _NOW - timedelta(minutes=15 * (count - i))
        close = base * (1.0 + 0.00001 * (i % 3 - 1))
        candles.append(Candle(ts, close * 0.9999, close * 1.0001, close * 0.9998, close, 500.0))
    # 마지막 봉: BB upper 돌파
    closes_so_far = [c.close for c in candles]
    bb = _bb(closes_so_far[-20:])
    breakout_close = (bb["upper"] * 1.001) if bb else (base * 1.005)
    candles.append(Candle(
        _NOW, breakout_close * 0.999, breakout_close * 1.002,
        breakout_close * 0.997, breakout_close, 1500.0,
    ))
    return candles


def _make_tight_squeeze_breakdown_15m(base, count=60):
    """BB 스퀴즈 후 하방 돌파 패턴 (squeeze=True 보장)."""
    from engine.decide.signal.volatility_contraction import _bollinger_bands as _bb
    candles = []
    for i in range(20):
        ts = _NOW - timedelta(minutes=15 * (count - i))
        close = base
        candles.append(Candle(ts, close * 0.999, close * 1.001, close * 0.998, close, 500.0))
    for i in range(20, 40):
        ts = _NOW - timedelta(minutes=15 * (count - i))
        close = base * (1.0 + 0.05 * ((i % 2) * 2 - 1))
        candles.append(Candle(ts, close * 0.99, close * 1.01, close * 0.98, close, 800.0))
    for i in range(40, count - 1):
        ts = _NOW - timedelta(minutes=15 * (count - i))
        close = base * (1.0 + 0.00001 * (i % 3 - 1))
        candles.append(Candle(ts, close * 1.0001, close * 1.0002, close * 0.9998, close, 500.0))
    closes_so_far = [c.close for c in candles]
    bb = _bb(closes_so_far[-20:])
    breakdown_close = (bb["lower"] * 0.999) if bb else (base * 0.995)
    candles.append(Candle(
        _NOW, breakdown_close * 1.002, breakdown_close * 1.003,
        breakdown_close * 0.994, breakdown_close, 1500.0,
    ))
    return candles


class TestVolatilityContractionSignalEngine:

    def test_vol_contraction_long_signal_generated(self):
        """BB 스퀴즈 + 상방 돌파 + 1h 상승추세 → TradeSignal(side=long)."""
        base = 65000.0
        candles_15m = _make_tight_squeeze_candles_15m(base, 60)
        candles_1h = _make_uptrend_candles_1h(base * 1.01, 60)

        snap = _base_snapshot(
            mark_price=candles_15m[-1].close,
            funding_rate=0.0001,
            candles_1h=candles_1h,
            candles_15m=candles_15m,
        )
        engine = VolatilityContractionSignalEngine()

        with patch(
            "engine.decide.signal.volatility_contraction.analyze_snapshot",
            return_value=_mock_analysis(verdict="ALLOW_LONG", score=60),
        ):
            signal = engine.evaluate(snap)

        assert signal is not None, "BB 스퀴즈 + 상방 돌파 조건 충족 시 시그널 생성 필수"
        assert signal.side == "long"
        assert signal.stop_loss < signal.entry_price

    def test_vol_contraction_short_signal_generated(self):
        """BB 스퀴즈 + 하방 돌파 + 1h 하락추세 → TradeSignal(side=short)."""
        base = 65000.0
        candles_15m = _make_tight_squeeze_breakdown_15m(base, 60)
        candles_1h = _make_downtrend_candles_1h(base * 0.99, 60)

        snap = _base_snapshot(
            mark_price=candles_15m[-1].close,
            funding_rate=0.0001,
            candles_1h=candles_1h,
            candles_15m=candles_15m,
        )
        engine = VolatilityContractionSignalEngine()

        with patch(
            "engine.decide.signal.volatility_contraction.analyze_snapshot",
            return_value=_mock_analysis(verdict="ALLOW_LONG", score=60),
        ):
            signal = engine.evaluate(snap)

        assert signal is not None, "BB 스퀴즈 + 하방 돌파 조건 충족 시 시그널 생성 필수"
        assert signal.side == "short"
        assert signal.stop_loss > signal.entry_price

    def test_vol_contraction_none_when_no_squeeze(self):
        """BB 스퀴즈 미충족 캔들 → 반드시 None.

        _make_bb_squeeze_breakout_15m 은 전 구간 균일 변동성(약 ±0.005%)으로 생성되어
        current_bb_width ≈ avg_bb_width → _SQUEEZE_RATIO(0.6) 조건 불충족.
        따라서 _bb_squeeze() = False → signal = None 이 보장된다.
        """
        base = 65000.0
        # 전 구간 동일 변동폭(±0.005%) 캔들 — squeeze 미충족 보장
        candles_15m = _make_uniform_candles_15m(base, 60)
        candles_1h = _make_uptrend_candles_1h(base * 1.01, 60)

        snap = _base_snapshot(
            mark_price=candles_15m[-1].close,
            funding_rate=0.0001,
            candles_1h=candles_1h,
            candles_15m=candles_15m,
        )
        engine = VolatilityContractionSignalEngine()

        with patch(
            "engine.decide.signal.volatility_contraction.analyze_snapshot",
            return_value=_mock_analysis(verdict="ALLOW_LONG", score=60),
        ):
            signal = engine.evaluate(snap)

        assert signal is None, "균일 변동성 캔들은 BB 스퀴즈 미충족 → None 필수"

    def test_vol_contraction_sl_floor_widens_risk(self, monkeypatch):
        """IMP-251: CRYPTO_VOLCON_SL_FLOOR_ENABLED=1 시 risk_per_unit 가 ATR×frac 로 floor →
        closest-SL 과도 압축(명목 R:R 인플레) 방지. default OFF 는 기존 동작 보존."""
        base = 65000.0
        candles_15m = _make_tight_squeeze_candles_15m(base, 60)
        candles_1h = _make_uptrend_candles_1h(base * 1.01, 60)
        snap = _base_snapshot(
            mark_price=candles_15m[-1].close,
            funding_rate=0.0001,
            candles_1h=candles_1h,
            candles_15m=candles_15m,
        )
        engine = VolatilityContractionSignalEngine()
        with patch(
            "engine.decide.signal.volatility_contraction.analyze_snapshot",
            return_value=_mock_analysis(verdict="ALLOW_LONG", score=60),
        ):
            monkeypatch.delenv("CRYPTO_VOLCON_SL_FLOOR_ENABLED", raising=False)
            sig_off = engine.evaluate(snap)
            monkeypatch.setenv("CRYPTO_VOLCON_SL_FLOOR_ENABLED", "1")
            monkeypatch.setenv("CRYPTO_VOLCON_SL_MIN_ATR_FRAC", "3.0")
            sig_on = engine.evaluate(snap)

        assert sig_off is not None and sig_on is not None
        assert sig_off.side == "long" and sig_on.side == "long"
        risk_off = sig_off.entry_price - sig_off.stop_loss
        risk_on = sig_on.entry_price - sig_on.stop_loss
        # floor 는 risk 를 넓히기만 함; frac=3.0 이면 closest-SL(≤sl_mult·ATR) 보다 확실히 큼
        assert risk_on > risk_off


# ── LiquidationRecoverSignalEngine ───────────────────────────────────────────

def _make_liq_recover_candles_15m(base):
    """청산 스윕 후 회복 패턴 (롱 — 하방 스윕 후 sweep.high 돌파)."""
    candles = []
    count = 15
    avg_vol = 1000.0

    for i in range(count - 2):
        ts = _NOW - timedelta(minutes=15 * (count - i))
        close = base
        candles.append(Candle(ts, close*0.999, close*1.002, close*0.998, close, avg_vol))

    prior_low = base * 0.998
    sweep_low = prior_low * 0.990
    sweep_high = base * 1.001
    ts_sweep = _NOW - timedelta(minutes=15)
    candles.append(Candle(ts_sweep, base, sweep_high, sweep_low, base*0.995, avg_vol*3.0))

    recovery_close = sweep_high * 1.005
    ts_recovery = _NOW
    candles.append(Candle(ts_recovery, base*0.998, recovery_close*1.002, sweep_low*1.001, recovery_close, avg_vol*2.0))
    return candles


def _make_liq_recover_short_candles_15m(base):
    """상방 스윕 후 반전 패턴 (숏 — sweep.high > prior_range_high, recovery.close < sweep.low).

    LiquidationRecoverSignalEngine 숏 조건:
      sweep.high > prior_range_high (상방 스윕)
      recovery.close < sweep.low   (반전 확인)
      recovery.volume >= avg_vol * 1.2
    """
    candles = []
    count = 15
    avg_vol = 1000.0

    # prior range: base 부근에서 안정적 움직임
    for i in range(count - 2):
        ts = _NOW - timedelta(minutes=15 * (count - i))
        close = base
        candles.append(Candle(ts, close*0.999, close*1.001, close*0.998, close, avg_vol))

    # sweep 캔들: 상방으로 prior_range_high 돌파, 꼬리가 위로 길게
    prior_high = base * 1.001   # prior range의 최고가 (위 캔들들의 high)
    sweep_high = prior_high * 1.015  # prior_range_high 초과 확실히
    sweep_low = base * 0.999
    ts_sweep = _NOW - timedelta(minutes=15)
    candles.append(Candle(ts_sweep, base, sweep_high, sweep_low, base * 1.002, avg_vol * 3.0))

    # recovery 캔들: close < sweep.low (sweep_low = base * 0.999)
    recovery_close = sweep_low * 0.994  # sweep.low 아래로 확실히 이탈
    ts_recovery = _NOW
    candles.append(Candle(
        ts_recovery,
        base * 1.001,
        base * 1.002,
        recovery_close * 0.997,
        recovery_close,
        avg_vol * 2.0,  # >= avg_vol * 1.2 충족
    ))
    return candles


class TestLiquidationRecoverSignalEngine:

    def test_liq_recover_long(self):
        """liquidation_usdt >= 200000 + 스윕 + 회복 → TradeSignal(side=long)."""
        base = 65000.0
        candles_15m = _make_liq_recover_candles_15m(base)
        candles_1h = _make_uptrend_candles_1h(base, 60)

        snap = _base_snapshot(
            mark_price=candles_15m[-1].close,
            funding_rate=0.0001,
            candles_1h=candles_1h,
            candles_15m=candles_15m,
            liquidation_usdt=300_000.0,
        )
        engine = LiquidationRecoverSignalEngine(liq_threshold=200_000.0)

        with patch(
            "engine.decide.signal.liquidation_recover.analyze_snapshot",
            return_value=_mock_analysis(verdict="ALLOW_LONG", score=60),
        ):
            signal = engine.evaluate(snap)

        assert signal is not None
        assert signal.side == "long"
        assert signal.stop_loss < signal.entry_price

    def test_liq_recover_blocked_no_liq(self):
        """liquidation_usdt < 200000 → None."""
        base = 65000.0
        candles_15m = _make_liq_recover_candles_15m(base)
        candles_1h = _make_uptrend_candles_1h(base, 60)

        snap = _base_snapshot(
            mark_price=candles_15m[-1].close,
            funding_rate=0.0001,
            candles_1h=candles_1h,
            candles_15m=candles_15m,
            liquidation_usdt=50_000.0,
        )
        engine = LiquidationRecoverSignalEngine(liq_threshold=200_000.0)

        with patch(
            "engine.decide.signal.liquidation_recover.analyze_snapshot",
            return_value=_mock_analysis(verdict="ALLOW_LONG", score=60),
        ):
            signal = engine.evaluate(snap)

        assert signal is None

    def test_liq_recover_short(self):
        """IMP-249: short 청산은 음수 liquidation_usdt → 상방 스윕 + 반전 → TradeSignal(side=short)."""
        base = 65000.0
        candles_15m = _make_liq_recover_short_candles_15m(base)
        candles_1h = _make_downtrend_candles_1h(base, 60)

        snap = _base_snapshot(
            mark_price=candles_15m[-1].close,
            funding_rate=0.0001,
            candles_1h=candles_1h,
            candles_15m=candles_15m,
            liquidation_usdt=-300_000.0,  # IMP-249: short 청산 = 음수 부호
        )
        engine = LiquidationRecoverSignalEngine(liq_threshold=200_000.0)

        with patch(
            "engine.decide.signal.liquidation_recover.analyze_snapshot",
            return_value=_mock_analysis(verdict="ALLOW_LONG", score=60),
        ):
            signal = engine.evaluate(snap)

        assert signal is not None, "음수 청산(short) + 상방 스윕 + 반전 → 숏 시그널 생성 필수"
        assert signal.side == "short"
        assert signal.stop_loss > signal.entry_price
        assert signal.take_profit_1 < signal.entry_price

    # ── §16 B5 reversal-bear-bypass shadow (LiqRecover long) ────────────────
    @staticmethod
    def _clean_block_analysis(block_long=True, vol_block=False):
        """has_safety_block 판정 가능한 완전 analysis (event_risk/market_bias 명시 — 진리값 함정 회피)."""
        a = _mock_analysis(verdict="ALLOW_LONG", score=60, block_long=block_long)
        a.volatility.block_entry = vol_block
        a.event_risk = MagicMock(); a.event_risk.block_entry = False
        a.market_bias = MagicMock(); a.market_bias.posture = "neutral"
        return a

    def _liq_long_snap(self):
        base = 65000.0
        return _base_snapshot(
            mark_price=_make_liq_recover_candles_15m(base)[-1].close, funding_rate=0.0001,
            candles_1h=_make_uptrend_candles_1h(base, 60),
            candles_15m=_make_liq_recover_candles_15m(base), liquidation_usdt=300_000.0)

    def test_liq_recover_shadow_on_directional_block(self):
        # block_long(방향성) + shadow ON → long 실발화 None 이지만 would-fire shadow 기록.
        engine = LiquidationRecoverSignalEngine(liq_threshold=200_000.0)
        with patch("engine.decide.signal.liquidation_recover.analyze_snapshot",
                   return_value=self._clean_block_analysis(block_long=True)), \
             patch("engine.learn.review.reversal_bypass_shadow.record_reversal_bypass_would_fire") as rec, \
             patch.dict("os.environ", {"CRYPTO_REVERSAL_BEAR_BYPASS_SHADOW": "1"}):
            signal = engine.evaluate(self._liq_long_snap())
        assert signal is None                        # long 실발화 X
        assert rec.call_count == 1
        assert rec.call_args.kwargs.get("engine") == "LiquidationRecover"

    def test_liq_recover_no_shadow_when_safety_block(self):
        engine = LiquidationRecoverSignalEngine(liq_threshold=200_000.0)
        with patch("engine.decide.signal.liquidation_recover.analyze_snapshot",
                   return_value=self._clean_block_analysis(block_long=True, vol_block=True)), \
             patch("engine.learn.review.reversal_bypass_shadow.record_reversal_bypass_would_fire") as rec, \
             patch.dict("os.environ", {"CRYPTO_REVERSAL_BEAR_BYPASS_SHADOW": "1"}):
            signal = engine.evaluate(self._liq_long_snap())
        assert signal is None and rec.call_count == 0

    def test_liq_recover_real_long_unchanged_no_record(self):
        # block_long False → 실발화(기존) + shadow 기록 안 함.
        engine = LiquidationRecoverSignalEngine(liq_threshold=200_000.0)
        with patch("engine.decide.signal.liquidation_recover.analyze_snapshot",
                   return_value=self._clean_block_analysis(block_long=False)), \
             patch("engine.learn.review.reversal_bypass_shadow.record_reversal_bypass_would_fire") as rec, \
             patch.dict("os.environ", {"CRYPTO_REVERSAL_BEAR_BYPASS_SHADOW": "1"}):
            signal = engine.evaluate(self._liq_long_snap())
        assert signal is not None and signal.side == "long" and rec.call_count == 0

    def test_liq_recover_short_rejects_positive_liq(self):
        """IMP-249 회귀: 양수 청산(=long 청산)인데 숏 가격패턴이면 부호 불일치 → None.

        수정 전 버그: 게이트 `liq < threshold` 로 양수만 통과 → SHORT 분기가 양수 liq+숏패턴으로만
        발화(비정합), 실제 short 청산(음수)은 전부 reject 되어 死. 수정 후 SHORT 는 liq<0 바인딩.
        """
        base = 65000.0
        candles_15m = _make_liq_recover_short_candles_15m(base)
        candles_1h = _make_downtrend_candles_1h(base, 60)

        snap = _base_snapshot(
            mark_price=candles_15m[-1].close,
            funding_rate=0.0001,
            candles_1h=candles_1h,
            candles_15m=candles_15m,
            liquidation_usdt=300_000.0,  # 양수 = long 청산 → 숏 패턴과 부호 불일치
        )
        engine = LiquidationRecoverSignalEngine(liq_threshold=200_000.0)

        with patch(
            "engine.decide.signal.liquidation_recover.analyze_snapshot",
            return_value=_mock_analysis(verdict="ALLOW_LONG", score=60),
        ):
            signal = engine.evaluate(snap)

        assert signal is None, "양수 liq + 숏 패턴은 부호 불일치 → 진입 없음"

    def test_liq_recover_long_rejects_negative_liq(self):
        """IMP-249 회귀: 음수 청산(=short 청산)인데 롱 가격패턴이면 부호 불일치 → None."""
        base = 65000.0
        candles_15m = _make_liq_recover_candles_15m(base)
        candles_1h = _make_uptrend_candles_1h(base, 60)

        snap = _base_snapshot(
            mark_price=candles_15m[-1].close,
            funding_rate=0.0001,
            candles_1h=candles_1h,
            candles_15m=candles_15m,
            liquidation_usdt=-300_000.0,  # 음수 = short 청산 → 롱 패턴과 부호 불일치
        )
        engine = LiquidationRecoverSignalEngine(liq_threshold=200_000.0)

        with patch(
            "engine.decide.signal.liquidation_recover.analyze_snapshot",
            return_value=_mock_analysis(verdict="ALLOW_LONG", score=60),
        ):
            signal = engine.evaluate(snap)

        assert signal is None, "음수 liq + 롱 패턴은 부호 불일치 → 진입 없음"


# ── FundingFlowSignalEngine ───────────────────────────────────────────────────

def _make_funding_flow_15m_long(base, count=55):
    """15m close > EMA(20) 조건. RSI < 72 보장을 위해 지그재그 패턴 사용."""
    candles = []
    # RSI 과매수 방지: 상승/하락 교차 패턴으로 RSI ~50 유지
    for i in range(count - 1):
        ts = _NOW - timedelta(minutes=15 * (count - i))
        close = base * (1.001 if i % 2 == 0 else 0.999)
        candles.append(Candle(ts, close*0.999, close*1.001, close*0.998, close, 1000.0))
    last_close = base * 1.008
    candles.append(Candle(_NOW, last_close*0.999, last_close*1.001, last_close*0.997, last_close, 1000.0))
    return candles


def _make_funding_flow_15m_short(base, count=55):
    """15m close < EMA(20) 조건. RSI > 28 보장을 위해 지그재그 패턴 사용.

    마지막 2봉: prev > last (하락 모멘텀 확인 조건 충족).
    """
    candles = []
    # RSI 과매도 방지: 상승/하락 교차 패턴으로 RSI ~50 유지
    for i in range(count - 2):
        ts = _NOW - timedelta(minutes=15 * (count - i))
        close = base * (0.999 if i % 2 == 0 else 1.001)
        candles.append(Candle(ts, close*1.001, close*1.002, close*0.998, close, 1000.0))
    # prev봉: EMA20보다 약간 아래 (close < EMA20 확보)
    prev_close = base * 0.993
    candles.append(Candle(
        _NOW - timedelta(minutes=15),
        prev_close * 1.001, prev_close * 1.002, prev_close * 0.997, prev_close, 1000.0,
    ))
    # last봉: prev보다 더 낮아야 함 (last.close < previous.close 조건)
    last_close = prev_close * 0.997
    candles.append(Candle(_NOW, last_close * 1.001, last_close * 1.002, last_close * 0.994, last_close, 1000.0))
    return candles


class TestFundingFlowSignalEngine:

    def test_funding_flow_long(self):
        """neutral funding + OI > 3% + 1h 상승 + 15m EMA 상향 돌파 → TradeSignal(side=long)."""
        base = 65000.0
        candles_15m = _make_funding_flow_15m_long(base, 55)
        candles_1h = _make_uptrend_candles_1h(base, 60)

        snap = _base_snapshot(
            mark_price=candles_15m[-1].close,
            funding_rate=0.00005,
            candles_1h=candles_1h,
            candles_15m=candles_15m,
            open_interest_change_pct=4.0,
        )
        engine = FundingFlowSignalEngine(funding_neutral_max=0.0001, oi_expansion_min_pct=3.0)

        with patch(
            "engine.decide.signal.funding_flow.analyze_snapshot",
            return_value=_mock_analysis(verdict="ALLOW_LONG", score=60),
        ):
            signal = engine.evaluate(snap)

        assert signal is not None, "neutral funding + OI 팽창 + 1h 상승추세 + 15m EMA 돌파 → 시그널 생성 필수"
        assert signal.side == "long"
        assert "funding flow" in signal.reason

    def test_funding_flow_blocked_crowded(self):
        """abs(funding_rate) > 0.0001 → None."""
        base = 65000.0
        candles_15m = _make_funding_flow_15m_long(base, 55)
        candles_1h = _make_uptrend_candles_1h(base, 60)

        snap = _base_snapshot(
            mark_price=candles_15m[-1].close,
            funding_rate=0.0003,
            candles_1h=candles_1h,
            candles_15m=candles_15m,
            open_interest_change_pct=4.0,
        )
        engine = FundingFlowSignalEngine(funding_neutral_max=0.0001, oi_expansion_min_pct=3.0)

        with patch(
            "engine.decide.signal.funding_flow.analyze_snapshot",
            return_value=_mock_analysis(verdict="ALLOW_LONG", score=60),
        ):
            signal = engine.evaluate(snap)

        assert signal is None

    def test_funding_flow_blocked_low_oi(self):
        """OI 변화율 < 3.0% → None."""
        base = 65000.0
        candles_15m = _make_funding_flow_15m_long(base, 55)
        candles_1h = _make_uptrend_candles_1h(base, 60)

        snap = _base_snapshot(
            mark_price=candles_15m[-1].close,
            funding_rate=0.00005,
            candles_1h=candles_1h,
            candles_15m=candles_15m,
            open_interest_change_pct=1.0,
        )
        engine = FundingFlowSignalEngine(funding_neutral_max=0.0001, oi_expansion_min_pct=3.0)

        with patch(
            "engine.decide.signal.funding_flow.analyze_snapshot",
            return_value=_mock_analysis(verdict="ALLOW_LONG", score=60),
        ):
            signal = engine.evaluate(snap)

        assert signal is None

    def test_funding_flow_short(self):
        """neutral funding + OI > 3% + 1h 하락추세 + 15m EMA 하방 이탈 → TradeSignal(side=short)."""
        base = 65000.0
        candles_15m = _make_funding_flow_15m_short(base, 55)
        candles_1h = _make_downtrend_candles_1h(base, 60)

        snap = _base_snapshot(
            mark_price=candles_15m[-1].close,
            funding_rate=0.00005,
            candles_1h=candles_1h,
            candles_15m=candles_15m,
            open_interest_change_pct=4.0,
        )
        engine = FundingFlowSignalEngine(funding_neutral_max=0.0001, oi_expansion_min_pct=3.0)

        with patch(
            "engine.decide.signal.funding_flow.analyze_snapshot",
            return_value=_mock_analysis(verdict="ALLOW_LONG", score=60),
        ):
            signal = engine.evaluate(snap)

        assert signal is not None, "neutral funding + OI 팽창 + 1h 하락추세 + 15m EMA 이탈 → 숏 시그널 생성 필수"
        assert signal.side == "short"
        assert signal.stop_loss > signal.entry_price
        assert signal.take_profit_1 < signal.entry_price
        assert "funding flow" in signal.reason
