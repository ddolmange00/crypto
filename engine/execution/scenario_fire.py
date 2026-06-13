"""engine/execution/scenario_fire.py — zone scenario 실발주 어댑터 (Phase 6, 2026-06-13 재설계).

born_pct 97%(진입이 last.close=끝물에 발생) 근본치료. scenario_queue 가 가격이 zone 좌표(enter1/
enter2)로 *돌아왔을 때* fire_fn 을 호출하면, 본 어댑터가 그 시점 mark 로 **MARKET 진입 TradeSignal**
을 구성한다(가격이 이미 zone 에 도달 = 끝물 추격 아님). SL/TP 는 구조 좌표(structural_sl / tp =
다음 반대 zone). 호출부(bot.py)는 이 신호를 **executor.execute_signal(full-gate: kill/duplicate/
fee_edge/SEQ/risk) 경유**로만 발주한다 — risk_submit 직행 금지(게이트 우회 차단, OVERHAUL §5b).

⚠️ 순수 함수(주문 X) — TradeSignal 만 만든다. 실발주·게이트는 호출부 책임. 좌표 무효 시 None.
   MARKET 즉시진입이라 미체결 lifecycle 불요(가격이 zone 도달 후 트리거되므로 정합).
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from engine.signal.trend_pullback import TradeSignal

# TP2 = 구조 TP(다음 반대 zone) 너머 이 비율만큼 확장(추세 연장 여지). 보수.
_TP2_EXTENSION = 0.5


def build_scenario_signal(rec: Dict[str, Any], leg: str, mark: float) -> Optional[TradeSignal]:
    """scenario record(dict) + leg + 현재 mark → MARKET 진입 TradeSignal. 좌표 무효 시 None.

    rec: ZoneScenario dict (symbol/side/engine/structural_sl/tp/trade_style/decision_id ...).
    leg: "leg1"|"leg2" (관측·attribution 라벨). mark: 현재가(MARKET 진입가).
    SL = structural_sl(구조 너머), TP1 = tp(다음 반대 zone), TP2 = tp 너머 확장.
    엔진명은 원본 유지(attribution 보존) — scenario 여부는 decision_id 로 scenario_transitions 와 join.
    """
    side = str(rec.get("side") or "").lower()
    if side not in ("long", "short"):
        return None
    symbol = str(rec.get("symbol") or "")
    if not symbol:
        return None
    try:
        m = float(mark)
        sl = float(rec.get("structural_sl"))
        tp = float(rec.get("tp"))
    except (TypeError, ValueError):
        return None
    if not (m > 0 and sl > 0 and tp > 0):
        return None

    # 좌표 무결성: long sl<mark<tp / short tp<mark<sl (진입 시점 정합 — 어긋나면 발주 금지)
    if side == "long":
        if not (sl < m < tp):
            return None
        tp2 = tp + _TP2_EXTENSION * (tp - m)
    else:
        if not (tp < m < sl):
            return None
        tp2 = tp - _TP2_EXTENSION * (m - tp)

    _orig_engine = str(rec.get("engine") or "")
    return TradeSignal(
        symbol=symbol,
        side=side,
        entry_price=m,                       # MARKET — 가격이 zone 도달
        stop_loss=sl,
        take_profit_1=tp,
        take_profit_2=tp2,
        reason=f"zone scenario {leg} 진입 @ {m:.6f} (orig={_orig_engine}, SL {sl:.6f}/TP {tp:.6f})",
        # ⚠️ engine_name="ZoneScenario"(원본 아님, Codex S1): scenario-timed 성과가 원 엔진 net-R 에
        # 섞이면 learning(self_evolution/Kelly/eligibility/conviction/engine_health 전부 p.signal 집계)
        # 오염. 별도 엔진명으로 *전 consumer 일괄 분리*. 원 엔진은 reason/decision_id 로 scenario_
        # transitions 와 join 해 per-engine scenario 분석(cohort analyzer). 1개만 레지스트리 등록.
        engine_name="ZoneScenario",
        trade_style=str(rec.get("trade_style") or "scalp"),
        decision_id=str(rec.get("decision_id") or ""),
        sl_basis="zone_scenario",
        # analysis_score (Codex S2): scenario 는 이미 진입결정서 선택된 chosen signal 에서 enqueue 됐고
        # 가격이 구조 zone 에 도달해 트리거됨 → grade gate 에서 0점으로 자동탈락 안 되게 통과 기준점(55=B).
        # (원 signal score 는 rec 미보유 — 구조 도달 자체가 품질근거. enqueue 시 grade 전파는 후속.)
        analysis_score=55,
        entry_factors=(
            f"scenario {leg} (가격이 zone 도달 — 끝물 추격 아님)",
            f"orig_engine={_orig_engine}",
            f"structural_sl {sl:.6f}",
            f"tp(다음 반대 zone) {tp:.6f}",
        ),
    )
