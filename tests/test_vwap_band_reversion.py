"""AB-0029 / IMP-377 E10 — VWAPBandReversion 엔진 테스트."""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from engine.observe.scanner.market_data import Candle, MarketSnapshot
from engine.observe.analysis.vwap import compute_vwap
from trade.strategy.engines.vwap_band_reversion_signal import VWAPBandReversionEngine, is_enabled

_N = datetime(2026, 1, 1, tzinfo=timezone.utc)
_PATCH = "trade.strategy.engines.vwap_band_reversion_signal.analyze_snapshot"


def _mock_analysis(block_long=False, block_short=False):
    a = MagicMock()
    a.verdict = "NEUTRAL"
    a.score = 50
    a.reasons = ()
    a.volatility = MagicMock(sltp_multiplier=1.0)
    a.block_long = block_long
    a.block_short = block_short
    return a


def _ranging(amp=1.5, n=40):
    """저진폭 사인 = 낮은 ADX 횡보."""
    closes = [100 + amp * math.sin(i / 2.5) for i in range(n)]
    return [Candle(_N + timedelta(minutes=15 * i), c, c + 0.4, c - 0.4, c, 1000.0)
            for i, c in enumerate(closes)]


def _candles(*, climax=True, hammer=True, deep=True, trend=False):
    if trend:
        # 강한 추세 = 높은 ADX → range 게이트 차단
        base = [Candle(_N + timedelta(minutes=15 * i), 100 + i, 100 + i + 0.4, 100 + i - 0.4, 100 + i, 1000.0)
                for i in range(40)]
    else:
        base = _ranging()
    v = compute_vwap(base)
    sigma = v.vwap - v.lower_1sigma
    dip = (v.vwap - 3.0 * sigma) if deep else v.vwap  # deep=2σ밖 / 얕음=VWAP중앙(2σ 미도달)
    vol = 2600.0 if climax else 900.0
    if hammer:
        last = Candle(_N + timedelta(minutes=15 * 40), dip + 0.1, dip + 0.13, dip - 1.0, dip, vol)
    else:
        last = Candle(_N + timedelta(minutes=15 * 40), dip, dip + 0.6, dip - 0.6, dip - 0.5, vol)
    return base + [last]


def _snapshot(candles=None, vol_state="unknown"):
    candles = candles if candles is not None else _candles()
    return MarketSnapshot(
        symbol="BTCUSDT", mark_price=candles[-1].close, funding_rate=0.0,
        candles_15m=candles, candles_1h=[], vol_state=vol_state,
    )


def _run(snap, **kw):
    with patch(_PATCH, return_value=_mock_analysis(**kw)):
        return VWAPBandReversionEngine().evaluate(snap)


def test_disabled_by_default():
    assert is_enabled() is False


def test_fires_long_at_lower_2sigma():
    sig = _run(_snapshot())
    assert sig is not None
    assert sig.side == "long"
    assert sig.engine_name == "VWAPBandReversion"
    assert sig.trade_style == "scalp"
    assert sig.stop_loss < sig.entry_price < sig.take_profit_1 <= sig.take_profit_2


def test_no_fire_in_trend():
    assert _run(_snapshot(_candles(trend=True))) is None


def test_no_fire_in_panic_vol_state():
    assert _run(_snapshot(vol_state="panic")) is None


def test_no_fire_without_climax_volume():
    assert _run(_snapshot(_candles(climax=False))) is None


def test_no_fire_without_reversal_candle():
    assert _run(_snapshot(_candles(hammer=False))) is None


def test_no_fire_when_not_at_2sigma():
    assert _run(_snapshot(_candles(deep=False))) is None


def test_no_fire_when_block_long():
    assert _run(_snapshot(), block_long=True) is None
