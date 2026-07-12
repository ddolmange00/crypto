"""engine/execute/execution/leg_risk_budget.py — IMP-284 (MVP slice ②) 레그 합산 risk 사전배분 SSOT.

2-leg(이상) 분할진입의 **S1 차단조건**: 풀 체결 시 총 손절손실 = `equity × risk% × mult` 고정.
단발 sizing(executor `_position_size`)을 N-leg 로 일반화한 **순수 계산기**(부작용·주문 X).

불변식: `Σ(qty_i × |entry_i − structural_sl|) == budget` (= equity × risk_pct × combined_mult).
  · 공유 구조 SL 1개, 레그별 entry_i, leg_weights 로 budget 분배.
  · leg_qty_i = (budget × weight_i) / |entry_i − structural_sl|.
단발(leg 1개·weight 1.0)이면 executor `_position_size` 의 risk-기반 qty 와 동일(parity).

⚠️ 본 helper 는 **risk-budget 만** 책임진다. notional cap(max_order_notional_pct·max_abs_notional_pct)
은 기존처럼 *집행 시 레그별로* 적용된다(MVP③ 배선에서). 여기선 위험예산 SSOT 만.
combined_mult sanitize 는 executor 와 동일(NaN/≤0/inf → 1.0).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence, Tuple


@dataclass(frozen=True)
class LegAllocation:
    entry_price: float
    weight: float
    qty: float
    risk: float          # qty × |entry − sl|


@dataclass(frozen=True)
class LadderRiskPlan:
    valid: bool
    reason: str
    side: str
    structural_sl: float
    budget: float
    legs: Tuple[LegAllocation, ...]
    total_qty: float
    total_risk: float    # Σ leg.risk — 불변식상 budget 과 일치(valid 시)


def _sanitize_mult(m: float) -> float:
    try:
        v = float(m)
    except (TypeError, ValueError):
        return 1.0
    if v != v or v == float("inf"):  # NaN / inf(무효 입력) → 1.0 (executor 동일)
        return 1.0
    if v <= 0:  # 의도된 no-size(G13: sm≤0→0 qty 와 동일 의미론) — 구 1.0 승격은 풀사이즈 역전 위험(quant F5)
        return 0.0
    return v


def allocate_leg_risk(
    *,
    equity: float,
    risk_pct: float,
    combined_mult: float,
    structural_sl: float,
    side: str,
    leg_entries: Sequence[float],
    leg_weights: Optional[Sequence[float]] = None,
    risk_budget_cap: Optional[float] = None,
) -> LadderRiskPlan:
    """공유 구조 SL 기준 레그별 qty 사전배분 (풀체결 risk = budget 고정).

    side: "long"/"short". leg_entries: 레그별 진입가(>0). leg_weights: budget 분배(미지정=균등).
    invalid 시 valid=False + reason, legs=().

    risk_budget_cap (W2-S9 S1): per-trade risk cap. 지정(>0) 시 budget = min(equity×risk%×mult, cap) —
      배수(combined_mult>1.0)로 부풀린 총 leg risk 가 단일주문 경로(executor `_position_size`)와 동일한
      per-trade cap 을 넘지 못하게 clamp(사이징 이원화·leg 분할 우회 봉합). None/≤0 → 무클램프(구 거동).
    """
    s = str(side or "").lower()
    is_long = s == "long"
    entries = [float(e) for e in (leg_entries or [])]
    sl = float(structural_sl)

    def _bad(reason: str) -> LadderRiskPlan:
        return LadderRiskPlan(False, reason, s, sl, 0.0, (), 0.0, 0.0)

    if s not in ("long", "short"):
        return _bad("bad_side")
    if not entries:
        return _bad("no_legs")
    if equity <= 0 or risk_pct <= 0 or sl <= 0:
        return _bad("bad_inputs")
    if any(e <= 0 for e in entries):
        return _bad("bad_entry")
    # 구조 SL 은 모든 레그 entry 의 손실측에 있어야(롱: sl<entry / 숏: sl>entry)
    if is_long and any(sl >= e for e in entries):
        return _bad("sl_not_below_entry")
    if (not is_long) and any(sl <= e for e in entries):
        return _bad("sl_not_above_entry")

    n = len(entries)
    if leg_weights is None:
        weights = [1.0 / n] * n
    else:
        weights = [max(0.0, float(w)) for w in leg_weights]
        if len(weights) != n:
            return _bad("weights_len_mismatch")
        wsum = sum(weights)
        if wsum <= 0:
            return _bad("bad_weights")
        weights = [w / wsum for w in weights]  # 정규화

    budget = equity * risk_pct * _sanitize_mult(combined_mult)
    # W2-S9 S1: per-trade risk cap clamp — 배수 상방을 단일주문 경로와 동일 cap 으로 유계(이원화 방지).
    if risk_budget_cap is not None and risk_budget_cap > 0:
        budget = min(budget, float(risk_budget_cap))
    if budget <= 0:
        return _bad("zero_budget")

    legs = []
    total_qty = 0.0
    total_risk = 0.0
    for e, w in zip(entries, weights):
        risk_per_unit = abs(e - sl)
        if risk_per_unit <= 0:
            return _bad("zero_risk_per_unit")
        leg_budget = budget * w
        qty = leg_budget / risk_per_unit
        risk = qty * risk_per_unit  # == leg_budget (불변식)
        legs.append(LegAllocation(e, w, qty, risk))
        total_qty += qty
        total_risk += risk

    return LadderRiskPlan(
        True, "ok", s, sl, budget, tuple(legs), total_qty, total_risk,
    )
