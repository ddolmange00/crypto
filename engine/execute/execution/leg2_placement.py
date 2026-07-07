"""engine/execute/execution/leg2_placement.py — IMP-324 (MVP③ 분할진입) leg2 배치 전략 (순수).

2-leg 스윙 분할진입에서 **leg2(눌림 지정가) 가격을 구조적 지지/저항에서 고르는 pluggable
전략 layer.** 기존 `ladder_plan` 의 고정 `entry∓risk×0.33`(blind fraction) 을 대체.

설계(GPT 상의 2026-06-03): 전략 함수들이 후보(Leg2Candidate) 생성 → selector 가 불변식 통과
후보 중 priority 최상위 1개 채택. structural 후보 우선이나 **없으면 fixed_fraction fallback 으로
leg2 보장**(day·swing 2차진입 필수 — CRYPTO_LADDER_LEG2_ALLOW_FIXED_FALLBACK default ON, 2026-07-07).

⚠️ 순수 계산 — 주문/사이징/상태 변경 0. 실제 leg2 제출은 MVP③-C(pending lifecycle). 본 모듈은
가격만 고른다. risk 합산 cap 은 `leg_risk_budget.allocate_leg_risk` 가 별도 강제.

S1 trap(GPT): ①SHORT 부등호는 LONG mirror — 재사용 금지 ②fib direction 불일치(long 에
downtrend fib = 지지 아닌 저항) → 방향일치 필수 ③leg2 가 SL 관통/근접 금지.

env:
  CRYPTO_LADDER_LEG2_PRIORITY  (default "fib_golden_pocket,fib_deepest_above_sl,nearest_swing")
  CRYPTO_LADDER_LEG2_ALLOW_FIXED_FALLBACK (default 0 — structural 없으면 single-leg)
  CRYPTO_LADDER_LEG2_MIN_ENTRY_GAP_R (0.15 — leg2 가 entry 와 너무 붙으면 add 의미 없음)
  CRYPTO_LADDER_LEG2_MIN_SL_GAP_R    (0.20 — leg2 가 SL 에 붙으면 stop 과 다름없음)
  CRYPTO_LADDER_LEG2_FIB_LOOKBACK_1H (60)
  CRYPTO_LADDER_LEG2_RISK_FRACTION   (0.33 — fixed_fraction 전용, 기존값)
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Callable, List, Optional, Tuple


def _f(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _min_entry_gap_r() -> float:
    v = _f("CRYPTO_LADDER_LEG2_MIN_ENTRY_GAP_R", 0.15)
    return v if v >= 0.0 else 0.15


def _min_sl_gap_r() -> float:
    v = _f("CRYPTO_LADDER_LEG2_MIN_SL_GAP_R", 0.20)
    return v if v >= 0.0 else 0.20


def _fib_lookback_1h() -> int:
    try:
        return max(20, int(_f("CRYPTO_LADDER_LEG2_FIB_LOOKBACK_1H", 60)))
    except (TypeError, ValueError):
        return 60


def _leg2_fraction() -> float:
    v = _f("CRYPTO_LADDER_LEG2_RISK_FRACTION", 0.33)
    return v if 0.0 < v < 1.0 else 0.33


def _allow_fixed_fallback() -> bool:
    # 대표님 2026-07-07: day·swing = 2차진입 필수 → 구조 후보 없어도 고정 fraction fallback 으로
    # leg2 보장(default ON). ladder 자격 자체가 day/swing 로 제한되므로 fallback 영향도 그 두 style 만.
    # OFF(="0") = 구 reject→single-leg 거동(정비/rollback 용).
    return os.getenv("CRYPTO_LADDER_LEG2_ALLOW_FIXED_FALLBACK", "1").strip().lower() in ("1", "true", "yes", "on")


_DEFAULT_PRIORITY = ("fib_golden_pocket", "fib_deepest_above_sl", "nearest_swing")


def _priority() -> Tuple[str, ...]:
    raw = os.getenv("CRYPTO_LADDER_LEG2_PRIORITY", "").strip()
    chain = tuple(s.strip() for s in raw.split(",") if s.strip()) if raw else _DEFAULT_PRIORITY
    if _allow_fixed_fallback() and "fixed_fraction" not in chain:
        chain = chain + ("fixed_fraction",)
    return chain


@dataclass(frozen=True)
class Leg2PlacementContext:
    side: str                 # "long" / "short"
    entry_price: float
    structural_sl: float
    candles_1h: tuple = ()
    atr_1h: Optional[float] = None


@dataclass(frozen=True)
class Leg2Candidate:
    price: float
    strategy: str
    source: str               # "fib_1h" / "swing_1h" / "legacy_fraction"
    level: str                # "fib_0.618" / "swing_low" / "fraction_0.33"
    fallback_used: bool = False
    meta: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Leg2Placement:
    valid: bool
    reason: str
    price: Optional[float]
    selected: Optional[Leg2Candidate]
    candidates: Tuple[Leg2Candidate, ...]
    rejected: Tuple[str, ...]


def _is_long(side: str) -> bool:
    return str(side or "").lower() == "long"


def _risk_dist(ctx: Leg2PlacementContext) -> float:
    return abs(float(ctx.entry_price) - float(ctx.structural_sl))


def passes_invariants(price: float, ctx: Leg2PlacementContext) -> Tuple[bool, str]:
    """leg2 후보 공통 불변식. (ok, reason). SHORT 는 LONG mirror(부등호 반전)."""
    if str(ctx.side or "").lower() not in ("long", "short"):
        return False, "bad_side"   # Codex S2: 공개 함수 직접호출 가드(non-long → short 오취급 방지)
    entry = float(ctx.entry_price)
    sl = float(ctx.structural_sl)
    if not (price > 0 and entry > 0 and sl > 0):
        return False, "nonpositive_price"
    rd = _risk_dist(ctx)
    if rd <= 0:
        return False, "zero_risk_dist"
    is_long = _is_long(ctx.side)
    # 1) 풀백 측 + SL/entry 사이 (long: sl<price<entry / short: entry<price<sl)
    if is_long:
        if not (sl < price < entry):
            return False, "out_of_pullback_band"
    else:
        if not (entry < price < sl):
            return False, "out_of_pullback_band"
    # 2) entry 와 최소 간격 (너무 붙으면 add 의미 없음)
    if abs(entry - price) < rd * _min_entry_gap_r():
        return False, "too_close_to_entry"
    # 3) SL 과 최소 간격 (붙으면 stop 과 다름없음)
    if abs(price - sl) < rd * _min_sl_gap_r():
        return False, "too_close_to_sl"
    return True, "ok"


# ── 전략들 (ctx → 후보 tuple; 불변식 검증은 selector 가) ──────────────────────

def _fib_levels(ctx: Leg2PlacementContext):
    """detect_fib_levels(1h) + 방향일치(long=uptrend/short=downtrend). 불일치/미검출 → None."""
    candles = tuple(ctx.candles_1h or ())
    if len(candles) < _fib_lookback_1h():
        return None
    try:
        from engine.observe.analysis.fibonacci import detect_fib_levels
        fl = detect_fib_levels(candles, lookback=_fib_lookback_1h())
    except Exception:  # noqa: BLE001
        return None
    if fl is None:
        return None
    want = "uptrend" if _is_long(ctx.side) else "downtrend"
    if getattr(fl, "direction", None) != want:
        return None
    return fl


def strat_fib_golden_pocket(ctx: Leg2PlacementContext) -> Tuple[Leg2Candidate, ...]:
    fl = _fib_levels(ctx)
    if fl is None:
        return ()
    out: List[Leg2Candidate] = []
    for ratio in (0.618, 0.5):  # 깊은 쪽(0.618) 우선
        price = fl.levels.get(ratio)
        if price is None:
            continue
        out.append(Leg2Candidate(
            price=float(price), strategy="fib_golden_pocket", source="fib_1h",
            level=f"fib_{ratio}", meta={"direction": fl.direction,
                                        "swing_low": fl.swing_low, "swing_high": fl.swing_high}))
    return tuple(out)


def strat_fib_deepest_above_sl(ctx: Leg2PlacementContext) -> Tuple[Leg2Candidate, ...]:
    """골든포켓 밖이라도 entry~SL 풀백존에 드는 fib 레벨 중 가장 깊은(=SL 쪽) 것."""
    fl = _fib_levels(ctx)
    if fl is None:
        return ()
    is_long = _is_long(ctx.side)
    cands = []
    for ratio, price in fl.levels.items():
        if price is None:
            continue
        p = float(price)
        # 풀백존 내(불변식과 동일 방향) — 깊이 정렬용으로만 1차 필터
        if is_long and not (ctx.structural_sl < p < ctx.entry_price):
            continue
        if (not is_long) and not (ctx.entry_price < p < ctx.structural_sl):
            continue
        cands.append((ratio, p))
    if not cands:
        return ()
    # 가장 깊은 = SL 에 가장 가까운(long: 최저가 / short: 최고가)
    cands.sort(key=lambda rp: rp[1], reverse=not is_long)
    ratio, price = cands[0]
    return (Leg2Candidate(price=price, strategy="fib_deepest_above_sl", source="fib_1h",
                          level=f"fib_{ratio}", meta={"direction": fl.direction}),)


def strat_nearest_swing(ctx: Leg2PlacementContext) -> Tuple[Leg2Candidate, ...]:
    """raw swing 구조: 풀백존 내 entry 에 가장 가까운 swing low(long)/high(short)."""
    candles = tuple(ctx.candles_1h or ())
    if len(candles) < 20:
        return ()
    try:
        from engine.observe.analysis.indicators import find_swing_highs, find_swing_lows
    except Exception:  # noqa: BLE001
        return ()
    is_long = _is_long(ctx.side)
    if is_long:
        lows = [float(getattr(c, "low", 0.0)) for c in candles]
        idxs = find_swing_lows(lows, 3, 3)
        prices = [lows[i] for i in idxs if ctx.structural_sl < lows[i] < ctx.entry_price]
    else:
        highs = [float(getattr(c, "high", 0.0)) for c in candles]
        idxs = find_swing_highs(highs, 3, 3)
        prices = [highs[i] for i in idxs if ctx.entry_price < highs[i] < ctx.structural_sl]
    if not prices:
        return ()
    # entry 에 가장 가까운(=얕은 눌림, 체결 가능성↑)
    prices.sort(key=lambda p: abs(ctx.entry_price - p))
    return (Leg2Candidate(price=float(prices[0]), strategy="nearest_swing", source="swing_1h",
                          level="swing_low" if is_long else "swing_high"),)


def strat_fixed_fraction(ctx: Leg2PlacementContext) -> Tuple[Leg2Candidate, ...]:
    """기존 blind fraction (env 명시 시만 — fallback_used=True). entry∓risk×frac."""
    rd = _risk_dist(ctx)
    if rd <= 0:
        return ()
    frac = _leg2_fraction()
    price = ctx.entry_price - rd * frac if _is_long(ctx.side) else ctx.entry_price + rd * frac
    return (Leg2Candidate(price=float(price), strategy="fixed_fraction", source="legacy_fraction",
                          level=f"fraction_{frac}", fallback_used=True),)


_STRATEGIES: dict = {
    "fib_golden_pocket": strat_fib_golden_pocket,
    "fib_deepest_above_sl": strat_fib_deepest_above_sl,
    "nearest_swing": strat_nearest_swing,
    "fixed_fraction": strat_fixed_fraction,
}


def select_leg2_placement(ctx: Leg2PlacementContext) -> Leg2Placement:
    """priority chain 순회 → 불변식 통과 첫 후보 채택. 없으면 valid=False(single-leg)."""
    if ctx.side not in ("long", "short"):
        return Leg2Placement(False, "bad_side", None, None, (), ())
    all_cands: List[Leg2Candidate] = []
    rejected: List[str] = []
    for name in _priority():
        fn = _STRATEGIES.get(name)
        if fn is None:
            continue
        try:
            cands = fn(ctx)
        except Exception as exc:  # noqa: BLE001 — 전략 실패는 skip(보수)
            rejected.append(f"{name}:exc:{exc}")
            continue
        for c in cands:
            all_cands.append(c)
            ok, why = passes_invariants(c.price, ctx)
            if ok:
                return Leg2Placement(True, "ok", c.price, c, tuple(all_cands), tuple(rejected))
            rejected.append(f"{c.strategy}/{c.level}:{why}")
    return Leg2Placement(False, "no_valid_structural_leg2", None, None,
                         tuple(all_cands), tuple(rejected))


__all__ = [
    "Leg2PlacementContext", "Leg2Candidate", "Leg2Placement",
    "select_leg2_placement", "passes_invariants",
    "strat_fib_golden_pocket", "strat_fib_deepest_above_sl",
    "strat_nearest_swing", "strat_fixed_fraction",
]
