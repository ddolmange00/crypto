from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.learn.effective_n import EffectiveObservation, effective_sample_size


NOW = datetime(2026, 7, 17, 10, tzinfo=timezone.utc)


def _observation(
    position_id: str,
    net_r: float,
    opened_at: datetime,
    closed_at: datetime,
    cluster: str,
) -> EffectiveObservation:
    return EffectiveObservation(
        position_id=position_id,
        net_r=net_r,
        opened_at=opened_at,
        closed_at=closed_at,
        correlation_cluster=cluster,
    )


def test_effective_n_attenuates_temporal_dependence_and_concurrency():
    concurrent = (
        _observation("p1", 0.1, NOW, NOW + timedelta(hours=1), "btc-beta"),
        _observation("p2", 0.2, NOW, NOW + timedelta(hours=1), "btc-beta"),
    )
    assert effective_sample_size(concurrent) == pytest.approx(1.0)

    sequential = tuple(
        _observation(
            f"p{index}",
            float(index),
            NOW + timedelta(hours=index * 2),
            NOW + timedelta(hours=index * 2 + 1),
            f"cluster-{index}",
        )
        for index in range(1, 5)
    )
    result = effective_sample_size(sequential)
    assert 1.0 < result < len(sequential)


def test_effective_observation_refuses_invalid_time_and_numeric_inputs():
    with pytest.raises(ValueError, match="closed_at"):
        _observation("p1", 0.1, NOW, NOW - timedelta(seconds=1), "btc-beta")
    with pytest.raises(ValueError, match="finite"):
        _observation("p1", float("nan"), NOW, NOW, "btc-beta")
