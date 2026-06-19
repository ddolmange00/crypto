"""engine/observe/analysis/liquidity_trap_risk.py — Liquidity Trap Risk 계측 (Phase A2, 2026-06-13).

blueprint §0(Liquidity Layer) / 외부AI 보강 #2: 청산맵을 TP 타깃뿐 아니라 **진입 위험도**에도 사용.
핵심 함정: 진입이 익절까지 가는 길에 *반대 포지션 청산 자석*(long→위쪽 short-liq / short→아래쪽
long-liq)을 통과하면, 가격이 그 유동성을 sweep 한 뒤 반전(=bull/bear trap)할 수 있다 → "청산만 먹고
폭락/급등" 위험.

⚠️ 정직(0-A):
 1. liquidation_map 은 **추정**(avg-entry×leverage 휴리스틱, 실시간 OI 없음 = 보조 도구). 따라서 본
    측정은 *약한 proxy* — observe 로 cohort 검증(net-R 변별) 후에만 의미. enforce(size↓/보류)는
    forward cohort + 실시간 청산 heatmap(Coinglass/WS) 확보 후.
 2. **직관 점수(0~100 임계) 금지** → raw 신호만 기록(거리·경로통과·자석개수). 임계/가중치는 cohort 가
    결정. 행동 무변경 observe.
"""
from __future__ import annotations

from typing import Any, Optional

from engine.observe.analysis.liquidation_map import estimate_liquidation_zones


def _candles(snapshot: Any):
    """zone/liq 계산에 쓸 캔들(15m 우선, 없으면 1h). 없으면 None."""
    for attr in ("candles_15m", "candles_1h", "candles_5m"):
        c = getattr(snapshot, attr, None)
        if c:
            return c
    return None


def compute_liquidity_trap_risk(
    side: str, entry_price: float, take_profit_1: float, snapshot: Any,
) -> Optional[dict]:
    """진입 favorable 방향의 반대-포지션 청산 자석 근접도(sweep-then-reverse 함정 proxy). observe 전용.

    long: favorable=위 → 반대 청산=short_zones(위). short: favorable=아래 → 반대 청산=long_zones(아래).
    반환 dict:
      liq_trap_distance_pct  — favorable 방향 가장 가까운 반대-liq 자석까지 거리(%). 작을수록 함정↑.
      liq_trap_in_path       — 그 자석이 entry~TP1 사이(반드시 통과)인가(bool). 통과=sweep 위험 직격.
      liq_trap_cluster_count — favorable 방향 반대-liq 자석 개수(밀집도 proxy).
    산출 불가 시 None.
    """
    side_l = str(side or "").lower()
    if side_l not in ("long", "short"):
        return None
    try:
        ref = float(entry_price)        # Codex S2: 계획 진입가 기준(시장가=current, limit/reprice 정합)
        tp = float(take_profit_1)
    except (TypeError, ValueError):
        return None
    if not (ref > 0 and tp > 0):
        return None
    candles = _candles(snapshot)
    if not candles:
        return None
    lmap = estimate_liquidation_zones(candles)
    if lmap is None:
        return None

    if side_l == "long":
        # 위쪽 short-liq 자석(진입가 위) — favorable(up) 경로의 반대-포지션 청산
        magnets = [z for z in lmap.short_zones if z.price > ref]
        nearest_price = min((z.price for z in magnets), default=None)
        # in_path: 자석이 entry~TP1 사이 = TP 도달 전 반드시 통과(sweep 직격)
        in_path = nearest_price is not None and ref < nearest_price < tp
        dist = (nearest_price - ref) / ref * 100.0 if nearest_price is not None else None
    else:
        # 아래쪽 long-liq 자석(진입가 아래) — favorable(down) 경로의 반대-포지션 청산
        magnets = [z for z in lmap.long_zones if z.price < ref]
        nearest_price = max((z.price for z in magnets), default=None)
        in_path = nearest_price is not None and tp < nearest_price < ref
        dist = (ref - nearest_price) / ref * 100.0 if nearest_price is not None else None

    if dist is None:
        return None
    return {
        "liq_trap_distance_pct": round(float(dist), 4),
        "liq_trap_in_path": bool(in_path),
        "liq_trap_cluster_count": len(magnets),
    }


__all__ = ["compute_liquidity_trap_risk"]
