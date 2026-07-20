"""Validated, replayable configuration for level construction."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class LevelConfig:
    profile_bins: int = 240
    value_area_fraction: float = 0.70
    hvn_mean_factor: float = 1.0
    peak_separation_fraction: float = 0.05
    tick_size: float = 0.01
    minimum_candles: int = 10
    naked_poc_max_age_sessions: int = 10

    def __post_init__(self) -> None:
        if (
            isinstance(self.profile_bins, bool)
            or not isinstance(self.profile_bins, int)
            or not 20 <= self.profile_bins <= 2000
        ):
            raise ValueError("profile_bins must be an integer in [20, 2000]")
        if not math.isfinite(self.value_area_fraction) or not 0 < self.value_area_fraction < 1:
            raise ValueError("value_area_fraction must be in (0, 1)")
        if not math.isfinite(self.hvn_mean_factor) or self.hvn_mean_factor <= 0:
            raise ValueError("hvn_mean_factor must be finite and positive")
        if (
            not math.isfinite(self.peak_separation_fraction)
            or not 0 < self.peak_separation_fraction <= 0.5
        ):
            raise ValueError("peak_separation_fraction must be in (0, 0.5]")
        if not math.isfinite(self.tick_size) or self.tick_size <= 0:
            raise ValueError("tick_size must be finite and positive")
        if (
            isinstance(self.minimum_candles, bool)
            or not isinstance(self.minimum_candles, int)
            or self.minimum_candles < 2
        ):
            raise ValueError("minimum_candles must be an integer at least 2")
        if (
            isinstance(self.naked_poc_max_age_sessions, bool)
            or not isinstance(self.naked_poc_max_age_sessions, int)
            or not 1 <= self.naked_poc_max_age_sessions <= 90
        ):
            raise ValueError("naked_poc_max_age_sessions must be in [1, 90]")

    @property
    def fingerprint(self) -> str:
        payload = json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode("ascii")).hexdigest()


__all__ = ["LevelConfig"]
