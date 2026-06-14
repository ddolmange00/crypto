"""leverage_policy.py + grade.py 단위 테스트.

memory/feedback_high_return.md 정책 검증.
"""

from __future__ import annotations

from engine.risk.leverage_policy import resolve_leverage
from engine.signal.grade import (
    GRADE_A,
    GRADE_A_PLUS,
    GRADE_B,
    GRADE_C,
    classify_grade,
    grade_resolves_to_style,
)


# ── grade classifier ──────────────────────────────────────────────────────

def test_grade_a_plus_at_80():
    g = classify_grade(80)
    assert g.grade == GRADE_A_PLUS
    assert g.allow_entry is True


def test_grade_a_plus_above_80():
    assert classify_grade(95).grade == GRADE_A_PLUS


def test_grade_a_at_70():
    g = classify_grade(70)
    assert g.grade == GRADE_A
    assert g.allow_entry is True


def test_grade_a_just_below_a_plus():
    assert classify_grade(79).grade == GRADE_A


def test_grade_b_at_60():
    g = classify_grade(60)
    assert g.grade == GRADE_B
    assert g.allow_entry is True


def test_grade_c_below_60():
    g = classify_grade(59)
    assert g.grade == GRADE_C
    assert g.allow_entry is False


def test_entry_score_min_is_absolute_floor():
    g = classify_grade(72, entry_score_min=75)
    assert g.grade == GRADE_C
    assert g.allow_entry is False


def test_grade_c_zero_or_negative():
    assert classify_grade(0).grade == GRADE_C
    assert classify_grade(-10).grade == GRADE_C


# ── grade → style ─────────────────────────────────────────────────────────

def test_a_plus_resolves_to_swing():
    assert grade_resolves_to_style(GRADE_A_PLUS, None) == "swing"


def test_a_resolves_to_swing():
    assert grade_resolves_to_style(GRADE_A, None) == "swing"


def test_b_resolves_to_scalp():
    assert grade_resolves_to_style(GRADE_B, None) == "scalp"


def test_explicit_scalp_overrides_grade():
    """시그널이 scalp로 명시되면 등급 무관하게 scalp."""
    assert grade_resolves_to_style(GRADE_A_PLUS, "scalp") == "scalp"
    assert grade_resolves_to_style(GRADE_A, "scalp") == "scalp"


def test_explicit_swing_with_b_grade():
    """B 등급은 swing 시그널이라도 scalp로 (정책: B는 짧은 청산)."""
    # 현재 구현: signal_trade_style != "scalp" 이면 등급에 따름
    # B + swing 입력 → grade가 swing이 아니므로 scalp 반환
    assert grade_resolves_to_style(GRADE_B, "swing") == "scalp"


# ── leverage policy ───────────────────────────────────────────────────────

def test_btc_scalp_a_plus_is_10x():
    d = resolve_leverage(GRADE_A_PLUS, "scalp", "BTCUSDT", max_leverage=10)
    assert d.leverage == 10


def test_btc_scalp_a_is_7x():
    assert resolve_leverage(GRADE_A, "scalp", "BTCUSDT", 10).leverage == 7


def test_btc_scalp_b_is_5x():
    assert resolve_leverage(GRADE_B, "scalp", "BTCUSDT", 10).leverage == 5


# ── day (TF_STYLE_SR_REDESIGN P1, scalp↔swing 보간 잠정값 A+8/A6/B4) ──
def test_btc_day_a_plus_is_8x():
    assert resolve_leverage(GRADE_A_PLUS, "day", "BTCUSDT", 10).leverage == 8


def test_btc_day_a_is_6x():
    assert resolve_leverage(GRADE_A, "day", "BTCUSDT", 10).leverage == 6


def test_btc_day_b_is_4x():
    assert resolve_leverage(GRADE_B, "day", "BTCUSDT", 10).leverage == 4


def test_day_between_scalp_and_swing():
    """day 레버리지는 scalp 와 swing 사이(보간) — 단조성 검증."""
    for g in (GRADE_A_PLUS, GRADE_A, GRADE_B):
        sc = resolve_leverage(g, "scalp", "BTCUSDT", 100).base_leverage
        dy = resolve_leverage(g, "day", "BTCUSDT", 100).base_leverage
        sw = resolve_leverage(g, "swing", "BTCUSDT", 100).base_leverage
        assert sc > dy > sw, f"{g}: scalp {sc} > day {dy} > swing {sw} 위반"


def test_btc_swing_a_plus_is_5x():
    assert resolve_leverage(GRADE_A_PLUS, "swing", "BTCUSDT", 10).leverage == 5


def test_btc_swing_a_is_4x():
    assert resolve_leverage(GRADE_A, "swing", "BTCUSDT", 10).leverage == 4


def test_btc_swing_b_is_3x():
    assert resolve_leverage(GRADE_B, "swing", "BTCUSDT", 10).leverage == 3


def test_eth_factor_0_8():
    """ETH = BTC × 0.8. A+ scalp → 10 × 0.8 = 8x."""
    d = resolve_leverage(GRADE_A_PLUS, "scalp", "ETHUSDT", 10)
    assert d.leverage == 8


def test_eth_swing_a_plus():
    """5 × 0.8 = 4x."""
    assert resolve_leverage(GRADE_A_PLUS, "swing", "ETHUSDT", 10).leverage == 4


def test_sol_factor_0_6():
    """SOL = BTC × 0.6. A+ scalp → round(10 × 0.6) = 6x."""
    assert resolve_leverage(GRADE_A_PLUS, "scalp", "SOLUSDT", 10).leverage == 6


def test_xrp_factor_0_6():
    assert resolve_leverage(GRADE_A_PLUS, "scalp", "XRPUSDT", 10).leverage == 6


def test_unknown_symbol_uses_conservative_default():
    """알려지지 않은 심볼은 0.5 계수. 10 × 0.5 = 5x."""
    d = resolve_leverage(GRADE_A_PLUS, "scalp", "UNKNOWNUSDT", 10)
    assert d.leverage == 5
    assert d.symbol_factor == 0.5


def test_max_leverage_cap_enforced():
    """settings max_leverage가 4면 BTC A+ scalp(10x)도 4로 cap."""
    d = resolve_leverage(GRADE_A_PLUS, "scalp", "BTCUSDT", max_leverage=4)
    assert d.leverage == 4


def test_min_leverage_is_1():
    """심볼 계수가 매우 작아도 최소 1x."""
    # 가상의 (style, grade) 조합 중 base가 1로 작아질 케이스는 없으나,
    # 알려지지 않은 등급 fallback은 1x.
    d = resolve_leverage("UNKNOWN", "scalp", "BTCUSDT", 10)
    assert d.leverage == 1


def test_decision_includes_reason():
    d = resolve_leverage(GRADE_A_PLUS, "swing", "BTCUSDT", 10)
    assert "A+" in d.reason
    assert "swing" in d.reason
    assert "BTCUSDT" in d.reason
    assert "5x" in d.reason
