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
import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from auto_trade.research.learn.excursion_stats import (
    DECISION_SAMPLED_BASIS,
    GIVEBACK_K_FLOOR_UNTIL_PROMOTION,
    MARK_PATH_BASIS,
    MIN_CELL_SAMPLE,
    ManagementCoefficient,
    PositionExcursion,
    PositionExcursionConflict,
    SqlitePositionExcursionStore,
    coefficient_evidence,
    derive_excursion,
    derive_mark_path_excursion,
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
    # Birth κ scaling (2026-09-06 κ 정규화 분모). 1.0 = the Turtle anchor (stop == 2 ATR), so the
    # pre-existing fixtures keep normalized == raw give-back and every earlier expectation holds.
    kappa_scale: float | None = 1.0,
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
        kappa_scale=kappa_scale,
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
        # κ 정규화 분모 (2026-09-06): the multiplier is made of the κ-NORMALIZED quantile.
        peak_giveback_norm_q75_r=0.75,
        normalized_sample_count=3,
        normalized_n_eff=3.0,
    )
    assert giveback_mult_raw(coefficient, 0.5) == pytest.approx(1.5)
    # No coefficient / unusable denominator -> absence, never a fabricated 1.0.
    assert giveback_mult_raw(None, 0.5) is None
    assert giveback_mult_raw(coefficient, 0.0) is None
    assert giveback_mult_raw(coefficient, float("nan")) is None
    # A cell whose rows could not be κ-normalized has a RAW quantile but NO multiplier — the raw
    # quantile carries the cohort's average κ and must never feed the cap again.
    unnormalized = replace(
        coefficient, peak_giveback_norm_q75_r=None, normalized_sample_count=0, normalized_n_eff=None
    )
    assert unnormalized.peak_giveback_q75_r == pytest.approx(0.75)
    assert giveback_mult_raw(unnormalized, 0.5) is None


# --------------------------------------------------------------------------- single injection point


