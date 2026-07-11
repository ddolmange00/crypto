"""IMP-377 A1-ext — MaxPainPin 엔진 테스트.

Deribit max-pain 강한 핀 + 방향성 반전캔들 + non-panic fade (BTC/ETH). get_max_pain 모킹.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from engine.observe.scanner.deribit_skew_client import MaxPainResult
from engine.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.max_pain_pin_signal import MaxPainPinEngine, is_enabled

_N = datetime(2026, 1, 1, tzinfo=timezone.utc)
_AN = "trade.strategy.engines.max_pain_pin_signal.analyze_snapshot"
_CLIENT = "trade.strategy.engines.max_pain_pin_signal.get_default_client"


def _mock_analysis(block_long=False, block_short=False):
    a = MagicMock()
    a.verdict = "NEUTRAL"; a.score = 50; a.reasons = ()
    a.volatility = MagicMock(sltp_multiplier=1.0)
    a.block_long = block_long; a.block_short = block_short
    return a


def _base(n=40):
    closes = [100 + 0.5 * math.sin(i / 2.5) for i in range(n)]
    return [Candle(_N + timedelta(minutes=15 * i), c, c + 0.4, c - 0.4, c, 1000.0)
            for i, c in enumerate(closes)]


def _shooting_star():
    return Candle(_N + timedelta(minutes=15 * 40), 100.0, 101.2, 99.95, 100.2, 1000.0)


def _hammer():
    return Candle(_N + timedelta(minutes=15 * 40), 100.0, 100.05, 98.8, 99.8, 1000.0)


def _plain():
    return Candle(_N + timedelta(minutes=15 * 40), 100.0, 100.6, 99.9, 100.5, 1000.0)


def _mp(pin_distance, expiry_days=0.2, total_oi=5000.0):
    """pin_pressure 가 원하는 값이 되도록 distance/expiry 구성."""
    return MaxPainResult(
        currency="BTC", max_pain_strike=60000.0, spot_price=60000.0 * (1 + pin_distance / 100.0),
        distance_pct=pin_distance, expiry_days=expiry_days, total_oi=total_oi,
        n_strikes=30, timestamp="t",
    )


def _snap(symbol="BTCUSDT", last=None, vol_state="normal"):
    last = last if last is not None else _shooting_star()
    return MarketSnapshot(
        symbol=symbol, mark_price=100.0, funding_rate=0.0,
        candles_15m=_base() + [last], candles_1h=[], vol_state=vol_state, regime="neutral",
    )


def _run(snap, mp_result, **kw):
    client = MagicMock()
    client.get_max_pain.return_value = mp_result
    with patch(_CLIENT, return_value=client), patch(_AN, return_value=_mock_analysis(**kw)):
        return MaxPainPinEngine().evaluate(snap)


def test_disabled_by_default():
    assert is_enabled() is False


def test_fires_short_on_down_strong_pin():
    # spot > max_pain (dist>0) 강한 핀 → 하방 자석 → 숏 fade + bearish 반전캔들.
    sig = _run(_snap(last=_shooting_star()), _mp(pin_distance=+3.0))
    assert sig is not None and sig.side == "short"
    assert sig.engine_name == "MaxPainPin" and sig.trade_style == "scalp"
    assert sig.take_profit_2 <= sig.take_profit_1 < sig.entry_price < sig.stop_loss


def test_fires_long_on_up_strong_pin():
    sig = _run(_snap(last=_hammer()), _mp(pin_distance=-3.0))
    assert sig is not None and sig.side == "long"
    assert sig.stop_loss < sig.entry_price < sig.take_profit_1 <= sig.take_profit_2


def test_no_fire_on_weak_pin():
    # |dist|<2 → pin_pressure weak → skip.
    assert _run(_snap(), _mp(pin_distance=+0.5)) is None
    # 만기 멀음(>3d) → weak.
    assert _run(_snap(), _mp(pin_distance=+3.0, expiry_days=10.0)) is None


def test_no_fire_non_btc_eth():
    assert _run(_snap(symbol="SOLUSDT"), _mp(pin_distance=+3.0)) is None


def test_no_fire_when_max_pain_none():
    assert _run(_snap(), None) is None


def test_no_fire_on_low_oi():
    assert _run(_snap(), _mp(pin_distance=+3.0, total_oi=10.0)) is None  # <100 default


def test_no_fire_in_panic():
    assert _run(_snap(vol_state="panic"), _mp(pin_distance=+3.0)) is None


def test_no_fire_without_reversal_candle():
    assert _run(_snap(last=_plain()), _mp(pin_distance=+3.0)) is None


def test_eth_symbol_maps_and_fires():
    sig = _run(_snap(symbol="ETHUSDT", last=_shooting_star()), _mp(pin_distance=+3.0))
    assert sig is not None and sig.symbol == "ETHUSDT"
