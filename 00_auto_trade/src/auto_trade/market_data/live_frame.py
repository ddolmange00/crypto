"""Live decision frame — a coherent snapshot re-anchored on the stream plane's fresh quote (PIT-honest).

WHY (대표님 2026-09-05: "실시간으로 진입하고, 진입중에 필요데이터 계속 호출하면서 포지션관리에
참고하도록"). The scan lane publishes one coherent :class:`~auto_trade.market_data.models.SymbolSnapshot`
per symbol every ~45s, and every decision lane that runs faster than that (watch 5s, manage 5s)
re-judged the SAME frozen ``mark`` up to nine times. The stream plane already holds a <=1s
top-of-book quote for every core symbol (``StreamBackedPublicSource.live_quote_mid``), but only the
entry lane's band re-check and the protective re-arm's loss-side guard read it. Measured cost
(``v3_runtime.log`` 2026-09-05, 13:23~19:30 KST): both entry intents the watch lane emitted that
afternoon were retired ``band_drift_expired`` — the trigger fired on a 45s-old mark and the live mid
had already left the band by the time the entry tick looked. Zero intents reached 06.

WHAT THIS IS. One pure function, :func:`overlay_live_quote`: given the coherent snapshot and a
LABELLED live quote it returns a DERIVED snapshot whose ``mark`` field is the quote mid, whose
``captured_at`` / ``coherent_watermark`` are advanced to the quote's own clocks, and whose
``frame_id`` carries a ``~live:<event ms>`` suffix. Everything else is carried unchanged — closed
candles, derived organs, funding facts, the OBI census, health. A quote cannot close a bar, so no
closed-bar consumer can see anything new, and the candle admission bound
(``min(watermark, klines_received)``) can only move FORWARD, never admit a bar that was not
already admitted (``SymbolSnapshot.__post_init__`` re-validates exactly that on construction).

WHY THE WATERMARK MOVES (the point-in-time contract this module exists to satisfy). The manage
decision journal stamps ``available_at`` at the frame's ``observed_at`` (= ``coherent_watermark``).
Substituting a post-watermark price into a frame whose watermark stayed put would backdate
knowledge into a digested record — the lookahead ``app/manage_execution._live_price`` refused to
commit, naming "the manage tick publishing its own PIT frame" as the release path. This IS that
frame: the observation instant is the quote's venue event time, ``captured_at`` is its receipt, so
the record's availability is honest, and a crash-retry of the same tick (same quote event)
reproduces the same ``frame_id`` and therefore the same ``decision_id``.

BASIS HONESTY. A quote mid is not a premiumIndex mark (``QUOTE_MID_BASIS`` vs
``SNAPSHOT_MARK_BASIS`` — the stream plane's own labels, re-exported here so consumers import one
name). The derived field's ``meta.source`` is ``STREAM_QUOTE_MID_SOURCE_NAME`` (a quote mid standing
in for the mark — distinct from a genuine streamed mark's ``STREAM_SOURCE_NAME``),
:func:`is_live_frame` tells any consumer which basis a frame's ``mark`` is on, and the manage frame
records it beside the price (``ManageFrame.mark_basis`` → the decision journal). The two bases differ by the basis
spread (single-digit bps on the core symbols). The protective stop the exit lane resolves fires on
a CLOSED-BAR trade path (candle high/low), which the quote is closer to than the mark — so the MFE
ledger now samples the same price family the loss side is realized on.

FAIL-SOFT / BYTE-IDENTICAL. ``None`` from :func:`overlay_live_quote` means "keep the snapshot":
no reading, a reading no fresher than the snapshot's own mark, a snapshot whose mark is not VALID
(never fabricate a price onto an unusable frame), a reading with the wrong label, or a reading
whose clocks are inconsistent. A source without the seam (REST-only, replay, unit tests) therefore
behaves exactly as before this module existed — the lookahead guard the callers already apply
(``coherent_watermark <= now``) is applied to the derived frame too, by the callers.

LAYERING: observe-only imports (``tests/auto_trade/market_data/test_architecture.py``).
"""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import datetime
from typing import Optional

