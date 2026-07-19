"""Strategy family packages — StrategySpec 로스터를 패밀리별로 분리.

런타임 병합 SSOT = ``trade.strategy.strategies.STRATEGIES``
(본 패키지 ``all_family_strategies()`` 가 패밀리 roster 를 합친다).

엔진 구현 파일은 ``trade.strategy.engines`` 에 유지(import 경로 불변).
"""
from __future__ import annotations

from typing import Dict

from trade.strategy.strategies import StrategySpec

_FAMILY_MODULES = (
    "A_trend",
    "B_breakout",
    "S_sweep",
    "C_chart",
    "L_level",
    "BM_momentum",
    "RF_fade",
    "R_research",
    "Z_extreme",
    "SW_second_entry",
)


def all_family_strategies() -> Dict[str, StrategySpec]:
    """패밀리 roster 를 합쳐 strategy_id → StrategySpec dict 반환."""
    out: Dict[str, StrategySpec] = {}
    for name in _FAMILY_MODULES:
        mod = __import__(
            f"trade.strategy.families.{name}.roster",
            fromlist=["STRATEGIES"],
        )
        for sid, spec in mod.STRATEGIES.items():
            if sid in out:
                raise RuntimeError(f"duplicate strategy_id across families: {sid}")
            out[sid] = spec
    return out


__all__ = ["all_family_strategies"]
