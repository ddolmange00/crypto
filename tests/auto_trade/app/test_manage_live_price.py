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

LIVE DECISION FRAME (2026-09-05, ``observe/live_frame`` — the second half of this file). The mid now
DOES reach ``ManageFrame.mark_price``, but never by patching the frame: the manage tick derives a NEW
coherent snapshot whose ``mark`` is the quote AND whose ``coherent_watermark`` / ``captured_at`` are the
quote's own clocks, so ``observed_at`` (= the record's ``available_at``) moves WITH the price and a
post-watermark price can never be backdated into a digested record (the exact objection the previous
version of this docstring raised, resolved the way its ``pending_since`` note prescribed). What that
half locks:

* a fresher quote re-anchors the frame (mark / basis label / ``~live:`` frame id / observed_at) and the
  decision acts on it (a breach seen only by the live mid flattens);
* the frame-age gate still runs on the BASE snapshot first — a fresh quote cannot rescue a dead REST feed;
* a quote that is not fresher, or that leads the decision clock (lookahead), keeps the snapshot;
* the ADD-permission latch and the decision journal's ``mark_basis`` stay honest across live frames.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from auto_trade.app.bootstrap import _ENTRY_LEASE_OWNER_ID
from auto_trade.market_data.live_frame import LIVE_FRAME_MARKER, is_live_frame
from auto_trade.market_data.sources.binance_streams import (
    QUOTE_MID_BASIS,
    SNAPSHOT_MARK_BASIS,
    LiveQuoteMid,
)

from tests.auto_trade.app.test_exit_execution import _open_bracketed_position
from tests.auto_trade.app.test_manage_execution import (
    _WATERMARK,
    _manage_pipeline,
    _mark_snapshot,
    _recording_pipeline,
    _stored_no_add_leg,
)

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


def _hold_mark(assembled) -> float:
    """A mark strictly between the durable stop and entry of the current fixture."""
    position = assembled.effect_store.read_open_protective_positions()[0]
    stop = next(
        leg.stop_price for leg in position.protective_legs if leg.stop_price is not None
    )
    return (stop + position.average_entry_price) / 2.0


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


# ── live decision frame: the quote re-anchors the frame the tick judges (2026-09-05) ─────────────

_LIVE_EVENT_AT = _WATERMARK + timedelta(seconds=2)  # fresher than the scan mark's event (_WATERMARK)
_LIVE_NOW = _WATERMARK + timedelta(seconds=3)  # the decision clock: after the quote, not before


def _live(symbol: str, mid: float, *, event_at=_LIVE_EVENT_AT) -> LiveQuoteMid:
    return LiveQuoteMid(
        symbol=symbol,
        mid=mid,
        basis=QUOTE_MID_BASIS,
        event_time=event_at,
        received_time=event_at,
        age_seconds=0.2,
        received_monotonic=3.0,
    )


def _spy_frames(monkeypatch):
    """Capture every ManageFrame the pipeline hands to the pure tick (without changing the tick)."""
    import auto_trade.app.manage_execution as me

    captured = []
    real = me.run_manage_tick

    def _spy(frame, **kwargs):
        captured.append((frame, kwargs))
        return real(frame, **kwargs)

    monkeypatch.setattr(me, "run_manage_tick", _spy)
    return captured


def test_a_fresher_live_quote_re_anchors_the_manage_frame(tmp_path, monkeypatch) -> None:
    """The frame the tick judges carries the quote mid, its basis label, and the quote's own clock."""
    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 63_000.0))
    _install(monkeypatch, assembled, lambda symbol: _live(symbol, 65_000.0))
    frames = _spy_frames(monkeypatch)
    position = assembled.effect_store.read_open_protective_positions()[0]
    peak_before = position.peak_favorable_price or 0.0
    assert peak_before < 65_000.0  # so the peak assertion below can only be satisfied by the live mid

    report = _manage_pipeline(assembled).run_once(_LIVE_NOW)

    assert report.position_errors == () and report.open_positions == 1
    frame, kwargs = frames[-1]
    assert frame.mark_price == 65_000.0
    assert frame.mark_basis == QUOTE_MID_BASIS
    assert is_live_frame(frame.frame_id) and LIVE_FRAME_MARKER in frame.frame_id
    # PIT-honest: the frame's observation instant IS the quote's venue event, not the scan capture.
    assert frame.observed_at == _LIVE_EVENT_AT
    # R is judged on the live price (the same denominator as before — the original entry risk).
    stop_distance = position.initial_risk_cash / position.initial_quantity
    assert kwargs["favorable_r"] == pytest.approx(
        (65_000.0 - position.average_entry_price) / stop_distance
    )
    # The MFE ledger sampled the live price (a 5s sample instead of a 45s point sample).
    refreshed = assembled.effect_store.read_open_protective_positions()[0]
    assert refreshed.peak_favorable_price == pytest.approx(65_000.0)


