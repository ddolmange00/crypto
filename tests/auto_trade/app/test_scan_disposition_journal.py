"""P2-D0: the scan lane records a COMPLETE typed denominator — one disposition per cell per frame.

The censorship this locks out: before this plane, a durable trace of a scan cell existed only if it
FIRED (``infra/scenario_store`` keeps MATERIALIZED candidates; the funnel counters name no cell), so
any threshold tuned on the record was tuned on a sample selected by outcome.

These tests assert the production paths each land in their declared disposition, that EVERY
``strategy x side`` cell of a frame is covered — including when a weapon raises, when the
materializer raises mid-weapon, and when the frame itself dies after capture — that the completeness
counts reach the report (the missing-not-at-random instrument), that the clocks are the frame's own,
that a replayed tick is idempotent, and that a sink fault cannot change a single scan decision.
"""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import replace
from datetime import timedelta

from auto_trade.app.loops.scan_loop import SCAN_SIDES, ScanPipeline
from auto_trade.app.types import TickContext
from auto_trade.storage.config import RuntimeConfig, RuntimeMode
from auto_trade.research.learn.scan_disposition import (
    CLASSIFIER_CODE_DIGEST,
    OPINION_NOT_PRODUCED_REASON,
    ScanDisposition,
    SqliteScanDispositionStore,
    arsenal_digest,
)
from auto_trade.research.learn.capture_completeness import (
    CaptureStatus,
    SqliteCaptureCompletenessManifest,
)
from auto_trade.strategies.models import Side
from auto_trade.strategies.spec import StrategyState
from tests.auto_trade.scan_fixtures import (
    BASE,
    clock,
    fake_firing_assembly,
    fake_materializing_assembly,
    fake_mixed_assembly,
    fake_source,
)


def _config():
    return RuntimeConfig(mode=RuntimeMode.SHADOW, symbols=("BTCUSDT",))


def _pipeline(store, assembly, *, scenario_store=None, capture_manifest=None):
    return ScanPipeline(
        source=fake_source(),
        assembly=assembly,
        config=_config(),
        clock=clock,
        monotonic=lambda: 0.0,
        scenario_store=scenario_store,
        scan_disposition_store=store,
        capture_manifest=capture_manifest,
    )


def _tick(tick_id: str = "t1"):
    return TickContext(tick_id=tick_id, started_monotonic=1.0, deadline_monotonic=21.0)


def _store(tmp_path, name: str = "scan_disp.sqlite3"):
    return SqliteScanDispositionStore(tmp_path / name)


def _by_cell(runs):
    return {(run.strategy_id, run.side): run for run in runs}


# ── the five dispositions, each from its real production path ──────────────────────────────────────


def test_materialized_opinion_records_a_candidate_cell(tmp_path) -> None:
    store = _store(tmp_path)
    asyncio.run(_pipeline(store, fake_materializing_assembly()).run_scan(_tick()))

    cell = _by_cell(store.runs())[("fake_strat", Side.LONG)]
    assert cell.disposition is ScanDisposition.CANDIDATE
    assert cell.reason == "scenario_materialized"
    # a candidate carries the per-frame identity a run could never represent
    assert cell.opinion_fired is True
    assert cell.first_opinion_id and cell.first_scenario_id and cell.first_input_digest
    assert cell.first_detection_count == 1
    assert cell.first_group_scores  # the opinion's own evidence-group scoring, verbatim
    assert cell.observation_count == 1


def test_materializer_defer_records_a_defer_cell(tmp_path) -> None:
    # The firing fixture's blueprint requires an anchor kind the level book never emits, so the
    # materialization boundary DEFERs (retryable) after a genuine CANDIDATE opinion.
    store = _store(tmp_path)
    asyncio.run(_pipeline(store, fake_firing_assembly()).run_scan(_tick()))

    cell = _by_cell(store.runs())[("fake_strat", Side.LONG)]
    assert cell.disposition is ScanDisposition.DEFER
    assert cell.reason == "required_anchor_missing"  # the materializer's OWN typed code
    assert cell.opinion_fired is True and cell.first_scenario_id is None


