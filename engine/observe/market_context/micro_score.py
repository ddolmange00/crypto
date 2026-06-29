"""Tier-aware microstructure scoring.

The scorer is market-context classification logic. It does not own signal
opinion, risk permission, or execution behavior.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping, Tuple

from engine.infra.common.env import env_flag as _env_flag
from engine.observe.market_context.tier import TIER_BTC, TIER_MAJOR_ALT, TIER_SMALL_ALT

__all__ = ("score_micro_by_tier", "check_micro_hard_block")


@dataclass(frozen=True)
class _TierMicroConfig:
    base_max: int
    boost_max: int
    obi_hard_block_thresh: float
    require_tfi_for_hard_block: bool
    funding_weight: float   # DEAD: micro score 미투입(M-2 wire 결정 대기)
    extreme_funding_only: bool


_TIER_CONFIGS: dict[str, _TierMicroConfig] = {
    TIER_BTC: _TierMicroConfig(
        base_max=6,
        boost_max=4,
        obi_hard_block_thresh=0.40,
        require_tfi_for_hard_block=False,
        funding_weight=1.0,
        extreme_funding_only=False,
    ),
    TIER_MAJOR_ALT: _TierMicroConfig(
        base_max=5,
        boost_max=2,
        obi_hard_block_thresh=0.50,
        require_tfi_for_hard_block=True,
        funding_weight=0.7,
        extreme_funding_only=False,
    ),
    TIER_SMALL_ALT: _TierMicroConfig(
        base_max=4,
        boost_max=1,
        obi_hard_block_thresh=0.0,
        require_tfi_for_hard_block=True,
        funding_weight=0.5,
        extreme_funding_only=True,
    ),
}


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def _safe_float(val: object, fallback: float = 0.0) -> float:
    try:
        return float(val or 0.0)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return fallback


def _get_signal_fields(sub: object) -> Tuple[str, float]:
    """Extract ``(signal_side, strength)`` from a dict-like sub-signal."""
    if not isinstance(sub, Mapping):
        return "neutral", 0.0
    side = str(sub.get("signal_side", "neutral"))
    strength = _safe_float(sub.get("strength"))
    return side, strength


def score_micro_by_tier(
    micro: Mapping[str, object],
    tier: str,
) -> Tuple[int, str, str]:
    """Return tier-aware microstructure score delta, reason, and side hint."""
    if not isinstance(micro, Mapping):
        return 0, "", "neutral"

    cfg = _TIER_CONFIGS.get(tier, _TIER_CONFIGS[TIER_SMALL_ALT])

    net_side = str(micro.get("net_side", "neutral"))
    net_strength = _safe_float(micro.get("net_strength"))

    obi_sub = micro.get("obi")
    tfi_sub = micro.get("tfi")
    funding_sub = micro.get("funding")

    obi_side, obi_str = _get_signal_fields(obi_sub)
    tfi_side, tfi_str = _get_signal_fields(tfi_sub)
    funding_side, funding_str = _get_signal_fields(funding_sub)

    if cfg.extreme_funding_only and isinstance(funding_sub, Mapping):
        if not funding_sub.get("is_extreme", False):
            funding_side = "neutral"
            funding_str = 0.0

    # NOTE: funding_side/funding_str/cfg.funding_weight 는 현재 micro score 에 미투입(M-2 wire 결정 대기).
    # 과거 `_ = funding_side` / `_ = funding_str * cfg.funding_weight` 버림 표현식(no-op) 제거(2026-06-30).

    if net_side == "long":
        base_delta = int(round(net_strength * cfg.base_max))
    elif net_side == "short":
        base_delta = -int(round(net_strength * cfg.base_max))
    else:
        base_delta = 0

    confluence_ok = obi_side == tfi_side and obi_side in ("long", "short")
    boost_extra = 0
    boost_tag = ""
    if confluence_ok:
        combined = min(1.0, (obi_str + tfi_str) / 2.0)
        boost_extra = int(round(combined * cfg.boost_max))
        if obi_side == "short":
            boost_extra = -boost_extra
        boost_tag = f" +OBI/TFI({obi_side})"

    total_delta = base_delta
    if confluence_ok and obi_side == "long":
        total_delta += max(0, boost_extra)
    elif confluence_ok and obi_side == "short":
        total_delta += min(0, boost_extra)

    cap = cfg.base_max + cfg.boost_max
    total_delta = max(-cap, min(cap, total_delta))

    if total_delta != 0:
        reason = f"micro[{tier}] net={net_side}({net_strength:.2f}){boost_tag}"
    else:
        reason = ""

    side_pref = net_side if net_side in ("long", "short") else (
        obi_side if confluence_ok else "neutral"
    )

    return total_delta, reason, side_pref


def check_micro_hard_block(
    micro: Mapping[str, object],
    tier: str,
    signal_side: str,
) -> bool:
    """Return whether tier-aware microstructure hard-blocks the signal side."""
    if not _env_flag("CRYPTO_MICROSTRUCTURE_ENABLED", default=True):
        return False
    if not isinstance(micro, Mapping):
        return False

    cfg = _TIER_CONFIGS.get(tier, _TIER_CONFIGS[TIER_SMALL_ALT])
    btc_obi_thresh = _env_float(
        "CRYPTO_MICRO_HARD_BLOCK_BTC_OBI",
        max(cfg.obi_hard_block_thresh, 0.60) if tier == TIER_BTC else cfg.obi_hard_block_thresh,
    )
    major_obi_thresh = _env_float(
        "CRYPTO_MICRO_HARD_BLOCK_MAJOR_OBI",
        max(cfg.obi_hard_block_thresh, 0.60) if tier == TIER_MAJOR_ALT else cfg.obi_hard_block_thresh,
    )
    major_tfi_thresh = _env_float("CRYPTO_MICRO_HARD_BLOCK_MAJOR_TFI", 0.45)
    opposite = "short" if signal_side == "long" else "long"

    if tier == TIER_BTC and cfg.obi_hard_block_thresh > 0:
        obi_side, obi_str = _get_signal_fields(micro.get("obi"))
        if obi_side == opposite and obi_str >= btc_obi_thresh:
            return True

    elif tier == TIER_MAJOR_ALT and cfg.obi_hard_block_thresh > 0:
        obi_side, obi_str = _get_signal_fields(micro.get("obi"))
        tfi_side, tfi_str = _get_signal_fields(micro.get("tfi"))
        if (
            obi_side == opposite and tfi_side == opposite
            and obi_str >= major_obi_thresh
            and tfi_str >= major_tfi_thresh
        ):
            return True

    elif tier == TIER_SMALL_ALT:
        funding_sub = micro.get("funding")
        lsr_sub = micro.get("long_short_ratio")
        if isinstance(funding_sub, Mapping) and funding_sub.get("is_extreme", False):
            funding_side, _ = _get_signal_fields(funding_sub)
            lsr_side, lsr_str = _get_signal_fields(lsr_sub)
            if funding_side == opposite and lsr_side == opposite and lsr_str > 0:
                return True

    return False
