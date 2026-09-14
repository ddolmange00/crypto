"""Decision-time source admission, independent of any vendor/network fixture."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.market_data.models import (
    SourceAvailability, SourceMetricIdentity, eligible_for_decision,
)

NOW = datetime(2026, 9, 11, tzinfo=timezone.utc)


def identity(**changes):
    value = SourceMetricIdentity(
        "test", "netflow", "BTC", "bitcoin", None, "exchange_addresses",
        "labels-1", "1d", "query-1", "BTC", "flow-1",
    )
    return replace(value, **changes)


def source(**changes):
    value = SourceAvailability(
        identity(), "day-1", "observation", NOW-timedelta(days=1), NOW,
        None, None, None, None, None, NOW, NOW, "revision-1", None, None,
        "receipt-1", "raw-1", "current", "expected_intervals", "domain-1",
        1, 1, True, None, "usable", "complete_observation",
        expires_at=NOW+timedelta(hours=1),
    )
    return replace(value, **changes)


def test_received_history_is_never_backdated_to_event_time():
    fact = source(received_at=NOW+timedelta(days=2), available_at=NOW+timedelta(days=2),
                  expires_at=None)
    assert not eligible_for_decision(fact, NOW)
    assert eligible_for_decision(fact, fact.available_at)


@pytest.mark.parametrize("field", ["measurement_start", "measurement_end", "computed_at",
                                   "published_at", "model_issued_at"])
def test_future_input_or_publication_cannot_enter_current_decision(field):
    changes = {field: NOW+timedelta(seconds=1)}
    if field == "measurement_start":
        changes["measurement_end"] = NOW+timedelta(seconds=2)
    assert not eligible_for_decision(source(**changes), NOW)


def test_model_target_is_not_future_observation():
    fact = source(evidence_kind="model", model_issued_at=NOW,
                  forecast_target_start=NOW+timedelta(hours=1),
                  forecast_target_end=NOW+timedelta(days=1))
    assert eligible_for_decision(fact, NOW)
    assert not eligible_for_decision(replace(fact, measurement_end=NOW+timedelta(seconds=1)), NOW)
    assert not eligible_for_decision(replace(fact, model_issued_at=None), NOW)


def test_expiry_is_exact_and_does_not_require_another_response():
    fact = source()
    assert eligible_for_decision(fact, fact.expires_at-timedelta(microseconds=1))
    assert fact.status_at(fact.expires_at) == "stale"
    assert not eligible_for_decision(fact, fact.expires_at)
    assert fact.status_at(fact.expires_at+timedelta(microseconds=1)) == "stale"
    assert source(status="auth_required").status_at(fact.expires_at) == "auth_required"


@pytest.mark.parametrize("status", ["missing", "stale", "unsupported", "auth_required",
                                    "rate_limited", "invalid", "error"])
def test_unavailable_input_is_not_a_computation(status):
    assert not eligible_for_decision(source(status=status), NOW)


def test_fresh_partial_coverage_does_not_authorize_continuous_difference():
    fact = source(coverage_numerator=8, coverage_denominator=10,
                  computation_admissibility="partial")
    assert fact.status_at(NOW) == "current"
    assert not eligible_for_decision(fact, NOW)
    assert replace(fact, coverage_domain_digest="different_gaps") != fact


@pytest.mark.parametrize("changes", [
    {"period": "15m"}, {"population_version": "labels-2"}, {"unit": "USDT"},
    {"metric": "exchange_reserve"}, {"chain": "ethereum"},
    {"query_definition_digest": "different_model_range"},
])
def test_different_metric_definitions_are_different_series(changes):
    assert identity(**changes).digest != identity().digest


@pytest.mark.parametrize("changes", [
    {"available_at": NOW-timedelta(microseconds=1)},
    {"received_at": NOW.replace(tzinfo=None)},
    {"coverage_numerator": 11, "coverage_denominator": 10},
    {"coverage_denominator": True}, {"revision_order": -1}, {"revision_order": True},
    {"supersedes_revision_id": "revision-1"}, {"evidence_kind": "proxy"},
    {"forecast_target_end": NOW+timedelta(days=1)},
])
def test_invalid_metadata_is_rejected(changes):
    with pytest.raises(ValueError):
        source(**changes)
