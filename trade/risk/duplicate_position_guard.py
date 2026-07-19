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


def _signal_is_leg2(signal: Any) -> bool:
    """scenario/zone leg2 의도 여부 (reason · entry_factors · coid · fire_mode 힌트)."""
    if signal is None:
        return False
    reason = str(getattr(signal, "reason", "") or "").lower()
    if "leg2" in reason or "leg 2" in reason:
        return True
    factors = getattr(signal, "entry_factors", None) or ()
    try:
        for f in factors:
            if "leg2" in str(f).lower():
                return True
    except Exception:  # noqa: BLE001
        pass
    coid = str(getattr(signal, "client_order_id", "") or "").lower()
    # sc-* coid 는 leg 를 seed 에 넣지만 hash 라 직접 매칭 불가 — fire_mode/setup 보조
    sc = getattr(signal, "setup_conditions", None)
    if isinstance(sc, dict):
        leg = str(sc.get("leg") or sc.get("scenario_leg") or "").lower()
        if leg in ("leg2", "2", "enter2"):
            return True
        if float(sc.get("is_leg2") or 0) >= 1.0:
            return True
    # explicit attr if ever added
    if str(getattr(signal, "scenario_leg", "") or "").lower() in ("leg2", "2"):
        return True
    return False


def _position_side_l(pos: Any) -> str:
    if pos is None:
        return ""
    if isinstance(pos, Mapping):
        s = pos.get("side") or pos.get("position_side") or ""
    else:
        s = getattr(pos, "side", None) or ""
        if hasattr(s, "value"):
            s = s.value
    s = str(s or "").strip().lower()
    if s in ("buy", "long"):
        return "long"
    if s in ("sell", "short"):
        return "short"
    return s


def is_intentional_scale_in_add(
    signal: Any,
    broker_positions: Any,
) -> Tuple[bool, str]:
    """OWNER A3: 동일 symbol 동방향 scale-in leg2 는 중복 진입이 아니라 **계획된 2차**.

    · leg2 의도 신호 + 기존 포지션 동방향 → (True, reason) = 가드 통과 권장
    · 그 외 → (False, reason)
    ladder resting LIMIT(INTENT_LADDER_LEG2) 는 이 경로를 안 탐 — MARKET ENTER_2 용.
    """
    if signal is None:
        return False, "no_signal"
    if not _signal_is_leg2(signal):
        return False, "not_leg2"
    lp = str(getattr(signal, "leg_policy", "") or "").strip().lower().replace("-", "_")
    # scale_in 이거나 시나리오 fire 라벨(레거시 ZoneScenario / ScenarioFire) 이면 허용
    eng = str(getattr(signal, "engine_name", "") or "")
    if lp not in ("scale_in", "ladder", "two_leg", "2leg") and eng not in (
        "ZoneScenario", "ScenarioFire",
    ):
        return False, "not_scale_in_policy"
    target = _normalize_symbol(getattr(signal, "symbol", ""))
    side_l = str(getattr(signal, "side", "") or "").strip().lower()
    if side_l in ("buy",):
        side_l = "long"
    elif side_l in ("sell",):
        side_l = "short"
    if not target or side_l not in ("long", "short"):
        return False, "bad_symbol_side"
    found = False
    for pos in _iter_positions(broker_positions):
        sym, qty = _position_symbol_qty(pos)
        if sym != target or qty <= 0:
            continue
        found = True
        ps = _position_side_l(pos)
        if ps and ps != side_l:
            return False, f"opposite_side_open({ps})"
        return True, f"scale_in_leg2_same_side(symbol={sym}, qty={qty})"
    if not found:
        return False, "no_parent_position"
    return False, "no_match"
