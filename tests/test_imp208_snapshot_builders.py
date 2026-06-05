"""IMP-208 2단계 — snapshot_builders 단위테스트."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

from engine.ai_native.schemas import MicroSnapshot, TFState
from engine.ai_native.snapshot_builders import (
    _compute_adx,
    _trend_to_align,
    atr_history_from_15m,
    build_micro_snapshot,
    build_multi_tf_state,
    volume_history_from_15m,
)


# ── 헬퍼 ────────────────────────────────────────────────────────────────────


@dataclass
class _Candle:
    open: float
    high: float
    low: float
    close: float
    volume: float


def _ascending(n: int = 60, start: float = 100.0) -> list[_Candle]:
    """단조 증가 — bullish."""
    out = []
    for i in range(n):
        p = start + i * 0.5
        out.append(_Candle(open=p - 0.1, high=p + 0.3, low=p - 0.4, close=p, volume=100 + i))
    return out


def _descending(n: int = 60, start: float = 100.0) -> list[_Candle]:
    out = []
    for i in range(n):
        p = start - i * 0.5
        out.append(_Candle(open=p + 0.1, high=p + 0.3, low=p - 0.4, close=p, volume=100 + i))
    return out


class _Snap:
    def __init__(self, **kwargs):
        for k, v in kwargs.items():
            setattr(self, k, v)


# ── _trend_to_align ────────────────────────────────────────────────────────


def test_trend_to_align_bull():
    assert _trend_to_align("bullish") == "bull"
    assert _trend_to_align("BULL") == "bull"


def test_trend_to_align_bear():
    assert _trend_to_align("bearish") == "bear"


def test_trend_to_align_other_to_mixed():
    assert _trend_to_align("neutral") == "mixed"
    assert _trend_to_align("") == "mixed"
    assert _trend_to_align(None) == "mixed"  # type: ignore[arg-type]


# ── _compute_adx ───────────────────────────────────────────────────────────


def test_adx_insufficient_data():
    assert _compute_adx(_ascending(10)) is None


def test_adx_strong_uptrend():
    adx = _compute_adx(_ascending(60), period=14)
    assert adx is not None
    assert adx > 30  # 강한 추세


def test_adx_handles_missing_data():
    bad = [{"open": 1}]
    assert _compute_adx(bad) is None


# ── build_multi_tf_state ───────────────────────────────────────────────────


def test_build_multi_tf_state_empty_snapshot():
    snap = _Snap()
    out = build_multi_tf_state(snap)
    assert out == {}


def test_build_multi_tf_state_none():
    assert build_multi_tf_state(None) == {}


def test_build_multi_tf_state_with_15m_bullish():
    snap = _Snap(candles_15m=_ascending(60))
    out = build_multi_tf_state(snap)
    assert "15m" in out
    state = out["15m"]
    assert isinstance(state, TFState)
    assert state.ema_align == "bull"
    assert 0 <= state.rsi <= 100


def test_build_multi_tf_state_bearish_5m():
    snap = _Snap(candles_5m=_descending(60))
    out = build_multi_tf_state(snap)
    assert "5m" in out
    assert out["5m"].ema_align in ("bear", "mixed")


def test_build_multi_tf_state_multiple_tfs():
    snap = _Snap(
        candles_5m=_ascending(60),
        candles_15m=_ascending(60),
        candles_1h=_ascending(60),
    )
    out = build_multi_tf_state(snap)
    assert {"5m", "15m", "1h"}.issubset(out.keys())


def test_build_multi_tf_state_skips_short_history():
    snap = _Snap(candles_5m=_ascending(3))  # too short
    out = build_multi_tf_state(snap)
    # _build_tf_state는 5미만이면 mixed/50/0/0 반환
    # 3개여서 valid=False → ema_align mixed, rsi 50
    if "5m" in out:
        assert out["5m"].rsi == 50.0


# ── build_micro_snapshot ───────────────────────────────────────────────────


def test_build_micro_default_zero():
    snap = _Snap()
    out = build_micro_snapshot(snap)
    assert isinstance(out, MicroSnapshot)
    assert out.obi == 0.0
    assert out.funding == 0.0
    assert out.recent_liq_long_usd == 0.0


def test_build_micro_handles_none():
    out = build_micro_snapshot(None)
    assert out.obi == 0.0


def test_build_micro_parses_all_keys():
    snap = _Snap(microstructure={
        "orderbook": {"obi": 0.45},
        "funding": {"rate": 0.0002},
        "oi": {"change_5m_pct": 1.3},
        "liquidation": {"long_usd": 100000.0, "short_usd": 500000.0},
    })
    out = build_micro_snapshot(snap)
    assert out.obi == 0.45
    assert out.funding == 0.0002
    assert out.oi_change_5m_pct == 1.3
    assert out.recent_liq_long_usd == 100000.0
    assert out.recent_liq_short_usd == 500000.0


def test_build_micro_fallback_funding_attr():
    """microstructure 에 funding 없으면 snapshot.funding_rate 사용."""
    snap = _Snap(microstructure={}, funding_rate=0.0001)
    out = build_micro_snapshot(snap)
    assert out.funding == 0.0001


def test_build_micro_skips_invalid_types():
    snap = _Snap(microstructure="not a dict")
    out = build_micro_snapshot(snap)
    assert out.obi == 0.0


def test_build_micro_handles_nan():
    snap = _Snap(microstructure={
        "orderbook": {"obi": float("nan")},
        "funding": {"rate": float("inf")},
    })
    out = build_micro_snapshot(snap)
    assert out.obi == 0.0
    assert out.funding == 0.0


# ── atr_history_from_15m ───────────────────────────────────────────────────


def test_atr_history_empty_snapshot():
    snap = _Snap()
    hist, last = atr_history_from_15m(snap)
    assert hist == []
    assert last is None


def test_atr_history_too_few_candles():
    snap = _Snap(candles_15m=_ascending(5))
    hist, last = atr_history_from_15m(snap, period=14)
    assert hist == []
    assert last is None


def test_atr_history_produces_values():
    snap = _Snap(candles_15m=_ascending(40))
    hist, last = atr_history_from_15m(snap, period=14, window=20)
    assert isinstance(last, float)
    assert last > 0
    assert len(hist) > 0


# ── volume_history_from_15m ───────────────────────────────────────────────


def test_volume_history_empty():
    hist, last = volume_history_from_15m(_Snap())
    assert hist == []
    assert last is None


def test_volume_history_produces_values():
    snap = _Snap(candles_15m=_ascending(30))
    hist, last = volume_history_from_15m(snap, window=20)
    assert last is not None
    assert len(hist) >= 1
