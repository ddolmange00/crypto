"""Partial Exit — TP1 부분익절 pct 의 vol_state 적응 헬퍼.

⭐ 2026-05-23 cranky-wilbur Phase A: STOCKBOT 청산 알고리즘 포팅.

라이브 partial 경로 = PositionMonitor.check_and_act inline (SCALP 50% / SWING 33%,
settings.scalp_tp1_qty_pct / swing_tp1_qty_pct). 본 모듈은 그 비율을 vol_state 로
적응하는 순수 헬퍼(apply_vol_state_to_partial_pct)와 env 게이트를 제공한다.

env 게이트:
  CRYPTO_PARTIAL_TP1_ENABLED       (default ON)
  CRYPTO_PARTIAL_TP1_PCT           (default 0.30)
  CRYPTO_EXIT_VOL_PARTIAL_ENABLED  (default ON — vol_state 적응)
"""
from __future__ import annotations

import logging
import os
from typing import Optional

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


from engine.infra.common.env import env_bool as _env_bool  # R1: env commons SSOT (byte-identical)


def is_enabled() -> bool:
    return _env_bool("CRYPTO_PARTIAL_TP1_ENABLED", True)


def get_partial_pct() -> float:
    """TP1 부분익절 비율 (default 0.30)."""
    return _env_float("CRYPTO_PARTIAL_TP1_PCT", DEFAULT_PARTIAL_PCT)


# AB-0027 D6 slice2: partial-TP pct 의 vol_state 적응 (on/off, R9 default OFF).
# 하드코딩 안전 clamp — pct 가 절대 1.0 도달 못 하게(전량청산=TP2 runner 파괴 차단) + 최소 10% 보장.
_PARTIAL_PCT_FLOOR = 0.10
_PARTIAL_PCT_CEIL = 0.99


def _exit_vol_partial_enabled() -> bool:
    """AB-0027 D6: vol_state partial-pct 적응 on/off. default ON (2026-07-02 대표님 지시 —
    R9 보류 해제, 성과 역행 시 정비 OFF=env 0 rollback)."""
    raw = os.environ.get("CRYPTO_EXIT_VOL_PARTIAL_ENABLED", "1").strip().lower()
    return raw not in ("0", "false", "no", "off", "")


def apply_vol_state_to_partial_pct(base_pct: float, vol_state: Optional[str]) -> float:
    """D6: TP1 부분익절 pct 를 vol_state 로 적응. off(default) → base 그대로(byte-identical).

    on → base × partial_pct_vol_factor(panic 더 잠금 / calm 덜), **하드코딩 clamp [0.10,0.99]**
    (env-immune; pct≥1.0=전량청산 masquerade 차단, ≤0.10=TP1 무의미 방지). vol_state None/factor 1.0 → 무변경.
    """
    if not _exit_vol_partial_enabled() or vol_state is None:
        return base_pct
    try:
        from trade.entry.threshold_resolver import partial_pct_vol_factor
        factor = partial_pct_vol_factor(vol_state)
    except Exception:  # noqa: BLE001 — 실패 시 무변경(보수)
        return base_pct
    if not (factor == factor and factor > 0) or factor == 1.0:
        return base_pct
    adjusted = max(_PARTIAL_PCT_FLOOR, min(_PARTIAL_PCT_CEIL, base_pct * factor))
    logger.info("[exit_vol] partial pct %.3f->%.3f vol=%s (enabled)", base_pct, adjusted, vol_state)
    return adjusted
