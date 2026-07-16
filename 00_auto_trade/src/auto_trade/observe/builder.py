"""Deterministic coherent SymbolSnapshot assembly from normalized facts."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Mapping, Tuple

from auto_trade.observe.health import FieldRequirement, assess_fields
from auto_trade.observe.models import CandleBar, MarketConditionSet, SymbolSnapshot, Timeframe
from auto_trade.observe.quality import Observed


def build_symbol_snapshot(
    *,
    symbol: str,
    fields: Mapping[str, Observed[object]],
    candles: Mapping[Timeframe, Tuple[CandleBar, ...]],
    requirements: Tuple[FieldRequirement, ...],
    market_conditions: MarketConditionSet,
    captured_at: datetime,
    monotonic_now: float,
) -> SymbolSnapshot:
    if captured_at.tzinfo is None or captured_at.utcoffset() is None:
        raise ValueError("captured_at must be timezone-aware")
    copied_fields = dict(fields)
    requirements = tuple(requirements)
    health = assess_fields(
        copied_fields,
        requirements,
        now=captured_at,
        monotonic_now=monotonic_now,
    )
    required_times = []
    for requirement in requirements:
        if not requirement.required:
            continue
        observed = copied_fields.get(requirement.name)
        if observed is not None and observed.meta.event_time is not None:
            required_times.append(observed.meta.event_time)
    watermark = min((captured_at, *required_times))
    closed_candles = {
        timeframe: tuple(candle for candle in series if candle.close_time <= watermark)
        for timeframe, series in candles.items()
    }
    identity = {
        "symbol": symbol.strip().upper(),
        "captured_at": captured_at.isoformat(),
        "watermark": watermark.isoformat(),
        "fields": {
            name: {
                "value": observed.value,
                "source": observed.meta.source,
                "event_time": (
                    observed.meta.event_time.isoformat()
                    if observed.meta.event_time is not None
                    else None
                ),
                "received_time": observed.meta.received_time.isoformat(),
                "sequence": observed.meta.sequence,
                "quality": observed.meta.quality.value,
            }
            for name, observed in sorted(copied_fields.items())
        },
        "candles": {
            timeframe.value: [
                (
                    candle.open_time.isoformat(),
                    candle.close_time.isoformat(),
                    candle.open,
                    candle.high,
                    candle.low,
                    candle.close,
                    candle.volume,
                )
                for candle in series
            ]
            for timeframe, series in sorted(
                closed_candles.items(), key=lambda item: item[0].value
            )
        },
        "condition_revision": market_conditions.revision,
    }
    encoded = json.dumps(
        identity, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str
    )
    frame_id = f"frame-{hashlib.sha256(encoded.encode()).hexdigest()[:24]}"
    return SymbolSnapshot(
        frame_id=frame_id,
        symbol=symbol,
        captured_at=captured_at,
        coherent_watermark=watermark,
        fields=copied_fields,
        candles=closed_candles,
        data_health=health,
        market_conditions=market_conditions,
    )


__all__ = ["build_symbol_snapshot"]
