"""D8 central per-field freshness registry contracts."""

from __future__ import annotations

import pytest

from auto_trade.market_data.source_fields import (
    MARK_FIELD,
    PRODUCED_SOURCE_FIELD_NAMES,
    PRODUCER_TO_SNAPSHOT_FIELD,
    SOURCE_FIELD_POLICIES,
    mark_max_age_for_scan_cadence,
)


def test_every_produced_scalar_has_exactly_one_freshness_policy() -> None:
    assert set(PRODUCER_TO_SNAPSHOT_FIELD) == set(PRODUCED_SOURCE_FIELD_NAMES)
    assert set(PRODUCER_TO_SNAPSHOT_FIELD.values()) == set(SOURCE_FIELD_POLICIES)


def test_mark_is_the_only_universal_coherent_field() -> None:
    required = [
        name for name, policy in SOURCE_FIELD_POLICIES.items() if policy.coherent_required
    ]
    assert required == [MARK_FIELD]
    assert SOURCE_FIELD_POLICIES[MARK_FIELD].freshness_owner == "universal"
    assert all(
        policy.freshness_owner == "consumer"
        for name, policy in SOURCE_FIELD_POLICIES.items()
        if name != MARK_FIELD
    )


def test_mark_age_tracks_scan_cadence_but_never_exceeds_policy_cap() -> None:
    assert mark_max_age_for_scan_cadence(10.0) == 30.0
    assert mark_max_age_for_scan_cadence(45.0) == 90.0
    assert mark_max_age_for_scan_cadence(600.0) == 90.0
    with pytest.raises(ValueError):
        mark_max_age_for_scan_cadence(0.0)
