"""engine/execution/ladder_plan.py — IMP-284 (MVP slice ③-A) 분할진입 plan 생성기 (순수).

2-leg 지정가 분할진입의 **계획 layer** — 주문/상태변경 X, 순수 계산.
`leg_risk_budget.allocate_leg_risk()`(MVP②) + 구조 SL(MVP①)을 조합해 leg1/leg2 entry·qty 산출.

⚠️ **실제 leg2 지정가 제출/추적은 본 모듈 책임 아님**(MVP③-C lifecycle). 현재 repo 에는 pending
open-order reconcile 가 없어 leg2 GTC LIMIT 을 제출하고 "나중 체결"을 기대하면 S1(GPT 검증).
본 모듈은 plan 만 만들고, 집행은 후속 슬라이스가 담당.

엔진 whitelist(조건부 — mean-reversion/눌림형만 2-leg): DEFAULT + env override
(cross_engine_filter 패턴). momentum/돌파형은 plan 미생성(단발 유지).

leg2 가격(IMP-324): `leg2_placement.select_leg2_placement` 위임 — **구조 지지선**(피보 골든포켓/
스윙 저고점) 우선, 구조 후보 없으면 single-leg(고정 fraction 은 env 명시 시만 fallback).
구 방식(entry∓risk×0.33 blind fraction)은 폐기.
flag `CRYPTO_LADDER_ENTRY_ENABLED`(default OFF — 라이브 미배선, plan 생성도 OFF시 미적용).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Optional, Tuple

from engine.execution.leg_risk_budget import allocate_leg_risk

# IMP-324: **진짜 스윙 풀백/구조 엔진만**(주인님 "스윙 한정" 결정). 단타(Scalp3m)·
# 모멘텀(Breakdown)·grade-swing(Day15m) 제외. MTFConfluenceSwing=진짜 4H+1H 스윙.
DEFAULT_LADDER_ENGINES = frozenset(
    {"FibonacciPullback", "WyckoffSpring", "WyckoffUTAD", "MTFConfluenceSwing", "TrendPullback"})


def is_ladder_enabled() -> bool:
    # default OFF — 라이브 lifecycle(MVP③-C) 완성 전까지 plan 생성 자체를 끔.
    return os.getenv("CRYPTO_LADDER_ENTRY_ENABLED", "0").strip().lower() in ("1", "true", "yes", "on")


def is_ladder_execute_enabled() -> bool:
    """IMP-284 ③-C Slice6: leg1/leg2 **실발주** 게이트. default OFF.

    ON 시 적격 엔진 진입을 leg1(MARKET, plan.legs[0].qty) + leg2(post-only LIMIT, 구조지지선)로
    분할. binance_virtual + pending maker lifecycle ON + trade_logger 존재가 추가 전제(executor
    preflight — paper/미연결은 leg2 resting 불가). is_ladder_enabled 도 함께 ON 이어야 plan 생성됨.
    """
    return os.getenv("CRYPTO_LADDER_EXECUTE_ENABLED", "0").strip().lower() in ("1", "true", "yes", "on")


def _ladder_engines() -> frozenset:
    raw = os.getenv("CRYPTO_LADDER_ENTRY_ENGINES", "").strip()
    if not raw:
        return DEFAULT_LADDER_ENGINES
    return frozenset(s.strip() for s in raw.split(",") if s.strip())


def _leg_weights() -> Tuple[float, float]:
    raw = os.getenv("CRYPTO_LADDER_LEG_WEIGHTS", "0.5,0.5").strip()
    try:
        parts = [float(s) for s in raw.split(",")]
        if len(parts) == 2 and all(p > 0 for p in parts):
            return parts[0], parts[1]
    except (TypeError, ValueError):
        pass
    return 0.5, 0.5


@dataclass(frozen=True)
class LadderLeg:
    kind: str            # "leg1"(즉시) / "leg2"(지정가 대기)
    entry_price: float
    qty: float
    weight: float
    risk: float


@dataclass(frozen=True)
class LadderPlan:
    eligible: bool
    reason: str
    engine: str
    side: str
    structural_sl: float
    legs: Tuple[LadderLeg, ...]
    total_qty: float
    total_risk: float
    budget: float
    leg2_placement: Any = None   # IMP-324: Leg2Placement 메타(전략/레벨/reject 사유 — 저널·관측)


def is_ladder_eligible(engine_name: str) -> bool:
    return is_ladder_enabled() and (str(engine_name or "") in _ladder_engines())


def build_ladder_plan(
    *,
    signal: Any,
    structural_sl: float,
    equity: float,
    risk_pct: float,
    combined_mult: float = 1.0,
    candles_1h: Any = None,
) -> LadderPlan:
    """2-leg 분할진입 plan (순수). 부적격/무효 시 eligible=False (호출자는 단발 유지).

    IMP-324: leg2 = `leg2_placement.select_leg2_placement`(구조 지지선: 피보/스윙). 구조 후보
    없으면(candles 부족 등) placement.valid=False → 분할 안 함(single-leg). 고정 0.33 폐기.
    """
    engine = str(getattr(signal, "engine_name", "") or "")
    side = str(getattr(signal, "side", "") or "").lower()
    entry = float(getattr(signal, "entry_price", 0.0) or 0.0)

    def _no(reason: str, placement: Any = None) -> LadderPlan:
        return LadderPlan(False, reason, engine, side, float(structural_sl or 0.0),
                          (), 0.0, 0.0, 0.0, placement)

    if not is_ladder_enabled():
        return _no("ladder_disabled")
    if engine not in _ladder_engines():
        return _no("engine_not_whitelisted")
    if side not in ("long", "short") or entry <= 0:
        return _no("bad_signal")
    sl = float(structural_sl or 0.0)
    if sl <= 0:
        return _no("bad_structural_sl")
    is_long = side == "long"
    if (is_long and sl >= entry) or ((not is_long) and sl <= entry):
        return _no("sl_wrong_side")

    # IMP-324: leg2 = 구조 지지선 전략(피보/스윙). 구조후보 없으면 single-leg.
    from engine.execution.leg2_placement import (
        Leg2PlacementContext, select_leg2_placement,
    )
    placement = select_leg2_placement(Leg2PlacementContext(
        side=side, entry_price=entry, structural_sl=sl,
        candles_1h=tuple(candles_1h or ()),
    ))
    if not placement.valid or placement.price is None:
        return _no(f"leg2_placement:{placement.reason}", placement)
    leg2 = float(placement.price)

    # IMP-284 ③-C Slice6: 구조 기반 동적 leg1:leg2 비중(주인님 — 50:50 고정 반대). 산정불가 시
    # env 기본(0.5,0.5)로 fallback. Σrisk=budget 불변(allocate_leg_risk 가 weight 정규화).
    w1, w2 = _leg_weights()
    from engine.execution.ladder_weights import (
        compute_dynamic_leg_weights, is_ladder_dynamic_weights_enabled,
    )
    if is_ladder_dynamic_weights_enabled():
        _sel = getattr(placement, "selected", None)
        _atr1h = None
        try:
            from engine.analysis.technical import wilder_atr
            _c = tuple(candles_1h or ())
            if _c:
                _atr1h = wilder_atr(_c, 14)
        except Exception:  # noqa: BLE001 — ATR 실패는 vol_penalty 0(보수)
            _atr1h = None
        _dw = compute_dynamic_leg_weights(
            entry=entry, structural_sl=sl, leg2_price=leg2,
            strategy=getattr(_sel, "strategy", "") or "",
            level=getattr(_sel, "level", "") or "",
            atr_1h=_atr1h,
        )
        if _dw is not None:
            w1, w2 = _dw.leg1, _dw.leg2

    rp = allocate_leg_risk(
        equity=equity, risk_pct=risk_pct, combined_mult=combined_mult,
        structural_sl=sl, side=side, leg_entries=[entry, leg2], leg_weights=[w1, w2],
    )
    if not rp.valid:
        return _no(f"risk_alloc:{rp.reason}", placement)

    legs = (
        LadderLeg("leg1", entry, rp.legs[0].qty, rp.legs[0].weight, rp.legs[0].risk),
        LadderLeg("leg2", leg2, rp.legs[1].qty, rp.legs[1].weight, rp.legs[1].risk),
    )
    return LadderPlan(True, "ok", engine, side, sl, legs,
                      rp.total_qty, rp.total_risk, rp.budget, placement)
