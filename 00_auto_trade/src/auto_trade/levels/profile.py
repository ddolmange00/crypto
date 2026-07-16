"""Deterministic volume-at-price profile facts from closed candles."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import List, Optional, Sequence, Tuple

from auto_trade.levels.config import LevelConfig
from auto_trade.observe.models import CandleBar, validate_closed_candles


@dataclass(frozen=True)
class VolumeNode:
    price: float
    volume: float
    volume_share: float


@dataclass(frozen=True)
class ProfileShapeFacts:
    normalized_entropy: float
    volume_skew: float
    peak_count: int
    deepest_valley_share: float


@dataclass(frozen=True)
class VolumeProfile:
    timeframe: str
    watermark: datetime
    poc: float
    vah: float
    val: float
    hvn: Tuple[VolumeNode, ...]
    lvn: Tuple[VolumeNode, ...]
    shape: ProfileShapeFacts
    price_min: float
    price_max: float
    bin_size: float
    histogram: Tuple[float, ...]
    allocation_method: str
    config_fingerprint: str


def _range_overlap_histogram(
    candles: Sequence[CandleBar], bins: int
) -> Optional[Tuple[Tuple[float, ...], float, float]]:
    price_min = min(candle.low for candle in candles)
    price_max = max(candle.high for candle in candles)
    if price_max <= price_min:
        return None
    bin_size = (price_max - price_min) / bins
    if not math.isfinite(bin_size) or bin_size <= 0:
        return None

    histogram = [0.0] * bins
    for candle in candles:
        if candle.volume <= 0:
            continue
        span = candle.high - candle.low
        if span == 0:
            index = min(bins - 1, max(0, int((candle.close - price_min) / bin_size)))
            histogram[index] += candle.volume
            continue
        low_index = min(bins - 1, max(0, int((candle.low - price_min) / bin_size)))
        high_index = min(bins - 1, max(0, int((candle.high - price_min) / bin_size)))
        assigned = 0.0
        allocations = []
        for index in range(low_index, high_index + 1):
            bin_low = price_min + index * bin_size
            bin_high = bin_low + bin_size
            overlap = max(0.0, min(candle.high, bin_high) - max(candle.low, bin_low))
            amount = candle.volume * overlap / span
            if amount > 0:
                allocations.append((index, amount))
                assigned += amount
        for index, amount in allocations:
            histogram[index] += amount
        if allocations:
            histogram[allocations[-1][0]] += candle.volume - assigned

    if sum(histogram) <= 0:
        return None
    return tuple(histogram), price_min, bin_size


def _smooth(histogram: Sequence[float], radius: int) -> List[float]:
    output = []
    for index in range(len(histogram)):
        low = max(0, index - radius)
        high = min(len(histogram), index + radius + 1)
        output.append(sum(histogram[low:high]) / (high - low))
    return output


def _nodes(
    histogram: Sequence[float],
    price_min: float,
    bin_size: float,
    config: LevelConfig,
) -> Tuple[Tuple[VolumeNode, ...], Tuple[VolumeNode, ...]]:
    poc_volume = max(histogram)
    nonzero = [value for value in histogram if value > 0]
    if poc_volume <= 0 or not nonzero:
        return (), ()

    separation = max(1, int(config.peak_separation_fraction * len(histogram)))
    smooth = _smooth(histogram, separation)
    smooth_nonzero = [value for value in smooth if value > 0]
    threshold = config.hvn_mean_factor * sum(smooth_nonzero) / len(smooth_nonzero)
    candidates = []
    for index, value in enumerate(smooth):
        if value < threshold or value <= 0:
            continue
        low = max(0, index - separation)
        high = min(len(smooth), index + separation + 1)
        if value >= max(smooth[low:high]):
            candidates.append(index)

    merged: List[int] = []
    for index in candidates:
        if merged and index - merged[-1] <= separation:
            if smooth[index] > smooth[merged[-1]]:
                merged[-1] = index
        else:
            merged.append(index)

    snapped = []
    for index in merged:
        low = max(0, index - separation)
        high = min(len(histogram), index + separation + 1)
        snapped.append(max(range(low, high), key=lambda item: histogram[item]))
    peaks = sorted(set(snapped))

    hvn = tuple(
        VolumeNode(
            price=price_min + (index + 0.5) * bin_size,
            volume=histogram[index],
            volume_share=histogram[index] / poc_volume,
        )
        for index in peaks
    )
    valleys = []
    for left, right in zip(peaks, peaks[1:]):
        if right - left < 2:
            continue
        index = min(range(left + 1, right), key=lambda item: histogram[item])
        valleys.append(
            VolumeNode(
                price=price_min + (index + 0.5) * bin_size,
                volume=histogram[index],
                volume_share=histogram[index] / poc_volume,
            )
        )
    return hvn, tuple(valleys)


def _value_area(
    histogram: Sequence[float], poc_index: int, target_fraction: float
) -> Tuple[int, int]:
    target = sum(histogram) * target_fraction
    accumulated = histogram[poc_index]
    low = high = poc_index
    while accumulated < target and (low > 0 or high < len(histogram) - 1):
        below = histogram[low - 1] if low > 0 else -1.0
        above = histogram[high + 1] if high < len(histogram) - 1 else -1.0
        if below >= above and low > 0:
            low -= 1
            accumulated += histogram[low]
        elif high < len(histogram) - 1:
            high += 1
            accumulated += histogram[high]
        else:
            break
    return low, high


def _shape_facts(
    histogram: Sequence[float],
    hvn: Sequence[VolumeNode],
    lvn: Sequence[VolumeNode],
) -> ProfileShapeFacts:
    total = sum(histogram)
    probabilities = [value / total for value in histogram if value > 0]
    entropy = -sum(probability * math.log(probability) for probability in probabilities)
    entropy_scale = math.log(len(histogram)) if len(histogram) > 1 else 1.0
    normalized_entropy = entropy / entropy_scale if entropy_scale > 0 else 0.0

    center = (len(histogram) - 1) / 2
    denominator = total * max(center, 1.0)
    volume_skew = sum((index - center) * value for index, value in enumerate(histogram)) / denominator
    valley_share = min((node.volume_share for node in lvn), default=1.0)
    return ProfileShapeFacts(
        normalized_entropy=max(0.0, min(1.0, normalized_entropy)),
        volume_skew=max(-1.0, min(1.0, volume_skew)),
        peak_count=len(hvn),
        deepest_valley_share=max(0.0, min(1.0, valley_share)),
    )


def build_volume_profile(
    candles: Sequence[CandleBar],
    *,
    timeframe: str,
    watermark: datetime,
    config: LevelConfig,
) -> Optional[VolumeProfile]:
    series = tuple(candles)
    if not timeframe.strip():
        raise ValueError("timeframe must be non-empty")
    if len(series) < config.minimum_candles:
        return None
    validate_closed_candles(series, watermark=watermark)

    result = _range_overlap_histogram(series, config.profile_bins)
    if result is None:
        return None
    histogram, price_min, bin_size = result
    poc_index = max(range(len(histogram)), key=lambda index: histogram[index])
    low_index, high_index = _value_area(
        histogram, poc_index, config.value_area_fraction
    )
    hvn, lvn = _nodes(histogram, price_min, bin_size, config)
    shape = _shape_facts(histogram, hvn, lvn)
    return VolumeProfile(
        timeframe=timeframe.strip(),
        watermark=watermark,
        poc=price_min + (poc_index + 0.5) * bin_size,
        vah=price_min + (high_index + 1) * bin_size,
        val=price_min + low_index * bin_size,
        hvn=hvn,
        lvn=lvn,
        shape=shape,
        price_min=price_min,
        price_max=price_min + len(histogram) * bin_size,
        bin_size=bin_size,
        histogram=histogram,
        allocation_method="range_overlap_uniform",
        config_fingerprint=config.fingerprint,
    )


__all__ = ["ProfileShapeFacts", "VolumeNode", "VolumeProfile", "build_volume_profile"]
