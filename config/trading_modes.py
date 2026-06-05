"""Trading mode presets — 5-tier risk profiles.

One env var (``CRYPTO_TRADING_MODE``) drives ~15 downstream env vars at
load time. Explicit env overrides are respected — see :func:`apply_mode`.

Modes (수익 추구 ↔ 안전 추구):
    ultra_aggressive  최고공격 — 최대 risk + 최대 노출, 안전망 최소
    aggressive        공격     — 멀티 운영, 안전망 최소한
    balanced          중간     — 균형 (default)
    conservative      보수     — 안전망 풀 가동, 사이즈 축소
    safe              안정     — BTC 위주, 최소 노출 + 모든 안전 옵션

Each preset specifies overrides for:
    1. Risk caps      — MAX_OPEN_POSITIONS / MAX_RISK_PER_TRADE_PCT /
                        MAX_LEVERAGE / MAX_DAILY_LOSS_PCT /
                        MAX_CONSECUTIVE_LOSSES / CRYPTO_MAX_PORTFOLIO_HEAT
    2. Safety toggles — CRYPTO_DRAWDOWN_DAMPER_ENABLED / CRYPTO_BREAKEVEN_R_ENABLED
                        CRYPTO_CONFIRMATION_CANDLE_ENABLED /
                        CRYPTO_CROSS_ENGINE_FILTER_ENABLED
    3. Edge toggles   — CRYPTO_GRADE_SIZING_ENABLED / CRYPTO_REVERSE_EXIT_ENABLED
    4. Sizing tuning  — CRYPTO_GRADE_SIZE_A_PLUS

Override rule (explicit env wins):
    If ``os.environ`` *already has* a variable when ``apply_mode`` runs,
    that value is kept (mode preset doesn't touch it). Mode only fills
    in variables the user hasn't set.
"""
from __future__ import annotations

import logging
import os
from typing import Dict, Optional

logger = logging.getLogger(__name__)


# Mode name constants (avoid typo bugs at call sites).
MODE_ULTRA_AGGRESSIVE = "ultra_aggressive"
MODE_AGGRESSIVE = "aggressive"
MODE_BALANCED = "balanced"
MODE_CONSERVATIVE = "conservative"
MODE_SAFE = "safe"

ALL_MODES = (
    MODE_ULTRA_AGGRESSIVE,
    MODE_AGGRESSIVE,
    MODE_BALANCED,
    MODE_CONSERVATIVE,
    MODE_SAFE,
)

# Aliases for user convenience (Korean / casing tolerance).
_MODE_ALIASES = {
    "ultra": MODE_ULTRA_AGGRESSIVE,
    "ultra-aggressive": MODE_ULTRA_AGGRESSIVE,
    "최고공격": MODE_ULTRA_AGGRESSIVE,
    "최고공격형": MODE_ULTRA_AGGRESSIVE,
    "공격": MODE_AGGRESSIVE,
    "공격형": MODE_AGGRESSIVE,
    "중간": MODE_BALANCED,
    "중간형": MODE_BALANCED,
    "보수": MODE_CONSERVATIVE,
    "보수형": MODE_CONSERVATIVE,
    "안정": MODE_SAFE,
    "안정형": MODE_SAFE,
}


def normalize_mode(raw: Optional[str]) -> Optional[str]:
    """Map raw user input → canonical mode name. ``None`` when unrecognised."""
    if not raw:
        return None
    key = raw.strip().lower().replace("_", "_").replace(" ", "")
    if key in ALL_MODES:
        return key
    return _MODE_ALIASES.get(key) or _MODE_ALIASES.get(raw.strip())


# ── Mode profiles ─────────────────────────────────────────────────────
# Every value is stored as a string (env-var compatible).

