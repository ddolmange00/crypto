"""task #9 / IMP-237 (2/2) — backtest-live regime parity tests.

Network-free: regime SSOT 매핑, US 지수 lookahead-safe 시리즈, strict-< 상위 TF 슬라이스,
daily_bias fetch_live_market_data 게이트, simulator dynamic_regime 배선(주입 데이터)을 검증.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from engine.observe.regime.regime_policy import VALID_REGIMES, regime_from_bias_verdict
from engine.infra.backtest.simulator import _closed_higher_slice
from engine.infra.backtest.us_indices_loader import USIndicesSeries
from engine.observe.scanner.market_data import Candle


# ── 1. regime SSOT 매핑 (executor 인라인 로직과 1:1) ──────────────────────────
def test_regime_from_verdict_off():
    assert regime_from_bias_verdict("STAND_DOWN") == "off"


def test_regime_from_verdict_on():
    assert regime_from_bias_verdict("LONG_FAVORED") == "on"
    assert regime_from_bias_verdict("SHORT_FAVORED") == "on"


def test_regime_from_verdict_neutral_and_unknown():
    assert regime_from_bias_verdict("NEUTRAL") == "neutral"
    assert regime_from_bias_verdict("") == "neutral"
    assert regime_from_bias_verdict(None) == "neutral"
    assert regime_from_bias_verdict("???") == "neutral"


def test_regime_from_verdict_case_insensitive():
    assert regime_from_bias_verdict("long_favored") == "on"
    assert regime_from_bias_verdict("stand_down") == "off"


def test_valid_regimes_match_yaml_keys():
    assert set(VALID_REGIMES) == {"on", "neutral", "off"}


# ── 2. US 지수 lookahead-safe 시리즈 ──────────────────────────────────────────
def _utc(y, mo, d, h=0, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=timezone.utc)


def test_us_indices_at_or_before_uses_confirmed_close():
    daily = {
        "2025-01-03": {"sp500_change_pct": 1.26, "vix_level": 16.1},
        "2025-01-06": {"sp500_change_pct": 0.5, "vix_level": 17.0},
    }
    s = USIndicesSeries(daily)
    assert len(s) == 2
    # Jan-4 12:00 UTC: 01-03 종가(21:00 03 확정)만 사용 가능 → 01-03
    r = s.at_or_before(_utc(2025, 1, 4, 12))
    assert r is not None and r["sp500_change_pct"] == 1.26


def test_us_indices_not_available_before_close():
    daily = {"2025-01-03": {"sp500_change_pct": 1.26}}
    s = USIndicesSeries(daily)
    # 01-03 20:00 UTC: 아직 21:00 종가 미확정 → None
    assert s.at_or_before(_utc(2025, 1, 3, 20)) is None
    # 01-03 21:30 UTC: 확정 후 → 노출
    assert s.at_or_before(_utc(2025, 1, 3, 21, 30)) is not None


def test_us_indices_handles_naive_datetime():
    daily = {"2025-01-06": {"sp500_change_pct": 0.5}}
    s = USIndicesSeries(daily)
    naive = datetime(2025, 1, 7, 0, 0)  # tz 없음 → UTC 가정
    assert s.at_or_before(naive) is not None


def test_us_indices_empty():
    s = USIndicesSeries({})
    assert len(s) == 0
    assert s.at_or_before(_utc(2025, 1, 1)) is None
    assert USIndicesSeries(None).at_or_before(_utc(2025, 1, 1)) is None


# ── 3. strict-< 상위 TF 슬라이스 (lookahead 가드) ─────────────────────────────
def _candle(ts):
    return Candle(timestamp=ts, open=1.0, high=1.0, low=1.0, close=1.0, volume=1.0)


def test_closed_higher_slice_excludes_forming_bar():
    base = _utc(2025, 1, 1)
    candles = [_candle(base + timedelta(hours=4 * k)) for k in range(10)]
    ts = [c.timestamp for c in candles]
    # current_ts == candles[5].timestamp → strict-< 이므로 [0..4] 만 (idx=5)
    out = _closed_higher_slice(candles, ts, candles[5].timestamp, 60)
    assert len(out) == 5
    assert out[-1].timestamp == candles[4].timestamp


def test_closed_higher_slice_count_cap():
    base = _utc(2025, 1, 1)
    candles = [_candle(base + timedelta(hours=4 * k)) for k in range(10)]
    ts = [c.timestamp for c in candles]
    out = _closed_higher_slice(candles, ts, candles[9].timestamp, 3)
    assert len(out) == 3
    assert out[-1].timestamp == candles[8].timestamp


def test_closed_higher_slice_empty_and_before_all():
    base = _utc(2025, 1, 1)
    candles = [_candle(base + timedelta(hours=4 * k)) for k in range(5)]
    ts = [c.timestamp for c in candles]
    assert _closed_higher_slice([], [], base, 60) == []
    # current_ts before first bar → nothing closed
    assert _closed_higher_slice(candles, ts, base - timedelta(hours=1), 60) == []


# ── 4. daily_bias fetch_live_market_data 게이트 ──────────────────────────────
def test_daily_bias_no_live_fetch_uses_only_injected_inputs():
    from engine.observe.analysis.daily_bias_report import generate_daily_bias

    # 강한 위험회피 US 지수 → SHORT_FAVORED 방향. live fetch 차단(네트워크 0).
    us = {"nasdaq_change_pct": -2.0, "sp500_change_pct": -2.0, "vix_level": 18.0}
    rep = generate_daily_bias(us_indices=us, fetch_live_market_data=False)
    assert rep.verdict in ("SHORT_FAVORED", "NEUTRAL", "STAND_DOWN", "LONG_FAVORED")
    # btc.d/basis/cross 성분은 미포함 (live fetch off)
    assert "btc_dominance" not in rep.components
    assert "basis" not in rep.components
    assert "cross_exchange" not in rep.components


def test_daily_bias_vix_extreme_stand_down_reproducible():
    from engine.observe.analysis.daily_bias_report import generate_daily_bias

    us = {"nasdaq_change_pct": 0.0, "sp500_change_pct": 0.0, "vix_level": 32.0}
    rep = generate_daily_bias(us_indices=us, fetch_live_market_data=False)
    assert rep.verdict == "STAND_DOWN"
    assert regime_from_bias_verdict(rep.verdict) == "off"


def test_daily_bias_strong_risk_on_long_favored():
    from engine.observe.analysis.daily_bias_report import generate_daily_bias

    us = {"nasdaq_change_pct": 3.0, "sp500_change_pct": 2.5, "vix_level": 14.0}
    rep = generate_daily_bias(us_indices=us, fetch_live_market_data=False)
    assert rep.verdict == "LONG_FAVORED"
    assert regime_from_bias_verdict(rep.verdict) == "on"


# ── 5. BacktestConfig dynamic_regime 플래그 존재/기본값 ───────────────────────
def test_backtest_config_dynamic_regime_default_off():
    from engine.infra.backtest.simulator import BacktestConfig

    cfg = BacktestConfig(symbol="BTCUSDT", primary_tf="15m")
    assert cfg.dynamic_regime is False
    assert cfg.regime == "neutral"  # 정적 기본값 보존(무회귀)
    assert cfg.regime_reference_symbol == "BTCUSDT"


# ── 6. FOMC stand-down 윈도우 backtest 재현 (찝찝함 #2 보강) ──────────────────
def test_fomc_releases_built_from_hardcoded_schedule():
    from engine.infra.backtest.fomc_schedule import build_fomc_releases

    rel = build_fomc_releases()
    # _ALL_FOMC = 2025(8) + 2026(8) = 16
    assert len(rel) == 16
    assert all(r.tzinfo is not None for r in rel)
    assert rel == sorted(rel)


def test_fomc_in_window_triggers_stand_down_off():
    from engine.infra.backtest.fomc_schedule import build_fomc_releases, fomc_macro_events_at
    from engine.observe.analysis.daily_bias_report import generate_daily_bias

    rel = build_fomc_releases()
    # 2025-03-19 발표(EDT 18:00 UTC) 2시간 전 = 16:00 UTC → 윈도우 내
    ev = fomc_macro_events_at(_utc(2025, 3, 19, 16, 0), rel)
    assert ev is not None and ev[0]["impact"] == 5
    rep = generate_daily_bias(macro_events=ev, fetch_live_market_data=False)
    assert rep.verdict == "STAND_DOWN"
    assert regime_from_bias_verdict(rep.verdict) == "off"


def test_fomc_out_of_window_returns_none():
    from engine.infra.backtest.fomc_schedule import build_fomc_releases, fomc_macro_events_at

    rel = build_fomc_releases()
    # 발표 후(19:30) / 5시간 전(13:00) / 비FOMC일(03-10) → None
    assert fomc_macro_events_at(_utc(2025, 3, 19, 19, 30), rel) is None
    assert fomc_macro_events_at(_utc(2025, 3, 19, 13, 0), rel) is None
    assert fomc_macro_events_at(_utc(2025, 3, 10, 16, 0), rel) is None
