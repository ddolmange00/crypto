"""engine/observe/analysis/exit_depth.py — 청산 깊이: 엔진 TP vs 구조목표 (§16-3 관리층, 2026-06-12).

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
from typing import Optional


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


__all__ = ["compute_tp_structure_fit"]
