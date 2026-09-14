from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.market_data.quality import (
    FieldMeta,
    FieldQuality,
    FreshnessPolicy,
    Observed,
    ReceptionStatus,
    assess_quality,
)


NOW = datetime(2026, 7, 16, 0, 0, tzinfo=timezone.utc)


def _observed(
    value=100.0,
    *,
    event_time=NOW,
    received_time=NOW,
    received_monotonic=10.0,
    available_at=None,
    reception_status=ReceptionStatus.DELIVERED,
):
    return Observed(
        value=value,
        meta=FieldMeta(
            source="binance_futures_public",
            event_time=event_time,
            received_time=received_time,
            received_monotonic=received_monotonic,
            sequence=1,
            quality=FieldQuality.VALID,
            available_at=available_at,
            reception_status=reception_status,
        ),
    )


def test_valid_field_requires_value_and_aware_event_time():
    policy = FreshnessPolicy(5.0, 5.0)
    assert assess_quality(_observed(), policy, now=NOW, monotonic_now=10.0) is FieldQuality.VALID

    with pytest.raises(ValueError, match="timezone-aware"):
        FieldMeta(
            source="source",
            event_time=NOW.replace(tzinfo=None),
            received_time=NOW,
            received_monotonic=1.0,
            sequence=None,
            quality=FieldQuality.VALID,
        )


def test_unknown_timestamp_is_unknown_time_not_fresh():
    observed = _observed(event_time=None)
    quality = assess_quality(observed, FreshnessPolicy(5.0, 5.0), now=NOW, monotonic_now=10.0)
    assert quality is FieldQuality.UNKNOWN_TIME


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_nan_and_infinity_are_invalid(value):
    quality = assess_quality(_observed(value=value), FreshnessPolicy(5.0, 5.0), now=NOW, monotonic_now=10.0)
    assert quality is FieldQuality.INVALID


def test_future_clock_skew_is_invalid():
    observed = _observed(event_time=NOW + timedelta(seconds=3))
    policy = FreshnessPolicy(10.0, 10.0, max_future_skew_seconds=1.0)
    assert assess_quality(observed, policy, now=NOW, monotonic_now=10.0) is FieldQuality.INVALID


def test_small_availability_skew_is_allowed_but_real_future_knowledge_is_invalid():
    offset_step = _observed(
        event_time=NOW - timedelta(seconds=1),
        available_at=NOW + timedelta(milliseconds=200),
    )
    policy = FreshnessPolicy(10.0, 10.0, max_future_skew_seconds=1.0)
    assert assess_quality(
        offset_step, policy, now=NOW, monotonic_now=10.0
    ) is FieldQuality.VALID

    observed = _observed(
        event_time=NOW - timedelta(seconds=1),
        available_at=NOW + timedelta(seconds=60),
    )
    assert assess_quality(observed, policy, now=NOW, monotonic_now=10.0) is FieldQuality.INVALID


@pytest.mark.parametrize(
    "status",
    (
        ReceptionStatus.CONNECTED,
        ReceptionStatus.NO_DELIVERY,
        ReceptionStatus.DISCONNECTED,
        ReceptionStatus.MISSING,
    ),
)
def test_connection_without_delivery_is_unavailable(status):
    observed = _observed(reception_status=status)
    assert (
        assess_quality(
            observed, FreshnessPolicy(5.0, 5.0), now=NOW, monotonic_now=10.0
        )
        is FieldQuality.UNAVAILABLE
    )


def test_observed_no_event_zero_is_not_missing():
    observed = _observed(value=0.0, reception_status=ReceptionStatus.NO_EVENT)
    assert (
        assess_quality(
            observed, FreshnessPolicy(5.0, 5.0), now=NOW, monotonic_now=10.0
        )
        is FieldQuality.VALID
    )


def test_transport_age_and_cache_age_are_both_enforced():
    transport_stale = _observed(event_time=NOW - timedelta(seconds=6))
    cache_stale = _observed(received_monotonic=3.0)
    policy = FreshnessPolicy(5.0, 5.0)

    assert assess_quality(transport_stale, policy, now=NOW, monotonic_now=10.0) is FieldQuality.STALE
    assert assess_quality(cache_stale, policy, now=NOW, monotonic_now=10.0) is FieldQuality.STALE


def test_existing_failure_quality_is_not_upgraded():
    observed = _observed()
    observed = Observed(
        value=observed.value,
        meta=FieldMeta(
            source=observed.meta.source,
            event_time=observed.meta.event_time,
            received_time=observed.meta.received_time,
            received_monotonic=observed.meta.received_monotonic,
            sequence=observed.meta.sequence,
            quality=FieldQuality.GAPPED,
        ),
    )
    assert assess_quality(observed, FreshnessPolicy(5.0, 5.0), now=NOW, monotonic_now=10.0) is FieldQuality.GAPPED

