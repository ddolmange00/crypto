"""engine/execute/execution/trade_style_policy.py — Trade-style SSOT (P0, 2026-06-14).

TF_STYLE_SR_REDESIGN.md P0. 매매 코어 재설계 1단계 — **스타일 결정 단일 owner**.

대표님 결정(락):
 - 스타일 소유권 = **신호엔진**(signal.trade_style = horizon 의도). grade 는 style 과 **직교**(grade 는
   leverage/risk_pct 만 — style 안 바꿈). 구식 grade_resolves_to_style collapse(A+/A→swing, B→scalp,
   scalp 강제유지)는 **폐기·삭제**(외부백업) 완료.
 - 스타일 3-tier 재정의: SCALP(장중 갑작스런 신호, 초~분, 작은 타겟) / DAY(분~시간) / SWING(멀티데이).
   ⚠️ 현 CRYPTO_MAX_HOLD_SCALP_MIN=60분은 *정의상 day* — 진짜 SCALP 는 분봉 native(Scalp1m=2/3m=10).

⚠️ **고정 배선(2026-06-14):** executor.execute_signal + backtest simulator 가 이 resolve_trade_style 를
**유일 style 결정 경로**로 사용한다(구식 grade_resolves_to_style collapse 는 폐기·외부백업). 매매'방식'
env 토글 없음(대표님 지시). 미선언/invalid horizon → ValueError → 호출부가 fail-closed 차단.

⚠️ 0-A: StyleSpec 의 max_hold/extend_cap 등 *값*은 기존 상수·per-engine 실측에서 가져오되, SCALP/DAY
경계처럼 데이터-도출이 필요한 값은 'TBD-data' 로 명시(직관 박기 금지). 구조(sr_tfs/sl_basis)는 설계 근거.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Optional, Tuple

logger = logging.getLogger(__name__)

# 3-tier 스타일 (TradeStyle enum 1급화는 P1 — 여기선 문자열 SSOT).
SCALP = "scalp"
DAY = "day"
SWING = "swing"
_VALID = (SCALP, DAY, SWING)


@dataclass(frozen=True)
class StyleSpec:
    """스타일별 매매 파라미터 (3벌 흩어진 엔진-분류 테이블의 통합 SSOT 후보).

    값 출처: max_hold/extend_cap = triple_barrier 상수·_PER_ENGINE_DEFAULTS 실측(정확값은 P5 cohort
    도출). sr_tfs/sl_basis/tp1_partial = TF_STYLE_SR_REDESIGN §4 설계 + 기존 scalp/swing_tp1_qty_pct.
    """
    style: str
    sr_tfs: Tuple[str, ...]        # S/R 참조 TF (Market Map 필터)
    sl_basis: str                  # tight_atr / atr_struct / structural
    tp1_partial_pct: float         # TP1 부분익절 비율
    max_hold_native_min: int       # 기본 보유 한도(분) — RUNNER 입증 전
    extend_cap_min: int            # RUNNER 입증 시 연장 상한(분)


# ⚠️ 값은 잠정(P5 데이터-도출 전). 구조는 설계 근거. SCALP native=분봉(per-engine 권위), 옛 60분=DAY.
STYLE_SPECS = {
    SCALP: StyleSpec(SCALP, sr_tfs=("1m", "5m", "15m"), sl_basis="tight_atr",
                     tp1_partial_pct=0.50, max_hold_native_min=10, extend_cap_min=0),   # TBD-data; per-engine Scalp1m=2/3m=10 권위
    DAY:   StyleSpec(DAY, sr_tfs=("15m", "1h"), sl_basis="atr_struct",
                     tp1_partial_pct=0.50, max_hold_native_min=60, extend_cap_min=240),  # 옛 scalp-60=day. day_min 240=upper. TBD-data
    SWING: StyleSpec(SWING, sr_tfs=("4h", "1d", "1w"), sl_basis="structural",
                     tp1_partial_pct=0.33, max_hold_native_min=1440, extend_cap_min=1440),
}


# ── S3: SL geometry by style (STYLE_SEPARATION_DESIGN S3 — structural_stop/stop_floor 가 소비) ──
# 근본(설계 §2 P0-2 / 근본원인 #1): structural_stop(lookback 10·buffer 0.25·max 3%)·stop_floor(0.35%)
# 가 *전역 고정* → scalp-native 타이트 geometry 가 swing 에 그대로 적용 = 스윙 조기청산.
# StyleSpec.sl_basis(scalp tight_atr / day atr_struct / swing structural)를 *배수*로 물질화:
#   - lookback_mult: structural swing window 깊이(bars). swing 은 더 깊은 스윙 구조 너머에 SL.
#   - width_mult: ATR buffer·거리 cap·stop_floor 최소거리 = SL 폭. 보유 horizon·SL anchoring TF 가
#     커질수록(scalp ~1-5m / day ~1h / swing ~4h) noise band 가 넓어 SL 도 넓어야 함.
# **scalp = 전부 1.0 → 기존 거동 byte-identical**(회귀 0). day/swing 배수는 보수적 단조(1/1.5/2, 1/2/4)
# — TF geometry 근거(0-A) + 정확값은 P5 cohort 도출(TBD-data, leverage_policy 선례). widen-only·risk%
# 보존(executor qty 재계산)·fee_edge_gate 최종심판은 불변. 미상 style → scalp(가장 타이트=fail-safe).
@dataclass(frozen=True)
class StyleSLGeometry:
    lookback_mult: float    # structural_stop lookback 배수 (base 10)
    width_mult: float       # structural buffer/cap + stop_floor 최소거리 배수


STYLE_SL_GEOMETRY = {
    SCALP: StyleSLGeometry(lookback_mult=1.0, width_mult=1.0),   # byte-identical (현행 default)
    DAY:   StyleSLGeometry(lookback_mult=2.0, width_mult=1.5),   # TBD-data P5
    SWING: StyleSLGeometry(lookback_mult=4.0, width_mult=2.0),   # TBD-data P5
}


def get_style_sl_geometry(style: Any) -> StyleSLGeometry:
    """style → SL geometry 배수. 미상/None → scalp(가장 타이트 = fail-safe, 면제로 안 샘)."""
    s = normalize_style(style)
    return STYLE_SL_GEOMETRY[s] if s is not None else STYLE_SL_GEOMETRY[SCALP]


def normalize_style(raw: Any) -> Optional[str]:
    """문자열/Enum → 표준 스타일(소문자 trim). 미상은 None(호출부가 정책 결정 — fallback 자동삽입 금지).

    enum-safe(Codex S2): TradeStyle(str,Enum) 멤버는 str(member)='TradeStyle.SWING' 라 그대로 lower
    하면 미스. .value('swing') 우선 추출(pre_tp_profit_trail._uses_swing_trail 와 동일 패턴).
    """
    v = getattr(raw, "value", raw)
    s = str(v or "").lower().strip()
    return s if s in _VALID else None


def resolve_trade_style(signal: Any, grade: Optional[str] = None) -> str:
    """**스타일 결정 단일 진입점** — 신호엔진의 horizon 의도(signal.trade_style)를 그대로 신뢰.

    grade 는 무시(직교 — leverage/risk_pct 는 별도 모듈이 grade 로 결정). 구식 grade_resolves_to_style
    collapse(B등급 swing-의도 → scalp 강등)를 *하지 않는다*(폐기됨). TrendPullback/Breakdown 의 4h 동적 swing
    승격은 *엔진 내부*에서 이미 signal.trade_style 에 반영되므로 여기선 그 값을 존중하면 됨.

    ⚠️ 미설정/미상 → **ValueError**(조용한 'or scalp' 상속 = 60분 day-컷 오상속 차단, fallback 폐기).
    executor/simulator 가 이 ValueError 를 fail-closed(진입 차단·loud)로 감싼다.
    """
    style = normalize_style(getattr(signal, "trade_style", None))
    if style is None:
        raise ValueError(
            "trade_style 미설정/미상 — 신호엔진이 horizon-intent(scalp/day/swing) 명시 필수 "
            "(조용한 scalp 60분컷 상속 금지, TF_STYLE_SR_REDESIGN P0)"
        )
    return style


def coerce_to_valid_style(raw: Any) -> str:
    """broker 경계 방어(Codex S1) — Position 생성 직전 trade_style 정규화. invalid/None → 'scalp' + WARN.

    executor 는 이미 fail-closed 로 invalid horizon 진입을 *상류 차단*하므로 라이브 broker 는 항상
    valid 를 받는다. 이 함수는 executor 를 우회한 호출(tool/test/recovery)에서 invalid 가 broker 에
    닿아 Position enum 변환 crash 하는 것을 막는 defense-in-depth — 조용한 *결정*이 아니라 경계 crash
    방지(WARN 으로 가시화). style '결정'은 여전히 resolve_trade_style(신호-owns) 단일 소유.
    """
    s = normalize_style(raw)
    if s is None:
        logger.warning(
            "invalid trade_style %r at broker boundary → 'scalp' fallback (executor 우회 호출?)", raw)
        return "scalp"
    return s


def step_style(current: Any, direction: str) -> str:
    """3-tier 사다리 한 칸 이동 (S4: action_executor EXTEND/DOWNGRADE day-aware).

    direction='up'(EXTEND) → scalp→day→swing(상한 swing). 'down'(DOWNGRADE) → swing→day→scalp(하한 scalp).
    미상 current → scalp. 구식 EXTEND→swing / DOWNGRADE→scalp 2칸 점프(day 변질·day 건너뜀)를 한 칸으로
    교정 — day 가 중간 tier 로 보존된다. (값 변경 아닌 라벨 사다리 — 좌표/주문 무관.)
    """
    order = (SCALP, DAY, SWING)
    s = normalize_style(current) or SCALP
    i = order.index(s)
    if direction == "up":
        i = min(i + 1, len(order) - 1)
    elif direction == "down":
        i = max(i - 1, 0)
    return order[i]


def get_style_spec(style: Any) -> StyleSpec:
    """스타일 → StyleSpec. 미상은 ValueError(직관 fallback 금지)."""
    s = normalize_style(style)
    if s is None:
        raise ValueError(f"알 수 없는 trade_style: {style!r}")
    return STYLE_SPECS[s]


__all__ = ["StyleSpec", "STYLE_SPECS", "SCALP", "DAY", "SWING",
           "normalize_style", "resolve_trade_style", "get_style_spec",
           "coerce_to_valid_style",
           "StyleSLGeometry", "STYLE_SL_GEOMETRY", "get_style_sl_geometry",
           "step_style"]
