from dataclasses import replace
from datetime import datetime, timezone, timedelta

from trade.observe.analysis.confluence import analyze_snapshot
from trade.observe.analysis.daily_bias_report import generate_daily_bias
from trade.observe.analysis.events import score_crypto_event_risk
from trade.observe.analysis.market_bias import evaluate_market_bias
from trade.observe.analysis.orderbook import analyze_orderbook
from trade.observe.analysis.reversal_candle import (
    detect_reversal_candles,
    eval_pullback_quality,
    eval_short_setup_quality,
)
from trade.observe.analysis.session_risk_schedule import get_session_context
from trade.observe.analysis.volatility import apply_sltp_multiplier
from trade.observe.scanner.market_data import Candle, StaticMarketDataClient
from trade.strategy.engines.trend_pullback import TrendPullbackSignalEngine


def test_confluence_allows_static_pullback_snapshot():
    snapshot = StaticMarketDataClient().get_snapshot("BTCUSDT")

    report = analyze_snapshot(snapshot)

    assert report.symbol == "BTCUSDT"
    assert not report.block_entry
    assert report.verdict in {"ALLOW_LONG", "STRONG_LONG", "WAIT"}
    assert report.multi_timeframe.verdict == "BULL_PULLBACK"


def test_event_risk_blocks_critical_exchange_incident():
    report = score_crypto_event_risk({"event_flags": ("exchange_incident",)})

    assert report.gate == "BLOCK"
    assert report.block_entry
    assert report.score >= 40


def test_trend_pullback_blocks_critical_event_snapshot():
    base = StaticMarketDataClient().get_snapshot("ETHUSDT")
    snapshot = replace(base, event_flags=("stablecoin_depeg",))

    signal = TrendPullbackSignalEngine().evaluate(snapshot)

    assert signal is None


def test_orderbook_detects_strong_buy_pressure():
    orderbook = {
        "ask_prices": [100.1, 100.2, 100.3, 100.4, 100.5],
        "bid_prices": [99.9, 99.8, 99.7, 99.6, 99.5],
        "ask_volumes": [10, 10, 10, 10, 10],
        "bid_volumes": [500, 450, 400, 350, 300],
    }

    report = analyze_orderbook(orderbook)

    assert report.signal == "strong_buy"
    assert report.strength >= 8


def test_sltp_multiplier_expands_long_levels_from_entry():
    levels = apply_sltp_multiplier(
        entry_price=100,
        stop_loss=95,
        take_profit_1=105,
        take_profit_2=110,
        multiplier=2.0,
    )

    assert levels["stop_loss"] == 90
    assert levels["take_profit_1"] == 110
    assert levels["take_profit_2"] == 120


def test_market_bias_favors_long_on_us_risk_on_session():
    report = evaluate_market_bias(
        us_indices={
            "nasdaq_change_pct": 1.4,
            "sp500_change_pct": 0.9,
            "vix_change_pct": -7.0,
            "dollar_index_change_pct": -0.5,
        },
        earnings_events=(
            {"ticker": "NVDA", "tier": "mega_tech", "direction": "risk_on"},
        ),
    )

    assert report.preferred_side == "long"
    assert report.posture == "long_favored"
    assert not report.block_long
    assert report.block_short


def test_market_bias_blocks_longs_on_us_risk_off_session():
    report = evaluate_market_bias(
        us_indices={
            "nasdaq_change_pct": -1.8,
            "sp500_change_pct": -1.1,
            "vix_change_pct": 12.0,
            "dollar_index_change_pct": 0.6,
            "ten_year_yield_change_bps": 10,
        },
        social_events=(
            {
                "author": "Elon Musk",
                "topic": "crypto",
                "direction": "risk_off",
                "impact": 4,
            },
        ),
    )

    assert report.preferred_side == "short"
    assert report.posture == "short_favored"
    assert report.block_long
    assert not report.block_short


def test_market_bias_stands_down_near_high_impact_macro_release():
    report = evaluate_market_bias(
        us_indices={"nasdaq_change_pct": 0.8, "sp500_change_pct": 0.6},
        macro_events=(
            {"name": "US CPI", "impact": 5, "minutes_to_release": 20},
        ),
    )

    assert report.posture == "stand_down"
    assert report.block_long
    assert report.block_short


