"""Runtime A/B shadow preset hook for Phase 4 validation.

This module evaluates alternate presets from the live/testnet scan loop and
records ledger-only "would enter" rows.  It never submits orders, never mutates
runtime settings, and stays disabled unless explicitly enabled by environment.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Optional, Sequence

from engine.backtest.engine_presets import resolve_preset
from engine.review.shadow_runner import log_shadow_signal
from engine.signal.alt_gate import evaluate_alt_gate
from engine.signal.multi_tf_confluence import combine_multi_tf_signals
from engine.signal.trend_pullback import TradeSignal

logger = logging.getLogger("crypto.engine.review.shadow_preset_runtime")

_DEFAULT_MIN_SCORE = 55
_DEFAULT_HORIZON_MIN = 90
_DEFAULT_DEDUP_MIN = 30
_MTF_ENGINE_NAMES = {"Scalp1m", "Scalp3m", "Day5m", "Day15m"}


@dataclass(frozen=True)
class ShadowPresetConfig:
    enabled: bool = False
    presets: tuple[str, ...] = ()
    min_score: int = _DEFAULT_MIN_SCORE
    horizon_min: int = _DEFAULT_HORIZON_MIN
    dedup_min: int = _DEFAULT_DEDUP_MIN


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off"}


def _env_int(name: str, default: int, *, minimum: int = 0) -> int:
    try:
        value = int(float(os.getenv(name, "")))
    except (TypeError, ValueError):
        return default
    return value if value >= minimum else default


def _split_presets(value: str) -> tuple[str, ...]:
    seen: set[str] = set()
    out: list[str] = []
    for part in str(value or "").split(","):
        preset = part.strip().upper()
        if not preset or preset in seen:
            continue
        try:
            resolve_preset(preset)
        except ValueError:
            logger.warning("[shadow_ab] unknown preset skipped: %s", preset)
            continue
        seen.add(preset)
        out.append(preset)
    return tuple(out)


def load_shadow_preset_config() -> ShadowPresetConfig:
    presets = _split_presets(os.getenv("CRYPTO_AB_SHADOW_PRESETS", ""))
    enabled = _env_bool("CRYPTO_AB_SHADOW_ENABLED", False) and bool(presets)
    return ShadowPresetConfig(
        enabled=enabled,
        presets=presets,
        min_score=_env_int("CRYPTO_AB_SHADOW_MIN_SCORE", _DEFAULT_MIN_SCORE, minimum=0),
        horizon_min=_env_int("CRYPTO_AB_SHADOW_HORIZON_MIN", _DEFAULT_HORIZON_MIN, minimum=1),
        dedup_min=_env_int("CRYPTO_AB_SHADOW_DEDUP_MIN", _DEFAULT_DEDUP_MIN, minimum=0),
    )


def shadow_only_engines_for_preset(preset_name: str) -> list[Any]:
    """Instantiate default-off candidate engines for shadow-only evaluation."""
    preset = str(preset_name or "").upper()
    engines: list[Any] = []
    if preset == "SQUEEZE_LAB":
        from engine.signal.crowded_squeeze_signal import CrowdedSqueezeSignalEngine
        from engine.signal.long_short_ratio_signal import LongShortRatioExtremeEngine

        engines.extend([CrowdedSqueezeSignalEngine(enabled=True), LongShortRatioExtremeEngine()])
    if preset in {"BREAKOUT_LAB", "SESSION_RANGE_LAB"}:
        from engine.signal.donchian_volume_breakout_signal import DonchianVolumeBreakoutSignalEngine
        from engine.signal.session_range_breakout_signal import SessionRangeBreakoutSignalEngine

        engines.extend([
            DonchianVolumeBreakoutSignalEngine(enabled=True),
            SessionRangeBreakoutSignalEngine(enabled=True),
        ])
    return engines


def merge_engine_sets(base_engines: Sequence[Any], extra_engines: Sequence[Any]) -> list[Any]:
    merged = list(base_engines)
    existing = {type(engine).__name__ for engine in merged}
    for engine in extra_engines:
        name = type(engine).__name__
        if name in existing:
            continue
        merged.append(engine)
        existing.add(name)
    return merged


def select_shadow_signal(snapshot: Any, engines: Iterable[Any]) -> Optional[TradeSignal]:
    candidates: list[TradeSignal] = []
    for engine in engines:
        try:
            signal = engine.evaluate(snapshot)
        except Exception as exc:  # noqa: BLE001
            logger.debug("[shadow_ab] engine failed %s: %s", type(engine).__name__, exc)
            continue
        if signal is not None:
            candidates.append(signal)
    if not candidates:
        return None

    mtf_signals = [sig for sig in candidates if sig.engine_name in _MTF_ENGINE_NAMES]
    if mtf_signals:
        confluence = combine_multi_tf_signals(mtf_signals)
        if confluence is not None:
            import dataclasses as _dc

            base_sig = max(confluence.contributing_signals, key=lambda sig: sig.analysis_score)
            boosted = _dc.replace(
                base_sig,
                analysis_score=confluence.combined_score,
                analysis_verdict=(
                    f"[MTF-{confluence.grade}x{len(confluence.agreeing_engines)}] "
                    + base_sig.analysis_verdict
                ),
                fired_engines=confluence.agreeing_engines,
            )
            candidates = [sig for sig in candidates if sig.engine_name not in _MTF_ENGINE_NAMES]
            candidates.append(boosted)
        else:
            candidates = [sig for sig in candidates if sig.engine_name not in _MTF_ENGINE_NAMES]
    if not candidates:
        return None
    return max(candidates, key=lambda sig: sig.analysis_score)


def _signal_grade(signal: TradeSignal) -> Optional[str]:
    grade = getattr(signal, "grade", "") or ""
    return str(grade) if grade else None


def _snapshot_context_meta(snapshot: Any) -> dict[str, Any]:
    """Small JSON-safe context slice for future enriched shadow validation."""
    meta: dict[str, Any] = {
        "funding_rate": getattr(snapshot, "funding_rate", None),
        "open_interest_change_pct": getattr(snapshot, "open_interest_change_pct", None),
        "long_short_ratio": getattr(snapshot, "long_short_ratio", None),
        "liquidation_usdt": getattr(snapshot, "liquidation_usdt", None),
        "mark_price": getattr(snapshot, "mark_price", None),
        "regime": getattr(snapshot, "regime", None),
    }
    micro = getattr(snapshot, "microstructure", None)
    if isinstance(micro, dict):
        for key in ("open_interest", "open_interest_change_pct", "long_short_ratio", "funding_rate"):
            if key in micro:
                meta[f"microstructure_{key}"] = micro.get(key)
    return {
        str(key): value
        for key, value in meta.items()
        if value is not None and isinstance(value, (str, int, float, bool))
    }


def run_shadow_presets_for_snapshot(
    snapshot: Any,
    *,
    config: ShadowPresetConfig,
    engine_resolver: Callable[[str], Sequence[Any]],
    active_preset: Optional[str] = None,
    btc_snapshot: Optional[Any] = None,
) -> list[dict[str, Any]]:
    """Evaluate configured shadow presets for one snapshot and log passers."""
    if not config.enabled:
        return []
    active = str(active_preset or "").upper()
    results: list[dict[str, Any]] = []
    for preset in config.presets:
        if active and preset == active:
            results.append({"preset": preset, "status": "skipped_active_preset"})
            continue

        engines = merge_engine_sets(
            engine_resolver(preset),
            shadow_only_engines_for_preset(preset),
        )
        signal = select_shadow_signal(snapshot, engines)
        if signal is None:
            results.append({"preset": preset, "status": "no_signal"})
            continue
        if int(signal.analysis_score) < config.min_score:
            results.append({
                "preset": preset,
                "status": "below_min_score",
                "score": int(signal.analysis_score),
            })
            continue

        try:
            gate = evaluate_alt_gate(signal, snapshot, btc_snapshot)
        except Exception as exc:  # noqa: BLE001
            results.append({"preset": preset, "status": "gate_error", "reason": exc.__class__.__name__})
            continue
        if not gate.passed:
            results.append({"preset": preset, "status": "gate_blocked", "reason": gate.block_reason})
            continue

        shadow_id = log_shadow_signal(
            preset,
            signal.symbol,
            signal.side,
            int(signal.analysis_score),
            would_entry_price=float(signal.entry_price),
            grade=_signal_grade(signal),
            source="ab_shadow_preset",
            shadow_kind="ab_preset",
            stop_loss=float(signal.stop_loss),
            take_profit_1=float(signal.take_profit_1),
            take_profit_2=float(signal.take_profit_2),
            horizon_min=config.horizon_min,
            dedup_min=config.dedup_min,
            entry_reason=getattr(signal, "reason", "") or getattr(signal, "analysis_verdict", ""),
            gate_scope="alt_gate_passed",
            engine_name=getattr(signal, "engine_name", ""),
            context_meta=_snapshot_context_meta(snapshot),
        )
        results.append({
            "preset": preset,
            "status": "logged",
            "id": shadow_id,
            "symbol": signal.symbol,
            "side": signal.side,
            "score": int(signal.analysis_score),
            "engine": signal.engine_name,
        })
    return results


__all__ = [
    "ShadowPresetConfig",
    "load_shadow_preset_config",
    "merge_engine_sets",
    "run_shadow_presets_for_snapshot",
    "select_shadow_signal",
    "shadow_only_engines_for_preset",
]
