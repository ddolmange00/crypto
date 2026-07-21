from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import pytest

import auto_trade.learn.calibration as calibration
from auto_trade.execute.models import OrderAction
from auto_trade.infra.effect_store import ShadowFillRecord
from auto_trade.scenario.edge import CellKey
from auto_trade.strategy.models import Side


NOW = datetime(2026, 7, 17, 10, tzinfo=timezone.utc)


@dataclass
class StaticShadowFillReader:
    fills: tuple[ShadowFillRecord, ...]
    calls: list[datetime]

    def read_shadow_fills(self, *, as_of: datetime):
        self.calls.append(as_of)
        # Deliberately return every row. CalibrationStore must independently
        # enforce its point-in-time boundary instead of trusting an adapter.
        return self.fills


def _fill(
    event_id: str,
    action: OrderAction,
    quantity: float,
    observed_at: datetime,
    *,
    net_r: float | None,
    position_id: str = "scenario-1:leg1:BTCUSDT:LONG",
    correlation_cluster: str = "btc-beta",
    initial_risk_cash: float = 100.0,
    fee_quote: float = 0.0,
    allocated_entry_fee_quote: float = 0.0,
) -> ShadowFillRecord:
    return ShadowFillRecord(
        event_id=event_id,
        client_order_id=f"order-{event_id}",
        position_id=position_id,
        action=action,
        side=Side.LONG if action is OrderAction.ENTRY else Side.SHORT,
        strategy_id="A_pullback_swing",
        regime="trend",
        position_side=Side.LONG,
        style="swing",
        correlation_cluster=correlation_cluster,
        quantity=quantity,
        price=100.0,
        realized_pnl=0.0,
        fee_quote=fee_quote,
        initial_risk_cash=initial_risk_cash,
        allocated_entry_fee_quote=allocated_entry_fee_quote,
        net_pnl=None if net_r is None else net_r * initial_risk_cash,
        net_r=net_r,
        observed_at=observed_at,
    )


def _config():
    assert hasattr(calibration, "CalibrationConfig")
    return calibration.CalibrationConfig(
        prior_net_r=0.0,
        shrinkage_k=1.0,
        minimum_n_eff=1.0,
        band_a_min=0.20,
        band_b_min=0.10,
        band_c_min=0.0,
        model_version="test-calibration-v1",
    )


def _lookup(store, key: CellKey, now: datetime):
    return store.lookup(
        key,
        now,
        scenario_id="scenario-live-1",
        liquidity_state="normal",
        expires_at=now + timedelta(hours=1),
        capacity_notional=50_000.0,
    )


def _closed_position_fills(extra=()):
    """entry + exits that fully reconcile — optionally with MORE exits appended after closure."""
    base = (
        _fill("entry", OrderAction.ENTRY, 1.0, NOW, net_r=None),
        _fill(
            "close-1",
            OrderAction.PROTECT,
            1.0,
            NOW + timedelta(seconds=2),
            net_r=0.4,
            initial_risk_cash=60.0,
            fee_quote=3.0,
            allocated_entry_fee_quote=1.0,
        ),
    )
    return base + tuple(extra)


def test_refresh_re_records_when_source_events_grow_after_closure(tmp_path):
    """THE LANE-UNBRICK LOCK (2026-07-21): a position that kept filling past its own reconciliation
    (the ghost-position class) must NOT freeze calibration forever — it re-records to the full
    lifecycle. Before the fix every later tick raised ``calibration observation conflict`` and cell
    statistics silently froze for 19h (the calibration worker is non-critical)."""
    path = tmp_path / "calibration.sqlite3"
    store = calibration.SqliteCalibrationStore(path, config=_config())

    assert store.refresh_from_shadow_fills(
        StaticShadowFillReader(_closed_position_fills(), []),
        as_of=NOW + timedelta(seconds=3),
    ) == 1

    # The SAME position later takes another exit fill (append-only growth of its event list).
    grown = _closed_position_fills(
        extra=(
            _fill(
                "close-2",
                OrderAction.REDUCE,
                1.0,
                NOW + timedelta(seconds=4),
                net_r=-0.5,
                initial_risk_cash=60.0,
            ),
        )
    )
    # Must not raise — the lane keeps running.
    store.refresh_from_shadow_fills(
        StaticShadowFillReader(grown, []), as_of=NOW + timedelta(seconds=5)
    )


