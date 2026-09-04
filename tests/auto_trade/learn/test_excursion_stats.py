"""M-A/M-B excursion census + per-cell management coefficients.

What these lock down (the claims the slice rests on — each is mechanical here, not a promise):

1. **the measurand** — ``peak_giveback_r`` is ``max(max_favorable_r − favorable_r)``, the SAME
   quantity/unit ``manage/lifecycle.py``:79 tests against the giveback cap, and it is normalized the
   same way (peak folded against a fresh favorable read) so observation lag cannot manufacture a
   negative give-back;
2. **honest absence** — a missing read is skipped, never zero-filled; a cell below the sample floor
   publishes NO coefficient; an unmeasurable ``k`` publishes ``None`` rather than a chosen number;
3. **determinism** — the same visible rows yield the same ``data_digest``, so a re-estimate is an
   idempotent no-op instead of a silently different number;
4. **point-in-time** — nothing is readable before its ``available_at``/``visible_at``, and an
   excursion is immutable once sealed.
"""

from __future__ import annotations

import ast
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from auto_trade.learn.excursion_stats import (
    MIN_CELL_SAMPLE,
    ManagementCoefficient,
    PositionExcursion,
    PositionExcursionConflict,
    SqlitePositionExcursionStore,
    derive_excursion,
    giveback_mult_raw,
    quantile,
)


NOW = datetime(2026, 9, 5, 12, tzinfo=timezone.utc)


def _sample(minute: int, favorable: float | None, peak: float | None):
    return (NOW + timedelta(minutes=minute), favorable, peak)


# --------------------------------------------------------------------------- quantile


def test_quantile_is_type_seven_linear_interpolation():
    # The R / numpy / pandas default, so an offline analysis of the same rows agrees with the store.
    assert quantile([0.2, 0.4, 0.6], 0.75) == pytest.approx(0.5)
    assert quantile([0.2, 0.4, 0.6], 0.5) == pytest.approx(0.4)
    assert quantile([0.2, 0.4, 0.6], 0.25) == pytest.approx(0.3)
    assert quantile([1.0], 0.75) == pytest.approx(1.0)


def test_quantile_refuses_an_empty_sample_or_an_out_of_range_q():
    with pytest.raises(ValueError):
        quantile([], 0.5)
    with pytest.raises(ValueError):
        quantile([1.0, 2.0], 1.5)


# --------------------------------------------------------------------------- derivation


def test_peak_giveback_is_the_deepest_retracement_from_the_running_peak():
    # fav 0.2 -> 1.0 (peak) -> 0.3 (0.7 handed back) -> 0.8: the deepest give-back is 0.7, NOT the
    # final one, and NOT the MFE. Same arithmetic manage/lifecycle.py:79 runs each tick.
    measures = derive_excursion(
        (
            _sample(0, 0.2, 0.2),
            _sample(1, 1.0, 1.0),
            _sample(2, 0.3, 1.0),
            _sample(3, 0.8, 1.0),
        ),
        opened_at=NOW,
        peak_favorable_r=1.0,
    )
    assert measures.peak_giveback_r == pytest.approx(0.7)
    assert measures.mfe_r == pytest.approx(1.0)
    assert measures.sample_count == 4


def test_mae_is_the_adverse_magnitude_and_is_zero_when_never_underwater():
    underwater = derive_excursion(
        (_sample(0, -0.6, 0.1), _sample(1, 0.1, 0.1)),
        opened_at=NOW,
        peak_favorable_r=0.1,
    )
    assert underwater.mae_r == pytest.approx(0.6)
    never = derive_excursion(
        (_sample(0, 0.2, 0.2), _sample(1, 0.5, 0.5)),
        opened_at=NOW,
        peak_favorable_r=0.5,
    )
    assert never.mae_r == pytest.approx(0.0)


