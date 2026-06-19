"""Fee/slippage-aware minimum distance guard for new entry SL/TP levels.

The guard does not submit orders and does not bypass sizing or risk checks.
It only widens already-approved signal levels before ``Executor`` computes
quantity and sends the order through the existing risk gate.
"""
from __future__ import annotations

import dataclasses
import logging
import os
from typing import Any, Optional

logger = logging.getLogger("entry_distance_floor")

_FALSE_VALUES = {"", "0", "false", "False", "no", "off"}
_DEFAULT_FEE_RATE = 0.0004
_DEFAULT_SLIPPAGE_BPS = 1.0


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip() not in _FALSE_VALUES


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def _safe_float(value: Any, default: Optional[float] = None) -> Optional[float]:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    if out != out or out in (float("inf"), float("-inf")):
        return default
    return out


def _settings_float(settings: Optional[Any], name: str, default: float) -> float:
    value = _safe_float(getattr(settings, name, None), default)
    return default if value is None else value


def _effective_slippage_bps(symbol: str, base_bps: float) -> float:
    try:
        from engine.execute.execution.slippage_model import compute_slippage_bps

        return float(compute_slippage_bps(base_bps, symbol))
    except Exception:  # noqa: BLE001
        return base_bps


def _roundtrip_cost_pct(*, fee_rate: float, slippage_bps: float) -> float:
    # IMP-321(#5): 왕복비용 공식은 cost_model SSOT 위임(값 보존 — 2·fee + 2·slip).
    from engine.execute.execution.cost_model import round_trip_cost_pct
    return round_trip_cost_pct(fee_rate=fee_rate, slippage_pct=max(0.0, slippage_bps) / 10_000.0)


def _distance_policy(signal: Any, settings: Optional[Any]) -> dict[str, float]:
    symbol = str(getattr(signal, "symbol", "") or "")
    fee_rate = _settings_float(settings, "fee_rate", _DEFAULT_FEE_RATE)
    base_slip = _settings_float(settings, "slippage_bps", _DEFAULT_SLIPPAGE_BPS)
    slip_bps = _effective_slippage_bps(symbol, base_slip)
    cost_pct = _roundtrip_cost_pct(fee_rate=fee_rate, slippage_bps=slip_bps)

    min_sl_pct_default = max(0.0020, cost_pct * 2.0)
    min_tp1_pct_default = max(0.0030, cost_pct * 3.0)
    min_tp2_pct_default = max(min_tp1_pct_default * 1.5, cost_pct * 4.5)

    return {
        "fee_rate": fee_rate,
        "slippage_bps": slip_bps,
        "roundtrip_cost_pct": cost_pct,
        "min_sl_pct": max(0.0, _env_float("CRYPTO_ENTRY_FLOOR_MIN_SL_PCT", min_sl_pct_default)),
        "min_tp1_pct": max(0.0, _env_float("CRYPTO_ENTRY_FLOOR_MIN_TP1_PCT", min_tp1_pct_default)),
        "min_tp2_pct": max(0.0, _env_float("CRYPTO_ENTRY_FLOOR_MIN_TP2_PCT", min_tp2_pct_default)),
        "min_tp1_r": max(0.0, _env_float("CRYPTO_ENTRY_FLOOR_MIN_TP1_R", 1.0)),
        "min_tp2_r": max(0.0, _env_float("CRYPTO_ENTRY_FLOOR_MIN_TP2_R", 1.5)),
    }


def _level_summary(signal: Any) -> dict[str, float]:
    entry = float(getattr(signal, "entry_price", 0.0) or 0.0)
    sl = float(getattr(signal, "stop_loss", 0.0) or 0.0)
    tp1 = float(getattr(signal, "take_profit_1", 0.0) or 0.0)
    tp2 = float(getattr(signal, "take_profit_2", 0.0) or 0.0)
    return {"entry": entry, "stop_loss": sl, "tp1": tp1, "tp2": tp2}


