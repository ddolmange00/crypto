"""tests/test_regime_cell.py — 자가발전 Step 1.

engine/observe/analysis/regime_cell.py (학습 regime 셀 + 히스테리시스) +
trade_logger 의 regime 기록 단위 테스트.

원칙: 실제 데이터/네트워크 의존 X. 모든 입력 명시 주입.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import pytest

from engine.observe.regime.regime_cell import (
    classify_regime_cell,
    regime_tag_enabled,
    tag_regime,
)
from engine.learn.review.trade_logger import TradeLogger


# ─────────────────────────────────────────────────────────────────────────────
# 합성 캔들
# ─────────────────────────────────────────────────────────────────────────────
@dataclass
class _Candle:
    open: float
    high: float
    low: float
    close: float
    volume: float = 1.0


class _Snap:
    def __init__(self, candles_1h):
        self.candles_1h = candles_1h


def _uptrend(n: int = 80, start: float = 100.0, step: float = 1.0):
    out, p = [], start
    for _ in range(n):
        o, c = p, p + step
        out.append(_Candle(o, c + 0.2, o - 0.2, c))
        p = c
    return out


def _downtrend(n: int = 80, start: float = 200.0, step: float = 1.0):
    out, p = [], start
    for _ in range(n):
        o, c = p, p - step
        out.append(_Candle(o, o + 0.2, c - 0.2, c))
        p = c
    return out


def _choppy(n: int = 80, base: float = 100.0):
    out = []
    for i in range(n):
        c = base + (0.5 if i % 2 == 0 else -0.5)
        o = base
        out.append(_Candle(o, max(o, c) + 0.05, min(o, c) - 0.05, c))
    return out


# ─────────────────────────────────────────────────────────────────────────────
# classify_regime_cell
# ─────────────────────────────────────────────────────────────────────────────
def test_classify_uptrend_is_up_trend():
    cell, reason = classify_regime_cell(_Snap(_uptrend()))
    assert cell == "up_trend", (cell, reason)


def test_classify_downtrend_is_down_trend():
    cell, reason = classify_regime_cell(_Snap(_downtrend()))
    assert cell == "down_trend", (cell, reason)


def test_classify_choppy_is_chop():
    cell, reason = classify_regime_cell(_Snap(_choppy()))
    # 진동 → ADX 낮음 → vol=chop (trend 방향 무관)
    assert cell.endswith("_chop"), (cell, reason)


def test_classify_insufficient_candles_is_unknown():
    cell, _ = classify_regime_cell(_Snap(_uptrend(n=10)))
    assert cell == "unknown"


def test_classify_no_candles_is_unknown():
    cell, _ = classify_regime_cell(_Snap([]))
    assert cell == "unknown"


# ─────────────────────────────────────────────────────────────────────────────
# regime_tag_enabled
# ─────────────────────────────────────────────────────────────────────────────
def test_tag_enabled_default_on(monkeypatch):
    monkeypatch.delenv("CRYPTO_REGIME_TAG_ENABLED", raising=False)
    assert regime_tag_enabled() is True


def test_tag_enabled_off(monkeypatch):
    monkeypatch.setenv("CRYPTO_REGIME_TAG_ENABLED", "0")
    assert regime_tag_enabled() is False


# ─────────────────────────────────────────────────────────────────────────────
# tag_regime — 비활성 / 산출불가 / 히스테리시스
# ─────────────────────────────────────────────────────────────────────────────
def test_tag_regime_disabled_returns_none(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_REGIME_TAG_ENABLED", "0")
    assert tag_regime(_Snap(_uptrend()), "BTCUSDT", state_dir=tmp_path) is None


def test_tag_regime_unknown_returns_none(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_REGIME_TAG_ENABLED", "1")
    # 데이터 부족 → unknown → None (기록 생략)
    assert tag_regime(_Snap(_uptrend(n=5)), "BTCUSDT", state_dir=tmp_path) is None


def test_tag_regime_hysteresis_blocks_flip(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_REGIME_TAG_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_REGIME_HYSTERESIS_MIN", "15")
    up, down = _Snap(_uptrend()), _Snap(_downtrend())
    t0 = datetime(2026, 5, 30, 0, 0, tzinfo=timezone.utc)

    a = tag_regime(up, "BTCUSDT", now=t0, state_dir=tmp_path)
    assert a == "up_trend"

    # +5분: 반대 regime 제안 → min_duration(15분) 미경과 → 유지
    b = tag_regime(down, "BTCUSDT", now=t0 + timedelta(minutes=5), state_dir=tmp_path)
    assert b == "up_trend"

    # +20분: 경과 → 전환 허용
    c = tag_regime(down, "BTCUSDT", now=t0 + timedelta(minutes=20), state_dir=tmp_path)
    assert c == "down_trend"


def test_tag_regime_per_symbol_isolation(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_REGIME_TAG_ENABLED", "1")
    t0 = datetime(2026, 5, 30, 0, 0, tzinfo=timezone.utc)
    btc = tag_regime(_Snap(_uptrend()), "BTCUSDT", now=t0, state_dir=tmp_path)
    eth = tag_regime(_Snap(_downtrend()), "ETHUSDT", now=t0, state_dir=tmp_path)
    assert btc == "up_trend"
    assert eth == "down_trend"  # 심볼별 독립 상태 파일


# ─────────────────────────────────────────────────────────────────────────────
# trade_logger — regime 기록
# ─────────────────────────────────────────────────────────────────────────────
def test_log_trade_records_regime_on_opener(tmp_path):
    tl = TradeLogger(tmp_path / "tl.json")
    tl.log_trade(
        symbol="BTCUSDT", side="BUY", direction="LONG", qty=0.001,
        price=100000.0, signal="TrendPullback", regime="up_trend",
    )
    trades = tl._load()
    assert len(trades) == 1
    assert trades[0]["regime"] == "up_trend"


def test_log_trade_no_regime_field_when_empty(tmp_path):
    tl = TradeLogger(tmp_path / "tl.json")
    tl.log_trade(
        symbol="BTCUSDT", side="BUY", direction="LONG", qty=0.001,
        price=100000.0, signal="TrendPullback",
    )
    trades = tl._load()
    assert "regime" not in trades[0]  # 미지정 → 키 생략


def test_log_trade_regime_only_on_opener_not_closer(tmp_path):
    tl = TradeLogger(tmp_path / "tl.json")
    # opener
    tl.log_trade(symbol="BTCUSDT", side="BUY", direction="LONG", qty=0.001,
                 price=100000.0, signal="TrendPullback", regime="up_trend")
    # closer — regime 인자 줘도 close 행엔 기록 안 함
    tl.log_trade(symbol="BTCUSDT", side="SELL", direction="LONG", qty=0.001,
                 price=101000.0, signal="TrendPullback", regime="down_chop")
    trades = tl._load()
    opener = next(t for t in trades if t["side"] == "BUY")
    closer = next(t for t in trades if t["side"] == "SELL")
    assert opener["regime"] == "up_trend"
    assert "regime" not in closer