def test_a_stale_recorded_peak_below_a_fresh_high_never_makes_a_negative_giveback():
    # Observation lag: the durable max lags the live favorable read (a new high in progress). The
    # per-tick peak folds the fresh read in, exactly as manage/lifecycle.py:78 does.
    measures = derive_excursion(
        (_sample(0, 1.4, 1.0),), opened_at=NOW, peak_favorable_r=1.4
    )
    assert measures.peak_giveback_r == pytest.approx(0.0)


def test_time_to_peak_is_measured_to_the_first_arrival_at_the_peak():
    measures = derive_excursion(
        (
            _sample(1, 0.4, 0.4),
            _sample(5, 0.9, 1.2),  # peak first reached here
            _sample(9, 0.5, 1.2),
        ),
        opened_at=NOW,
        peak_favorable_r=1.2,
    )
    assert measures.time_to_peak_seconds == pytest.approx(5 * 60.0)


def test_ticks_missing_either_read_are_skipped_not_zero_filled():
    measures = derive_excursion(
        (_sample(0, None, 1.0), _sample(1, 0.5, None), _sample(2, 0.5, 1.0)),
        opened_at=NOW,
        peak_favorable_r=1.0,
    )
    assert measures.sample_count == 1
    assert measures.peak_giveback_r == pytest.approx(0.5)


def test_no_usable_record_yields_absence_rather_than_zero():
    measures = derive_excursion((), opened_at=NOW, peak_favorable_r=None)
    assert measures.mae_r is None
    assert measures.peak_giveback_r is None
    assert measures.time_to_peak_seconds is None
    assert measures.mfe_r is None
    assert measures.sample_count == 0


# --------------------------------------------------------------------------- store


def _store(tmp_path, **kwargs) -> SqlitePositionExcursionStore:
    # The knowledge clock is INJECTED so ``visible_at`` is deterministic: with the wall clock these
    # assertions would depend on when the suite happens to run (visible_at = max(clock, available_at)).
    kwargs.setdefault("knowledge_clock", lambda: NOW)
    return SqlitePositionExcursionStore(tmp_path / "learning.sqlite3", **kwargs)


def _excursion(
    position_id: str,
    *,
    strategy_id: str = "A_pullback_swing",
    net_r: float,
    giveback: float,
    mfe: float = 1.0,
    mae: float = 0.3,
    opened_minute: int = 0,
    closed_minute: int = 30,
) -> PositionExcursion:
    return PositionExcursion(
        position_id=position_id,
        strategy_id=strategy_id,
        regime="trend",
        side="long",
        style="swing",
        correlation_cluster="btc-beta",
        net_r=net_r,
        mfe_r=mfe,
        mae_r=mae,
        peak_giveback_r=giveback,
        time_to_peak_seconds=120.0,
        holding_seconds=float((closed_minute - opened_minute) * 60),
        sample_count=6,
        opened_at=NOW + timedelta(minutes=opened_minute),
        closed_at=NOW + timedelta(minutes=closed_minute),
        available_at=NOW + timedelta(minutes=closed_minute + 120),
    )


def _two_cell_cohort() -> tuple[PositionExcursion, ...]:
    """Two cells x three positions: enough for Bühlmann-Straub to MEASURE k (non-zero EPV/VHM)."""
    rows = []
    for index, net_r in enumerate((0.9, 1.0, 1.1)):
        rows.append(
            _excursion(
                f"sA-{index}:leg1:BTCUSDT:long",
                strategy_id="A_pullback_swing",
                net_r=net_r,
                giveback=(0.2, 0.4, 0.6)[index],
                opened_minute=index * 60,
                closed_minute=index * 60 + 30,
            )
        )
    for index, net_r in enumerate((2.9, 3.0, 3.1)):
        rows.append(
            _excursion(
                f"sB-{index}:leg1:ETHUSDT:long",
                strategy_id="B_breakout_swing",
                net_r=net_r,
                giveback=(0.1, 0.2, 0.3)[index],
                opened_minute=index * 60,
                closed_minute=index * 60 + 30,
            )
        )
    return tuple(rows)


