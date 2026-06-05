"""IMP-088 — Persona-aware Add-on / Pyramiding engine (Phase 6-C, 2026-05-24).

목적
====
동방향 신규 시그널 재발화 시점에 기존 포지션이 충분히 수익 중이면 (R 기준) 추가 진입.
페르소나별 정책 차등 — SWING_TREND 는 max 3단계 (불타기), SCALP_BURST 는 max 1단계
(보조 추매), REVERT/COUNTER 는 금지.

설계 원칙
- **R-multiple 트리거** — 변동성 무관 일관된 진입 강도 (% 기준 X)
- **signal re-fire 게이트** — 가격만 가지고 추매 안 함. scan loop 에서 같은 방향 시그널 발화
  시점에만 trigger 평가
- **단계별 SL raise** — 추매 직후 SL을 직전 평균진입가로 상승 (위험관리)
- **페르소나 라우팅** — IMP-087 SSOT 활용
- **default OFF** — paper 검증 후 활성화

페르소나별 정책 (코드 SSOT, env는 ON/OFF + global hard-cap만)
==============================================================
SWING_TREND   : max 3 legs, R thresholds [1.0, 2.0, 3.0], qty ratios [0.5, 0.3, 0.2]
SCALP_BURST   : max 1 leg,  R thresholds [1.0],            qty ratios [0.5]
SCALP_REVERT  : 금지 (mean-revert 는 더 못 감)
COUNTER_SCALP : 금지 (역추세 위험 가중)
ADOPTED_*     : 본체 페르소나 정책 그대로 (접두사 제거 후 매핑)

환경변수
- CRYPTO_ADDON_ENABLED (default 0)
- CRYPTO_ADDON_MAX_TOTAL_QTY_MULT (default 2.0 — initial_quantity 대비 총 누적 한도)
"""
from __future__ import annotations

import dataclasses
import logging
import os
from typing import Any, Optional, Tuple

from engine.execution.base import Position, PositionSide
from engine.execution.persona_classifier import (
    PERSONA_COUNTER_SCALP,
    PERSONA_SCALP_BURST,
    PERSONA_SCALP_REVERT,
    PERSONA_SWING_TREND,
)
from engine.policy.tier_policy_resolver import resolve_tier_policy

logger = logging.getLogger("pyramiding_engine")

# 페르소나별 정책 SSOT
_POLICY = {
    PERSONA_SWING_TREND: {
        "max_legs": 3,
        "r_triggers": (1.0, 2.0, 3.0),
        "qty_ratios": (0.5, 0.3, 0.2),
    },
    PERSONA_SCALP_BURST: {
        "max_legs": 1,
        "r_triggers": (1.0,),
        "qty_ratios": (0.5,),
    },
    # REVERT / COUNTER 는 키 부재 → 금지
}


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off"}


def is_addon_enabled() -> bool:
    """Shared runtime gate for every add-on/pyramiding execution path."""
    return _env_bool("CRYPTO_ADDON_ENABLED", False)


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


_KNOWN_PERSONAS = {
    PERSONA_SWING_TREND, PERSONA_SCALP_BURST,
    PERSONA_SCALP_REVERT, PERSONA_COUNTER_SCALP,
}


def _core_persona(signal_engine: str) -> str:
    """ADOPTED_ 접두사 제거. 빈/일반 엔진명 → SCALP_BURST 기본.
    명시 페르소나 (REVERT/COUNTER 포함) 는 그대로 반환 → policy 미존재 시 차단."""
    if not signal_engine:
        return PERSONA_SCALP_BURST
    name = signal_engine[len("ADOPTED_"):] if signal_engine.startswith("ADOPTED_") else signal_engine
    if name in _KNOWN_PERSONAS:
        return name
    # 일반 엔진명 (TrendPullback / Day5m 등) → SCALP_BURST 기본 (보조 추매 1회)
    return PERSONA_SCALP_BURST


def _compute_r_multiple(position: Position, mark: float) -> Optional[float]:
    """현재가 기준 R-multiple = **execution_r**(avg_entry + initial_sl). add-on 판정용.

    IMP-297: 단일 출처 `r_multiples.execution_r` 로 위임 (기존 공식과 동일 — 행동 무변경).
    """
    from engine.execution.r_multiples import execution_r
    return execution_r(position, mark)


def _position_style(position: Position) -> str:
    style = getattr(position, "trade_style", "scalp") or "scalp"
    return str(getattr(style, "value", style) or "scalp")


