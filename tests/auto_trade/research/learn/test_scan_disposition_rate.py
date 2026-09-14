"""S7 — λ̂: the (symbol × regime × side) base firing rate read off the scan denominator (설계 §5.3).

"지속 발화" cannot be a hard-coded count: one symbol legitimately fires ten times more often than
another, and one regime more than another. This read is the normalizer that makes the count comparable,
and it is a pure MEASUREMENT — it combines nothing (no shrinkage constant, no z reference; both are
unconfirmed priors and belong to the consuming slice, S8).

Pinned: the numerator counts only CANDIDATE dispositions, the coverage figure weights runs by the
frames they cover, the window bounds are honoured, the peer aggregate excludes the subject symbol
(so a shrinkage prior has a real prior), and an empty sample reports UNKNOWN rather than zero.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.research.learn.scan_disposition import (
    CLASSIFIER_CODE_DIGEST,
    ScanDisposition,
    ScanDispositionRecord,
    SqliteScanDispositionStore,
)
from auto_trade.strategies.models import Side

BASE = datetime(2026, 7, 27, 12, 0, tzinfo=timezone.utc)
WINDOW = timedelta(hours=1)


def _store(tmp_path) -> SqliteScanDispositionStore:
    return SqliteScanDispositionStore(tmp_path / "rate.sqlite3")


def _abstain(**overrides) -> ScanDispositionRecord:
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


def _candidate(**overrides) -> ScanDispositionRecord:
    payload = dict(
        disposition=ScanDisposition.CANDIDATE,
        reason="scenario_materialized",
        reasons=("scenario_materialized",),
        opinion_fired=True,
        opinion_id="op-1",
        scenario_id="scn-1",
        input_digest="digest-1",
    )
    payload.update(overrides)
    return _abstain(**payload)


def _write(store, record) -> None:
    store.record_frame((record,), expected=1)


def _rate(store, *, symbol="BTCUSDT", side=Side.LONG, regime="trend", window=WINDOW):
    return store.baseline_arrival_rate(
        symbol=symbol,
        side=side,
        regime=regime,
        window_start=BASE - window,
        window_end=BASE + window,
    )


# ── the numerator ─────────────────────────────────────────────────────────────────────────────────


def test_only_candidate_dispositions_count_as_firings(tmp_path) -> None:
    store = _store(tmp_path)
    _write(store, _abstain(frame_id="f1"))
    _write(
        store,
        _candidate(
            frame_id="f2",
            opinion_id="op-2",
            scenario_id="scn-2",
            input_digest="d2",
            event_time=BASE + timedelta(seconds=30),
            observed_at=BASE + timedelta(seconds=30),
            available_at=BASE + timedelta(seconds=30),
        ),
    )

    rate = _rate(store)

    assert rate.candidate_count == 1
    # Coverage counts EVERY observation of the cell group, fired or not — that is the denominator this
    # plane exists to provide.
    assert rate.observation_count == 2
    assert rate.strategy_count == 1


def test_the_rate_is_firings_per_second_over_the_window(tmp_path) -> None:
    store = _store(tmp_path)
    for index in range(3):
        stamp = BASE + timedelta(seconds=30 * index)
        _write(
            store,
            _candidate(
                frame_id=f"f{index}",
                opinion_id=f"op-{index}",
                scenario_id=f"scn-{index}",
                input_digest=f"d{index}",
                event_time=stamp,
                observed_at=stamp,
                available_at=stamp,
            ),
        )

    rate = _rate(store)

    assert rate.window_seconds == 2 * WINDOW.total_seconds()
    assert rate.rate_per_second == pytest.approx(3 / rate.window_seconds)


def test_an_unobserved_cell_reports_an_unknown_rate_not_zero(tmp_path) -> None:
    # §5.3 fail-safe: a zero-sample window means UNKNOWN, and the consumer must abstain rather than
    # treat "no data" as "never fires" (which would make every arrival look like an excursion).
    store = _store(tmp_path)

    rate = _rate(store, symbol="DOGEUSDT")

    assert rate.observation_count == 0
    assert rate.rate_per_second is None


def test_an_observed_but_silent_cell_reports_a_zero_rate(tmp_path) -> None:
    store = _store(tmp_path)
    _write(store, _abstain())

    rate = _rate(store)

    assert rate.observation_count == 1
    assert rate.rate_per_second == 0.0


# ── the cell axes and the window ──────────────────────────────────────────────────────────────────


def test_the_rate_is_scoped_to_symbol_side_and_regime(tmp_path) -> None:
    store = _store(tmp_path)
    _write(store, _candidate())
    _write(
        store,
        _candidate(
            symbol="ETHUSDT", frame_id="f-eth", opinion_id="op-e", scenario_id="scn-e",
            input_digest="d-e",
        ),
    )
    _write(
        store,
        _candidate(
            side=Side.SHORT, frame_id="f-short", opinion_id="op-s", scenario_id="scn-s",
            input_digest="d-s",
        ),
    )
    _write(
        store,
        _candidate(
            regime="range", frame_id="f-range", opinion_id="op-r", scenario_id="scn-r",
            input_digest="d-r",
        ),
    )

    assert _rate(store).candidate_count == 1
    assert _rate(store, symbol="ETHUSDT").candidate_count == 1
    assert _rate(store, side=Side.SHORT).candidate_count == 1
    assert _rate(store, regime="range").candidate_count == 1


def test_a_firing_outside_the_window_is_not_counted(tmp_path) -> None:
    store = _store(tmp_path)
    old = BASE - timedelta(hours=6)
    _write(
        store,
        _candidate(event_time=old, observed_at=old, available_at=old),
    )

    assert _rate(store).candidate_count == 0
    assert _rate(store, window=timedelta(hours=12)).candidate_count == 1


def test_the_window_must_be_a_real_forward_interval(tmp_path) -> None:
    store = _store(tmp_path)

    with pytest.raises(ValueError, match="window_end"):
        store.baseline_arrival_rate(
            symbol="BTCUSDT",
            side=Side.LONG,
            regime="trend",
            window_start=BASE,
            window_end=BASE,
        )
    with pytest.raises(ValueError, match="timezone-aware"):
        store.baseline_arrival_rate(
            symbol="BTCUSDT",
            side=Side.LONG,
            regime="trend",
            window_start=BASE.replace(tzinfo=None),
            window_end=BASE + WINDOW,
        )


# ── the peer prior ────────────────────────────────────────────────────────────────────────────────


def test_the_peer_aggregate_excludes_the_subject_symbol(tmp_path) -> None:
    store = _store(tmp_path)
    _write(store, _candidate())
    for symbol in ("ETHUSDT", "SOLUSDT"):
        _write(
            store,
            _candidate(
                symbol=symbol,
                frame_id=f"f-{symbol}",
                opinion_id=f"op-{symbol}",
                scenario_id=f"scn-{symbol}",
                input_digest=f"d-{symbol}",
            ),
        )

    rate = _rate(store)

    assert rate.candidate_count == 1
    assert rate.peer_candidate_count == 2
    assert rate.peer_symbol_count == 2
    # Per-SYMBOL so it is comparable to the subject's own rate rather than to the peers' sum.
    assert rate.peer_rate_per_second == pytest.approx(
        2 / rate.window_seconds / 2
    )


def test_no_peers_means_no_prior(tmp_path) -> None:
    store = _store(tmp_path)
    _write(store, _candidate())

    rate = _rate(store)

    assert rate.peer_observation_count == 0
    assert rate.peer_rate_per_second is None


def test_the_read_judges_nothing_it_only_reports(tmp_path) -> None:
    # Drift lock on the S7/S8 boundary: this record must expose raw counts + a rate, and must NOT
    # pre-combine them (no shrinkage weight, no pressure, no threshold verdict).
    store = _store(tmp_path)
    _write(store, _candidate())

    rate = _rate(store)

    names = {field for field in rate.__dataclass_fields__}
    assert names == {
        "symbol",
        "side",
        "regime",
        "window_start",
        "window_end",
        "candidate_count",
        "observation_count",
        "strategy_count",
        "peer_candidate_count",
        "peer_observation_count",
        "peer_symbol_count",
    }
    for forbidden in ("pressure", "shrunk", "threshold", "verdict"):
        assert not [name for name in dir(rate) if forbidden in name]


# ==================== S8 선행 — 창-교집합 비례 가중 (PIT 봉합) ====================


def test_window_intersection_prorates_a_straddling_compressed_run(tmp_path) -> None:
    # quant REFUTE S1 봉합의 양방향 lock. A compressed abstain run spans BASE-2h .. BASE+2h
    # (count 5, span 120s). ① a window fully INSIDE the
    # span ([BASE-30s, BASE+30s]) gets the pro-rated fraction 5 x (60/120) = 2.5 — the pre-fix opening-frame attribution gave it ZERO
    # (quiet-window false "no sample"). ② an as-of window ending at BASE ([BASE-3h, BASE]) counts
    # only the inside fraction 5 x (60/120) = 2.5 — the pre-fix whole-lifetime SUM leaked the
    # +30s/+60s FUTURE frames into it.
    from datetime import timedelta

    store = _store(tmp_path)
    for i, seconds in enumerate((-60, -30, 0, 30, 60)):
        _write(
            store,
            _abstain(
                frame_id=f"frame-{i}",
                event_time=BASE + timedelta(seconds=seconds),
                observed_at=BASE + timedelta(seconds=seconds),
                available_at=BASE + timedelta(seconds=seconds),
            ),
        )
    inside = store.baseline_arrival_rate(
        symbol="BTCUSDT",
        side=Side.LONG,
        regime="trend",
        window_start=BASE - timedelta(seconds=30),
        window_end=BASE + timedelta(seconds=30),
    )
    assert inside.observation_count == pytest.approx(2.5)
    as_of = store.baseline_arrival_rate(
        symbol="BTCUSDT",
        side=Side.LONG,
        regime="trend",
        window_start=BASE - timedelta(seconds=90),
        window_end=BASE,  # the caller's watermark — nothing after it may count
    )
    assert as_of.observation_count == pytest.approx(2.5)
    assert as_of.observation_count < 5  # the future half of the run is excluded


def test_candidates_stay_integral_through_a_straddling_window(tmp_path) -> None:
    # quant S3-8 (안전 논증의 대들보 lock): a FIRED cell is never run-compressed, so the NUMERATOR
    # is exact whole units even when the window straddles compressed abstain runs around it. If a
    # future change ever made fired cells compressible, this fails loudly.
    from datetime import timedelta

    store = _store(tmp_path)
    for i, seconds in enumerate((-60, -30, 0, 30, 60)):
        _write(
            store,
            _abstain(
                frame_id=f"frame-{i}",
                event_time=BASE + timedelta(seconds=seconds),
                observed_at=BASE + timedelta(seconds=seconds),
                available_at=BASE + timedelta(seconds=seconds),
            ),
        )
    _write(
        store,
        _candidate(
            frame_id="frame-fired",
            strategy_id="s2",
            event_time=BASE,
            observed_at=BASE,
            available_at=BASE,
        ),
    )
    rate = store.baseline_arrival_rate(
        symbol="BTCUSDT",
        side=Side.LONG,
        regime="trend",
        window_start=BASE - timedelta(seconds=30),
        window_end=BASE + timedelta(seconds=30),
    )
    assert rate.candidate_count == pytest.approx(1.0)  # integral, never pro-rated
    assert float(rate.candidate_count).is_integer()
    assert rate.rate_per_observation == pytest.approx(1.0 / rate.observation_count)


def test_a_crumb_of_an_observation_is_not_a_sample(tmp_path) -> None:
    # quant S2-4: a straddling run grazing the window by a sliver must NOT flip the fail-safe —
    # below one whole observation the rate stays None (표본 없으면 abstain), never a confident 0.0.
    from datetime import timedelta

    store = _store(tmp_path)
    for i, seconds in enumerate((-60, -30, 0, 30, 60)):
        _write(
            store,
            _abstain(
                frame_id=f"frame-{i}",
                event_time=BASE + timedelta(seconds=seconds),
                observed_at=BASE + timedelta(seconds=seconds),
                available_at=BASE + timedelta(seconds=seconds),
            ),
        )
    grazing = store.baseline_arrival_rate(
        symbol="BTCUSDT",
        side=Side.LONG,
        regime="trend",
        window_start=BASE + timedelta(seconds=59),
        window_end=BASE + timedelta(seconds=70),
    )
    assert 0 < grazing.observation_count < 1.0  # a crumb intersects...
    assert grazing.rate_per_second is None  # ...but it is not a sample
    assert grazing.rate_per_observation is None


def test_include_peers_false_skips_the_peer_scan_and_zeroes_peer_fields(tmp_path) -> None:
    # 검수 S2 (핫패스 비용): the peer aggregate is a near-full scan (``symbol <> ?`` defeats every
    # index prefix) and S8 reads only the OWN cell — the flag must skip that query entirely, and the
    # zeroed peer fields must keep ``peer_rate_per_observation`` at None (not a fake measured zero).
    store = _store(tmp_path)
    _write(store, _candidate())
    _write(
        store,
        _candidate(symbol="ETHUSDT", frame_id="frame-2", scenario_id="scn-2", opinion_id="op-2"),
    )

    with_peers = store.baseline_arrival_rate(
        symbol="BTCUSDT",
        side=Side.LONG,
        regime="trend",
        window_start=BASE - timedelta(minutes=30),
        window_end=BASE + timedelta(minutes=30),
    )
    own_only = store.baseline_arrival_rate(
        symbol="BTCUSDT",
        side=Side.LONG,
        regime="trend",
        window_start=BASE - timedelta(minutes=30),
        window_end=BASE + timedelta(minutes=30),
        include_peers=False,
    )

    assert own_only.candidate_count == with_peers.candidate_count
    assert own_only.observation_count == with_peers.observation_count
    assert own_only.rate_per_observation == with_peers.rate_per_observation
    assert own_only.peer_candidate_count == 0.0
    assert own_only.peer_observation_count == 0.0
    assert own_only.peer_symbol_count == 0
    assert own_only.peer_rate_per_observation is None


# ── time-of-day readability: a compressed run must not hide WHEN it was observed ────────────────────


def test_a_compressed_run_is_split_across_the_hours_it_actually_spanned(tmp_path) -> None:
    """One row covering ten hours must still answer "what happened at 03:00 KST?".

    Live 2026-09-03: a single ``scan_dispositions`` row carried ``observation_count = 810`` — ten
    hours of one cell's identical abstention folded into one row — so any consumer counting ROWS saw
    one observation where the denominator holds 810, and no consumer could bucket them by hour at
    all. The frames are not lost: run extension is bounded by ``max_observation_gap_seconds``, so the
    observations inside a run are uniform on the CAPTURE axis to within one tick, and the same
    window-intersection weighting :meth:`baseline_arrival_rate` already uses splits them exactly.
    """
    # A wide adjacency tolerance keeps this fixture at 6 rows instead of 360; the live plane runs
    # the 45s default, where a 3h run is 360 observations of the same fact.
    store = SqliteScanDispositionStore(
        tmp_path / "hours.sqlite3", max_observation_gap_seconds=3600.0
    )
    # one cell, six observations 36 minutes apart -> one run spanning exactly three hours
    for index in range(6):
        moment = BASE + timedelta(minutes=36 * index)
        _write(
            store,
            _abstain(
                reason="regime_not_allowed",
                reasons=("regime_not_allowed",),
                frame_id=f"hour-frame-{index}",
                event_time=moment,
                observed_at=moment,
                available_at=moment,
            ),
        )
    (run,) = store.runs()
    assert run.observation_count == 6

    buckets = store.reason_hours(
        window_start=BASE - timedelta(hours=1),
        window_end=BASE + timedelta(hours=4),
        bucket_origin=BASE,
    )

    by_hour = {bucket.bucket_start: bucket for bucket in buckets}
    assert set(by_hour) == {BASE, BASE + timedelta(hours=1), BASE + timedelta(hours=2)}
    assert all(bucket.reason == "regime_not_allowed" for bucket in buckets)
    assert all(bucket.disposition is ScanDisposition.ABSTAIN for bucket in buckets)
    # the span is 3h00m long and uniform, so each whole hour holds a third of the six observations
    assert sum(bucket.observation_count for bucket in buckets) == pytest.approx(6.0)
    assert by_hour[BASE].observation_count == pytest.approx(2.0)
    assert by_hour[BASE + timedelta(hours=2)].observation_count == pytest.approx(2.0)


def test_reason_hours_clips_to_the_window_and_keeps_reasons_apart(tmp_path) -> None:
    store = _store(tmp_path)
    _write(store, _abstain())
    _write(
        store,
        _candidate(
            frame_id="frame-2",
            strategy_id="s2",
            event_time=BASE + timedelta(minutes=90),
            observed_at=BASE + timedelta(minutes=90),
            available_at=BASE + timedelta(minutes=90),
        ),
    )

    buckets = store.reason_hours(
        window_start=BASE,
        window_end=BASE + timedelta(hours=1),
        bucket_origin=BASE,
    )

    assert [(bucket.bucket_start, bucket.reason, bucket.observation_count) for bucket in buckets] == [
        (BASE, "no_usable_detection", 1.0)
    ]


def test_reason_hours_refuses_a_non_positive_bucket(tmp_path) -> None:
    store = _store(tmp_path)
    with pytest.raises(ValueError, match="bucket_seconds"):
        store.reason_hours(
            window_start=BASE,
            window_end=BASE + timedelta(hours=1),
            bucket_origin=BASE,
            bucket_seconds=0.0,
        )