from auto_trade.market_data.builder import coherent_watermark
from auto_trade.market_data.capture import builder_requirements
from auto_trade.market_data.models import SymbolSnapshot
from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed, ReceptionStatus
from auto_trade.market_data.source_fields import (
    LIVE_FRAME_MARKER,
    MARK_FIELD,
    QUOTE_MID_BASIS,
    SNAPSHOT_MARK_BASIS,
    STREAM_QUOTE_MID_SOURCE_NAME,
    STREAM_SOURCE_NAME,
    base_frame_id,
    is_live_frame,
)

# ``LIVE_FRAME_MARKER`` / ``base_frame_id`` / ``is_live_frame`` live in the leaf
# ``observe/source_fields`` (so ``infra``/``manage`` can reason about scan windows without importing
# this network-adjacent module) and are re-exported here as the live-frame API.


def live_frame_id(frame_id: str, event_time: datetime) -> str:
    """``<base frame>~live:<quote event ms>`` — deterministic per (scan frame, quote event).

    Derived from the BASE id so re-overlaying an already-live frame with a newer quote replaces
    the suffix instead of chaining suffixes. Millisecond resolution is the venue's own stamp
    resolution (``bookTicker`` ``E``), so two distinct quote events never collide.
    """
    if event_time.tzinfo is None or event_time.utcoffset() is None:
        raise ValueError("event_time must be timezone-aware")
    return f"{base_frame_id(frame_id)}{LIVE_FRAME_MARKER}{int(round(event_time.timestamp() * 1000))}"


def mark_basis_for_frame(frame_id: str) -> str:
    """Which price definition a frame's ``mark`` field carries — the label consumers record."""
    return QUOTE_MID_BASIS if is_live_frame(frame_id) else SNAPSHOT_MARK_BASIS


def _aware(value: object) -> Optional[datetime]:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        return None
    return value