def test_without_a_fresher_quote_the_frame_is_the_scan_snapshot_byte_for_byte(
    tmp_path, monkeypatch
) -> None:
    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 63_000.0))
    frames = _spy_frames(monkeypatch)

    # (a) no stream reading at all
    _install(monkeypatch, assembled, lambda symbol: None)
    _manage_pipeline(assembled).run_once(_LIVE_NOW)
    frame, _ = frames[-1]
    assert frame.mark_price == 63_000.0 and frame.mark_basis == SNAPSHOT_MARK_BASIS
    assert not is_live_frame(frame.frame_id) and frame.observed_at == _WATERMARK

    # (b) a reading no fresher than the scan mark's own event
    _install(monkeypatch, assembled, lambda symbol: _live(symbol, 64_000.0, event_at=_WATERMARK))
    _manage_pipeline(assembled).run_once(_LIVE_NOW)
    frame, _ = frames[-1]
    assert frame.mark_price == 63_000.0 and frame.mark_basis == SNAPSHOT_MARK_BASIS


def test_a_quote_that_leads_the_decision_clock_is_never_used(tmp_path, monkeypatch) -> None:
    """Lookahead guard: a venue stamp in the decision clock's future keeps the coherent snapshot."""
    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 63_000.0))
    _install(
        monkeypatch,
        assembled,
        lambda symbol: _live(symbol, 64_000.0, event_at=_LIVE_NOW + timedelta(seconds=1)),
    )
    frames = _spy_frames(monkeypatch)

    _manage_pipeline(assembled).run_once(_LIVE_NOW)

    frame, _ = frames[-1]
    assert frame.mark_price == 63_000.0
    assert frame.mark_basis == SNAPSHOT_MARK_BASIS
    assert not is_live_frame(frame.frame_id)


def test_a_breach_seen_only_by_the_live_quote_flattens_and_is_journaled_on_that_basis(
    tmp_path, monkeypatch
) -> None:
    """The decision ACTS on the live price, and the record says which price it judged on."""
    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    # The scan mark (63000) is safely above the 62000 invalidation; only the live mid breaches it.
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 63_000.0))
    _install(monkeypatch, assembled, lambda symbol: _live(symbol, 61_000.0))

    report = _recording_pipeline(assembled).run_once(_LIVE_NOW)

    assert report.flattened == 1
    records = assembled.decision_journal.records()
    assert len(records) == 1
    record = records[0]
    assert record.situation == "structural_invalidation" and record.action == "full_exit"
    assert record.mark_basis == QUOTE_MID_BASIS
    assert is_live_frame(record.frame_id)
    # PIT: the record is observed/available at the quote's event, never before it.
    assert record.observed_at == _LIVE_EVENT_AT
    assert record.available_at >= record.observed_at


def test_a_stale_base_frame_still_holds_even_with_a_fresh_live_quote(tmp_path, monkeypatch) -> None:
    """The frame-age gate runs on the BASE snapshot first: a fresh quote cannot rescue a dead REST feed."""
    from auto_trade.app.bootstrap import _mark_freshness_policy
    from auto_trade.app.manage_execution import ManageExecutionPipeline
    from auto_trade.position.payoff import PayoffConfig
    from auto_trade.risk.models import RiskLimits

    policy = _mark_freshness_policy()
    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 61_000.0))  # a breach mark
    stale_now = _WATERMARK + timedelta(seconds=policy.max_transport_age_seconds + 60.0)
    # A perfectly fresh live quote that ALSO breaches — still not acted on.
    _install(
        monkeypatch,
        assembled,
        lambda symbol: _live(symbol, 61_000.0, event_at=stale_now - timedelta(seconds=1)),
    )
    pipeline = ManageExecutionPipeline(
        effect_store=assembled.effect_store,
        scenario_store=assembled.scenario_store,
        snapshot_source=assembled.snapshot_registry,
        mark_freshness_policy=policy,
        book_source=assembled.source,
        bracket_source=assembled.bracket_port,
        lease_store=assembled.ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        limits=RiskLimits(),
        payoff_config=PayoffConfig(),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
    )

    report = pipeline.run_once(stale_now)

    assert report.flattened == 0 and report.held == 1
    assert assembled.effect_store.read_shadow_account().open_positions != ()