_SRC_ROOT = Path("00_auto_trade/src/auto_trade")
_DECISION_PLANE_PACKAGES = ("observe", "scenario", "strategy", "entry", "manage", "risk")
_COEFFICIENT_MODULES = (
    "auto_trade.research.learn.excursion_stats",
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
    injected = ast.parse("from auto_trade.research.learn.excursion_stats import giveback_mult_raw")
    assert any(
        name.startswith(_COEFFICIENT_MODULES)
        for node in ast.walk(injected)
        if isinstance(node, ast.ImportFrom) and node.module
        for name in (node.module,)
    )


# --------------------------------------------------------------------------- κ 정규화 분모 (2026-09-06)


def test_the_multiplier_is_made_of_the_kappa_normalized_quantile_not_the_raw_one(tmp_path):
    """quant S2-4: every position was capped at ``book x kappa_scale_i``, so the RAW cell quantile
    carries the cohort's average κ and the charter multiplied ``kappa_scale`` in again. Dividing
    each row by its OWN birth κ scaling first removes the double count."""
    store = _store(tmp_path)
    # cell A: give-backs (0.48, 0.4, 0.6) under kappa_scale (1.6, 1.0, 1.0) -> normalized (0.3, 0.4, 0.6)
    for index, (giveback, scale) in enumerate(((0.48, 1.6), (0.4, 1.0), (0.6, 1.0))):
        store.record(
            _excursion(
                f"sA-{index}:leg1:BTCUSDT:long", net_r=(0.9, 1.0, 1.1)[index],
                giveback=giveback, kappa_scale=scale,
                opened_minute=index * 60, closed_minute=index * 60 + 30,
            )
        )
    for index, giveback in enumerate((0.1, 0.2, 0.3)):  # a second cell so k is measurable
        store.record(
            _excursion(
                f"sB-{index}:leg1:ETHUSDT:long", strategy_id="B_breakout_swing",
                net_r=(2.9, 3.0, 3.1)[index], giveback=giveback,
                opened_minute=index * 60, closed_minute=index * 60 + 30,
            )
        )
    as_of = NOW + timedelta(days=1)
    assert store.estimate_coefficients(as_of=as_of) == 2
    coefficient = store.coefficient_for(
        strategy_id="A_pullback_swing", regime="trend", side="long", style="swing", as_of=as_of
    )
    # raw type-7 q75 of (0.4, 0.48, 0.6) = 0.54 — still a census fact
    assert coefficient.peak_giveback_q75_r == pytest.approx(0.54)
    # normalized type-7 q75 of (0.3, 0.4, 0.6) = 0.5 — what the multiplier is made of
    assert coefficient.peak_giveback_norm_q75_r == pytest.approx(0.5)
    assert coefficient.normalized_sample_count == 3
    assert giveback_mult_raw(coefficient, 0.5) == pytest.approx(1.0)  # 0.5 / 0.5, not 0.54 / 0.5


def test_rows_without_a_birth_kappa_stay_out_of_the_normalized_quantile_and_out_of_k(tmp_path):
    """A legacy row (no charter census) is never imputed as κ 1.0: it keeps the raw quantile honest
    and is absent from the normalized one AND from the k estimate."""
    store = _store(tmp_path)
    for index, giveback in enumerate((0.2, 0.4, 0.6)):
        store.record(
            _excursion(
                f"sA-{index}:leg1:BTCUSDT:long", net_r=(0.9, 1.0, 1.1)[index],
                giveback=giveback, kappa_scale=None,
                opened_minute=index * 60, closed_minute=index * 60 + 30,
            )
        )
    for index, giveback in enumerate((0.1, 0.2, 0.3)):
        store.record(
            _excursion(
                f"sB-{index}:leg1:ETHUSDT:long", strategy_id="B_breakout_swing",
                net_r=(2.9, 3.0, 3.1)[index], giveback=giveback,
                opened_minute=index * 60, closed_minute=index * 60 + 30,
            )
        )
    as_of = NOW + timedelta(days=1)
    assert store.estimate_coefficients(as_of=as_of) == 2
    legacy = store.coefficient_for(
        strategy_id="A_pullback_swing", regime="trend", side="long", style="swing", as_of=as_of
    )
    assert legacy.peak_giveback_q75_r == pytest.approx(0.5)  # raw census still reported
    assert legacy.peak_giveback_norm_q75_r is None
    assert legacy.normalized_sample_count == 0
    assert giveback_mult_raw(legacy, 0.5) is None  # no multiplier without a normalized quantile
    # Only ONE cell has normalized rows -> Buhlmann-Straub cannot measure k -> None, never a proxy.
    assert legacy.shrinkage_k is None
    modern = store.coefficient_for(
        strategy_id="B_breakout_swing", regime="trend", side="long", style="swing", as_of=as_of
    )
    assert modern.shrinkage_k is None and modern.normalized_sample_count == 3


def test_k_is_measured_on_the_normalized_giveback_not_on_net_r(tmp_path):
    """Identical net-R across cells (a net-R proxy k would be unmeasurable: VHM 0) but distinct
    give-back distributions -> k IS measured, on the quantity the coefficient is made of."""
    store = _store(tmp_path)
    for index, giveback in enumerate((0.2, 0.4, 0.6)):
        store.record(
            _excursion(
                f"sA-{index}:leg1:BTCUSDT:long", net_r=1.0, giveback=giveback,
                opened_minute=index * 60, closed_minute=index * 60 + 30,
            )
        )
    for index, giveback in enumerate((1.2, 1.4, 1.6)):
        store.record(
            _excursion(
                f"sB-{index}:leg1:ETHUSDT:long", strategy_id="B_breakout_swing",
                net_r=1.0, giveback=giveback,
                opened_minute=index * 60, closed_minute=index * 60 + 30,
            )
        )
    as_of = NOW + timedelta(days=1)
    assert store.estimate_coefficients(as_of=as_of) == 2
    coefficient = store.coefficient_for(
        strategy_id="A_pullback_swing", regime="trend", side="long", style="swing", as_of=as_of
    )
    assert coefficient.shrinkage_k is not None and coefficient.shrinkage_k > 0.0


def test_kappa_scale_round_trips_and_is_validated(tmp_path):
    store = _store(tmp_path)
    store.record(_excursion("p:leg1:BTCUSDT:long", net_r=1.0, giveback=0.4, kappa_scale=1.6))
    (row,) = store.excursions(as_of=NOW + timedelta(days=1))
    assert row.kappa_scale == pytest.approx(1.6)
    assert row.peak_giveback_norm_r == pytest.approx(0.25)
    legacy = _excursion("q:leg1:BTCUSDT:long", net_r=1.0, giveback=0.4, kappa_scale=None)
    assert legacy.peak_giveback_norm_r is None
    for bad in (0.0, -1.0, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="kappa_scale"):
            _excursion("r:leg1:BTCUSDT:long", net_r=1.0, giveback=0.4, kappa_scale=bad)


def test_a_legacy_ledger_is_migrated_in_place_and_its_rows_read_as_unnormalized(tmp_path):
    """The live ``learning.sqlite3`` predates the κ columns: opening it must ADD them (keeping every
    row) and read the legacy rows with ``kappa_scale is None`` — not fail, not fabricate 1.0."""
    path = tmp_path / "learning.sqlite3"
    connection = sqlite3.connect(str(path))
    with connection:
        connection.executescript(
            """
            CREATE TABLE position_excursions (
                position_id TEXT PRIMARY KEY, strategy_id TEXT NOT NULL, regime TEXT NOT NULL,
                side TEXT NOT NULL, style TEXT NOT NULL, correlation_cluster TEXT NOT NULL,
                net_r REAL NOT NULL, mfe_r REAL NOT NULL, mae_r REAL NOT NULL,
                peak_giveback_r REAL NOT NULL, time_to_peak_seconds REAL, holding_seconds REAL,
                sample_count INTEGER NOT NULL, opened_at TEXT NOT NULL, closed_at TEXT NOT NULL,
                available_at TEXT NOT NULL, visible_at TEXT, content_digest TEXT NOT NULL
            );
            CREATE TABLE management_coefficients (
                strategy_id TEXT NOT NULL, regime TEXT NOT NULL, side TEXT NOT NULL,
                style TEXT NOT NULL, mfe_q25_r REAL NOT NULL, mfe_q50_r REAL NOT NULL,
                mfe_q75_r REAL NOT NULL, mae_q75_r REAL NOT NULL, peak_giveback_q75_r REAL NOT NULL,
                time_to_peak_q50_seconds REAL, time_to_peak_q75_seconds REAL,
                sample_count INTEGER NOT NULL, n_eff REAL NOT NULL, shrinkage_k REAL,
                data_digest TEXT NOT NULL, code_digest TEXT NOT NULL, estimated_at TEXT NOT NULL,
                available_at TEXT NOT NULL, visible_at TEXT,
                PRIMARY KEY (strategy_id, regime, side, style, data_digest, code_digest)
            );
            """
        )
        connection.execute(
            "INSERT INTO position_excursions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "legacy:leg1:BTCUSDT:long", "A_pullback_swing", "trend", "long", "swing", "btc-beta",
                1.0, 1.0, 0.3, 0.4, 120.0, 1800.0, 6, NOW.isoformat(),
                (NOW + timedelta(minutes=30)).isoformat(), (NOW + timedelta(hours=2)).isoformat(),
                (NOW + timedelta(hours=2)).isoformat(), "legacy-digest",
            ),
        )
    connection.close()

    store = _store(tmp_path)  # opening migrates
    columns = {
        table: {row[1] for row in sqlite3.connect(str(path)).execute(f"PRAGMA table_info({table})")}
        for table in ("position_excursions", "management_coefficients")
    }
    assert "kappa_scale" in columns["position_excursions"]
    assert {"peak_giveback_norm_q75_r", "normalized_sample_count"} <= columns["management_coefficients"]
    rows = store.excursions(as_of=NOW + timedelta(days=1))
    assert [row.position_id for row in rows] == ["legacy:leg1:BTCUSDT:long"]
    assert rows[0].kappa_scale is None and rows[0].peak_giveback_norm_r is None
    # New rows land beside the legacy one with their κ scaling intact.
    store.record(_excursion("new:leg1:BTCUSDT:long", net_r=1.0, giveback=0.4, kappa_scale=0.6))
    assert [row.kappa_scale for row in store.excursions(as_of=NOW + timedelta(days=1))] == [None, 0.6]


