"""Lab config. Frozen C-E1 params — no tuning to results (spec section 12)."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class CostConfig:
    fee_bps: float = 5.0          # per side, bps
    slippage_bps: float = 2.0     # per side, bps
    funding_per_bar: float = 0.0  # quote per unit per bar (signed at apply time)


@dataclass(frozen=True)
class SplitConfig:
    train: float = 0.5
    val: float = 0.2
    test: float = 0.2
    holdout: float = 0.1  # untouched


@dataclass(frozen=True)
class CE1FrozenParams:
    """Frozen candidate entry params. Do NOT retune on TEST/holdout."""

    trend_window: int = 50
    pullback_window: int = 10
    resume_epsilon_bps: float = 5.0
    version: str = "c-e1-frozen-v1"


@dataclass(frozen=True)
class LabConfig:
    initial_cash: float = 10_000.0
    risk_per_campaign: float = 100.0
    max_layers: int = 3
    costs: CostConfig = field(default_factory=CostConfig)
    splits: SplitConfig = field(default_factory=SplitConfig)
    ce1: CE1FrozenParams = field(default_factory=CE1FrozenParams)
    seed: int = 7
    bars: int = 2000
