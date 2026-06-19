"""IMP-052: alt_gate.py 단위 테스트."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import List
from unittest.mock import MagicMock

import pytest

from engine.observe.scanner.market_data import Candle, MarketSnapshot
from engine.decide.signal.alt_gate import (
    AltGateResult,
    _classify_tier,
    _compute_rvol,
    _compute_spread_pct,
    _compute_tfi,
    _derive_liquidation_signal,
    _get_btc_direction_from_snapshot,
    evaluate_alt_gate,
)
from engine.decide.signal.trend_pullback import TradeSignal

_NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
_BASE = 65_000.0


@pytest.fixture(autouse=True)
def _disable_phase_2d_hard_gate_for_legacy_alt_gate_tests(monkeypatch):
    monkeypatch.setenv("CRYPTO_PHASE_2D_SMALL_ALT_HARD_GATE_ENABLED", "0")


# ── 헬퍼 ─────────────────────────────────────────────────────────────────────

def _make_candles(base: float = _BASE, count: int = 40, minutes: int = 15) -> List[Candle]:
    candles = []
    for i in range(count):
        ts = _NOW - timedelta(minutes=minutes * (count - i))
        close = base * (1 + 0.0001 * (i % 5 - 2))
        candles.append(Candle(ts, close * 0.999, close * 1.001, close * 0.998, close, 500.0))
    return candles


def _make_snapshot(
    symbol: str = "BTCUSDT",
    funding_rate: float = 0.0001,
    oi_change_pct: float = 1.2,
    long_short_ratio: float = 1.05,
    liquidation_usdt: float = 0.0,
    with_orderbook: bool = True,
) -> MarketSnapshot:
    candles = _make_candles()
    ob = {
        "ask_prices": [_BASE * 1.0001, _BASE * 1.0002],
        "bid_prices": [_BASE * 0.9999, _BASE * 0.9998],
        "ask_volumes": [100, 90],
        "bid_volumes": [110, 95],
    } if with_orderbook else None
    return MarketSnapshot(
        symbol=symbol,
        mark_price=_BASE,
        funding_rate=funding_rate,
        candles_15m=candles,
        candles_1h=candles,
        open_interest_change_pct=oi_change_pct,
        long_short_ratio=long_short_ratio,
        liquidation_usdt=liquidation_usdt,
        orderbook=ob,
    )


def _make_signal(symbol: str = "BTCUSDT", side: str = "long", score: int = 65) -> TradeSignal:
    return TradeSignal(
        symbol=symbol,
        side=side,
        entry_price=_BASE,
        stop_loss=_BASE * 0.97,
        take_profit_1=_BASE * 1.03,
        take_profit_2=_BASE * 1.06,
        reason="test",
        analysis_score=score,
        analysis_verdict="test",
        engine_name="TrendPullbackSignalEngine",
        trade_style="scalp",
    )


# ── _classify_tier ────────────────────────────────────────────────────────────

class TestClassifyTier:
    def test_btc(self):
        assert _classify_tier("BTCUSDT") == "btc"

    def test_eth(self):
        assert _classify_tier("ETHUSDT") == "major_alt"

    def test_sol(self):
        assert _classify_tier("SOLUSDT") == "major_alt"

    def test_xrp(self):
        assert _classify_tier("XRPUSDT") == "major_alt"

    def test_bnb(self):
        assert _classify_tier("BNBUSDT") == "major_alt"

    def test_avax_is_small_alt(self):
        assert _classify_tier("AVAXUSDT") == "small_alt"

    def test_doge_is_small_alt(self):
        assert _classify_tier("DOGEUSDT") == "small_alt"

    def test_lowercase_normalized(self):
        assert _classify_tier("btcusdt") == "btc"


# ── 내부 헬퍼 ─────────────────────────────────────────────────────────────────

class TestHelpers:
    def test_compute_rvol_normal(self):
        snap = _make_snapshot()
        rvol = _compute_rvol(snap)
        assert rvol is not None
        assert rvol > 0

    def test_compute_rvol_no_candles(self):
        snap = _make_snapshot()
        snap = MarketSnapshot(
            symbol="X",
            mark_price=100.0,
            funding_rate=0.0,
            candles_15m=[],
            candles_1h=[],
        )
        assert _compute_rvol(snap) is None

    def test_compute_spread_pct(self):
        snap = _make_snapshot()
        spread = _compute_spread_pct(snap)
        assert spread is not None
        assert 0 < spread < 0.001  # 0.01% ~ 0.1%

    def test_compute_spread_pct_no_orderbook(self):
        snap = _make_snapshot(with_orderbook=False)
        assert _compute_spread_pct(snap) is None

    def test_compute_tfi_bid_dominant(self):
        """bid_volumes > ask_volumes → tfi > 0 (long 유리)."""
        snap = _make_snapshot()
        tfi = _compute_tfi(snap)
        assert tfi is not None
        assert tfi > 0  # bid=110+95, ask=100+90

    def test_derive_liquidation_neutral_when_zero(self):
        snap = _make_snapshot(liquidation_usdt=0.0)
        assert _derive_liquidation_signal(snap) == "neutral"

    def test_derive_liquidation_long_when_positive(self):
        """liquidation_usdt > 0 → long 청산 시그널."""
        snap = _make_snapshot(liquidation_usdt=1_000_000.0, long_short_ratio=0.7)
        assert _derive_liquidation_signal(snap) == "long"

    def test_derive_liquidation_short_when_negative(self):
        """liquidation_usdt < 0 → short 청산 시그널."""
        snap = _make_snapshot(liquidation_usdt=-500_000.0, long_short_ratio=1.5)
        assert _derive_liquidation_signal(snap) == "short"

    def test_derive_liquidation_neutral_when_invalid(self):
        snap = _make_snapshot(liquidation_usdt="bad")  # type: ignore[arg-type]
        assert _derive_liquidation_signal(snap) == "neutral"

    def test_btc_direction_from_snapshot_up(self):
        """최근 봉이 직전 봉보다 0.15% 이상 상승 → 'up'."""
        candles = _make_candles(base=_BASE)
        # 마지막 봉 close를 직전 봉 대비 +0.5% 강제
        prev_close = candles[-2].close
        new_close = prev_close * 1.005  # +0.5%
        last = candles[-1]
        from engine.observe.scanner.market_data import Candle as _C
        candles[-1] = _C(last.timestamp, last.open, last.high, last.low, new_close, last.volume)
        snap = MarketSnapshot(
            symbol="BTCUSDT",
            mark_price=new_close,
            funding_rate=0.0001,
            candles_15m=candles,
            candles_1h=candles,
        )
        assert _get_btc_direction_from_snapshot(snap) == "up"

    def test_btc_direction_none_snapshot(self):
        assert _get_btc_direction_from_snapshot(None) == "neutral"


# ── evaluate_alt_gate ─────────────────────────────────────────────────────────

class TestEvaluateAltGate:

    def test_btc_always_passes(self):
        sig = _make_signal("BTCUSDT", "long", 40)
        snap = _make_snapshot("BTCUSDT")
        result = evaluate_alt_gate(sig, snap, None)
        assert result.passed is True
        assert result.tier == "btc"
        assert result.block_reason == ""

    def test_major_alt_passes_when_btc_neutral(self):
        """BTC 방향 neutral → major_alt 게이트 미발동 → 통과."""
        sig = _make_signal("ETHUSDT", "long", 60)
        snap = _make_snapshot("ETHUSDT")
        # btc_snapshot None → BTC direction = neutral
        result = evaluate_alt_gate(sig, snap, None)
        assert result.passed is True
        assert result.tier == "major_alt"

    def test_major_alt_passes_when_btc_aligned(self):
        """BTC 상승 + long 시그널 → 정렬 → 통과."""
        sig = _make_signal("ETHUSDT", "long", 60)
        snap = _make_snapshot("ETHUSDT")

        # BTC 스냅샷: 최근 봉이 직전 봉보다 +0.5% 상승
        btc_candles = _make_candles(base=_BASE)
        prev_close = btc_candles[-2].close
        new_close = prev_close * 1.005
        from engine.observe.scanner.market_data import Candle as _C
        last = btc_candles[-1]
        btc_candles[-1] = _C(last.timestamp, last.open, last.high, last.low, new_close, last.volume)
        btc_snap = MarketSnapshot(
            symbol="BTCUSDT",
            mark_price=new_close,
            funding_rate=0.0001,
            candles_15m=btc_candles,
            candles_1h=btc_candles,
        )
        result = evaluate_alt_gate(sig, snap, btc_snap)
        assert result.passed is True
        assert result.tier == "major_alt"

    def test_major_alt_blocked_when_btc_misaligned_low_score(self):
        """BTC 하락 + long 시그널 + score < 70 → 차단."""
        sig = _make_signal("ETHUSDT", "long", 60)  # score=60 < 70
        snap = _make_snapshot("ETHUSDT")

        # BTC 스냅샷: 최근 봉 -0.5% 하락
        btc_candles = _make_candles(base=_BASE)
        prev_close = btc_candles[-2].close
        new_close = prev_close * 0.995  # -0.5%
        from engine.observe.scanner.market_data import Candle as _C
        last = btc_candles[-1]
        btc_candles[-1] = _C(last.timestamp, last.open, last.high, last.low, new_close, last.volume)
        btc_snap = MarketSnapshot(
            symbol="BTCUSDT",
            mark_price=new_close,
            funding_rate=0.0001,
            candles_15m=btc_candles,
            candles_1h=btc_candles,
        )
        result = evaluate_alt_gate(sig, snap, btc_snap)
        assert result.passed is False
        assert "major_alt_btc_misalign" in result.block_reason
        # IMP-282: block_kind 채워짐 (3단 분류 입력)
        assert result.block_kind == "btc_misalign"
        # IMP-282 핫픽스: margin(score/threshold) 채워짐 → deep-miss execute 제외
        assert result.block_value == 60.0 and result.block_threshold == 70.0

    def test_major_alt_passes_when_btc_misaligned_high_score(self):
        """BTC 하락 + long 시그널이지만 score >= 70 → 통과 (고확신 시그널)."""
        sig = _make_signal("ETHUSDT", "long", 75)  # score=75 >= 70
        snap = _make_snapshot("ETHUSDT")

        btc_candles = _make_candles(base=_BASE)
        prev_close = btc_candles[-2].close
        new_close = prev_close * 0.995
        from engine.observe.scanner.market_data import Candle as _C
        last = btc_candles[-1]
        btc_candles[-1] = _C(last.timestamp, last.open, last.high, last.low, new_close, last.volume)
        btc_snap = MarketSnapshot(
            symbol="BTCUSDT",
            mark_price=new_close,
            funding_rate=0.0001,
            candles_15m=btc_candles,
            candles_1h=btc_candles,
        )
        result = evaluate_alt_gate(sig, snap, btc_snap)
        assert result.passed is True

    def test_small_alt_grade_c_blocked(self, monkeypatch):
        """alt_score grade C → small_alt 차단.
        IMP-058 vol_gate 비활성화: 이 테스트는 grade_c 차단만 검증.
        """
        monkeypatch.setenv("CRYPTO_SMALL_ALT_VOL_GATE_ENABLED", "0")
        monkeypatch.setenv("CRYPTO_SMALL_ALT_SHORT_GUARD_ENABLED", "0")
        sig = _make_signal("AVAXUSDT", "long", 60)
        # 펀딩 극단 + same direction → block (grade C 확실)
        snap = _make_snapshot(
            symbol="AVAXUSDT",
            funding_rate=0.001,   # 극단값 (0.1% > 0.05%) + long 진입 → crowded trade → block
        )
        result = evaluate_alt_gate(sig, snap, None)
        # block_entry=True (funding_extreme_crowded) → passed=False
        assert result.passed is False
        assert result.tier == "small_alt"
        assert result.alt_score_result is not None

    def test_small_alt_block_entry_reason_captured(self):
        """alt_score.block_entry → block_reason에 small_alt_block 포함."""
        sig = _make_signal("DOGEUSDT", "long", 60)
        snap = _make_snapshot(
            symbol="DOGEUSDT",
            funding_rate=0.001,  # 극단 펀딩 + long → crowded trade block
        )
        result = evaluate_alt_gate(sig, snap, None)
        if not result.passed:
            assert "small_alt" in result.block_reason

    def test_xrp_classified_as_major_alt(self):
        """XRP는 major_alt 계층 — BTC gate 적용."""
        sig = _make_signal("XRPUSDT", "long", 65)
        snap = _make_snapshot("XRPUSDT")
        result = evaluate_alt_gate(sig, snap, None)
        assert result.tier == "major_alt"

    def test_result_has_alt_score_only_for_small_alt(self, monkeypatch):
        """alt_score_result는 small_alt에서만 채워짐.
        IMP-058 vol_gate 비활성화: 이 테스트는 alt_score 위임 구조만 검증.
        """
        monkeypatch.setenv("CRYPTO_SMALL_ALT_VOL_GATE_ENABLED", "0")
        monkeypatch.setenv("CRYPTO_SMALL_ALT_SHORT_GUARD_ENABLED", "0")
        # BTC
        btc_result = evaluate_alt_gate(
            _make_signal("BTCUSDT", "long"), _make_snapshot("BTCUSDT"), None
        )
        assert btc_result.alt_score_result is None

        # Major alt
        eth_result = evaluate_alt_gate(
            _make_signal("ETHUSDT", "long"), _make_snapshot("ETHUSDT"), None
        )
        assert eth_result.alt_score_result is None

        # Small alt
        avax_result = evaluate_alt_gate(
            _make_signal("AVAXUSDT", "long"), _make_snapshot("AVAXUSDT"), None
        )
        assert avax_result.alt_score_result is not None