def test_unsupported_side_records_a_structural_reject_cell(tmp_path) -> None:
    # The fixture weapon supports LONG only; its SHORT cell is still recorded ("we asked and it
    # cannot trade this side" is a fact, not an absence) and is a structural REJECT, not an abstain.
    store = _store(tmp_path)
    asyncio.run(_pipeline(store, fake_materializing_assembly()).run_scan(_tick()))

    cell = _by_cell(store.runs())[("fake_strat", Side.SHORT)]
    assert cell.disposition is ScanDisposition.REJECT
    assert cell.reason == "unsupported_side"
    assert cell.opinion_fired is False and cell.first_scenario_id is None


def test_data_unusable_disqualifier_records_a_defer_cell(tmp_path) -> None:
    """A weapon whose declared field is unavailable DEFERs, it does not "abstain".

    "The bot could not judge this frame" and "the bot judged and declined" are different facts for a
    tuning denominator; the split is derived from the weapon's own requirement codes.
    """
    from auto_trade.strategies.spec import StrategyFieldRequirement

    assembly = fake_materializing_assembly()
    spec = assembly.strategy_registry.active_specs[0]
    starved = replace(
        spec,
        field_requirements=(
            StrategyFieldRequirement(
                name="basis_spread",  # a field this capture never produces
                allowed_sources=frozenset({"binance_futures_public"}),
                max_event_age_seconds=60.0,
                max_receive_age_seconds=60.0,
            ),
        ),
    )
    assembly = replace(
        assembly,
        strategy_registry=replace(assembly.strategy_registry, specs=(starved,)),
    )
    store = _store(tmp_path)
    asyncio.run(_pipeline(store, assembly).run_scan(_tick()))

    cell = _by_cell(store.runs())[("fake_strat", Side.LONG)]
    assert cell.disposition is ScanDisposition.DEFER
    assert cell.reason == "required_field_missing:basis_spread"
    assert cell.opinion_fired is False


def test_isolated_weapon_failure_records_an_error_cell(tmp_path) -> None:
    store = _store(tmp_path)
    report = asyncio.run(_pipeline(store, fake_mixed_assembly()).run_scan(_tick()))
    assert report.weapon_errors  # the isolation path really fired

    cells = _by_cell(store.runs())
    for side in SCAN_SIDES:
        cell = cells[("boom_strat", side)]
        assert cell.disposition is ScanDisposition.ERROR
        # typed, low-cardinality reason (the dedup key) + the message as diagnostic detail
        assert cell.reason == "weapon_error:RuntimeError"
        assert "synthetic weapon evaluation failure" in cell.first_detail["message"]
        assert cell.opinion_fired is False
    # the OTHER weapon still produced its own disposition (per-weapon isolation preserved)
    assert cells[("fire_strat", Side.LONG)].disposition is ScanDisposition.DEFER


class _OneSidedEvaluator:
    """Returns an opinion for LONG only — the "evaluator produced fewer opinions than sides" hole."""

    def __init__(self, inner) -> None:
        self._inner = inner

    def evaluate(self, context, *, situation_hint):
        return tuple(
            opinion
            for opinion in self._inner.evaluate(context, situation_hint=situation_hint)
            if opinion.side is Side.LONG
        )


def test_missing_opinion_is_recorded_rather_than_left_as_a_hole(tmp_path) -> None:
    store = _store(tmp_path)
    pipeline = _pipeline(store, fake_materializing_assembly())
    pipeline._evaluator = _OneSidedEvaluator(pipeline._evaluator)
    asyncio.run(pipeline.run_scan(_tick()))

    cell = _by_cell(store.runs())[("fake_strat", Side.SHORT)]
    assert cell.disposition is ScanDisposition.ERROR
    assert cell.reason == OPINION_NOT_PRODUCED_REASON


