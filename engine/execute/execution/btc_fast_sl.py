"""BTC-only fast SL tightening policy for regime-change response.

This module only ratchets an existing stop closer to price. It never loosens a
stop and never submits an order, so the normal monitor/risk-gated exit path
remains the only execution path.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Optional

from engine.execute.execution.base import PositionSide, sl_mutation_lock_enabled


@dataclass(frozen=True)
class FastSLResult:
    applied: bool
    old_sl: Optional[float]
    new_sl: Optional[float]
    reason: str


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return str(raw).strip().lower() not in ("", "0", "false", "no", "off")


def _env_float(name: str, default: float, *, lo: float, hi: float) -> float:
    raw = os.getenv(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return max(lo, min(hi, float(raw)))
    except (TypeError, ValueError):
        return default


def is_enabled() -> bool:
    return _env_bool("CRYPTO_BTC_FAST_SL_ENABLED", False)


def regime_changed(position: Any) -> bool:
    for name in (
        "regime_changed",
        "regime_change_detected",
        "risk_regime_changed",
        "_btc_fast_regime_change",
    ):
        if bool(getattr(position, name, False)):
            return True
    return False


def get_atr_mult() -> float:
    return _env_float("CRYPTO_BTC_FAST_SL_ATR_MULT", 0.80, lo=0.10, hi=5.0)


def get_trigger_r() -> float:
    return _env_float("CRYPTO_BTC_FAST_SL_TRIGGER_R", 0.30, lo=0.0, hi=5.0)


def _initial_risk(position: Any) -> float:
    entry = float(getattr(position, "entry_price", 0.0) or 0.0)
    initial_sl = getattr(position, "initial_stop_loss", None)
    if initial_sl is None:
        initial_sl = getattr(position, "stop_loss", None)
    if entry <= 0 or initial_sl is None:
        return 0.0
    return abs(entry - float(initial_sl))


def _favorable_move(position: Any, mark: float) -> float:
    entry = float(getattr(position, "entry_price", 0.0) or 0.0)
    if entry <= 0:
        return 0.0
    if getattr(position, "side", None) == PositionSide.SHORT:
        return entry - mark
    return mark - entry


def _early_guard_ok(position: Any, candidate_sl: float, mark: float) -> bool:
    """IMP-286: 진입 직후 조기 SL 조임 차단 가드 (fail-soft → 실패시 허용=기존동작)."""
    try:
        from engine.manage.manage.stop_tighten_guard import allow_sl_tighten
        ok, _ = allow_sl_tighten(position, candidate_sl, mark)
        return ok
    except Exception:  # noqa: BLE001
        return True


def apply_btc_fast_sl(position: Any, mark: float, atr: float | None) -> FastSLResult:
    symbol = str(getattr(position, "symbol", "") or "").upper()
    if symbol != "BTCUSDT":
        return FastSLResult(False, getattr(position, "stop_loss", None), None, "not_btc")
    if not is_enabled():
        return FastSLResult(False, getattr(position, "stop_loss", None), None, "disabled")
    if getattr(position, "tp1_hit", False):
        return FastSLResult(False, getattr(position, "stop_loss", None), None, "tp1_already_hit")
    if atr is None or atr <= 0 or mark <= 0:
        return FastSLResult(False, getattr(position, "stop_loss", None), None, "missing_atr_or_mark")

    old_sl = getattr(position, "stop_loss", None)
    if old_sl is None:
        return FastSLResult(False, None, None, "missing_stop_loss")

    risk = _initial_risk(position)
    if risk <= 0:
        return FastSLResult(False, old_sl, None, "missing_initial_risk")

    moved = _favorable_move(position, mark)
    threshold = risk * get_trigger_r()
    changed = regime_changed(position)
    if not changed and moved < threshold:
        return FastSLResult(False, old_sl, None, "trigger_not_met")

    side = getattr(position, "side", None)
    atr_offset = atr * get_atr_mult()
    if side == PositionSide.SHORT:
        candidate = mark + atr_offset
        if candidate >= float(old_sl):
            return FastSLResult(False, old_sl, None, "no_tighten")
        if not _early_guard_ok(position, candidate, mark):
            return FastSLResult(False, old_sl, None, "early_sl_guard")
        # IMP-SLLOCK: 락 하 no-retreat write(위 no_tighten pre-check 통과분만 도달). 결과는
        # 아래 float(position.stop_loss) 로 실제 적용값을 보고. stub(test) → legacy.
        if sl_mutation_lock_enabled() and hasattr(position, "set_stop_loss"):
            position.set_stop_loss(candidate)
        else:
            position.stop_loss = candidate
    else:
        candidate = mark - atr_offset
        if candidate <= float(old_sl):
            return FastSLResult(False, old_sl, None, "no_tighten")
        if not _early_guard_ok(position, candidate, mark):
            return FastSLResult(False, old_sl, None, "early_sl_guard")
        # IMP-SLLOCK: 락 하 no-retreat write(위 no_tighten pre-check 통과분만 도달). 결과는
        # 아래 float(position.stop_loss) 로 실제 적용값을 보고. stub(test) → legacy.
        if sl_mutation_lock_enabled() and hasattr(position, "set_stop_loss"):
            position.set_stop_loss(candidate)
        else:
            position.stop_loss = candidate

    return FastSLResult(
        True,
        float(old_sl),
        float(position.stop_loss),
        "regime_change" if changed else "fast_profit_r",
    )
