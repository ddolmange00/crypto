"""IMP-208 2단계 — snapshot_builders 단위테스트."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

from engine.learn.ai_native.schemas import MicroSnapshot, TFState
from engine.learn.ai_native.snapshot_builders import (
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
    # 키 정합 수정 (brain-design sweep): producer fetch_all 실스키마(obi.value / open_interest.
    # delta_5m_pct / liquidations.cascade_direction+strength). 과거 이 테스트가 consumer 와 동일한
    # 오키(orderbook/oi/liquidation)를 mock 해 버그를 못 잡았던 것 — 실 producer 키로 교정.
    snap = _Snap(microstructure={
        "obi": {"value": 0.45},
        "funding": {"rate": 0.0002},
        "open_interest": {"delta_5m_pct": 1.3},
        "liquidations": {"cascade_direction": "short_liquidation", "strength": 0.6},
    }, liquidation_usdt=-500000.0)  # 음수=short청산(market_data.py 부호정책)
    out = build_micro_snapshot(snap)
    assert out.obi == 0.45
    assert out.funding == 0.0002
    assert out.oi_change_5m_pct == 1.3
    assert out.recent_liq_short_usd == 500000.0   # liquidation_usdt 음수 → short USD
    assert out.recent_liq_long_usd == 0.0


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


# ── producer↔consumer 키 계약 (brain-design sweep S1 회귀차단) ─────────────────

def test_micro_snapshot_consumer_keys_match_producer_schema():
    """build_micro_snapshot 가 producer fetch_all 의 top-level 키(obi.value /
    open_interest.delta_5m_pct / liquidations.cascade_direction+strength)를 정확히 읽어야 한다.
    과거 'orderbook'/'oi'/'liquidation'(단수)·'obi'/'change_5m_pct'/'long_usd' 키 드리프트로
    LLM 이 OBI/OI변화/청산을 영구 0.0 받던 버그 재발 방지(결정론적)."""
    from types import SimpleNamespace
    micro = {  # microstructure_signal.py fetch_all 실스키마
        "funding": {"rate": 0.0005},
        "open_interest": {"delta_5m_pct": 2.5},
        "obi": {"value": 0.4},
        "liquidations": {"cascade_direction": "long_liquidation", "strength": 0.7},
    }
    ms = build_micro_snapshot(SimpleNamespace(
        microstructure=micro, funding_rate=0.0005, liquidation_usdt=120000.0))
    assert ms.obi == 0.4                     # 'obi'.value (과거 'orderbook'.obi 미스)
    assert ms.oi_change_5m_pct == 2.5        # 'open_interest'.delta_5m_pct (과거 'oi'.change_5m_pct)
    assert ms.recent_liq_long_usd == 120000.0  # liquidation_usdt 양수 → long USD
    assert ms.recent_liq_short_usd == 0.0
    assert ms.funding == 0.0005


def test_fetch_all_emits_keys_consumer_reads():
    """producer fetch_all 이 consumer 가 읽는 top-level 키를 실제로 emit 하는지(producer 드리프트 차단)."""
    from trade.observe.microstructure_signal import MicrostructureSignal

    class _Stub:  # 전부 None → neutral 이지만 top-level 키 구조는 동일
        def get_funding_rate(self, s): return None
        def get_open_interest(self, s): return None
        def get_open_interest_change_pct(self, s, period="1h"): return None
        def get_long_short_ratio(self, s): return None
        def get_candles(self, s, interval, limit=12): return []
        def get_orderbook(self, s, limit=10): return None
        def get_recent_trades(self, s, limit=100): return []

    micro = MicrostructureSignal(client=_Stub()).fetch_all("BTCUSDT")
    assert {"obi", "open_interest", "liquidations", "funding"} <= set(micro)


# ── R4-7 (2026-06-13): LLM 컨텍스트 ADX = 게이트 정본 indicators.adx 일원화 ──────────
def _r47_candles(n=40):
    """ADX 산출용 캔들(2*14+1=29 이상)."""
    import random
    random.seed(7)
    out = []
    base = 100.0
    for i in range(n):
        base += (0.6 if i % 4 else -0.5)
        out.append(_Candle(open=base - 0.1, high=base + 1.0, low=base - 1.0, close=base, volume=100 + i))
    return out


def test_r47_canonical_adx_matches_gate_indicators():
    """_canonical_adx == indicators.adx(.adx) (게이트와 동일 값) — R4-7 일원화 핵심."""
    from engine.learn.ai_native.snapshot_builders import _canonical_adx
    from trade.observe.analysis.indicators import adx as _gate_adx
    cs = _r47_candles(40)
    highs = [c.high for c in cs]; lows = [c.low for c in cs]; closes = [c.close for c in cs]
    gate = _gate_adx(highs, lows, closes, period=14)
    assert gate is not None
    assert _canonical_adx(cs, 14) == float(gate.adx)   # LLM 이 게이트와 정확히 같은 ADX


def test_r47_canonical_adx_insufficient_candles_none():
    from engine.learn.ai_native.snapshot_builders import _canonical_adx
    assert _canonical_adx(_r47_candles(28), 14) is None   # 2*14+1=29 미만 → None(0.0 폴백)


def test_r47_flag_default_on(monkeypatch):
    from engine.learn.ai_native.snapshot_builders import _canonical_adx_enabled
    monkeypatch.delenv("CRYPTO_AINC_CANONICAL_ADX", raising=False)
    assert _canonical_adx_enabled() is True
    monkeypatch.setenv("CRYPTO_AINC_CANONICAL_ADX", "0")
    assert _canonical_adx_enabled() is False


def test_r47_tf_state_uses_canonical_when_on(monkeypatch):
    """flag ON → TFState.adx == 정본; OFF → 기존 crude(_compute_adx)."""
    from engine.learn.ai_native.snapshot_builders import _build_tf_state, _canonical_adx, _compute_adx
    cs = _r47_candles(40)
    monkeypatch.setenv("CRYPTO_AINC_CANONICAL_ADX", "1")
    assert _build_tf_state(cs, "1h").adx == float(_canonical_adx(cs, 14))
    monkeypatch.setenv("CRYPTO_AINC_CANONICAL_ADX", "0")
    assert _build_tf_state(cs, "1h").adx == float(_compute_adx(cs, 14))
