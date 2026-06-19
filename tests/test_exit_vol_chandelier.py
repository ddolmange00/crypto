"""AB-0027 / IMP-377 D6 (slice 1) — chandelier trail vol_state 적응 테스트.

검증: chandelier_vol_factor(SSOT 재사용·master gate·unknown→1.0), _apply_vol_state_to_mult
(off/observe→base byte-identical·enforce factor·clamp [1.0,4.0]·None/unknown→base), apply_chandelier_trailing
롤백 정체성(off=무vol과 동일 SL) + 방향(enforce panic 더 wider trail → 더 낮은 SL(long)).
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from engine.execute.execution.base import Position, PositionSide, TradeStyle
from engine.execute.execution.chandelier_stop import (
    apply_chandelier_trailing, _apply_vol_state_to_mult,
)
from engine.decide.signal.threshold_resolver import chandelier_vol_factor


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    for k in ("CRYPTO_EXIT_VOL_CHANDELIER_MODE", "CRYPTO_VOL_STATE_ENABLED",
              "CRYPTO_TRAIL_MULT_MIN",
              "CRYPTO_TRAIL_MULT_MAX", "CRYPTO_CHANDELIER_ATR_MULT"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("CRYPTO_TRAIL_DYNAMIC_MULT_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_EXIT_PROFILE_ENABLED", "0")


def _pos(side=PositionSide.LONG, entry=65000.0, sl=64000.0):
    return Position(symbol="BTCUSDT", quantity=0.1, entry_price=entry, leverage=3,
                    side=side, stop_loss=sl, opened_at=datetime.now(timezone.utc),
                    trade_style=TradeStyle.SCALP)


class _P:
    symbol = "BTCUSDT"


# ── chandelier_vol_factor (SSOT 재사용) ──────────────────────────────
def test_factor_requires_master_gate(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "0")
    assert chandelier_vol_factor("panic") == 1.0   # master off → identity


def test_factor_values(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    assert chandelier_vol_factor("calm") == 0.85    # tighter
    assert chandelier_vol_factor("normal") == 1.00
    assert chandelier_vol_factor("elevated") == 1.30
    assert chandelier_vol_factor("panic") == 1.60   # wider
    assert chandelier_vol_factor("unknown") == 1.0
    assert chandelier_vol_factor(None) == 1.0
    assert chandelier_vol_factor("bogus") == 1.0


# ── _apply_vol_state_to_mult ─────────────────────────────────────────
def test_mult_off_is_base(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_CHANDELIER_MODE", "off")
    r = _apply_vol_state_to_mult(0.30, "panic", _P())
    assert r == 0.30   # off → base, 곱 라인 미실행(no rounding drift)


def test_mult_observe_is_base(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_CHANDELIER_MODE", "observe")
    assert _apply_vol_state_to_mult(3.0, "panic", _P()) == 3.0   # observe → base


def test_mult_enforce_applies_factor(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_CHANDELIER_MODE", "enforce")
    assert _apply_vol_state_to_mult(3.0, "calm", _P()) == pytest.approx(2.55)   # 3.0*0.85
    # panic 3.0*1.6=4.8 → clamp [1.0,4.0] → 4.0
    assert _apply_vol_state_to_mult(3.0, "panic", _P()) == pytest.approx(4.0)


def test_mult_enforce_none_unknown_is_base(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_CHANDELIER_MODE", "enforce")
    assert _apply_vol_state_to_mult(3.0, None, _P()) == 3.0
    assert _apply_vol_state_to_mult(3.0, "unknown", _P()) == 3.0   # factor 1.0 → base


def test_mult_master_gate_off_is_base(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "0")  # master off
    monkeypatch.setenv("CRYPTO_EXIT_VOL_CHANDELIER_MODE", "enforce")
    assert _apply_vol_state_to_mult(3.0, "panic", _P()) == 3.0   # factor 1.0 → base


def test_clamp_hardcoded_immune_to_env_bounds(monkeypatch):
    """Codex S1(2회): D6 mult 클램프는 **하드코딩 [1.0,4.0]** — 어떤 CRYPTO_TRAIL_MULT_* 도 못 뚫음."""
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_CHANDELIER_MODE", "enforce")
    # 모든 오설정/widening 시도 → panic 4.8 은 항상 4.0 으로 clamp.
    for mn, mx in [("5", "4"), ("1", "0"), ("0", "10"), ("nan", "10"), ("0.1", "10"), ("1", "10")]:
        monkeypatch.setenv("CRYPTO_TRAIL_MULT_MIN", mn)
        monkeypatch.setenv("CRYPTO_TRAIL_MULT_MAX", mx)
        assert _apply_vol_state_to_mult(3.0, "panic", _P()) == pytest.approx(4.0), (mn, mx)


# ── apply_chandelier_trailing 통합 ───────────────────────────────────
def test_rollback_identity_off_equals_no_volstate(monkeypatch):
    """off mode + vol_state='panic' → vol_state 없이 호출한 것과 동일 SL(byte-identical)."""
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_CHANDELIER_MODE", "off")
    p1, p2 = _pos(), _pos()
    r1 = apply_chandelier_trailing(p1, 66000.0, 200.0, vol_state="panic")
    r2 = apply_chandelier_trailing(p2, 66000.0, 200.0)  # no vol_state
    assert r1 == r2 and p1.stop_loss == p2.stop_loss   # 동일


def test_enforce_panic_wider_trail_lower_sl(monkeypatch):
    """enforce panic → 더 wider trail(mult 3→4) → long SL 더 낮음(noise-stop 회피)."""
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_CHANDELIER_MODE", "enforce")
    p_off, p_pan = _pos(), _pos()
    # off baseline: mult 3.0 → SL = 66000 - 200*3 = 65400
    import os as _os
    _os.environ["CRYPTO_EXIT_VOL_CHANDELIER_MODE"] = "off"
    apply_chandelier_trailing(p_off, 66000.0, 200.0, vol_state="panic")
    _os.environ["CRYPTO_EXIT_VOL_CHANDELIER_MODE"] = "enforce"
    apply_chandelier_trailing(p_pan, 66000.0, 200.0, vol_state="panic")
    # off SL=65400, enforce panic mult 4.0 → SL = 66000-200*4 = 65200
    assert p_off.stop_loss == pytest.approx(65400.0)
    assert p_pan.stop_loss == pytest.approx(65200.0)
    assert p_pan.stop_loss < p_off.stop_loss   # panic = wider trail = lower SL


def test_enforce_calm_tighter_trail_higher_sl(monkeypatch):
    """enforce calm → tighter trail(mult 3→2.55) → long SL 더 높음(peak 가까이 잠금)."""
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_CHANDELIER_MODE", "enforce")
    p = _pos()
    apply_chandelier_trailing(p, 66000.0, 200.0, vol_state="calm")
    # calm mult 2.55 → SL = 66000 - 200*2.55 = 65490 (> off 65400)
    assert p.stop_loss == pytest.approx(65490.0)
