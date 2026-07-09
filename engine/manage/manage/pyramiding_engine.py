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
- **default ON**(대표님 2026-07-09 활성) — 4조건(evaluate_addon)+rebound+risk_engine 게이트가 선별. env=0 롤백.

페르소나별 정책 (코드 SSOT, env는 ON/OFF + global hard-cap만)
==============================================================
SWING_TREND   : max 3 legs, R thresholds [1.0, 2.0, 3.0], qty ratios [0.5, 0.3, 0.2]
SCALP_BURST   : max 1 leg,  R thresholds [1.0],            qty ratios [0.5]
SCALP_REVERT  : 금지 (mean-revert 는 더 못 감)
COUNTER_SCALP : 금지 (역추세 위험 가중)
ADOPTED_*     : 본체 페르소나 정책 그대로 (접두사 제거 후 매핑)

환경변수
- CRYPTO_ADDON_ENABLED (default 1 = ON, 2026-07-09; =0 롤백)
- CRYPTO_ADDON_MAX_TOTAL_QTY_MULT (default 2.0 — initial_quantity 대비 총 누적 한도)
"""
from __future__ import annotations

import dataclasses
import logging
from typing import Any, Optional, Tuple

from engine.execute.execution.base import Position, PositionSide
from engine.manage.manage.persona_classifier import (
    PERSONA_COUNTER_SCALP,
    PERSONA_SCALP_BURST,
    PERSONA_SCALP_REVERT,
    PERSONA_SWING_TREND,
)
from engine.infra.policy.tier_policy_resolver import resolve_tier_policy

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


from engine.infra.common.env import env_bool as _env_bool  # R1: env commons SSOT (byte-identical)


def is_addon_enabled() -> bool:
    """Shared runtime gate for every add-on/pyramiding execution path.

    대표님 2026-07-09 활성: default **ON**(무기 장착, anti-dormancy [[feedback_no_dormant_finish_and_integrate]]).
    불타기 4조건(evaluate_addon)·rebound·risk_engine 전 게이트가 선별 → 무분별 추매 아님. env=0 롤백.
    """
    return _env_bool("CRYPTO_ADDON_ENABLED", True)


from engine.infra.common.env import env_float as _env_float  # R1: env commons SSOT (byte-identical)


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
    from engine.execute.execution.r_multiples import execution_r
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
    trend_aligned: Optional[bool] = None,
    news_adverse: bool = False,
    rebound_confirmed: Optional[bool] = None,
) -> AddonDecision:
    """동방향 재진입 시점(monitor 반등확인 / scan 재발화)에 호출. 추매 여부 + 수량 + 새 SL 결정.

    parameters
    ----------
    position : 기존 포지션 (broker._positions[symbol])
    mark     : 현재가 (시그널 entry_price)
    signal_side : "long" / "short" — 신규 시그널/포지션 방향

    대표님 4조건 게이트(2026-07-08, None=skip=하위호환·트리거별 면제):
    - trend_aligned : 추세건강. False → block(역행/약추세). None=미평가 skip.
    - news_adverse  : **악재면 차단만**(positive 요구 아님, 도리 "뉴스≠진입게이트" 정합). True → block.
    - rebound_confirmed : "살짝 꺾였다 반등확인"(monitor 전용 트리거). False → block. None=skip(scan 재발화).
    (①수익중 = 아래 R-multiple 트리거로 이미 강제.)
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

    # 3-c. 대표님 4조건 게이트(2026-07-08). None/False default = 하위호환(scan 재발화 트리거는
    #      rebound 면제 → None). news_adverse=악재면 차단만(positive 요구 아님).
    if news_adverse:
        return AddonDecision(False, persona=core, reason="news_adverse")
    if trend_aligned is False:
        return AddonDecision(False, persona=core, reason="trend_unhealthy")
    if rebound_confirmed is False:
        return AddonDecision(False, persona=core, reason="rebound_unconfirmed")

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


def _rebound_retrace_band() -> Tuple[float, float]:
    """"살짝 꺾였다" retrace 밴드 [min,max] R(peak 대비). 관례값+env 튜닝(load-bearing 아님·forward)."""
    lo = _env_float("CRYPTO_ADDON_REBOUND_RETRACE_MIN_R", 0.2)
    hi = _env_float("CRYPTO_ADDON_REBOUND_RETRACE_MAX_R", 1.0)
    return (min(lo, hi), max(lo, hi))


def is_rebound_confirmed(position: Position, mark: float, candles: Any) -> bool:
    """대표님 "살짝 꺾였다 반등확인" — peak(max_favorable_r) 대비 **소폭 되돌림** 발생 AND **반등 캔들**.

    구성(재사용, 신설 금지): peak 대비 retrace ∈ [min,max]R(소폭=추세유지) + `detect_reversal_candles`
    (해머/도지/인글러핑/모닝스타 등). 되돌림 없음(신고가)·과대 되돌림(추세훼손)·데이터 부족 → False.
    monitor 틱에서 산출해 `evaluate_addon(rebound_confirmed=...)` 로 주입.

    ⚠️ cur = **execution_r** — peak(`position.max_favorable_r`)이 monitor 에서 `compute_r_multiple`
    (=execution_r, breakeven_r) 로 갱신되므로 **동일 좌표계**라야 retrace=peak−cur 정합(2-lens 확인:
    favorable_r 로 섞으면 사과-오렌지). ⚠️ 의존성(2-lens S3): max_favorable_r 갱신은 monitor 에서
    triple_barrier(_tb) enabled 시에만 → _tb OFF 면 peak stale/None → rebound False(fail-closed, 안전방향).
    _tb default ON.
    """
    try:
        from engine.execute.execution.r_multiples import execution_r
        cur_r = execution_r(position, mark)
    except Exception:  # noqa: BLE001
        return False
    if cur_r is None:
        return False
    peak_r = getattr(position, "max_favorable_r", None)
    if peak_r is None:
        return False
    try:
        retrace = float(peak_r) - float(cur_r)
    except (TypeError, ValueError):
        return False
    lo, hi = _rebound_retrace_band()
    if not (lo <= retrace <= hi):
        return False  # 되돌림 없음(신고가) 또는 과대(추세훼손) → 반등 트리거 아님
    side = position.side.value if hasattr(position.side, "value") else str(position.side)
    try:
        from engine.observe.analysis.reversal_candle import detect_reversal_candles
        return bool(detect_reversal_candles(list(candles or ()), side=str(side).lower()))
    except Exception:  # noqa: BLE001
        return False


__all__ = ["AddonDecision", "evaluate_addon", "is_addon_enabled", "is_rebound_confirmed"]
