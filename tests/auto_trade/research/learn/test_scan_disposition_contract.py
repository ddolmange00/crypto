"""The scan-denominator CONTRACT: classification, PIT clocks, run identity, batch accounting.

Learning-loop discipline: this plane is the sample every later threshold/promotion decision will be
computed on, so its contract is asserted directly rather than only through the scan lane. What
matters most:

1. The classification is a VIEW over the decision lane's own typed codes — the full reason list is
   always stored, the axis is deterministic, and a consumer re-deriving it cannot contradict the row.
2. A record cannot carry a clock order that would let post-frame knowledge in, and an AS-OF read
   cannot hand back facts that were only true later (codex S0).
3. Run compression may only fold observations that are the same fact, adjacent in time, and from the
   same deployment — otherwise a run silently spans a gap, a regime, or two arsenals.
4. Completeness counts come from the PRODUCER's expectation, never from the batch (a batch-derived
   expectation can never detect a missing cell).
"""

from __future__ import annotations

import sqlite3
from dataclasses import fields, replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.research.learn.scan_disposition import (
    CLASSIFIER_CODE_DIGEST,
    DATA_UNUSABLE_REASON_PREFIXES,
    DEFAULT_MAX_OBSERVATION_GAP_SECONDS,
    NEAR_MISS_MARGIN_BINS,
    NEAR_MISS_OTHER_REASON,
    NEAR_MISS_REASONS_PER_DETECTOR,
    ScanDisposition,
    ScanDispositionAsOf,
    ScanDispositionRecord,
    ScanDispositionRun,
    ScanDispositionWriteResult,
    SqliteScanDispositionStore,
    arsenal_digest,
    classify_reasons,
    disposition_for_materialization,
)
from auto_trade.setup.materializer import MaterializationAction
from auto_trade.strategies.models import Side
from tests.auto_trade.weapon_fixtures import assembly


BASE = datetime(2026, 7, 26, 12, 0, tzinfo=timezone.utc)


def _record(**overrides) -> ScanDispositionRecord:
    payload = dict(
        symbol="BTCUSDT",
        frame_id="frame-1",
        strategy_id="s1",
        side=Side.LONG,
        style="swing",
        regime="trend",
        disposition=ScanDisposition.ABSTAIN,
        reason="no_usable_detection",
        reasons=("no_usable_detection",),
        event_time=BASE,
        observed_at=BASE,
        available_at=BASE,
        config_digest="cfg",
        code_digest=CLASSIFIER_CODE_DIGEST,
        arsenal_digest="arsenal-1",
        capture_session_id="session-1",
    )
    payload.update(overrides)
    return ScanDispositionRecord(**payload)


def _store(tmp_path, **kwargs) -> SqliteScanDispositionStore:
    return SqliteScanDispositionStore(tmp_path / "sd.sqlite3", **kwargs)


def _tick(store, records, *, expected=None):
    batch = tuple(records)
    return store.record_frame(batch, expected=len(batch) if expected is None else expected)


# ── the classification table ───────────────────────────────────────────────────────────────────────


def test_data_unusable_codes_defer_rather_than_abstain() -> None:
    """"could not judge this frame" != "judged and declined" — the split the denominator needs."""
    for prefix in DATA_UNUSABLE_REASON_PREFIXES:
        disposition, reason = classify_reasons([f"{prefix}mark"])
        assert disposition is ScanDisposition.DEFER, prefix
        assert reason == f"{prefix}mark"


def test_unsupported_side_is_a_structural_reject() -> None:
    """A side the weapon cannot trade is structurally impossible, not an abstention (codex S1).

    Grading it ``abstain`` put a permanent bias into the abstain bucket (18 cells per tick for the
    long-only weapons), which is exactly the kind of systematic mislabelling a tuning denominator
    must not carry.
    """
    assert classify_reasons(["unsupported_side"]) == (
        ScanDisposition.REJECT,
        "unsupported_side",
    )


