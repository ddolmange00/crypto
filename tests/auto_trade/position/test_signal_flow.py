"""S7 — the pure half of the per-position SIGNAL FLOW plane (설계 §5, 계측 전용).

Pins what becomes a durable arrival and what does not:

* the relation is the EXISTING M6 classifier's verdict (no second classification), so SAME/OPPOSITE
  follow the position's side and the birth scenario is never an arrival;
* the two verdicts that are NOT information are dropped rather than stored — an unrelated /
  unevaluable read, and a CORRELATED read under a single-cluster map (every configured symbol maps to
  one cluster today, so it would be a tautology on 5/6 of the universe);
* point-in-time: a read that became available AFTER the frame IS recorded (a real observation) but the
  window that counts it is bounded by the frame watermark — the truncation lives in the store query,
  and this file pins the recorder side of the contract;
* every row carries a FINITE ``expires_at`` (arrival + the charter window), which is what makes the
  co-shipped reaper able to bound the table at all;
* the window itself is charter-owned (``thesis TF × 20 bars``), and no charter means no plane.
"""

from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.position.charter import (
    CharterBook,
    resolve_management_charter,
    signal_window_seconds,
)
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.position.secondary import FreshScenarioRead, SecondaryRelation
from auto_trade.position.signal_flow import (
    SignalArrival,
    SignalFlowCensus,
    cluster_map_degenerate,
    signal_arrivals,
)
from auto_trade.setup.models import ExitStyle, ManagementCharterSpec, ThesisKind
from auto_trade.strategies.models import Side

NOW = datetime(2026, 7, 27, 12, 0, tzinfo=timezone.utc)
WINDOW = 3600.0
#: A real (non-degenerate) map, so CORRELATED is a measurement rather than a tautology.
CLUSTERS = {"BTCUSDT": "majors", "ETHUSDT": "majors", "XRPUSDT": "alts"}
#: Production's map today: one cluster for every symbol (``app/bootstrap.py`` ``_correlation_clusters``).
DEGENERATE_CLUSTERS = {"BTCUSDT": "crypto-majors", "ETHUSDT": "crypto-majors"}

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


def _position(*, side: Side = Side.LONG) -> PositionSnapshot:
    return PositionSnapshot(
        position_id="pos-1",
        position_version=3,
        symbol="BTCUSDT",
        side=side,
        entry_price=100.0,
        open_quantity=1.0,
        scenario_id="scenario-birth",
        leg_id="leg-1",
        current_stop=96.0 if side is Side.LONG else 104.0,
    )


def _frame(*, side: Side = Side.LONG, observed_at: datetime = NOW) -> ManageFrame:
    return ManageFrame(
        frame_id="frame-1",
        observed_at=observed_at,
        mark_price=101.0,
        kill_exit_required=False,
        protected_quantity=1.0,
        position=_position(side=side),
    )


def _read(
    *,
    scenario_id: str = "scenario-fresh",
    symbol: str = "BTCUSDT",
    side: Side = Side.LONG,
    available_at: datetime = NOW - timedelta(seconds=30),
    evidence_digest: str = "digest-fresh",
    strategy_id: str = "A_pullback_swing",
) -> FreshScenarioRead:
    return FreshScenarioRead(
        scenario_id=scenario_id,
        strategy_id=strategy_id,
        symbol=symbol,
        side=side,
        available_at=available_at,
        entry_band=(99.0, 100.5),
        # The boundary sits on the LOSS side of the band, which mirrors per side.
        invalidation_price=96.5 if side is Side.LONG else 103.0,
        evidence_digest=evidence_digest,
        target_near_edge=104.0 if side is Side.LONG else 95.0,
    )