@dataclasses.dataclass(frozen=True)
class AddonDecision:
    should_add: bool
    qty: float = 0.0
    new_stop_loss: Optional[float] = None
    leg_index: int = 0
    persona: str = ""
    reason: str = ""


def evaluate_addon(
    position: Position,
    mark: float,
    *,
    signal_side: str,
    enabled: Optional[bool] = None,
) -> AddonDecision:
    """동방향 시그널 재발화 시점에 호출. 추매 여부 + 수량 + 새 SL 결정.

    parameters
    ----------
    position : 기존 포지션 (broker._positions[symbol])
    mark     : 현재가 (시그널 entry_price)
    signal_side : "long" / "short" — 신규 시그널 방향
    """
    if enabled is None:
        enabled = is_addon_enabled()
    if not enabled:
        return AddonDecision(False, reason="disabled")

    # 1. 같은 방향 확인
    side_str = position.side.value if hasattr(position.side, "value") else str(position.side)
    if side_str.lower() != signal_side.lower():
        return AddonDecision(False, reason="opposite_side")

    # 2. 페르소나 정책 조회
    core = _core_persona(position.signal_engine or "")
    policy = _POLICY.get(core)
    if policy is None:
        return AddonDecision(False, persona=core, reason=f"persona_{core}_blocked")

    # 3. Persona leg cap
    current_legs = position.pyramid_legs
    if current_legs >= policy["max_legs"]:
        return AddonDecision(False, persona=core, reason="max_legs_reached")

    # 3-b. Tier authority cap (BTC / major alt / small alt)
    tier_policy = resolve_tier_policy(
        position.symbol,
        _position_style(position),
        "neutral",
    )
    if not tier_policy.allows_action("ADD_PARTIAL"):
        return AddonDecision(
            False,
            persona=core,
            reason=tier_policy.block_reason_for_action("ADD_PARTIAL"),
        )
    if current_legs >= tier_policy.max_pyramid_legs:
        return AddonDecision(
            False,
            persona=core,
            reason=f"tier_policy:{tier_policy.tier}:max_pyramid_legs",
        )

    # 4. R-multiple 트리거
    r = _compute_r_multiple(position, mark)
    if r is None:
        return AddonDecision(False, persona=core, reason="r_unavailable")
    r_required = policy["r_triggers"][current_legs]
    if r < r_required:
        return AddonDecision(
            False, persona=core,
            reason=f"r={r:.2f}<{r_required:.2f}",
        )

    # 5. TP1 이미 도달했으면 금지 (감량 국면)
    if position.tp1_hit or position.partial_tp1_done:
        return AddonDecision(False, persona=core, reason="tp1_already_hit")

    # 6. 수량 산출
    qty_ratio, cap_reason = tier_policy.clamp_addon_ratio(policy["qty_ratios"][current_legs])
    base_qty = position.initial_quantity if position.initial_quantity > 0 else position.quantity
    add_qty = base_qty * qty_ratio
    if add_qty <= 0:
        return AddonDecision(False, persona=core, reason="qty_nonpositive")

    # 7. 총 누적 한도 (hard-cap)
    max_total_mult = _env_float("CRYPTO_ADDON_MAX_TOTAL_QTY_MULT", 2.0)
    if base_qty > 0:
        projected_total = position.quantity + add_qty
        if projected_total > base_qty * max_total_mult:
            return AddonDecision(
                False, persona=core,
                reason=f"total_qty_cap_{projected_total:.4f}>{base_qty * max_total_mult:.4f}",
            )

    # 8. SL raise — 직전 평균진입가 (현재 entry) 로 끌어올림
    #    LONG: 새 SL = max(현재 SL, 현재 entry_price)
    #    SHORT: 새 SL = min(현재 SL, 현재 entry_price)
    new_sl = position.stop_loss
    if position.side == PositionSide.LONG:
        if position.stop_loss is None or position.entry_price > position.stop_loss:
            new_sl = position.entry_price
    else:
        if position.stop_loss is None or position.entry_price < position.stop_loss:
            new_sl = position.entry_price

    reason = f"R={r:.2f}≥{r_required:.2f}"
    if cap_reason:
        reason = f"{reason};{cap_reason}"

    return AddonDecision(
        should_add=True,
        qty=add_qty,
        new_stop_loss=new_sl,
        leg_index=current_legs + 1,
        persona=core,
        reason=reason,
    )


__all__ = ["AddonDecision", "evaluate_addon", "is_addon_enabled"]