def test_severity_order_is_error_then_reject_then_defer_then_abstain() -> None:
    reasons = (
        "regime_not_allowed",
        "unsupported_side",
        "required_field_missing:mark",
        "detector_configuration_error:d1",
    )
    assert classify_reasons(reasons)[0] is ScanDisposition.ERROR
    assert classify_reasons(reasons[:3])[0] is ScanDisposition.REJECT
    assert classify_reasons(reasons[:1] + reasons[2:3])[0] is ScanDisposition.DEFER
    assert classify_reasons(reasons[:1])[0] is ScanDisposition.ABSTAIN


def test_primary_reason_follows_the_severity_class_not_the_alphabet() -> None:
    """The structural code must win the label, even when an evidence code sorts earlier (quant S1).

    ``no_usable_detection`` < ``unsupported_side`` lexicographically, so a naive "first sorted code"
    would report the cell as "no evidence" when the real, permanent cause is that this weapon cannot
    trade this side at all.
    """
    assert classify_reasons(["no_usable_detection", "unsupported_side"]) == (
        ScanDisposition.REJECT,
        "unsupported_side",
    )


def test_primary_reason_is_deterministic_regardless_of_input_order() -> None:
    """The primary reason is part of the dedup key, so it must not depend on iteration order."""
    forward = classify_reasons(["required_field_missing:mark", "required_candles_stale:3m"])
    backward = classify_reasons(["required_candles_stale:3m", "required_field_missing:mark"])
    assert forward == backward == (ScanDisposition.DEFER, "required_candles_stale:3m")


def test_unknown_weapon_disqualifier_abstains_without_losing_the_code() -> None:
    # An unnamed weapon-specific code falls to ABSTAIN (the weapon was evaluated and declined) and
    # survives verbatim in the record's reason list — a consumer can always re-classify.
    disposition, reason = classify_reasons(["poc_too_far", "trend_phase_exhausted"])
    assert disposition is ScanDisposition.ABSTAIN and reason == "poc_too_far"
    record = _record(reason=reason, reasons=("poc_too_far", "trend_phase_exhausted"))
    assert record.reasons == ("poc_too_far", "trend_phase_exhausted")


def test_reclassifying_a_stored_reason_agrees_with_the_stored_disposition(tmp_path) -> None:
    """A consumer re-deriving the axis from stored reasons must never contradict the stored row.

    The reasons the capture layer supplies itself (an isolated weapon exception, a frame that died
    after capture, an evaluator that produced no opinion) are ERROR at write time, so the shared
    table must call them ERROR too.
    """
    store = _store(tmp_path)
    for reason in (
        "weapon_error:RuntimeError",
        "frame_error:ValueError",
        "opinion_not_produced",
    ):
        _tick(
            store,
            (
                _record(
                    frame_id=f"frame-{reason}",
                    strategy_id=reason,
                    disposition=ScanDisposition.ERROR,
                    reason=reason,
                    reasons=(reason,),
                ),
            ),
        )
    for run in store.runs():
        assert classify_reasons(run.reasons)[0] is run.disposition


def test_classification_requires_at_least_one_reason() -> None:
    with pytest.raises(ValueError):
        classify_reasons([])
    with pytest.raises(ValueError):
        classify_reasons(["   "])


def test_every_materialization_action_is_classified() -> None:
    """A new MaterializationAction must be classified explicitly, never guessed into a bucket."""
    for action in MaterializationAction:
        assert isinstance(disposition_for_materialization(action), ScanDisposition)
    assert disposition_for_materialization(MaterializationAction.MATERIALIZED) is (
        ScanDisposition.CANDIDATE
    )
    assert disposition_for_materialization(MaterializationAction.DEFER) is ScanDisposition.DEFER
    assert disposition_for_materialization(MaterializationAction.REJECT) is ScanDisposition.REJECT


# ── point-in-time clocks + record invariants ──────────────────────────────────────────────────────


