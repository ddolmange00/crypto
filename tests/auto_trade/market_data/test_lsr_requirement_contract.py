"""Living documentation: why LSR-type fields must NOT be builder FieldRequirements.

The crowd/top/taker positioning ratios and the derived divergence pair are
point-in-time 5-minute-bucket snapshots — their ``event_time`` lags the capture
clock by up to one bucket (~5m). The builder derives the coherent watermark from
the *required* fields' event_times (builder.py:91-98) and truncates every candle
newer than that watermark (builder.py:99-102). So registering any LSR-type field
as a required :class:`FieldRequirement` would:

  1. drag the watermark back to the stale bucket time,
  2. truncate every fresher candle out of the snapshot, and
  3. under a realistic transport-age contract, grade the field STALE -> UNUSABLE
     (health.py:93-116), blocking *every* weapon on one laggy ratio.

Even an *optional* (``required=False``) registration still propagates a stale
bucket into DataHealthState.PARTIAL (latent gotcha). Freshness for these fields is
therefore owned by the consuming weapon's StrategyFieldRequirement
(strategy/requirements.py:48-66), never a builder requirement. These tests lock
that contract so a future edit that registers them fails loudly here.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.market_data.builder import build_symbol_snapshot
from auto_trade.market_data.health import DataHealthState, FieldRequirement
from auto_trade.market_data.models import CandleBar, MarketConditionSet, MarketRegime, Timeframe
from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed
from auto_trade.market_data.sources.binance_rest import (
    CROWD_TOP_DIVERGENCE_FIELD,
    CROWD_TOP_DIVERGENCE_Z_FIELD,
    TOP_LONG_SHORT_RATIO_FIELD,
    WEAPON_OWNED_FRESHNESS_FIELDS,
)


NOW = datetime(2026, 7, 18, 12, 0, 0, tzinfo=timezone.utc)
BUCKET_LAG = timedelta(minutes=5)  # one 5m positioning bucket behind capture
BUCKET_TIME = NOW - BUCKET_LAG
# A genuinely high-cadence required field (mark price) legitimately bounds the
# watermark just behind capture — this is the contract-compliant ceiling the LSR
# drag is measured against.
MARK_TIME = NOW - timedelta(seconds=1)
MONO = 100.0


def _observed(value, event_at, *, quality=FieldQuality.VALID):
    return Observed(
        value,
        FieldMeta(
            source="binance_usdm_public_rest",
            event_time=event_at,
            received_time=NOW,
            received_monotonic=MONO,
            sequence=None,
            quality=quality,
        ),
    )


def _candle(open_time, close_time, *, price=100.0):
    return CandleBar(
        open_time=open_time,
        close_time=close_time,
        open=price,
        high=price + 1.0,
        low=price - 1.0,
        close=price,
        volume=5.0,
    )


def _conditions():
    return MarketConditionSet(MarketRegime.RANGE, frozenset(), ("test",), NOW, 1)


# A candle that closes well before the stale bucket (always retained) and one that
# closes after the bucket but at/under the mark ceiling: it survives when the
# watermark sits at the mark event, but is truncated when an LSR requirement drags
# the watermark back to the 5m bucket.
_RETAINED = _candle(BUCKET_TIME - timedelta(minutes=1), BUCKET_TIME - timedelta(seconds=30))
_FRESH = _candle(NOW - timedelta(minutes=2), NOW - timedelta(seconds=30))


def _build(requirements, *, candles=None):
    return build_symbol_snapshot(
        symbol="BTCUSDT",
        fields={
            "mark_price": _observed(64000.0, MARK_TIME),
            "long_short_ratio": _observed(1.6, BUCKET_TIME),
            "taker_buy_sell_ratio": _observed(0.58, BUCKET_TIME),
            TOP_LONG_SHORT_RATIO_FIELD: _observed(1.48, BUCKET_TIME),
            CROWD_TOP_DIVERGENCE_FIELD: _observed(0.05, BUCKET_TIME),
            CROWD_TOP_DIVERGENCE_Z_FIELD: _observed(2.1, BUCKET_TIME),
        },
        candles={Timeframe.M1: tuple(candles if candles is not None else (_RETAINED, _FRESH))},
        requirements=requirements,
        market_conditions=_conditions(),
        captured_at=NOW,
        monotonic_now=MONO + 1.0,
    )


def test_contract_constant_names_exactly_the_five_lsr_type_fields() -> None:
    assert set(WEAPON_OWNED_FRESHNESS_FIELDS) == {
        "long_short_ratio",
        "taker_buy_sell_ratio",
        TOP_LONG_SHORT_RATIO_FIELD,
        CROWD_TOP_DIVERGENCE_FIELD,
        CROWD_TOP_DIVERGENCE_Z_FIELD,
    }


@pytest.mark.parametrize("field_name", WEAPON_OWNED_FRESHNESS_FIELDS)
def test_required_registration_drags_watermark_and_truncates_fresh_candles(field_name) -> None:
    # Generous age keeps it HEALTHY, isolating the *watermark drag* harm: even when
    # not blocked, the stale bucket event_time back-dates the watermark and evicts
    # every fresher candle from the snapshot.
    snapshot = _build(
        requirements=(
            FieldRequirement("mark_price", 900, 900),
            FieldRequirement(field_name, 900, 900),
        )
    )

    assert snapshot.coherent_watermark == BUCKET_TIME
    stored = snapshot.candles[Timeframe.M1]
    assert _RETAINED in stored
    assert _FRESH not in stored  # fresh candle truncated by the dragged watermark


@pytest.mark.parametrize("field_name", WEAPON_OWNED_FRESHNESS_FIELDS)
def test_required_registration_blocks_usable_under_realistic_freshness(field_name) -> None:
    # A realistic transport-age (60s) shorter than the 5m bucket lag grades the
    # field STALE -> the whole snapshot UNUSABLE (every weapon blocked).
    snapshot = _build(
        requirements=(
            FieldRequirement("mark_price", 900, 900),
            FieldRequirement(field_name, 60, 900),
        )
    )

    assert snapshot.data_health.state is DataHealthState.UNUSABLE
    assert field_name in snapshot.data_health.stale_fields


@pytest.mark.parametrize("field_name", WEAPON_OWNED_FRESHNESS_FIELDS)
def test_optional_stale_registration_propagates_partial_not_unusable(field_name) -> None:
    # Latent gotcha lock: even required=False still drags DataHealth to PARTIAL when
    # the bucket is stale — but never UNUSABLE and never a watermark drag (optional
    # fields do not bound the watermark, builder.py:92-98).
    snapshot = _build(
        requirements=(
            FieldRequirement("mark_price", 900, 900),
            FieldRequirement(field_name, 60, 900, required=False),
        )
    )

    assert snapshot.data_health.state is DataHealthState.PARTIAL
    assert field_name in snapshot.data_health.stale_fields
    # Optional field does not bound the watermark: it stays at the mark ceiling.
    assert snapshot.coherent_watermark == MARK_TIME
    assert snapshot.candles[Timeframe.M1] == (_RETAINED, _FRESH)  # nothing truncated


def test_correct_regime_no_lsr_requirement_keeps_watermark_and_candles() -> None:
    # The contract-compliant path: only genuinely universal high-cadence fields are
    # builder requirements; the LSR-type fields ride along unassessed (weapon-owned
    # freshness), so the watermark stays at capture and fresh candles survive.
    snapshot = _build(requirements=(FieldRequirement("mark_price", 900, 900),))

    assert snapshot.data_health.state is DataHealthState.HEALTHY
    assert snapshot.coherent_watermark == MARK_TIME  # bounded by the fresh mark, not dragged
    assert snapshot.candles[Timeframe.M1] == (_RETAINED, _FRESH)
    for field_name in WEAPON_OWNED_FRESHNESS_FIELDS:
        assert field_name in snapshot.data_health.unassessed_fields
