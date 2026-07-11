"""trade/levels/targets.py — TP/청산깊이 계층: tp_policy + exit_depth 통합 (Wave1 S5 2026-07-11).

구 `engine/risk/risk/tp_policy.py` + `engine/observe/analysis/exit_depth.py` 에서
**로직 무변경 이동**(도리 B — 구파일 2종 삭제). 함수 시그니처·수식·임계·분기 전량 보존.

⚠️ H-1 (research §0 CONFIRMED): tp_policy 의 **라이브 소비자는 백테 simulator 뿐**이다.
position_monitor(라이브 관리)는 `settings.scalp/swing_tp1_qty_pct` 를 직접 사용하며 grade×style TP1
차등·Donchian 트레일은 백테에만 존재 → 백테-라이브 발산. position_monitor 라이브 배선 판정은
Wave 3(06_manage) 슬라이스 소관(백서 §1.7 "position_monitor 소비" 서술은 반증됨).

══════════════════════════════════════════════════════════════════════════════
SECTION 1 — tp_policy (등급 × trade_style 조합별 TP/Trailing 정책)
══════════════════════════════════════════════════════════════════════════════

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

══════════════════════════════════════════════════════════════════════════════
SECTION 2 — exit_depth (청산 깊이: 엔진 TP vs 구조목표, observe-only §16-3 관리층, 2026-06-12)
══════════════════════════════════════════════════════════════════════════════

마스터플랜 §16-3 "style 을 entry-type 매칭(**MR=TP@저항**·추세=trail)" + G11. 신호 엔진은 TP1/TP2 를
**고정 RR geometry**(Wyckoff +1.5R/+3R, LiqRecover +1R/+2R …)로 산출 — *구조(다음 반대 zone)를
모른다*. 그래서 평균회귀(MR) 진입의 TP 가 **다음 저항/지지 너머**면 그 구조를 *뚫어야* 도달 →
대개 못 뚫고 시간컷(=B4 premature_cut). 반대로 TP 가 구조에 *한참 못 미치면* 구조까지의 room 을
테이블에 남긴다(추세형이면 손해).

본 모듈은 진입 시점에 **엔진 TP1 깊이(R)** 와 **구조 room(R, B3 eqr_room_fav_r=다음 반대 zone)** 을
비교만 한다(observe). 분류:
  - `beyond_structure`: tp1_r > room_fav_r·(1+tol) — TP 가 다음 구조 *너머*(MR이면 도달난망 → 시간컷 위험).
  - `at_structure`:     |tp1_r − room_fav_r| ≤ tol·room_fav_r — 구조에 *맞춤*(MR sweet spot).
  - `short_of_structure`: tp1_r < room_fav_r·(1−tol) — 구조에 *못 미침*(추세형이면 room 남김).

순수 read-only·행동 무변경. cohort(analyze_exit_depth.py)가 tp_vs_structure × 엔진 MR/추세 별 net-R 로
"MR 은 TP@구조가 더 버나"(=§16-3 처방)를 측정. enforce(MR TP 를 구조로 당김)는 cohort n≥30 +
/codex-quant + backtest 후에만. **uncalibrated 로 TP 변경 금지**(B4 정직평결: 조기익절=승자컷 위험).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from engine.decide.grade.grade import GRADE_A, GRADE_A_PLUS, GRADE_B


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 1 — tp_policy
# ══════════════════════════════════════════════════════════════════════════════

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


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 2 — exit_depth
# ══════════════════════════════════════════════════════════════════════════════


def compute_tp_structure_fit(
    entry_price: float,
    stop_loss: float,
    take_profit_1: float,
    side: str,
    zone_map,
    *,
    tol: float = 0.20,
) -> Optional[dict]:
    """진입 TP1 깊이 vs 구조 room → tp_vs_structure 분류(observe). 산출 불가 시 None.

    zone_map: B2 ZoneMap. 반대 zone(long→저항·short→지지) 없으면(open-ended) None.
    tol: at_structure 허용오차(room_fav_r 비율, 기본 ±20%).
    반환: tp1_r / room_fav_r / tp_room_ratio / tp_vs_structure.
    """
    vals = (entry_price, stop_loss, take_profit_1)
    if not all(isinstance(x, (int, float)) for x in vals):
        return None
    if entry_price <= 0 or stop_loss <= 0 or take_profit_1 <= 0 or zone_map is None:
        return None
    r_unit = abs(float(entry_price) - float(stop_loss))
    if r_unit <= 0 or not math.isfinite(r_unit):
        return None

    side_l = str(side or "").lower()
    if side_l == "long":
        zone = getattr(zone_map, "nearest_resistance", None)
        fav_dist = (zone.lo - entry_price) if zone is not None else None     # 위로 이동
        tp_dist = take_profit_1 - entry_price
    elif side_l == "short":
        zone = getattr(zone_map, "nearest_support", None)
        fav_dist = (entry_price - zone.hi) if zone is not None else None     # 아래로 이동
        tp_dist = entry_price - take_profit_1
    else:
        return None
    if fav_dist is None or fav_dist <= 0 or not math.isfinite(fav_dist):
        return None
    if tp_dist <= 0 or not math.isfinite(tp_dist):   # TP 가 진입 반대편(논리오류) → 제외
        return None

    room_fav_r = fav_dist / r_unit
    tp1_r = tp_dist / r_unit
    tp_room_ratio = tp1_r / room_fav_r if room_fav_r > 0 else None
    band = tol * room_fav_r
    if tp1_r > room_fav_r + band:
        fit = "beyond_structure"
    elif tp1_r < room_fav_r - band:
        fit = "short_of_structure"
    else:
        fit = "at_structure"
    return {
        "tp1_r": round(tp1_r, 3),
        "room_fav_r": round(room_fav_r, 3),
        "tp_room_ratio": round(tp_room_ratio, 3) if tp_room_ratio is not None else None,
        "tp_vs_structure": fit,
    }
