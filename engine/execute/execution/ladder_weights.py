"""engine/execute/execution/ladder_weights.py — IMP-284 ③-C Slice6: 구조 기반 동적 leg1:leg2 비중(순수).

주인님 지시(2026-06-05): "50:50 고정은 옳지 않다 — 지지/저항선·n분봉 전저점/전고점 등 구조에
따라 동적으로 달라져야 한다." leg2 *가격* 은 이미 leg2_placement(피보/스윙 구조)로 동적 산출되고,
이제 *수량 비중* 도 구조 신뢰도·여유로 동적화한다.

직관(GPT-Pro 산식): leg2 가 **강한 구조 지지선(피보 골든포켓 0.618) + SL 과 충분히 떨어짐** →
leg2 비중↑(좋은 가격에 더 받기). leg2 가 **약하거나(단순 스윙/fallback) SL 근접/고변동** → leg1
비중↑(미체결·스탑 리스크 회피).

⚠️ 불변식 보존: 비중을 바꿔도 leg_risk_budget 의 Σrisk=budget(=equity×risk%×mult) 고정은
유지된다 — allocate_leg_risk 가 weight 를 정규화 후 budget×weight 로 leg 별 risk 를 분배하므로,
본 모듈은 분배 비율만 정하고 총 위험예산은 불변(과적합·총위험 증가 없음).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Dict, Optional


def is_ladder_dynamic_weights_enabled() -> bool:
    """동적 비중 활성화. default ON(주인님 요구 — 50:50 고정 반대). OFF 시 leg_weights env(0.5,0.5)."""
    return os.getenv("CRYPTO_LADDER_DYNAMIC_WEIGHTS", "1").strip().lower() \
        not in ("0", "false", "no", "off")


# 구조 전략별 신뢰도 점수(GPT-Pro). 골든포켓 0.618 최강 → fixed fallback 최약.
def _structure_score(strategy: str, level: str) -> float:
    s = str(strategy or "")
    lv = str(level or "")
    if s == "fib_golden_pocket":
        if "0.618" in lv:
            return 1.00
        if "0.5" in lv:
            return 0.85
        return 0.90  # 기타 골든포켓 비율(0.65 등) — 중간
    if s == "fib_deepest_above_sl":
        return 0.75
    if s == "nearest_swing":
        return 0.60
    if s == "fixed_fraction":
        return 0.35
    return 0.50  # 미상 전략 — 중립


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


@dataclass(frozen=True)
class LegWeights:
    leg1: float
    leg2: float
    components: Dict[str, float] = field(default_factory=dict)  # 관측/저널용 분해


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def compute_dynamic_leg_weights(
    *,
    entry: float,
    structural_sl: float,
    leg2_price: float,
    strategy: str,
    level: str,
    atr_1h: Optional[float] = None,
) -> Optional[LegWeights]:
    """구조 기반 동적 leg1:leg2 비중. 입력불량(risk_R<=0 등) → None(호출자는 기본 비중 사용).

    leg2_weight = clamp(0.35 + 0.25·structure + 0.15·depth + 0.15·sl_safety − 0.10·vol_penalty,
                        floor, cap). 입력은 신호시점 닫힌 candle/구조값만(lookahead 없음).
    """
    try:
        e = float(entry); sl = float(structural_sl); l2 = float(leg2_price)
    except (TypeError, ValueError):
        return None
    risk_R = abs(e - sl)
    if risk_R <= 0 or e <= 0 or l2 <= 0 or sl <= 0:
        return None

    entry_gap_R = abs(e - l2) / risk_R     # leg2 가 entry 에서 얼마나 깊은가(R)
    sl_gap_R = abs(l2 - sl) / risk_R       # leg2 가 SL 에서 얼마나 떨어졌나(R)

    structure = _structure_score(strategy, level)
    # depth: entry_gap_R 0.15→0.55 구간 0→1 (깊을수록 좋은 가격 → leg2↑).
    depth = _clamp((entry_gap_R - 0.15) / 0.40, 0.0, 1.0)
    # sl_safety: sl_gap_R 0.20→0.50 구간 0→1 (SL 멀수록 안전 → leg2↑).
    sl_safety = _clamp((sl_gap_R - 0.20) / 0.30, 0.0, 1.0)
    # vol_penalty: atr/risk_R 0.50→1.50 구간 0→1 (고변동일수록 미체결/스탑 리스크 → leg2↓).
    vol_penalty = 0.0
    if atr_1h is not None:
        try:
            a = float(atr_1h)
            if a > 0:
                vol_penalty = _clamp((a / risk_R - 0.50) / 1.00, 0.0, 1.0)
        except (TypeError, ValueError):
            vol_penalty = 0.0

    floor = _env_float("CRYPTO_LADDER_LEG2_WEIGHT_FLOOR", 0.25)
    cap = _env_float("CRYPTO_LADDER_LEG2_WEIGHT_CAP", 0.70)
    leg2_w = _clamp(
        0.35 + 0.25 * structure + 0.15 * depth + 0.15 * sl_safety - 0.10 * vol_penalty,
        floor, cap)
    leg1_w = 1.0 - leg2_w
    return LegWeights(
        leg1=leg1_w, leg2=leg2_w,
        components={
            "structure": structure, "depth": depth, "sl_safety": sl_safety,
            "vol_penalty": vol_penalty, "entry_gap_R": entry_gap_R, "sl_gap_R": sl_gap_R,
        },
    )


__all__ = [
    "is_ladder_dynamic_weights_enabled",
    "LegWeights",
    "compute_dynamic_leg_weights",
]
