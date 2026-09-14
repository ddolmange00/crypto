"""42i-h flow reader: pure rolling-stat derivations + min-n gate + reader->detector integration.

The pure derivations are locked against hand calculations (z / percentile / run / return), the min-n
gate is proven to abstain a thin history (no fabricated z), the lookahead ordering is proven (baseline
excludes the current anchor), and one end-to-end craft shows a sufficient history's FlowReads actually
fires the ADVERSE detector for a LONG — while a thin real-store history yields all-None reads that make
both P2 detectors abstain (정직한 점진 활성).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.app.flow_reader import (
    FlowObservationConfig,
    FlowObservationReader,
    funding_percentile,
    rolling_delta_z,
    rolling_ratio_z,
    signed_run,
    windowed_return,
)
from auto_trade.storage.flow_observations import SqliteFlowObservationStore
from auto_trade.storage.flow_observations import FlowObservationWindow
from auto_trade.position.flow_facts import (
    AdverseFlowConfig,
    ReversalConfig,
    classify_adverse_situation,
    classify_reversal_situation,
)
from auto_trade.position.models import Situation
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.market_data.robust_stats import percentile_rank
from auto_trade.strategies.models import Side

NOW = datetime(2026, 7, 19, 12, 0, tzinfo=timezone.utc)


def _long_frame() -> ManageFrame:
    position = PositionSnapshot(
        position_id="pos-1",
        position_version=1,
        symbol="BTCUSDT",
        side=Side.LONG,
        entry_price=100.0,
        open_quantity=1.0,
        scenario_id="s-1",
        leg_id="l-1",
    )
    return ManageFrame(
        frame_id="f-1",
        observed_at=NOW,
        mark_price=100.0,
        kill_exit_required=False,
        protected_quantity=1.0,
        position=position,
    )


class _FakeStore:
    """Returns fixed sample lists regardless of the window bounds (drives the pure pipeline)."""

    def __init__(self, *, oi_price=(), taker=(), funding=()) -> None:
        self._oi_price = list(oi_price)
        self._oi = [(epoch, oi) for epoch, oi, _ in self._oi_price if oi is not None]
        self._mark = [(epoch, mark) for epoch, _, mark in self._oi_price if mark is not None]
        self._taker = list(taker)
        self._funding = list(funding)
        self.snapshot_reads = 0

    def read_window_snapshot(self, symbol, *, oi_since, taker_since, funding_since, as_of):
        self.snapshot_reads += 1
        return FlowObservationWindow(
            oi=tuple(self._oi),
            mark=tuple(self._mark),
            taker=tuple(self._taker),
            funding=tuple(self._funding),
            funding_current_event_time=(self._funding[-1][0] if self._funding else None),
        )

    def oi_price_samples(self, symbol, since, as_of):
        return list(self._oi_price)

    def taker_buckets(self, symbol, since, as_of):
        return list(self._taker)

    def funding_settlements(self, symbol, since, as_of):
        return list(self._funding)


# ----------------------------------------------------------------- pure stats


def test_percentile_rank_hand_calculation() -> None:
    assert percentile_rank([0.0, 1.0, 2.0, 3.0], 2.0) == pytest.approx(0.75)
    assert percentile_rank([0.01, 0.02, 0.05], 0.05) == pytest.approx(1.0)  # funding at the top
    assert percentile_rank([], 1.0) is None
    assert percentile_rank([1.0], float("nan")) is None


def test_signed_run_counts_consecutive_same_side_and_caps() -> None:
    # newest bucket 0.7 < 1 -> selling; consecutive sell run 0.7,0.8,0.9 then 1.2 breaks -> -3.
    assert signed_run([(0.0, 1.2), (1.0, 0.9), (2.0, 0.8), (3.0, 0.7)], 12) == -3
    # newest 1.2 > 1 -> buying; 1.2,1.1 then 0.8 breaks -> +2.
    assert signed_run([(0.0, 0.8), (1.0, 1.1), (2.0, 1.2)], 12) == 2
    # cap at max_bars.
    assert signed_run([(0.0, 0.9), (1.0, 0.8), (2.0, 0.7), (3.0, 0.6)], 2) == -2
    # exactly balanced terminates the run.
    assert signed_run([(0.0, 0.9), (1.0, 1.0)], 12) == 0
    assert signed_run([], 12) is None


def test_windowed_return_and_gap_guard() -> None:
    samples = [(0.0, 100.0), (60.0, 110.0)]
    assert windowed_return(samples, 60.0, 60.0, 5.0) == pytest.approx(0.1)
    # a gap around the 1h-ago point (nearest partner far too old) abstains rather than spanning it.
    gapped = [(0.0, 100.0), (200.0, 110.0)]
    assert windowed_return(gapped, 200.0, 60.0, 5.0) is None


def test_rolling_delta_z_excludes_current_anchor_and_matches_hand_calc() -> None:
    # OI: flat-ish baseline deltas [+1,-1,+1,-1] then a -20 current outlier at t=300.
    oi = [
        (0.0, 100.0),
        (60.0, 101.0),
        (120.0, 100.0),
        (180.0, 101.0),
        (240.0, 100.0),
        (300.0, 80.0),
    ]
    z = rolling_delta_z(oi, 300.0, 60.0, 5.0, 600.0, 4)
    # median([1,-1,1,-1]) = 0, MAD = 1 -> z = -20 / (1 * 1.4826) = -13.489.
    assert z == pytest.approx(-20.0 / 1.4826, abs=1e-6)
    # below min-n the gate abstains (only 3 baseline deltas available for min_samples=4).
    assert rolling_delta_z(oi[:4] + [oi[5]], 300.0, 60.0, 5.0, 600.0, 4) is None


def test_rolling_ratio_z_hand_calc_and_min_n() -> None:
    buckets = [(0.0, 1.1), (1.0, 0.9), (2.0, 0.8), (3.0, 0.7), (4.0, 0.5)]
    z = rolling_ratio_z(buckets, 4)
    # baseline [1.1,0.9,0.8,0.7]: median 0.85; abs devs sorted [0.05,0.05,0.15,0.25] -> MAD 0.10;
    # z = (0.5-0.85)/(0.10*1.4826) = -2.3607.
    assert z == pytest.approx((0.5 - 0.85) / (0.10 * 1.4826), abs=1e-6)
    assert rolling_ratio_z(buckets, 20) is None  # min-n gate


def test_funding_percentile_min_n_gate() -> None:
    settlements = [(0.0, 0.01), (1.0, 0.02), (2.0, 0.05)]
    assert funding_percentile(settlements, 3) == pytest.approx(1.0)
    assert funding_percentile(settlements, 4) is None  # < min-n


# ----------------------------------------------------------------- reader -> detector


def test_reader_assembles_firing_flowreads_and_adverse_detector_fires() -> None:
    oi_price = [
        (0.0, 100.0, 200.0),
        (60.0, 101.0, 200.0),
        (120.0, 100.0, 200.0),
        (180.0, 101.0, 200.0),
        (240.0, 100.0, 200.0),
        (300.0, 80.0, 190.0),  # OI unwinds and price falls (adverse for a LONG)
    ]
    taker = [(0.0, 1.1), (60.0, 0.9), (120.0, 0.8), (180.0, 0.7), (240.0, 0.5)]
    store = _FakeStore(oi_price=oi_price, taker=taker, funding=[])
    config = FlowObservationConfig(
        oi_return_lookback_sec=60.0,
        oi_z_window_sec=600.0,
        oi_min_samples=4,
        price_return_lookback_sec=60.0,
        lookback_tolerance_sec=5.0,
        taker_z_window_sec=600.0,
        taker_min_samples=4,
    )
    reader = FlowObservationReader(store, config)
    as_of = datetime.fromtimestamp(300.0, tz=timezone.utc)

    reads = reader.read("BTCUSDT", as_of)
    assert store.snapshot_reads == 1
    assert reads.oi_delta_z == pytest.approx(-20.0 / 1.4826, abs=1e-6)  # <= -2.5
    assert reads.price_change_frac == pytest.approx(-0.05)  # adverse for LONG
    assert reads.taker_ratio_run_signed == -4  # >= 3 selling bars
    assert reads.taker_ratio_z == pytest.approx((0.5 - 0.85) / (0.10 * 1.4826), abs=1e-6)  # <= -1.5

    evidence = {item.metric_id: item for item in reads.evidence}
    assert evidence["oi_delta_z"].status == "measured"
    assert evidence["oi_delta_z"].baseline_n == 4
    assert evidence["oi_delta_z"].minimum_n == 4
    assert evidence["oi_delta_z"].baseline_center == pytest.approx(0.0)
    assert evidence["oi_delta_z"].baseline_scale == pytest.approx(1.4826)
    assert evidence["oi_delta_z"].window_start_epoch == pytest.approx(-300.0)
    assert evidence["oi_delta_z"].support_start_epoch == pytest.approx(-365.0)
    assert evidence["oi_delta_z"].support_start_epoch < evidence["oi_delta_z"].window_start_epoch
    assert evidence["taker_ratio_z"].baseline_n == 4
    assert evidence["price_change_frac"].current_raw == pytest.approx(190.0)
    assert evidence["price_change_frac"].lag_raw == pytest.approx(200.0)
    assert all(item.sample_digest for item in evidence.values())

    facts = classify_adverse_situation(
        _long_frame(), flow_reads=reads, config=AdverseFlowConfig()
    )
    assert {fact.situation for fact in facts} == {Situation.ADVERSE_LIQUIDITY_SHIFT}


def test_thin_real_history_yields_none_reads_and_detectors_abstain(tmp_path) -> None:
    store = SqliteFlowObservationStore(tmp_path / "obs.sqlite3")
    as_of = NOW
    # two observations, well below any default min-n and lacking a 1h-ago partner.
    store.record(
        "BTCUSDT",
        as_of - timedelta(minutes=1),
        open_interest=1000.0,
        open_interest_event_time=as_of - timedelta(minutes=1),
        mark_price=100.0,
        taker_ratio=0.9,
        taker_event_time=as_of - timedelta(minutes=6),
        funding_rate=0.01,
        funding_event_time=as_of - timedelta(hours=8),
    )
    store.record(
        "BTCUSDT",
        as_of,
        open_interest=980.0,
        open_interest_event_time=as_of,
        mark_price=99.0,
        taker_ratio=0.8,
        taker_event_time=as_of - timedelta(minutes=1),
        funding_rate=0.01,
        funding_event_time=as_of,
    )
    reader = FlowObservationReader(store)  # default config: min-n 20
    reads = reader.read("BTCUSDT", as_of)
    assert reads.oi_delta_z is None
    assert reads.price_change_frac is None  # no 1h-ago mark partner
    assert reads.taker_ratio_z is None
    assert reads.funding_pct_rank is None
    evidence = {item.metric_id: item for item in reads.evidence}
    assert evidence["oi_delta_z"].status == "unevaluable"
    assert evidence["oi_delta_z"].missing_reason in {
        "missing_lag",
        "insufficient_baseline",
    }
    assert evidence["price_change_frac"].missing_reason == "missing_lag"
    assert evidence["taker_ratio_z"].baseline_n < evidence["taker_ratio_z"].minimum_n
    assert evidence["funding_pct_rank"].baseline_n < evidence["funding_pct_rank"].minimum_n
    # both P2 detectors abstain on the all-None (dormant until history accrues).
    assert (
        classify_adverse_situation(_long_frame(), flow_reads=reads, config=AdverseFlowConfig())
        == ()
    )
    assert (
        classify_reversal_situation(
            _long_frame(),
            htf_candles=(),
            momentum_value=None,
            flow_reads=reads,
            reversal_config=ReversalConfig(),
            flow_config=AdverseFlowConfig(),
        )
        == ()
    )


def test_stale_valid_oi_keeps_source_time_and_fails_current_anchor_closed(tmp_path) -> None:
    store = SqliteFlowObservationStore(tmp_path / "obs.sqlite3")
    source_event_time = NOW - timedelta(minutes=5)
    # The row is learned now, but its producer-VALID OI value is five minutes old. The
    # reader must age it from source_event_time, never from the current scan watermark.
    store.record(
        "BTCUSDT",
        NOW,
        open_interest=1000.0,
        open_interest_event_time=source_event_time,
        mark_price=100.0,
        available_at=NOW,
    )

    reads = FlowObservationReader(store).read("BTCUSDT", NOW)
    evidence = {item.metric_id: item for item in reads.evidence}
    assert reads.oi_delta_z is None
    assert evidence["oi_delta_z"].missing_reason == "stale_current"
    assert evidence["oi_delta_z"].sample_n == 1


def test_reader_rejects_future_anchor_even_if_a_fake_store_bypasses_sql_guards() -> None:
    store = _FakeStore(
        oi_price=[((NOW + timedelta(seconds=2)).timestamp(), 1000.0, 100.0)]
    )
    reads = FlowObservationReader(store).read("BTCUSDT", NOW)
    evidence = {item.metric_id: item for item in reads.evidence}
    assert reads.oi_delta_z is None and reads.price_change_frac is None
    assert evidence["oi_delta_z"].missing_reason == "missing_current"


def test_future_oi_inside_skew_cannot_rescue_a_stale_causal_anchor() -> None:
    as_of_epoch = NOW.timestamp()
    oi_values = (100.0, 101.0, 103.0, 106.0, 110.0, 115.0)
    oi_price = [
        (as_of_epoch - 600.0 + index * 60.0, value, None)
        for index, value in enumerate(oi_values)
    ]
    # The transport/store skew tolerance may admit this row into the snapshot, but it did not
    # exist at the decision instant. It must not make the five-minute-old causal anchor current.
    oi_price.append((as_of_epoch + 0.5, 116.0, None))
    reader = FlowObservationReader(
        _FakeStore(oi_price=oi_price),
        FlowObservationConfig(
            oi_return_lookback_sec=60.0,
            oi_z_window_sec=600.0,
            oi_min_samples=4,
            price_return_lookback_sec=60.0,
            lookback_tolerance_sec=400.0,
            oi_current_max_age_sec=180.0,
        ),
    )

    reads = reader.read("BTCUSDT", NOW)
    evidence = {item.metric_id: item for item in reads.evidence}
    assert reads.oi_delta_z is None
    assert evidence["oi_delta_z"].missing_reason == "stale_current"


def test_reader_rejects_naive_as_of(tmp_path) -> None:
    reader = FlowObservationReader(_FakeStore())
    with pytest.raises(ValueError):
        reader.read("BTCUSDT", datetime(2026, 7, 19, 12, 0))



def test_default_funding_factor_excludes_future_source_before_grouping_and_reopen(tmp_path):
    from dataclasses import replace
    from auto_trade.position.flow_facts import evaluate_flow_factors
    path = tmp_path / "funding-factor.sqlite3"
    store = SqliteFlowObservationStore(path)
    for i in range(19, 0, -1):
        when = NOW - timedelta(hours=8*i)
        store.record("BTCUSDT", when, funding_rate=0.001*i, funding_event_time=when)
    mark_then = NOW - timedelta(seconds=3602)
    store.record("BTCUSDT", mark_then, mark_price=100.0)
    prior = NOW - timedelta(seconds=1)
    store.record("BTCUSDT", prior, mark_price=95.0, funding_rate=0.00001, funding_event_time=prior)
    reader = FlowObservationReader(store)  # actual default min-n = 20
    control = reader.read("BTCUSDT", NOW)
    frame = replace(_long_frame(), mark_price=95.0)
    factors = evaluate_flow_factors(frame, control, AdverseFlowConfig())
    assert control.funding_pct_rank == 0.05 and factors[2].state.value == "not_fired"
    event = NOW + timedelta(seconds=0.5)
    store.record("BTCUSDT", NOW, funding_rate=0.5, funding_event_time=event, available_at=NOW)
    for reopen in (False, True):
        if reopen:
            store.close()
            store = SqliteFlowObservationStore(path)
            reader = FlowObservationReader(store)
        current = reader.read("BTCUSDT", NOW)
        assert current == control  # includes baseline count, raw, center/scale and sample digest
        assert evaluate_flow_factors(frame, current, AdverseFlowConfig()) == factors
        later = reader.read("BTCUSDT", event)
        assert later.funding_pct_rank == 1.0
        assert evaluate_flow_factors(frame, later, AdverseFlowConfig())[2].state.value == "fired"
    store.close()


def test_future_only_funding_has_no_baseline_sample_or_digest_contribution(tmp_path):
    import hashlib
    store = SqliteFlowObservationStore(tmp_path / "future-only.sqlite3")
    store.record("BTCUSDT", NOW, funding_rate=0.5,
                 funding_event_time=NOW+timedelta(seconds=0.5), available_at=NOW)
    read = FlowObservationReader(store).read("BTCUSDT", NOW)
    fact = next(item for item in read.evidence if item.metric_id == "funding_pct_rank")
    assert read.funding_pct_rank is None
    assert fact.sample_n == fact.baseline_n == 0
    assert fact.current_raw is None and fact.available_at_epoch is None
    assert fact.sample_digest == hashlib.sha256(b"[]").hexdigest()
    assert fact.missing_reason == "missing_current"
    store.close()


def test_reader_rejects_future_current_funding_clock_from_nonconforming_store():
    funding = [((NOW - timedelta(hours=8*i)).timestamp(), 0.001*i) for i in range(19, 0, -1)]
    funding.append(((NOW+timedelta(seconds=0.5)).timestamp(), 0.5))
    read = FlowObservationReader(_FakeStore(funding=funding)).read("BTCUSDT", NOW)
    assert read.funding_pct_rank is None
    fact = next(item for item in read.evidence if item.metric_id == "funding_pct_rank")
    assert fact.status == "unevaluable"
    assert fact.sample_n == fact.baseline_n == 19
    from auto_trade.app.flow_reader import _sample_digest
    assert fact.sample_digest == _sample_digest(funding[:-1])



def test_future_current_clock_on_pregrouped_window_cannot_enter_evidence():
    from auto_trade.app.flow_reader import _sample_digest
    prior = tuple(((NOW-timedelta(hours=8*i)).timestamp(), 0.001*i) for i in range(19, 0, -1))
    grid = float(int(NOW.timestamp()//28800)*28800)
    class PregroupedStore:
        def read_window_snapshot(self, *args, **kwargs):
            return FlowObservationWindow(oi=(), mark=(), taker=(), funding=prior+((grid, 0.5),),
                funding_current_event_time=NOW.timestamp()+0.5)
    read = FlowObservationReader(PregroupedStore()).read("BTCUSDT", NOW)
    fact = next(item for item in read.evidence if item.metric_id == "funding_pct_rank")
    assert read.funding_pct_rank is None
    assert fact.sample_n == fact.baseline_n == 19
    assert fact.sample_digest == _sample_digest(prior)