def test_an_excursion_is_immutable_and_idempotent(tmp_path):
    store = _store(tmp_path)
    row = _excursion("p1:leg1:BTCUSDT:long", net_r=0.4, giveback=0.5)
    assert store.record(row) is True
    assert store.record(row) is False  # identical re-present = no-op
    with pytest.raises(PositionExcursionConflict):
        store.record(_excursion("p1:leg1:BTCUSDT:long", net_r=0.4, giveback=0.9))


def test_an_excursion_is_not_readable_before_its_availability(tmp_path):
    store = _store(tmp_path)
    row = _excursion("p1:leg1:BTCUSDT:long", net_r=0.4, giveback=0.5)
    store.record(row)
    assert store.excursions(as_of=row.available_at - timedelta(seconds=1)) == ()
    assert len(store.excursions(as_of=row.available_at + timedelta(hours=1))) == 1


def test_a_cell_below_the_sample_floor_publishes_no_coefficient(tmp_path):
    store = _store(tmp_path)
    store.record(_excursion("p1:leg1:BTCUSDT:long", net_r=0.4, giveback=0.5))
    as_of = NOW + timedelta(days=1)
    assert store.estimate_coefficients(as_of=as_of) == 0
    assert (
        store.coefficient_for(
            strategy_id="A_pullback_swing",
            regime="trend",
            side="long",
            style="swing",
            as_of=as_of,
        )
        is None
    )
    assert MIN_CELL_SAMPLE == 2


def test_the_coefficient_reports_the_measured_quantiles_and_a_measured_k(tmp_path):
    store = _store(tmp_path)
    for row in _two_cell_cohort():
        store.record(row)
    as_of = NOW + timedelta(days=1)
    assert store.estimate_coefficients(as_of=as_of) == 2

    coefficient = store.coefficient_for(
        strategy_id="A_pullback_swing",
        regime="trend",
        side="long",
        style="swing",
        as_of=as_of,
    )
    assert isinstance(coefficient, ManagementCoefficient)
    # give-backs (0.2, 0.4, 0.6) -> type-7 q75 = 0.5
    assert coefficient.peak_giveback_q75_r == pytest.approx(0.5)
    assert coefficient.sample_count == 3
    # non-overlapping holds in one cluster, no positive lag-1 autocorrelation -> n_eff == n
    assert coefficient.n_eff == pytest.approx(3.0)
    # k is MEASURED (two distinguishable cells with non-zero within-cell variance), never chosen.
    assert coefficient.shrinkage_k is not None and coefficient.shrinkage_k > 0.0


def test_a_single_cell_ledger_cannot_measure_k_and_says_so(tmp_path):
    store = _store(tmp_path)
    for index, net_r in enumerate((0.9, 1.0, 1.1)):
        store.record(
            _excursion(
                f"sA-{index}:leg1:BTCUSDT:long",
                net_r=net_r,
                giveback=0.4,
                opened_minute=index * 60,
                closed_minute=index * 60 + 30,
            )
        )
    as_of = NOW + timedelta(days=1)
    store.estimate_coefficients(as_of=as_of)
    coefficient = store.coefficient_for(
        strategy_id="A_pullback_swing",
        regime="trend",
        side="long",
        style="swing",
        as_of=as_of,
    )
    # Quantiles exist, but with one cell the between-cell spread is unmeasurable -> k is None, and
    # the consumer must therefore keep the book value (no weight can be formed).
    assert coefficient is not None
    assert coefficient.shrinkage_k is None


def test_re_estimating_the_same_visible_rows_is_an_idempotent_no_op(tmp_path):
    store = _store(tmp_path)
    for row in _two_cell_cohort():
        store.record(row)
    as_of = NOW + timedelta(days=1)
    assert store.estimate_coefficients(as_of=as_of) == 2
    assert store.estimate_coefficients(as_of=as_of) == 0  # same data_digest = same row
    first = store.coefficient_for(
        strategy_id="A_pullback_swing",
        regime="trend",
        side="long",
        style="swing",
        as_of=as_of,
    )
    assert store.estimate_coefficients(as_of=as_of) == 0
    second = store.coefficient_for(
        strategy_id="A_pullback_swing",
        regime="trend",
        side="long",
        style="swing",
        as_of=as_of,
    )
    assert first.data_digest == second.data_digest
    assert first.peak_giveback_q75_r == pytest.approx(second.peak_giveback_q75_r)