def test_clock_order_is_enforced() -> None:
    # available_at before the frame's own event: the record would claim knowledge before the data.
    with pytest.raises(ValueError):
        _record(available_at=BASE - timedelta(seconds=1))
    with pytest.raises(ValueError):
        _record(event_time=BASE + timedelta(seconds=1))
    # naive datetimes are refused outright (an ambiguous clock is not a point in time)
    with pytest.raises(ValueError):
        _record(event_time=datetime(2026, 7, 26, 12, 0))


def test_only_a_fired_opinion_carries_scenario_identity() -> None:
    with pytest.raises(ValueError):
        _record(scenario_id="scn-1")
    with pytest.raises(ValueError):  # a fired opinion must name itself
        _record(disposition=ScanDisposition.DEFER, reason="x", reasons=("x",), opinion_fired=True)
    with pytest.raises(ValueError):  # a candidate must carry the scenario it produced
        _record(
            disposition=ScanDisposition.CANDIDATE,
            reason="scenario_materialized",
            reasons=("scenario_materialized",),
            opinion_fired=True,
            opinion_id="op-1",
        )
    with pytest.raises(ValueError):  # a fired opinion cannot abstain
        _record(opinion_fired=True, opinion_id="op-1")


def test_primary_reason_must_be_one_of_the_recorded_reasons() -> None:
    with pytest.raises(ValueError):
        _record(reason="something_else", reasons=("no_usable_detection",))


def test_group_scores_reject_non_finite_values() -> None:
    with pytest.raises(ValueError):
        _record(group_scores={"structure": float("nan")})
    assert _record(group_scores={"structure": 0.64}).group_scores["structure"] == 0.64


# ── as-of reads carry no future knowledge (codex S0) ──────────────────────────────────────────────


def test_as_of_read_carries_no_information_from_later_frames(tmp_path) -> None:
    """The S0 regression: an as-of view of ``t`` must not expose how the run turned out AFTER ``t``.

    A compressed run row holds ``last_frame_id`` / ``last_available_at`` / ``observation_count`` for
    frames that are in the future relative to ``t``. Handing the row out as-of ``t`` leaked them.
    """
    store = _store(tmp_path)
    instants = [BASE + timedelta(seconds=30 * index) for index in range(3)]
    for index, instant in enumerate(instants):
        _tick(
            store,
            (
                _record(
                    frame_id=f"f{index}",
                    event_time=instant,
                    observed_at=instant,
                    available_at=instant,
                ),
            ),
        )

    as_of = store.dispositions_at(instants[1])[("BTCUSDT", "s1", "long")]
    assert isinstance(as_of, ScanDispositionAsOf)
    # No field of the as-of projection may name the run's future ...
    names = {item.name for item in fields(as_of)}
    assert not {name for name in names if name.startswith("last_")}
    assert "observation_count" not in names
    # ... and nothing it does carry postdates the requested instant.
    assert as_of.first_event_time == instants[0]
    for value in vars(as_of).values():
        if isinstance(value, datetime):
            assert value <= instants[1]
    assert "f2" not in str(vars(as_of))
    # the full run (with its future) is still available on the explicit run read
    run = store.runs()[0]
    assert isinstance(run, ScanDispositionRun)
    assert (run.last_frame_id, run.observation_count) == ("f2", 3)


# ── run identity: adjacency, deployment, cell axes ────────────────────────────────────────────────


def test_a_capture_gap_breaks_the_run(tmp_path) -> None:
    """A frame the sink never received must stay MISSING, not be absorbed into a longer run."""
    store = _store(tmp_path)
    _tick(store, (_record(frame_id="f0"),))
    # the next observation this cell reaches the plane with is 10 minutes later: whatever happened
    # in between was NOT captured, so a single run spanning it would be a false claim of coverage.
    gap = BASE + timedelta(seconds=600)
    _tick(
        store,
        (_record(frame_id="f1", event_time=gap, observed_at=gap, available_at=gap),),
    )
    runs = store.runs()
    assert [run.observation_count for run in runs] == [1, 1]
    assert runs[0].last_observed_at < runs[1].first_observed_at  # the hole is visible

    # ...while an adjacent observation (inside the tolerance) does extend it.
    adjacent = gap + timedelta(seconds=DEFAULT_MAX_OBSERVATION_GAP_SECONDS - 1)
    _tick(
        store,
        (
            _record(
                frame_id="f2",
                event_time=adjacent,
                observed_at=adjacent,
                available_at=adjacent,
            ),
        ),
    )
    assert [run.observation_count for run in store.runs()] == [1, 2]