def test_add_permission_latch_is_per_scan_frame_across_live_frames(tmp_path) -> None:
    """One permission per OBSERVATION WINDOW: live re-judgments of one scan frame share the latch."""
    from auto_trade.setup.models import ThesisKind

    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _manage_pipeline(assembled)
    stored = _stored_no_add_leg(ThesisKind.MOMENTUM)

    # PRODUCTION SHAPE: the manage frame id wraps the scan id — ``manage:<scan>~live:<ms>:<position>``.
    # A live tick and a non-live tick (the stream went quiet for >1s) of ONE scan window must agree
    # about their identity, or the latch re-opens inside the window (safety REFUTE S1-1).
    suffix = ":scn-1:leg-1:BTCUSDT:long"
    live_a = f"manage:frame-A{LIVE_FRAME_MARKER}1000{suffix}"
    assert pipeline._planned_add_leg(stored, position, live_a) is not None
    # a fresher quote on the SAME scan frame is the same window — no second permission
    assert pipeline._planned_add_leg(stored, position, f"manage:frame-A{LIVE_FRAME_MARKER}6000{suffix}") is None
    # …and neither is the NON-live tick of that window (the stream fell silent for a tick)
    assert pipeline._planned_add_leg(stored, position, f"manage:frame-A{suffix}") is None
    # a NEW scan frame re-opens exactly one, in either shape
    assert pipeline._planned_add_leg(stored, position, f"manage:frame-B{suffix}") is not None
    assert pipeline._planned_add_leg(stored, position, f"manage:frame-B{LIVE_FRAME_MARKER}9000{suffix}") is None


def test_measurements_defined_against_the_frame_mark_keep_the_scan_mark(tmp_path, monkeypatch) -> None:
    """The kill-exit valuation's ``drift_r`` is "the frame mark vs the executing book". On a live
    frame the JUDGED price is the quote mid, but the measurement keeps the scan mark (and its own
    favorable-R), so the durable series keeps one meaning and its ``mark_basis`` label stays true
    (safety REFUTE S1-2)."""
    from auto_trade.app.manage_execution import _favorable_r

    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 63_000.0))
    _install(monkeypatch, assembled, lambda symbol: _live(symbol, 65_000.0))
    pipeline = _manage_pipeline(assembled)
    position = assembled.effect_store.read_open_protective_positions()[0]
    seen = {}

    def _spy(position_arg, frame, mark, favorable_r, kill_exit, now, outcome):
        seen["mark"] = mark
        seen["favorable_r"] = favorable_r
        seen["frame_mark"] = frame.mark_price

    monkeypatch.setattr(pipeline, "_record_kill_exit_estimate", _spy)
    pipeline.run_once(_LIVE_NOW)

    assert seen["frame_mark"] == 65_000.0  # judged on the live quote …
    assert seen["mark"] == 63_000.0  # … measured against the scan mark
    assert seen["favorable_r"] == pytest.approx(
        _favorable_r(
            position.position_side,
            63_000.0,
            position.average_entry_price,
            position.initial_risk_cash,
            position.initial_quantity,
        )
    )


