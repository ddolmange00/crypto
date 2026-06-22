"""tests/test_seq_quality.py — SEQ 4-mode 진입 품질 게이트.

⭐ 2026-05-23 Phase B 포팅 검증.

커버:
- compute_signal_health: age / drift / momentum / live_rr 추출
- decide_entry_mode: Fresh/Warm/Stale/Expired × R:R 매트릭스
- Broken momentum → SKIP
- 얇은 추격 → QUEUE_PULLBACK
- live_rr < abs_min → SKIP
- env toggle
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from engine.decide.signal.seq_quality import (
    ENTER_LIMIT,
    ENTER_LIMIT_CONSERVATIVE,
    ENTER_NOW,
    QUEUE_PULLBACK,
    SKIP,
    SignalHealth,
    compute_signal_health,
    decide_entry_mode,
    is_seq_enabled,
)


def _signal(side="long", entry=100.0, sl=98.0, tp=104.0):
    return SimpleNamespace(
        symbol="BTCUSDT", side=side,
        entry_price=entry, stop_loss=sl,
        take_profit_1=tp, take_profit_2=tp * 1.02,
    )


def _snap(price=100.0, rsi=60.0, ema20=99.0, ema50=98.0, rvol=1.5):
    return SimpleNamespace(
        mark_price=price, rsi=rsi, ema20=ema20, ema50=ema50, rvol=rvol,
    )


# ─────────────────────────────────────────────────────────────────────────────
# compute_signal_health
# ─────────────────────────────────────────────────────────────────────────────
def test_compute_signal_health_fresh_intact():
    now = datetime(2026, 5, 23, 12, 0, tzinfo=timezone.utc)
    fire = now - timedelta(minutes=1)
    h = compute_signal_health(
        _signal(), _snap(price=101.0, rsi=65.0, rvol=2.5),
        fire_ts=fire, fire_price=100.0, now=now,
    )
    assert h.age_label == "Fresh"
    assert h.drift_quality == "모멘텀 지속"  # drift>0.001 + rvol>2.0
    assert h.momentum == "Intact"
    assert h.live_rr is not None and h.live_rr > 0


def test_compute_signal_health_stale_and_thin_chase():
    now = datetime(2026, 5, 23, 12, 0, tzinfo=timezone.utc)
    fire = now - timedelta(minutes=10)  # Stale (>=5, <15)
    h = compute_signal_health(
        _signal(), _snap(price=101.0, rsi=55.0, rvol=0.5),
        fire_ts=fire, fire_price=100.0, now=now,
    )
    assert h.age_label == "Stale"
    assert h.drift_quality == "얇은 추격"  # drift>0 + rvol<1.0


def test_compute_signal_health_expired():
    now = datetime(2026, 5, 23, 12, 0, tzinfo=timezone.utc)
    fire = now - timedelta(minutes=30)
    h = compute_signal_health(
        _signal(), _snap(), fire_ts=fire, fire_price=100.0, now=now,
    )
    assert h.age_label == "Expired"


def test_compute_signal_health_no_fire_ts_defaults_fresh():
    h = compute_signal_health(_signal(), _snap(), fire_ts=None, fire_price=100.0)
    assert h.age_label == "Fresh"  # 발화 시각 없으면 즉시 평가 가정
    assert h.data_complete is False  # ts 없으니 not complete


def test_compute_signal_health_broken_momentum():
    h = compute_signal_health(
        _signal(), _snap(price=95.0, rsi=30.0, ema50=100.0),
        fire_price=100.0,
    )
    assert h.momentum == "Broken"


# ─────────────────────────────────────────────────────────────────────────────
# decide_entry_mode
# ─────────────────────────────────────────────────────────────────────────────
def _health(label="Fresh", mom="Intact", drift="모멘텀 지속", rr=2.5, rvol=2.5, age=1.0):
    score_map = {"Fresh": 100, "Warm": 70, "Stale": 40, "Expired": 10}
    return SignalHealth(
        age_min=age, age_score=score_map[label], age_label=label,
        drift_quality=drift, momentum=mom,
        live_rr=rr, rvol=rvol,
        data_complete=True,
    )


def test_decide_broken_momentum_skip():
    d = decide_entry_mode(_health(mom="Broken"))
    assert d.mode == SKIP
    assert d.size_mult == 0.0


def test_decide_thin_chase_queue():
    d = decide_entry_mode(_health(drift="얇은 추격"))
    assert d.mode == QUEUE_PULLBACK


def test_decide_fresh_high_rr_enter_now():
    d = decide_entry_mode(_health(label="Fresh", rr=2.5))
    assert d.mode == ENTER_NOW
    assert d.size_mult == 1.0


def test_decide_fresh_mid_rr_conservative():
    d = decide_entry_mode(_health(label="Fresh", rr=1.7))
    assert d.mode == ENTER_LIMIT_CONSERVATIVE
    assert 0 < d.size_mult < 1.0


def test_decide_fresh_low_rr_queue():
    d = decide_entry_mode(_health(label="Fresh", rr=1.2))
    assert d.mode == QUEUE_PULLBACK


# IMP-369: LIVE_RR_MIN 1.5→1.3 하향 — 1.3~1.5 최선 진입을 QUEUE 강등에서 풀어 사이즈 승격.
def test_decide_fresh_imp369_promotes_1p4_to_conservative():
    # 구(1.5) 문턱이면 QUEUE_PULLBACK, 신(1.3) 문턱이면 ENTER_LIMIT_CONSERVATIVE 로 승격.
    from engine.decide.signal.seq_quality import SEQ_LIVE_RR_MIN
    assert SEQ_LIVE_RR_MIN == 1.3  # 기본 하향 적용 확인
    d = decide_entry_mode(_health(label="Fresh", rr=1.4))
    assert d.mode == ENTER_LIMIT_CONSERVATIVE
    assert 0 < d.size_mult < 1.0


def test_decide_fresh_imp369_below_new_floor_still_queue():
    # 1.3 미만(1.0 초과)은 여전히 QUEUE — ABS_MIN=1.0 쓰레기 필터는 불변.
    d = decide_entry_mode(_health(label="Fresh", rr=1.25))
    assert d.mode == QUEUE_PULLBACK


def test_decide_warm_high_rr_intact_enter_limit():
    d = decide_entry_mode(_health(label="Warm", rr=2.5))
    assert d.mode == ENTER_LIMIT


def test_decide_stale_high_rr_high_rvol_conservative():
    d = decide_entry_mode(_health(label="Stale", rr=2.5, rvol=2.5))
    assert d.mode == ENTER_LIMIT_CONSERVATIVE
    assert d.size_mult < 1.0


def test_decide_expired_broken_skip():
    d = decide_entry_mode(_health(label="Expired", mom="Broken"))
    assert d.mode == SKIP


def test_decide_rr_below_abs_min_skip():
    d = decide_entry_mode(_health(rr=0.5))
    assert d.mode == SKIP


def test_decide_rr_none_enter_limit_conservative():
    d = decide_entry_mode(_health(rr=None))
    assert d.mode == ENTER_LIMIT


# ─────────────────────────────────────────────────────────────────────────────
# env toggle
# ─────────────────────────────────────────────────────────────────────────────
def test_is_seq_enabled_default_on(monkeypatch):
    monkeypatch.delenv("CRYPTO_SEQ_ENABLED", raising=False)
    assert is_seq_enabled() is True


def test_is_seq_enabled_off(monkeypatch):
    monkeypatch.setenv("CRYPTO_SEQ_ENABLED", "0")
    assert is_seq_enabled() is False


# ─────────────────────────────────────────────────────────────────────────────
# S2-c: SEQ age 창 style-aware (StyleSpec.max_hold 배수)
# ─────────────────────────────────────────────────────────────────────────────
def test_s2c_age_multiplier_values_and_monotone():
    """배수 = StyleSpec.max_hold ratio: scalp 1.0 / day 6.0 / swing 144.0, 단조·unknown→1.0."""
    from engine.risk.risk.seq_quality import _style_age_multiplier
    sc = _style_age_multiplier("scalp")
    dy = _style_age_multiplier("day")
    sw = _style_age_multiplier("swing")
    assert sc == 1.0  # byte-identical
    assert sc <= dy <= sw
    assert dy == 6.0 and sw == 144.0  # 60/10, 1440/10
    assert _style_age_multiplier("garbage") == 1.0  # fail-safe → scalp
    assert _style_age_multiplier(None) == 1.0


def test_s2c_scalp_byte_identical():
    """scalp(또는 미상) → 기존 age 창 그대로(2/5/15분)."""
    now = datetime(2026, 5, 23, 12, 0, tzinfo=timezone.utc)
    fire = now - timedelta(minutes=10)  # scalp Stale
    h = compute_signal_health(_signal(), _snap(rvol=1.5), fire_ts=fire,
                              fire_price=100.0, now=now, trade_style="scalp")
    assert h.age_label == "Stale"


def test_s2c_swing_keeps_old_signal_fresh():
    """swing(×144) → 10분 신호도 Fresh(scalp 면 Stale). 봇 ON: 스윙 15분 Stale 강등 결함 해소."""
    now = datetime(2026, 5, 23, 12, 0, tzinfo=timezone.utc)
    fire = now - timedelta(minutes=10)
    h_sc = compute_signal_health(_signal(), _snap(rvol=1.5), fire_ts=fire,
                                 fire_price=100.0, now=now, trade_style="scalp")
    h_sw = compute_signal_health(_signal(), _snap(rvol=1.5), fire_ts=fire,
                                 fire_price=100.0, now=now, trade_style="swing")
    assert h_sc.age_label == "Stale"
    assert h_sw.age_label == "Fresh"  # 10 < 2*144


def test_s2c_day_window_interpolated():
    """day(×6) → fresh<12·warm<30·stale<90. 10분=Fresh(scalp Stale), 40분=Stale(scalp Expired)."""
    now = datetime(2026, 5, 23, 12, 0, tzinfo=timezone.utc)
    h10 = compute_signal_health(_signal(), _snap(rvol=1.5), fire_ts=now - timedelta(minutes=10),
                                fire_price=100.0, now=now, trade_style="day")
    assert h10.age_label == "Fresh"  # 10 < 2*6=12
    h40 = compute_signal_health(_signal(), _snap(rvol=1.5), fire_ts=now - timedelta(minutes=40),
                                fire_price=100.0, now=now, trade_style="day")
    assert h40.age_label == "Stale"  # 30(=5*6) <= 40 < 90(=15*6)


def test_s2c_trade_style_derived_from_signal():
    """trade_style 명시 안 하면 signal.trade_style 에서 추출(executor 경로)."""
    from types import SimpleNamespace
    now = datetime(2026, 5, 23, 12, 0, tzinfo=timezone.utc)
    fire = now - timedelta(minutes=10)
    sig = SimpleNamespace(symbol="BTCUSDT", side="long", entry_price=100.0,
                          stop_loss=98.0, take_profit_1=104.0, take_profit_2=106.0,
                          trade_style="swing")
    h = compute_signal_health(sig, _snap(rvol=1.5), fire_ts=fire, fire_price=100.0, now=now)
    assert h.age_label == "Fresh"  # signal.trade_style=swing → ×144
