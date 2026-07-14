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


from trade.infra.common.env import env_bool as _env_bool  # R1: env commons SSOT (byte-identical)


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


def _env_float_any(name: str, default: float) -> float:
    """_env_float 는 (0,1] 만 허용(pct 용). k 는 임의 양수 허용 → 별도."""
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        v = float(raw)
        return v if (v == v and v >= 0) else default
    except (TypeError, ValueError):
        return default


def _conviction_partial_k() -> float:
    """conviction→partial pct 스케일 강도. partial_pct = base×(1 − k×conviction). default **0.5**
    (= replay policy_winner_timing wt_partial_conv_gain 검증값, partial 레버 +0.100R). 섀도우 튜닝 =
    env CRYPTO_EXIT_CONVICTION_PARTIAL_K. conviction+1→base×0.5(hold 더)·−1→base×1.5(scale out 더)."""
    return _env_float_any("CRYPTO_EXIT_CONVICTION_PARTIAL_K", 0.5)


# conviction partial 전용 ceil = 0.90(replay 검증 clamp — vol_state 의 0.99 와 별개, TP2 러너 보호 강화).
_CONVICTION_PARTIAL_CEIL = 0.90


def apply_conviction_to_partial_pct(base_pct: float, conviction: Optional[float]) -> float:
    """winner-timing 결정3/17: TP1 부분익절 pct 를 conviction 으로 적응(단일 경로·항상 적용).

    **conviction↑(러너 살아있음=thesis alive) → partial pct↓(hold 더=러너 room)** · 낮음/음수 → pct↑(scale
    out 더=약한 포지션 익절 확보). partial_pct = base×(1 − k×clamp(conviction,−1,1)), **하드 clamp [0.10,0.90]**
    (≥1.0=전량청산 masquerade 차단·≤0.10=TP1 무의미 방지). None/NaN(캔들부족=데이터부재 분기) → 무변경.
    설계 §8.1 §2-C(conviction↑→보류) · replay policy_winner_timing partial 레버(+0.100R) 정합."""
    if conviction is None:
        return base_pct
    c = float(conviction)
    if not (c == c):   # NaN
        return base_pct
    c = max(-1.0, min(1.0, c))
    adjusted = base_pct * (1.0 - _conviction_partial_k() * c)
    adjusted = max(_PARTIAL_PCT_FLOOR, min(_CONVICTION_PARTIAL_CEIL, adjusted))  # replay 검증 clamp [0.10,0.90]
    if adjusted != base_pct:
        logger.info("[exit_conv] partial pct %.3f->%.3f conv=%.2f", base_pct, adjusted, c)
    return adjusted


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
