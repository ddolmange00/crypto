"""Live decision frame (2026-09-05) — the pure overlay's point-in-time contract.

What is locked here and why it matters:

* the derived frame's ``mark`` is the labelled quote mid, its ``captured_at`` / ``coherent_watermark``
  ADVANCE to the quote's own clocks, and its ``frame_id`` carries the ``~live:<event ms>`` suffix —
  the three properties that make substituting a fresher price PIT-honest instead of a lookahead;
* every closed-bar organ and every non-mark field is carried BYTE-IDENTICAL (a quote cannot close a
  bar), and the frame still satisfies every ``SymbolSnapshot`` invariant (HEALTHY no-lookahead bound,
  candles at or before the admission bound);
* ``None`` — keep the snapshot — for every input that must NOT produce a derived frame: no reading,
  a wrong label, a reading no fresher than the snapshot mark, an unusable snapshot mark, inconsistent
  quote clocks. These are the fail-soft edges that keep a REST-only / replay assembly byte-identical.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.market_data.health import DataHealth, DataHealthState
from auto_trade.market_data.live_frame import (
    LIVE_FRAME_MARKER,
    QUOTE_MID_BASIS,
    SNAPSHOT_MARK_BASIS,
    base_frame_id,
    is_live_frame,
    live_frame_id,
    mark_basis_for_frame,
    overlay_live_quote,
)
from auto_trade.market_data.models import (
    CandleBar,
    MarketConditionSet,
    MarketRegime,
    SymbolSnapshot,
    Timeframe,
)
from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed
from auto_trade.market_data.source_fields import (
    STREAM_QUOTE_MID_SOURCE_NAME,
    STREAM_SOURCE_NAME,
)
from auto_trade.market_data.sources.binance_streams import LiveQuoteMid

NOW = datetime(2026, 9, 5, 12, 0, tzinfo=timezone.utc)
MARK_AT = NOW + timedelta(seconds=2)  # the scan mark's venue event
CAPTURED_AT = NOW + timedelta(seconds=3)  # the scan capture clock (after every GET)


def _observed(value, *, at, quality=FieldQuality.VALID, source="binance_usdm_public_rest"):
    return Observed(
        value,
        FieldMeta(
            source=source,
            event_time=at,
            received_time=at,
            received_monotonic=10.0,
            sequence=None,
            quality=quality,
        ),
    )


def _snapshot(*, mark=100.0, mark_quality=FieldQuality.VALID, health=DataHealthState.HEALTHY):
    candle = CandleBar(
        open_time=NOW - timedelta(hours=1),
        close_time=NOW,
        open=99.0,
        high=101.0,
        low=98.5,
        close=100.0,
        volume=100.0,
    )
    return SymbolSnapshot(
        frame_id="scan-frame-1",
        symbol="BTCUSDT",
        captured_at=CAPTURED_AT,
        coherent_watermark=MARK_AT,  # = min(captured_at, mark event) — the builder's own SSOT
        fields={
            "mark": _observed(mark, at=MARK_AT, quality=mark_quality),
            "funding_rate": _observed(0.0001, at=NOW),
        },
        candles={Timeframe.H1: (candle,)},
        klines_received_times={Timeframe.H1: NOW + timedelta(seconds=1)},
        data_health=DataHealth(health),
        market_conditions=MarketConditionSet(
            MarketRegime.TREND, frozenset(), ("trend",), NOW, 1
        ),
    )


def _reading(mid=100.5, *, event_at=None, received_at=None, basis=QUOTE_MID_BASIS, monotonic=None):
    event_at = event_at or (CAPTURED_AT + timedelta(seconds=4))
    received_at = received_at or event_at
    return LiveQuoteMid(
        symbol="BTCUSDT",
        mid=mid,
        basis=basis,
        event_time=event_at,
        received_time=received_at,
        age_seconds=0.2,
        received_monotonic=monotonic,
    )


# ── identity helpers ────────────────────────────────────────────────────────────────────────────


def test_frame_id_helpers_round_trip_and_never_chain_suffixes() -> None:
    event = CAPTURED_AT + timedelta(seconds=4)
    derived = live_frame_id("scan-frame-1", event)
    assert derived == f"scan-frame-1{LIVE_FRAME_MARKER}{int(round(event.timestamp() * 1000))}"
    assert is_live_frame(derived) and not is_live_frame("scan-frame-1")
    assert base_frame_id(derived) == "scan-frame-1" == base_frame_id("scan-frame-1")
    # Re-deriving from an already-live id replaces the suffix instead of stacking a second one.
    later = live_frame_id(derived, event + timedelta(seconds=5))
    assert later.count(LIVE_FRAME_MARKER) == 1 and base_frame_id(later) == "scan-frame-1"
    assert mark_basis_for_frame(derived) == QUOTE_MID_BASIS
    assert mark_basis_for_frame("scan-frame-1") == SNAPSHOT_MARK_BASIS


def test_base_frame_id_strips_only_the_live_segment_on_a_composite_manage_id() -> None:
    """The manage lane wraps the scan id as ``manage:<scan>~live:<ms>:<position_id>``. Stripping
    must remove exactly the ``~live:<ms>`` segment — a split on the marker swallowed the position
    suffix on live frames only, so a live and a non-live tick of ONE window disagreed about their
    identity and the ADD-permission latch re-opened inside the window (safety REFUTE S1-1)."""
    live = f"manage:frame-A{LIVE_FRAME_MARKER}1757073600000:scn-1:leg-1:BTCUSDT:long"
    plain = "manage:frame-A:scn-1:leg-1:BTCUSDT:long"
    assert base_frame_id(live) == plain == base_frame_id(plain)
    assert is_live_frame(live) and not is_live_frame(plain)
    # the marker alone (no digits) is not a live segment — nothing to strip, nothing to claim
    assert base_frame_id(f"x{LIVE_FRAME_MARKER}") == f"x{LIVE_FRAME_MARKER}"
    assert not is_live_frame(f"x{LIVE_FRAME_MARKER}")


def test_a_snapshot_whose_mark_already_came_off_the_stream_is_not_re_anchored() -> None:
    """A streamed premiumIndex mark is a genuine sub-second MARK; a quote mid never replaces it
    (latent coupling on a host where the mark stream delivers — safety REFUTE S2-6)."""
    snapshot = _snapshot()
    streamed = replace(
        snapshot,
        fields={
            **snapshot.fields,
            "mark": _observed(100.0, at=MARK_AT, source=STREAM_SOURCE_NAME),
        },
    )
    assert overlay_live_quote(streamed, _reading(100.5)) is None
    # the REST-cadence mark is exactly what the overlay is for
    assert overlay_live_quote(snapshot, _reading(100.5)) is not None


def test_live_frame_id_requires_an_aware_event_time() -> None:
    with pytest.raises(ValueError):
        live_frame_id("scan-frame-1", datetime(2026, 9, 5, 12, 0))


# ── the overlay: what changes, what must not ────────────────────────────────────────────────────


def test_overlay_re_anchors_mark_and_clocks_and_carries_everything_else() -> None:
    snapshot = _snapshot()
    event = CAPTURED_AT + timedelta(seconds=4)
    received = event + timedelta(milliseconds=50)
    reading = _reading(100.5, event_at=event, received_at=received, monotonic=42.0)

    live = overlay_live_quote(snapshot, reading)

    assert live is not None
    # the price and its provenance
    mark = live.fields["mark"]
    assert mark.value == 100.5
    # provenance says WHAT the field is: a quote mid standing in for the mark — never confusable with
    # a genuine streamed mark (``STREAM_SOURCE_NAME``), which the overlay refuses to overwrite
    assert mark.meta.source == STREAM_QUOTE_MID_SOURCE_NAME != STREAM_SOURCE_NAME
    assert mark.meta.event_time == event and mark.meta.received_time == received
    assert mark.meta.received_monotonic == 42.0  # the reading's own coordinate is preferred
    assert mark.meta.quality is FieldQuality.VALID
    assert mark.meta.available_at == received
    assert mark.meta.reception_status.value == "delivered"
    assert mark.meta.coverage == "top_of_book_mid"
    assert mark.meta.calculation_version == "quote_mid_v1"
    # the frame clock moved WITH the price (PIT-honest), never backwards
    assert live.coherent_watermark == event > snapshot.coherent_watermark
    assert live.captured_at == received >= snapshot.captured_at
    assert live.frame_id == live_frame_id(snapshot.frame_id, event)
    assert is_live_frame(live.frame_id)
    # everything else is carried untouched — a quote cannot close a bar
    assert live.candles == snapshot.candles
    assert live.fields["funding_rate"] == snapshot.fields["funding_rate"]
    assert live.klines_received_times == snapshot.klines_received_times
    assert live.data_health == snapshot.data_health
    assert live.market_conditions == snapshot.market_conditions
    assert live.trend_facts == snapshot.trend_facts
    assert live.orderbook_imbalance == snapshot.orderbook_imbalance
    # the candle admission bound is min(watermark, receive clock) — unchanged here (receive < both)
    assert live.candle_observed_at(Timeframe.H1) == snapshot.candle_observed_at(Timeframe.H1)


def test_overlay_of_a_live_frame_with_a_newer_quote_replaces_not_chains() -> None:
    snapshot = _snapshot()
    first = overlay_live_quote(snapshot, _reading(100.5))
    assert first is not None
    newer = _reading(100.7, event_at=CAPTURED_AT + timedelta(seconds=9))
    second = overlay_live_quote(first, newer)
    assert second is not None
    assert second.frame_id.count(LIVE_FRAME_MARKER) == 1
    assert base_frame_id(second.frame_id) == snapshot.frame_id
    assert second.fields["mark"].value == 100.7
    assert second.coherent_watermark > first.coherent_watermark


def test_received_monotonic_is_derived_from_age_when_the_reading_carries_none() -> None:
    snapshot = _snapshot()
    reading = _reading(100.5, monotonic=None)  # age_seconds 0.2
    live = overlay_live_quote(snapshot, reading, monotonic_now=100.0)
    assert live is not None
    assert live.fields["mark"].meta.received_monotonic == pytest.approx(99.8)
    # No monotonic coordinate anywhere: the snapshot mark's is carried forward (conservative).
    carried = overlay_live_quote(snapshot, reading)
    assert carried is not None
    assert carried.fields["mark"].meta.received_monotonic == 10.0


# ── ``None`` = keep the snapshot (the byte-identical edges) ─────────────────────────────────────


def test_no_reading_keeps_the_snapshot() -> None:
    assert overlay_live_quote(_snapshot(), None) is None


def test_a_reading_not_labelled_quote_mid_keeps_the_snapshot() -> None:
    class _Unlabelled:
        mid = 100.5
        basis = SNAPSHOT_MARK_BASIS
        event_time = CAPTURED_AT + timedelta(seconds=4)
        received_time = event_time
        age_seconds = 0.1

    assert overlay_live_quote(_snapshot(), _Unlabelled()) is None


def test_a_reading_no_fresher_than_the_snapshot_mark_keeps_the_snapshot() -> None:
    snapshot = _snapshot()
    # same instant as the scan mark's event -> not STRICTLY fresher
    assert overlay_live_quote(snapshot, _reading(event_at=MARK_AT)) is None
    # older than the scan mark's event -> a stale stream is not fresher
    assert overlay_live_quote(snapshot, _reading(event_at=MARK_AT - timedelta(seconds=1))) is None


def test_an_unusable_snapshot_mark_is_never_re_anchored() -> None:
    """A price is never fabricated onto a frame the builder graded unusable."""
    assert overlay_live_quote(_snapshot(mark_quality=FieldQuality.STALE), _reading()) is None
    assert overlay_live_quote(_snapshot(mark_quality=FieldQuality.INVALID), _reading()) is None
    no_mark = _snapshot()
    no_mark = replace(no_mark, fields={"funding_rate": no_mark.fields["funding_rate"]},
                      data_health=DataHealth(DataHealthState.UNUSABLE, missing_fields=("mark",)))
    assert overlay_live_quote(no_mark, _reading()) is None


def test_inconsistent_quote_clocks_are_rejected_at_the_type_and_the_overlay() -> None:
    event = CAPTURED_AT + timedelta(seconds=4)
    # the type refuses a receipt that precedes the venue stamp (a clock fault, not a reading)
    with pytest.raises(ValueError):
        LiveQuoteMid(
            symbol="BTCUSDT", mid=100.5, basis=QUOTE_MID_BASIS,
            event_time=event, received_time=event - timedelta(seconds=1), age_seconds=0.1,
        )

    class _Skewed:  # a duck-typed reading that slipped past the type
        mid = 100.5
        basis = QUOTE_MID_BASIS
        event_time = event
        received_time = event - timedelta(seconds=1)
        age_seconds = 0.1

    assert overlay_live_quote(_snapshot(), _Skewed()) is None


def test_overlay_requires_a_symbol_snapshot() -> None:
    with pytest.raises(TypeError):
        overlay_live_quote(object(), _reading())  # type: ignore[arg-type]


# ── the derived frame is a legal SymbolSnapshot under every existing invariant ──────────────────


def test_derived_frame_keeps_the_healthy_no_lookahead_invariant() -> None:
    """HEALTHY requires every field event <= captured_at + skew — the quote's own clocks satisfy it,
    and the snapshot invariant re-runs on construction (a violation would have raised)."""
    live = overlay_live_quote(_snapshot(), _reading())
    assert live is not None
    assert live.data_health.state is DataHealthState.HEALTHY
    for observed in live.fields.values():
        assert observed.meta.event_time <= live.captured_at
    for series in live.candles.values():
        assert all(candle.close_time <= live.coherent_watermark for candle in series)