def test_distinct_frames_sharing_one_watermark_are_both_observations(tmp_path) -> None:
    """Two frames can share a coherent watermark — the second is a real observation (codex S1).

    The watermark is the MINIMUM over source event times, so it is quantized by the coarsest field
    bucket while the scan cadence is 30s. Keying replay detection on ``event_time`` therefore threw
    away genuine observations in the common live case; it is keyed on ``frame_id``.
    """
    store = _store(tmp_path)
    later_capture = BASE + timedelta(seconds=30)
    _tick(store, (_record(frame_id="f0"),))
    result = _tick(
        store,
        (
            _record(
                frame_id="f1",  # different frame ...
                event_time=BASE,  # ... same watermark
                observed_at=later_capture,
                available_at=later_capture,
            ),
        ),
    )
    assert (result.extended, result.duplicate) == (1, 0)
    run = store.runs()[0]
    assert (run.observation_count, run.last_frame_id) == (2, "f1")


def test_replaying_a_frame_with_a_divergent_payload_is_a_conflict(tmp_path) -> None:
    """The same frame telling a different story is surfaced, never silently ignored (codex S1)."""
    store = _store(tmp_path)
    _tick(store, (_record(frame_id="f0"),))

    identical = _tick(store, (_record(frame_id="f0"),))
    assert (identical.duplicate, identical.conflict) == (1, 0)

    divergent = _tick(
        store,
        (
            _record(
                frame_id="f0",
                disposition=ScanDisposition.DEFER,
                reason="required_field_missing:mark",
                reasons=("required_field_missing:mark",),
            ),
        ),
    )
    assert (divergent.duplicate, divergent.conflict) == (0, 1)
    assert store.runs()[0].disposition is ScanDisposition.ABSTAIN  # the stored fact is untouched


def test_a_regime_change_opens_a_new_run(tmp_path) -> None:
    """``regime`` is a learning-cell axis, so a run must never span two regimes."""
    store = _store(tmp_path)
    for index, regime in enumerate(("trend", "trend", "range")):
        instant = BASE + timedelta(seconds=30 * index)
        _tick(
            store,
            (
                _record(
                    frame_id=f"f{index}",
                    regime=regime,
                    event_time=instant,
                    observed_at=instant,
                    available_at=instant,
                ),
            ),
        )
    assert [(run.regime, run.observation_count) for run in store.runs()] == [
        ("trend", 2),
        ("range", 1),
    ]


def test_a_redeploy_or_restart_opens_a_new_run(tmp_path) -> None:
    """``RuntimeConfig.digest`` covers neither the weapon surface nor a code-only redeploy (quant S1)."""
    store = _store(tmp_path)
    _tick(store, (_record(frame_id="f0"),))
    for index, override in enumerate(
        ({"arsenal_digest": "arsenal-2"}, {"capture_session_id": "session-2"}), start=1
    ):
        instant = BASE + timedelta(seconds=30 * index)
        _tick(
            store,
            (
                _record(
                    frame_id=f"f{index}",
                    event_time=instant,
                    observed_at=instant,
                    available_at=instant,
                    **override,
                ),
            ),
        )
    assert [run.observation_count for run in store.runs()] == [1, 1, 1]