def test_a_materializer_fault_still_records_the_side_it_hit(tmp_path, monkeypatch) -> None:
    """codex S1: the LONG cell used to VANISH when materialization raised.

    The side was marked "covered" before its record was appended, so the isolation handler filled in
    only the sides it thought were outstanding — and LONG (the one that actually failed) was lost.
    """
    import auto_trade.app.loops.scan_loop as scan_module

    def _boom(*args, **kwargs):
        raise RuntimeError("synthetic materializer failure")

    monkeypatch.setattr(scan_module, "materialize_scenario", _boom)
    store = _store(tmp_path)
    asyncio.run(_pipeline(store, fake_materializing_assembly()).run_scan(_tick()))

    cells = _by_cell(store.runs())
    assert set(cells) == {("fake_strat", side) for side in SCAN_SIDES}
    assert cells[("fake_strat", Side.LONG)].reason == "weapon_error:RuntimeError"


def test_a_frame_that_dies_after_capture_still_records_its_denominator(tmp_path, monkeypatch) -> None:
    """codex S1: a level-book fault censored all 36 cells of the symbol at once.

    Once a coherent frame exists its cells were real, so the whole denominator is recorded with a
    frame-level fault — and the symbol's funnel outcome is the same error it was before.
    """
    import auto_trade.app.loops.scan_loop as scan_module

    def _boom(*args, **kwargs):
        raise RuntimeError("synthetic level book failure")

    monkeypatch.setattr(scan_module, "build_level_book", _boom)
    store = _store(tmp_path)
    assembly = fake_mixed_assembly()
    report = asyncio.run(_pipeline(store, assembly).run_scan(_tick()))

    assert report.outcomes[0].error == "RuntimeError: synthetic level book failure"
    expected = {
        (spec.strategy_id, side)
        for spec in assembly.strategy_registry.active_specs
        for side in SCAN_SIDES
    }
    cells = _by_cell(store.runs())
    assert set(cells) == expected
    for cell in cells.values():
        assert cell.disposition is ScanDisposition.ERROR
        assert cell.reason == "frame_error:RuntimeError"


# ── the denominator invariant: every cell of every frame, no holes ─────────────────────────────────


def test_every_strategy_side_cell_of_the_frame_is_covered(tmp_path) -> None:
    store = _store(tmp_path)
    assembly = fake_mixed_assembly()
    asyncio.run(_pipeline(store, assembly).run_scan(_tick()))

    expected = {
        (spec.strategy_id, side)
        for spec in assembly.strategy_registry.active_specs
        for side in SCAN_SIDES
    }
    assert {(run.strategy_id, run.side) for run in store.runs()} == expected
    # ...and the reconstruction read agrees for that exact frame instant (the denominator is not a
    # count of rows, it is a complete cell map at a point in time).
    at_frame = store.dispositions_at(BASE)
    assert {(entry.strategy_id, entry.side) for entry in at_frame.values()} == expected
    assert len(expected) == 2 * len(assembly.strategy_registry.active_specs)


def test_inactive_weapons_are_not_part_of_the_denominator(tmp_path) -> None:
    """The denominator is the ARSENAL that ran, not the roster: a disabled weapon is not a cell."""
    assembly = fake_mixed_assembly()
    specs = assembly.strategy_registry.specs
    disabled = tuple(
        replace(
            spec,
            state=StrategyState.DISABLED_MAINTENANCE,
            disabled_reason="maintenance",
        )
        if spec.strategy_id == "boom_strat"
        else spec
        for spec in specs
    )
    assembly = replace(
        assembly, strategy_registry=replace(assembly.strategy_registry, specs=disabled)
    )
    store = _store(tmp_path)
    asyncio.run(_pipeline(store, assembly).run_scan(_tick()))

    assert {run.strategy_id for run in store.runs()} == {"fire_strat"}


# ── completeness counters on the report (the MNAR instrument) ──────────────────────────────────────


def test_report_publishes_the_capture_completeness_counts(tmp_path) -> None:
    store = _store(tmp_path)
    assembly = fake_mixed_assembly()
    expected = 2 * len(assembly.strategy_registry.active_specs)
    pipeline = _pipeline(store, assembly)
    report = asyncio.run(pipeline.run_scan(_tick()))

    assert report.total_disposition_expected == expected
    assert report.total_disposition_written == expected
    assert report.total_disposition_failed == 0
    # a replayed tick (same pipeline = same capture session, same frame) writes nothing new and still
    # reports zero failures — a replay is not a loss
    replayed = asyncio.run(pipeline.run_scan(_tick("t2")))
    assert replayed.total_disposition_expected == expected
    assert replayed.total_disposition_written == 0
    assert replayed.total_disposition_failed == 0