def test_confluence_market_bias_short_is_soft_not_block():
    """[방향 재설계 2026-06-15, 도리#1] market_bias 가 숏 선호여도 block_long 안 함(방향 veto 폐기).
    bias 는 confluence.score 소프트 가중(등급·우선순위)만 — block_long/short 는 안전 전용."""
    base = StaticMarketDataClient().get_snapshot("BTCUSDT")
    snapshot = replace(
        base,
        us_indices={
            "nasdaq_change_pct": -2.0,
            "sp500_change_pct": -1.4,
            "vix_change_pct": 15.0,
            "dollar_index_change_pct": 0.8,
        },
    )

    report = analyze_snapshot(snapshot)

    assert not report.block_long      # 방향 veto 폐기 — bias 는 점수가중만
    assert not report.block_short
    assert report.market_bias.preferred_side == "short"  # 소프트 신호는 여전히 산출


# ── SessionRiskSchedule 기본 테스트 ──────────────────────────────────────────


def test_session_asia_kst_09_is_cautious():
    """KST 09:00 = UTC 00:00 (weekday) → us_afterhours 세션, CAUTIOUS."""
    # 월요일 00:00 UTC (KST 09:00)
    now_utc = datetime(2026, 1, 5, 0, 0, 0, tzinfo=timezone.utc)  # 월요일
    ctx = get_session_context(now=now_utc)
    # UTC 00시 → _US_CLOSE(21) <= h or h==0 조건: us_afterhours
    assert ctx.session == "us_afterhours"
    assert ctx.entry_permission == "CAUTIOUS"
    assert ctx.kst_hour == 9


def test_session_us_regular_kst_00_is_allowed():
    """KST 00:00 = UTC 15:00 (weekday) → us_regular 세션, ALLOWED."""
    # 월요일 15:00 UTC (KST 00:00)
    now_utc = datetime(2026, 1, 5, 15, 0, 0, tzinfo=timezone.utc)
    ctx = get_session_context(now=now_utc)
    assert ctx.session == "us_regular"
    assert ctx.entry_permission == "ALLOWED"
    assert ctx.kst_hour == 0


def test_session_weekend_is_cautious():
    """토요일 → weekend 세션, CAUTIOUS."""
    now_utc = datetime(2026, 1, 3, 12, 0, 0, tzinfo=timezone.utc)  # 토요일
    ctx = get_session_context(now=now_utc)
    assert ctx.session == "weekend"
    assert ctx.entry_permission == "CAUTIOUS"


def test_session_fomc_window_size_down_not_blocked():
    """has_fomc_today=True + UTC 19:00 → fomc_window · CAUTIOUS · size reduce."""
    now_utc = datetime(2026, 1, 5, 19, 0, 0, tzinfo=timezone.utc)  # 월요일 19:00 UTC
    ctx = get_session_context(now=now_utc, has_fomc_today=True)
    assert ctx.session == "fomc_window"
    assert ctx.entry_permission == "CAUTIOUS"
    assert ctx.size_multiplier < 1.0


def test_session_econ_release_window_size_down_not_blocked():
    """has_major_econ_release=True + UTC 13:30 → econ_release · CAUTIOUS · size×0.5 (차단 아님)."""
    now_utc = datetime(2026, 1, 5, 13, 30, 0, tzinfo=timezone.utc)
    ctx = get_session_context(now=now_utc, has_major_econ_release=True)
    assert ctx.session == "econ_release"
    assert ctx.entry_permission == "CAUTIOUS"
    assert ctx.size_multiplier < 1.0


# ── DailyBiasReport 테스트 ────────────────────────────────────────────────────