def test_arsenal_digest_tracks_the_declared_weapon_surface() -> None:
    """The digest must move when a weapon's declared surface moves, and only then."""
    specs = assembly().strategy_registry.active_specs
    baseline = arsenal_digest(specs)
    assert baseline == arsenal_digest(tuple(reversed(specs)))  # order-independent

    first = specs[0]
    retuned = (replace(first, parameters={**dict(first.parameters), "probe": 1.0}),) + specs[1:]
    assert arsenal_digest(retuned) != baseline
    narrowed = (replace(first, supported_sides=frozenset({Side.LONG})),) + specs[1:]
    assert arsenal_digest(narrowed) != baseline
    assert arsenal_digest(specs[1:]) != baseline  # a retired weapon changes the arsenal


# ── batch accounting (the completeness primitives) ────────────────────────────────────────────────


def test_a_batch_is_exactly_one_frame(tmp_path) -> None:
    store = _store(tmp_path)
    with pytest.raises(ValueError):
        store.record_frame((), expected=1)
    with pytest.raises(ValueError):  # two frames in one batch
        _tick(store, (_record(), _record(frame_id="frame-2", strategy_id="s2")))
    with pytest.raises(ValueError):  # the same cell twice
        _tick(store, (_record(), _record()))
    with pytest.raises(ValueError):  # an expectation smaller than the batch is incoherent
        store.record_frame((_record(),), expected=0)


def test_missing_cells_are_visible_because_expected_comes_from_the_producer(tmp_path) -> None:
    """The tautology fix (quant S1): ``expected`` is what the producer OWED, not what it handed in.

    A record that failed to build never reaches the store, so a batch-derived expectation would
    report perfect coverage of a censored frame.
    """
    store = _store(tmp_path)
    result = store.record_frame((_record(),), expected=4)
    assert (result.expected, result.written, result.missing) == (4, 1, 3)


def test_write_result_accounts_for_every_expected_cell(tmp_path) -> None:
    store = _store(tmp_path)
    first = _tick(store, (_record(), _record(strategy_id="s2")))
    assert (first.expected, first.opened, first.duplicate, first.missing) == (2, 2, 0, 0)

    replayed = _tick(store, (_record(), _record(strategy_id="s2")))
    assert (replayed.written, replayed.duplicate) == (0, 2)

    later = BASE + timedelta(seconds=30)
    extended = _tick(
        store,
        (
            _record(frame_id="frame-2", event_time=later, observed_at=later, available_at=later),
            _record(
                frame_id="frame-2",
                strategy_id="s2",
                event_time=later,
                observed_at=later,
                available_at=later,
            ),
        ),
    )
    assert (extended.extended, extended.opened, extended.written) == (2, 0, 2)
    assert store.observation_count() == 4
    assert len(store.runs()) == 2


def test_backdated_frame_is_refused_as_a_conflict(tmp_path) -> None:
    """An out-of-order frame must never make a run's span run backwards."""
    store = _store(tmp_path)
    later = BASE + timedelta(seconds=30)
    _tick(
        store,
        (_record(frame_id="f1", event_time=later, observed_at=later, available_at=later),),
    )
    result = _tick(store, (_record(frame_id="f0"),))
    assert (result.conflict, result.opened, result.extended) == (1, 0, 0)
    run = store.runs()[0]
    assert run.first_frame_id == "f1" and run.observation_count == 1


def test_write_result_cannot_account_for_more_than_expected() -> None:
    with pytest.raises(ValueError):
        ScanDispositionWriteResult(expected=1, opened=2, extended=0, duplicate=0, conflict=0)


def test_gap_tolerance_must_be_positive(tmp_path) -> None:
    with pytest.raises(ValueError):
        _store(tmp_path, max_observation_gap_seconds=0.0)