def test_a_sink_fault_is_reported_as_failed_cells_not_silence(tmp_path) -> None:
    """Fail-soft must not mean invisible: a lost frame is published as ``disposition_failed``."""
    assembly = fake_materializing_assembly()
    report = asyncio.run(_pipeline(_RaisingStore(), assembly).run_scan(_tick()))
    expected = 2 * len(assembly.strategy_registry.active_specs)

    assert report.total_disposition_expected == expected
    assert report.total_disposition_written == 0
    assert report.total_disposition_failed == expected


def test_scan_manifest_closes_each_source_transaction_from_its_wal_receipt(tmp_path) -> None:
    store = _store(tmp_path)
    manifest = SqliteCaptureCompletenessManifest(tmp_path / "capture.sqlite3")
    asyncio.run(
        _pipeline(
            store,
            fake_materializing_assembly(),
            capture_manifest=manifest,
        ).run_scan(_tick())
    )

    results = manifest.results(
        as_of=BASE + timedelta(days=365), worker="scan", tick_id="t1"
    )
    assert len(results) == 1
    assert results[0].status is CaptureStatus.COMPLETE
    assert results[0].receipt is not None


def test_scan_deadline_skip_is_a_durable_terminal_error(tmp_path) -> None:
    store = _store(tmp_path)
    manifest = SqliteCaptureCompletenessManifest(tmp_path / "capture.sqlite3")
    pipeline = ScanPipeline(
        source=fake_source(),
        assembly=fake_materializing_assembly(),
        config=_config(),
        clock=clock,
        monotonic=lambda: 99.0,
        scan_disposition_store=store,
        capture_manifest=manifest,
    )
    report = asyncio.run(pipeline.run_scan(_tick()))
    assert report.deadline_skipped == ("BTCUSDT",)
    results = manifest.results(
        as_of=BASE + timedelta(days=365), worker="scan", tick_id="t1"
    )
    assert len(results) == 1
    assert results[0].status is CaptureStatus.ERROR
    assert results[0].missing == results[0].expected


def test_one_unbuildable_cell_costs_one_cell_not_the_frame(tmp_path) -> None:
    """quant S1: record construction is guarded PER CELL, and the shortfall is still reported.

    A single ValueError used to abort the whole frame's record list, censoring 35 healthy cells to
    punish one — and, because the sink is fail-soft, silently.
    """
    store = _store(tmp_path)
    assembly = fake_mixed_assembly()
    pipeline = _pipeline(store, assembly)
    original = pipeline._disposition_record
    expected = 2 * len(assembly.strategy_registry.active_specs)

    def _one_bad_cell(snapshot, known_at, outcome, config_digest):
        if outcome.spec.strategy_id == "fire_strat" and outcome.side is Side.SHORT:
            raise ValueError("synthetic record build failure")
        return original(snapshot, known_at, outcome, config_digest)

    pipeline._disposition_record = _one_bad_cell
    report = asyncio.run(pipeline.run_scan(_tick()))

    assert len(store.runs()) == expected - 1  # every other cell survived
    assert report.total_disposition_expected == expected
    assert report.total_disposition_written == expected - 1
    assert report.total_disposition_failed == 1  # the dropped cell is REPORTED, not hidden


def test_no_store_reports_no_capture_counts(tmp_path) -> None:
    report = asyncio.run(_pipeline(None, fake_materializing_assembly()).run_scan(_tick()))
    assert report.total_disposition_expected == 0
    assert report.total_disposition_failed == 0


# ── point-in-time clocks ──────────────────────────────────────────────────────────────────────────


