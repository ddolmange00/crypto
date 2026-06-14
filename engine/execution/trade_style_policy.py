"""engine/execution/trade_style_policy.py — Trade-style SSOT (P0, 2026-06-14).

TF_STYLE_SR_REDESIGN.md P0. 매매 코어 재설계 1단계 — **스타일 결정 단일 owner**.

대표님 결정(락):
 - 스타일 소유권 = **신호엔진**(signal.trade_style = horizon 의도). grade 는 style 과 **직교**(grade 는
   leverage/risk_pct 만 — style 안 바꿈). 현 grade_resolves_to_style 의 collapse(A+/A→swing, B→scalp,
   scalp 강제유지)를 폐기 대상으로 둔다.
 - 스타일 3-tier 재정의: SCALP(장중 갑작스런 신호, 초~분, 작은 타겟) / DAY(분~시간) / SWING(멀티데이).
   ⚠️ 현 CRYPTO_MAX_HOLD_SCALP_MIN=60분은 *정의상 day* — 진짜 SCALP 는 분봉 native(Scalp1m=2/3m=10).

⚠️ **P0 = 순수 정책 모듈. 아직 어떤 호출부도 안 씀 = byte-identical(라이브 무영향).** executor 는 여전히
grade_resolves_to_style 사용. CRYPTO_STYLE_SSOT_ENABLED ON 으로 owner 전환은 P2(별 작업).

⚠️ 0-A: StyleSpec 의 max_hold/extend_cap 등 *값*은 기존 상수·per-engine 실측에서 가져오되, SCALP/DAY
경계처럼 데이터-도출이 필요한 값은 'TBD-data' 로 명시(직관 박기 금지). 구조(sr_tfs/sl_basis)는 설계 근거.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Optional, Tuple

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


def style_ssot_enabled() -> bool:
    """P2 — STYLE OWNER 전환 게이트(CRYPTO_STYLE_SSOT_ENABLED).

    ON: executor 가 grade_resolves_to_style(collapse) 대신 resolve_trade_style(신호-owns)로 스타일
    결정 → B등급 swing-의도가 더 이상 60분 scalp 로 강등되지 않음(declared horizon 보존).
    OFF(**default**): 기존 grade collapse 유지 = **byte-identical**. ⚠️ §8 리스크 — owner 이동은
    B-swing 보유/청산 분포를 즉시 바꾸므로 라이브는 OFF 로 랜딩 후 명시 활성(testnet 관측)이 안전.

    env 미설정/'' → False(OFF). {'1','true','yes','on'} → True, 그 외 모두 False.
    """
    raw = os.getenv("CRYPTO_STYLE_SSOT_ENABLED")
    if raw is None or raw == "":
        return False
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def normalize_style(raw: Any) -> Optional[str]:
    """문자열 → 표준 스타일(소문자 trim). 미상은 None(호출부가 정책 결정 — fallback 자동삽입 금지)."""
    s = str(raw or "").lower().strip()
    return s if s in _VALID else None


def resolve_trade_style(signal: Any, grade: Optional[str] = None) -> str:
    """**스타일 결정 단일 진입점** — 신호엔진의 horizon 의도(signal.trade_style)를 그대로 신뢰.

    grade 는 무시(직교 — leverage/risk_pct 는 별도 모듈이 grade 로 결정). 현 grade_resolves_to_style 의
    collapse(B등급 swing-의도 → scalp 강등)를 *하지 않는다*. TrendPullback/Breakdown 의 4h 동적 swing
    승격은 *엔진 내부*에서 이미 signal.trade_style 에 반영되므로 여기선 그 값을 존중하면 됨.

    ⚠️ 미설정/미상 → **ValueError**(조용한 'or scalp' 상속 = 60분 day-컷 오상속 차단, 5개 fallback 폐기).
    P0 unwired 라 라이브 미도달; P2 wiring 이 fail-closed(진입만 차단)로 감싼다.
    """
    style = normalize_style(getattr(signal, "trade_style", None))
    if style is None:
        raise ValueError(
            "trade_style 미설정/미상 — 신호엔진이 horizon-intent(scalp/day/swing) 명시 필수 "
            "(조용한 scalp 60분컷 상속 금지, TF_STYLE_SR_REDESIGN P0)"
        )
    return style


def get_style_spec(style: Any) -> StyleSpec:
    """스타일 → StyleSpec. 미상은 ValueError(직관 fallback 금지)."""
    s = normalize_style(style)
    if s is None:
        raise ValueError(f"알 수 없는 trade_style: {style!r}")
    return STYLE_SPECS[s]


__all__ = ["StyleSpec", "STYLE_SPECS", "SCALP", "DAY", "SWING",
           "normalize_style", "resolve_trade_style", "get_style_spec",
           "style_ssot_enabled"]
