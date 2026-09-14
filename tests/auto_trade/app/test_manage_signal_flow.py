"""S7 — the app lane's SignalFlow wiring: recorded from the M6 reads, and reaped by a live caller.

Three things a store-level test cannot prove:

* the plane is fed by the SAME ``secondary_reads`` projection the M6 lane elects from, and its census
  comes back point-in-time at the frame watermark;
* it is CHARTER-GATED (no charter owns no window -> no rows, no census keys) and FAIL-SOFT (a store
  fault degrades to "no census", never to a broken protective tick);
* the reaper has a live CALLER (§3-O①: a producer with no consumer is not wired). The calibration tick
  is that caller, on the same 300s cadence as the dead-scenario sweep.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from auto_trade.app.manage_execution import ManageExecutionPipeline
from auto_trade.app.ticks import RuntimeTicks
from auto_trade.storage.effect_store import SqliteEffectStore
from auto_trade.position.charter import CharterBook, resolve_management_charter
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.position.secondary import FreshScenarioRead
from auto_trade.position.signal_flow import SignalFlowCensus
from auto_trade.setup.models import ExitStyle, ManagementCharterSpec, ThesisKind
from auto_trade.strategies.models import Side

NOW = datetime(2026, 7, 27, 12, 0, tzinfo=timezone.utc)
CLUSTERS = {"BTCUSDT": "crypto-majors", "ETHUSDT": "crypto-majors"}

_BOOK = CharterBook(
    proof_r=0.5,
    giveback_cap_r=0.5,
    be_earn_r=1.0,
    min_bars_before_breakeven=3,
    noise_floor_atr_mult=0.5,
    noise_floor_fee_mult=1.0 / 0.33,
    round_trip_cost_fraction=0.0012,
    manage_timeframe_seconds=180,
)


def _charter():
    spec = ManagementCharterSpec(
        thesis_kind=ThesisKind.CONTINUATION,
        exit_style=ExitStyle.SWING,
        kind_giveback_mult=1.4,
        add_units=3,
        add_size_ratios=(1.0, 0.5, 0.25),
        thesis_timeframe="5m",
        thesis_atr=2.5,
        atr_period=14,
        birth_regime="trend",
        max_holding_seconds=14400,
    )
    charter = resolve_management_charter(
        spec, _BOOK, entry_price=100.0, stop_distance=5.0, invalidation_boundary=95.0
    )
    assert charter is not None
    return charter


def _frame(*, charter=None) -> ManageFrame:
    return ManageFrame(
        frame_id="frame-1",
        observed_at=NOW,
        mark_price=101.0,
        kill_exit_required=False,
        protected_quantity=1.0,
        position=PositionSnapshot(
            position_id="scenario-1:leg1:BTCUSDT:long",
            position_version=3,
            symbol="BTCUSDT",
            side=Side.LONG,
            entry_price=100.0,
            open_quantity=1.0,
            scenario_id="scenario-birth",
            leg_id="leg1",
            current_stop=96.0,
            charter=charter,
        ),
    )


def _read(
    *,
    scenario_id="scenario-fresh",
    digest="digest-1",
    side=Side.LONG,
    strategy_id="A_pullback_swing",
    available_at=NOW - timedelta(seconds=30),
) -> FreshScenarioRead:
    return FreshScenarioRead(
        scenario_id=scenario_id,
        strategy_id=strategy_id,
        symbol="BTCUSDT",
        side=side,
        available_at=available_at,
        entry_band=(99.0, 100.5),
        invalidation_price=96.5 if side is Side.LONG else 103.0,
        evidence_digest=digest,
        target_near_edge=104.0 if side is Side.LONG else 95.0,
    )


def _lane(store):
    """The pipeline attributes ``_record_signal_flow`` actually reads (nothing else is needed)."""
    return SimpleNamespace(_effect_store=store, _correlation_clusters=CLUSTERS)


def _record(store, frame, reads):
    """Record the arrivals (write half) and read the census back (read half) — the two tick calls.

    In the live tick these sit on OPPOSITE sides of ``_execute_plan`` (the write must not precede a
    risk-reducing action), which is exactly why they are separate methods; calling them in sequence here
    asserts the pair's contract without re-asserting the ordering (that is pinned by
    ``test_the_write_half_never_runs_before_execution``).
    """
    lane = _lane(store)
    ManageExecutionPipeline._record_signal_arrivals(lane, frame, reads)
    return ManageExecutionPipeline._signal_flow_census(lane, frame)


def test_the_lane_records_both_relations_and_reads_the_census_back(tmp_path) -> None:
    store = SqliteEffectStore(tmp_path / "flow.sqlite3", shadow_fee_rate=0.0)

    census = _record(
        store,
        _frame(charter=_charter()),
        [
            _read(),
            _read(scenario_id="scenario-2", digest="digest-2", strategy_id="L1_fvg_reclaim_day"),
            _read(
                scenario_id="scenario-3",
                digest="digest-3",
                side=Side.SHORT,
                strategy_id="A6_breakdown_short_swing",
            ),
        ],
    )

    assert census is not None
    assert (census.same_count, census.same_weapons) == (2, 2)
    assert (census.opposite_count, census.opposite_weapons) == (1, 1)
    # The window is the charter's (5m thesis x 20 bars), not a wall constant.
    assert census.window_seconds == 20 * 300
    assert census.as_of == NOW


def test_a_position_without_a_charter_records_nothing(tmp_path) -> None:
    # Nothing owns the window (§5.3), so the plane abstains — the same cohort every charter consumer
    # falls back to the book for, and visible in the journal (no signal keys where there is no
    # charter_digest).
    store = SqliteEffectStore(tmp_path / "no-charter.sqlite3", shadow_fee_rate=0.0)

    assert _record(store, _frame(), [_read()]) is None
    assert (
        store.signal_flow_census(
            "scenario-1:leg1:BTCUSDT:long", as_of=NOW, window_seconds=3600.0
        ).same_count
        == 0
    )


def test_the_birth_scenario_is_not_recorded_as_its_own_signal(tmp_path) -> None:
    store = SqliteEffectStore(tmp_path / "birth.sqlite3", shadow_fee_rate=0.0)

    census = _record(
        store, _frame(charter=_charter()), [_read(scenario_id="scenario-birth")]
    )

    assert census is not None
    assert census.same_count == 0


def test_a_read_that_postdates_the_frame_is_not_counted_in_it(tmp_path) -> None:
    store = SqliteEffectStore(tmp_path / "pit.sqlite3", shadow_fee_rate=0.0)

    census = _record(
        store,
        _frame(charter=_charter()),
        [_read(available_at=NOW + timedelta(seconds=5))],
    )

    assert census is not None
    assert census.same_count == 0


def test_a_write_fault_degrades_instead_of_breaking_the_tick() -> None:
    class _Broken:
        def record_signal_arrivals(self, arrivals):
            raise RuntimeError("database is locked")

    assert (
        ManageExecutionPipeline._record_signal_arrivals(
            _lane(_Broken()), _frame(charter=_charter()), [_read()]
        )
        == 0
    )


def test_a_census_read_fault_degrades_to_no_census() -> None:
    class _Broken:
        def signal_flow_census(self, position_id, *, as_of, window_seconds, regime=None):
            raise RuntimeError("database is locked")

    assert (
        ManageExecutionPipeline._signal_flow_census(
            _lane(_Broken()), _frame(charter=_charter())
        )
        is None
    )


def test_the_write_half_never_runs_before_execution() -> None:
    # ORDERING lock (S0 — 측정은 실행 앞을 막지 않는다): the arrivals write is the only write this lane
    # adds to the runtime DB, and contention on that DB's write lock is a measured live failure mode
    # (2026-07-25 database-is-locked). A future edit that hoists it in front of ``_execute_plan`` — where
    # a busy lock could delay a risk-REDUCING action — must fail here.
    import inspect

    body = inspect.getsource(ManageExecutionPipeline._manage_position)
    assert body.index("_execute_plan(") < body.index("_record_signal_arrivals(")
    # ...and the census READ (lock-free in WAL) is what feeds the decision row, before it is journalled.
    assert body.index("_signal_flow_census(") < body.index("_record_decision(")


def test_repeated_ticks_on_one_frame_do_not_inflate_the_census(tmp_path) -> None:
    # Manage runs every ~5s against a ~30s scan window, so the SAME reads arrive many times per frame.
    store = SqliteEffectStore(tmp_path / "repeat.sqlite3", shadow_fee_rate=0.0)
    frame = _frame(charter=_charter())

    for _ in range(6):
        census = _record(store, frame, [_read()])

    assert census is not None
    assert census.same_count == 1


def test_the_calibration_tick_reaps_the_arrival_plane() -> None:
    # Consumer wiring (§3-O①): the reaper must have a live caller, or the table grows unbounded exactly
    # as ``scenarios`` did before its Layer-0 sweep.
    calls: list[datetime] = []
    orphan_sweeps: list[bool] = []

    class _EffectStore:
        def terminalize_settled_orders(self):
            return 0

        def terminalize_orphaned_management_exits(self):
            orphan_sweeps.append(True)
            return 0

        def open_position_scenario_ids(self):
            return frozenset()

        def reap_signal_arrivals(self, now):
            calls.append(now)
            return 3

    class _ScenarioStore:
        def reap_dead_scenarios(self, now, *, protected_scenario_ids, max_delete):
            return 0

        def reap_hypothesis_sets(self, now):
            return 0

    class _CalibrationStore:
        def refresh_from_shadow_fills(self, reader, *, as_of):
            return None

    lane = SimpleNamespace(
        _calibration_store=_CalibrationStore(),
        _shadow_fill_reader=object(),
        _effect_store=_EffectStore(),
        _scenario_store=_ScenarioStore(),
    )

    RuntimeTicks._run_calibration_sync(lane, NOW)

    assert calls == [NOW]
    assert orphan_sweeps == [True]


# ─────────────────────────── S8 — the excess read (λ̂ expectation judge) ───────────────────────────


def _census(*, same=(3, 2), opposite=(3, 2), window_seconds=600.0) -> SignalFlowCensus:
    return SignalFlowCensus(
        as_of=NOW,
        window_seconds=window_seconds,
        same_count=same[0],
        same_weapons=same[1],
        opposite_count=opposite[0],
        opposite_weapons=opposite[1],
    )


class _SideStore:
    """λ̂ differs per side — the fixture that DISTINGUISHES the per-side axis from a shared one."""

    def __init__(self, rates, observation_count=10.0):
        self.rates = rates
        self.observation_count = observation_count
        self.calls: list[tuple] = []

    def baseline_arrival_rate(
        self, *, symbol, side, regime, window_start, window_end, include_peers=True
    ):
        assert include_peers is False  # S8 reads only the OWN cell — the peer scan is skipped
        self.calls.append((side, window_start, window_end))
        return SimpleNamespace(
            rate_per_observation=self.rates[side],
            observation_count=self.observation_count,
        )


def _excess_lane(store, *, hours=24.0):
    return SimpleNamespace(
        _scan_disposition_store=store, _signal_baseline_window_hours=hours
    )


def test_each_direction_is_judged_against_its_own_sides_baseline() -> None:
    # 자가캐치 lock (S8): OPPOSITE arrivals are the OPPOSITE side's engines firing — a different
    # process. LONG λ̂ high (expected 10 > count 3 -> no excess), SHORT λ̂ low (expected 1 < count 3
    # -> excess). A shared-baseline regression makes both verdicts equal and fails here.
    store = _SideStore({Side.LONG: 1.0, Side.SHORT: 0.1})

    excess = ManageExecutionPipeline._signal_flow_excess_read(
        _excess_lane(store), _frame(charter=_charter()), _census(), "trend"
    )

    assert (excess.same_excess, excess.opposite_excess) == (False, True)
    # The judged expectations are carried on the verdict (journal durability).
    assert (excess.expected_same, excess.expected_opposite) == (10.0, 1.0)
    # The axes themselves: per side, one DISJOINT baseline query (ending where the arrival window
    # BEGINS — a baseline overlapping the window under test would be dragged toward the very rate
    # it judges) and one arrivals-window exposure query.
    census = _census()
    assert store.calls == [
        (Side.LONG, census.window_start - timedelta(hours=24), census.window_start),
        (Side.LONG, census.window_start, NOW),
        (Side.SHORT, census.window_start - timedelta(hours=24), census.window_start),
        (Side.SHORT, census.window_start, NOW),
    ]


def test_an_unmeasurable_baseline_abstains_per_side_not_globally() -> None:
    # Independent missingness: LONG λ̂ unmeasurable (<1.0-observation gate upstream -> rate None)
    # must NOT poison the SHORT verdict — and must not issue the arrivals-window query either.
    store = _SideStore({Side.LONG: None, Side.SHORT: 0.1})

    excess = ManageExecutionPipeline._signal_flow_excess_read(
        _excess_lane(store), _frame(charter=_charter()), _census(), "trend"
    )

    assert (excess.same_excess, excess.opposite_excess) == (None, True)
    assert [side for side, *_ in store.calls] == [Side.LONG, Side.SHORT, Side.SHORT]


def test_a_store_fault_degrades_to_no_judgment() -> None:
    class _Broken:
        def baseline_arrival_rate(self, **kwargs):
            raise RuntimeError("database is locked")

    excess = ManageExecutionPipeline._signal_flow_excess_read(
        _excess_lane(_Broken()), _frame(charter=_charter()), _census(), "trend"
    )

    assert (excess.same_excess, excess.opposite_excess) == (None, None)


def test_no_regime_means_no_baseline_query_at_all() -> None:
    # λ̂ is a (symbol, side, regime) cell rate — without the regime key the cell does not exist,
    # and the read must abstain BEFORE touching the store (no mis-keyed query).
    store = _SideStore({Side.LONG: 1.0, Side.SHORT: 1.0})

    excess = ManageExecutionPipeline._signal_flow_excess_read(
        _excess_lane(store), _frame(charter=_charter()), _census(), None
    )

    assert (excess.same_excess, excess.opposite_excess) == (None, None)
    assert store.calls == []


def test_a_zero_measured_rate_abstains_instead_of_igniting() -> None:
    # 3채널 검수 S1 (live-확증: 6/20 cells at λ̂=0, all short x trend): a confidently-measured ZERO
    # base rate makes strict-> vacuous — count 1 would "exceed" no evidence. Zero rate -> abstain,
    # exactly like an unmeasurable one.
    store = _SideStore({Side.LONG: 1.0, Side.SHORT: 0.0})

    excess = ManageExecutionPipeline._signal_flow_excess_read(
        _excess_lane(store), _frame(charter=_charter()), _census(), "trend"
    )

    assert (excess.same_excess, excess.opposite_excess) == (False, None)


def test_a_crumb_exposure_window_abstains() -> None:
    # 검수 S1: a regime that just began has ~zero conditioned observations in the arrival window ->
    # expected = λ̂ x ~0 -> the vacuous excess would reopen. The store's own whole-observation gate
    # applies to the exposure term too.
    store = _SideStore({Side.LONG: 0.5, Side.SHORT: 0.5}, observation_count=0.4)

    excess = ManageExecutionPipeline._signal_flow_excess_read(
        _excess_lane(store), _frame(charter=_charter()), _census(), "trend"
    )

    assert (excess.same_excess, excess.opposite_excess) == (None, None)


def test_arrivals_are_stamped_with_their_own_mint_regime_not_the_ticks(tmp_path) -> None:
    # quant REFUTE S2-1 lock: the stamp must be the candidate's OWN mint regime — a recording-tick
    # stamp let the birth-tick backfill (watermark=-inf, whole window) retro-label every standing
    # arrival with one regime and over-fire the excess right after a flip.
    from auto_trade.position.signal_flow import signal_arrivals

    frame = _frame(charter=_charter())
    arrivals = signal_arrivals(
        frame,
        [_read(), _read(scenario_id="s2", digest="d2", strategy_id="L1_fvg_reclaim_day")],
        correlation_clusters=CLUSTERS,
        window_seconds=600.0,
    )
    # _read() carries no regime (legacy projection) -> stamped None, honest missing.
    assert all(arrival.regime is None for arrival in arrivals)

    import dataclasses as _dc

    labelled = [_dc.replace(_read(), regime="trend")]
    stamped = signal_arrivals(
        frame, labelled, correlation_clusters=CLUSTERS, window_seconds=600.0
    )
    assert [arrival.regime for arrival in stamped] == ["trend"]


def test_unlabeled_rows_in_window_make_the_excess_abstain() -> None:
    # quant REFUTE S2-2 lock: incomplete conditioned counts must never read as a measured False —
    # abstain (결측=판정 없음) while any unlabeled row sits in the window.
    store = _SideStore({Side.LONG: 1.0, Side.SHORT: 0.1})
    census = _census()
    census = type(census)(**{**census.__dict__, "unlabeled_count": 3})

    excess = ManageExecutionPipeline._signal_flow_excess_read(
        _excess_lane(store), _frame(charter=_charter()), census, "trend"
    )

    assert (excess.same_excess, excess.opposite_excess) == (None, None)
    assert store.calls == []  # abstains BEFORE spending the baseline queries