def test_clocks_are_the_frames_own_and_carry_no_lookahead(tmp_path) -> None:
    store = _store(tmp_path)
    asyncio.run(_pipeline(store, fake_materializing_assembly()).run_scan(_tick()))

    for run in store.runs():
        # the coherent watermark, the capture instant, the instant the disposition was known
        assert run.first_event_time == BASE
        assert run.first_event_time <= run.first_observed_at <= run.first_available_at
        # nothing in the row may be knowable after the frame it describes
        assert run.first_available_at <= BASE
        assert run.code_digest == CLASSIFIER_CODE_DIGEST
        assert run.config_digest == _config().digest


def test_rows_are_bound_to_the_deployed_arsenal_and_capture_session(tmp_path) -> None:
    store = _store(tmp_path)
    assembly = fake_materializing_assembly()
    asyncio.run(_pipeline(store, assembly).run_scan(_tick()))

    digest = arsenal_digest(assembly.strategy_registry.active_specs)
    sessions = {run.capture_session_id for run in store.runs()}
    assert {run.arsenal_digest for run in store.runs()} == {digest}
    assert len(sessions) == 1 and sessions != {""}

    # a second process (new pipeline) is a new capture session, so its rows cannot join a run of the
    # previous one — a redeploy can change weapon LOGIC without changing any declared value.
    asyncio.run(_pipeline(store, assembly).run_scan(_tick("t2")))
    assert len({run.capture_session_id for run in store.runs()}) == 2


# ── idempotency + fail-soft ───────────────────────────────────────────────────────────────────────


def test_replayed_tick_is_idempotent(tmp_path) -> None:
    path = tmp_path / "scan_disp.sqlite3"
    store = SqliteScanDispositionStore(path)
    pipeline = _pipeline(store, fake_materializing_assembly())
    asyncio.run(pipeline.run_scan(_tick("t1")))
    asyncio.run(pipeline.run_scan(_tick("t2")))  # same clock -> same frame -> no new observation

    with sqlite3.connect(path) as connection:
        rows = connection.execute(
            "SELECT COUNT(*), SUM(observation_count) FROM scan_dispositions"
        ).fetchone()
    assert rows == (2, 2)  # one LONG + one SHORT cell, each observed exactly once


class _RaisingStore:
    def record_frame(self, *args, **kwargs):
        raise RuntimeError("disposition store unavailable")


def test_scan_survives_disposition_store_failure(tmp_path) -> None:
    """A fault in the evidence sink must not change one scan decision (record-only, fail-soft)."""
    assembly = fake_materializing_assembly()
    faulted = asyncio.run(_pipeline(_RaisingStore(), assembly).run_scan(_tick()))
    clean = asyncio.run(_pipeline(None, assembly).run_scan(_tick()))

    def _funnel(report):
        # compare the DECISION funnel only; the capture counters are the additive observation fields
        return tuple(
            replace(
                outcome,
                disposition_expected=0,
                disposition_written=0,
                disposition_failed=0,
            )
            for outcome in report.outcomes
        )

    assert faulted.symbols_scanned == 1
    assert _funnel(faulted) == _funnel(clean)


def test_a_slow_store_does_not_cost_a_symbol_its_turn(tmp_path) -> None:
    """codex S1: the durable write used to run INSIDE the per-symbol deadline gate.

    A store lock therefore delayed the symbol holding the semaphore and pushed later symbols past
    ``deadline_monotonic`` — the evidence sink could skip a symbol's scan. The write now happens once
    every symbol has finished, so a slow store cannot skip anything.
    """
    ticks = iter([0.0, 0.0, 0.0, 0.0])

    class _SlowStore:
        def __init__(self) -> None:
            self.calls = 0

        def record_frame(self, records, *, expected):
            self.calls += 1
            raise RuntimeError("slow store")  # stands in for a lock timeout

    store = _SlowStore()
    config = RuntimeConfig(mode=RuntimeMode.SHADOW, symbols=("BTCUSDT", "ETHUSDT"))
    pipeline = ScanPipeline(
        source=fake_source(),
        assembly=fake_materializing_assembly(),
        config=config,
        clock=clock,
        monotonic=lambda: next(ticks, 0.0),
        max_concurrency=1,
        scan_disposition_store=store,
    )
    report = asyncio.run(pipeline.run_scan(_tick()))

    assert report.deadline_skipped == ()  # both symbols scanned despite the failing store
    assert report.symbols_scanned == 2
    assert store.calls == 2  # one batch per scanned frame, written after the gather


