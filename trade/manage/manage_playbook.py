"""OWNER Phase D — 시나리오/아키타입 관리 playbook (레벨 근접 시 액션 표).

틱마다 즉흥 if 가 아니라 playbook + ManageContext 로 분기.
액션은 제안만 — 실제 청산/수정은 position_monitor·risk gate 소유.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple  # noqa: F401 — Tuple used


# 허용 액션 (OWNER §4-2)
HOLD = "HOLD"
PARTIAL_TP = "PARTIAL_TP"
FULL_EXIT = "FULL_EXIT"
TIGHTEN_SL = "TIGHTEN_SL"
TRAIL = "TRAIL"
ADD_PYRAMID = "ADD_PYRAMID"
EXTEND_TARGET = "EXTEND_TARGET"
DOWNGRADE_HORIZON = "DOWNGRADE_HORIZON"


@dataclass
class LevelTouch:
    """레벨 근접 이벤트."""
    price: float
    kind: str          # fib | swing | ema | bb | vpvr | liq | plan_target | plan_invalidation
    side_of_book: str  # above | below
    distance_atr: float = 0.0
    level_id: str = ""


@dataclass
class ManageContext:
    """관리 틱 입력(OWNER §4-1 최소 필드)."""
    symbol: str
    side: str
    entry: float
    qty: float
    live_sl: float
    live_tp: float
    hold_min: float
    trade_style: str
    strategy_id: str = ""
    archetype: str = ""
    scenario_type: str = ""
    favorable_r: Optional[float] = None
    peak_r: Optional[float] = None
    mark: float = 0.0
    atr: float = 0.0
    trend_strength: float = 0.0   # 0..1
    is_exhaustion: bool = False
    nearest_above: List[LevelTouch] = field(default_factory=list)
    nearest_below: List[LevelTouch] = field(default_factory=list)
    plan_invalidation: Optional[float] = None
    plan_targets: List[float] = field(default_factory=list)
    manage_tp_profile: str = ""
    manage_trail_profile: str = ""


@dataclass(frozen=True)
class ManageDecision:
    action: str
    reason: str
    confidence: float = 0.5
    meta: Dict[str, Any] = field(default_factory=dict)


def _side_l(side: str) -> str:
    s = str(side or "").lower()
    if s in ("long", "buy"):
        return "long"
    if s in ("short", "sell"):
        return "short"
    return s


def nearest_levels_from_prices(
    mark: float,
    prices: Sequence[float],
    *,
    atr: float = 0.0,
    kinds: Optional[Sequence[str]] = None,
    max_n: int = 3,
) -> Tuple[List[LevelTouch], List[LevelTouch]]:
    """가격 리스트 → (above, below) 근접 레벨."""
    above: List[LevelTouch] = []
    below: List[LevelTouch] = []
    if not math.isfinite(mark) or mark <= 0:
        return above, below
    atr_v = atr if (math.isfinite(atr) and atr > 0) else mark * 0.01
    for i, p in enumerate(prices):
        try:
            pv = float(p)
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(pv) and pv > 0) or abs(pv - mark) < 1e-12:
            continue
        kind = "level"
        if kinds and i < len(kinds):
            kind = str(kinds[i] or "level")
        dist = abs(pv - mark) / atr_v
        touch = LevelTouch(
            price=pv,
            kind=kind,
            side_of_book="above" if pv > mark else "below",
            distance_atr=float(dist),
            level_id=f"{kind}:{pv:.6g}",
        )
        if pv > mark:
            above.append(touch)
        else:
            below.append(touch)
    above.sort(key=lambda t: t.distance_atr)
    below.sort(key=lambda t: t.distance_atr)
    return above[:max_n], below[:max_n]


def _archetype_pyramid_thresholds(archetype: str, style: str) -> Tuple[float, float, float]:
    """아키타입별 (min_trend, min_fav_r, max_obstacle_atr) — 공격적 불타기 튜닝."""
    arch = str(archetype or "").lower()
    style_l = str(style or "").lower()
    # impulse/breakout: 더 공격적 불타기 (추세 확인 시)
    if "impulse" in arch or "breakout" in arch or "trend_continuation" in arch:
        return (0.45, 0.6, 3.0) if style_l != "scalp" else (0.55, 0.8, 2.0)
    if "sweep" in arch or "vpvr" in arch or "mr" in arch:
        return (0.70, 1.2, 1.8)  # 반전 계열: 불타기 보수
    return (0.55, 0.8, 2.5)


def decide_on_level_touch(ctx: ManageContext) -> ManageDecision:
    """레벨 근접 + 컨텍스트 → 관리 액션 제안.

    우선순위:
      1. plan invalidation 터치 → FULL_EXIT
      2. plan target + momentum fade → PARTIAL_TP / FULL_EXIT
      3. 강한 추세 + 전방 장애물 + 비소진 → ADD_PYRAMID arm 힌트 + TIGHTEN 후보
      4. 그 외 HOLD / TRAIL 힌트
    """
    side = _side_l(ctx.side)
    mark = float(ctx.mark or 0.0)
    atr = float(ctx.atr or 0.0)
    if atr <= 0 and mark > 0:
        atr = mark * 0.01

    # 1) 무효화
    inv = ctx.plan_invalidation
    if inv is not None and mark > 0:
        try:
            inv_f = float(inv)
            near = abs(mark - inv_f) <= max(atr * 0.15, inv_f * 0.0005)
            breached = (mark <= inv_f) if side == "long" else (mark >= inv_f)
            if breached or near:
                return ManageDecision(
                    FULL_EXIT if breached else TIGHTEN_SL,
                    reason="plan_invalidation_touch",
                    confidence=0.9 if breached else 0.7,
                    meta={"invalidation": inv_f},
                )
        except (TypeError, ValueError):
            pass

    # 2) 목표 클러스터
    fav = ctx.favorable_r
    targets_ahead = []
    for t in ctx.plan_targets or []:
        try:
            tf = float(t)
        except (TypeError, ValueError):
            continue
        if side == "long" and tf >= mark:
            targets_ahead.append(tf)
        elif side == "short" and tf <= mark:
            targets_ahead.append(tf)
    if targets_ahead and mark > 0:
        nearest_t = min(targets_ahead, key=lambda x: abs(x - mark))
        if abs(nearest_t - mark) <= max(atr * 0.25, nearest_t * 0.001):
            fade = ctx.is_exhaustion or (ctx.trend_strength < 0.35)
            if fade:
                act = FULL_EXIT if (fav is not None and fav >= 1.5) else PARTIAL_TP
                return ManageDecision(
                    act,
                    reason="plan_target_momentum_fade",
                    confidence=0.75,
                    meta={"target": nearest_t, "fav_r": fav},
                )
            # 공격적: 목표 근접해도 추세 강하면 목표 확장 힌트
            if ctx.trend_strength >= 0.65 and not ctx.is_exhaustion and fav is not None and fav >= 1.0:
                return ManageDecision(
                    EXTEND_TARGET,
                    reason="strong_trend_extend_past_target",
                    confidence=0.6,
                    meta={"target": nearest_t, "fav_r": fav},
                )
            return ManageDecision(
                HOLD,
                reason="plan_target_momentum_ok",
                confidence=0.55,
                meta={"target": nearest_t},
            )

    # 3) 조건부 불타기 arm (전방 장애물 + 추세 + 비소진) — 아키타입 차등
    ahead = ctx.nearest_above if side == "long" else ctx.nearest_below
    obstacle = ahead[0] if ahead else None
    min_tr, min_fav, max_obs = _archetype_pyramid_thresholds(ctx.archetype, ctx.trade_style)
    if (
        not ctx.is_exhaustion
        and ctx.trend_strength >= min_tr
        and fav is not None and fav >= min_fav
        and obstacle is not None
        and obstacle.distance_atr <= max_obs
    ):
        return ManageDecision(
            ADD_PYRAMID,
            reason=f"trend_strong_obstacle_arm_pyramid:{ctx.archetype or 'default'}",
            confidence=0.65,
            meta={
                "obstacle": obstacle.price,
                "obstacle_kind": obstacle.kind,
                "dist_atr": obstacle.distance_atr,
                "require_risk_gate": True,
                "archetype": ctx.archetype,
            },
        )

    # 4) 추세 살아있고 이익 → trail / tighten
    if fav is not None and fav >= 0.5 and not ctx.is_exhaustion:
        if ctx.trend_strength >= 0.45:
            return ManageDecision(
                TRAIL,
                reason="trend_alive_trail",
                confidence=0.6,
                meta={"fav_r": fav, "profile": ctx.manage_trail_profile},
            )
        return ManageDecision(
            TIGHTEN_SL,
            reason="profit_lock_tighten",
            confidence=0.55,
            meta={"fav_r": fav},
        )

    # 5) 스윙: 분단위 salvage 금지 — HOLD 유지(구조 무효만 위에서 처리)
    style = str(ctx.trade_style or "").lower()
    if style == "swing":
        return ManageDecision(HOLD, reason="swing_structure_priority", confidence=0.5)

    return ManageDecision(HOLD, reason="default_hold", confidence=0.4)


def levels_from_snapshot(snapshot: Any, mark: float, *, max_n: int = 6) -> List[float]:
    """D1: levels SSOT / snapshot 에서 후보 레벨 가격 추출 (fail-soft)."""
    prices: List[float] = []
    if snapshot is None:
        return prices
    # common attrs on MarketSnapshot / level maps
    for attr in (
        "key_levels", "sr_levels", "support_levels", "resistance_levels",
        "level_map", "structure_levels",
    ):
        raw = getattr(snapshot, attr, None)
        if raw is None:
            continue
        try:
            if isinstance(raw, dict):
                for v in raw.values():
                    if isinstance(v, (list, tuple)):
                        for x in v:
                            try:
                                prices.append(float(getattr(x, "price", x)))
                            except (TypeError, ValueError):
                                pass
                    else:
                        try:
                            prices.append(float(getattr(v, "price", v)))
                        except (TypeError, ValueError):
                            pass
            elif isinstance(raw, (list, tuple)):
                for x in raw:
                    try:
                        prices.append(float(getattr(x, "price", getattr(x, "mid", x))))
                    except (TypeError, ValueError):
                        pass
        except Exception:  # noqa: BLE001
            continue
    # try levels API if present
    try:
        from trade.levels.api import collect_level_prices  # type: ignore
        extra = collect_level_prices(snapshot, mark)
        if extra:
            prices.extend(float(x) for x in extra if x is not None)
    except Exception:  # noqa: BLE001
        pass
    # dedupe near-equal
    out: List[float] = []
    for p in prices:
        if not math.isfinite(p) or p <= 0:
            continue
        if any(abs(p - q) / max(q, 1e-12) < 1e-5 for q in out):
            continue
        out.append(p)
    return out[: max(1, max_n) * 3]


def build_manage_context_from_position(
    position: Any,
    mark: float,
    *,
    atr: float = 0.0,
    level_prices: Optional[Sequence[float]] = None,
    trend_strength: float = 0.0,
    is_exhaustion: bool = False,
    favorable_r: Optional[float] = None,
    peak_r: Optional[float] = None,
    hold_min: float = 0.0,
    snapshot: Any = None,
) -> ManageContext:
    """Position 객체 → ManageContext (fail-soft 필드)."""
    side = getattr(position, "side", None)
    side_s = getattr(side, "value", side)
    side_s = str(side_s or "").split(".")[-1].lower()
    if side_s in ("buy", "long"):
        side_s = "long"
    elif side_s in ("sell", "short"):
        side_s = "short"
    entry = float(getattr(position, "entry_price", 0) or getattr(position, "avg_entry", 0) or 0)
    sl = float(getattr(position, "stop_loss", 0) or 0)
    tp = float(getattr(position, "take_profit", 0) or getattr(position, "take_profit_1", 0) or 0)
    style = str(getattr(position, "trade_style", "") or "").split(".")[-1].lower()
    arch = str(getattr(position, "exit_archetype", "") or getattr(position, "scenario_type", "") or "")
    levels = list(level_prices or [])
    if not levels and snapshot is not None:
        levels = levels_from_snapshot(snapshot, mark)
    # plan targets: tp + optional tp2
    targets = []
    if tp > 0:
        targets.append(tp)
    tp2 = getattr(position, "take_profit_2", None)
    if tp2 is not None:
        try:
            targets.append(float(tp2))
        except (TypeError, ValueError):
            pass
    # merge plan targets into level candidates
    for t in targets:
        if t > 0 and t not in levels:
            levels.append(t)
    above, below = nearest_levels_from_prices(mark, levels, atr=atr)
    return ManageContext(
        symbol=str(getattr(position, "symbol", "") or ""),
        side=side_s,
        entry=entry,
        qty=float(getattr(position, "quantity", 0) or 0),
        live_sl=sl,
        live_tp=tp,
        hold_min=float(hold_min or 0),
        trade_style=style,
        strategy_id=str(getattr(position, "strategy_id", "") or ""),
        archetype=arch,
        scenario_type=str(getattr(position, "scenario_type", "") or ""),
        favorable_r=favorable_r,
        peak_r=peak_r,
        mark=float(mark or 0),
        atr=float(atr or 0),
        trend_strength=float(trend_strength or 0),
        is_exhaustion=bool(is_exhaustion),
        nearest_above=above,
        nearest_below=below,
        plan_invalidation=float(getattr(position, "structural_sl", None) or sl or 0) or None,
        plan_targets=targets,
        manage_tp_profile=str(getattr(position, "manage_tp_profile", "") or ""),
        manage_trail_profile=str(getattr(position, "manage_trail_profile", "") or ""),
    )


__all__ = [
    "HOLD", "PARTIAL_TP", "FULL_EXIT", "TIGHTEN_SL", "TRAIL",
    "ADD_PYRAMID", "EXTEND_TARGET", "DOWNGRADE_HORIZON",
    "LevelTouch", "ManageContext", "ManageDecision",
    "nearest_levels_from_prices", "decide_on_level_touch",
    "build_manage_context_from_position",
]
