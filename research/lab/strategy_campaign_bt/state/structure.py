"""Structure levels + noise buffer interface (STRATEGY.md MGMT-02).

noise_buffer = max(tick_resolution, anchor_uncertainty, volatility_component).
Any missing component -> UNMEASURED (never silently 0).
"""
from __future__ import annotations

from dataclasses import dataclass


UNMEASURED = "UNMEASURED"


@dataclass(frozen=True)
class NoiseBuffer:
    tick_resolution: float | str
    anchor_uncertainty: float | str
    volatility_component: float | str

    def value(self) -> float | str:
        parts = [self.tick_resolution, self.anchor_uncertainty, self.volatility_component]
        if any(p == UNMEASURED for p in parts):
            return UNMEASURED
        assert all(isinstance(p, (int, float)) for p in parts)
        return max(parts)  # type: ignore[return-value]


@dataclass(frozen=True)
class Level:
    level_id: str
    lo: float
    hi: float
    anchor_event: str
    formed_at: int
    confirmed_at: int
    available_at: int