# Phase 6 추가 (2026-05-24) — IMP-080/087/088/100/101 모드별 정책 SSOT.
# 정책 설계:
#   IMP-100 reconcile                     : 모든 모드 ON (거래소 SSOT 동기화)
#   IMP-101 adoption                      : 모든 모드 ON (현재 Binance 보유 포지션 보호 편입)
#   IMP-087 persona router (동적 SL/TP)   : ultra/aggr/balanced=ON, cons/safe=OFF
#   IMP-088 addon (추매/불타기)            : ultra/aggressive=ON, 나머지=OFF
#   IMP-080 volume gate                   : ultra/aggr=percentile(P30/35), balanced=P40,
#                                            cons/safe=absolute (보수 high-vol only)
_PROFILES: Dict[str, Dict[str, str]] = {
    MODE_ULTRA_AGGRESSIVE: {
        "MAX_OPEN_POSITIONS":           "4",
        "MAX_RISK_PER_TRADE_PCT":       "0.025",
        "MAX_LEVERAGE":                 "10",
        "DEFAULT_LEVERAGE":             "3",
        "MAX_DAILY_LOSS_PCT":           "0.05",
        "MAX_CONSECUTIVE_LOSSES":       "4",
        "CRYPTO_MAX_PORTFOLIO_HEAT":    "0.25",
        "CRYPTO_DRAWDOWN_DAMPER_ENABLED":      "0",
        "CRYPTO_BREAKEVEN_R_ENABLED":          "1",
        "CRYPTO_BREAKEVEN_R_MULTIPLE":         "1.5",
        "CRYPTO_CONFIRMATION_CANDLE_ENABLED":  "0",
        "CRYPTO_CROSS_ENGINE_FILTER_ENABLED":  "0",
        "CRYPTO_GRADE_SIZING_ENABLED":         "1",
        "CRYPTO_GRADE_SIZE_A_PLUS":            "1.50",
        "CRYPTO_GRADE_SIZE_A":                 "1.20",
        "CRYPTO_GRADE_SIZE_B":                 "0.80",
        "CRYPTO_REVERSE_EXIT_ENABLED":         "1",
        "CRYPTO_REVERSE_EXIT_MIN_SCORE":       "75",
        # Phase 6 (IMP-080/087/088/100/101)
        "CRYPTO_POSITION_RECONCILE_ENABLED":   "1",
        "CRYPTO_ADOPTION_ENABLED":             "1",
        "CRYPTO_PERSONA_ROUTER_ENABLED":       "1",
        "CRYPTO_ADDON_ENABLED":                "1",
        "CRYPTO_VOLUME_GATE_MODE":             "percentile",
        "CRYPTO_VOLUME_GATE_PERCENTILE":       "30",  # 상위 70%
    },
    MODE_AGGRESSIVE: {
        "MAX_OPEN_POSITIONS":           "3",
        "MAX_RISK_PER_TRADE_PCT":       "0.02",
        "MAX_LEVERAGE":                 "5",
        "DEFAULT_LEVERAGE":             "3",
        "MAX_DAILY_LOSS_PCT":           "0.04",
        "MAX_CONSECUTIVE_LOSSES":       "3",
        "CRYPTO_MAX_PORTFOLIO_HEAT":    "0.20",
        "CRYPTO_DRAWDOWN_DAMPER_ENABLED":      "1",
        "CRYPTO_BREAKEVEN_R_ENABLED":          "1",
        "CRYPTO_BREAKEVEN_R_MULTIPLE":         "1.0",
        "CRYPTO_CONFIRMATION_CANDLE_ENABLED":  "0",
        "CRYPTO_CROSS_ENGINE_FILTER_ENABLED":  "0",
        "CRYPTO_GRADE_SIZING_ENABLED":         "1",
        "CRYPTO_GRADE_SIZE_A_PLUS":            "1.30",
        "CRYPTO_GRADE_SIZE_A":                 "1.00",
        "CRYPTO_GRADE_SIZE_B":                 "0.75",
        "CRYPTO_REVERSE_EXIT_ENABLED":         "1",
        "CRYPTO_REVERSE_EXIT_MIN_SCORE":       "70",
        "CRYPTO_POSITION_RECONCILE_ENABLED":   "1",
        "CRYPTO_ADOPTION_ENABLED":             "1",
        "CRYPTO_PERSONA_ROUTER_ENABLED":       "1",
        "CRYPTO_ADDON_ENABLED":                "1",
        "CRYPTO_VOLUME_GATE_MODE":             "percentile",
        "CRYPTO_VOLUME_GATE_PERCENTILE":       "35",
    },
    MODE_BALANCED: {
        "MAX_OPEN_POSITIONS":           "2",
        "MAX_RISK_PER_TRADE_PCT":       "0.015",
        "MAX_LEVERAGE":                 "3",
        "DEFAULT_LEVERAGE":             "2",
        "MAX_DAILY_LOSS_PCT":           "0.03",
        "MAX_CONSECUTIVE_LOSSES":       "3",
        "CRYPTO_MAX_PORTFOLIO_HEAT":    "0.15",
        "CRYPTO_DRAWDOWN_DAMPER_ENABLED":      "1",
        "CRYPTO_BREAKEVEN_R_ENABLED":          "1",
        "CRYPTO_BREAKEVEN_R_MULTIPLE":         "1.0",
        "CRYPTO_CONFIRMATION_CANDLE_ENABLED":  "0",
        "CRYPTO_CROSS_ENGINE_FILTER_ENABLED":  "0",
        "CRYPTO_GRADE_SIZING_ENABLED":         "1",
        "CRYPTO_GRADE_SIZE_A_PLUS":            "1.20",
        "CRYPTO_GRADE_SIZE_A":                 "1.00",
        "CRYPTO_GRADE_SIZE_B":                 "0.75",
        "CRYPTO_REVERSE_EXIT_ENABLED":         "0",
        "CRYPTO_REVERSE_EXIT_MIN_SCORE":       "70",
        "CRYPTO_POSITION_RECONCILE_ENABLED":   "1",
        "CRYPTO_ADOPTION_ENABLED":             "1",
        "CRYPTO_PERSONA_ROUTER_ENABLED":       "1",
        "CRYPTO_ADDON_ENABLED":                "0",
        "CRYPTO_VOLUME_GATE_MODE":             "percentile",
        "CRYPTO_VOLUME_GATE_PERCENTILE":       "40",
    },
    MODE_CONSERVATIVE: {
        "MAX_OPEN_POSITIONS":           "2",
        "MAX_RISK_PER_TRADE_PCT":       "0.01",
        "MAX_LEVERAGE":                 "2",
        "DEFAULT_LEVERAGE":             "2",
        "MAX_DAILY_LOSS_PCT":           "0.02",
        "MAX_CONSECUTIVE_LOSSES":       "2",
        "CRYPTO_MAX_PORTFOLIO_HEAT":    "0.10",
        "CRYPTO_DRAWDOWN_DAMPER_ENABLED":      "1",
        "CRYPTO_BREAKEVEN_R_ENABLED":          "1",
        "CRYPTO_BREAKEVEN_R_MULTIPLE":         "0.8",
        "CRYPTO_CONFIRMATION_CANDLE_ENABLED":  "1",
        "CRYPTO_CROSS_ENGINE_FILTER_ENABLED":  "1",
        "CRYPTO_GRADE_SIZING_ENABLED":         "1",
        "CRYPTO_GRADE_SIZE_A_PLUS":            "1.10",
        "CRYPTO_GRADE_SIZE_A":                 "0.90",
        "CRYPTO_GRADE_SIZE_B":                 "0.60",
        "CRYPTO_REVERSE_EXIT_ENABLED":         "1",
        "CRYPTO_REVERSE_EXIT_MIN_SCORE":       "65",
        "CRYPTO_POSITION_RECONCILE_ENABLED":   "1",
        "CRYPTO_ADOPTION_ENABLED":             "1",
        "CRYPTO_PERSONA_ROUTER_ENABLED":       "0",
        "CRYPTO_ADDON_ENABLED":                "0",
        "CRYPTO_VOLUME_GATE_MODE":             "absolute",
        "CRYPTO_VOLUME_GATE_PERCENTILE":       "40",
    },
    MODE_SAFE: {
        "MAX_OPEN_POSITIONS":           "1",
        "MAX_RISK_PER_TRADE_PCT":       "0.005",
        "MAX_LEVERAGE":                 "2",
        "DEFAULT_LEVERAGE":             "2",
        "MAX_DAILY_LOSS_PCT":           "0.015",
        "MAX_CONSECUTIVE_LOSSES":       "2",
        "CRYPTO_MAX_PORTFOLIO_HEAT":    "0.06",
        "CRYPTO_DRAWDOWN_DAMPER_ENABLED":      "1",
        "CRYPTO_BREAKEVEN_R_ENABLED":          "1",
        "CRYPTO_BREAKEVEN_R_MULTIPLE":         "0.7",
        "CRYPTO_CONFIRMATION_CANDLE_ENABLED":  "1",
        "CRYPTO_CROSS_ENGINE_FILTER_ENABLED":  "1",
        "CRYPTO_GRADE_SIZING_ENABLED":         "1",
        "CRYPTO_GRADE_SIZE_A_PLUS":            "1.00",
        "CRYPTO_GRADE_SIZE_A":                 "0.80",
        "CRYPTO_GRADE_SIZE_B":                 "0.50",
        "CRYPTO_REVERSE_EXIT_ENABLED":         "1",
        "CRYPTO_REVERSE_EXIT_MIN_SCORE":       "60",
        "CRYPTO_POSITION_RECONCILE_ENABLED":   "1",
        "CRYPTO_ADOPTION_ENABLED":             "1",
        "CRYPTO_PERSONA_ROUTER_ENABLED":       "0",
        "CRYPTO_ADDON_ENABLED":                "0",
        "CRYPTO_VOLUME_GATE_MODE":             "absolute",
        "CRYPTO_VOLUME_GATE_PERCENTILE":       "40",
    },
}


