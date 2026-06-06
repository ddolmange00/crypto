"""Partial Exit — TP1 부분익절 + SL→BE 이동 + partial_tp1_done flag.

⭐ 2026-05-23 cranky-wilbur Phase A: STOCKBOT 청산 알고리즘 포팅.

학술 backing:
  - Van Tharp (1998) "Trade Your Way to Financial Freedom" — Position sizing
  - STOCKBOT_V2/utils/trade_logger.mark_partial_tp1_done() 패턴 참조

핵심 동작:
  TP1 hit 시 → 수량 × CRYPTO_PARTIAL_TP1_PCT (default 0.30) 익절
            → 잔여 50% SL을 BE(진입가)로 이동
            → partial_tp1_done = True (영속 flag → 중복 차단)

env 게이트:
  CRYPTO_PARTIAL_TP1_ENABLED (default ON)
  CRYPTO_PARTIAL_TP1_PCT     (default 0.30)

주의: PositionMonitor.check_and_act 의 기존 TP1 분기는 SCALP 50% / SWING 33% 비율을
유지한다 (settings.scalp_tp1_qty_pct / swing_tp1_qty_pct). 본 모듈은 standalone API
로서 (a) executor 직접 호출 경로 (b) PositionMonitor 외부 호출 경로에서 사용.
PositionMonitor 의 TP1 분기 종료 시점에 partial_tp1_done 도 함께 갱신된다.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Optional

from engine.execution.base import Position, PositionSide, sl_mutation_lock_enabled

logger = logging.getLogger(__name__)

DEFAULT_PARTIAL_PCT = 0.30


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        v = float(raw)
        if v != v or v <= 0 or v > 1:
            return default
        return v
    except (TypeError, ValueError):
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off"}


def is_enabled() -> bool:
    return _env_bool("CRYPTO_PARTIAL_TP1_ENABLED", True)


def get_partial_pct() -> float:
    """TP1 부분익절 비율 (default 0.30)."""
    return _env_float("CRYPTO_PARTIAL_TP1_PCT", DEFAULT_PARTIAL_PCT)


# AB-0027 D6 slice2: partial-TP pct 의 vol_state 적응 (off/observe/enforce).
# 하드코딩 안전 clamp — pct 가 절대 1.0 도달 못 하게(전량청산=TP2 runner 파괴 차단) + 최소 10% 보장.
_PARTIAL_PCT_FLOOR = 0.10
_PARTIAL_PCT_CEIL = 0.99


def _exit_vol_partial_mode() -> str:
    """off | observe | enforce. default off(무영향)."""
    raw = os.environ.get("CRYPTO_EXIT_VOL_PARTIAL_MODE", "off").strip().lower()
    return raw if raw in ("off", "observe", "enforce") else "off"


def apply_vol_state_to_partial_pct(base_pct: float, vol_state: Optional[str]) -> float:
    """D6: TP1 부분익절 pct 를 vol_state 로 적응. off/observe → base 그대로(곱 라인 미실행=byte-identical).

    enforce → base × partial_pct_vol_factor(panic 더 잠금 / calm 덜), **하드코딩 clamp [0.10,0.99]**
    (env-immune; pct≥1.0=전량청산 masquerade 차단, ≤0.10=TP1 무의미 방지). vol_state None/factor 1.0 → 무변경.
    """
    mode = _exit_vol_partial_mode()
    if mode == "off" or vol_state is None:
        return base_pct
    try:
        from engine.signal.threshold_resolver import partial_pct_vol_factor
        factor = partial_pct_vol_factor(vol_state)
    except Exception:  # noqa: BLE001 — 실패 시 무변경(보수)
        return base_pct
    if not (factor == factor and factor > 0) or factor == 1.0:
        return base_pct
    adjusted = max(_PARTIAL_PCT_FLOOR, min(_PARTIAL_PCT_CEIL, base_pct * factor))
    if mode == "observe":
        logger.info("[exit_vol] partial pct %.3f->%.3f vol=%s (observe, 무적용)",
                    base_pct, adjusted, vol_state)
        return base_pct   # observe: 무변경
    logger.info("[exit_vol] partial pct %.3f->%.3f vol=%s (enforce)", base_pct, adjusted, vol_state)
    return adjusted


@dataclass(frozen=True)
class ExitAction:
    """부분 청산 액션 — 호출자가 실제 broker.submit_order 실행 책임."""
    symbol: str
    side: str            # "long" 또는 "short" (Position side)
    exit_qty: float      # 청산 수량
    exit_price: float    # 시장가
    new_sl: float        # BE 이동된 새 SL (진입가)
    reason: str          # "partial_tp1"
    detail: str


def apply_partial_tp1(
    position: Position,
    current_price: float,
) -> Optional[ExitAction]:
    """TP1 부분익절 결정 — 실제 주문은 호출자가 실행한다.

    조건:
      1. CRYPTO_PARTIAL_TP1_ENABLED ON
      2. position.partial_tp1_done == False (중복 차단)
      3. position.take_profit_1 != None
      4. current_price 가 TP1 hit
      5. position.quantity > 0

    Returns: ExitAction 또는 None.

    호출자 책임:
      ExitAction 수령 후 reduce_only 주문 실행 → 성공 시
      position.partial_tp1_done = True 및 position.stop_loss = secured BE target
      를 in-place 갱신해야 한다.
    """
    if not is_enabled():
        return None
    if position.partial_tp1_done:
        return None
    if position.quantity <= 0:
        return None
    if position.take_profit_1 is None:
        return None
    if current_price is None or current_price <= 0:
        return None
    if position.entry_price is None or position.entry_price <= 0:
        return None

    is_long = position.side == PositionSide.LONG
    tp1 = position.take_profit_1
    tp1_hit = (is_long and current_price >= tp1) or \
              (not is_long and current_price <= tp1)
    if not tp1_hit:
        return None

    pct = get_partial_pct()
    exit_qty = position.quantity * pct
    if exit_qty <= 0:
        return None

    side_str = "long" if is_long else "short"
    try:
        from engine.execution.breakeven_r import ratchet_breakeven_stop
        new_sl = ratchet_breakeven_stop(position)
    except Exception as exc:  # noqa: BLE001
        logger.warning("partial_tp1 breakeven ratchet failed %s: %s", position.symbol, exc)
        new_sl = position.entry_price
    if new_sl is None:
        new_sl = position.entry_price

    return ExitAction(
        symbol=position.symbol,
        side=side_str,
        exit_qty=exit_qty,
        exit_price=current_price,
        new_sl=new_sl,
        reason="partial_tp1",
        detail=f"partial TP1 {int(pct * 100)}% @ {current_price:.4f} "
               f"(TP1={tp1:.4f}) → SL→BE({new_sl:.4f})",
    )


def mark_partial_tp1_done(position: Position) -> None:
    """ExitAction 실제 체결 후 호출 — flag 및 SL→BE 영속화."""
    position.partial_tp1_done = True
    position.tp1_hit = True
    if position.entry_price is not None and position.entry_price > 0:
        try:
            from engine.execution.breakeven_r import ratchet_breakeven_stop
            new_sl = ratchet_breakeven_stop(position)
        except Exception as exc:  # noqa: BLE001
            logger.warning("mark_partial_tp1_done BE ratchet failed %s: %s", position.symbol, exc)
            new_sl = position.entry_price
        # IMP-SLLOCK: partial TP1 후 BE 이동도 락 하 no-retreat. stub(test)/OFF → legacy.
        _be_val = new_sl if new_sl is not None else position.entry_price
        if sl_mutation_lock_enabled() and hasattr(position, "set_stop_loss"):
            position.set_stop_loss(_be_val)
        else:
            position.stop_loss = _be_val