# --------------------------------------------------------------------------- REFUTE 반영 (2026-09-06)


def _cohort_two_cells(store, *, net_r_a=(0.9, 1.0, 1.1), net_r_b=(2.9, 3.0, 3.1),
                      giveback_a=(0.2, 0.4, 0.6), giveback_b=(1.2, 1.4, 1.6)):
    for index, giveback in enumerate(giveback_a):
        store.record(
            _excursion(
                f"sA-{index}:leg1:BTCUSDT:long", net_r=net_r_a[index], giveback=giveback,
                opened_minute=index * 60, closed_minute=index * 60 + 30,
            )
        )
    for index, giveback in enumerate(giveback_b):
        store.record(
            _excursion(
                f"sB-{index}:leg1:ETHUSDT:long", strategy_id="B_breakout_swing",
                net_r=net_r_b[index], giveback=giveback,
                opened_minute=index * 60, closed_minute=index * 60 + 30,
            )
        )


def test_a_giveback_measured_k_collapses_and_the_promotion_floor_is_what_keeps_the_weight_small(tmp_path):
    """REFUTE S1-1 reachability: on a give-back-shaped ledger Bühlmann-Straub k is ~0.08 — without a
    floor a 3-position cell would carry ~97% weight. The consumer floors k at the calibration
    plane's documented conservative 150, so the live weight stays where it was (~2% at n=3)."""
    from auto_trade.research.learn.calibration import CalibrationConfig
    from auto_trade.position.charter import _shrinkage_weight

    assert GIVEBACK_K_FLOOR_UNTIL_PROMOTION == CalibrationConfig().shrinkage_k  # drift lock
    store = _store(tmp_path)
    _cohort_two_cells(store)
    as_of = NOW + timedelta(days=1)
    assert store.estimate_coefficients(as_of=as_of) == 2
    coefficient = store.coefficient_for(
        strategy_id="A_pullback_swing", regime="trend", side="long", style="swing", as_of=as_of
    )
    # EPV 0.04 / VHM 0.4867 -> k = 0.082 (measured, stored honestly)
    assert coefficient.shrinkage_k == pytest.approx(0.0822, abs=1e-3)
    assert _shrinkage_weight(3, coefficient.shrinkage_k) > 0.95  # the un-floored hazard
    evidence = coefficient_evidence(coefficient, 0.5)
    assert evidence is not None
    h_raw, n, k = evidence
    assert h_raw == pytest.approx(0.5 / 0.5)  # normalized q75 0.5 over book 0.5
    assert n == 3 and k == GIVEBACK_K_FLOOR_UNTIL_PROMOTION
    assert _shrinkage_weight(n, k) == pytest.approx(3 / 153)  # ~2%: the pre-correction weight


