"""IMP-088 — Persona-aware Add-on / Pyramiding 단위 테스트."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from engine.execute.execution.base import Position, PositionSide
from engine.execute.execution.persona_classifier import (
    PERSONA_COUNTER_SCALP,
    PERSONA_SCALP_BURST,
    PERSONA_SCALP_REVERT,
    PERSONA_SWING_TREND,
)
from engine.execute.execution.pyramiding_engine import AddonDecision, evaluate_addon


def _pos(*, symbol="BTCUSDT", side=PositionSide.LONG, entry=100.0, qty=1.0, initial_qty=1.0,
         isl=98.0, persona=PERSONA_SWING_TREND, pyramid_legs=0,
         tp1_hit=False, partial_tp1_done=False, stop_loss=None):
    p = Position(
        symbol=symbol, quantity=qty, entry_price=entry, leverage=5,
        side=side, stop_loss=(stop_loss if stop_loss is not None else isl),
        signal_engine=persona, opened_at=datetime.now(timezone.utc),
    )
    p.initial_quantity = initial_qty
    p.initial_stop_loss = isl
    p.pyramid_legs = pyramid_legs
    p.tp1_hit = tp1_hit
    p.partial_tp1_done = partial_tp1_done
    return p


# ── enable/disable ────────────────────────────────────

def test_disabled_returns_false(monkeypatch):
    monkeypatch.delenv("CRYPTO_ADDON_ENABLED", raising=False)
    pos = _pos()
    out = evaluate_addon(pos, mark=102.0, signal_side="long")  # 2R 도달
    assert out.should_add is False
    assert out.reason == "disabled"


def test_enabled_explicit_param_overrides_env(monkeypatch):
    monkeypatch.delenv("CRYPTO_ADDON_ENABLED", raising=False)
    pos = _pos()
    out = evaluate_addon(pos, mark=102.0, signal_side="long", enabled=True)
    assert out.should_add is True


# ── side / persona 게이트 ────────────────────────────────────

def test_opposite_side_blocked(monkeypatch):
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    pos = _pos(side=PositionSide.LONG)
    out = evaluate_addon(pos, mark=102.0, signal_side="short")
    assert out.should_add is False
    assert out.reason == "opposite_side"


def test_scalp_revert_persona_blocked(monkeypatch):
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    pos = _pos(persona=PERSONA_SCALP_REVERT)
    out = evaluate_addon(pos, mark=102.0, signal_side="long")
    assert out.should_add is False
    assert "blocked" in out.reason


def test_counter_scalp_persona_blocked(monkeypatch):
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    pos = _pos(persona=PERSONA_COUNTER_SCALP)
    out = evaluate_addon(pos, mark=102.0, signal_side="long")
    assert out.should_add is False


def test_adopted_swing_treated_same_as_swing(monkeypatch):
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    pos = _pos(persona="ADOPTED_SWING_TREND")
    out = evaluate_addon(pos, mark=102.0, signal_side="long")
    assert out.should_add is True
    assert out.persona == PERSONA_SWING_TREND


# ── R-multiple 트리거 ────────────────────────────────────

def test_r_below_threshold_blocked(monkeypatch):
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    pos = _pos()  # entry=100, isl=98 → 1R = 102
    out = evaluate_addon(pos, mark=101.5, signal_side="long")  # 0.75R
    assert out.should_add is False
    assert "r=" in out.reason


def test_swing_first_leg_at_1r(monkeypatch):
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    pos = _pos(persona=PERSONA_SWING_TREND, pyramid_legs=0)
    out = evaluate_addon(pos, mark=102.0, signal_side="long")  # 1.0R
    assert out.should_add is True
    assert out.leg_index == 1
    assert out.qty == pytest.approx(0.5)  # initial_qty=1.0 × 0.5


def test_swing_second_leg_requires_2r(monkeypatch):
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    pos = _pos(persona=PERSONA_SWING_TREND, pyramid_legs=1, qty=1.5, initial_qty=1.0)
    # 1.5R → 두번째 leg 조건(2R) 미달
    out = evaluate_addon(pos, mark=103.0, signal_side="long")
    assert out.should_add is False
    # 2R 도달
    out2 = evaluate_addon(pos, mark=104.0, signal_side="long")
    assert out2.should_add is True
    assert out2.qty == pytest.approx(0.3)  # 두번째 ratio


def test_swing_max_3_legs(monkeypatch):
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    pos = _pos(persona=PERSONA_SWING_TREND, pyramid_legs=3, qty=2.0, initial_qty=1.0)
    out = evaluate_addon(pos, mark=200.0, signal_side="long")  # 50R
    assert out.should_add is False
    assert out.reason == "max_legs_reached"


def test_scalp_burst_max_1_leg(monkeypatch):
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    pos = _pos(persona=PERSONA_SCALP_BURST, pyramid_legs=0)
    out = evaluate_addon(pos, mark=102.0, signal_side="long")
    assert out.should_add is True
    pos2 = _pos(persona=PERSONA_SCALP_BURST, pyramid_legs=1, qty=1.5)
    out2 = evaluate_addon(pos2, mark=104.0, signal_side="long")
    assert out2.should_add is False
    assert out2.reason == "max_legs_reached"


def test_small_alt_tier_policy_blocks_addon(monkeypatch):
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_POLICY_ADDON_SMALL_ENABLED", raising=False)
    pos = _pos(symbol="DOGEUSDT", persona=PERSONA_SWING_TREND, pyramid_legs=0)
    out = evaluate_addon(pos, mark=102.0, signal_side="long")
    assert out.should_add is False
    assert out.reason == "tier_policy:small_alt:add_partial_disabled"


def test_major_alt_tier_policy_caps_addon_qty(monkeypatch):
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_POLICY_ADDON_MAJOR_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_POLICY_MAX_ADDON_RATIO_MAJOR", "0.35")
    pos = _pos(symbol="ETHUSDT", persona=PERSONA_SWING_TREND, pyramid_legs=0)
    out = evaluate_addon(pos, mark=102.0, signal_side="long")
    assert out.should_add is True
    assert out.qty == pytest.approx(0.35)
    assert "addon_qty_ratio_capped" in out.reason


# ── SL raise ────────────────────────────────────

def test_sl_raised_to_entry_on_addon_long(monkeypatch):
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    pos = _pos(side=PositionSide.LONG, entry=100.0, isl=98.0, stop_loss=99.0)
    out = evaluate_addon(pos, mark=102.0, signal_side="long")
    assert out.should_add is True
    # 현재 SL=99 < entry=100 → raise to 100
    assert out.new_stop_loss == pytest.approx(100.0)


def test_sl_not_lowered_if_already_above_entry_long(monkeypatch):
    """이미 SL 이 entry 위면 raise 무효 (낮추는 일 없음)."""
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    pos = _pos(side=PositionSide.LONG, entry=100.0, isl=98.0, stop_loss=101.0)
    out = evaluate_addon(pos, mark=102.0, signal_side="long")
    # current SL(101) > entry(100) → 유지
    assert out.new_stop_loss == pytest.approx(101.0)


def test_sl_lowered_to_entry_on_addon_short(monkeypatch):
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    pos = _pos(side=PositionSide.SHORT, entry=100.0, isl=102.0, stop_loss=101.0)
    # SHORT R = (entry - mark) / (isl - entry) = (100-98)/(102-100) = 1.0R
    out = evaluate_addon(pos, mark=98.0, signal_side="short")
    assert out.should_add is True
    assert out.new_stop_loss == pytest.approx(100.0)  # entry로 끌어내림


# ── 안전망 ────────────────────────────────────

def test_tp1_already_hit_blocks_addon(monkeypatch):
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    pos = _pos(tp1_hit=True)
    out = evaluate_addon(pos, mark=102.0, signal_side="long")
    assert out.should_add is False
    assert out.reason == "tp1_already_hit"


def test_total_qty_cap_blocks(monkeypatch):
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_ADDON_MAX_TOTAL_QTY_MULT", "1.3")
    # initial=1.0, current qty=1.0, swing leg1 ratio=0.5 → projected=1.5 > 1.3*1.0
    pos = _pos(persona=PERSONA_SWING_TREND, qty=1.0, initial_qty=1.0)
    out = evaluate_addon(pos, mark=102.0, signal_side="long")
    assert out.should_add is False
    assert "total_qty_cap" in out.reason


def test_no_initial_sl_blocks(monkeypatch):
    """initial_stop_loss=None → R 계산 불가 → 차단."""
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    pos = _pos()
    pos.initial_stop_loss = None
    out = evaluate_addon(pos, mark=200.0, signal_side="long")
    assert out.should_add is False
    assert out.reason == "r_unavailable"


def test_default_persona_when_signal_engine_empty(monkeypatch):
    """signal_engine 빈 문자열 → SCALP_BURST 기본 (1 leg 허용)."""
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    pos = _pos(persona="")
    out = evaluate_addon(pos, mark=102.0, signal_side="long")
    assert out.should_add is True
    assert out.persona == PERSONA_SCALP_BURST


def test_unknown_engine_name_maps_to_scalp_burst(monkeypatch):
    """기존 엔진명(TrendPullback 등) → SCALP_BURST 기본."""
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    pos = _pos(persona="TrendPullback")
    out = evaluate_addon(pos, mark=102.0, signal_side="long")
    assert out.should_add is True
    assert out.persona == PERSONA_SCALP_BURST
