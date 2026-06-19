"""engine/execute/execution/price_metrics.py — IMP-326 (검수 #9) 가격 bps 공식 SSOT (neutral).

분산돼 있던 **상대 bps((a−b)/b·1e4)** 공식을 단일 출처로 모은다. execution(position_monitor·
binance_virtual)·review(trade_logger) 모두 import 하는 **저수준 neutral 모듈**(타 모듈 import 0)
→ #9(공식 3중복) + #10(execution↔review 경계) 동시 완화.

⚠️ **값 보존**: 각 호출부의 *기존 float 산식 form 그대로* 옮긴다(값 무변경).
- `fill_vs_trigger_bps` = `(fill/trigger − 1.0)·1e4` (trade_logger·position_monitor 의 form).
- `adverse_slippage_bps` = side-aware `(fill−ref)/ref·1e4` + 유리방향 0클램프 (binance_virtual fill form).
NaN/Inf/ref≤0 → 안전값(None 또는 0.0). 순수 함수 — 부작용 0.
"""
from __future__ import annotations

import math
from typing import Optional


def fill_vs_trigger_bps(fill_price: float, trigger_price: Optional[float]) -> Optional[float]:
    """체결가 vs 트리거(판단)가 상대 bps = (fill/trigger − 1)·1e4. 부호 보존.

    IMP-310 SSOT 를 neutral 모듈로 이전(동일 산식). trigger None/≤0/비유한 → None(측정 불가).
    """
    try:
        if trigger_price is None:
            return None
        tp = float(trigger_price)
        fp = float(fill_price)
        if not (math.isfinite(tp) and math.isfinite(fp)) or tp <= 0:
            return None
        bps = (fp / tp - 1.0) * 10_000.0
        return bps if math.isfinite(bps) else None
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def adverse_slippage_bps(fill_price: float, ref_price: float, side: str) -> float:
    """side-aware **불리 방향** 체결 슬리피지 bps. BUY/LONG: (fill−ref)/ref·1e4,
    SELL/SHORT: (ref−fill)/ref·1e4. 유리 방향(음수)은 0 클램프(walk_slippage_bps 규약 일치).

    binance_virtual `_build_fill` 의 기존 inline 산식과 동일(값 보존). ref≤0/비유한 → 0.0.
    """
    try:
        ref = float(ref_price)
        fp = float(fill_price)
        if not (math.isfinite(ref) and math.isfinite(fp)) or ref <= 0:
            return 0.0
        if str(getattr(side, "value", side)).upper() in ("BUY", "LONG"):
            adv = (fp - ref) / ref * 10_000.0
        else:
            adv = (ref - fp) / ref * 10_000.0
        return max(0.0, adv) if math.isfinite(adv) else 0.0
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0


__all__ = ["fill_vs_trigger_bps", "adverse_slippage_bps"]