def test_every_position_on_a_symbol_judges_one_quote_event_per_tick(tmp_path, monkeypatch) -> None:
    """Intra-tick price coherence: the overlay is resolved once per symbol per tick (quant S3-3)."""
    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 63_000.0))
    quotes = iter([_live(intent.symbol, 64_000.0), _live(intent.symbol, 64_500.0, event_at=_LIVE_EVENT_AT + timedelta(milliseconds=500))])
    _install(monkeypatch, assembled, lambda symbol: next(quotes))
    pipeline = _manage_pipeline(assembled)
    base = assembled.snapshot_registry.latest()[intent.symbol]

    pipeline._live_tick_cache = {}
    first = pipeline._live_snapshot(base, _LIVE_NOW)
    second = pipeline._live_snapshot(base, _LIVE_NOW)
    assert first is second and first.fields["mark"].value == 64_000.0  # the second quote never read
    # a new tick clears the cache (``_run_once`` owns the reset)
    pipeline.run_once(_LIVE_NOW)
    assert intent.symbol in pipeline._live_tick_cache


def test_identical_hold_judgments_of_one_scan_window_are_journaled_once(tmp_path, monkeypatch) -> None:
    """Live frames give every ~5s tick its own decision_id; identical no-directive re-judgments of
    ONE scan window collapse into the first journaled record (the pre-live decision_id collision,
    restored), while a NEW scan window journals again (safety REFUTE S2-4)."""
    from dataclasses import replace as _replace

    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    scan_mark = _hold_mark(assembled)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, scan_mark))
    pipeline = _recording_pipeline(assembled)
    reading = {"value": _live(intent.symbol, scan_mark + 20.0)}
    _install(monkeypatch, assembled, lambda symbol: reading["value"])

    pipeline.run_once(_LIVE_NOW)
    reading["value"] = _live(intent.symbol, scan_mark + 30.0, event_at=_LIVE_EVENT_AT + timedelta(seconds=5))
    pipeline.run_once(_LIVE_NOW + timedelta(seconds=5))
    records = assembled.decision_journal.records()
    assert len(records) == 1
    assert records[0].directive_action is None and is_live_frame(records[0].frame_id)

    # a NEW scan frame (a fresh capture with its own id) is a new observation window
    later_capture = _WATERMARK + timedelta(seconds=20)
    fresh = _replace(
        _mark_snapshot(intent.symbol, scan_mark, captured_at=later_capture),
        frame_id=f"manage-frame-2:{intent.symbol}",
    )
    assembled.snapshot_registry.publish(fresh)
    reading["value"] = _live(intent.symbol, scan_mark + 40.0, event_at=later_capture + timedelta(seconds=2))
    pipeline.run_once(later_capture + timedelta(seconds=3))
    assert len(assembled.decision_journal.records()) == 2


def test_no_effect_census_dedups_durably_after_the_memo_is_evicted(tmp_path) -> None:
    """On live frames the census event's source_sequence is the SAME window key as the memo, so a
    memo eviction cannot re-append the same (window, reason) row (safety REFUTE S2-5)."""
    from types import SimpleNamespace

    from auto_trade.position.models import DownstreamRoute, ManageAction, Situation

    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _recording_pipeline(assembled)

    def _plan(decision_id):
        return SimpleNamespace(
            directive=None,
            reason="no_stop_candidate:below_proof",
            decision=SimpleNamespace(
                decision_id=decision_id,
                position_id="pos-live-2",
                position_version=1,
                situation=Situation.BREAKEVEN_EARNED,
                action=ManageAction.TIGHTEN_STOP,
                required_downstream_route=DownstreamRoute.RISK_REDUCE,
                policy_version="",
            ),
        )

    frame = SimpleNamespace(frame_id=f"frame-C{LIVE_FRAME_MARKER}1000", observed_at=_WATERMARK)
    pipeline._record_decision(_plan("dec-a"), frame, 0.2, 0.3, None, evaluated_at=_WATERMARK)
    pipeline._no_effect_memo.clear()  # a cap eviction / restart
    later = SimpleNamespace(frame_id=f"frame-C{LIVE_FRAME_MARKER}6000", observed_at=_WATERMARK)
    pipeline._record_decision(_plan("dec-b"), later, 0.2, 0.3, None, evaluated_at=_WATERMARK)
    events = [e for e in assembled.event_ledger.events() if e.event_type == "manage.stop_no_effect"]
    assert len(events) == 1  # the durable layer refused the duplicate window row


