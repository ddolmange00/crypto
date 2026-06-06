"""AB-0027 / IMP-377 D6 (slice 3) — max-hold vol_state 적응 테스트.

검증: max_hold_vol_factor(전용 dict·**panic/elevated 하드 ≤1.0 치명방향 안전**·master gate),
apply_vol_state_to_max_hold(off/observe→base·enforce downside-only·lengthen 서브플래그·≥1분·None→base).
"""
from __future__ import annotations

import pytest

from engine.execution.triple_barrier import (
    apply_vol_state_to_max_hold, _exit_vol_maxhold_mode,
)
from engine.signal.threshold_resolver import max_hold_vol_factor


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    for k in ("CRYPTO_EXIT_VOL_MAXHOLD_MODE", "CRYPTO_EXIT_VOL_MAXHOLD_LENGTHEN_ENABLED",
              "CRYPTO_VOL_STATE_ENABLED", "CRYPTO_MAX_HOLD_VOL_FACTOR_PANIC",
              "CRYPTO_MAX_HOLD_VOL_FACTOR_CALM", "CRYPTO_MAX_HOLD_VOL_FACTOR_ELEVATED"):
        monkeypatch.delenv(k, raising=False)


# ── factor + 치명방향 안전 ───────────────────────────────────────────
def test_factor_requires_master_gate(monkeypatch):
    monkeypatch.delenv("CRYPTO_VOL_STATE_ENABLED", raising=False)
    assert max_hold_vol_factor("panic") == 1.0


def test_factor_values(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    assert max_hold_vol_factor("calm") == 1.25      # 연장(추세 태우기)
    assert max_hold_vol_factor("normal") == 1.0
    assert max_hold_vol_factor("elevated") == 0.7   # 단축
    assert max_hold_vol_factor("panic") == 0.5      # 강한 단축
    assert max_hold_vol_factor("unknown") == 1.0
    assert max_hold_vol_factor(None) == 1.0


def test_panic_elevated_can_never_lengthen(monkeypatch):
    """⚠️ 치명방향 하드 안전: panic/elevated override 가 >1.0 이어도 ≤1.0(긴 보유=tail 노출 차단)."""
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_MAX_HOLD_VOL_FACTOR_PANIC", "2.0")
    monkeypatch.setenv("CRYPTO_MAX_HOLD_VOL_FACTOR_ELEVATED", "1.4")
    assert max_hold_vol_factor("panic") <= 1.0
    assert max_hold_vol_factor("elevated") <= 1.0


# ── mode ─────────────────────────────────────────────────────────────
def test_default_off(monkeypatch):
    monkeypatch.delenv("CRYPTO_EXIT_VOL_MAXHOLD_MODE", raising=False)
    assert _exit_vol_maxhold_mode() == "off"


# ── off/observe → base ───────────────────────────────────────────────
def test_off_is_base(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_EXIT_VOL_MAXHOLD_MODE", raising=False)
    assert apply_vol_state_to_max_hold(60, "panic") == 60


def test_observe_is_base(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_MAXHOLD_MODE", "observe")
    assert apply_vol_state_to_max_hold(60, "panic") == 60


# ── enforce downside-only (기본) ─────────────────────────────────────
def test_enforce_panic_shortens(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_MAXHOLD_MODE", "enforce")
    assert apply_vol_state_to_max_hold(60, "panic") == 30      # 60*0.5
    assert apply_vol_state_to_max_hold(60, "elevated") == 42   # 60*0.7


def test_enforce_calm_no_lengthen_by_default(monkeypatch):
    """downside-only 기본: calm 연장(1.25)은 lengthen 서브플래그 OFF 면 무시 → base."""
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_MAXHOLD_MODE", "enforce")
    monkeypatch.delenv("CRYPTO_EXIT_VOL_MAXHOLD_LENGTHEN_ENABLED", raising=False)
    assert apply_vol_state_to_max_hold(60, "calm") == 60
    assert apply_vol_state_to_max_hold(60, "normal") == 60


# ── lengthen opt-in ──────────────────────────────────────────────────
def test_lengthen_optin_calm_extends(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_MAXHOLD_MODE", "enforce")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_MAXHOLD_LENGTHEN_ENABLED", "1")
    assert apply_vol_state_to_max_hold(60, "calm") == 75       # 60*1.25
    assert apply_vol_state_to_max_hold(60, "panic") == 30      # 단축은 그대로


# ── ≥1분 + degradation ───────────────────────────────────────────────
def test_min_one_minute(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_MAXHOLD_MODE", "enforce")
    assert apply_vol_state_to_max_hold(1, "panic") >= 1   # 0.5 → round → ≥1


def test_none_unknown_master_off_is_base(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_MAXHOLD_MODE", "enforce")
    assert apply_vol_state_to_max_hold(60, None) == 60
    assert apply_vol_state_to_max_hold(60, "unknown") == 60
    monkeypatch.delenv("CRYPTO_VOL_STATE_ENABLED", raising=False)
    assert apply_vol_state_to_max_hold(60, "panic") == 60   # master off → base


def test_disabled_base_hold_preserved(monkeypatch):
    """Codex S2: base_hold≤0(=time-stop 비활성)은 enforce+panic 이어도 그대로(1분 청산으로 안 뒤집힘)."""
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_MAXHOLD_MODE", "enforce")
    assert apply_vol_state_to_max_hold(0, "panic") == 0
    assert apply_vol_state_to_max_hold(-5, "panic") == -5


def test_catastrophic_combo_panic_never_lengthens(monkeypatch):
    """Codex S3: lengthen 서브플래그 ON + panic override 2.0 결합이어도 panic 은 연장 불가(2층 보증)."""
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_MAXHOLD_MODE", "enforce")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_MAXHOLD_LENGTHEN_ENABLED", "1")  # calm 연장 허용
    monkeypatch.setenv("CRYPTO_MAX_HOLD_VOL_FACTOR_PANIC", "2.0")        # panic 연장 시도
    monkeypatch.setenv("CRYPTO_MAX_HOLD_VOL_FACTOR_ELEVATED", "1.4")
    # panic/elevated 는 factor 하드 ≤1.0(연장 X) → factor 1.0 → base 반환(연장 안 됨).
    assert apply_vol_state_to_max_hold(60, "panic") == 60
    assert apply_vol_state_to_max_hold(60, "elevated") == 60
    assert apply_vol_state_to_max_hold(60, "calm") == 75   # calm 만 연장(lengthen ON)
