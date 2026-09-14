"""Conservative effective sample size for dependent position outcomes.

S12 (2026-09-09) 확장: maker 진입 원장의 수량 가중 경험적 점추정
(:func:`passive_fill_statistics`)도 여기 산다. 기존 최소 건수는 운영상 하한이며, 종속 주문·
부분체결·실수 비용의 alpha 신뢰도나 독립성을 확립하지 않는다. 아래 position outcome 의
유효 표본 수 보정이 이 추정기에 적용되는 것은 아니다. 하한 미달·필요 비용 미측정은 ``None``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable

from auto_trade.execution_costs import PassiveEntrySample, PassiveFillStatistics
from auto_trade.research.learn.paired_block import (
    DEFAULT_ALPHA,
    minimum_sign_resolution_days,
)


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


@dataclass(frozen=True)
class EffectiveObservation:
    """One completed position outcome with its dependence coordinates."""

    position_id: str
    net_r: float
    opened_at: datetime
    closed_at: datetime
    correlation_cluster: str

    def __post_init__(self) -> None:
        for name in ("position_id", "correlation_cluster"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be non-empty")
            object.__setattr__(self, name, value.strip())
        if isinstance(self.net_r, bool) or not isinstance(self.net_r, (int, float)):
            raise TypeError("net_r must be numeric")
        if not math.isfinite(float(self.net_r)):
            raise ValueError("net_r must be finite")
        object.__setattr__(self, "net_r", float(self.net_r))
        _aware(self.opened_at, "opened_at")
        _aware(self.closed_at, "closed_at")
        if self.closed_at < self.opened_at:
            raise ValueError("closed_at must not precede opened_at")


def _temporal_effective_n(observations: tuple[EffectiveObservation, ...]) -> float:
    count = len(observations)
    if count <= 1:
        return float(count)
    values = [item.net_r for item in observations]
    mean = sum(values) / count
    denominator = sum((value - mean) ** 2 for value in values)
    if denominator <= 1e-15:
        return float(count)
    lag_one = sum(
        (values[index - 1] - mean) * (values[index] - mean)
        for index in range(1, count)
    ) / denominator
    positive_rho = min(0.99, max(0.0, lag_one))
    return max(1.0, count * (1.0 - positive_rho) / (1.0 + positive_rho))


def _cluster_concurrent_n(observations: tuple[EffectiveObservation, ...]) -> float:
    """Collapse overlapping positions inside each correlation cluster.

    Greedy interval scheduling returns the maximum number of non-overlapping
    outcomes in each cluster. It is deterministic and never treats concurrent
    same-shock positions as independent samples.
    """

    by_cluster: dict[str, list[EffectiveObservation]] = {}
    for observation in observations:
        by_cluster.setdefault(observation.correlation_cluster, []).append(observation)
    independent = 0
    for cluster_observations in by_cluster.values():
        last_close: datetime | None = None
        for observation in sorted(
            cluster_observations,
            key=lambda item: (item.closed_at, item.opened_at, item.position_id),
        ):
            if last_close is None or observation.opened_at >= last_close:
                independent += 1
                last_close = observation.closed_at
    return float(independent)


def effective_sample_size(
    observations: Iterable[EffectiveObservation],
) -> float:
    """Return the conservative minimum of temporal and cluster adjustments."""

    supplied = tuple(observations)
    if any(not isinstance(item, EffectiveObservation) for item in supplied):
        raise TypeError("observations must contain EffectiveObservation values")
    ordered = tuple(
        sorted(
            supplied,
            key=lambda item: (item.closed_at, item.opened_at, item.position_id),
        )
    )
    if not ordered:
        return 0.0
    return min(
        float(len(ordered)),
        _temporal_effective_n(ordered),
        _cluster_concurrent_n(ordered),
    )


# ── S12: maker 진입 항의 원장 추정 (체결확률 · 역선택 · 대기손실) ─────────────────────────


def minimum_passive_sample_count(alpha: float = DEFAULT_ALPHA) -> int:
    """기존 운영상 최소 종결 주문 수 = ``ceil(log2(1/alpha))`` (0.0125 → 7).

    API·하한의 수치 호환을 위해 ``learn.paired_block.minimum_sign_resolution_days`` 의
    산술을 재사용한다. 그 부호검정 해석은 종속 주문·수량 가중 부분체결·실수 비용으로 옮겨오지
    않는다. 건수 하한 통과는 alpha 신뢰도·독립성·비용 추정의 정밀도를 확립하지 못하며,
    주문을 분할해 늘린 건수도 독립 증거가 아니다. 신뢰구간이나 사전분포를 제공하지 않는다.
    """
    return minimum_sign_resolution_days(alpha)


def passive_fill_statistics(
    samples: Iterable[PassiveEntrySample],
    *,
    alpha: float = DEFAULT_ALPHA,
) -> PassiveFillStatistics | None:
    """종결된 maker 진입 원장에서 비교식의 **maker 쪽 세 항**을 경험적으로 점추정한다.

    * ``fill_probability`` — 수량 가중 체결률 ``Σfilled / Σrequested``. 비교식의 p 는 "이
      주문이 maker 로 채워질 기대 비중"이므로 건수 비율이 아니라 수량 비율이 그 정의다.
    * ``adverse_selection_bps`` — ``Σ(filled * sample.adverse_selection_bps) / Σfilled``.
    * ``wait_loss_bps`` — ``Σ(residual * wait) / Σresidual``, ``residual = requested - filled``.
      만료 뒤 taker 로 넘어갈 때 **실제로 더 낸** 가격 거리
      (:attr:`PassiveEntrySample.realized_wait_loss_bps` — MODEL 결정-mid 추가비용 또는
      legacy limit 상한 대용치). 두 단위 계약을 혼합하면 미측정이며, context/model별
      분리는 호출자가 담당한다. MODEL 비용은 수익/edge calibration에 쓰지 않는다.

    하한 미달 또는 양의 체결량·잔량 중 **하나라도** 필요한 비용 관측이 누락·비유한이면
    ``None`` (미측정) 이다. 노출이 0 인 비용 필드는 무시하고, 해당 항의 총노출이 0 일 때만
    0 으로 표현한다. 수량 자체는 ``PassiveEntrySample`` 이 ``ValueError`` 로 거절하며,
    유한한 수량의 합이 표현 범위를 넘으면 미측정이다. 수량·체결률을 clamp 하지 않는다.
    관측 비용을 유지한 주문 분할 전후 모두 하한 이상이면 비용 점추정은 불변이다.
    최소 건수는 alpha 신뢰도나 독립성을 확립하지 않으며, 신뢰구간·사전분포는 없다.
    """
    rows = tuple(samples)
    if any(not isinstance(item, PassiveEntrySample) for item in rows):
        raise TypeError("samples must contain PassiveEntrySample values")
    floor = minimum_passive_sample_count(alpha)
    if len(rows) < floor:
        return None
    if len({row.cost_basis for row in rows}) != 1:
        return None
    residuals = tuple(row.requested_quantity - row.filled_quantity for row in rows)
    try:
        requested = math.fsum(row.requested_quantity for row in rows)
        filled = math.fsum(row.filled_quantity for row in rows)
        residual = math.fsum(residuals)
    except OverflowError:
        return None
    markouts = []
    waits = []
    for row, remaining in zip(rows, residuals):
        if row.filled_quantity > 0:
            markout = row.adverse_selection_bps
            if markout is None or not math.isfinite(markout):
                return None
            markouts.append((row.filled_quantity / filled) * markout)
        if remaining > 0:
            wait = row.realized_wait_loss_bps
            if wait is None or not math.isfinite(wait):
                return None
            waits.append((remaining / residual) * wait)
    return PassiveFillStatistics(
        fill_probability=filled / requested,
        adverse_selection_bps=math.fsum(markouts),
        wait_loss_bps=math.fsum(waits),
        sample_count=len(rows),
    )


__all__ = [
    "EffectiveObservation",
    "effective_sample_size",
    "minimum_passive_sample_count",
    "passive_fill_statistics",
]