def test_stop_no_effect_census_is_throttled_per_scan_frame_on_live_frames(tmp_path) -> None:
    """The stop-stall census records once per scan window per reason, not once per 5s live tick."""
    from types import SimpleNamespace

    from auto_trade.position.models import DownstreamRoute, ManageAction, Situation

    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _recording_pipeline(assembled)

    def _plan(decision_id):
        return SimpleNamespace(
            directive=None,
            reason="no_stop_candidate:below_proof",
            decision=SimpleNamespace(
                decision_id=decision_id,
                position_id="pos-live",
                position_version=1,
                situation=Situation.BREAKEVEN_EARNED,
                action=ManageAction.TIGHTEN_STOP,
                required_downstream_route=DownstreamRoute.RISK_REDUCE,
                policy_version="",
            ),
        )

    def _frame(frame_id):
        return SimpleNamespace(frame_id=frame_id, observed_at=_WATERMARK)

    def _events():
        return [
            e for e in assembled.event_ledger.events() if e.event_type == "manage.stop_no_effect"
        ]

    # three live ticks of ONE scan frame -> one census event
    for index in range(3):
        pipeline._record_decision(
            _plan(f"dec-live-{index}"),
            _frame(f"frame-A{LIVE_FRAME_MARKER}{1000 + index}"),
            0.2,
            0.3,
            None,
            evaluated_at=_WATERMARK,
        )
    assert len(_events()) == 1
    # a NEW scan frame records again
    pipeline._record_decision(
        _plan("dec-live-9"),
        _frame(f"frame-B{LIVE_FRAME_MARKER}9000"),
        0.2,
        0.3,
        None,
        evaluated_at=_WATERMARK,
    )
    assert len(_events()) == 2


# ── 2026-09-06 live-run findings: scan-frame re-tick divergence + the decision-clock read ─────────


def test_scan_frame_re_ticks_with_drifting_evidence_are_journaled_once_per_basis(
    tmp_path, monkeypatch, caplog
) -> None:
    """Measured 2026-09-06 01:01:33-48Z (BNB HOLD): four manage ticks re-judged ONE scan frame under
    the SAME decision_id with evidence fields that drift tick to tick (conviction_delta /
    signal_opposite_expected / outlook_conformance are read off the stream plane) -> a
    DecisionJournalConflict ERROR every 5s + a phantom ``manage.decision_divergence`` event. The class
    predates the live frame (09-02~09-04: 50 divergence events). Contract: ONE journaled record per
    (scan window, judged basis) for no-directive judgments, on scan frames as on live frames — the
    collapse happens before the write, so no conflict is manufactured; a window that flickers
    scan -> live -> scan (a quote missing for one tick) does not re-collide either."""
    import logging

    import auto_trade.app.manage_execution as me

    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    scan_mark = _hold_mark(assembled)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, scan_mark))
    pipeline = _recording_pipeline(assembled)
    _install(monkeypatch, assembled, lambda symbol: None)  # no quote this tick -> the scan frame
    captured = []
    real = me.run_manage_tick

    def _spy(frame, **kwargs):
        plan = real(frame, **kwargs)
        captured.append((frame, plan))
        return plan

    monkeypatch.setattr(me, "run_manage_tick", _spy)
    caplog.set_level(logging.ERROR, logger="auto_trade.app.manage_execution")

    pipeline.run_once(_LIVE_NOW)
    records = assembled.decision_journal.records()
    assert len(records) == 1 and records[0].directive_action is None
    assert not is_live_frame(records[0].frame_id)
    frame, plan = captured[-1]
    assert plan.directive is None and plan.add_intent is None

    def _divergences():
        return [
            e for e in assembled.event_ledger.events() if e.event_type == "manage.decision_divergence"
        ]

    # The SAME scan window re-judged 5s later: identical decision_id, drifted evidence.
    pipeline._record_decision(
        plan,
        frame,
        (records[0].favorable_r or 0.0) + 0.01,
        records[0].max_favorable_r,
        None,
        evaluated_at=_LIVE_NOW + timedelta(seconds=5),
    )
    assert len(assembled.decision_journal.records()) == 1
    assert _divergences() == []
    assert "DIVERGENCE" not in caplog.text

    # The live judgment of the same window is the OTHER basis: journaled once ...
    reading = {"value": _live(intent.symbol, scan_mark + 20.0)}
    _install(monkeypatch, assembled, lambda symbol: reading["value"])
    pipeline.run_once(_LIVE_NOW + timedelta(seconds=5))
    records = assembled.decision_journal.records()
    assert len(records) == 2 and is_live_frame(records[1].frame_id)
    # ... a later live re-tick collapses ...
    reading["value"] = _live(intent.symbol, scan_mark + 30.0, event_at=_LIVE_EVENT_AT + timedelta(seconds=8))
    pipeline.run_once(_LIVE_NOW + timedelta(seconds=10))
    assert len(assembled.decision_journal.records()) == 2
    # ... and a scan-basis tick AFTER the live one (the quote missing for a tick) does not re-collide
    # with the first scan record even though the position peak moved in between.
    _install(monkeypatch, assembled, lambda symbol: None)
    pipeline.run_once(_LIVE_NOW + timedelta(seconds=15))
    assert len(assembled.decision_journal.records()) == 2
    assert _divergences() == []
    assert "DIVERGENCE" not in caplog.text
    memo = pipeline._hold_window_memo[plan.decision.position_id]
    assert len(memo) == 2 and {key[1] for key in memo} == {False, True}  # one scan + one live key
    assert {key[0] for key in memo} == {pipeline._hold_window_key(plan, frame)[0]}  # one window


