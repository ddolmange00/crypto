"""Tests for BTC fast SL policy (fast profit-lock).

R9/dormant-정리(2026-06-23): regime_changed 트리거 제거(producer 부재 dormant) → fast_profit_r 단일 트리거.
default ON 으로 녹임. tighten-only no-retreat 불변.
"""
from __future__ import annotations

from dataclasses import dataclass

import pytest

from engine.execute.execution.base import PositionSide
from engine.execute.execution.btc_fast_sl import apply_btc_fast_sl, is_enabled


@dataclass
class _Pos:
    symbol: str = "BTCUSDT"
    side: PositionSide = PositionSide.LONG
    entry_price: float = 65000.0
    stop_loss: float = 64000.0
    initial_stop_loss: float = 64000.0
    tp1_hit: bool = False


def test_enabled_default_on(monkeypatch):
    """R9: default ON(producer 불요 fast_profit_r 녹임)."""
    monkeypatch.delenv("CRYPTO_BTC_FAST_SL_ENABLED", raising=False)
    assert is_enabled() is True


def test_off_flag_rolls_back(monkeypatch):
    monkeypatch.setenv("CRYPTO_BTC_FAST_SL_ENABLED", "0")
    pos = _Pos()
    out = apply_btc_fast_sl(pos, mark=65400.0, atr=200.0)  # moved≥threshold 여도 OFF면 무적용
    assert out.applied is False
    assert out.reason == "disabled"
    assert pos.stop_loss == 64000.0


def test_profit_r_trigger_tightens_long(monkeypatch):
    monkeypatch.setenv("CRYPTO_BTC_FAST_SL_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BTC_FAST_SL_TRIGGER_R", "0.3")
    pos = _Pos()
    # moved=400 ≥ threshold(risk 1000×0.3=300) → tighten. candidate=65400-200×0.8=65240
    out = apply_btc_fast_sl(pos, mark=65400.0, atr=200.0)
    assert out.applied is True
    assert out.reason == "fast_profit_r"
    assert pos.stop_loss == pytest.approx(65240.0)


def test_trigger_not_met_no_tighten(monkeypatch):
    """moved < threshold → 무적용(이익구간 전 조임 방지)."""
    monkeypatch.setenv("CRYPTO_BTC_FAST_SL_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BTC_FAST_SL_TRIGGER_R", "0.3")
    pos = _Pos()
    out = apply_btc_fast_sl(pos, mark=65100.0, atr=200.0)  # moved=100 < 300
    assert out.applied is False
    assert out.reason == "trigger_not_met"
    assert pos.stop_loss == 64000.0


def test_short_stop_only_moves_down(monkeypatch):
    monkeypatch.setenv("CRYPTO_BTC_FAST_SL_ENABLED", "1")
    pos = _Pos(side=PositionSide.SHORT, stop_loss=66000.0, initial_stop_loss=66000.0)
    # short favorable=entry-mark=400 ≥ threshold(1000×0.3=300). candidate=64600+200×0.8=64760
    out = apply_btc_fast_sl(pos, mark=64600.0, atr=250.0)
    assert out.applied is True
    assert pos.stop_loss == pytest.approx(64800.0)


def test_non_btc_ignored(monkeypatch):
    monkeypatch.setenv("CRYPTO_BTC_FAST_SL_ENABLED", "1")
    pos = _Pos(symbol="ETHUSDT")
    out = apply_btc_fast_sl(pos, mark=3500.0, atr=25.0)
    assert out.applied is False
    assert out.reason == "not_btc"


def test_never_widens_existing_stop(monkeypatch):
    """no-retreat: candidate 가 현 SL 보다 완화면 무적용(이익 충족해도 widen 금지)."""
    monkeypatch.setenv("CRYPTO_BTC_FAST_SL_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BTC_FAST_SL_TRIGGER_R", "0.3")
    # 이미 SL 64900(tight). moved=400≥300 충족하나 candidate=65400-200×0.8=65240 > 64900 = 더 tight면 적용.
    # widen 케이스 검증: SL 이미 65300(매우 tight) → candidate 65240 < 65300 = 완화 → no_tighten.
    pos = _Pos(stop_loss=65300.0, initial_stop_loss=64000.0)
    out = apply_btc_fast_sl(pos, mark=65400.0, atr=200.0)
    assert out.applied is False
    assert out.reason == "no_tighten"
    assert pos.stop_loss == 65300.0