def test_primary_reason_ranks_the_cause_above_the_evidence_verdicts() -> None:
    """An abstaining cell must be labelled by its CAUSE, not by the alphabet (2026-09-03 라이브).

    ``missing_required_evidence`` sorts before both ``no_usable_detection`` and
    ``regime_not_allowed``, so the alphabetical tiebreak filed 91,574 of 349,638 cell-observations
    (26% of the 24h denominator) under "no evidence" when the recorded cause was "this weapon does
    not trade this regime" — and ``regime_not_allowed`` never appeared as a primary reason at all in
    11,877 rows. Both evidence codes are CONSEQUENCES (a weapon whose roster was skipped, or whose
    detectors found nothing, reports them by construction), so they rank last.
    """
    assert classify_reasons(
        ["missing_required_evidence", "no_usable_detection", "regime_not_allowed"]
    ) == (ScanDisposition.ABSTAIN, "regime_not_allowed")
    assert classify_reasons(["missing_required_evidence", "no_usable_detection"]) == (
        ScanDisposition.ABSTAIN,
        "missing_required_evidence",
    )
    # A weapon-specific verdict is a real finding and still outranks the two generic consequences.
    assert classify_reasons(
        ["missing_required_evidence", "no_usable_detection", "fvg_anchor_width_below_noise"]
    ) == (ScanDisposition.ABSTAIN, "fvg_anchor_width_below_noise")


def test_primary_reason_ranking_applies_inside_the_deferred_class_too() -> None:
    """Ranking is a tiebreak WITHIN the winning class — it never moves a cell between classes."""
    disposition, reason = classify_reasons(
        ["missing_required_evidence", "required_candles_stale:15m", "regime_not_allowed"]
    )
    assert disposition is ScanDisposition.DEFER
    assert reason == "required_candles_stale:15m"


# ── near-miss census column (2026-09-06) ─────────────────────────────────────────────────────────


def _near_miss_rows(store):
    return [(run.observation_count, {d: dict(r) for d, r in run.near_miss.items()}) for run in store.runs()]


def test_near_miss_reasons_are_counted_per_frame_across_a_compressed_run(tmp_path) -> None:
    """A run compresses N identical-fact frames into one row; the per-frame guard reasons must
    survive that compression as COUNTS, or the census would keep one sample (n=1) per run."""
    store = _store(tmp_path)
    _tick(store, (_record(frame_id="f0", near_miss={"det": "no_mean_break"}),))
    later = BASE + timedelta(seconds=30)
    _tick(
        store,
        (
            _record(
                frame_id="f1",
                event_time=later,
                observed_at=later,
                available_at=later,
                near_miss={"det": "bounce_leg_too_small", "det2": "no_mean_break"},
            ),
        ),
    )
    latest = later + timedelta(seconds=30)
    _tick(
        store,
        (
            _record(
                frame_id="f2",
                event_time=latest,
                observed_at=latest,
                available_at=latest,
                near_miss={"det": "no_mean_break"},
            ),
        ),
    )
    assert _near_miss_rows(store) == [
        (3, {"det": {"no_mean_break": 2, "bounce_leg_too_small": 1}, "det2": {"no_mean_break": 1}})
    ]


def test_near_miss_is_evidence_not_run_identity(tmp_path) -> None:
    """Two frames whose only difference is the guard reason are the SAME fact — one run, two counts."""
    store = _store(tmp_path)
    _tick(store, (_record(frame_id="f0", near_miss={"det": "a"}),))
    later = BASE + timedelta(seconds=30)
    _tick(
        store,
        (_record(frame_id="f1", event_time=later, observed_at=later, available_at=later,
                 near_miss={"det": "b"}),),
    )
    runs = store.runs()
    assert len(runs) == 1 and runs[0].observation_count == 2
    assert dict(runs[0].near_miss["det"]) == {"a": 1, "b": 1}


def test_a_frame_without_reasons_leaves_the_column_null_and_reads_as_empty(tmp_path) -> None:
    store = _store(tmp_path)
    _tick(store, (_record(frame_id="f0"),))
    assert store.runs()[0].near_miss == {}
    connection = sqlite3.connect(str(tmp_path / "sd.sqlite3"))
    try:
        assert connection.execute("SELECT near_miss_json FROM scan_dispositions").fetchone() == (None,)
    finally:
        connection.close()


