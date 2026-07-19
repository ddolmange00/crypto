"""전략 패밀리 S_sweep — 스윕/거짓돌파 반전 (S*)

swing/scalp 엔진셋 SSOT = ``strategies._SWEEP_*_ENGINE_NAMES``.
"""
from __future__ import annotations

from trade.strategy.strategies import (
    EntryCond,
    RegimeCond,
    StrategySpec,
    _SWEEP_SCALP_ENGINE_NAMES,
    _SWEEP_SWING_ENGINE_NAMES,
)

STRATEGIES: dict[str, StrategySpec] = {
    "S_sweep_reversal_swing": StrategySpec(
        strategy_id="S_sweep_reversal_swing",
        label="전략S(스윙) — 구조적 스윕/거짓돌파 반전",
        engines=_SWEEP_SWING_ENGINE_NAMES,
        regime_condition=RegimeCond(),
        trade_style="swing",
        entry_condition=EntryCond(scenario_types=frozenset({
            "sweep_reclaim_long", "sweep_reclaim_short",
        })),
        priority=58,
    ),
    "S_sweep_reversal_scalp": StrategySpec(
        strategy_id="S_sweep_reversal_scalp",
        label="전략S(스캘프) — 청산 스윕 반등",
        engines=_SWEEP_SCALP_ENGINE_NAMES,
        regime_condition=RegimeCond(),
        trade_style="scalp",
        entry_condition=EntryCond(scenario_types=frozenset({
            "sweep_reclaim_long", "sweep_reclaim_short",
        })),
        priority=58,
    ),
}

__all__ = ["STRATEGIES"]