def test_coefficient_evidence_weights_by_the_normalized_cohort_not_the_whole_cell(tmp_path):
    """REFUTE S1-2: 20 legacy rows + 2 normalized rows must NOT weight a 2-sample quantile as 22."""
    store = _store(tmp_path)
    for index in range(20):  # legacy rows: no birth κ
        store.record(
            _excursion(
                f"legacy-{index}:leg1:BTCUSDT:long", net_r=1.0 + 0.01 * index, giveback=0.3,
                kappa_scale=None, opened_minute=index * 60, closed_minute=index * 60 + 30,
            )
        )
    for index in range(2):  # two normalized rows in the same cell
        store.record(
            _excursion(
                f"new-{index}:leg1:BTCUSDT:long", net_r=1.0, giveback=(0.4, 0.6)[index],
                opened_minute=2000 + index * 60, closed_minute=2000 + index * 60 + 30,
            )
        )
    for index in range(3):  # a second cell so k is measurable
        store.record(
            _excursion(
                f"sB-{index}:leg1:ETHUSDT:long", strategy_id="B_breakout_swing",
                net_r=1.0, giveback=(1.2, 1.4, 1.6)[index],
                opened_minute=index * 60, closed_minute=index * 60 + 30,
            )
        )
    as_of = NOW + timedelta(days=2)
    assert store.estimate_coefficients(as_of=as_of) == 2
    coefficient = store.coefficient_for(
        strategy_id="A_pullback_swing", regime="trend", side="long", style="swing", as_of=as_of
    )
    assert coefficient.sample_count == 22 and coefficient.n_eff <= 22.0
    assert coefficient.normalized_sample_count == 2
    assert coefficient.normalized_n_eff is not None and coefficient.normalized_n_eff <= 2.0
    h_raw, n, _k = coefficient_evidence(coefficient, 0.5)
    assert n == 2  # floor(normalized_n_eff), NOT floor(n_eff) == 22
    assert h_raw == pytest.approx(quantile([0.4, 0.6], 0.75) / 0.5)