def test_refresh_still_fails_closed_on_a_diverged_observation(tmp_path):
    """Divergence (same event set, changed value) is real point-in-time corruption — still raises."""
    path = tmp_path / "calibration.sqlite3"
    store = calibration.SqliteCalibrationStore(path, config=_config())
    assert store.refresh_from_shadow_fills(
        StaticShadowFillReader(_closed_position_fills(), []),
        as_of=NOW + timedelta(seconds=3),
    ) == 1

    diverged = (
        _fill("entry", OrderAction.ENTRY, 1.0, NOW, net_r=None),
        _fill(
            "close-1",
            OrderAction.PROTECT,
            1.0,
            NOW + timedelta(seconds=2),
            net_r=0.9,  # same events, DIFFERENT outcome -> corruption
            initial_risk_cash=60.0,
            fee_quote=3.0,
            allocated_entry_fee_quote=1.0,
        ),
    )
    with pytest.raises(ValueError, match="calibration observation conflict"):
        store.refresh_from_shadow_fills(
            StaticShadowFillReader(diverged, []), as_of=NOW + timedelta(seconds=5)
        )


def test_calibration_store_is_point_in_time_cell_local_and_durable(tmp_path):
    assert hasattr(calibration, "SqliteCalibrationStore")
    path = tmp_path / "calibration.sqlite3"
    key = CellKey("A_pullback_swing", "trend", Side.LONG, "swing")
    reader = StaticShadowFillReader(
        (
            _fill("entry", OrderAction.ENTRY, 1.0, NOW, net_r=None),
            _fill(
                "partial",
                OrderAction.REDUCE,
                0.4,
                NOW + timedelta(seconds=1),
                net_r=0.2,
                initial_risk_cash=40.0,
                fee_quote=2.0,
                allocated_entry_fee_quote=1.0,
            ),
            _fill(
                "close",
                OrderAction.PROTECT,
                0.6,
                NOW + timedelta(seconds=2),
                net_r=0.4,
                initial_risk_cash=60.0,
                fee_quote=3.0,
                allocated_entry_fee_quote=1.0,
            ),
        ),
        [],
    )
    store = calibration.SqliteCalibrationStore(path, config=_config())

    # The final close is in the future at this cut, so no incomplete outcome
    # may enter calibration even though the adapter returned it.
    assert store.refresh_from_shadow_fills(
        reader, as_of=NOW + timedelta(seconds=1)
    ) == 0
    assert _lookup(store, key, NOW + timedelta(seconds=1)).n_eff == 0.0

    assert store.refresh_from_shadow_fills(
        reader, as_of=NOW + timedelta(seconds=2)
    ) == 1
    before_proof = _lookup(store, key, NOW + timedelta(seconds=2))
    assert before_proof.graduated is False
    assert before_proof.n_eff == 0.0

    store.record_monotonicity_verification(
        key,
        verified=True,
        data_as_of=NOW + timedelta(seconds=2),
        observed_at=NOW + timedelta(seconds=3),
        evidence_digest="monotonic-walk-forward-v1",
    )
    at_transition = _lookup(store, key, NOW + timedelta(seconds=3))
    edge = _lookup(store, key, NOW + timedelta(seconds=3, microseconds=1))

    # The transition cannot affect a decision at its own timestamp. The two
    # exit rows are one risk-weighted position outcome: raw net-R is
    # (0.2*40 + 0.4*60)/100 = 0.32; n=1,k=1 shrinks it to 0.16.
    assert at_transition.graduated is False
    assert edge.graduated is True
    assert edge.n_eff == 1.0
    assert edge.net_r_mean == pytest.approx(0.16)
    assert edge.cost_r == pytest.approx(0.07)
    assert edge.calibration_band == "B"
    assert edge.cell_key == key

    other = CellKey("A_pullback_swing", "range", Side.LONG, "swing")
    assert _lookup(store, other, NOW + timedelta(seconds=4)).graduated is False

    restarted = calibration.SqliteCalibrationStore(path, config=_config())
    assert _lookup(
        restarted, key, NOW + timedelta(seconds=3, microseconds=1)
    ) == edge

    with sqlite3.connect(path) as connection:
        transition = connection.execute(
            """
            SELECT code_digest, data_digest, config_digest
            FROM calibration_transitions
            """
        ).fetchone()
        proof_digest = connection.execute(
            "SELECT data_digest FROM calibration_monotonicity"
        ).fetchone()[0]
    assert transition is not None
    assert all(value for value in transition)
    assert transition[1] == proof_digest