def test_daily_bias_long_favored():
    """강한 미국 지수 상승 + BTC 4h 상승추세 → LONG_FAVORED verdict."""
    _NOW = datetime(2026, 1, 6, 10, 0, 0, tzinfo=timezone.utc)

    # BTC 4h 상승추세 캔들 (EMA20 > EMA50 보장)
    btc_4h = []
    base = 65000.0
    count = 60
    for i in range(count):
        ts = _NOW - timedelta(hours=4 * (count - i))
        close = base * (0.92 + 0.16 * i / max(count - 1, 1))
        btc_4h.append(Candle(ts, close * 0.999, close * 1.002, close * 0.997, close, 1000.0))

    report = generate_daily_bias(
        us_indices={
            "nasdaq_change_pct": 2.0,
            "sp500_change_pct": 1.5,
            "vix_level": 14.0,
        },
        btc_candles_4h=btc_4h,
    )

    assert report.verdict == "LONG_FAVORED"
    assert report.score > 0
    assert len(report.reasons) >= 1


def test_daily_bias_short_favored():
    """강한 미국 지수 하락 + BTC 4h 하락추세 → SHORT_FAVORED verdict."""
    _NOW = datetime(2026, 1, 6, 10, 0, 0, tzinfo=timezone.utc)

    # BTC 4h 하락추세 캔들 (EMA20 < EMA50 보장)
    btc_4h = []
    base = 65000.0
    count = 60
    for i in range(count):
        ts = _NOW - timedelta(hours=4 * (count - i))
        close = base * (1.08 - 0.16 * i / max(count - 1, 1))
        btc_4h.append(Candle(ts, close * 1.001, close * 1.002, close * 0.997, close, 1000.0))

    report = generate_daily_bias(
        us_indices={
            "nasdaq_change_pct": -2.0,
            "sp500_change_pct": -1.5,
            "vix_level": 18.0,
        },
        btc_candles_4h=btc_4h,
    )

    assert report.verdict == "SHORT_FAVORED"
    assert report.score < 0
    assert len(report.reasons) >= 1


def test_daily_bias_neutral():
    """미국 지수 소폭 등락 + 캔들 없음 → NEUTRAL verdict."""
    report = generate_daily_bias(
        us_indices={
            "nasdaq_change_pct": 0.1,
            "sp500_change_pct": 0.05,
            "vix_level": 16.0,
        },
    )

    assert report.verdict == "NEUTRAL"
    assert -15 <= report.score <= 15


def test_daily_bias_stand_down_fomc():
    """FOMC 발표 예정(impact=5, minutes_to_release=30) → STAND_DOWN verdict."""
    report = generate_daily_bias(
        us_indices={
            "nasdaq_change_pct": 0.5,
            "sp500_change_pct": 0.3,
            "vix_level": 15.0,
        },
        macro_events=[
            {
                "name": "FOMC Rate Decision",
                "impact": 5,
                "minutes_to_release": 30,
                "direction": "",
                "surprise_score": 0,
            }
        ],
    )

    assert report.verdict == "STAND_DOWN"
    assert len(report.caution_windows) >= 1


# ── ReversalCandle 테스트 ─────────────────────────────────────────────────────

_RC_NOW = datetime(2026, 1, 6, 10, 0, 0, tzinfo=timezone.utc)


def _make_candle(open_, high, low, close, volume=1000.0, offset_min=0):
    ts = _RC_NOW - timedelta(minutes=offset_min)
    return Candle(ts, open_, high, low, close, volume)


def test_detect_hammer_candle():
    """해머 캔들: lower_shadow >= 2*body, upper_shadow <= 0.5*body → '해머 캔들' 감지."""
    # body = 100-95 = 5, lower_shadow = 95-80 = 15 (>= 2*5=10), upper_shadow = 101-100 = 1 (<= 0.5*5=2.5)
    c_prev2 = _make_candle(200, 205, 195, 202, offset_min=30)
    c_prev1 = _make_candle(202, 206, 198, 200, offset_min=15)
    c_hammer = _make_candle(95, 101, 80, 100, offset_min=0)  # 해머

    candles = [c_prev2, c_prev1, c_hammer]
    patterns = detect_reversal_candles(candles, side="long")

    assert "해머 캔들" in patterns


