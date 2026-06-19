"""레버리지 정책 (memory/feedback_high_return.md 정책 구현).

(grade, style, symbol) → leverage 매핑.

| 스타일  | A+   | A   | B   |
|---------|------|-----|-----|
| scalp   | 10x  | 7x  | 5x  | (BTC 기준)
| day     | 8x   | 6x  | 4x  | (BTC 기준, scalp↔swing 보간 잠정값 — TBD-data P5 cohort)
| swing   | 5x   | 4x  | 3x  | (BTC 기준)

심볼 계수:
- BTCUSDT: 1.0
- ETHUSDT: 0.8 (변동성 큰 만큼 보수)
- SOLUSDT: 0.6
- XRPUSDT: 0.6

최종 레버리지 = round(BTC_lev × symbol_factor), 최소 1, 최대 settings.max_leverage.

Ref: 자체 정책 (memory feedback_high_return.md, 2026-05-16)
"""

from __future__ import annotations

from dataclasses import dataclass

from engine.decide.grade.grade import GRADE_A, GRADE_A_PLUS, GRADE_B


# 스타일 × 등급 → BTC 기준 레버리지
# ⚠️ TF_STYLE_SR_REDESIGN P1: ("day", grade) 행 = scalp↔swing 보간 잠정값(A+8/A6/B4). 0-A 준수 —
#    직관 아닌 인접 두 행의 산술 보간이며, day 스타일이 live 에 유입되는 P2 owner 전환 전까지 dormant.
#    정확값은 P5 reconstructor net-R cohort(n≥30 forward/OOS) 도출 예정(TBD-data).
_LEVERAGE_TABLE: dict = {
    ("scalp", GRADE_A_PLUS): 10,
    ("scalp", GRADE_A):       7,
    ("scalp", GRADE_B):       5,
    ("day",   GRADE_A_PLUS):  8,   # TBD-data (scalp10↔swing5 보간)
    ("day",   GRADE_A):       6,   # TBD-data (scalp7↔swing4 보간)
    ("day",   GRADE_B):       4,   # TBD-data (scalp5↔swing3 보간)
    ("swing", GRADE_A_PLUS):  5,
    ("swing", GRADE_A):       4,
    ("swing", GRADE_B):       3,
}

# 심볼별 변동성 계수 (BTC=1.0 기준)
_SYMBOL_FACTOR: dict = {
    "BTCUSDT": 1.0,
    "ETHUSDT": 0.8,
    "SOLUSDT": 0.6,
    "XRPUSDT": 0.6,
}
_DEFAULT_SYMBOL_FACTOR = 0.5   # 알려지지 않은 심볼은 가장 보수


@dataclass(frozen=True)
class LeverageDecision:
    leverage: int             # 최종 적용할 정수 레버리지
    base_leverage: int        # BTC 기준 표 값
    symbol_factor: float
    reason: str               # "A+ swing BTC → 5x"


def resolve_leverage(
    grade: str,
    style: str,
    symbol: str,
    max_leverage: int,
) -> LeverageDecision:
    """등급/스타일/심볼/상한 → 최종 레버리지.

    Args:
        grade: GRADE_A_PLUS / GRADE_A / GRADE_B (C는 진입 차단되므로 호출되지 않음)
        style: "scalp" / "day" / "swing"
        symbol: "BTCUSDT" 등
        max_leverage: settings.max_leverage 절대 상한

    Returns:
        LeverageDecision (leverage는 1~max_leverage 범위)
    """
    base = _LEVERAGE_TABLE.get((style, grade))
    if base is None:
        # 알 수 없는 등급/스타일 — 최보수 1x
        return LeverageDecision(
            leverage=1,
            base_leverage=1,
            symbol_factor=1.0,
            reason=f"unknown ({grade}, {style}) → 1x fallback",
        )

    factor = _SYMBOL_FACTOR.get(symbol, _DEFAULT_SYMBOL_FACTOR)
    raw = round(base * factor)
    leverage = max(1, min(raw, max_leverage))
    return LeverageDecision(
        leverage=leverage,
        base_leverage=base,
        symbol_factor=factor,
        reason=f"{grade} {style} {symbol} → base {base}x × {factor:.1f} = {leverage}x (cap {max_leverage}x)",
    )