def test_concurrent_same_cluster_positions_are_not_raw_n(tmp_path):
    path = tmp_path / "calibration.sqlite3"
    key = CellKey("A_pullback_swing", "trend", Side.LONG, "swing")
    fills = []
    for suffix in ("one", "two"):
        position_id = f"scenario-{suffix}:leg1:BTCUSDT:LONG"
        fills.extend(
            (
                _fill(
                    f"entry-{suffix}",
                    OrderAction.ENTRY,
                    1.0,
                    NOW,
                    net_r=None,
                    position_id=position_id,
                ),
                _fill(
                    f"close-{suffix}",
                    OrderAction.PROTECT,
                    1.0,
                    NOW + timedelta(seconds=1),
                    net_r=0.6,
                    position_id=position_id,
                ),
            )
        )
    store = calibration.SqliteCalibrationStore(path, config=_config())
    store.refresh_from_shadow_fills(
        StaticShadowFillReader(tuple(fills), []),
        as_of=NOW + timedelta(seconds=1),
    )
    store.record_monotonicity_verification(
        key,
        verified=True,
        data_as_of=NOW + timedelta(seconds=1),
        observed_at=NOW + timedelta(seconds=2),
        evidence_digest="same-cluster-concurrency-v1",
    )

    edge = _lookup(store, key, NOW + timedelta(seconds=3))
    assert edge.graduated is True
    assert edge.n_eff == pytest.approx(1.0)


def test_negative_cell_does_not_arm_and_config_cannot_silently_change(tmp_path):
    path = tmp_path / "calibration.sqlite3"
    key = CellKey("A_pullback_swing", "trend", Side.LONG, "swing")
    store = calibration.SqliteCalibrationStore(path, config=_config())
    store.refresh_from_shadow_fills(
        StaticShadowFillReader(
            (
                _fill("entry", OrderAction.ENTRY, 1.0, NOW, net_r=None),
                _fill(
                    "close",
                    OrderAction.PROTECT,
                    1.0,
                    NOW + timedelta(seconds=1),
                    net_r=-0.2,
                ),
            ),
            [],
        ),
        as_of=NOW + timedelta(seconds=1),
    )
    store.record_monotonicity_verification(
        key,
        verified=True,
        data_as_of=NOW + timedelta(seconds=1),
        observed_at=NOW + timedelta(seconds=2),
        evidence_digest="negative-cell-proof-v1",
    )
    assert _lookup(store, key, NOW + timedelta(seconds=3)).graduated is False

    changed = calibration.CalibrationConfig(
        prior_net_r=0.0,
        shrinkage_k=2.0,
        minimum_n_eff=1.0,
        band_a_min=0.20,
        band_b_min=0.10,
        band_c_min=0.0,
        model_version="test-calibration-v2",
    )
    with pytest.raises(ValueError, match="config digest mismatch"):
        calibration.SqliteCalibrationStore(path, config=changed)


def test_monotonicity_proof_is_pit_bound_and_same_timestamp_conflicts(tmp_path):
    path = tmp_path / "calibration.sqlite3"
    key = CellKey("A_pullback_swing", "trend", Side.LONG, "swing")
    store = calibration.SqliteCalibrationStore(path, config=_config())

    with pytest.raises(ValueError, match="data_as_of"):
        store.record_monotonicity_verification(
            key,
            verified=True,
            data_as_of=NOW + timedelta(seconds=2),
            observed_at=NOW + timedelta(seconds=1),
            evidence_digest="backdated-proof",
        )

    store.record_monotonicity_verification(
        key,
        verified=True,
        data_as_of=NOW,
        observed_at=NOW + timedelta(seconds=1),
        evidence_digest="proof-v1",
    )
    with pytest.raises(ValueError, match="conflicting monotonicity proof"):
        store.record_monotonicity_verification(
            key,
            verified=False,
            data_as_of=NOW,
            observed_at=NOW + timedelta(seconds=1),
            evidence_digest="proof-v2",
        )


