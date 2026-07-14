"""leverage_policy.py + grade.py 단위 테스트.

memory/feedback_high_return.md 정책 검증.
"""

from __future__ import annotations

from trade.entry.leverage_policy import resolve_leverage
from trade.entry.grade import (
    GRADE_A,
    GRADE_A_PLUS,
    GRADE_B,
    GRADE_C,
    classify_grade,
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


def test_grade_c_below_cutoff_is_scout():
    # P1a(2026-06-29): cutoff 미만 = scout 진입(구 차단 폐기). 방향-편향 score 절대차단=directional veto(도리#1)
    # 였음 → 모든 등급 allow_entry=True, 등급=사이즈 tier. -EV(RR<1)·risk 가 별도 하드차단.
    g = classify_grade(59)
    assert g.grade == GRADE_C
    assert g.allow_entry is True


def test_entry_score_min_is_grade_boundary_not_absolute_floor():
    # P1a: entry_score_min 은 더이상 절대 진입차단이 아님 — B/scout 경계(사이즈 tier). 진입은 scout 로 허용.
    g = classify_grade(72, entry_score_min=75)
    assert g.grade == GRADE_C
    assert g.allow_entry is True


def test_grade_c_zero_or_negative():
    assert classify_grade(0).grade == GRADE_C
    assert classify_grade(-10).grade == GRADE_C


# ── grade → style ─────────────────────────────────────────────────────────
# TF_STYLE_SR_REDESIGN(2026-06-14): grade_resolves_to_style(구식 collapse) 폐기·삭제.
# style 은 신호엔진 소유(resolve_trade_style, test_trade_style_policy.py), grade 는 leverage 만(직교).
# 이 섹션의 collapse 단위테스트(A+/A→swing·B→scalp·scalp-override)는 제거됨(함수 부재).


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


def test_eth_factor_0_8_then_alt_cap_5():
    """ETH = BTC × 0.8 → raw 8, 알트 상한 5 → 5x (대표님 2026-07-14)."""
    d = resolve_leverage(GRADE_A_PLUS, "scalp", "ETHUSDT", 10)
    assert d.leverage == 5
    assert d.symbol_factor == 0.8
    assert "alt_cap" in d.reason


def test_eth_swing_a_plus():
    """5 × 0.8 = 4x (alt_cap 5 미만 → 그대로)."""
    assert resolve_leverage(GRADE_A_PLUS, "swing", "ETHUSDT", 10).leverage == 4


def test_sol_factor_0_6_then_alt_cap_5():
    """SOL raw round(10×0.6)=6 → alt_cap 5."""
    assert resolve_leverage(GRADE_A_PLUS, "scalp", "SOLUSDT", 10).leverage == 5


def test_xrp_alt_cap_5():
    assert resolve_leverage(GRADE_A_PLUS, "scalp", "XRPUSDT", 10).leverage == 5


def test_unknown_symbol_uses_conservative_default():
    """알려지지 않은 심볼은 0.5 계수. 10 × 0.5 = 5x (alt_cap 경계)."""
    d = resolve_leverage(GRADE_A_PLUS, "scalp", "UNKNOWNUSDT", 10)
    assert d.leverage == 5
    assert d.symbol_factor == 0.5


def test_alt_cap_env_override(monkeypatch):
    """CRYPTO_ALT_LEVERAGE_MAX 로 알트 상한 조정 (rollback/튜닝)."""
    monkeypatch.setenv("CRYPTO_ALT_LEVERAGE_MAX", "3")
    assert resolve_leverage(GRADE_A_PLUS, "scalp", "ETHUSDT", 10).leverage == 3
    # BTC 는 alt_cap 무관
    assert resolve_leverage(GRADE_A_PLUS, "scalp", "BTCUSDT", 10).leverage == 10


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


# ── S4 (전략층 §5.6-7): C(scout) 행 정식화 — 구 unknown 1x 폴백 과축소 해소 ────────
def test_grade_c_rows_formalized_btc():
    """C 행 = 기존 사다리 감쇠비(B×0.72 반올림) 연장: scalp 4 / day 3 / swing 2."""
    from trade.entry.leverage_policy import resolve_leverage
    assert resolve_leverage("C", "scalp", "BTCUSDT", 20).leverage == 4
    assert resolve_leverage("C", "day", "BTCUSDT", 20).leverage == 3
    assert resolve_leverage("C", "swing", "BTCUSDT", 20).leverage == 2


def test_grade_c_symbol_factor_and_cap():
    from trade.entry.leverage_policy import resolve_leverage
    d = resolve_leverage("C", "scalp", "ETHUSDT", 20)   # 4 × 0.8 = 3.2 → 3
    assert d.leverage == 3
    assert resolve_leverage("C", "scalp", "BTCUSDT", 2).leverage == 2   # max cap


def test_unknown_grade_still_falls_back_1x():
    """C 행 추가 후에도 진짜 unknown 은 최보수 1x 폴백 유지."""
    from trade.entry.leverage_policy import resolve_leverage
    d = resolve_leverage("Z", "scalp", "BTCUSDT", 20)
    assert d.leverage == 1 and "fallback" in d.reason
