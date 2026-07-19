"""전략 패밀리 B_breakout — 돌파·retest (B*)

``StrategySpec`` 로스터. 엔진셋 = zone_scenario ``_BREAKOUT_RETEST_ENGINES`` SSOT
(``strategies._BREAKOUT_RETEST_ENGINE_NAMES`` re-export 동일 객체).
"""
from __future__ import annotations

from trade.strategy.strategies import (
    EntryCond,
    RegimeCond,
    StrategySpec,
    _BREAKOUT_RETEST_ENGINE_NAMES,
)

STRATEGIES: dict[str, StrategySpec] = {
    "B_breakout_day": StrategySpec(
        strategy_id="B_breakout_day",
        label="전략B — 추세초입 breakout-retest 데이",
        engines=_BREAKOUT_RETEST_ENGINE_NAMES,
        regime_condition=RegimeCond(
            trend_phase_alignment=True,
            trend_phase_stages=frozenset({
                "markup", "bottoming", "markdown_early", "markdown_mid",
            }),
        ),
        trade_style="day",
        entry_condition=EntryCond(scenario_types=frozenset({
            "breakout_retest_long", "support_breakdown_short",
        })),
        priority=55,
    ),
}

__all__ = ["STRATEGIES"]
