"""slice2 conviction 종합기 + 트레일-defer conviction 경로 회귀 안전망 (Grok S3).

검증 대상 = 라이브 stop_loss 경로의 다인자 conviction:
- synthesize_conviction: present-only 재정규화(미관측 제외·희석 아님)·가중·폴백·clamp.
- conviction_from_candles: 모멘텀 short 부호대칭·구조 이탈 음수/건강 양수·가드(표본/atr/struct_scale).
- evaluate_trail_defer: conviction 경로 defer/no-defer + None 시 runner 폴백(no-retreat 불변).
"""
from __future__ import annotations

import math
from types import SimpleNamespace as _C

import pytest

from trade.manage.manage_conviction import (
    synthesize_conviction,
    conviction_from_candles,
    palette_factors,
    tanh_norm,
    _ema_last,
    heat_cap_conviction_scale,
    manage_heat_cap_conviction_floor,
)
from trade.manage.pre_tp_trail_defer import evaluate_trail_defer


def _mk(seq):
    return [_C(high=h, low=l, close=c) for (h, l, c) in seq]


# ── synthesize_conviction ──────────────────────────────────────────────

def test_synth_present_only_no_dilution():
    # 미관측(None) 인자는 delta 를 0 으로 희석하지 않고 제외 후 재정규화.
    r = synthesize_conviction({"momentum": 0.8, "structure": None}, {"momentum": 1.0, "structure": 0.6})
    assert r.n_factors == 1
    assert abs(r.delta - 0.8) < 1e-9


def test_synth_weighted_mean_bit_exact():
    r = synthesize_conviction({"momentum": 1.0, "structure": 0.0}, {"momentum": 1.0, "structure": 0.6})
    assert abs(r.delta - (1.0 / 1.6)) < 1e-9      # (1*1.0 + 0.6*0.0)/(1.6)
    assert r.n_factors == 2


def test_synth_empty_and_nonfinite_neutral():
    assert synthesize_conviction({}, {}).delta == 0.0
    r = synthesize_conviction({"a": float("nan"), "b": float("inf")}, {})
    assert r.delta == 0.0 and r.n_factors == 0


def test_synth_clamp_and_zero_weight_fallback():
    r = synthesize_conviction({"a": 5.0, "b": -5.0}, {"a": 0.0, "b": 0.0})  # wsum<=0 → 등가중
    assert -1.0 <= r.delta <= 1.0
    assert abs(r.delta - 0.0) < 1e-9              # clamp(5)+clamp(-5) 평균 = 0


# ── conviction_from_candles: 부호 대칭 + 구조 ──────────────────────────

_BASE_UP = [(101, 100, 100.5)] * 12 + [(96, 95, 95.5)] + [(101, 100, 100.5)] * 12  # swing low @12


def test_momentum_long_short_symmetry():
    up = [(100 + i * 0.4 + 1, 99 + i * 0.4, 100 + i * 0.4) for i in range(30)]
    dn = [(101 - i * 0.4, 100 - i * 0.4 - 1, 100.5 - i * 0.4) for i in range(30)]
    cv_long = conviction_from_candles(candles=_mk(up), atr=1.0, is_long=True)
    cv_short = conviction_from_candles(candles=_mk(dn), atr=1.0, is_long=False)
    # 추세 정렬(long=상승/short=하락)이면 포지션 favorable → 모멘텀 양(+)
    assert cv_long.components["momentum"] > 0
    assert cv_short.components["momentum"] > 0


def test_structure_negative_on_break_positive_on_healthy():
    active_break = _BASE_UP + [(94.5, 94, 94.2), (93.5, 93, 93.2), (92.5, 92, 92.2)]
    healthy = _BASE_UP + [(101.5, 100.5, 101)] * 3 + [(103, 102, 102.5)] * 3
    cv_brk = conviction_from_candles(candles=_mk(active_break), atr=1.0, is_long=True)
    cv_ok = conviction_from_candles(candles=_mk(healthy), atr=1.0, is_long=True)
    assert cv_brk.components["structure"] < 0     # 확정 swing 아래 이탈 = 음수
    assert cv_ok.components["structure"] >= 0      # swing 위 유지 = 양수
    assert cv_brk.delta < 0 and cv_ok.delta > 0


