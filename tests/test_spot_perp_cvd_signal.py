"""IMP-377 A2 — SpotPerpCVD 엔진 테스트.

spot-perp taker CVD 괴리(동적 z) + perp 반대추격 + 반전캔들 + non-panic fade.
taker_flow_client 모킹 + cvd_provider(z history) conftest 격리.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from engine.observe.analysis.divergence_baseline import get_cvd_provider
from engine.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.spot_perp_cvd_signal import SpotPerpCVDEngine, is_enabled

_N = datetime(2026, 1, 1, tzinfo=timezone.utc)
_AN = "trade.strategy.engines.spot_perp_cvd_signal.analyze_snapshot"
_CLIENT = "trade.strategy.engines.spot_perp_cvd_signal.get_default_taker_client"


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


def _bars(imbalance):
    """imbalance ∈ [-1,1] 을 만드는 60 동일봉. (100, tb) where (2tb-100)/100=imb → tb=(imb+1)*50."""
    tb = (imbalance + 1.0) * 50.0
    return [(100.0, tb)] * 60


def _seed_cvd_baseline(symbol="BTCUSDT", n=25, center=0.0):
    p = get_cvd_provider()
    for i in range(n):
        p.record(symbol, center + 0.02 * ((i % 5) - 2))  # median≈center, MAD≈0.02
    return p


def _snap(last=None, vol_state="normal"):
    last = last if last is not None else _hammer()
    return MarketSnapshot(
        symbol="BTCUSDT", mark_price=100.0, funding_rate=0.0,
        candles_15m=_base() + [last], candles_1h=[], vol_state=vol_state, regime="neutral",
    )


def _run(snap, spot_imb, perp_imb, **kw):
    client = MagicMock()
    client.get_perp_taker_bars.return_value = _bars(perp_imb) if perp_imb is not None else None
    client.get_spot_taker_bars.return_value = _bars(spot_imb) if spot_imb is not None else None
    with patch(_CLIENT, return_value=client), patch(_AN, return_value=_mock_analysis(**kw)):
        return SpotPerpCVDEngine().evaluate(snap)


def test_disabled_by_default():
    assert is_enabled() is False


def test_fires_long_on_spot_absorption():
    _seed_cvd_baseline()
    # spot 매수우세(+0.3) − perp 매도(−0.3) = div +0.6 → 롱 fade + hammer.
    sig = _run(_snap(last=_hammer()), spot_imb=0.3, perp_imb=-0.3)
    assert sig is not None and sig.side == "long"
    assert sig.engine_name == "SpotPerpCVD" and sig.trade_style == "scalp"
    assert sig.stop_loss < sig.entry_price < sig.take_profit_1 <= sig.take_profit_2


def test_fires_short_on_spot_distribution():
    _seed_cvd_baseline()
    sig = _run(_snap(last=_shooting_star()), spot_imb=-0.3, perp_imb=0.3)
    assert sig is not None and sig.side == "short"
    assert sig.take_profit_2 <= sig.take_profit_1 < sig.entry_price < sig.stop_loss


def test_no_fire_when_baseline_insufficient():
    assert _run(_snap(), spot_imb=0.3, perp_imb=-0.3) is None  # baseline 빈 → z None


def test_no_fire_when_z_below_threshold():
    _seed_cvd_baseline()
    # div 작음(spot 0.01 − perp 0.0 = 0.01) → |z|<2.
    assert _run(_snap(), spot_imb=0.01, perp_imb=0.0) is None


def test_no_fire_when_no_spot_bars():
    _seed_cvd_baseline()
    assert _run(_snap(), spot_imb=None, perp_imb=-0.3) is None


def test_no_fire_perp_same_side():
    _seed_cvd_baseline()
    # 롱 fade(div>0) 인데 perp 도 매수(+0.1) → 군중추종 → skip.
    # spot +0.5, perp +0.1 → div +0.4 (롱), but perp_imb>0 → skip.
    assert _run(_snap(last=_hammer()), spot_imb=0.5, perp_imb=0.1) is None


def test_no_fire_in_panic():
    _seed_cvd_baseline()
    assert _run(_snap(vol_state="panic"), spot_imb=0.3, perp_imb=-0.3) is None


def test_no_fire_without_reversal_candle():
    _seed_cvd_baseline()
    assert _run(_snap(last=_plain()), spot_imb=0.3, perp_imb=-0.3) is None


def test_no_fire_when_div_and_z_sign_disagree():
    # Codex S1 회귀: baseline median 높음(+0.6) → div=+0.4(양수)지만 z<0(median 아래).
    # 옛 코드(z<0→short)는 perp_imb>0 게이트 통과해 *잘못된 방향* 발화. 신코드는 동부호 불일치 skip.
    _seed_cvd_baseline(center=0.6)
    # spot 0.5, perp 0.1 → div +0.4(>0) ; z = (0.4-0.6)/MAD < 0 → 불일치.
    sig = _run(_snap(last=_shooting_star()), spot_imb=0.5, perp_imb=0.1)
    assert sig is None  # 방향 모호 → 진입 안 함(군중추종 재앙 차단)


def test_zscore_read_only_no_baseline_pollution():
    p = _seed_cvd_baseline()
    n0 = p.sample_count("BTCUSDT")
    _run(_snap(), spot_imb=0.3, perp_imb=-0.3)
    assert p.sample_count("BTCUSDT") == n0  # 엔진 read-only
