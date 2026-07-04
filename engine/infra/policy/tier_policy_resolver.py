"""Tier-aware execution policy resolver.

This module separates trading authority from signal math:
- entry score threshold
- AI action permissions
- add-on sizing/pyramiding limits
- blocked-opportunity shadow logging policy
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional

from engine.decide.grade.threshold_resolver import normalize_regime, normalize_style
from engine.decide.grade.threshold_resolver import resolve as resolve_thresholds
from engine.observe.market_context.tier import (
    TIER_BTC,
    TIER_MAJOR_ALT,
    TIER_SMALL_ALT,
    classify_symbol_tier,
)

EXIT_ACTIONS = frozenset({"PARTIAL_EXIT", "FULL_EXIT"})
DEFENSIVE_ACTIONS = frozenset({
    "HOLD",
    "TIGHTEN_SL",
    "TRAIL_LOOSE",
    "TRAIL_TIGHT",
    "DOWNGRADE_HORIZON",
})
GROWTH_ACTIONS = frozenset({"ADD_PARTIAL", "EXTEND_HORIZON", "HEDGE_SMALL"})
ALL_ACTIONS = EXIT_ACTIONS | DEFENSIVE_ACTIONS | GROWTH_ACTIONS

_TIER_ENV_SUFFIX = {
    TIER_BTC: "BTC",
    TIER_MAJOR_ALT: "MAJOR",
    TIER_SMALL_ALT: "SMALL",
}

_DEFAULT_ALLOWED_ACTIONS = {
    TIER_BTC: ALL_ACTIONS,
    TIER_MAJOR_ALT: ALL_ACTIONS - {"HEDGE_SMALL"},
    TIER_SMALL_ALT: EXIT_ACTIONS | DEFENSIVE_ACTIONS,
}

_DEFAULT_MAX_ADDON_RATIO = {
    TIER_BTC: 0.50,
    TIER_MAJOR_ALT: 0.35,
    TIER_SMALL_ALT: 0.0,
}

_DEFAULT_MAX_PYRAMID_LEGS = {
    TIER_BTC: 2,
    TIER_MAJOR_ALT: 1,
    TIER_SMALL_ALT: 0,
}

_DEFAULT_ACTION_CONFIDENCE_FLOORS = {
    TIER_BTC: {
        "ADD_PARTIAL": 0.60,
        "EXTEND_HORIZON": 0.65,
        "HEDGE_SMALL": 0.80,
    },
    TIER_MAJOR_ALT: {
        "ADD_PARTIAL": 0.75,
        "EXTEND_HORIZON": 0.75,
    },
    TIER_SMALL_ALT: {},
}

_DEFAULT_SHADOW_HORIZON_MIN = {
    TIER_BTC: 60,
    TIER_MAJOR_ALT: 60,
    TIER_SMALL_ALT: 90,
}


@dataclass(frozen=True)
class TierPolicy:
    symbol: str
    tier: str
    style: str
    regime: str
    entry_score_min: int
    allowed_actions: frozenset[str]
    max_addon_qty_ratio: float
    max_pyramid_legs: int
    action_confidence_floors: dict[str, float]
    shadow_blocked_opportunities: bool
    shadow_horizon_min: int

    def allows_action(self, action: str) -> bool:
        return str(action or "").upper() in self.allowed_actions

    def block_reason_for_action(self, action: str) -> str:
        action_u = str(action or "").upper()
        if self.allows_action(action_u):
            return ""
        if action_u == "ADD_PARTIAL":
            return f"tier_policy:{self.tier}:add_partial_disabled"
        if action_u == "HEDGE_SMALL":
            return f"tier_policy:{self.tier}:hedge_disabled"
        if action_u == "EXTEND_HORIZON":
            return f"tier_policy:{self.tier}:horizon_extension_disabled"
        return f"tier_policy:{self.tier}:action_not_allowed:{action_u}"

    def min_confidence_for_action(self, action: str) -> float:
        return float(self.action_confidence_floors.get(str(action or "").upper(), 0.0))

    def confidence_block_reason(self, action: str, confidence: float) -> str:
        action_u = str(action or "").upper()
        floor = self.min_confidence_for_action(action_u)
        try:
            conf = float(confidence)
        except (TypeError, ValueError):
            conf = -1.0
        if conf + 1e-12 >= floor:
            return ""
        return (
            f"tier_policy:{self.tier}:confidence_below_floor:"
            f"{action_u}:{conf:.2f}<{floor:.2f}"
        )

    def clamp_addon_ratio(self, ratio: float) -> tuple[float, Optional[str]]:
        capped = min(max(0.0, float(ratio)), self.max_addon_qty_ratio)
        if capped < float(ratio):
            return capped, f"addon_qty_ratio_capped:{ratio:.4f}->{capped:.4f}"
        return capped, None


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return str(raw).strip().lower() not in ("", "0", "false", "no", "off")


def _env_float(name: str, default: float, *, lo: float = 0.0, hi: float = 1.0) -> float:
    raw = os.getenv(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return max(lo, min(hi, float(raw)))
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int, *, lo: int = 0, hi: int = 100) -> int:
    raw = os.getenv(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return max(lo, min(hi, int(float(raw))))
    except (TypeError, ValueError):
        return default


def _entry_score_min(
    symbol: str, style: str, regime: str, tier: str, vol_state=None,
    strategy_gate_overrides=None,
) -> int:
    try:
        # AB-0026 D1: vol_state 전달 → panic 등 고변동서 grade_min 가산(진입 엄격). flag OFF면 무변경.
        # S4 (전략층): 소유 전략의 gate_overrides 를 resolver strategy 계층으로 전달(None=무변경).
        thresholds = resolve_thresholds(
            symbol, style, regime, vol_state=vol_state,
            strategy_overrides=strategy_gate_overrides,
        )
        base = int(thresholds.get("grade_min", 60))
    except Exception:  # noqa: BLE001
        base = 60
    suffix = _TIER_ENV_SUFFIX.get(tier, "MAJOR")
    return _env_int(f"CRYPTO_POLICY_ENTRY_MIN_{suffix}", base, lo=0, hi=100)


def _allowed_actions(tier: str) -> frozenset[str]:
    allowed = set(_DEFAULT_ALLOWED_ACTIONS.get(tier, _DEFAULT_ALLOWED_ACTIONS[TIER_MAJOR_ALT]))
    suffix = _TIER_ENV_SUFFIX.get(tier, "MAJOR")

    if not _env_bool(f"CRYPTO_POLICY_ADDON_{suffix}_ENABLED", "ADD_PARTIAL" in allowed):
        allowed.discard("ADD_PARTIAL")
    if not _env_bool(f"CRYPTO_POLICY_HEDGE_{suffix}_ENABLED", "HEDGE_SMALL" in allowed):
        allowed.discard("HEDGE_SMALL")
    if not _env_bool(f"CRYPTO_POLICY_EXTEND_{suffix}_ENABLED", "EXTEND_HORIZON" in allowed):
        allowed.discard("EXTEND_HORIZON")
    return frozenset(allowed)


def _action_confidence_floors(tier: str) -> dict[str, float]:
    floors = dict(_DEFAULT_ACTION_CONFIDENCE_FLOORS.get(tier, {}))
    suffix = _TIER_ENV_SUFFIX.get(tier, "MAJOR")
    for action in sorted(GROWTH_ACTIONS):
        env_name = f"CRYPTO_POLICY_ACTION_CONF_{action}_{suffix}"
        floors[action] = _env_float(env_name, floors.get(action, 0.0), lo=0.0, hi=1.0)
    return floors


def resolve_tier_policy(
    symbol: str,
    style: str = "scalp",
    regime: str = "neutral",
    vol_state=None,
    strategy_gate_overrides=None,
) -> TierPolicy:
    safe_symbol = str(symbol or "").strip().upper()
    tier = classify_symbol_tier(safe_symbol)
    safe_style = normalize_style(style)
    safe_regime = normalize_regime(regime)
    suffix = _TIER_ENV_SUFFIX.get(tier, "MAJOR")

    shadow_default = tier == TIER_SMALL_ALT
    shadow_enabled = _env_bool(
        f"CRYPTO_POLICY_SHADOW_BLOCKED_{suffix}_ENABLED",
        _env_bool("CRYPTO_POLICY_SHADOW_BLOCKED_ENABLED", shadow_default),
    )

    return TierPolicy(
        symbol=safe_symbol,
        tier=tier,
        style=safe_style,
        regime=safe_regime,
        entry_score_min=_entry_score_min(
            safe_symbol, safe_style, safe_regime, tier, vol_state,
            strategy_gate_overrides=strategy_gate_overrides,
        ),
        allowed_actions=_allowed_actions(tier),
        max_addon_qty_ratio=_env_float(
            f"CRYPTO_POLICY_MAX_ADDON_RATIO_{suffix}",
            _DEFAULT_MAX_ADDON_RATIO.get(tier, 0.0),
            lo=0.0,
            hi=2.0,
        ),
        max_pyramid_legs=_env_int(
            f"CRYPTO_POLICY_MAX_PYRAMID_LEGS_{suffix}",
            _DEFAULT_MAX_PYRAMID_LEGS.get(tier, 0),
            lo=0,
            hi=10,
        ),
        action_confidence_floors=_action_confidence_floors(tier),
        shadow_blocked_opportunities=shadow_enabled,
        shadow_horizon_min=_env_int(
            f"CRYPTO_POLICY_SHADOW_HORIZON_MIN_{suffix}",
            _DEFAULT_SHADOW_HORIZON_MIN.get(tier, 60),
            lo=1,
            hi=24 * 60,
        ),
    )
