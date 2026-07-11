"""AB-0029 / IMP-377 E7 — BasisExtremeFade 엔진 테스트.

crowded positioning fade: basis 극단(부호→aggressor) + OI 군집 + 방향성 반전캔들 + non-panic.
또한 basis_pct wiring(binance_live_client.get_basis_pct) 단위/None-safety 회귀.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from engine.observe.scanner.binance_live_client import BinanceLiveClient
from engine.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.basis_extreme_fade_signal import BasisExtremeFadeEngine, is_enabled

_N = datetime(2026, 1, 1, tzinfo=timezone.utc)
_PATCH = "trade.strategy.engines.basis_extreme_fade_signal.analyze_snapshot"


def _mock_analysis(block_long=False, block_short=False):
    a = MagicMock()
    a.verdict = "NEUTRAL"
    a.score = 50
    a.reasons = ()
    a.volatility = MagicMock(sltp_multiplier=1.0)
    a.block_long = block_long
    a.block_short = block_short
    return a


def _base(n=40):
    """저진폭 횡보 base — ATR(14) 정의용."""
    closes = [100 + 0.5 * math.sin(i / 2.5) for i in range(n)]
    return [Candle(_N + timedelta(minutes=15 * i), c, c + 0.4, c - 0.4, c, 1000.0)
            for i, c in enumerate(closes)]


def _shooting_star():
    """bearish 반전 — upper_shadow ≥ 2×body, lower 미미. (숏 fade)"""
    o, cl = 100.0, 100.2          # body=0.2
    return Candle(_N + timedelta(minutes=15 * 40), o, 101.2, 99.95, cl, 1000.0)


def _hammer():
    """bullish 반전 — lower_shadow ≥ 2×body, upper 미미. (롱 fade)"""
    o, cl = 100.0, 99.8           # body=0.2
    return Candle(_N + timedelta(minutes=15 * 40), o, 100.05, 98.8, cl, 1000.0)


def _plain():
    """방향성 반전 없음 — 큰 몸통 추세봉."""
    return Candle(_N + timedelta(minutes=15 * 40), 100.0, 100.6, 99.9, 100.5, 1000.0)


def _snapshot(*, last=None, basis_pct=0.5, oi=5.0, vol_state="normal"):
    last = last if last is not None else _shooting_star()
    candles = _base() + [last]
    return MarketSnapshot(
        symbol="BTCUSDT", mark_price=candles[-1].close, funding_rate=0.0,
        candles_15m=candles, candles_1h=[], basis_pct=basis_pct,
        open_interest_change_pct=oi, vol_state=vol_state, regime="neutral",
    )


def _run(snap, **kw):
    with patch(_PATCH, return_value=_mock_analysis(**kw)):
        return BasisExtremeFadeEngine().evaluate(snap)


# ── 활성화 ──────────────────────────────────────────────
def test_disabled_by_default():
    assert is_enabled() is False


# ── 발화 (양방향) ───────────────────────────────────────
def test_fires_short_on_positive_basis_extreme():
    sig = _run(_snapshot(basis_pct=0.5, last=_shooting_star()))
    assert sig is not None
    assert sig.side == "short"
    assert sig.engine_name == "BasisExtremeFade"
    assert sig.trade_style == "scalp"
    assert sig.take_profit_2 <= sig.take_profit_1 < sig.entry_price < sig.stop_loss


def test_fires_long_on_negative_basis_extreme():
    sig = _run(_snapshot(basis_pct=-0.5, last=_hammer()))
    assert sig is not None
    assert sig.side == "long"
    assert sig.stop_loss < sig.entry_price < sig.take_profit_1 <= sig.take_profit_2


# ── 게이트별 차단 ───────────────────────────────────────
def test_no_fire_when_basis_below_threshold():
    assert _run(_snapshot(basis_pct=0.1)) is None      # 0.1 < 0.30


def test_no_fire_when_basis_none():
    assert _run(_snapshot(basis_pct=None)) is None


def test_no_fire_when_oi_below_min():
    assert _run(_snapshot(oi=0.5)) is None              # 0.5 < 2.0 (군집 미확인)


def test_no_fire_when_oi_none():
    assert _run(_snapshot(oi=None)) is None             # 확인 불가 → skip


def test_no_fire_in_panic_vol_state():
    assert _run(_snapshot(vol_state="panic")) is None


def test_no_fire_without_reversal_candle():
    assert _run(_snapshot(last=_plain())) is None       # 방향성 반전캔들 없음


def test_no_fire_when_block_short():
    assert _run(_snapshot(basis_pct=0.5), block_short=True) is None


def test_no_fire_when_block_long():
    assert _run(_snapshot(basis_pct=-0.5, last=_hammer()), block_long=True) is None


# ── basis_pct wiring 회귀 (binance_live_client.get_basis_pct) ──────────
def test_get_basis_pct_unit_is_percent():
    c = BinanceLiveClient.__new__(BinanceLiveClient)
    c._get_premium_index = lambda s: {"markPrice": "60861.30", "indexPrice": "60882.25"}
    b = c.get_basis_pct("BTCUSDT")
    assert abs(b - (60861.30 - 60882.25) / 60882.25 * 100.0) < 1e-9


def test_get_basis_pct_none_safe():
    c = BinanceLiveClient.__new__(BinanceLiveClient)
    c._get_premium_index = lambda s: None
    assert c.get_basis_pct("X") is None
    c._get_premium_index = lambda s: {"markPrice": "100"}     # indexPrice 누락
    assert c.get_basis_pct("X") is None
    c._get_premium_index = lambda s: {"markPrice": "100", "indexPrice": "0"}
    assert c.get_basis_pct("X") is None                        # index 0 → ZeroDiv 회피


def test_get_basis_pct_nan_safe():
    """Codex S2: NaN markPrice/indexPrice → index<=0 통과 못하므로 finite 검증으로 차단."""
    c = BinanceLiveClient.__new__(BinanceLiveClient)
    c._get_premium_index = lambda s: {"markPrice": "nan", "indexPrice": "100"}
    assert c.get_basis_pct("X") is None
    c._get_premium_index = lambda s: {"markPrice": "100", "indexPrice": "nan"}
    assert c.get_basis_pct("X") is None


def test_no_fire_on_nan_basis_or_oi():
    """Codex S2: NaN basis/oi 가 abs()<thr / <oi_min 비교(전부 False)로 gate 통과 못하게."""
    assert _run(_snapshot(basis_pct=float("nan"))) is None
    assert _run(_snapshot(oi=float("nan"))) is None
