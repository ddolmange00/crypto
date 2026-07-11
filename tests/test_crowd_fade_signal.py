"""IMP-377 A5 — CrowdFade 엔진 테스트.

군중↔스마트머니 괴리(동적 z-score) + taker 전환 + 반전캔들 + non-panic fade.
baseline provider(z-score history)는 conftest 가 per-test tmp 격리 + 싱글톤 리셋.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from engine.observe.analysis.divergence_baseline import get_default_provider
from engine.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.crowd_fade_signal import CrowdFadeEngine, is_enabled

_N = datetime(2026, 1, 1, tzinfo=timezone.utc)
_PATCH = "trade.strategy.engines.crowd_fade_signal.analyze_snapshot"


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
    closes = [100 + 0.5 * math.sin(i / 2.5) for i in range(n)]
    return [Candle(_N + timedelta(minutes=15 * i), c, c + 0.4, c - 0.4, c, 1000.0)
            for i, c in enumerate(closes)]


def _shooting_star():
    return Candle(_N + timedelta(minutes=15 * 40), 100.0, 101.2, 99.95, 100.2, 1000.0)


def _hammer():
    return Candle(_N + timedelta(minutes=15 * 40), 100.0, 100.05, 98.8, 99.8, 1000.0)


def _plain():
    return Candle(_N + timedelta(minutes=15 * 40), 100.0, 100.6, 99.9, 100.5, 1000.0)


def _seed_baseline(symbol="BTCUSDT", n=25, center=0.0):
    """median≈center, MAD≈0.02 인 25 표본 → div 극단 시 |z| 큼."""
    p = get_default_provider()
    for i in range(n):
        p.record(symbol, center + 0.02 * ((i % 5) - 2))
    return p


def _snapshot(*, crowd=1.93, top=1.14, taker=0.69, last=None, vol_state="normal"):
    last = last if last is not None else _shooting_star()
    candles = _base() + [last]
    return MarketSnapshot(
        symbol="BTCUSDT", mark_price=candles[-1].close, funding_rate=0.0,
        candles_15m=candles, candles_1h=[], long_short_ratio=crowd,
        top_long_short_ratio=top, taker_buy_sell_ratio=taker,
        vol_state=vol_state, regime="neutral",
    )


def _run(snap, **kw):
    with patch(_PATCH, return_value=_mock_analysis(**kw)):
        return CrowdFadeEngine().evaluate(snap)


# ── 활성화 ──────────────────────────────────────────────
def test_disabled_by_default():
    assert is_enabled() is False


# ── 발화 (양방향) ───────────────────────────────────────
def test_fires_short_on_crowd_overlong():
    _seed_baseline()
    sig = _run(_snapshot(crowd=1.93, top=1.14, taker=0.69, last=_shooting_star()))
    assert sig is not None
    assert sig.side == "short"  # 군중 과매수(z>0) → 숏 fade
    assert sig.engine_name == "CrowdFade"
    assert sig.trade_style == "scalp"
    assert sig.take_profit_2 <= sig.take_profit_1 < sig.entry_price < sig.stop_loss


def test_fires_long_on_crowd_overshort():
    _seed_baseline()
    sig = _run(_snapshot(crowd=1.0, top=1.70, taker=1.4, last=_hammer()))
    assert sig is not None
    assert sig.side == "long"   # 군중 과매도(z<0) → 롱 fade
    assert sig.stop_loss < sig.entry_price < sig.take_profit_1 <= sig.take_profit_2


# ── 게이트별 차단 ───────────────────────────────────────
def test_no_fire_when_baseline_insufficient():
    # baseline 미적재 → z=None → skip(검증 안 된 임계로 진입 금지).
    assert _run(_snapshot()) is None


def test_no_fire_when_z_below_threshold():
    _seed_baseline()
    # crowd≈top → div≈0 → |z|<2.
    assert _run(_snapshot(crowd=1.15, top=1.14, taker=0.69)) is None


def test_no_fire_when_top_lsr_none():
    _seed_baseline()
    assert _run(_snapshot(top=None)) is None


def test_no_fire_when_taker_wrong_side():
    _seed_baseline()
    # 숏 fade(군중 과매수)인데 taker 매수우세(>1) → 군중 안 잡힘 → skip.
    assert _run(_snapshot(crowd=1.93, top=1.14, taker=1.3, last=_shooting_star())) is None


def test_no_fire_when_taker_none():
    _seed_baseline()
    assert _run(_snapshot(taker=None)) is None


def test_no_fire_in_panic():
    _seed_baseline()
    assert _run(_snapshot(vol_state="panic")) is None


def test_no_fire_without_reversal_candle():
    _seed_baseline()
    assert _run(_snapshot(last=_plain())) is None


def test_no_fire_when_div_and_z_sign_disagree():
    # Codex S1 회귀: baseline median 높음(+0.6) → div=+0.4(crowd 과매수)지만 z<0(median 아래).
    # 옛 코드(z<0→long)는 taker>1 게이트 통과해 *잘못된 방향*(군중추종 롱) 발화. 신코드는 skip.
    _seed_baseline(center=0.6)
    # crowd=1.49, top=1.0 → div=ln(1.49)≈0.4(>0) ; z=(0.4-0.6)/MAD<0 → 불일치.
    sig = _run(_snapshot(crowd=1.49, top=1.0, taker=1.3, last=_hammer()))
    assert sig is None  # 방향 모호 → 진입 안 함


def test_zscore_read_does_not_pollute_baseline():
    """엔진의 zscore read 가 baseline 에 현재 div 를 기록하지 않음(lookahead 0)."""
    p = _seed_baseline()
    n_before = p.sample_count("BTCUSDT")
    _run(_snapshot())
    assert p.sample_count("BTCUSDT") == n_before  # 엔진은 read-only