def _charter(*, thesis_timeframe: str = "5m"):
    spec = ManagementCharterSpec(
        thesis_kind=ThesisKind.CONTINUATION,
        exit_style=ExitStyle.SWING,
        kind_giveback_mult=1.4,
        add_units=3,
        add_size_ratios=(1.0, 0.5, 0.25),
        thesis_timeframe=thesis_timeframe,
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


# ── the window is charter-owned ───────────────────────────────────────────────────────────────────


def test_the_window_is_twenty_thesis_bars() -> None:
    # 5m thesis -> 20 bars = 100 minutes; 1h thesis -> 20 hours. The SAME bar count means a different
    # wall duration per weapon, which is the whole point (§5.3).
    assert signal_window_seconds(_charter(thesis_timeframe="5m")) == 20 * 300
    assert signal_window_seconds(_charter(thesis_timeframe="1h")) == 20 * 3600


def test_no_charter_means_no_window_and_therefore_no_plane() -> None:
    assert signal_window_seconds(None) is None


def test_an_unknown_stored_timeframe_degrades_instead_of_raising() -> None:
    # A tampered / future-schema document must not be able to abort a protective tick from an
    # observation plane's window resolution.
    corrupt = dataclasses.replace(_charter(), thesis_timeframe="7m")
    assert signal_window_seconds(corrupt) is None


# ── which reads become arrivals ───────────────────────────────────────────────────────────────────


def test_a_same_side_fresh_scenario_is_a_same_arrival() -> None:
    (arrival,) = signal_arrivals(
        _frame(), [_read()], correlation_clusters=CLUSTERS, window_seconds=WINDOW
    )

    assert arrival.relation is SecondaryRelation.SAME
    assert arrival.position_id == "pos-1"
    assert arrival.evidence_digest == "digest-fresh"
    assert arrival.strategy_id == "A_pullback_swing"
    assert arrival.observed_at == NOW
    assert arrival.available_at == NOW - timedelta(seconds=30)


def test_an_opposite_side_scenario_is_recorded_instead_of_discarded() -> None:
    # The M6 lane computes this verdict and throws it away (§5.1 갭 2). The whole point of the plane.
    (arrival,) = signal_arrivals(
        _frame(),
        [_read(side=Side.SHORT)],
        correlation_clusters=CLUSTERS,
        window_seconds=WINDOW,
    )

    assert arrival.relation is SecondaryRelation.OPPOSITE


def test_the_positions_own_birth_scenario_is_not_an_arrival() -> None:
    assert (
        signal_arrivals(
            _frame(),
            [_read(scenario_id="scenario-birth")],
            correlation_clusters=CLUSTERS,
            window_seconds=WINDOW,
        )
        == ()
    )


def test_an_unrelated_symbol_produces_no_row() -> None:
    # relation None = unrelated/unevaluable. One row per unrelated market per position per tick is the
    # unbounded-growth class the co-shipped reaper exists to prevent.
    assert (
        signal_arrivals(
            _frame(),
            [_read(symbol="XRPUSDT")],
            correlation_clusters=CLUSTERS,
            window_seconds=WINDOW,
        )
        == ()
    )


def test_an_unmapped_symbol_is_never_promoted_to_correlated() -> None:
    assert (
        signal_arrivals(
            _frame(),
            [_read(symbol="DOGEUSDT")],
            correlation_clusters=CLUSTERS,
            window_seconds=WINDOW,
        )
        == ()
    )


def test_a_correlated_read_is_recorded_under_a_real_cluster_map() -> None:
    (arrival,) = signal_arrivals(
        _frame(),
        [_read(symbol="ETHUSDT")],
        correlation_clusters=CLUSTERS,
        window_seconds=WINDOW,
    )

    assert arrival.relation is SecondaryRelation.CORRELATED
    assert arrival.symbol == "ETHUSDT"


def test_a_correlated_read_is_dropped_under_todays_degenerate_map() -> None:
    # Production maps every symbol to one cluster, so "correlated" carries no information (§5.4-④).
    assert cluster_map_degenerate(DEGENERATE_CLUSTERS)
    assert (
        signal_arrivals(
            _frame(),
            [_read(symbol="ETHUSDT")],
            correlation_clusters=DEGENERATE_CLUSTERS,
            window_seconds=WINDOW,
        )
        == ()
    )
    # ...while the same-symbol relations are unaffected by the map's degeneracy.
    assert len(
        signal_arrivals(
            _frame(),
            [_read(), _read(side=Side.SHORT, evidence_digest="digest-2")],
            correlation_clusters=DEGENERATE_CLUSTERS,
            window_seconds=WINDOW,
        )
    ) == 2


def test_an_empty_cluster_map_is_degenerate() -> None:
    assert cluster_map_degenerate({})


# ── window + point-in-time ────────────────────────────────────────────────────────────────────────


def test_an_arrival_older_than_the_window_is_not_recorded() -> None:
    # The reaper would delete it on its next pass, so writing it is churn.
    stale = _read(available_at=NOW - timedelta(seconds=WINDOW + 1))
    assert (
        signal_arrivals(
            _frame(), [stale], correlation_clusters=CLUSTERS, window_seconds=WINDOW
        )
        == ()
    )


def test_an_arrival_exactly_at_the_window_edge_is_recorded() -> None:
    edge = _read(available_at=NOW - timedelta(seconds=WINDOW))
    assert len(
        signal_arrivals(
            _frame(), [edge], correlation_clusters=CLUSTERS, window_seconds=WINDOW
        )
    ) == 1


def test_a_read_available_after_the_frame_is_recorded_not_dropped() -> None:
    # It is a real observation; the window QUERY (store) is what keeps it out of the frame it postdates.
    future = _read(available_at=NOW + timedelta(seconds=5))
    (arrival,) = signal_arrivals(
        _frame(), [future], correlation_clusters=CLUSTERS, window_seconds=WINDOW
    )

    assert arrival.available_at > arrival.observed_at


def test_every_row_carries_a_finite_expiry_from_its_own_arrival() -> None:
    (arrival,) = signal_arrivals(
        _frame(), [_read()], correlation_clusters=CLUSTERS, window_seconds=WINDOW
    )

    assert arrival.expires_at == arrival.available_at + timedelta(seconds=WINDOW)


def test_a_non_positive_window_is_refused() -> None:
    for bad in (0.0, -1.0, float("nan")):
        with pytest.raises(ValueError, match="window_seconds"):
            signal_arrivals(
                _frame(), [_read()], correlation_clusters=CLUSTERS, window_seconds=bad
            )


# ── record + census contracts ─────────────────────────────────────────────────────────────────────


def test_an_arrival_requires_aware_clocks() -> None:
    (arrival,) = signal_arrivals(
        _frame(), [_read()], correlation_clusters=CLUSTERS, window_seconds=WINDOW
    )

    with pytest.raises(ValueError, match="available_at"):
        dataclasses.replace(arrival, available_at=NOW.replace(tzinfo=None))
    with pytest.raises(ValueError, match="expires_at"):
        dataclasses.replace(arrival, expires_at=arrival.available_at)


def test_a_census_cannot_claim_more_weapons_than_arrivals() -> None:
    # Arithmetically impossible (a distinct-value count over the same rows), so it can only come from a
    # corrupted row — refuse it rather than journal it.
    with pytest.raises(ValueError, match="distinct weapons"):
        SignalFlowCensus(
            as_of=NOW,
            window_seconds=WINDOW,
            same_count=1,
            same_weapons=2,
            opposite_count=0,
            opposite_weapons=0,
        )


def test_a_census_window_start_is_derived_from_its_own_horizon() -> None:
    census = SignalFlowCensus(
        as_of=NOW,
        window_seconds=WINDOW,
        same_count=3,
        same_weapons=2,
        opposite_count=1,
        opposite_weapons=1,
    )

    assert census.window_start == NOW - timedelta(seconds=WINDOW)


def test_the_arrival_record_is_frozen() -> None:
    (arrival,) = signal_arrivals(
        _frame(), [_read()], correlation_clusters=CLUSTERS, window_seconds=WINDOW
    )
    assert isinstance(arrival, SignalArrival)
    with pytest.raises(dataclasses.FrozenInstanceError):
        arrival.relation = SecondaryRelation.OPPOSITE  # type: ignore[misc]