def overlay_live_quote(
    snapshot: SymbolSnapshot,
    reading: Optional[object],
    *,
    monotonic_now: Optional[float] = None,
) -> Optional[SymbolSnapshot]:
    """The snapshot re-anchored on ``reading`` when the reading is FRESHER, else ``None`` (keep it).

    ``reading`` is duck-typed against ``binance_streams.LiveQuoteMid`` (``mid`` / ``basis`` / ``event_time`` /
    ``received_time`` / ``age_seconds`` / ``received_monotonic``) so a replay or test source can
    hand in its own labelled reading; the label is VALIDATED, not assumed (an unlabelled number
    must never become a mark). ``monotonic_now`` is the caller's monotonic coordinate (the watch
    tick's pair reading); it is only used to derive the field's ``received_monotonic`` when the
    reading does not carry one, so the watch lane's cache-age re-grade stays on ONE timeline.

    Returns ``None`` — and the caller keeps the coherent snapshot byte-identically — when:

    * there is no reading, or it is not labelled ``QUOTE_MID_BASIS``, or its mid is not finite/positive;
    * the snapshot's own ``mark`` is absent or not ``VALID`` (a price is never fabricated onto a frame
      the builder graded unusable), or it is itself a STREAMED mark (a genuine sub-second mark is a
      better current price than a mid — the overlay exists for the REST-cadence mark only);
    * the reading is not STRICTLY newer than the snapshot's mark event (a stale stream is not fresher);
    * the reading's receipt precedes its venue stamp (a clock fault, not a market reading), or the
      derived watermark would move backwards (defensive — impossible by the two checks above, kept
      so a future producer change cannot rewind a frame clock silently).
    """
    if not isinstance(snapshot, SymbolSnapshot):
        raise TypeError("snapshot must be a SymbolSnapshot")
    if reading is None:
        return None
    mid = getattr(reading, "mid", None)
    if (
        getattr(reading, "basis", None) != QUOTE_MID_BASIS
        or isinstance(mid, bool)
        or not isinstance(mid, (int, float))
        or not math.isfinite(mid)
        or mid <= 0.0
    ):
        return None
    event_time = _aware(getattr(reading, "event_time", None))
    received_time = _aware(getattr(reading, "received_time", None))
    if event_time is None or received_time is None or received_time < event_time:
        return None
    existing = snapshot.fields.get(MARK_FIELD)
    if existing is None or existing.meta.quality is not FieldQuality.VALID:
        return None
    if existing.meta.source == STREAM_SOURCE_NAME:
        # The snapshot's mark ALREADY came off the stream plane (``markPrice@1s`` delivered and
        # ``premium_index_fields`` overlaid it) — a sub-second GENUINE mark. A quote mid is the
        # fallback current-price definition for a host where the mark stream is silent, never a
        # replacement for a fresh mark: on a host that delivers both, bookTicker turns over far
        # more often, and preferring it would swap a real mark for a mid on nearly every tick
        # (2026-09-05 safety REFUTE S2-6, latent coupling).
        return None
    prior_event = existing.meta.event_time
    if prior_event is None or event_time <= prior_event:
        return None

    received_monotonic = getattr(reading, "received_monotonic", None)
    if (
        isinstance(received_monotonic, bool)
        or not isinstance(received_monotonic, (int, float))
        or not math.isfinite(received_monotonic)
        or received_monotonic < 0.0
    ):
        age = getattr(reading, "age_seconds", None)
        if (
            monotonic_now is not None
            and not isinstance(age, bool)
            and isinstance(age, (int, float))
            and math.isfinite(age)
            and age >= 0.0
        ):
            received_monotonic = max(0.0, float(monotonic_now) - float(age))
        else:
            # No monotonic coordinate at all: carry the snapshot mark's forward. A cache-age
            # re-grade then sees the quote as no OLDER than the mark it replaces — conservative
            # (it can only look staler than it is, never fresher).
            received_monotonic = existing.meta.received_monotonic
    meta = FieldMeta(
        # NOT ``STREAM_SOURCE_NAME``: that label is a genuine streamed mark, which the guard above
        # refuses to overwrite — the overlay's own output must be recognizable as a quote mid so a
        # newer quote can re-anchor a live frame (replace, never chain) and so provenance reads true.
        source=STREAM_QUOTE_MID_SOURCE_NAME,
        event_time=event_time,
        received_time=received_time,
        received_monotonic=float(received_monotonic),
        sequence=None,
        quality=FieldQuality.VALID,
        available_at=received_time,
        reception_status=ReceptionStatus.DELIVERED,
        coverage="top_of_book_mid",
        calculation_version="quote_mid_v1",
    )
    fields = dict(snapshot.fields)
    fields[MARK_FIELD] = Observed(float(mid), meta)
    captured_at = max(snapshot.captured_at, received_time)
    # The SAME watermark SSOT the builder uses (min of the capture clock and the coherent-required
    # field events — the mark is the only such field), so the derived frame's clock is derived,
    # not asserted.
    watermark = coherent_watermark(fields, builder_requirements(), captured_at)
    if watermark < snapshot.coherent_watermark:
        return None
    return replace(
        snapshot,
        frame_id=live_frame_id(snapshot.frame_id, event_time),
        captured_at=captured_at,
        coherent_watermark=watermark,
        fields=fields,
    )


__all__ = [
    "LIVE_FRAME_MARKER",
    "QUOTE_MID_BASIS",
    "SNAPSHOT_MARK_BASIS",
    "STREAM_QUOTE_MID_SOURCE_NAME",
    "STREAM_SOURCE_NAME",
    "base_frame_id",
    "is_live_frame",
    "live_frame_id",
    "mark_basis_for_frame",
    "overlay_live_quote",
]