def test_coefficient_evidence_is_absent_without_k_or_a_normalized_cohort():
    base = dict(
        strategy_id="A_pullback_swing", regime="trend", side="long", style="swing",
        mfe_q25_r=0.5, mfe_q50_r=1.0, mfe_q75_r=1.5, mae_q75_r=0.3, peak_giveback_q75_r=0.75,
        time_to_peak_q50_seconds=None, time_to_peak_q75_seconds=None, sample_count=3, n_eff=3.0,
        data_digest="d", code_digest="c", estimated_at=NOW, available_at=NOW,
    )
    with_all = ManagementCoefficient(
        **base, shrinkage_k=0.05, peak_giveback_norm_q75_r=0.75, normalized_sample_count=3,
        normalized_n_eff=2.4,
    )
    assert coefficient_evidence(with_all, 0.5) == (pytest.approx(1.5), 2, GIVEBACK_K_FLOOR_UNTIL_PROMOTION)
    # a measured k ABOVE the floor is kept as measured
    assert coefficient_evidence(replace(with_all, shrinkage_k=300.0), 0.5)[2] == 300.0
    assert coefficient_evidence(replace(with_all, shrinkage_k=None), 0.5) is None
    assert coefficient_evidence(
        replace(with_all, peak_giveback_norm_q75_r=None, normalized_sample_count=0,
                normalized_n_eff=None), 0.5
    ) is None
    assert coefficient_evidence(replace(with_all, normalized_n_eff=0.4), 0.5) is None  # floor -> 0
    assert coefficient_evidence(None, 0.5) is None
    with pytest.raises(ValueError, match="both or neither"):
        ManagementCoefficient(
            **base, shrinkage_k=1.0, peak_giveback_norm_q75_r=0.75, normalized_sample_count=3,
            normalized_n_eff=None,
        )
    with pytest.raises(ValueError, match="cannot exceed"):
        ManagementCoefficient(
            **base, shrinkage_k=1.0, peak_giveback_norm_q75_r=0.75, normalized_sample_count=3,
            normalized_n_eff=4.0,
        )


def test_a_cell_whose_rows_did_not_change_gets_a_new_row_when_the_global_k_changes(tmp_path):
    """REFUTE S2-4: k is measured across ALL cells, so cell A's estimate must be re-written when cell B
    makes k measurable — the old (cell, data_digest, code_digest) key froze cell A at k=None."""
    store = _store(tmp_path)
    for index, giveback in enumerate((0.2, 0.4, 0.6)):  # cell A alone: k unmeasurable
        store.record(
            _excursion(
                f"sA-{index}:leg1:BTCUSDT:long", net_r=1.0, giveback=giveback,
                opened_minute=index * 60, closed_minute=index * 60 + 30,
            )
        )
    first = NOW + timedelta(days=1)
    assert store.estimate_coefficients(as_of=first) == 1
    frozen = store.coefficient_for(
        strategy_id="A_pullback_swing", regime="trend", side="long", style="swing", as_of=first
    )
    assert frozen.shrinkage_k is None
    for index, giveback in enumerate((1.2, 1.4, 1.6)):  # cell B arrives -> k measurable
        store.record(
            _excursion(
                f"sB-{index}:leg1:ETHUSDT:long", strategy_id="B_breakout_swing", net_r=1.0,
                giveback=giveback, opened_minute=index * 60, closed_minute=index * 60 + 30,
            )
        )
    second = NOW + timedelta(days=2)
    assert store.estimate_coefficients(as_of=second) == 2  # cell A re-written, not skipped
    refreshed = store.coefficient_for(
        strategy_id="A_pullback_swing", regime="trend", side="long", style="swing", as_of=second
    )
    assert refreshed.shrinkage_k is not None and refreshed.data_digest != frozen.data_digest
    # and the same rows + same k stay idempotent
    assert store.estimate_coefficients(as_of=second) == 0


def test_a_legacy_row_is_backfilled_with_kappa_once_and_a_different_kappa_is_refused(tmp_path):
    """REFUTE S2-5: κ is outside the measured content, so a re-present may FILL a missing κ but never
    silently replace one (sealed-input drift fails closed)."""
    store = _store(tmp_path)
    legacy = _excursion("p:leg1:BTCUSDT:long", net_r=1.0, giveback=0.4, kappa_scale=None)
    assert store.record(legacy) is True
    assert store.record(replace(legacy, kappa_scale=1.6)) is False  # backfill, not a new row
    (row,) = store.excursions(as_of=NOW + timedelta(days=1))
    assert row.kappa_scale == pytest.approx(1.6)
    assert store.record(replace(legacy, kappa_scale=1.6)) is False  # identical -> no-op
    with pytest.raises(PositionExcursionConflict, match="kappa_scale"):
        store.record(replace(legacy, kappa_scale=1.0))
    assert store.record(legacy) is False  # a κ-less re-present never erases the stored κ
    (row,) = store.excursions(as_of=NOW + timedelta(days=1))
    assert row.kappa_scale == pytest.approx(1.6)


