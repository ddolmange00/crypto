"""WS 2차 (2026-09-05): the manage tick's live-price seam and where it is allowed to decide.

The runtime now holds TWO current-price definitions — the coherent snapshot's premiumIndex
``snapshot_mark`` (published on a ~45s scan cadence) and the stream plane's ``quote_mid`` (<=1s,
the same book ``execute/shadow`` walks). These tests lock the three properties that keep that from
becoming a silent substitution:

* the seam is DUCK-TYPED and fail-soft — a source without it, a source that raises, or a reading
  that does not carry the ``quote_mid`` label leaves every consumer on the snapshot mark;
* the ONE consumer wired to it is the protective re-arm's defense-in-depth loss-side guard — a pure
  "would this stop fire on arrival" liveness predicate — and there it corrects BOTH directions;
* with no live reading the guard is byte-identical to the pre-slice lane.

NOT locked here because it is deliberately NOT done: the live mid is never substituted into
``ManageFrame.mark_price``. That frame's watermark anchors the 09 decision record's point-in-time
``available_at``, so a post-watermark price would backdate knowledge into a digested record and make
crash-retry availability wall-clock-varying (see the ``pending_since`` note in ``_record_decision``).
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from auto_trade.app.bootstrap import _ENTRY_LEASE_OWNER_ID
from auto_trade.observe.sources.binance_streams import (
    QUOTE_MID_BASIS,
    SNAPSHOT_MARK_BASIS,
    LiveQuoteMid,
)

from tests.auto_trade.app.test_exit_execution import _open_bracketed_position
from tests.auto_trade.app.test_manage_execution import _WATERMARK, _manage_pipeline

#: The LONG fixture's protective coordinates (same numbers the existing ``_arm_stop`` test uses).
_STOP = 62_000.0
_ADMITTING_MARK = 63_000.0  # loss-side of the stop -> the guard admits
_REFUSING_MARK = 61_500.0  # the stop sits ABOVE it -> the guard refuses


def _reading(symbol: str, mid: float) -> LiveQuoteMid:
    return LiveQuoteMid(
        symbol=symbol,
        mid=mid,
        basis=QUOTE_MID_BASIS,
        event_time=_WATERMARK,
        received_time=_WATERMARK,
        age_seconds=0.2,
    )


def _lease(assembled):
    return assembled.ownership_store.acquire(
        "effect-outbox", _ENTRY_LEASE_OWNER_ID, _WATERMARK, timedelta(seconds=60)
    )


def _install(monkeypatch, assembled, reader) -> None:
    monkeypatch.setattr(assembled.source, "live_quote_mid", reader, raising=False)


# ── the seam itself: duck-typed, labelled, fail-soft ─────────────────────────────────────────────


def test_live_price_is_absent_when_the_source_has_no_seam(tmp_path, monkeypatch) -> None:
    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _manage_pipeline(assembled)
    monkeypatch.setattr(pipeline, "_book_source", object())  # a source without the method

    assert pipeline._live_price(intent.symbol) is None


def test_live_price_is_absent_when_the_stream_plane_is_empty(tmp_path) -> None:
    """The production source HAS the seam; an unfed cache still means 'nothing fresher'."""
    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)

    assert _manage_pipeline(assembled)._live_price(intent.symbol) is None


def test_live_price_rejects_a_reading_that_is_not_labelled_quote_mid(
    tmp_path, monkeypatch
) -> None:
    """An unlabelled number would let the guard below record 'quote_mid' over something else."""

    class _Unlabelled:
        mid = 64_000.0
        basis = SNAPSHOT_MARK_BASIS
        age_seconds = 0.1

    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    _install(monkeypatch, assembled, lambda symbol: _Unlabelled())

    assert _manage_pipeline(assembled)._live_price(intent.symbol) is None


def test_live_price_is_fail_soft_when_the_seam_raises(tmp_path, monkeypatch) -> None:
    def _boom(symbol):
        raise RuntimeError("stream plane fault")

    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    _install(monkeypatch, assembled, _boom)

    # an observation-plane fault never aborts protection of an open position
    assert _manage_pipeline(assembled)._live_price(intent.symbol) is None


def test_live_price_returns_the_labelled_reading(tmp_path, monkeypatch) -> None:
    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    _install(monkeypatch, assembled, lambda symbol: _reading(symbol, 64_000.0))

    reading = _manage_pipeline(assembled)._live_price(intent.symbol)

    assert reading is not None
    assert reading.mid == 64_000.0
    assert reading.basis == QUOTE_MID_BASIS


# ── the ONE wired consumer: the tighten loss-side defense-in-depth guard ─────────────────────────


def test_loss_side_guard_is_byte_identical_without_a_live_reading(tmp_path) -> None:
    """No stream reading -> the predicate is answered by the frame mark, exactly as before."""
    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _manage_pipeline(assembled)
    position = assembled.effect_store.read_open_protective_positions()[0]

    armed = pipeline._arm_stop(
        "live-price-baseline",
        position,
        _STOP,
        position.open_quantity,
        _ADMITTING_MARK,
        _lease(assembled),
        _WATERMARK,
    )

    assert armed  # the frame mark alone admits it, and nothing else changed


def test_a_stop_the_live_price_has_already_crossed_is_blocked(tmp_path, monkeypatch) -> None:
    """Direction 1: the stale mark admitted a stop that would fire the instant it is armed."""
    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    _install(monkeypatch, assembled, lambda symbol: _reading(symbol, 61_000.0))
    pipeline = _manage_pipeline(assembled)
    position = assembled.effect_store.read_open_protective_positions()[0]

    armed = pipeline._arm_stop(
        "live-price-crossed",
        position,
        _STOP,
        position.open_quantity,
        _ADMITTING_MARK,  # 63000: the LONG stop at 62000 looks loss-side on the 45s-old mark
        _lease(assembled),
        _WATERMARK,
    )

    assert armed == frozenset()
    assert intent.symbol  # the fixture symbol is what the seam was asked for


def test_a_stop_the_stale_mark_refused_is_admitted_on_the_live_price(
    tmp_path, monkeypatch
) -> None:
    """Direction 2: the refusal was staleness, not protection — the live book says it is loss-side."""
    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    _install(monkeypatch, assembled, lambda symbol: _reading("BTCUSDT", 63_000.0))
    pipeline = _manage_pipeline(assembled)
    position = assembled.effect_store.read_open_protective_positions()[0]

    # Same call WITHOUT the seam must refuse — that is what makes the next assertion meaningful.
    bare = _manage_pipeline(assembled)
    monkeypatch.setattr(bare, "_book_source", object())
    assert (
        bare._arm_stop(
            "live-price-refused",
            position,
            _STOP,
            position.open_quantity,
            _REFUSING_MARK,
            _lease(assembled),
            _WATERMARK,
        )
        == frozenset()
    )

    armed = pipeline._arm_stop(
        "live-price-admitted",
        position,
        _STOP,
        position.open_quantity,
        _REFUSING_MARK,  # 61500: the stop at 62000 is NOT loss-side of this stale mark
        _lease(assembled),
        _WATERMARK,
    )

    assert armed


def test_a_restoration_rearm_never_consults_the_live_price(tmp_path, monkeypatch) -> None:
    """``enforce_loss_side=False`` is a contractual restoration — the guard, and the seam, are off."""
    calls: list[str] = []

    def _counting(symbol):
        calls.append(symbol)
        return _reading(symbol, 61_000.0)

    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    _install(monkeypatch, assembled, _counting)
    pipeline = _manage_pipeline(assembled)
    position = assembled.effect_store.read_open_protective_positions()[0]

    armed = pipeline._arm_stop(
        "live-price-restoration",
        position,
        _STOP,
        position.open_quantity,
        _ADMITTING_MARK,
        _lease(assembled),
        _WATERMARK,
        enforce_loss_side=False,
    )

    assert armed  # a restoration arms regardless of where the price now sits
    assert calls == []  # and it never asked the stream plane


def test_the_two_price_definitions_are_never_the_same_label() -> None:
    """A one-line guard against the labels being collapsed in a later refactor."""
    assert QUOTE_MID_BASIS != SNAPSHOT_MARK_BASIS
    with pytest.raises(ValueError):
        _reading("BTCUSDT", 0.0)
