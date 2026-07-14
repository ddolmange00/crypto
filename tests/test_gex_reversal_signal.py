"""GEXReversal — Deribit 딜러 GEX 만기 반전 fade 엔진 테스트.

net GEX<0 + 만기근접 + high ATM OI + flow부호 + 만기창 변위 + 반전캔들 → 변위 fade. get_gex 모킹.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from trade.observe.scanner.deribit_skew_client import GammaExposureResult, _bs_gamma
from trade.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.gex_reversal_signal import GEXReversalEngine, is_enabled
from trade.strategy.engines.setup_primitives import gex_reversal_conditions

_N = datetime(2026, 1, 1, tzinfo=timezone.utc)
_AN = "trade.strategy.engines.gex_reversal_signal.analyze_snapshot"
_CLIENT = "trade.strategy.engines.gex_reversal_signal.get_default_client"


# ── 순수 함수: BS 감마 ────────────────────────────────────────────────────────
def test_bs_gamma_atm_is_peak():
    """ATM 감마 > OTM 감마(양측). call/put 무관 표준 프로파일."""
    atm = _bs_gamma(60000, 60000, 7 / 365, 0.55)
    otm_lo = _bs_gamma(60000, 52000, 7 / 365, 0.55)
    otm_hi = _bs_gamma(60000, 68000, 7 / 365, 0.55)
    assert atm > otm_lo > 0 and atm > otm_hi > 0


def test_bs_gamma_edge_cases_return_zero():
    assert _bs_gamma(0, 60000, 0.02, 0.5) == 0.0        # spot<=0
    assert _bs_gamma(60000, 0, 0.02, 0.5) == 0.0        # strike<=0
    assert _bs_gamma(60000, 60000, 0.02, 0.0) == 0.0    # sigma<=0
    # T→0 폭발 가드: 유한값 반환
    g = _bs_gamma(60000, 60000, 0.0, 0.5)
    assert math.isfinite(g) and g >= 0.0


def test_gex_reversal_conditions_clamp():
    c = gex_reversal_conditions(expiry_days=0.2, expiry_max=1.0, atm_oi=300.0,
                                total_oi=1000.0, disp_pct=1.5, disp_ref=3.0)
    assert 0.0 <= c["gex_expiry_proximity"] <= 1.0
    assert abs(c["gex_expiry_proximity"] - 0.8) < 1e-9   # 1 - 0.2/1.0
    assert abs(c["atm_oi_concentration"] - 0.3) < 1e-9   # 300/1000
    assert abs(c["displacement_extent"] - 0.5) < 1e-9    # 1.5/3.0
    # 경계 clamp
    c2 = gex_reversal_conditions(expiry_days=0.0, expiry_max=1.0, atm_oi=9999.0,
                                 total_oi=1000.0, disp_pct=99.0, disp_ref=3.0)
    assert c2["atm_oi_concentration"] == 1.0 and c2["displacement_extent"] == 1.0


# ── 엔진 발화 게이트 ──────────────────────────────────────────────────────────
def _mock_analysis(block_long=False, block_short=False):
    a = MagicMock()
    a.verdict = "NEUTRAL"; a.score = 50; a.reasons = ()
    a.volatility = MagicMock(sltp_multiplier=1.0)
    a.block_long = block_long; a.block_short = block_short
    return a


def _shooting_star(px):
    """상단 긴 윗꼬리 = 약세 반전(short)."""
    return Candle(_N + timedelta(minutes=15 * 41), px, px + 1.2, px - 0.05, px + 0.2, 1000.0)


def _ramp_up_candles(n=40, lo=91.0, hi=100.0):
    """lo→hi 상승 램프(만기창 변위 disp>0 유발)."""
    step = (hi - lo) / (n - 1)
    out = []
    for i in range(n):
        c = lo + step * i
        out.append(Candle(_N + timedelta(minutes=15 * i), c - 0.1, c + 0.2, c - 0.2, c, 1000.0))
    return out


def _snap(symbol="BTCUSDT", vol_state="normal", last_px=100.0):
    candles = _ramp_up_candles() + [_shooting_star(last_px)]
    return MarketSnapshot(
        symbol=symbol, mark_price=last_px, funding_rate=0.0,
        candles_15m=candles, candles_1h=[], vol_state=vol_state, regime="neutral",
    )


def _gex(net_gex=-1.5e6, sign="negative", expiry_days=0.3, atm_oi=500.0,
         total_oi=1500.0, sign_source="flow", spot=100.0):
    return GammaExposureResult(
        currency="BTC", net_gex=net_gex, gex_sign=sign, gamma_flip_strike=None,
        atm_oi=atm_oi, total_oi=total_oi, expiry_days=expiry_days, spot_price=spot,
        sign_source=sign_source, n_flow_trades=1000, timestamp="t",
    )


def _run(gex_result, snap=None, analysis=None):
    snap = snap if snap is not None else _snap()
    analysis = analysis if analysis is not None else _mock_analysis()
    client = MagicMock()
    client.get_gex.return_value = gex_result
    with patch(_CLIENT, return_value=client), patch(_AN, return_value=analysis):
        return GEXReversalEngine().evaluate(snap)


def test_fires_short_on_run_up_negative_gex():
    """상승 변위 + net GEX<0 + 만기근접 + high ATM OI + flow부호 + 약세 반전캔들 → SHORT fade."""
    sig = _run(_gex())
    assert sig is not None
    assert sig.side == "short"
    assert sig.engine_name == "GEXReversal"
    assert sig.trade_style == "scalp"
    assert sig.stop_loss > sig.entry_price          # short: SL 위
    assert sig.take_profit_1 < sig.entry_price
    assert set(sig.setup_conditions) == {
        "gex_expiry_proximity", "atm_oi_concentration", "displacement_extent"}


def test_skip_positive_gex():
    assert _run(_gex(net_gex=1e6, sign="positive")) is None


def test_skip_far_expiry():
    assert _run(_gex(expiry_days=5.0)) is None        # > EXPIRY_MAX_DAYS(1.0)


def test_skip_low_atm_oi():
    assert _run(_gex(atm_oi=10.0)) is None            # < MIN_ATM_OI(50)


def test_skip_prior_sign_source():
    """flow 근거 부족(sign_source='prior') = 하드코딩 회귀 → skip(크립토 부호리스크 회피)."""
    assert _run(_gex(sign_source="prior")) is None


def test_skip_panic_vol():
    assert _run(_gex(), snap=_snap(vol_state="panic")) is None


def test_skip_non_btc_eth():
    assert _run(_gex(), snap=_snap(symbol="SOLUSDT")) is None


def test_skip_small_displacement():
    """변위 없으면(flat candles) fade 대상 없음 → skip."""
    flat = [Candle(_N + timedelta(minutes=15 * i), 100.0, 100.2, 99.8, 100.0, 1000.0)
            for i in range(41)]
    snap = MarketSnapshot(symbol="BTCUSDT", mark_price=100.0, funding_rate=0.0,
                          candles_15m=flat, candles_1h=[], vol_state="normal", regime="neutral")
    assert _run(_gex(), snap=snap) is None


def test_skip_when_gex_none():
    assert _run(None) is None


def test_engine_registered_across_roster_thesis_sl_basis():
    from trade.strategy.registry import live_engine_logical_names
    from trade.entry.thesis_type import resolve_thesis_type, ThesisType
    from trade.levels.basis import resolve_sl_basis
    from trade.strategy.strategies import resolve_signal_owner
    assert "GEXReversal" in live_engine_logical_names()
    assert resolve_thesis_type("GEXReversal") == ThesisType.RANGE_REVERSAL
    assert resolve_sl_basis("GEXReversal") == "combined:swing+atr"
    # 전용 scout 전략 R_gex_reversal_scalp 소유(E-fire)
    assert resolve_signal_owner("GEXReversal") == ("R_gex_reversal_scalp", "E")


def test_is_enabled_default_on():
    assert is_enabled() is True