def test_a_coefficient_is_invisible_to_a_decision_that_preceded_it(tmp_path):
    store = _store(tmp_path)
    for row in _two_cell_cohort():
        store.record(row)
    as_of = NOW + timedelta(days=1)
    store.estimate_coefficients(as_of=as_of)
    assert (
        store.coefficient_for(
            strategy_id="A_pullback_swing",
            regime="trend",
            side="long",
            style="swing",
            as_of=as_of - timedelta(seconds=1),
        )
        is None
    )


# --------------------------------------------------------------------------- raw multiplier


def test_the_raw_multiplier_is_the_measured_q75_over_the_book_cap():
    coefficient = ManagementCoefficient(
        strategy_id="A_pullback_swing",
        regime="trend",
        side="long",
        style="swing",
        mfe_q25_r=0.5,
        mfe_q50_r=1.0,
        mfe_q75_r=1.5,
        mae_q75_r=0.3,
        peak_giveback_q75_r=0.75,
        time_to_peak_q50_seconds=120.0,
        time_to_peak_q75_seconds=240.0,
        sample_count=3,
        n_eff=3.0,
        shrinkage_k=150.0,
        data_digest="d",
        code_digest="c",
        estimated_at=NOW,
        available_at=NOW,
    )
    assert giveback_mult_raw(coefficient, 0.5) == pytest.approx(1.5)
    # No coefficient / unusable denominator -> absence, never a fabricated 1.0.
    assert giveback_mult_raw(None, 0.5) is None
    assert giveback_mult_raw(coefficient, 0.0) is None
    assert giveback_mult_raw(coefficient, float("nan")) is None


# --------------------------------------------------------------------------- single injection point


_SRC_ROOT = Path("00_auto_trade/src/auto_trade")
_DECISION_PLANE_PACKAGES = ("observe", "scenario", "strategy", "entry", "manage", "risk")
_COEFFICIENT_MODULES = (
    "auto_trade.learn.excursion_stats",
    "trade.learn.excursion_stats",
)


def _imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
    return names


def test_the_decision_plane_never_reads_a_coefficient_for_itself():
    """One injection point: the coefficient enters at BIRTH, through the charter, and nowhere else.

    This is NOT the lookahead firewall (nothing here carries post-exit data — that guard lives in
    ``test_attribution_isolation``). It is the birth-immutability contract: a charter is resolved
    once and frozen (``manage/charter`` §4.5), so if ``manage`` (or any other decision-plane package)
    could read a coefficient mid-tick, a live position's thresholds would start drifting under it
    and no audit could say which value produced a given decision. The app lane's charter assembly is
    the ONE reader, and it reads point-in-time at ``intent.created_at``.
    """
    offenders = []
    for package in _DECISION_PLANE_PACKAGES:
        for path in (_SRC_ROOT / package).rglob("*.py"):
            if any(name.startswith(_COEFFICIENT_MODULES) for name in _imports(path)):
                offenders.append(str(path))
    assert offenders == [], (
        "the management-coefficient plane must be read only at charter assembly (app lane), never "
        f"mid-tick by the decision plane: {offenders}"
    )
    # Injection proof: the matcher actually bites (guards against a vacuous pass).
    injected = ast.parse("from auto_trade.learn.excursion_stats import giveback_mult_raw")
    assert any(
        name.startswith(_COEFFICIENT_MODULES)
        for node in ast.walk(injected)
        if isinstance(node, ast.ImportFrom) and node.module
        for name in (node.module,)
    )