def test_guards_atr_sample_structscale():
    ok = _mk(_BASE_UP)
    assert conviction_from_candles(candles=ok, atr=0.0, is_long=True).n_factors == 0   # atr≤0
    assert conviction_from_candles(candles=ok, atr=None, is_long=True).n_factors == 0
    short = _mk([(101, 100, 100.5)] * 5)          # 표본부족(<22)
    assert conviction_from_candles(candles=short, atr=1.0, is_long=True).n_factors == 0
    # struct_scale≤0 → 구조 제외(div0 없음), 모멘텀만
    r = conviction_from_candles(candles=ok, atr=1.0, is_long=True, struct_scale=0.0)
    assert "structure" not in r.components
    assert conviction_from_candles(candles=[], atr=1.0, is_long=True).n_factors == 0


def test_ema_last_empty_safe():
    assert _ema_last([], 9.0) == 0.0              # 헬퍼 단독 안전(Grok S3)
    assert abs(_ema_last([5.0], 9.0) - 5.0) < 1e-9


# ── palette_factors (slice3 — record-only, 정규화만) ──

def test_palette_factors_normalization_and_range():
    p = palette_factors({"funding": 0.003, "oi_chg": 5.0, "lsr": 2.0,
                         "basis": 0.001, "taker": 2.0})
    assert set(p.keys()) == {"funding", "oi_chg", "lsr", "basis", "taker"}
    for v in p.values():
        assert -1.0 <= v <= 1.0
    assert p["funding"] > 0 and p["oi_chg"] > 0        # 양 raw → 양 정규화(부호는 forward IC가 결정)


def test_palette_factors_missing_and_nonfinite_excluded():
    assert palette_factors(None) == {}
    assert palette_factors({}) == {}
    p = palette_factors({"funding": None, "oi_chg": float("nan"), "lsr": 1.5})
    assert "funding" not in p and "oi_chg" not in p and "lsr" in p   # None/NaN 제외


# ── evaluate_trail_defer conviction 경로 (no-retreat 불변) ─────────────

def test_defer_conviction_positive_proven():
    d = evaluate_trail_defer(trend_aligned=None, favorable_r=0.8, max_favorable_r=1.0, conviction=0.5)
    assert d.would_defer is True                  # 입증 러너 + 양 conviction → room


def test_defer_conviction_negative_no_defer():
    d = evaluate_trail_defer(trend_aligned=None, favorable_r=0.8, max_favorable_r=1.0, conviction=-0.5)
    assert d.would_defer is False                 # 음 conviction(반전) → 트레일 정상 tighten


def test_defer_conviction_unproven_and_exhaustion():
    unproven = evaluate_trail_defer(trend_aligned=None, favorable_r=0.1, max_favorable_r=0.2, conviction=0.9)
    exhaust = evaluate_trail_defer(trend_aligned=None, favorable_r=0.8, max_favorable_r=3.0, conviction=0.9)
    assert unproven.would_defer is False          # fav<proof
    assert exhaust.would_defer is False           # giveback>cap(EXHAUSTION)


def test_defer_conviction_nonfinite_safe():
    for bad in (float("nan"), float("inf")):
        d = evaluate_trail_defer(trend_aligned=None, favorable_r=0.8, max_favorable_r=1.0, conviction=bad)
        assert d.would_defer is False             # 비유한 conviction → 보수(defer 안 함)


def test_defer_none_conviction_runner_fallback():
    d = evaluate_trail_defer(trend_aligned=None, favorable_r=0.8, max_favorable_r=1.0,
                             runner=True, conviction=None)
    assert d.would_defer is True                  # conviction 미제공 → classify_state runner 폴백