def enforce_entry_distance_floor(
    signal: Any,
    *,
    settings: Optional[Any] = None,
) -> tuple[Any, dict[str, Any]]:
    """Return ``(signal_or_adjusted_signal, metadata)``.

    Defaults are derived from configured round-trip taker fee plus expected
    slippage: TP1 floor is at least 3x round-trip cost and SL floor is at
    least 2x round-trip cost, with conservative absolute floors.
    """
    base_meta: dict[str, Any] = {
        "symbol": getattr(signal, "symbol", ""),
        "applied": False,
        "reason": "disabled",
    }
    if not _env_bool("CRYPTO_ENTRY_DISTANCE_FLOOR_ENABLED", True):
        return signal, base_meta

    entry = _safe_float(getattr(signal, "entry_price", None))
    sl = _safe_float(getattr(signal, "stop_loss", None))
    tp1 = _safe_float(getattr(signal, "take_profit_1", None))
    tp2 = _safe_float(getattr(signal, "take_profit_2", None))
    if entry is None or sl is None or tp1 is None or tp2 is None or entry <= 0:
        return signal, {**base_meta, "reason": "invalid_levels"}

    side = str(getattr(signal, "side", "") or "").lower()
    is_short = side == "short"
    if is_short:
        valid = tp2 < tp1 < entry < sl
    else:
        valid = sl < entry < tp1 < tp2
    if not valid:
        return signal, {**base_meta, "reason": "inverted_levels"}

    policy = _distance_policy(signal, settings)
    min_sl_dist = entry * policy["min_sl_pct"]
    min_tp1_pct_dist = entry * policy["min_tp1_pct"]
    min_tp2_pct_dist = entry * policy["min_tp2_pct"]

    risk_dist = abs(entry - sl)
    new_sl = sl
    flags: list[str] = []
    if risk_dist < min_sl_dist:
        new_sl = entry + min_sl_dist if is_short else entry - min_sl_dist
        risk_dist = min_sl_dist
        flags.append("sl_floor")

    min_tp1_dist = max(min_tp1_pct_dist, risk_dist * policy["min_tp1_r"])
    min_tp2_dist = max(min_tp2_pct_dist, risk_dist * policy["min_tp2_r"])
    current_tp1_dist = abs(entry - tp1)
    current_tp2_dist = abs(entry - tp2)

    new_tp1 = tp1
    if current_tp1_dist < min_tp1_dist:
        new_tp1 = entry - min_tp1_dist if is_short else entry + min_tp1_dist
        flags.append("tp1_floor")

    gap_floor = max(entry * 0.0001, risk_dist * 0.5)
    min_tp2_dist = max(min_tp2_dist, abs(entry - new_tp1) + gap_floor)
    new_tp2 = tp2
    if current_tp2_dist < min_tp2_dist:
        new_tp2 = entry - min_tp2_dist if is_short else entry + min_tp2_dist
        flags.append("tp2_floor")

    if is_short:
        adjusted_valid = new_tp2 < new_tp1 < entry < new_sl
    else:
        adjusted_valid = new_sl < entry < new_tp1 < new_tp2
    if not adjusted_valid:
        return signal, {**base_meta, "reason": "adjusted_inverted", "policy": policy}

    if not flags:
        return signal, {**base_meta, "reason": "no_change", "policy": policy}

    old_summary = tuple(getattr(signal, "context_summary", ()) or ())
    new_signal = dataclasses.replace(
        signal,
        stop_loss=new_sl,
        take_profit_1=new_tp1,
        take_profit_2=new_tp2,
        context_summary=old_summary + (
            "ENTRY_DISTANCE_FLOOR "
            f"min_sl={policy['min_sl_pct'] * 100:.2f}% "
            f"min_tp1={policy['min_tp1_pct'] * 100:.2f}%",
        ),
    )
    meta = {
        **base_meta,
        "applied": True,
        "reason": "ok",
        "flags": flags,
        "policy": policy,
        "old_levels": _level_summary(signal),
        "new_levels": _level_summary(new_signal),
    }
    logger.info(
        "[entry_distance_floor] applied %s flags=%s SL %.6f->%.6f TP1 %.6f->%.6f TP2 %.6f->%.6f",
        getattr(signal, "symbol", ""),
        ",".join(flags),
        sl,
        new_sl,
        tp1,
        new_tp1,
        tp2,
        new_tp2,
    )
    return new_signal, meta


__all__ = ["enforce_entry_distance_floor"]
