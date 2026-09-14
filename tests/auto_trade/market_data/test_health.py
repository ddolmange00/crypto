from __future__ import annotations

from datetime import datetime, timedelta, timezone

from auto_trade.market_data.health import DataHealthState, FieldRequirement, assess_fields
from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed


NOW = datetime(2026, 7, 16, tzinfo=timezone.utc)


def _value(value, *, event_time=NOW, quality=FieldQuality.VALID):
    return Observed(
        value=value,
        meta=FieldMeta(
            source="source",
            event_time=event_time,
            received_time=NOW,
            received_monotonic=10.0,
            sequence=None,
            quality=quality,
        ),
    )


def test_required_stale_field_makes_health_unusable():
    health = assess_fields(
        {"mark": _value(100.0, event_time=NOW - timedelta(seconds=20))},
        (FieldRequirement("mark", 5.0, 5.0, required=True),),
        now=NOW,
        monotonic_now=10.0,
    )
    assert health.state is DataHealthState.UNUSABLE
    assert health.stale_fields == ("mark",)


def test_optional_missing_field_makes_health_partial():
    health = assess_fields(
        {"mark": _value(100.0)},
        (
            FieldRequirement("mark", 5.0, 5.0, required=True),
            FieldRequirement("news", 300.0, 300.0, required=False),
        ),
        now=NOW,
        monotonic_now=10.0,
    )
    assert health.state is DataHealthState.PARTIAL
    assert health.missing_fields == ("news",)


def test_required_unknown_time_is_unusable():
    health = assess_fields(
        {"mark": _value(100.0, event_time=None)},
        (FieldRequirement("mark", 5.0, 5.0, required=True),),
        now=NOW,
        monotonic_now=10.0,
    )
    assert health.state is DataHealthState.UNUSABLE
    assert health.invalid_fields == ("mark",)