def get_profile(mode: str) -> Optional[Dict[str, str]]:
    """Return the profile dict for ``mode`` (canonical name). ``None`` when unknown."""
    return _PROFILES.get(mode)


def apply_mode(mode: Optional[str] = None) -> Optional[str]:
    """Apply the mode profile to ``os.environ`` *without* clobbering values
    the caller has already set explicitly.

    Reads ``CRYPTO_TRADING_MODE`` when ``mode`` is ``None``. Returns the
    canonical mode name applied, or ``None`` if mode is unset / unknown
    (in which case env is untouched).
    """
    raw = mode if mode is not None else os.getenv("CRYPTO_TRADING_MODE", "")
    canonical = normalize_mode(raw)
    if canonical is None:
        if raw:
            logger.warning(
                "[trading_modes] Unknown mode '%s' — ignoring (no env injection). "
                "Valid: %s", raw, ", ".join(ALL_MODES),
            )
        return None
    profile = _PROFILES[canonical]
    injected = []
    for key, value in profile.items():
        if key in os.environ and os.environ[key] != "":
            continue  # user override wins
        os.environ[key] = value
        injected.append(key)
    logger.info(
        "[trading_modes] Applied mode '%s' (%d vars injected, %d kept from env)",
        canonical, len(injected), len(profile) - len(injected),
    )
    return canonical


__all__ = (
    "ALL_MODES",
    "MODE_ULTRA_AGGRESSIVE",
    "MODE_AGGRESSIVE",
    "MODE_BALANCED",
    "MODE_CONSERVATIVE",
    "MODE_SAFE",
    "normalize_mode",
    "get_profile",
    "apply_mode",
)