def test_detect_shooting_star_candle():
    """슈팅스타 캔들: upper_shadow >= 2*body, lower_shadow <= 0.5*body → '슈팅스타' 감지."""
    # body = 100-95 = 5, upper_shadow = 115-100 = 15 (>= 2*5=10), lower_shadow = 95-94 = 1 (<= 0.5*5=2.5)
    c_prev2 = _make_candle(90, 95, 88, 92, offset_min=30)
    c_prev1 = _make_candle(92, 96, 90, 94, offset_min=15)
    c_star = _make_candle(95, 115, 94, 100, offset_min=0)  # 슈팅스타

    candles = [c_prev2, c_prev1, c_star]
    patterns = detect_reversal_candles(candles, side="short")

    assert "슈팅스타" in patterns


def test_detect_bullish_engulfing():
    """불리시 인글러핑: today_bull + prev_bear + today wraps prev body → '불리시 인글러핑' 감지."""
    # prev: open=105 close=100 (bear), body_hi=105, body_lo=100
    # today: open=99 (< body_lo), close=106 (> body_hi) → engulfing
    c_prev2 = _make_candle(110, 112, 108, 109, offset_min=30)
    c_prev_bear = _make_candle(105, 106, 99, 100, offset_min=15)  # 베어 캔들
    c_bull_engulf = _make_candle(99, 107, 98, 106, offset_min=0)  # 불리시 인글러핑

    candles = [c_prev2, c_prev_bear, c_bull_engulf]
    patterns = detect_reversal_candles(candles, side="long")

    assert "불리시 인글러핑" in patterns


def test_eval_pullback_quality_healthy():
    """눌림 중 거래량 감소 + 현재가 recent_hi보다 낮음 → healthy=True."""
    # 20봉: avg_vol=1000, 최근 5봉: avg_vol=500 (50% 감소 → vol_pct=-50%)
    # 현재가가 recent high보다 낮아야 is_pulling_back=True
    candles = []
    for i in range(20):
        ts = _RC_NOW - timedelta(minutes=15 * (25 - i))
        close = 65000.0
        # 후반부에 high 형성 후 낮아짐
        vol = 1000.0 if i < 15 else 500.0
        candles.append(Candle(ts, close * 0.999, close * 1.002, close * 0.997, close, vol))

    # 최근 10봉의 최고 close = 65000, 현재가는 64000 (< 65000 * 0.98 = 63700은 아니지만 테스트 설계)
    # is_pulling_back: price < recent_hi * 0.98 → 현재가 = 63600
    price = 63600.0
    # recent_hi 높게 만들기: 마지막 10봉 중 하나를 65500으로 올림
    candles[-5] = Candle(
        candles[-5].timestamp,
        65500 * 0.999, 65500 * 1.002, 65500 * 0.997, 65500.0, 500.0,
    )

    result = eval_pullback_quality(candles, price)

    assert result["healthy"] is True
    assert result["vol_pct"] < 0  # 거래량 감소 확인


def test_eval_short_setup_quality_healthy():
    """저거래량 데드캣 반등 → healthy=True (숏 진입 적합)."""
    # 20봉: avg_vol=1000, 최근 5봉: avg_vol=400 (vol_pct=-60%)
    # is_bouncing: price > recent_lo * 1.02 → recent_lo=63000, price=64000 (>63000*1.02=64260은 아님)
    # 조건: price=64500, recent_lo=63000 → 64500 > 63000*1.02=64260 ✓
    candles = []
    for i in range(20):
        ts = _RC_NOW - timedelta(minutes=15 * (25 - i))
        close = 64000.0
        vol = 1000.0 if i < 15 else 400.0
        candles.append(Candle(ts, close * 0.999, close * 1.001, close * 0.997, close, vol))

    # recent_lo를 63000으로 만들기: 최근 10봉 중 하나
    candles[-8] = Candle(
        candles[-8].timestamp,
        63100.0, 63200.0, 62900.0, 63000.0, 400.0,
    )

    price = 64500.0  # 63000 * 1.02 = 64260 < 64500 → is_bouncing=True
    result = eval_short_setup_quality(candles, price)

    assert result["healthy"] is True
    assert result["vol_pct"] < 0  # 저거래량 반등 확인
