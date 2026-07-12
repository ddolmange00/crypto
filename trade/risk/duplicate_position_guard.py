"""engine/risk/risk/duplicate_position_guard.py — 중복 진입 영구 차단.

⭐ 2026-05-23 Phase B 포팅 — STOCKBOT_V2 ``utils/trade_logger.log_paper_shadow_trade``
중복 BUY 가드 패턴 mirror (011200 18건 / 055550 11건 중복 누적 사고 영구 방지).

목적
- 같은 symbol 에 미청산 position 이 이미 있을 때 신규 entry 차단.
- 여러 scanner / 시그널 엔진이 같은 종목 동시 fire 시 중복 누적 차단.
- broker 종류 무관 (paper / binance_virtual / live) — Position dict 만 받아 평가.

토글
- env ``CRYPTO_DUPLICATE_GUARD_ENABLED=0`` → 항상 (False, "disabled") 반환

회귀 안전
- broker.positions() 가 dict 든 list 든 모두 허용 (duck typing)
- symbol normalize: upper + strip → 'btcusdt' / 'BTCUSDT ' 동일 처리
- quantity ≤ 0 인 entry 는 청산된 것으로 간주 → 차단 X
"""

from __future__ import annotations

import os
from typing import Any, Iterable, Mapping, Tuple


def is_duplicate_guard_enabled() -> bool:
    raw = os.getenv("CRYPTO_DUPLICATE_GUARD_ENABLED", "1").strip().lower()
    return raw in ("1", "true", "yes", "on")


def _normalize_symbol(sym: Any) -> str:
    if sym is None:
        return ""
    try:
        return str(sym).strip().upper()
    except Exception:  # noqa: BLE001
        return ""


def _iter_positions(broker_positions: Any) -> Iterable[Any]:
    """positions 컨테이너 → iterable.

    허용 형태:
      · dict[str, Position]   → values
      · list[Position]        → 그대로
      · Mapping[str, Any]     → values
      · None / 비어있음       → 빈 iter
    """
    if broker_positions is None:
        return ()
    if isinstance(broker_positions, Mapping):
        return broker_positions.values()
    if isinstance(broker_positions, (list, tuple, set)):
        return broker_positions
    # iterable fallback
    try:
        return iter(broker_positions)
    except TypeError:
        return ()


def _position_symbol_qty(pos: Any) -> Tuple[str, float]:
    """Position 객체에서 (symbol, qty) 추출 — dict / dataclass 모두 허용."""
    if pos is None:
        return "", 0.0
    sym = None; qty = None
    if isinstance(pos, Mapping):
        sym = pos.get("symbol") or pos.get("ticker")
        qty = pos.get("quantity") or pos.get("qty") or pos.get("qty_remaining")
    else:
        sym = getattr(pos, "symbol", None) or getattr(pos, "ticker", None)
        qty = getattr(pos, "quantity", None)
        if qty is None:
            qty = getattr(pos, "qty", None)
        if qty is None:
            qty = getattr(pos, "qty_remaining", None)
    try:
        qty_f = float(qty) if qty is not None else 0.0
    except (TypeError, ValueError):
        qty_f = 0.0
    return _normalize_symbol(sym), qty_f


def is_duplicate_entry(symbol: str, broker_positions: Any) -> Tuple[bool, str]:
    """동일 symbol 의 미청산 position 존재 시 차단 신호.

    Args:
        symbol: 진입 시도 중인 심볼 (정규화 전 형태 허용)
        broker_positions: broker.positions() 반환값 (dict / list / Mapping)

    Returns:
        (is_duplicate, reason)
          · (True,  사유)  → 차단 권장. 호출자가 진입 skip.
          · (False, 사유)  → 진입 허용. 사유는 디버깅용 ("no_open"/"disabled"/...).
    """
    if not is_duplicate_guard_enabled():
        return False, "duplicate_guard_disabled"

    target = _normalize_symbol(symbol)
    if not target:
        # 심볼 자체가 비정상 → 차단보다 호출자 책임. False 반환 + 사유 명시.
        return False, "invalid_symbol_input"

    for pos in _iter_positions(broker_positions):
        sym, qty = _position_symbol_qty(pos)
        if sym == target and qty > 0:
            return True, f"open_position_exists(symbol={sym}, qty={qty})"

    return False, "no_open_position"
