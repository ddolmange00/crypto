"""GammaPinFact: the sign-free contract, its invariants, and the pin-source precedence."""

from __future__ import annotations

from dataclasses import fields
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.market_data.gamma_fact import (
    PIN_SOURCE_DOMINANT_WALL,
    PIN_SOURCE_MAX_PAIN,
    GammaPinFact,
    abstain,
)


NOW = datetime(2026, 7, 26, 12, 0, tzinfo=timezone.utc)


def _usable(**overrides) -> GammaPinFact:
    payload = dict(
        currency="BTC",
        usable=True,
        reason="pin_observed",
        observed_at=NOW,
        snapshot_age_seconds=30.0,
        max_pain=64_000.0,
        max_pain_expiry=NOW + timedelta(hours=20),
        dominant_wall_strike=70_000.0,
        dominant_wall_notional=1.2e8,
        gamma_notional_total=4.086e8,
        gamma_flip_level=62_216.5,
    )
    payload.update(overrides)
    return GammaPinFact(**payload)


# ── The type IS the sign boundary (INN-1b) ───────────────────────────────────


def test_the_fact_carries_no_signed_or_convention_field() -> None:
    """A judgment path must not be able to read the unmeasured dealer sign, even by accident."""
    names = {item.name for item in fields(GammaPinFact)}
    assert "gex_total" not in names
    assert "sign_convention" not in names
    assert not {name for name in names if "sign" in name or "gex_total" in name}


# ── Abstain shape (blind carries a reason) ───────────────────────────────────


def test_abstain_is_unusable_with_its_reason_and_no_coordinates() -> None:
    fact = abstain("btc", "no_feed(collector_unwired)")
    assert (fact.currency, fact.usable) == ("BTC", False)
    assert fact.reason == "no_feed(collector_unwired)"
    assert fact.pin_coordinate is None and fact.pin_source is None
    assert fact.observed_at is None


@pytest.mark.parametrize("reason", ("", "   "))
def test_an_empty_reason_is_refused(reason) -> None:
    with pytest.raises(ValueError):
        abstain("BTC", reason)


# ── usable => it actually carries what "usable" claims ───────────────────────


def test_usable_requires_an_observation_instant() -> None:
    with pytest.raises(ValueError):
        _usable(observed_at=None)


def test_usable_requires_a_pin_coordinate() -> None:
    with pytest.raises(ValueError):
        _usable(max_pain=None, max_pain_expiry=None, dominant_wall_strike=None)


def test_a_max_pain_strike_without_its_expiry_is_refused() -> None:
    # The producer emits them together; a half pair would let a consumer treat an all-expiry
    # aggregate as expiry-local.
    with pytest.raises(ValueError):
        _usable(max_pain_expiry=None)


# ── Pin precedence: expiry-local first, wall as the labelled fallback ────────


def test_max_pain_wins_over_the_wall_and_labels_its_horizon() -> None:
    fact = _usable()
    assert fact.pin_coordinate == pytest.approx(64_000.0)
    assert fact.pin_source == PIN_SOURCE_MAX_PAIN


def test_the_wall_is_the_labelled_fallback_when_max_pain_is_absent() -> None:
    fact = _usable(max_pain=None, max_pain_expiry=None)
    assert fact.pin_coordinate == pytest.approx(70_000.0)
    assert fact.pin_source == PIN_SOURCE_DOMINANT_WALL


# ── Value hygiene ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("field_name", "value"),
    (
        ("max_pain", 0.0),
        ("max_pain", float("nan")),
        ("dominant_wall_strike", -1.0),
        ("gamma_flip_level", float("inf")),
    ),
)
def test_non_positive_or_non_finite_price_coordinates_are_refused(field_name, value) -> None:
    with pytest.raises(ValueError):
        _usable(**{field_name: value})


@pytest.mark.parametrize(
    ("field_name", "value"),
    (("gamma_notional_total", -1.0), ("dominant_wall_notional", float("nan"))),
)
def test_negative_or_non_finite_magnitudes_are_refused(field_name, value) -> None:
    with pytest.raises(ValueError):
        _usable(**{field_name: value})


def test_naive_datetimes_are_refused() -> None:
    with pytest.raises(ValueError):
        _usable(observed_at=NOW.replace(tzinfo=None))
    with pytest.raises(ValueError):
        _usable(max_pain_expiry=(NOW + timedelta(hours=1)).replace(tzinfo=None))


def test_negative_age_is_refused() -> None:
    with pytest.raises(ValueError):
        _usable(snapshot_age_seconds=-1.0)


def test_zero_magnitudes_are_a_reading_not_an_error() -> None:
    """A measured zero wall is data; only a NEGATIVE magnitude is impossible."""
    fact = _usable(dominant_wall_notional=0.0, gamma_notional_total=0.0)
    assert fact.dominant_wall_notional == 0.0
    assert fact.gamma_notional_total == 0.0
