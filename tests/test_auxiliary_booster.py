"""IMP-B2: auxiliary_booster.py 단위 테스트."""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import List, Optional
from unittest.mock import MagicMock

import pytest

from engine.observe.scanner.market_data import Candle, MarketSnapshot
from engine.decide.signal.auxiliary_booster import compute_auxiliary_boost
from trade.strategy.engines.trend_pullback import TradeSignal

_NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
_BASE = 65_000.0


# ── 헬퍼 ─────────────────────────────────────────────────────────────────────

def _make_flat_candles(base: float = _BASE, count: int = 60, minutes: int = 15) -> List[Candle]:
    candles = []
    for i in range(count):
        ts = _NOW - timedelta(minutes=minutes * (count - i))
        close = base * (1.0 + 0.0001 * (i % 5 - 2))
        candles.append(Candle(ts, close * 0.999, close * 1.001, close * 0.998, close, 500.0))
    return candles


def _make_snapshot(symbol: str = "BTCUSDT") -> MarketSnapshot:
    candles = _make_flat_candles()
    return MarketSnapshot(
        symbol=symbol,
        mark_price=_BASE,
        funding_rate=0.0001,
        candles_15m=candles,
        candles_1h=candles,
    )


def _make_main_signal(side: str = "long", score: int = 65) -> TradeSignal:
    return TradeSignal(
        symbol="BTCUSDT",
        side=side,
        entry_price=_BASE,
        stop_loss=_BASE * 0.97,
        take_profit_1=_BASE * 1.03,
        take_profit_2=_BASE * 1.06,
        reason="test signal",
        analysis_score=score,
        analysis_verdict="test",
        engine_name="TrendPullbackSignalEngine",
        trade_style="scalp",
    )


def _make_booster_engine(side: Optional[str]) -> MagicMock:
    """보조 엔진 mock — side 매칭 시 TradeSignal 반환, None이면 발화 안 함."""
    engine = MagicMock()
    if side is not None:
        engine.evaluate.return_value = _make_main_signal(side=side, score=70)
    else:
        engine.evaluate.return_value = None
    return engine


# ── 테스트 ────────────────────────────────────────────────────────────────────

