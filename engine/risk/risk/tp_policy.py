"""등급 × trade_style 조합별 TP/Trailing 정책.

trade_style = "swing" (Elliott·HTF·FibPullback 등 장기 추세 추격):
| 등급 | TP1 익절 비율 | TP1 후 동작                    | 비고 |
|------|---------------|--------------------------------|------|
| A+   | 30%           | Donchian 20봉 trailing (나머지) | 큰 추세 극대화 |
| A    | 50%           | Donchian 10봉 trailing (나머지) | 균형 + trailing |
| B    | 100%          | 즉시 종료                       | 빠른 회수 |

trade_style = "scalp" (MomentumBurst·Breakdown·VWAP 등 단기 진입):
| 등급 | TP1 익절 비율 | TP1 후 동작              | 비고 |
|------|---------------|--------------------------|------|
| A+   | 50%           | Donchian 5봉 trailing    | 기존 유지 |
| A    | 50%           | TP2 단일 청산 + BE       | 기존 유지 |
| B    | 100%          | 즉시 종료 (욕심 X)        | 기존 유지 |

Trailing 방식:
- Donchian N봉: 직전 N봉 low/high 추종 (SL ratchet)
- swing A+: 20봉 = 1h 기준 약 20시간 — 일봉 단위 눌림까지 허용
- swing A : 10봉 = 1h 기준 약 10시간 — 반일 단위 눌림까지 허용

Refs:
- #84 Donchian Channel — N봉 high/low trailing
- #85 SuperTrend — ATR multiplier trailing
- 자체 정책: memory/feedback_high_return.md
"""

from __future__ import annotations

from dataclasses import dataclass

from engine.decide.grade.grade import GRADE_A, GRADE_A_PLUS, GRADE_B


# trailing 방식
TRAIL_NONE = "none"           # trailing 미적용 (B/A 등급)
TRAIL_DONCHIAN = "donchian"   # 직전 N봉 low/high
TRAIL_ATR = "atr"             # ATR × multiplier


@dataclass(frozen=True)
class TPPolicy:
    tp1_qty_pct: float        # TP1에서 청산할 비율 (0.0~1.0)
    close_at_tp1: bool        # True면 TP1에서 100% 종료 (B 등급)
    move_to_be_at_tp1: bool   # TP1 hit 시 SL을 entry로 이동
    trail_mode: str           # TRAIL_*
    trail_lookback: int       # Donchian 봉 수 또는 ATR multiplier 정수배
    trail_atr_mult: float     # ATR trailing 배수


# ── Scalp 정책 테이블 (기존 유지)
_SCALP_POLICY: dict = {
    GRADE_A_PLUS: TPPolicy(
        tp1_qty_pct=0.5,
        close_at_tp1=False,
        move_to_be_at_tp1=True,
        trail_mode=TRAIL_DONCHIAN,
        trail_lookback=5,
        trail_atr_mult=1.5,
    ),
    GRADE_A: TPPolicy(
        tp1_qty_pct=0.5,
        close_at_tp1=False,
        move_to_be_at_tp1=True,
        trail_mode=TRAIL_NONE,
        trail_lookback=0,
        trail_atr_mult=0.0,
    ),
    GRADE_B: TPPolicy(
        tp1_qty_pct=1.0,
        close_at_tp1=True,
        move_to_be_at_tp1=False,
        trail_mode=TRAIL_NONE,
        trail_lookback=0,
        trail_atr_mult=0.0,
    ),
}

# ── Swing 정책 테이블 (큰 추세 발라먹기)
# A+: TP1에서 30%만 청산 → 나머지 70%는 Donchian 20봉 trailing으로 추세 추격
# A : TP1에서 50% 청산  → 나머지 50%는 Donchian 10봉 trailing
# B : TP1에서 100% 즉시 종료 (등급 B는 스타일 무관 보수적)
_SWING_POLICY: dict = {
    GRADE_A_PLUS: TPPolicy(
        tp1_qty_pct=0.3,          # 30%만 먼저 확정
        close_at_tp1=False,
        move_to_be_at_tp1=True,
        trail_mode=TRAIL_DONCHIAN,
        trail_lookback=20,        # 1h 기준 20시간 — 일봉 단위 눌림 허용
        trail_atr_mult=2.0,
    ),
    GRADE_A: TPPolicy(
        tp1_qty_pct=0.5,
        close_at_tp1=False,
        move_to_be_at_tp1=True,
        trail_mode=TRAIL_DONCHIAN,
        trail_lookback=10,        # 1h 기준 10시간
        trail_atr_mult=1.5,
    ),
    GRADE_B: TPPolicy(
        tp1_qty_pct=1.0,
        close_at_tp1=True,
        move_to_be_at_tp1=False,
        trail_mode=TRAIL_NONE,
        trail_lookback=0,
        trail_atr_mult=0.0,
    ),
}

# 미지정 / fallback
_DEFAULT_POLICY = TPPolicy(
    tp1_qty_pct=0.5,
    close_at_tp1=False,
    move_to_be_at_tp1=True,
    trail_mode=TRAIL_NONE,
    trail_lookback=0,
    trail_atr_mult=0.0,
)


def resolve_tp_policy(grade: str, trade_style: str = "scalp") -> TPPolicy:
    """등급 + trade_style → TPPolicy.

    swing/**day** 스타일은 더 긴 trailing lookback으로 추세를 최대한 추격(조기절단 방지).
    scalp 스타일은 빠른 회수 우선.
    TF_STYLE_SR_REDESIGN(2026-06-14): DAY tier(240min hold) live 유입 — scalp 0.5R 트레일은 day
    보유시간 대비 조기절단 위험(대표님 핵심불만) → day 는 swing 측(긴 trail) 사용. partial(lock-half)은
    별도(position_monitor: day→scalp 0.50).
    """
    table = _SWING_POLICY if trade_style in ("swing", "day") else _SCALP_POLICY
    return table.get(grade, _DEFAULT_POLICY)


def compute_donchian_trail_long(
    recent_lows: list,
    current_sl: float,
    lookback: int,
) -> float:
    """Long trailing SL: max(current_sl, min(recent_lows[-lookback:]))."""
    if not recent_lows or lookback <= 0:
        return current_sl
    window = recent_lows[-lookback:]
    if not window:
        return current_sl
    candidate = min(window)  # 최근 N봉 중 최저 (가까운 SL)
    return max(current_sl, candidate)


def compute_donchian_trail_short(
    recent_highs: list,
    current_sl: float,
    lookback: int,
) -> float:
    """Short trailing SL: min(current_sl, max(recent_highs[-lookback:]))."""
    if not recent_highs or lookback <= 0:
        return current_sl
    window = recent_highs[-lookback:]
    if not window:
        return current_sl
    candidate = max(window)
    return min(current_sl, candidate)