def test_reasons_per_detector_are_bounded_by_an_other_bucket(tmp_path) -> None:
    store = _store(tmp_path)
    moment = BASE
    for index in range(NEAR_MISS_REASONS_PER_DETECTOR + 3):
        _tick(
            store,
            (_record(frame_id=f"f{index}", event_time=moment, observed_at=moment,
                     available_at=moment, near_miss={"det": f"reason_{index}"}),),
        )
        moment += timedelta(seconds=30)
    reasons = dict(store.runs()[0].near_miss["det"])
    assert len(reasons) == NEAR_MISS_REASONS_PER_DETECTOR + 1
    assert reasons[NEAR_MISS_OTHER_REASON] == 3


def test_legacy_store_without_the_column_is_migrated_in_place(tmp_path) -> None:
    """A pre-2026-09-06 file has no ``near_miss_json``; opening it adds the column and its old rows
    read as 미계측 (empty) rather than failing the whole read."""
    if sqlite3.sqlite_version_info < (3, 35, 0):
        pytest.skip("DROP COLUMN needs sqlite >= 3.35")
    path = tmp_path / "sd.sqlite3"
    store = SqliteScanDispositionStore(path)
    _tick(store, (_record(frame_id="f0", near_miss={"det": "a"}),))
    store.close()
    connection = sqlite3.connect(str(path))
    try:
        connection.execute("ALTER TABLE scan_dispositions DROP COLUMN near_miss_json")
        connection.commit()
    finally:
        connection.close()
    reopened = SqliteScanDispositionStore(path)
    runs = reopened.runs()
    assert len(runs) == 1 and runs[0].near_miss == {}  # legacy row: not measured, not "none"
    later = BASE + timedelta(seconds=30)
    _tick(
        reopened,
        (_record(frame_id="f1", event_time=later, observed_at=later, available_at=later,
                 near_miss={"det": "b"}),),
    )
    assert dict(reopened.runs()[0].near_miss["det"]) == {"b": 1}


# ── threshold-margin census column (2026-09-07) ──────────────────────────────────────────────────


def _margins(store):
    return [
        {d: {r: dict(b) for r, b in reasons.items()} for d, reasons in run.near_miss_margin.items()}
        for run in store.runs()
    ]


def _stream(store, frames):
    """One record per frame, 30s apart — the same fact, so they compress into a single run."""
    moment = BASE
    for index, (near_miss, margin) in enumerate(frames):
        _tick(
            store,
            (
                _record(
                    frame_id=f"f{index}",
                    event_time=moment,
                    observed_at=moment,
                    available_at=moment,
                    near_miss=near_miss,
                    near_miss_margin=margin,
                ),
            ),
        )
        moment += timedelta(seconds=30)


def test_margins_land_in_the_fixed_bins_and_accumulate_across_a_compressed_run(tmp_path) -> None:
    """The raw ratio is per-frame and a run keeps only counts, so the BINS are the census key —
    fixed labels, lower-inclusive, with ``0.95-1.00`` closed at the edge and ``>1.00`` reserved for
    the contract violation (the ratio says the frame passed, yet the guard fired)."""
    store = _store(tmp_path)
    _stream(
        store,
        [
            ({"det": "volume_ratio_below_min"}, {"det": value})
            for value in (0.2, 0.4999, 0.5, 0.8, 0.94, 0.95, 1.0, 1.2)
        ],
    )
    runs = store.runs()
    assert len(runs) == 1 and runs[0].observation_count == 8  # margins are not run identity
    assert _margins(store) == [
        {
            "det": {
                "volume_ratio_below_min": {
                    "<0.50": 2, "0.50-0.80": 1, "0.80-0.95": 2, "0.95-1.00": 2, ">1.00": 1,
                }
            }
        }
    ]
    assert set(NEAR_MISS_MARGIN_BINS) == set(runs[0].near_miss_margin["det"]["volume_ratio_below_min"])
    # the reason-level census is unchanged: 8 frames of one reason
    assert dict(runs[0].near_miss["det"]) == {"volume_ratio_below_min": 8}


