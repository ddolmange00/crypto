"""AB-0026 / IMP-377 D1 — vol-state 분류 + threshold_resolver factor 테스트."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from engine.observe.scanner.market_data import Candle
from engine.observe.analysis.vol_state import (
    CALM, ELEVATED, NORMAL, PANIC, UNKNOWN,
    compute_vol_state, _percentile_rank,
)
from engine.decide.signal.threshold_resolver import resolve

_N = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _candles(closes, ranges):
    out = []
    for i, c in enumerate(closes):
        r = c * ranges[i]
        out.append(Candle(_N + timedelta(hours=i), c, c + r / 2, c - r / 2, c, 1000.0))
    return out


# ── percentile ───────────────────────────────────────────────────────────────

class TestPercentile:
    def test_empty_returns_50(self):
        assert _percentile_rank([], 1.0) == 50.0

    def test_max_value_high(self):
        assert _percentile_rank([1, 2, 3, 4], 5.0) == 100.0

    def test_min_value_low(self):
        assert _percentile_rank([1, 2, 3, 4], 0.5) == 0.0


# ── vol_state 분류 ─────────────────────────────────────────────────────────────

class TestComputeVolState:
    def test_panic_on_vol_spike(self):
        closes = [100.0] * 130
        ranges = [0.005] * 125 + [0.05, 0.06, 0.07, 0.08, 0.09]
        vs = compute_vol_state(_candles(closes, ranges))
        assert vs.state == PANIC
        assert vs.percentile > 85
        assert vs.is_high

    def test_calm_on_vol_collapse(self):
        closes = [100.0] * 130
        ranges = [0.05] * 125 + [0.004] * 5
        vs = compute_vol_state(_candles(closes, ranges))
        assert vs.state == CALM
        assert vs.is_calm
        assert vs.percentile <= 25

    def test_uniform_is_normal(self):
        vs = compute_vol_state(_candles([100.0] * 130, [0.02] * 130))
        assert vs.state == NORMAL

    def test_insufficient_data_unknown(self):
        vs = compute_vol_state(_candles([100.0] * 5, [0.01] * 5))
        assert vs.state == UNKNOWN

    def test_empty_unknown(self):
        assert compute_vol_state([]).state == UNKNOWN

    def test_deterministic(self):
        c = _candles([100.0] * 130, [0.005] * 125 + [0.05] * 5)
        assert compute_vol_state(c) == compute_vol_state(c)


# ── threshold_resolver factor (D1) ─────────────────────────────────────────────

class TestVolStateFactor:
    def test_flag_off_no_change(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "0")
        base = resolve("BTCUSDT", "scalp", "neutral")
        panic = resolve("BTCUSDT", "scalp", "neutral", vol_state="panic")
        assert base["atr_sl_mult"] == panic["atr_sl_mult"]

    def test_panic_widens_sl(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
        base = resolve("BTCUSDT", "scalp", "neutral")
        panic = resolve("BTCUSDT", "scalp", "neutral", vol_state="panic")
        assert panic["atr_sl_mult"] > base["atr_sl_mult"]   # 노이즈 손절 회피
        assert panic["grade_min"] > base["grade_min"]        # 진입 엄격

    def test_calm_tightens_sl(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
        base = resolve("BTCUSDT", "scalp", "neutral")
        calm = resolve("BTCUSDT", "scalp", "neutral", vol_state="calm")
        assert calm["atr_sl_mult"] < base["atr_sl_mult"]

    def test_unknown_no_change(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
        base = resolve("BTCUSDT", "scalp", "neutral")
        unk = resolve("BTCUSDT", "scalp", "neutral", vol_state="unknown")
        assert base["atr_sl_mult"] == unk["atr_sl_mult"]

    def test_none_no_change(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
        base = resolve("BTCUSDT", "scalp", "neutral")
        no = resolve("BTCUSDT", "scalp", "neutral", vol_state=None)
        assert base["atr_sl_mult"] == no["atr_sl_mult"]

    def test_clamp_bounds(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
        # panic factor 적용돼도 atr_sl_mult clamp(0.5,3.0) 안
        panic = resolve("SOLUSDT", "swing", "off", vol_state="panic")
        assert 0.5 <= panic["atr_sl_mult"] <= 3.0
        assert 0 <= panic["grade_min"] <= 100


class TestExecutorGradeWiring:
    """Codex S2-1: grade_min_add 가 executor entry cutoff(resolve_tier_policy)까지 도달."""

    def test_panic_raises_entry_score_min(self, monkeypatch):
        from engine.infra.policy.tier_policy_resolver import resolve_tier_policy
        monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
        base = resolve_tier_policy("BTCUSDT", "scalp", "neutral")
        panic = resolve_tier_policy("BTCUSDT", "scalp", "neutral", vol_state="panic")
        assert panic.entry_score_min > base.entry_score_min

    def test_flag_off_no_cutoff_change(self, monkeypatch):
        from engine.infra.policy.tier_policy_resolver import resolve_tier_policy
        monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "0")
        base = resolve_tier_policy("BTCUSDT", "scalp", "neutral")
        panic = resolve_tier_policy("BTCUSDT", "scalp", "neutral", vol_state="panic")
        assert base.entry_score_min == panic.entry_score_min