def test_opening_a_migrated_ledger_twice_is_idempotent(tmp_path):
    """REFUTE S3-8: the in-place migration must survive a second opener (no duplicate-column crash)."""
    _store(tmp_path)
    store = _store(tmp_path)
    store.record(_excursion("p:leg1:BTCUSDT:long", net_r=1.0, giveback=0.4))
    assert len(store.excursions(as_of=NOW + timedelta(days=1))) == 1


# ── U2-4: 마크 경로 계열 (같은 EntryR 단위, 다른 증거) ────────────────────────


def _marks(*pairs):
    return tuple((NOW + timedelta(minutes=minute), price) for minute, price in pairs)


def test_the_two_bases_are_named_and_never_the_same_label():
    """Two measurement systems, two labels — a consumer must always be able to tell them apart."""
    assert DECISION_SAMPLED_BASIS != MARK_PATH_BASIS
    assert derive_excursion((), opened_at=None, peak_favorable_r=None).basis == (
        DECISION_SAMPLED_BASIS
    )
    assert derive_mark_path_excursion(
        (), side="long", per_unit_risk_price=100.0, entry_basis=(),
        opened_at=None, closed_at=None,
    ).basis == MARK_PATH_BASIS


def test_the_mark_path_prices_each_mark_against_the_average_entry_of_its_own_moment():
    """An ADD moves the reference price; it does NOT re-base the risk denominator.

    ENTRY 1 @ 100 then ADD 1 @ 110 makes the average entry 105 from the ADD instant on, exactly as
    ``app/manage_execution._favorable_r`` behaves. The denominator stays the ORIGINAL entry's
    per-unit risk (100), so a proven runner's R is not reset by its own pyramid.
    """
    measures = derive_mark_path_excursion(
        _marks((3, 110.0), (7, 110.0)),
        side="long",
        per_unit_risk_price=100.0,
        entry_basis=((NOW, 100.0), (NOW + timedelta(minutes=5), 105.0)),
        opened_at=NOW,
        closed_at=NOW + timedelta(minutes=10),
    )

    # 110 is +0.10R against the pre-ADD basis and +0.05R against the post-ADD basis.
    assert measures.mfe_r == pytest.approx(0.10)
    assert measures.peak_giveback_r == pytest.approx(0.05)
    assert measures.mae_r == pytest.approx(0.0)
    assert measures.sample_count == 2
    assert measures.coverage == "mark_sampled"


def test_the_mark_path_refuses_instead_of_fabricating_an_excursion():
    """No risk denominator, no basis, no usable mark -> honest absence, never a zero."""
    empty_reasons = (
        dict(per_unit_risk_price=None),
        dict(per_unit_risk_price=0.0),
        dict(entry_basis=()),
        dict(marks=()),
        dict(marks=_marks((3, 0.0))),                       # a non-positive price is not a price
        dict(entry_basis=((NOW + timedelta(minutes=9), 100.0),)),  # basis starts after the mark
    )
    for override in empty_reasons:
        base = dict(
            marks=_marks((3, 110.0)),
            side="long",
            per_unit_risk_price=100.0,
            entry_basis=((NOW, 100.0),),
            opened_at=NOW,
            closed_at=NOW + timedelta(minutes=10),
        )
        base.update(override)
        marks = base.pop("marks")
        measures = derive_mark_path_excursion(marks, **base)
        assert measures.mfe_r is None and measures.mae_r is None
        assert measures.peak_giveback_r is None and measures.sample_count == 0
        assert measures.coverage == "unavailable"
        assert measures.basis == MARK_PATH_BASIS


def test_the_mark_path_mirrors_for_a_short():
    """A favourable move is positive for both sides (the ``favorable_r`` sign contract)."""
    measures = derive_mark_path_excursion(
        _marks((3, 90.0), (6, 120.0)),
        side="short",
        per_unit_risk_price=100.0,
        entry_basis=((NOW, 100.0),),
        opened_at=NOW,
        closed_at=NOW + timedelta(minutes=10),
    )

    assert measures.mfe_r == pytest.approx(0.10)    # price down 10 is +0.10R for a short
    assert measures.mae_r == pytest.approx(0.20)    # price up 20 is -0.20R
    assert measures.peak_giveback_r == pytest.approx(0.30)
    assert measures.max_gap_seconds == pytest.approx(240.0)  # the 4 minutes to the close