def test_a_margin_is_filed_under_the_frames_own_reason_and_only_for_dialled_guards(tmp_path) -> None:
    store = _store(tmp_path)
    _stream(
        store,
        [
            ({"det": "volume_ratio_below_min"}, {"det": 0.9}),
            # the same detector stopped at a pattern premise instead: a reason, no dial, no margin
            ({"det": "no_accepted_break"}, {}),
            ({"det": "volume_ratio_below_min"}, {"det": 0.99}),
        ],
    )
    (margins,) = _margins(store)
    assert margins == {"det": {"volume_ratio_below_min": {"0.80-0.95": 1, "0.95-1.00": 1}}}
    assert dict(store.runs()[0].near_miss["det"]) == {
        "volume_ratio_below_min": 2, "no_accepted_break": 1
    }


def test_a_margin_without_its_near_miss_reason_is_refused() -> None:
    """The bin map is keyed by reason, so a margin with no reason has no guard to belong to."""
    with pytest.raises(ValueError, match="no near_miss reason"):
        _record(near_miss={}, near_miss_margin={"det": 0.5})
    for broken in (float("nan"), float("inf"), "0.5", True):
        with pytest.raises(ValueError, match="finite number"):
            _record(near_miss={"det": "volume_ratio_below_min"}, near_miss_margin={"det": broken})


def test_reasons_carrying_margins_share_the_per_detector_other_bucket(tmp_path) -> None:
    store = _store(tmp_path)
    _stream(
        store,
        [
            ({"det": f"reason_{index}"}, {"det": 0.9})
            for index in range(NEAR_MISS_REASONS_PER_DETECTOR + 3)
        ],
    )
    (margins,) = _margins(store)
    assert len(margins["det"]) == NEAR_MISS_REASONS_PER_DETECTOR + 1
    assert margins["det"][NEAR_MISS_OTHER_REASON] == {"0.80-0.95": 3}


def test_a_frame_without_margins_leaves_the_margin_column_null_and_reads_as_empty(tmp_path) -> None:
    store = _store(tmp_path)
    _tick(store, (_record(frame_id="f0", near_miss={"det": "no_accepted_break"}),))
    assert store.runs()[0].near_miss_margin == {}  # 미계측, not "every frame was far away"
    connection = sqlite3.connect(str(tmp_path / "sd.sqlite3"))
    try:
        assert connection.execute(
            "SELECT near_miss_margin_json FROM scan_dispositions"
        ).fetchone() == (None,)
    finally:
        connection.close()


def test_a_store_written_before_the_margin_column_is_migrated_in_place(tmp_path) -> None:
    """A file written by the reason-only code (2026-09-06) has ``near_miss_json`` but no margin
    column; opening it adds the column, keeps every row, and reads the old ones as 미계측."""
    if sqlite3.sqlite_version_info < (3, 35, 0):
        pytest.skip("DROP COLUMN needs sqlite >= 3.35")
    path = tmp_path / "sd.sqlite3"
    store = SqliteScanDispositionStore(path)
    _tick(store, (_record(frame_id="f0", near_miss={"det": "a"}, near_miss_margin={"det": 0.9}),))
    store.close()
    connection = sqlite3.connect(str(path))
    try:
        connection.execute("ALTER TABLE scan_dispositions DROP COLUMN near_miss_margin_json")
        connection.commit()
    finally:
        connection.close()
    reopened = SqliteScanDispositionStore(path)
    runs = reopened.runs()
    assert len(runs) == 1 and runs[0].near_miss_margin == {}
    assert dict(runs[0].near_miss["det"]) == {"a": 1}  # the reason census survived untouched
    later = BASE + timedelta(seconds=30)
    _tick(
        reopened,
        (_record(frame_id="f1", event_time=later, observed_at=later, available_at=later,
                 near_miss={"det": "a"}, near_miss_margin={"det": 0.6}),),
    )
    assert {r: dict(b) for r, b in reopened.runs()[0].near_miss_margin["det"].items()} == {
        "a": {"0.50-0.80": 1}
    }