def test_hold_window_key_separates_basis_and_never_collapses_an_effect() -> None:
    from types import SimpleNamespace

    from auto_trade.app.manage_execution import ManageExecutionPipeline
    from auto_trade.position.models import ManageAction, Situation

    decision = SimpleNamespace(position_version=3, situation=Situation.NO_MATERIAL_CHANGE, action=ManageAction.HOLD)
    hold = SimpleNamespace(directive=None, add_intent=None, cancel_resting=None, decision=decision, reason="hold")
    scan = SimpleNamespace(frame_id="manage:frame-abc:pos")
    live = SimpleNamespace(frame_id=f"manage:frame-abc{LIVE_FRAME_MARKER}1000:pos")
    key = ManageExecutionPipeline._hold_window_key
    assert key(hold, scan) is not None and key(hold, live) is not None
    assert key(hold, scan) != key(hold, live)  # scan and live judgments of one window each journal once
    assert key(hold, scan)[0] == key(hold, live)[0] == "manage:frame-abc:pos"  # ... but share the window
    assert key(hold, live) == key(hold, SimpleNamespace(frame_id=f"manage:frame-abc{LIVE_FRAME_MARKER}6000:pos"))
    effect = SimpleNamespace(directive=object(), add_intent=None, cancel_resting=None, decision=decision, reason="accepted")
    assert key(effect, scan) is None and key(effect, live) is None


def test_the_live_quote_is_read_at_the_decision_clock_not_when_the_position_turn_comes(
    tmp_path, monkeypatch
) -> None:
    """Measured 2026-09-06 00:34-01:21Z: the watch lane (reads at its clock) judged 60/60 symbol-ticks
    live while the manage lane journaled BNB on the ~45s-old scan mark 22x vs live 15x. Mechanism: the
    lookahead guard compares the quote venue stamp with ``now``; a quote read tens of ms after ``now``
    (sqlite reads + earlier positions in between) is already in the decision clock's future once the
    receive delay is shorter than that gap (host clock +18ms vs venue, 73-440 quotes/s). The manage
    tick therefore resolves every symbol's live frame FIRST, at the decision clock."""
    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 63_000.0))
    clock = {"now": _LIVE_NOW}
    real_read = assembled.effect_store.read_open_protective_positions

    def _slow_read(*args, **kwargs):
        # The position read costs wall time; quotes keep arriving meanwhile.
        clock["now"] = clock["now"] + timedelta(milliseconds=200)
        return real_read(*args, **kwargs)

    monkeypatch.setattr(assembled.effect_store, "read_open_protective_positions", _slow_read)
    # The stream plane always answers with the NEWEST quote at the moment of the read.
    _install(monkeypatch, assembled, lambda symbol: _live(symbol, 64_000.0, event_at=clock["now"]))
    frames = _spy_frames(monkeypatch)

    _manage_pipeline(assembled).run_once(_LIVE_NOW)

    frame, _ = frames[-1]
    assert frame.mark_basis == QUOTE_MID_BASIS and frame.mark_price == 64_000.0
    assert is_live_frame(frame.frame_id)
    assert frame.observed_at == _LIVE_NOW  # the quote that existed AT the decision clock, not after it