def test_demotion_requires_a_newer_explicit_proof_before_rearming(tmp_path):
    path = tmp_path / "calibration.sqlite3"
    key = CellKey("A_pullback_swing", "trend", Side.LONG, "swing")
    store = calibration.SqliteCalibrationStore(path, config=_config())
    reader = StaticShadowFillReader(
        (
            _fill("entry", OrderAction.ENTRY, 1.0, NOW, net_r=None),
            _fill(
                "close",
                OrderAction.PROTECT,
                1.0,
                NOW + timedelta(seconds=1),
                net_r=0.6,
            ),
        ),
        [],
    )
    store.refresh_from_shadow_fills(reader, as_of=NOW + timedelta(seconds=1))
    store.record_monotonicity_verification(
        key,
        verified=True,
        data_as_of=NOW + timedelta(seconds=1),
        observed_at=NOW + timedelta(seconds=2),
        evidence_digest="arm-v1",
    )
    assert _lookup(store, key, NOW + timedelta(seconds=3)).graduated is True

    store.record_monotonicity_verification(
        key,
        verified=False,
        data_as_of=NOW + timedelta(seconds=1),
        observed_at=NOW + timedelta(seconds=4),
        evidence_digest="demote-v1",
    )
    assert _lookup(store, key, NOW + timedelta(seconds=5)).graduated is False
    store.refresh_from_shadow_fills(reader, as_of=NOW + timedelta(seconds=5))
    assert _lookup(store, key, NOW + timedelta(seconds=6)).graduated is False

    store.record_monotonicity_verification(
        key,
        verified=True,
        data_as_of=NOW + timedelta(seconds=5),
        observed_at=NOW + timedelta(seconds=7),
        evidence_digest="rearm-v2",
    )
    assert _lookup(store, key, NOW + timedelta(seconds=7)).graduated is False
    assert _lookup(store, key, NOW + timedelta(seconds=8)).graduated is True


def test_late_historical_observation_invalidates_old_proof_data_digest(tmp_path):
    path = tmp_path / "calibration.sqlite3"
    key = CellKey("A_pullback_swing", "trend", Side.LONG, "swing")
    first_position = "scenario-one:leg1:BTCUSDT:LONG"
    first = (
        _fill(
            "entry-one",
            OrderAction.ENTRY,
            1.0,
            NOW,
            net_r=None,
            position_id=first_position,
        ),
        _fill(
            "close-one",
            OrderAction.PROTECT,
            1.0,
            NOW + timedelta(seconds=1),
            net_r=0.6,
            position_id=first_position,
        ),
    )
    store = calibration.SqliteCalibrationStore(path, config=_config())
    store.refresh_from_shadow_fills(
        StaticShadowFillReader(first, []), as_of=NOW + timedelta(seconds=2)
    )
    store.record_monotonicity_verification(
        key,
        verified=True,
        data_as_of=NOW + timedelta(seconds=2),
        observed_at=NOW + timedelta(seconds=3),
        evidence_digest="proof-before-late-history",
    )
    assert _lookup(store, key, NOW + timedelta(seconds=4)).graduated is True

    late_position = "scenario-late:leg1:ETHUSDT:LONG"
    late_history = first + (
        _fill(
            "entry-late",
            OrderAction.ENTRY,
            1.0,
            NOW + timedelta(microseconds=1),
            net_r=None,
            position_id=late_position,
            correlation_cluster="eth-beta",
        ),
        _fill(
            "close-late",
            OrderAction.PROTECT,
            1.0,
            NOW + timedelta(seconds=1, microseconds=1),
            net_r=0.6,
            position_id=late_position,
            correlation_cluster="eth-beta",
        ),
    )
    store.refresh_from_shadow_fills(
        StaticShadowFillReader(late_history, []), as_of=NOW + timedelta(seconds=5)
    )

    assert _lookup(store, key, NOW + timedelta(seconds=6)).graduated is False


def test_band_cut_configuration_makes_ordering_inherent():
    with pytest.raises(ValueError, match="A > B > C"):
        calibration.CalibrationConfig(
            shrinkage_k=150.0,
            minimum_n_eff=20.0,
            band_a_min=0.10,
            band_b_min=0.20,
            band_c_min=0.0,
        )


def test_band_cut_boundaries_are_deterministic_and_c_is_not_a_dead_dial(tmp_path):
    store = calibration.SqliteCalibrationStore(
        tmp_path / "bands.sqlite3", config=_config()
    )
    assert store._band(0.20) == "A"
    assert store._band(0.10) == "B"
    assert store._band(0.0) == "C"
    assert store._band(-1e-12) is None
