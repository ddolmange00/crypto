"""AB-0027 / IMP-377 D6 (slice 2) — partial-TP pct vol_state 적응 테스트.

검증: partial_pct_vol_factor(전용 dict·master gate·unknown→1.0), apply_vol_state_to_partial_pct
(off/observe→base byte-identical·enforce factor·**하드클램프 [0.10,0.99] TP2 runner 보존**·
None/unknown/master-off→base). 라이브 경로=PositionMonitor inline(standalone apply_partial_tp1 미사용).
"""
from __future__ import annotations

import pytest

from engine.execution.partial_exit import apply_vol_state_to_partial_pct, _exit_vol_partial_mode
from engine.signal.threshold_resolver import partial_pct_vol_factor


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    for k in ("CRYPTO_EXIT_VOL_PARTIAL_MODE", "CRYPTO_VOL_STATE_ENABLED"):
        monkeypatch.delenv(k, raising=False)


# ── partial_pct_vol_factor ───────────────────────────────────────────
def test_factor_requires_master_gate(monkeypatch):
    monkeypatch.delenv("CRYPTO_VOL_STATE_ENABLED", raising=False)
    assert partial_pct_vol_factor("panic") == 1.0   # master off → identity


def test_factor_values(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    assert partial_pct_vol_factor("calm") == 0.85     # 덜 잠금(추세 태우기)
    assert partial_pct_vol_factor("normal") == 1.0
    assert partial_pct_vol_factor("elevated") == 1.25
    assert partial_pct_vol_factor("panic") == 1.5     # 더 잠금(reversal 前)
    assert partial_pct_vol_factor("unknown") == 1.0
    assert partial_pct_vol_factor(None) == 1.0


# ── mode ─────────────────────────────────────────────────────────────
def test_default_off(monkeypatch):
    monkeypatch.delenv("CRYPTO_EXIT_VOL_PARTIAL_MODE", raising=False)
    assert _exit_vol_partial_mode() == "off"


def test_invalid_mode_to_off(monkeypatch):
    monkeypatch.setenv("CRYPTO_EXIT_VOL_PARTIAL_MODE", "xx")
    assert _exit_vol_partial_mode() == "off"


# ── off/observe → base (byte-identical) ──────────────────────────────
def test_off_is_base(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_EXIT_VOL_PARTIAL_MODE", raising=False)
    assert apply_vol_state_to_partial_pct(0.50, "panic") == 0.50   # off → base, no multiply


def test_observe_is_base(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_PARTIAL_MODE", "observe")
    assert apply_vol_state_to_partial_pct(0.50, "panic") == 0.50   # observe → base


# ── enforce 방향 ─────────────────────────────────────────────────────
def test_enforce_panic_takes_more(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_PARTIAL_MODE", "enforce")
    assert apply_vol_state_to_partial_pct(0.50, "panic") == pytest.approx(0.75)   # scalp 0.50*1.5
    assert apply_vol_state_to_partial_pct(0.33, "panic") == pytest.approx(0.495)  # swing 0.33*1.5


def test_enforce_calm_takes_less(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_PARTIAL_MODE", "enforce")
    assert apply_vol_state_to_partial_pct(0.50, "calm") == pytest.approx(0.425)   # 0.50*0.85


# ── 하드클램프 [0.10, 0.99] — TP2 runner 보존 (핵심 안전) ─────────────
def test_clamp_never_reaches_full_exit(monkeypatch):
    """pct 가 1.0 도달 = 전량청산 masquerade(TP2 runner 파괴) → 절대 0.99 초과 금지."""
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_PARTIAL_MODE", "enforce")
    # 0.80 * panic 1.5 = 1.2 → clamp 0.99 (≥1% runner 보존)
    assert apply_vol_state_to_partial_pct(0.80, "panic") == pytest.approx(0.99)
    assert apply_vol_state_to_partial_pct(0.99, "panic") == pytest.approx(0.99)


def test_clamp_floor(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_PARTIAL_MODE", "enforce")
    # 0.10 * calm 0.85 = 0.085 → clamp 0.10 (TP1 무의미 방지)
    assert apply_vol_state_to_partial_pct(0.10, "calm") == pytest.approx(0.10)


# ── degradation → base ───────────────────────────────────────────────
def test_none_unknown_master_off_is_base(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_PARTIAL_MODE", "enforce")
    assert apply_vol_state_to_partial_pct(0.50, None) == 0.50
    assert apply_vol_state_to_partial_pct(0.50, "unknown") == 0.50
    monkeypatch.delenv("CRYPTO_VOL_STATE_ENABLED", raising=False)  # master off
    assert apply_vol_state_to_partial_pct(0.50, "panic") == 0.50
