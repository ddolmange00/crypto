"""IMP-101 — Orphan position adoption (2026-05-24, dynamic refactor 2026-05-24).

목적
====
거래소 reconcile (IMP-100) 또는 사용자 수동 진입으로 봇 장부에 들어온 현재
보유 포지션 중 ``stop_loss is None`` 또는 ``signal_engine == ""`` 인 포지션을
외부 진입 포지션으로 편입한다. 여기서는 trade_log 를 추정해서 쓰지 않고,
현재 Binance 에 살아 있는 포지션에 한해 SL/TP/persona metadata 만 부여한다.

동적 SL/TP 산출 규칙 (모두 snapshot 에서 계산, 하드코딩 X)
=========================================================
입력
- ATR_15m (변동성 절대값)
- vol_bp = ATR/mark × 10000 (변동성 상대값, basis points)
- ADX(15m) (추세 강도)
- 1h EMA50 정렬 (with-trend vs counter-trend)
- Tier (BTC / Major-alt / Small-alt)

페르소나 (4 라우팅)
- SWING_TREND  : ADX≥25 & with-trend  → 와이드 SL(2.0×ATR) / TP1=1.5R / TP2=4.0R (runner)
- COUNTER_SCALP: counter-trend          → 매우 타이트 0.9/0.8/1.5
- SCALP_REVERT : ADX<18 (횡보)         → 빠른 익절 1.0/0.7/1.4
- SCALP_BURST  : 기본                  → 1.5/1.2/2.5

회귀 보정
- vol_bp>100 (고변동) → SL ×1.20 (스탑헌트 방어)
- vol_bp<30  (squeeze)→ SL ×0.90
- Small-alt          → SL ×0.85, TP2 ×0.90
- BTC + SWING_TREND  → TP2 ×1.10 (BTC 추세 잘 탐)

안전망 (env bounds — 값이 아니라 [min, max] 만 강제)
- CRYPTO_ADOPT_SL_MULT_MIN / MAX  (default 0.5 / 4.0)
- CRYPTO_ADOPT_TP_MULT_MIN / MAX  (default 0.3 / 6.0)
- CRYPTO_ADOPT_MAX_SL_PCT (default 0.05 = 5% equity-risk hard cap)

Persona enum 은 string 으로 signal_engine 필드에 기록 → trade_logger 분석 가능.
Phase 6-C IMP-087 PositionPersona 엔진 도입 시 본 모듈의 분류 로직을 인계.
Phase 6-F IMP-097 Bayesian threshold 도입 시 페르소나 배수 자체가 online update 대상.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from engine.execution.base import Position, PositionSide, sl_mutation_lock_enabled
from engine.execution.persona_classifier import (
    PERSONA_COUNTER_SCALP as _CORE_COUNTER,
    PERSONA_SCALP_BURST as _CORE_BURST,
    PERSONA_SCALP_REVERT as _CORE_REVERT,
    PERSONA_SWING_TREND as _CORE_SWING,
    classify_persona,
    derive_levels,
)

logger = logging.getLogger("position_adopter")

# adopt 식별을 위해 ADOPTED_ 접두사 부여 — trade_logger 분석 시 분리 가능
PERSONA_SWING_TREND = f"ADOPTED_{_CORE_SWING}"
PERSONA_SCALP_BURST = f"ADOPTED_{_CORE_BURST}"
PERSONA_SCALP_REVERT = f"ADOPTED_{_CORE_REVERT}"
PERSONA_COUNTER_SCALP = f"ADOPTED_{_CORE_COUNTER}"

_PERSONA_TO_ADOPTED = {
    _CORE_SWING: PERSONA_SWING_TREND,
    _CORE_BURST: PERSONA_SCALP_BURST,
    _CORE_REVERT: PERSONA_SCALP_REVERT,
    _CORE_COUNTER: PERSONA_COUNTER_SCALP,
}


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off"}


def is_orphan_position(position: Position) -> bool:
    """Return True when a position lacks metadata required for automatic management."""
    if position.stop_loss is None:
        return True
    if not position.signal_engine:
        return True
    return False


def find_orphan_position_symbols(positions: Dict[str, Position]) -> List[str]:
    """List symbols that must not be treated as normal managed positions."""
    return [
        symbol
        for symbol, position in positions.items()
        if is_orphan_position(position)
    ]


def is_apply_enabled() -> bool:
    """Whether current exchange positions may receive management metadata.

    This does not write trade-log open/close records. It only lets the bot add
    risk-management metadata to positions that already exist in broker.positions.
    """
    return _env_bool("CRYPTO_ADOPTION_ENABLED", True)


def is_entry_block_on_orphan_enabled() -> bool:
    """Gap1 (2026-06-04 codex-safety): 관리되지 않는 orphan 이 존재하는 동안 신규 진입을
    차단할지 토글.

    scan path(_run_scan_once)는 IMP-101 블록으로 이미 '미관리 orphan 잔존 시 신규 진입 차단'
    불변식을 적용하지만, WS scalp 진입 경로(_ws_kline_consumer)는 별도 함수라 같은 불변식이
    빠져 있었다(codex S1). 이 플래그로 WS 경로에도 동일 불변식을 적용해 미관리 포지션 위에
    추가 노출이 쌓이는 것을 막는다. adoption(SL/TP 부여)은 snapshot 을 가진 스캔 루프가 수행
    → 관리되면 자동 해제. default ON. =0/false/no/off 시 기존 WS 동작(차단 안 함, 롤백).
    """
    return _env_bool("CRYPTO_WS_ORPHAN_ENTRY_BLOCK", True)


def compute_dynamic_levels(
    position: Position,
    snap: Any,
    *,
    atr_period: int = 14,
) -> Optional[Tuple[str, float, float, float, float]]:
    """동적 (persona, sl, tp1, tp2, atr) 산출. 산출 불가 시 None.

    IMP-087: persona_classifier 모듈 위임 (DRY). adopt 식별을 위해 페르소나 이름에
    ADOPTED_ 접두사 부여.
    """
    is_long = position.side == PositionSide.LONG
    result = classify_persona(
        snap, symbol=position.symbol, is_long=is_long, atr_period=atr_period,
    )
    if result is None:
        return None
    core_persona, sl_m, tp1_m, tp2_m, atr_val = result
    mark = float(getattr(snap, "mark_price", 0) or position.entry_price)
    if mark <= 0:
        mark = position.entry_price
    sl, tp1, tp2 = derive_levels(
        entry_price=position.entry_price,
        is_long=is_long,
        mark_price=mark,
        atr_val=atr_val,
        sl_mult=sl_m, tp1_mult=tp1_m, tp2_mult=tp2_m,
        max_sl_pct=_env_float("CRYPTO_ADOPT_MAX_SL_PCT", 0.05),
    )
    persona = _PERSONA_TO_ADOPTED.get(core_persona, f"ADOPTED_{core_persona}")
    return persona, sl, tp1, tp2, atr_val


def adopt_orphan_positions(
    positions: Dict[str, Position],
    snapshots_by_symbol: Dict[str, Any],
    *,
    enabled: Optional[bool] = None,
    now: Optional[datetime] = None,
    atr_period: Optional[int] = None,
) -> List[str]:
    """고아 포지션에 **동적** SL/TP/persona 부여. 인수된 symbol 리스트 반환.

    환경변수:
      - CRYPTO_ADOPTION_ENABLED (default 1; current exchange position management)
      - CRYPTO_ADOPT_ATR_PERIOD (default 14)
      - CRYPTO_ADOPT_SL_MULT_MIN/MAX, CRYPTO_ADOPT_TP_MULT_MIN/MAX (안전 bound)
      - CRYPTO_ADOPT_MAX_SL_PCT (entry 대비 SL 거리 hard-cap, default 5%)
    """
    if enabled is None:
        enabled = is_apply_enabled()
    if not enabled:
        return []
    if atr_period is None:
        atr_period = int(_env_float("CRYPTO_ADOPT_ATR_PERIOD", 14.0))
    if now is None:
        now = datetime.now(timezone.utc)

    adopted: List[str] = []
    orphan_count = sum(1 for p in positions.values() if is_orphan_position(p))
    if orphan_count > 0:
        logger.info("IMP-101 — %d orphan(s) detected, attempting adoption", orphan_count)
    for symbol, position in positions.items():
        if not is_orphan_position(position):
            continue
        snap = snapshots_by_symbol.get(symbol)
        if snap is None:
            logger.info("IMP-101 — %s NO SNAPSHOT, defer", symbol)
            continue
        candles_15m = getattr(snap, "candles_15m", ()) or ()
        if len(candles_15m) < atr_period + 1:
            logger.info(
                "IMP-101 — %s candles_15m=%d (<%d), defer",
                symbol, len(candles_15m), atr_period + 1,
            )
            continue
        result = compute_dynamic_levels(position, snap, atr_period=atr_period)
        if result is None:
            logger.info("IMP-101 — %s compute_dynamic_levels returned None, defer", symbol)
            continue
        persona, sl, tp1, tp2, atr_val = result

        # IMP-SLLOCK: orphan adoption SL 도 락 하 no-retreat. orphan 이 이미 더 타이트한 SL 을
        # 가졌으면(=signal_engine 누락만으로 orphan 판정) 그것을 유지(후퇴 금지=안전). stop_loss
        # None orphan 은 fresh set 으로 허용. initial_stop_loss(R 기준선)는 실제 적용 SL 과 일치시킴.
        if sl_mutation_lock_enabled() and hasattr(position, "set_stop_loss"):
            position.set_stop_loss(sl)
        else:
            position.stop_loss = sl
        position.take_profit_1 = tp1
        position.take_profit_2 = tp2
        position.initial_stop_loss = position.stop_loss
        if not position.signal_engine:
            position.signal_engine = persona
        if position.opened_at is None:
            position.opened_at = now
        if position.initial_quantity == 0.0:
            position.initial_quantity = position.quantity

        adopted.append(symbol)
        logger.info(
            "IMP-101 ADOPTED %s persona=%s side=%s entry=%.6f "
            "SL=%.6f TP1=%.6f TP2=%.6f ATR(15m,%d)=%.6f",
            symbol, persona, position.side.value, position.entry_price,
            sl, tp1, tp2, atr_period, atr_val,
        )

    return adopted


__all__ = [
    "adopt_orphan_positions",
    "compute_dynamic_levels",
    "find_orphan_position_symbols",
    "is_apply_enabled",
    "is_entry_block_on_orphan_enabled",
    "is_orphan_position",
    "PERSONA_SWING_TREND",
    "PERSONA_SCALP_BURST",
    "PERSONA_SCALP_REVERT",
    "PERSONA_COUNTER_SCALP",
]