# ── §8 결정14(2026-07-14): heat/누적 캡 conviction 스케일 (subtractive, 항상 적용·강도는 env 튜닝) ──

def test_heat_cap_scale_none_and_max_full(monkeypatch):
    monkeypatch.delenv("CRYPTO_MANAGE_HEAT_CAP_CONVICTION_FLOOR", raising=False)
    assert heat_cap_conviction_scale(None) == 1.0        # 미제공(캔들부족) → 조임 없음(데이터부재 분기)
    assert heat_cap_conviction_scale(1.0) == 1.0         # 최대 conviction → 정적 캡 그대로
    assert heat_cap_conviction_scale(float("nan")) == 1.0  # 비유한 → 조임 없음


def test_heat_cap_scale_floor_at_gate(monkeypatch):
    monkeypatch.delenv("CRYPTO_MANAGE_HEAT_CAP_CONVICTION_FLOOR", raising=False)  # default 0.5
    assert manage_heat_cap_conviction_floor() == 0.5
    assert heat_cap_conviction_scale(0.30) == pytest.approx(0.5)     # 게이트 하한 = floor
    assert heat_cap_conviction_scale(0.65) == pytest.approx(0.75)    # 중간(frac 0.5)
    assert heat_cap_conviction_scale(1.0) == pytest.approx(1.0)


def test_heat_cap_scale_monotonic_subtractive(monkeypatch):
    monkeypatch.delenv("CRYPTO_MANAGE_HEAT_CAP_CONVICTION_FLOOR", raising=False)
    prev = -1.0
    for c in (0.30, 0.4, 0.5, 0.7, 0.9, 1.0):
        s = heat_cap_conviction_scale(c)
        assert 0.5 <= s <= 1.0                            # 항상 [floor,1.0](천장·하한 불변)
        assert s >= prev                                  # conviction↑ → 캡 완화(단조)
        prev = s


def test_heat_cap_floor_env_tunable(monkeypatch):
    """floor 강도는 env 로 섀도우 튜닝 가능. floor>1 은 캡 초과 방지 안전 clamp(튜닝 제한 아님)."""
    monkeypatch.setenv("CRYPTO_MANAGE_HEAT_CAP_CONVICTION_FLOOR", "0.3")
    assert manage_heat_cap_conviction_floor() == pytest.approx(0.3)   # env 튜닝 반영
    assert heat_cap_conviction_scale(0.30) == pytest.approx(0.3)      # 더 세게 조임
    monkeypatch.setenv("CRYPTO_MANAGE_HEAT_CAP_CONVICTION_FLOOR", "2.0")
    assert manage_heat_cap_conviction_floor() == 1.0                  # 안전 clamp(heat>static 방지)


# ── §8 결정5 (2026-07-14): thesis MSS-flip 컷 defer — 항상 적용(on/off 토글 없음), 임계는 env 튜닝 ──

def test_thesis_mss_defer_theta_env_tunable(monkeypatch):
    from trade.manage.manage_conviction import manage_thesis_mss_defer_theta
    monkeypatch.delenv("CRYPTO_MANAGE_THESIS_MSS_DEFER_THETA", raising=False)
    assert manage_thesis_mss_defer_theta() == pytest.approx(0.30)   # default(pyramid 앵커)
    monkeypatch.setenv("CRYPTO_MANAGE_THESIS_MSS_DEFER_THETA", "0.5")  # 섀도우 튜닝
    assert manage_thesis_mss_defer_theta() == pytest.approx(0.5)


def test_thesis_mss_defer_enabled_toggle_removed():
    """구식(즉시컷)으로 되돌리는 on/off 토글은 삭제됨(항상 적용) — 함수 부재 확인."""
    import trade.manage.manage_conviction as mc
    assert not hasattr(mc, "manage_thesis_mss_defer_enabled")
