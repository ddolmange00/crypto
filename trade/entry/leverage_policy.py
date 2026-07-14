"""레버리지 정책 (memory/feedback_high_return.md 정책 구현).

(grade, style, symbol) → leverage 매핑.

| 스타일  | A+   | A   | B   | C(scout) |
|---------|------|-----|-----|----------|
| scalp   | 10x  | 7x  | 5x  | 4x  | (BTC 기준)
| day     | 8x   | 6x  | 4x  | 3x  | (BTC 기준, scalp↔swing 보간 잠정값 — TBD-data P5 cohort)
| swing   | 5x   | 4x  | 3x  | 2x  | (BTC 기준)

심볼 계수:
- BTCUSDT: 1.0
- ETHUSDT: 0.8 (변동성 큰 만큼 보수)
- SOLUSDT: 0.6
- XRPUSDT: 0.6

최종 레버리지:
  raw = round(BTC_lev × symbol_factor)
  BTC   → clamp [1, settings.max_leverage]
  알트  → clamp [1, min(settings.max_leverage, ALT_CAP)]
  ALT_CAP default **5** (대표님 2026-07-14: 알트 전부 5x 상한; env CRYPTO_ALT_LEVERAGE_MAX)

Ref: 자체 정책 (memory feedback_high_return.md, 2026-05-16) · 알트 cap 2026-07-14
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from .grade import GRADE_A, GRADE_A_PLUS, GRADE_B, GRADE_C


# 스타일 × 등급 → BTC 기준 레버리지
# ⚠️ TF_STYLE_SR_REDESIGN P1: ("day", grade) 행 = scalp↔swing 보간 잠정값(A+8/A6/B4). 0-A 준수 —
#    직관 아닌 인접 두 행의 산술 보간이며, day 스타일이 live 에 유입되는 P2 owner 전환 전까지 dormant.
#    정확값은 P5 reconstructor net-R cohort(n≥30 forward/OOS) 도출 예정(TBD-data).
# S4 (전략층, 2026-07-03): C(scout) 행 정식화 — P1a(C=차단→scout 0.25× 진입) 이후 C 가 unknown
#    1x 폴백으로 떨어지던 과축소 해소. 값 = 기존 사다리 단간 감쇠비의 산술 연장(quant 검수 재계산:
#    6단간비 평균 0.7302 — B×r 반올림 결과는 r∈[0.70,0.80) 전 구간에서 4/3/2 로 동일=강건):
#    scalp 5→4 / day 4→3 / swing 3→2. 직관 신설 아님. risk 는 E6 이후 scout 탐사 캡(executor _SCOUT_SIZE_MULT 0.25×)이 주채널이고
#    leverage 는 margin/notional 축 — notional 은 IMP-225 절대캡(0.50E)이 구 대비 최대 2×로 절단
#    (quant 검수 §7 정량). margin-of-safety: B 행 미만 보수 유지. 정밀값은 Stage-2 scout cohort 대상.
_LEVERAGE_TABLE: dict = {
    ("scalp", GRADE_A_PLUS): 10,
    ("scalp", GRADE_A):       7,
    ("scalp", GRADE_B):       5,
    ("scalp", GRADE_C):       4,   # S4 (B×0.72 연장)
    ("day",   GRADE_A_PLUS):  8,   # TBD-data (scalp10↔swing5 보간)
    ("day",   GRADE_A):       6,   # TBD-data (scalp7↔swing4 보간)
    ("day",   GRADE_B):       4,   # TBD-data (scalp5↔swing3 보간)
    ("day",   GRADE_C):       3,   # S4 (B×0.72 연장)
    ("swing", GRADE_A_PLUS):  5,
    ("swing", GRADE_A):       4,
    ("swing", GRADE_B):       3,
    ("swing", GRADE_C):       2,   # S4 (B×0.72 연장)
}

# 심볼별 변동성 계수 (BTC=1.0 기준) — 사다리 상대 비율용.
# 알트 **절대 상한**은 factor가 아니라 `_alt_leverage_cap()` (default 5).
_SYMBOL_FACTOR: dict = {
    "BTCUSDT": 1.0,
    "ETHUSDT": 0.8,
    "SOLUSDT": 0.6,
    "XRPUSDT": 0.6,
}
_DEFAULT_SYMBOL_FACTOR = 0.5   # 알려지지 않은 심볼은 가장 보수

# 대표님 2026-07-14: 알트 전부 5x 상한 (개인 관행 알트~10x 대비 보수 절반 · BTC는 settings.max_leverage).
_ALT_LEVERAGE_CAP_DEFAULT = 5


def _alt_leverage_cap() -> int:
    """non-BTC hard ceiling. env CRYPTO_ALT_LEVERAGE_MAX (default 5). ≤0 → default."""
    raw = os.getenv("CRYPTO_ALT_LEVERAGE_MAX")
    if raw is None or str(raw).strip() == "":
        return _ALT_LEVERAGE_CAP_DEFAULT
    try:
        v = int(float(raw))
    except (TypeError, ValueError):
        return _ALT_LEVERAGE_CAP_DEFAULT
    return v if v > 0 else _ALT_LEVERAGE_CAP_DEFAULT


def _is_btc_symbol(symbol: str) -> bool:
    return str(symbol or "").upper() in ("BTCUSDT", "BTCUSD", "BTC")


def _effective_cap(symbol: str, max_leverage: int) -> int:
    """BTC = settings.max_leverage only · 알트 = min(max_leverage, ALT_CAP)."""
    cap = max(1, int(max_leverage))
    if _is_btc_symbol(symbol):
        return cap
    return max(1, min(cap, _alt_leverage_cap()))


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
        grade: GRADE_A_PLUS / GRADE_A / GRADE_B / GRADE_C — S4: C(scout) 행 정식화.
            (구 "C는 진입 차단" docstring 은 P1a(2026-06-29) scout 진입 전환 이후 stale — 교정.)
        style: "scalp" / "day" / "swing"
        symbol: "BTCUSDT" 등
        max_leverage: settings.max_leverage 절대 상한 (BTC). 알트는 추가로 ALT_CAP.

    Returns:
        LeverageDecision (leverage는 1~effective_cap 범위)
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
    eff_cap = _effective_cap(symbol, max_leverage)
    leverage = max(1, min(raw, eff_cap))
    alt_note = ""
    if not _is_btc_symbol(symbol) and raw > eff_cap:
        alt_note = f", alt_cap={eff_cap}"
    return LeverageDecision(
        leverage=leverage,
        base_leverage=base,
        symbol_factor=factor,
        reason=(
            f"{grade} {style} {symbol} → base {base}x × {factor:.1f} "
            f"= {leverage}x (cap {eff_cap}x{alt_note})"
        ),
    )