# ── evidence detail: the three dominant abstention reasons must name their own particulars ─────────


def test_a_regime_blocked_cell_names_the_observed_and_allowed_regimes(tmp_path) -> None:
    """``regime_not_allowed`` alone cannot be acted on — WHICH regimes is the whole finding.

    24h live read (2026-09-03): ``first_detail_json`` was NULL on 100% of the rows whose reason was
    ``regime_not_allowed`` / ``missing_required_evidence`` / ``no_usable_detection``, so the plane
    recorded that the arsenal abstained without recording anything about what it wanted.
    """
    from auto_trade.market_data.models import MarketRegime

    assembly = fake_materializing_assembly()
    spec = assembly.strategy_registry.active_specs[0]
    blocked = replace(spec, allowed_regimes=frozenset({MarketRegime.UNKNOWN}))
    assembly = replace(
        assembly,
        strategy_registry=replace(assembly.strategy_registry, specs=(blocked,)),
    )
    store = _store(tmp_path)
    asyncio.run(_pipeline(store, assembly).run_scan(_tick()))

    cell = _by_cell(store.runs())[("fake_strat", Side.LONG)]
    assert cell.reason == "regime_not_allowed"
    assert cell.first_detail["observed_regime"] == cell.regime
    assert cell.first_detail["allowed_regimes"] == MarketRegime.UNKNOWN.value
    assert cell.regime != MarketRegime.UNKNOWN.value


def test_a_missing_evidence_cell_names_the_evidence_groups_it_lacked(tmp_path) -> None:
    """The fixture weapon trades LONG only, so its SHORT cell runs the roster and finds nothing."""
    store = _store(tmp_path)
    asyncio.run(_pipeline(store, fake_materializing_assembly()).run_scan(_tick()))

    cell = _by_cell(store.runs())[("fake_strat", Side.SHORT)]
    assert "missing_required_evidence" in cell.reasons
    assert cell.first_detail["missing_evidence_groups"]
    spec = fake_materializing_assembly().strategy_registry.active_specs[0]
    assert cell.first_detail["missing_evidence_groups"] == ",".join(
        sorted(group.value for group in spec.required_evidence)
    )


def test_a_fired_cell_carries_no_abstention_detail(tmp_path) -> None:
    """Detail describes why a cell did NOT produce a scenario; a candidate has nothing to explain."""
    store = _store(tmp_path)
    asyncio.run(_pipeline(store, fake_materializing_assembly()).run_scan(_tick()))

    cell = _by_cell(store.runs())[("fake_strat", Side.LONG)]
    assert cell.disposition is ScanDisposition.CANDIDATE
    assert dict(cell.first_detail) == {}


# ── near-miss census (2026-09-06): the guard that stopped each detector reaches the run row ────────


def test_an_abstaining_detector_names_its_guard_and_the_run_counts_it(tmp_path, monkeypatch) -> None:
    """End to end: a detector that stands down via ``primitives.abstain`` leaves its guard name on the
    opinion, the scan record carries it, and the store counts it per frame (n = frames, not 1)."""
    from auto_trade.strategies.primitives import abstain
    from tests.auto_trade.scan_fixtures import FakeFiringDetector

    monkeypatch.setattr(
        FakeFiringDetector, "evaluate", lambda self, context: abstain(context, "fixture_guard")
    )
    assembly = fake_materializing_assembly()
    detector_id = assembly.strategy_registry.active_specs[0].detector_ids[0]
    store = _store(tmp_path)
    pipeline = _pipeline(store, assembly)
    asyncio.run(pipeline.run_scan(_tick("t1")))
    asyncio.run(pipeline.run_scan(_tick("t2")))

    cells = _by_cell(store.runs())
    assert cells[("fake_strat", Side.LONG)].disposition is ScanDisposition.ABSTAIN
    # the fixture weapon trades LONG only, so its SHORT cell is a structural REJECT — the detector
    # still ran on the frame, so the guard it stopped at is evidence on that cell too
    assert cells[("fake_strat", Side.SHORT)].disposition is ScanDisposition.REJECT
    for side in (Side.LONG, Side.SHORT):
        cell = cells[("fake_strat", side)]
        assert dict(cell.near_miss[detector_id]) == {"fixture_guard": cell.observation_count}


