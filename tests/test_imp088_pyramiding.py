"""IMP-088 — Persona-aware Add-on / Pyramiding 단위 테스트."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from trade.execute.base import Position, PositionSide
from trade.manage.persona_classifier import (
    PERSONA_COUNTER_SCALP,
    PERSONA_SCALP_BURST,
    PERSONA_SCALP_REVERT,
    PERSONA_SWING_TREND,
)
from trade.manage.pyramiding_engine import AddonDecision, evaluate_addon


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
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "0")  # default ON(2026-07-09) → 명시 OFF 로 disabled 검증
    pos = _pos()
    out = evaluate_addon(pos, mark=102.0, signal_side="long")  # 2R 도달
    assert out.should_add is False
    assert out.reason == "disabled"


def test_default_on_2026_07_09(monkeypatch):
    """대표님 2026-07-09 활성: env 미설정 → default ON(is_addon_enabled True)."""
    from trade.manage.pyramiding_engine import is_addon_enabled
    monkeypatch.delenv("CRYPTO_ADDON_ENABLED", raising=False)
    assert is_addon_enabled() is True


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


# ── slice3(2026-07-13): conviction 게이트 (진짜 추세에만 add — 위험 감소) ──

def test_conviction_gate_blocks_low(monkeypatch):
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    pos = _pos(persona=PERSONA_SWING_TREND, pyramid_legs=0)
    # 다른 게이트 통과(1.0R)해도 conviction<θ(0.30) 이면 add 차단
    out = evaluate_addon(pos, mark=102.0, signal_side="long", conviction=0.1)
    assert out.should_add is False
    assert "conviction_low" in out.reason


def test_conviction_gate_passes_high(monkeypatch):
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    pos = _pos(persona=PERSONA_SWING_TREND, pyramid_legs=0)
    out = evaluate_addon(pos, mark=102.0, signal_side="long", conviction=0.5)
    assert out.should_add is True                     # 높은 conviction → 기존대로 add


def test_conviction_none_backward_compat(monkeypatch):
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    pos = _pos(persona=PERSONA_SWING_TREND, pyramid_legs=0)
    out = evaluate_addon(pos, mark=102.0, signal_side="long")  # conviction 미제공
    assert out.should_add is True                     # 하위호환(조야한 trend_aligned 만)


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


# ── 대표님 4조건 게이트 (2026-07-08) ────────────────────────────────

def test_news_adverse_blocks(monkeypatch):
    """뉴스 악재 → 차단(대표님: 악재면 차단만)."""
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    out = evaluate_addon(_pos(), mark=102.0, signal_side="long", news_adverse=True)
    assert out.should_add is False and out.reason == "news_adverse"


def test_trend_unhealthy_blocks(monkeypatch):
    """추세건강 미충족(trend_aligned=False) → 차단."""
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    out = evaluate_addon(_pos(), mark=102.0, signal_side="long", trend_aligned=False)
    assert out.should_add is False and out.reason == "trend_unhealthy"


def test_rebound_unconfirmed_blocks(monkeypatch):
    """반등 미확인(rebound_confirmed=False) → 차단."""
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    out = evaluate_addon(_pos(), mark=102.0, signal_side="long", rebound_confirmed=False)
    assert out.should_add is False and out.reason == "rebound_unconfirmed"


def test_gates_pass_allows_add(monkeypatch):
    """4조건 통과(trend True·news False·rebound True) + R 충족 → add."""
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    out = evaluate_addon(_pos(), mark=102.0, signal_side="long",
                         trend_aligned=True, news_adverse=False, rebound_confirmed=True)
    assert out.should_add is True


def test_gates_default_backward_compat(monkeypatch):
    """게이트 미지정(default None/False) → 기존 거동과 동일(하위호환·scan 재발화 rebound 면제)."""
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    a = evaluate_addon(_pos(), mark=102.0, signal_side="long")
    b = evaluate_addon(_pos(), mark=102.0, signal_side="long",
                       trend_aligned=None, news_adverse=False, rebound_confirmed=None)
    assert a.should_add == b.should_add is True


# ── is_rebound_confirmed (살짝 꺾였다 반등확인, 재사용 조합) ──────────────

def _hammer_candles():
    _C = type("C", (), {})
    rows = [(101, 101.5, 100.5, 101.0), (100.8, 101.0, 100.5, 100.7), (100.5, 100.65, 99.0, 100.6)]
    out = []
    for o, h, l, c in rows:
        x = _C(); x.open = o; x.high = h; x.low = l; x.close = c; out.append(x)
    return out


def _ascending_bull_candles():
    _C = type("C", (), {})
    rows = [(100, 101, 100, 101), (101, 102, 101, 102), (102, 103, 102, 103)]  # 패턴 없음
    out = []
    for o, h, l, c in rows:
        x = _C(); x.open = o; x.high = h; x.low = l; x.close = c; out.append(x)
    return out


def test_rebound_confirmed_pullback_plus_reversal():
    from trade.manage.pyramiding_engine import is_rebound_confirmed
    pos = _pos()  # long entry100 isl98(risk2); mark102 → cur_r 1.0
    pos.max_favorable_r = 1.5  # retrace = 1.5-1.0 = 0.5 ∈ [0.2,1.0] + 해머 → True
    assert is_rebound_confirmed(pos, mark=102.0, candles=_hammer_candles()) is True


def test_rebound_false_at_new_high():
    from trade.manage.pyramiding_engine import is_rebound_confirmed
    pos = _pos(); pos.max_favorable_r = 1.0  # retrace 0 < 0.2 → 되돌림 없음
    assert is_rebound_confirmed(pos, mark=102.0, candles=_hammer_candles()) is False


def test_rebound_false_too_deep():
    from trade.manage.pyramiding_engine import is_rebound_confirmed
    pos = _pos(); pos.max_favorable_r = 3.0  # retrace 2.0 > 1.0 → 추세훼손
    assert is_rebound_confirmed(pos, mark=102.0, candles=_hammer_candles()) is False


def test_rebound_false_no_reversal_candle():
    from trade.manage.pyramiding_engine import is_rebound_confirmed
    pos = _pos(); pos.max_favorable_r = 1.5  # retrace in band이나 반등캔들 없음
    assert is_rebound_confirmed(pos, mark=102.0, candles=_ascending_bull_candles()) is False


def test_rebound_false_no_peak():
    from trade.manage.pyramiding_engine import is_rebound_confirmed
    pos = _pos()  # max_favorable_r 미설정 → None → False
    assert is_rebound_confirmed(pos, mark=102.0, candles=_hammer_candles()) is False


def test_rebound_confirmed_short_bearish_reversal():
    """F3(2-lens 보완): short 반등확인 대칭 — 되돌림 후 bearish 반전캔들(슈팅스타) → True."""
    from trade.manage.pyramiding_engine import is_rebound_confirmed
    pos = _pos(side=PositionSide.SHORT, entry=100.0, isl=102.0)  # short risk 2
    pos.max_favorable_r = 1.0  # peak 1.0; mark 99 → cur 0.5 → retrace 0.5 ∈ [0.2,1.0]
    _C = type("C", (), {})

    def _c(o, h, l, cl):
        x = _C(); x.open = o; x.high = h; x.low = l; x.close = cl; return x
    # 마지막 봉 = 슈팅스타: 긴 위꼬리 + 작은 몸통 + 미미한 아래꼬리 (bearish 반전)
    candles = [_c(99.5, 99.6, 99.4, 99.5), _c(99.7, 99.8, 99.6, 99.7),
               _c(99.95, 101.0, 99.88, 99.90)]
    assert is_rebound_confirmed(pos, mark=99.0, candles=candles) is True


# ── §8 결정14(2026-07-14): conviction 이 누적 heat 캡을 조임(subtractive) ──

def test_conviction_tightens_total_cap_blocks_weak(monkeypatch):
    """leg2(projected 1.8): 약한 conviction(0.30)→eff cap 1.5<1.8 차단, 강한(1.0)→eff 2.0 허용.
    conviction 만 다르고 나머지 동일 = 캡의 conviction 연속 조절 격리 검증."""
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_ADDON_MAX_TOTAL_QTY_MULT", raising=False)  # default 2.0
    # floor = 검증상수 0.5 (env 없음, 단일 경로)
    # swing leg2: pyramid_legs=1, qty=1.5, initial=1.0, ratio=0.3 → projected=1.8
    pos = _pos(persona=PERSONA_SWING_TREND, pyramid_legs=1, qty=1.5, initial_qty=1.0)
    weak = evaluate_addon(pos, mark=104.0, signal_side="long", conviction=0.30)  # 2R + gate 통과
    assert weak.should_add is False
    assert "total_qty_cap" in weak.reason                # eff cap 1.5 → 1.8 초과 차단
    strong = evaluate_addon(pos, mark=104.0, signal_side="long", conviction=1.0)
    assert strong.should_add is True                     # eff cap 2.0 → 1.8 허용


def test_conviction_none_uses_static_cap(monkeypatch):
    """conviction 미제공 → 정적 캡(2.0) 그대로 = 하위호환(조임 없음)."""
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_ADDON_MAX_TOTAL_QTY_MULT", raising=False)
    pos = _pos(persona=PERSONA_SWING_TREND, pyramid_legs=1, qty=1.5, initial_qty=1.0)
    out = evaluate_addon(pos, mark=104.0, signal_side="long")  # conviction 없음
    assert out.should_add is True                        # 정적 2.0 → 1.8 허용


def test_conviction_cap_floor_env_tunable(monkeypatch):
    """조임 강도(floor)는 env 로 섀도우 튜닝 가능. floor=1.0(no-조임)이면 정적 캡 2.0 → leg2(1.8) 허용."""
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_ADDON_MAX_TOTAL_QTY_MULT", raising=False)
    monkeypatch.setenv("CRYPTO_MANAGE_HEAT_CAP_CONVICTION_FLOOR", "1.0")  # 조임 강도 = 최소(env 튜닝)
    pos = _pos(persona=PERSONA_SWING_TREND, pyramid_legs=1, qty=1.5, initial_qty=1.0)
    out = evaluate_addon(pos, mark=104.0, signal_side="long", conviction=0.30)
    assert out.should_add is True                        # floor=1.0 → eff 2.0 → 1.8 허용(강도 튜닝 반영)


def test_conviction_cap_never_exceeds_static(monkeypatch):
    """conviction=1.0 이어도 eff cap 은 정적 캡을 초과 안 함(천장 불변) — projected>정적이면 여전히 차단."""
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_ADDON_MAX_TOTAL_QTY_MULT", "1.3")  # 타이트 정적 캡
    # leg1 projected=1.5 > 1.3(정적) — conviction 최대여도 정적 초과 불가 → 차단
    pos = _pos(persona=PERSONA_SWING_TREND, pyramid_legs=0, qty=1.0, initial_qty=1.0)
    out = evaluate_addon(pos, mark=102.0, signal_side="long", conviction=1.0)
    assert out.should_add is False
    assert "total_qty_cap" in out.reason


# ── B-PYR residual: 표시 SSOT (R-트리거, 스윙전용 거짓말 제거) ────────────

def test_next_addon_r_trigger_persona_steps(monkeypatch):
    from trade.manage.pyramiding_engine import next_addon_r_trigger
    pos = _pos(persona=PERSONA_SWING_TREND, pyramid_legs=0)
    assert next_addon_r_trigger(pos) == pytest.approx(1.0)
    pos.pyramid_legs = 1
    assert next_addon_r_trigger(pos) == pytest.approx(2.0)
    pos.pyramid_legs = 3
    assert next_addon_r_trigger(pos) is None


def test_describe_addon_status_uses_r_not_percent(monkeypatch):
    """구 commands_state '+1.0% 도달' 거짓말 금지 — R + 반등확인 문구."""
    from trade.manage.pyramiding_engine import describe_addon_status
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    pos = _pos(persona=PERSONA_SWING_TREND, entry=100.0, isl=98.0)
    line = describe_addon_status(pos, mark=101.0, cur_pct=1.0)
    assert "≥1.0R" in line or "≥1.0" in line
    assert "반등" in line
    assert "% 도달" not in line
    assert "스윙 승격 후" not in line


def test_describe_addon_status_scalp_persona_not_swing_gated(monkeypatch):
    """SCALP_BURST 도 추매 표시 가능 — '스윙 승격 후 활성' 거짓말 금지."""
    from trade.manage.pyramiding_engine import describe_addon_status
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    pos = _pos(persona=PERSONA_SCALP_BURST, entry=100.0, isl=98.0)
    line = describe_addon_status(pos, mark=101.0)
    assert "1/" in line or "1차" in line
    assert "스윙 승격 후" not in line
    assert "미설정" not in line


def test_describe_addon_status_disabled(monkeypatch):
    from trade.manage.pyramiding_engine import describe_addon_status
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "0")
    line = describe_addon_status(_pos(), mark=102.0)
    assert "미설정" in line