class TestComputeAuxiliaryBoost:

    def test_no_boosters_returns_zero(self):
        """보조 엔진 없으면 boost 0."""
        sig = _make_main_signal("long", 65)
        snap = _make_snapshot()
        assert compute_auxiliary_boost(sig, snap, []) == 0

    def test_single_agree_returns_per_engine(self, monkeypatch):
        """보조 1개 동일 방향 → per_engine 만큼 반환."""
        monkeypatch.setenv("CRYPTO_AUX_BOOSTER_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_AUX_BOOSTER_PER_ENGINE", "8")
        monkeypatch.setenv("CRYPTO_AUX_BOOSTER_MAX_BONUS", "24")

        sig = _make_main_signal("long", 65)
        snap = _make_snapshot()
        boosters = [_make_booster_engine("long")]  # 1개 일치

        bonus = compute_auxiliary_boost(sig, snap, boosters)
        assert bonus == 8

    def test_two_agree_returns_double(self, monkeypatch):
        """보조 2개 동일 방향 → 8 × 2 = 16."""
        monkeypatch.setenv("CRYPTO_AUX_BOOSTER_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_AUX_BOOSTER_PER_ENGINE", "8")
        monkeypatch.setenv("CRYPTO_AUX_BOOSTER_MAX_BONUS", "24")

        sig = _make_main_signal("long", 65)
        snap = _make_snapshot()
        boosters = [_make_booster_engine("long"), _make_booster_engine("long")]

        bonus = compute_auxiliary_boost(sig, snap, boosters)
        assert bonus == 16

    def test_opposite_side_not_counted(self, monkeypatch):
        """반대 방향(short) 보조는 가산 X."""
        monkeypatch.setenv("CRYPTO_AUX_BOOSTER_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_AUX_BOOSTER_PER_ENGINE", "8")
        monkeypatch.setenv("CRYPTO_AUX_BOOSTER_MAX_BONUS", "24")

        sig = _make_main_signal("long", 65)
        snap = _make_snapshot()
        boosters = [
            _make_booster_engine("short"),  # 반대방향 → 무시
            _make_booster_engine("long"),   # 동일방향 → +8
        ]

        bonus = compute_auxiliary_boost(sig, snap, boosters)
        assert bonus == 8  # short 무시, long만 카운트

    def test_no_fire_booster_returns_zero(self, monkeypatch):
        """보조 엔진이 None 반환(미발화) → 0."""
        monkeypatch.setenv("CRYPTO_AUX_BOOSTER_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_AUX_BOOSTER_PER_ENGINE", "8")
        monkeypatch.setenv("CRYPTO_AUX_BOOSTER_MAX_BONUS", "24")

        sig = _make_main_signal("long", 65)
        snap = _make_snapshot()
        boosters = [_make_booster_engine(None), _make_booster_engine(None)]

        assert compute_auxiliary_boost(sig, snap, boosters) == 0

    def test_max_bonus_cap_applied(self, monkeypatch):
        """max_bonus=16 이면 3개 일치해도 16 초과 안 함."""
        monkeypatch.setenv("CRYPTO_AUX_BOOSTER_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_AUX_BOOSTER_PER_ENGINE", "8")
        monkeypatch.setenv("CRYPTO_AUX_BOOSTER_MAX_BONUS", "16")  # cap 16

        sig = _make_main_signal("long", 65)
        snap = _make_snapshot()
        boosters = [
            _make_booster_engine("long"),
            _make_booster_engine("long"),
            _make_booster_engine("long"),  # 3개 × 8 = 24 → cap 16
        ]

        bonus = compute_auxiliary_boost(sig, snap, boosters)
        assert bonus == 16

    def test_disabled_via_env_returns_zero(self, monkeypatch):
        """CRYPTO_AUX_BOOSTER_ENABLED=0 → 항상 0."""
        monkeypatch.setenv("CRYPTO_AUX_BOOSTER_ENABLED", "0")

        sig = _make_main_signal("long", 65)
        snap = _make_snapshot()
        boosters = [_make_booster_engine("long"), _make_booster_engine("long")]

        assert compute_auxiliary_boost(sig, snap, boosters) == 0

    def test_booster_exception_silently_skipped(self, monkeypatch):
        """보조 엔진 raise → silently skip, 다른 정상 엔진은 카운트."""
        monkeypatch.setenv("CRYPTO_AUX_BOOSTER_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_AUX_BOOSTER_PER_ENGINE", "8")
        monkeypatch.setenv("CRYPTO_AUX_BOOSTER_MAX_BONUS", "24")

        sig = _make_main_signal("long", 65)
        snap = _make_snapshot()

        crash_engine = MagicMock()
        crash_engine.evaluate.side_effect = RuntimeError("crash!")
        good_engine = _make_booster_engine("long")

        boosters = [crash_engine, good_engine]
        bonus = compute_auxiliary_boost(sig, snap, boosters)
        assert bonus == 8  # crash_engine 무시, good_engine 카운트

    def test_short_signal_booster_works(self, monkeypatch):
        """SHORT 메인 시그널 + 보조 SHORT → 정상 가산."""
        monkeypatch.setenv("CRYPTO_AUX_BOOSTER_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_AUX_BOOSTER_PER_ENGINE", "8")
        monkeypatch.setenv("CRYPTO_AUX_BOOSTER_MAX_BONUS", "24")

        sig = _make_main_signal("short", 65)
        snap = _make_snapshot()
        boosters = [_make_booster_engine("short")]

        bonus = compute_auxiliary_boost(sig, snap, boosters)
        assert bonus == 8


class TestBoosterPresetIntegration:
    """BOOSTER_SET 프리셋이 engine_presets에 정상 등록됐는지 확인."""

    def test_booster_set_exists_in_presets(self):
        from engine.infra.backtest.engine_presets import PRESETS
        assert "BOOSTER_SET" in PRESETS
        assert len(PRESETS["BOOSTER_SET"]) >= 2

    def test_booster_set_engines_in_simulator(self):
        from engine.infra.backtest.engine_presets import PRESETS
        from engine.infra.backtest.simulator import BacktestSimulator
        sim = BacktestSimulator()
        actual_ids = {type(e).__name__ for e in sim._engines}
        for eid in PRESETS["BOOSTER_SET"]:
            assert eid in actual_ids, f"BOOSTER_SET에 '{eid}' 있으나 simulator 엔진 목록 없음"
