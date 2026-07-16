"""Typed, immutable runtime configuration for the V3 application."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Mapping, Optional, Tuple

from auto_trade.infra.endpoints import EffectEndpoint


CORE_SYMBOLS: Tuple[str, ...] = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "XRPUSDT",
    "BNBUSDT",
    "DOGEUSDT",
)


class RuntimeMode(str, Enum):
    SHADOW = "shadow"
    PAPER_REPLAY = "paper_replay"
    BINANCE_VIRTUAL = "binance_virtual"


NUMERIC_TUNING_KEYS = frozenset(
    {
        "entry.buffer_atr",
        "risk.edge_slope",
    }
)
NUMERIC_TUNING_BOUNDS = MappingProxyType(
    {
        "entry.buffer_atr": (0.0, 5.0),
        "risk.edge_slope": (0.0, 1.0),
    }
)


@dataclass(frozen=True)
class RuntimeConfig:
    mode: RuntimeMode
    symbols: Tuple[str, ...] = CORE_SYMBOLS
    strategy_ids: Tuple[str, ...] = ()
    numeric_tuning: Mapping[str, float] = field(default_factory=dict)
    effect_endpoint: Optional[EffectEndpoint] = None
    version: int = 1

    def __post_init__(self) -> None:
        if not isinstance(self.mode, RuntimeMode):
            raise TypeError("mode must be a RuntimeMode")
        if self.version < 1:
            raise ValueError("config version must be positive")

        symbols = tuple(value.strip().upper() for value in self.symbols)
        if not symbols or any(not value for value in symbols):
            raise ValueError("symbols must be non-empty")
        if len(set(symbols)) != len(symbols):
            raise ValueError("symbols must be unique")

        strategies = tuple(value.strip() for value in self.strategy_ids)
        if any(not value for value in strategies):
            raise ValueError("strategy ids must be non-empty")
        if len(set(strategies)) != len(strategies):
            raise ValueError("strategy ids must be unique")

        tuning: dict[str, float] = {}
        for raw_key, raw_value in self.numeric_tuning.items():
            key = raw_key.strip().lower()
            if not key:
                raise ValueError("numeric tuning key must be non-empty")
            if key not in NUMERIC_TUNING_KEYS:
                raise ValueError(f"not a registered numeric tuning key: {raw_key}")
            if isinstance(raw_value, bool) or not isinstance(raw_value, (int, float)):
                raise TypeError(f"numeric tuning value must be numeric: {raw_key}")
            value = float(raw_value)
            if not math.isfinite(value):
                raise ValueError(f"numeric tuning value must be finite: {raw_key}")
            lower, upper = NUMERIC_TUNING_BOUNDS[key]
            if not lower < value <= upper:
                raise ValueError(f"numeric tuning value outside registered bounds: {raw_key}")
            tuning[key] = value

        if self.mode is RuntimeMode.BINANCE_VIRTUAL:
            if self.effect_endpoint is None:
                raise ValueError("binance_virtual requires the virtual effect endpoint")
        elif self.effect_endpoint is not None:
            raise ValueError(f"{self.mode.value} must not configure an effect endpoint")

        object.__setattr__(self, "symbols", symbols)
        object.__setattr__(self, "strategy_ids", strategies)
        object.__setattr__(self, "numeric_tuning", MappingProxyType(tuning))

    @property
    def digest(self) -> str:
        payload = {
            "mode": self.mode.value,
            "symbols": self.symbols,
            "strategy_ids": self.strategy_ids,
            "numeric_tuning": dict(self.numeric_tuning),
            "effect_endpoint": (
                self.effect_endpoint.base_url if self.effect_endpoint is not None else None
            ),
            "version": self.version,
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode()).hexdigest()