def test_a_detector_that_stands_down_silently_is_counted_as_uninstrumented(tmp_path, monkeypatch) -> None:
    from tests.auto_trade.scan_fixtures import FakeFiringDetector

    monkeypatch.setattr(FakeFiringDetector, "evaluate", lambda self, context: None)
    assembly = fake_materializing_assembly()
    detector_id = assembly.strategy_registry.active_specs[0].detector_ids[0]
    store = _store(tmp_path)
    asyncio.run(_pipeline(store, assembly).run_scan(_tick()))
    cell = _by_cell(store.runs())[("fake_strat", Side.LONG)]
    assert dict(cell.near_miss[detector_id]) == {"uninstrumented": 1}


def test_a_threshold_guards_margin_reaches_the_run_row_as_a_bin(tmp_path, monkeypatch) -> None:
    """End to end for the margin channel (2026-09-07): a guard that states how far the frame was
    from its dial lands as a BIN counter on the run, alongside the unchanged reason counter."""
    from auto_trade.strategies.primitives import abstain

    from tests.auto_trade.scan_fixtures import FakeFiringDetector

    monkeypatch.setattr(
        FakeFiringDetector,
        "evaluate",
        lambda self, context: abstain(context, "volume_ratio_below_min", margin=0.9),
    )
    assembly = fake_materializing_assembly()
    detector_id = assembly.strategy_registry.active_specs[0].detector_ids[0]
    store = _store(tmp_path)
    pipeline = _pipeline(store, assembly)
    asyncio.run(pipeline.run_scan(_tick("t1")))
    asyncio.run(pipeline.run_scan(_tick("t2")))

    for side in (Side.LONG, Side.SHORT):
        cell = _by_cell(store.runs())[("fake_strat", side)]
        assert dict(cell.near_miss[detector_id]) == {
            "volume_ratio_below_min": cell.observation_count
        }
        assert {
            reason: dict(bins) for reason, bins in cell.near_miss_margin[detector_id].items()
        } == {"volume_ratio_below_min": {"0.80-0.95": cell.observation_count}}


def test_a_pattern_guard_reaches_the_run_row_with_no_margin_at_all(tmp_path, monkeypatch) -> None:
    """A premise guard has no dial, so the reason is recorded and the margin map stays empty —
    미계측 for that guard, never a fabricated distance."""
    from auto_trade.strategies.primitives import abstain

    from tests.auto_trade.scan_fixtures import FakeFiringDetector

    monkeypatch.setattr(
        FakeFiringDetector, "evaluate", lambda self, context: abstain(context, "no_accepted_break")
    )
    assembly = fake_materializing_assembly()
    detector_id = assembly.strategy_registry.active_specs[0].detector_ids[0]
    store = _store(tmp_path)
    asyncio.run(_pipeline(store, assembly).run_scan(_tick()))
    cell = _by_cell(store.runs())[("fake_strat", Side.LONG)]
    assert dict(cell.near_miss[detector_id]) == {"no_accepted_break": 1}
    assert cell.near_miss_margin == {}


def test_a_fired_cell_records_no_near_miss_for_the_detector_that_fired(tmp_path) -> None:
    store = _store(tmp_path)
    asyncio.run(_pipeline(store, fake_materializing_assembly()).run_scan(_tick()))
    cells = _by_cell(store.runs())
    assert cells[("fake_strat", Side.LONG)].near_miss == {}
    # the SHORT cell did not fire either, but the detector DID fire (for LONG) — nothing to explain
    assert cells[("fake_strat", Side.SHORT)].near_miss == {}
