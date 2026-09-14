from __future__ import annotations

import json
import math
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone

import pytest

import auto_trade.research.learn.calibration as calibration
from auto_trade.execution.models import OrderAction
from auto_trade.storage.effect_store import ShadowFillRecord, SqliteEffectStore
from auto_trade.setup.edge import CellKey
from auto_trade.strategies.models import Side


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
    correlation_cluster: str | None = "btc-beta",
    initial_risk_cash: float = 100.0,
    fee_quote: float = 0.0,
    allocated_entry_fee_quote: float = 0.0,
    strategy_id: str | None = "A_pullback_swing",
    regime: str | None = "trend",
    position_side: Side | None = Side.LONG,
    style: str | None = "swing",
) -> ShadowFillRecord:
    return ShadowFillRecord(
        event_id=event_id,
        client_order_id=f"order-{event_id}",
        position_id=position_id,
        action=action,
        side=Side.LONG if action is OrderAction.ENTRY else Side.SHORT,
        strategy_id=strategy_id,
        regime=regime,
        position_side=position_side,
        style=style,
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
        available_at=observed_at,
        funding_complete=True,
    )


def _config():
    assert hasattr(calibration, "CalibrationConfig")
    return calibration.CalibrationConfig(
        prior_net_r=0.0,
        shrinkage_k=1.0,
        minimum_cell_n_eff=1.0,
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


def test_calibration_rejects_future_available_fills_from_an_adversarial_reader(tmp_path):
    cut = NOW + timedelta(minutes=1)
    future = cut + timedelta(hours=1)
    fills = tuple(
        replace(fill, available_at=future) for fill in _closed_position_fills()
    )
    reader = StaticShadowFillReader(fills=fills, calls=[])
    store = calibration.SqliteCalibrationStore(
        tmp_path / "future-fill.sqlite3", config=_config()
    )

    assert store.refresh_from_shadow_fills(reader, as_of=cut) == 0
    assert store.position_outcomes(as_of=cut) == ()


def test_calibration_waits_for_exact_funding_coverage(tmp_path):
    fills = list(_closed_position_fills())
    fills[-1] = replace(fills[-1], funding_complete=False)
    store = calibration.SqliteCalibrationStore(
        tmp_path / "funding-incomplete.sqlite3", config=_config()
    )

    assert store.refresh_from_shadow_fills(
        StaticShadowFillReader(tuple(fills), []),
        as_of=NOW + timedelta(minutes=1),
    ) == 0
    assert store.position_outcomes(as_of=NOW + timedelta(minutes=1)) == ()


def test_outcome_revision_is_not_visible_before_its_postcommit_seal(tmp_path):
    known_at = NOW + timedelta(seconds=3)
    visible_at = NOW + timedelta(minutes=1)
    store = calibration.SqliteCalibrationStore(
        tmp_path / "outcome-visibility.sqlite3",
        config=_config(),
        knowledge_clock=lambda: visible_at,
    )
    assert store.refresh_from_shadow_fills(
        StaticShadowFillReader(_closed_position_fills(), []), as_of=known_at
    ) == 1

    assert store.position_outcomes(as_of=visible_at - timedelta(microseconds=1)) == ()
    assert len(store.position_outcomes(as_of=visible_at)) == 1


def test_refresh_attributes_full_lifecycle_to_immutable_entry_birth_cell(tmp_path):
    """A later ADD approval may use the CURRENT regime without relabelling the position outcome.

    Regression for the live DOGE episode: ENTRY was born in ``transition`` and a later ADD was
    correctly approved in ``trend``. Calibration used to require every fill-local CellKey to match,
    silently dropping the complete +R position. The full economics belong to the immutable ENTRY
    cell, while the ADD's own decision-time CellKey remains untouched evidence.
    """
    path = tmp_path / "calibration.sqlite3"
    birth_key = CellKey("A_pullback_swing", "transition", Side.LONG, "swing")
    position_id = "scenario-mixed-regime:leg1:BTCUSDT:LONG"
    fills = (
        _fill(
            "entry-transition",
            OrderAction.ENTRY,
            1.0,
            NOW,
            net_r=None,
            position_id=position_id,
            regime="transition",
            correlation_cluster="birth-cluster",
        ),
        _fill(
            "add-trend",
            OrderAction.ADD,
            0.5,
            NOW + timedelta(seconds=1),
            net_r=None,
            position_id=position_id,
            regime="trend",
            correlation_cluster="current-cluster",
        ),
        _fill(
            "close-trend",
            OrderAction.PROTECT,
            1.5,
            NOW + timedelta(seconds=2),
            net_r=0.6,
            position_id=position_id,
            regime="trend",
            correlation_cluster=None,
            initial_risk_cash=150.0,
            fee_quote=3.0,
            allocated_entry_fee_quote=1.5,
        ),
    )
    store = calibration.SqliteCalibrationStore(path, config=_config())

    assert store.refresh_from_shadow_fills(
        StaticShadowFillReader(fills, []), as_of=NOW + timedelta(seconds=2)
    ) == 1

    with sqlite3.connect(path) as connection:
        row = connection.execute(
            "SELECT regime, correlation_cluster, net_r, cost_r, source_event_ids "
            "FROM calibration_observations WHERE position_id = ?",
            (position_id,),
        ).fetchone()
    assert row is not None
    assert row[0] == birth_key.regime
    assert row[1] == "birth-cluster"
    assert row[2] == pytest.approx(0.6)
    assert row[3] == pytest.approx(0.03)
    assert tuple(json.loads(row[4])) == (
        "entry-transition",
        "add-trend",
        "close-trend",
    )


def test_position_outcome_ids_respects_event_and_availability_clocks(tmp_path):
    path = tmp_path / "calibration.sqlite3"
    position_id = "scenario-outcome:leg1:BTCUSDT:LONG"
    fills = _closed_position_fills(
        ()
    )
    fills = tuple(
        _fill(
            fill.event_id,
            fill.action,
            fill.quantity,
            fill.observed_at,
            net_r=fill.net_r,
            position_id=position_id,
            initial_risk_cash=fill.initial_risk_cash,
            fee_quote=fill.fee_quote,
            allocated_entry_fee_quote=fill.allocated_entry_fee_quote,
        )
        for fill in fills
    )
    known_at = NOW + timedelta(seconds=10)
    store = calibration.SqliteCalibrationStore(
        path, config=_config(), knowledge_clock=lambda: known_at
    )

    assert store.refresh_from_shadow_fills(
        StaticShadowFillReader(fills, []), as_of=known_at
    ) == 1
    assert store.position_outcome_ids(as_of=known_at - timedelta(microseconds=1)) == ()
    assert store.position_outcome_ids(as_of=known_at) == (position_id,)
    assert store.position_outcomes(as_of=known_at - timedelta(microseconds=1)) == ()
    (outcome,) = store.position_outcomes(as_of=known_at)
    assert outcome.position_id == position_id
    assert outcome.source_event_ids == tuple(fill.event_id for fill in fills)
    assert outcome.available_at == known_at


def test_recovery_fold_is_observation_only_and_idempotent(tmp_path, monkeypatch):
    """Backfill must not turn historical observations into an approval bypass."""
    path = tmp_path / "calibration.sqlite3"
    store = calibration.SqliteCalibrationStore(
        path, config=_config(), knowledge_clock=lambda: NOW + timedelta(seconds=3)
    )
    reader = StaticShadowFillReader(_closed_position_fills(), [])

    def _transition_write_is_forbidden(*args, **kwargs):
        raise AssertionError("recovery must not evaluate or write graduation transitions")

    monkeypatch.setattr(
        store, "_record_transition_if_eligible", _transition_write_is_forbidden
    )

    assert store.recover_observations_from_shadow_fills(
        reader, as_of=NOW + timedelta(seconds=3)
    ) == 1
    assert store.recover_observations_from_shadow_fills(
        reader, as_of=NOW + timedelta(seconds=3)
    ) == 0

    with sqlite3.connect(path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM calibration_observations"
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM calibration_monotonicity"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM calibration_transitions"
        ).fetchone()[0] == 0


def test_recovery_invalidates_an_existing_arm_without_writing_a_transition(tmp_path):
    path = tmp_path / "calibration.sqlite3"
    store = calibration.SqliteCalibrationStore(path, config=_config())
    key = CellKey("A_pullback_swing", "trend", Side.LONG, "swing")
    store.refresh_from_shadow_fills(
        StaticShadowFillReader(_closed_position_fills(), []),
        as_of=NOW + timedelta(seconds=3),
    )
    store.record_monotonicity_verification(
        key,
        verified=True,
        data_as_of=NOW + timedelta(seconds=3),
        observed_at=NOW + timedelta(seconds=4),
        evidence_digest="pre-recovery-proof",
    )
    assert _lookup(store, key, NOW + timedelta(seconds=5)).graduated is True

    recovered_position = "scenario-recovered:leg1:BTCUSDT:LONG"
    recovered = (
        _fill(
            "recovered-entry",
            OrderAction.ENTRY,
            1.0,
            NOW + timedelta(seconds=5),
            net_r=None,
            position_id=recovered_position,
        ),
        _fill(
            "recovered-close",
            OrderAction.PROTECT,
            1.0,
            NOW + timedelta(seconds=6),
            net_r=0.3,
            position_id=recovered_position,
        ),
    )
    assert store.recover_observations_from_shadow_fills(
        StaticShadowFillReader(recovered, []), as_of=NOW + timedelta(seconds=6)
    ) == 1

    with sqlite3.connect(path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM calibration_monotonicity"
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM calibration_transitions"
        ).fetchone()[0] == 1
    assert _lookup(store, key, NOW + timedelta(seconds=7)).graduated is False


@pytest.mark.parametrize(
    ("overrides", "reason"),
    (
        ({"strategy_id": None}, "incomplete_birth_cell_key"),
        ({"regime": None}, "incomplete_birth_cell_key"),
        ({"position_side": None}, "incomplete_birth_cell_key"),
        ({"style": None}, "incomplete_birth_cell_key"),
        ({"correlation_cluster": None}, "incomplete_birth_cluster"),
    ),
)
def test_refresh_abstains_and_warns_once_for_incomplete_birth_facts(
    tmp_path, caplog, overrides, reason
):
    path = tmp_path / "calibration.sqlite3"
    position_id = "scenario-incomplete-birth:leg1:BTCUSDT:LONG"
    entry_kwargs = {
        "position_id": position_id,
        **overrides,
    }
    fills = (
        _fill("entry", OrderAction.ENTRY, 1.0, NOW, net_r=None, **entry_kwargs),
        _fill(
            "close",
            OrderAction.PROTECT,
            1.0,
            NOW + timedelta(seconds=1),
            net_r=-0.2,
            position_id=position_id,
        ),
    )
    store = calibration.SqliteCalibrationStore(path, config=_config())

    with caplog.at_level("WARNING", logger="auto_trade.research.learn.calibration"):
        assert store.refresh_from_shadow_fills(
            StaticShadowFillReader(fills, []), as_of=NOW + timedelta(seconds=1)
        ) == 0
        assert store.refresh_from_shadow_fills(
            StaticShadowFillReader(fills, []), as_of=NOW + timedelta(seconds=1)
        ) == 0

    matches = [record for record in caplog.records if reason in record.message]
    assert len(matches) == 1
    assert position_id in matches[0].message


def test_refresh_accepts_agreeing_multifill_entry_and_missing_later_keys(tmp_path):
    path = tmp_path / "calibration.sqlite3"
    position_id = "scenario-multifill-birth:leg1:BTCUSDT:LONG"
    fills = (
        _fill(
            "entry-part-one",
            OrderAction.ENTRY,
            0.4,
            NOW,
            net_r=None,
            position_id=position_id,
        ),
        _fill(
            "entry-part-two",
            OrderAction.ENTRY,
            0.6,
            NOW + timedelta(microseconds=1),
            net_r=None,
            position_id=position_id,
        ),
        _fill(
            "add-without-approval-cell",
            OrderAction.ADD,
            0.5,
            NOW + timedelta(seconds=1),
            net_r=None,
            position_id=position_id,
            strategy_id=None,
            regime=None,
            position_side=None,
            style=None,
            correlation_cluster=None,
        ),
        _fill(
            "close-without-approval-cell",
            OrderAction.PROTECT,
            1.5,
            NOW + timedelta(seconds=2),
            net_r=0.2,
            position_id=position_id,
            strategy_id=None,
            regime=None,
            position_side=None,
            style=None,
            correlation_cluster=None,
            initial_risk_cash=150.0,
        ),
    )
    store = calibration.SqliteCalibrationStore(path, config=_config())

    assert store.refresh_from_shadow_fills(
        StaticShadowFillReader(fills, []), as_of=NOW + timedelta(seconds=2)
    ) == 1


def test_effect_store_fill_join_keeps_add_regime_separate_from_birth_attribution(
    tmp_path,
):
    runtime_path = tmp_path / "runtime.sqlite3"
    calibration_path = tmp_path / "calibration.sqlite3"
    reader = SqliteEffectStore(runtime_path)
    position_id = "scenario-effect-store:leg1:BTCUSDT:long"

    with sqlite3.connect(runtime_path) as connection:
        for client_order_id, regime, quantity in (
            ("entry-order", "transition", 1.0),
            ("add-order", "trend", 0.5),
            ("close-order", "trend", 1.5),
        ):
            connection.execute(
                """
                INSERT INTO execution_order_facts (
                    client_order_id, scenario_id, leg_id, symbol, position_side,
                    strategy_id, regime, style, leverage, order_kind,
                    correlation_cluster, working_type, order_quantity, initial_risk_cash
                ) VALUES (?, 'scenario-effect-store', 'leg1', 'BTCUSDT', 'long',
                          'A_pullback_swing', ?, 'swing', 1, 'market',
                          'birth-cluster', 'CONTRACT_PRICE', ?, 100.0)
                """,
                (client_order_id, regime, quantity),
            )
        for values in (
            (
                "entry-event",
                "entry-order",
                OrderAction.ENTRY.value,
                "long",
                1.0,
                None,
                None,
                NOW.isoformat(),
            ),
            (
                "add-event",
                "add-order",
                OrderAction.ADD.value,
                "long",
                0.5,
                None,
                None,
                (NOW + timedelta(seconds=1)).isoformat(),
            ),
            (
                "close-event",
                "close-order",
                OrderAction.PROTECT.value,
                "short",
                1.5,
                45.0,
                0.3,
                (NOW + timedelta(seconds=2)).isoformat(),
            ),
        ):
            event_id, client_order_id, action, side, quantity, net_pnl, net_r, observed = values
            connection.execute(
                """
                INSERT INTO shadow_account_fills (
                    event_id, client_order_id, position_id, action, side, quantity,
                    price, realized_pnl, fee_quote, initial_risk_cash,
                        allocated_entry_fee_quote, net_pnl, net_r, observed_at
                        , available_at, funding_complete, base_allocated_funding_quote,
                        base_net_pnl, base_net_r, base_economics_digest,
                        base_funding_complete, visible_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 100.0, 0.0, 0.0, 150.0, 0.0,
                              ?, ?, ?, ?, 1, 0.0, ?, ?, ?, 1, ?)
                    """,
                    (
                        event_id, client_order_id, position_id, action, side, quantity,
                        net_pnl, net_r, observed, observed,
                        net_pnl, net_r, f"economics:{event_id}",
                        datetime.fromisoformat(observed).timestamp(),
                    ),
                )

    fills = reader.read_shadow_fills(as_of=NOW + timedelta(seconds=2))
    assert {fill.regime for fill in fills} == {"transition", "trend"}
    store = calibration.SqliteCalibrationStore(calibration_path, config=_config())
    assert store.refresh_from_shadow_fills(
        reader, as_of=NOW + timedelta(seconds=2)
    ) == 1
    with sqlite3.connect(calibration_path) as connection:
        row = connection.execute(
            "SELECT regime, net_r FROM calibration_observations WHERE position_id = ?",
            (position_id,),
        ).fetchone()
    assert row is not None
    assert row[0] == "transition"
    assert row[1] == pytest.approx(0.3, abs=1e-12)


def test_concurrent_recovery_calls_are_exactly_once(tmp_path):
    path = tmp_path / "calibration.sqlite3"
    store = calibration.SqliteCalibrationStore(path, config=_config())
    reader = StaticShadowFillReader(_closed_position_fills(), [])

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = tuple(
            executor.map(
                lambda _: store.recover_observations_from_shadow_fills(
                    reader, as_of=NOW + timedelta(seconds=3)
                ),
                range(2),
            )
        )

    assert sorted(results) == [0, 1]
    with sqlite3.connect(path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM calibration_observations"
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM calibration_transitions"
        ).fetchone()[0] == 0


def test_refresh_abstains_when_entry_birth_facts_conflict(tmp_path):
    path = tmp_path / "calibration.sqlite3"
    position_id = "scenario-conflicting-birth:leg1:BTCUSDT:LONG"
    fills = (
        _fill(
            "entry-one",
            OrderAction.ENTRY,
            0.5,
            NOW,
            net_r=None,
            position_id=position_id,
            regime="transition",
        ),
        _fill(
            "entry-two",
            OrderAction.ENTRY,
            0.5,
            NOW + timedelta(microseconds=1),
            net_r=None,
            position_id=position_id,
            regime="trend",
        ),
        _fill(
            "close",
            OrderAction.PROTECT,
            1.0,
            NOW + timedelta(seconds=1),
            net_r=-0.2,
            position_id=position_id,
        ),
    )
    store = calibration.SqliteCalibrationStore(path, config=_config())

    assert store.refresh_from_shadow_fills(
        StaticShadowFillReader(fills, []), as_of=NOW + timedelta(seconds=1)
    ) == 0


def test_refresh_abstains_when_reconciled_lifecycle_has_no_entry(tmp_path, caplog):
    path = tmp_path / "calibration.sqlite3"
    position_id = "scenario-missing-entry:leg1:BTCUSDT:LONG"
    fills = (
        _fill(
            "orphan-add",
            OrderAction.ADD,
            1.0,
            NOW,
            net_r=None,
            position_id=position_id,
        ),
        _fill(
            "orphan-close",
            OrderAction.PROTECT,
            1.0,
            NOW + timedelta(seconds=1),
            net_r=-0.2,
            position_id=position_id,
        ),
    )
    store = calibration.SqliteCalibrationStore(path, config=_config())

    with caplog.at_level("WARNING", logger="auto_trade.research.learn.calibration"):
        assert store.refresh_from_shadow_fills(
            StaticShadowFillReader(fills, []), as_of=NOW + timedelta(seconds=1)
        ) == 0

    assert any("missing_birth_entry" in record.message for record in caplog.records)


def test_refresh_abstains_when_entry_clusters_conflict(tmp_path, caplog):
    path = tmp_path / "calibration.sqlite3"
    position_id = "scenario-conflicting-cluster:leg1:BTCUSDT:LONG"
    fills = (
        _fill(
            "entry-cluster-one",
            OrderAction.ENTRY,
            0.5,
            NOW,
            net_r=None,
            position_id=position_id,
            correlation_cluster="cluster-one",
        ),
        _fill(
            "entry-cluster-two",
            OrderAction.ENTRY,
            0.5,
            NOW + timedelta(microseconds=1),
            net_r=None,
            position_id=position_id,
            correlation_cluster="cluster-two",
        ),
        _fill(
            "close",
            OrderAction.PROTECT,
            1.0,
            NOW + timedelta(seconds=1),
            net_r=-0.2,
            position_id=position_id,
        ),
    )
    store = calibration.SqliteCalibrationStore(path, config=_config())

    with caplog.at_level("WARNING", logger="auto_trade.research.learn.calibration"):
        assert store.refresh_from_shadow_fills(
            StaticShadowFillReader(fills, []), as_of=NOW + timedelta(seconds=1)
        ) == 0

    assert any(
        "conflicting_birth_cluster" in record.message for record in caplog.records
    )


def test_refresh_re_records_when_source_events_grow_after_closure(tmp_path):
    """THE LANE-UNBRICK LOCK (2026-07-21): a position that kept filling past its own reconciliation
    (the ghost-position class) must NOT freeze calibration forever — it re-records to the full
    lifecycle. Before the fix every later tick raised ``calibration observation conflict`` and cell
    statistics silently froze for 19h (the calibration worker is non-critical)."""
    path = tmp_path / "calibration.sqlite3"
    store = calibration.SqliteCalibrationStore(
        path, config=_config(), knowledge_clock=lambda: NOW + timedelta(seconds=3)
    )

    assert store.refresh_from_shadow_fills(
        StaticShadowFillReader(_closed_position_fills(), []),
        as_of=NOW + timedelta(seconds=3),
    ) == 1

    # The SAME position later takes another exit fill (append-only growth of its event list).
    grown = _closed_position_fills(
        extra=(
            _fill(
                "add-2",
                OrderAction.ADD,
                1.0,
                NOW + timedelta(seconds=3),
                net_r=None,
            ),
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
    with sqlite3.connect(path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM calibration_outcome_revisions_v2"
        ).fetchone() == (2,)
    (before_growth,) = store.position_outcomes(as_of=NOW + timedelta(seconds=4))
    (after_growth,) = store.position_outcomes(as_of=NOW + timedelta(seconds=5))
    assert before_growth.source_event_ids == ("entry", "close-1")
    assert after_growth.source_event_ids == ("entry", "close-1", "add-2", "close-2")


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
        minimum_cell_n_eff=1.0,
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


def test_late_historical_observation_is_reproved_never_silently_authorized(tmp_path):
    """구계약(늦은 관측 = 무조건 arm 해제)의 취지 보존 + 쳇바퀴 제거 (2026-08-05 유지 기계).

    원칙은 불변: **낡은 proof 는 자기가 보지 못한 데이터셋을 승인하지 못한다.** 달라진 것은
    처리다 — 같은 fold 의 유지 기계가 확장된 cut 전체로 기계 proof 를 새로 계산해, 게이트가
    여전히 통과하면 NEW digest 로 ARMED 재확인 row 를 append 한다(구 proof 재사용 0). 종전엔
    여기서 무조건 bootstrap 으로 떨어져 승인→관측→해제 쳇바퀴가 됐다.
    """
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

    # 게이트가 여전히 통과(둘 다 승자·단조) → 신선한 재-proof 가 NEW digest 로 재승인.
    assert _lookup(store, key, NOW + timedelta(seconds=6)).graduated is True
    with sqlite3.connect(path) as connection:
        proofs = connection.execute(
            "SELECT data_digest FROM calibration_monotonicity ORDER BY id"
        ).fetchall()
        last_transition = connection.execute(
            "SELECT state, data_digest FROM calibration_transitions ORDER BY id DESC LIMIT 1"
        ).fetchone()
    assert len(proofs) == 2  # 구 proof 재사용이 아니라 확장 cut 의 새 proof
    assert proofs[0][0] != proofs[1][0]
    assert last_transition[0] == "armed_tiered"
    assert last_transition[1] == proofs[1][0]  # 승인 digest = 새 데이터셋 digest


def test_band_cut_configuration_makes_ordering_inherent():
    with pytest.raises(ValueError, match="A > B > C"):
        calibration.CalibrationConfig(
            shrinkage_k=150.0,
            minimum_cell_n_eff=100.0,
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


def _sequential_closed_fills(count: int, *, net_r: float = 0.6):
    """``count`` non-overlapping single-cluster positions -> n_eff == count exactly.

    Identical net-R makes the lag-1 autocorrelation term degenerate (denominator 0 -> no decay) and
    the intervals never overlap, so the cluster/concurrency collapse keeps every observation. The
    sample floor is therefore the ONLY dial the test is measuring.
    """
    fills = []
    for index in range(count):
        opened = NOW + timedelta(seconds=index * 2)
        position_id = f"seq-{index}:leg1:BTCUSDT:LONG"
        fills.append(
            _fill(
                f"entry-{index}",
                OrderAction.ENTRY,
                1.0,
                opened,
                net_r=None,
                position_id=position_id,
            )
        )
        fills.append(
            _fill(
                f"close-{index}",
                OrderAction.PROTECT,
                1.0,
                opened + timedelta(seconds=1),
                net_r=net_r,
                position_id=position_id,
            )
        )
    return tuple(fills)


def test_cell_graduation_floor_is_the_multiple_testing_operating_floor(tmp_path):
    """C3: the per-cell arm floor is 100 effective samples, not 20.

    20 had no research authority and no power: at the live dispersion (s ~ 1.2R) a +0.2R edge scores
    t ~ 0.75 there, so a cell could arm on noise. Harvey-Liu-Zhu (RFS 2016) require t > 3 after
    multiple testing -> n >= (3 s / mu)^2. 100 is the operating floor that removes the null-power
    regime; the boundary is asserted behaviourally, not just as a constant.
    """
    assert calibration.CalibrationConfig().minimum_cell_n_eff == 100.0
    key = CellKey("A_pullback_swing", "trend", Side.LONG, "swing")

    for count, expected in ((99, False), (100, True)):
        path = tmp_path / f"floor-{count}.sqlite3"
        store = calibration.SqliteCalibrationStore(
            path,
            config=calibration.CalibrationConfig(
                prior_net_r=0.0,
                shrinkage_k=1.0,
                minimum_cell_n_eff=100.0,
                band_a_min=0.20,
                band_b_min=0.10,
                band_c_min=0.0,
                model_version="test-floor-v1",
            ),
        )
        fills = _sequential_closed_fills(count)
        last_close = max(fill.observed_at for fill in fills)
        assert store.refresh_from_shadow_fills(
            StaticShadowFillReader(fills, []), as_of=last_close
        ) == count
        store.record_monotonicity_verification(
            key,
            verified=True,
            data_as_of=last_close,
            observed_at=last_close + timedelta(seconds=1),
            evidence_digest=f"floor-proof-{count}",
        )
        edge = _lookup(store, key, last_close + timedelta(seconds=2))
        assert edge.graduated is expected
        assert edge.n_eff == pytest.approx(float(count) if expected else 0.0)


def test_derive_shrinkage_k_reproduces_the_buhlmann_identity():
    """k is EPV/VHM = s^2 / tau^2, not a free constant — s=1.2R, tau=0.098R reproduces k~150."""
    within_sd = 1.2
    between_sd = 0.098
    per_cell = 100
    # Within-cell: half at -d, half at +d gives sample variance 2*half*d^2/(n-1) = within_sd^2.
    deviation = math.sqrt(within_sd**2 * (per_cell - 1) / per_cell)
    # The unbiased VHM estimator subtracts EPV/n_bar, so the cell means must carry that back.
    between_variance = between_sd**2 + within_sd**2 / per_cell
    offset = math.sqrt(between_variance / 2.0)
    half = per_cell // 2
    cells = {
        label: tuple([mean - deviation] * half + [mean + deviation] * half)
        for label, mean in (("cell-a", -offset), ("cell-b", offset))
    }

    estimate = calibration.derive_shrinkage_k(cells)

    assert estimate is not None
    assert estimate.cell_count == 2
    assert estimate.observation_count == 2 * per_cell
    assert estimate.epv == pytest.approx(within_sd**2)
    assert estimate.vhm == pytest.approx(between_sd**2)
    assert estimate.shrinkage_k == pytest.approx(within_sd**2 / between_sd**2)
    assert estimate.shrinkage_k == pytest.approx(150.0, rel=0.01)


def test_derive_shrinkage_k_fails_closed_when_between_cell_variance_is_unmeasurable():
    """No fabricated k: an unmeasurable EPV/VHM returns None instead of a plausible number."""
    assert calibration.derive_shrinkage_k({"cell-a": (0.1, -0.1, 0.3, -0.3)}) is None
    assert calibration.derive_shrinkage_k({"cell-a": (0.1,), "cell-b": (0.2,)}) is None
    # Identical cell means -> between-cell spread is pure sampling noise -> VHM <= 0.
    assert (
        calibration.derive_shrinkage_k({"cell-a": (0.1, -0.1), "cell-b": (0.1, -0.1)})
        is None
    )


def _cell_with(mean: float, size: int, *, variance: float = 1.0):
    """A cell of ``size`` net-R values with EXACT sample variance ``variance`` around ``mean``."""
    deviation = math.sqrt(variance * (size - 1) / size)
    half = size // 2
    return tuple([mean - deviation] * half + [mean + deviation] * half)


def test_derive_shrinkage_k_subtracts_short_cell_noise_on_unequal_samples():
    """Cell counts are wildly unequal in practice, and that is where a naive correction invents k.

    A cell mean carries noise EPV/n_i, so two-sample cells scatter hugely even when every cell has
    the SAME true edge. The Buhlmann-Straub correction (weighted grand mean, ``-(r-1) EPV`` in the
    numerator) charges that scatter to noise; the equal-weight form we started from subtracts only
    ``EPV / mean(n_i)`` and reports a confident k for the same data.
    """
    # tau^2 = 0 in truth: the two short cells differ only by sampling noise around the long cell.
    noise_only = {
        "short-a": _cell_with(-0.3, 2),
        "short-b": _cell_with(0.3, 2),
        "long": _cell_with(0.0, 100),
    }
    assert calibration.derive_shrinkage_k(noise_only) is None  # naive form reported k = 16.4

    # A genuine (large) between-cell spread survives the same correction and yields the weighted
    # estimate — locking the Buhlmann-Straub form, whose value differs from the equal-weight one.
    real_spread = {
        "short-a": _cell_with(-1.0, 2),
        "short-b": _cell_with(0.0, 2),
        "long": _cell_with(1.0, 100),
    }
    estimate = calibration.derive_shrinkage_k(real_spread)
    assert estimate is not None
    assert estimate.epv == pytest.approx(1.0)
    assert estimate.vhm == pytest.approx(0.985149, rel=1e-5)
    assert estimate.shrinkage_k == pytest.approx(1.015075, rel=1e-5)


def test_a_stale_instance_cannot_write_graduation_evidence_after_a_rebind(tmp_path):
    """The rebind gate is at WRITE time, not at read/boot time.

    Reproduction of the race the read-time-only check let through: instance A opens the store with
    permissive dials, instance B rebinds the contract (no evidence committed yet), and A then records
    a proof/transition — the store ends up showing B's metadata digest beside a cell armed under A's
    superseded floor. Every evidence write now re-verifies the binding inside its own write lock.
    """
    path = tmp_path / "race.sqlite3"
    key = CellKey("A_pullback_swing", "trend", Side.LONG, "swing")
    stale = calibration.SqliteCalibrationStore(path, config=_config())
    stale.refresh_from_shadow_fills(
        StaticShadowFillReader(_closed_position_fills(), []),
        as_of=NOW + timedelta(seconds=2),
    )
    strict = calibration.SqliteCalibrationStore(
        path,
        config=calibration.CalibrationConfig(
            prior_net_r=0.0,
            shrinkage_k=150.0,
            minimum_cell_n_eff=100.0,
            band_a_min=0.20,
            band_b_min=0.10,
            band_c_min=0.0,
            model_version="test-calibration-strict-v1",
        ),
    )

    with pytest.raises(ValueError, match="rebound under an open store"):
        stale.record_monotonicity_verification(
            key,
            verified=True,
            data_as_of=NOW + timedelta(seconds=2),
            observed_at=NOW + timedelta(seconds=3),
            evidence_digest="stale-instance-proof",
        )

    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        assert connection.execute(
            "SELECT COUNT(*) FROM calibration_monotonicity"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM calibration_transitions"
        ).fetchone()[0] == 0
    assert _lookup(strict, key, NOW + timedelta(seconds=4)).graduated is False


def test_a_stale_instance_cannot_arm_through_the_fold_path_after_a_rebind(tmp_path):
    """Same gate on the OTHER writer: the fold's transition step, not just the proof method."""
    path = tmp_path / "race-fold.sqlite3"
    key = CellKey("A_pullback_swing", "trend", Side.LONG, "swing")
    reader = StaticShadowFillReader(_closed_position_fills(), [])
    stale = calibration.SqliteCalibrationStore(path, config=_config())
    stale.refresh_from_shadow_fills(reader, as_of=NOW + timedelta(seconds=2))
    stale.record_monotonicity_verification(
        key,
        verified=True,
        data_as_of=NOW + timedelta(seconds=2),
        observed_at=NOW + timedelta(seconds=3),
        evidence_digest="proof-before-rebind",
    )
    # Evidence now exists, so a differing config can no longer rebind at all.
    with pytest.raises(ValueError, match="config digest mismatch"):
        calibration.SqliteCalibrationStore(
            path,
            config=calibration.CalibrationConfig(
                prior_net_r=0.0,
                shrinkage_k=150.0,
                minimum_cell_n_eff=100.0,
                band_a_min=0.20,
                band_b_min=0.10,
                band_c_min=0.0,
                model_version="test-calibration-strict-v2",
            ),
        )

    with sqlite3.connect(path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM calibration_transitions"
        ).fetchone()[0] == 1

    # Tamper the metadata digest directly (an out-of-band rebind) and fold a loss that would DEMOTE
    # the cell: the transition write inside the fold transaction must refuse rather than move
    # graduation state under a contract this instance no longer owns.
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE calibration_metadata SET value = ? WHERE key = ?",
            ("someone-elses-config-digest", "calibration_config_digest"),
        )
        connection.commit()
    losing_position = "loser:leg1:BTCUSDT:LONG"
    with_loss = StaticShadowFillReader(
        reader.fills
        + (
            _fill("entry-loss", OrderAction.ENTRY, 1.0, NOW + timedelta(seconds=4),
                  net_r=None, position_id=losing_position),
            _fill("close-loss", OrderAction.PROTECT, 1.0, NOW + timedelta(seconds=5),
                  net_r=-2.0, position_id=losing_position),
        ),
        [],
    )
    with pytest.raises(ValueError, match="rebound under an open store"):
        stale.refresh_from_shadow_fills(with_loss, as_of=NOW + timedelta(seconds=5))
    with sqlite3.connect(path) as connection:
        # The whole fold rolled back: no demotion row, and the losing observation is not recorded
        # either — a stale instance simply stops writing.
        assert connection.execute(
            "SELECT COUNT(*) FROM calibration_transitions"
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM calibration_observations"
        ).fetchone()[0] == 1


def test_statistics_can_segment_a_fee_regime_without_changing_the_live_cut(tmp_path):
    """S2-5: pre/post fee-model observations are averaged into one cell mean forever.

    ``since`` makes a single cost regime interrogable; the default (None) must stay byte-identical to
    the live graduation path, which is what the ``since=None`` equality assertion locks.
    """
    path = tmp_path / "fee-regime.sqlite3"
    key = CellKey("A_pullback_swing", "trend", Side.LONG, "swing")
    store = calibration.SqliteCalibrationStore(path, config=_config())
    cheap_open = NOW
    dear_open = NOW + timedelta(hours=1)
    fills = (
        _fill("entry-cheap", OrderAction.ENTRY, 1.0, cheap_open, net_r=None,
              position_id="cheap:leg1:BTCUSDT:LONG"),
        _fill("close-cheap", OrderAction.PROTECT, 1.0, cheap_open + timedelta(seconds=1),
              net_r=0.4, position_id="cheap:leg1:BTCUSDT:LONG", fee_quote=10.0),
        _fill("entry-dear", OrderAction.ENTRY, 1.0, dear_open, net_r=None,
              position_id="dear:leg1:BTCUSDT:LONG"),
        _fill("close-dear", OrderAction.PROTECT, 1.0, dear_open + timedelta(seconds=1),
              net_r=0.8, position_id="dear:leg1:BTCUSDT:LONG", fee_quote=30.0),
    )
    cut = dear_open + timedelta(seconds=2)
    assert store.refresh_from_shadow_fills(
        StaticShadowFillReader(fills, []), as_of=cut
    ) == 2

    with store._connect() as connection:
        observations = store._observations(connection, key, cut)

    blended = store._statistics(observations)
    assert blended is not None
    assert store._statistics(observations, since=None) == blended
    assert blended.raw_net_r == pytest.approx(0.6)
    assert blended.mean_cost_r == pytest.approx(0.2)

    segmented = store._statistics(observations, since=dear_open)
    assert segmented is not None
    assert segmented.raw_net_r == pytest.approx(0.8)
    assert segmented.mean_cost_r == pytest.approx(0.3)
    assert store._statistics(observations, since=cut) is None


def test_config_rebinds_only_while_no_graduation_evidence_is_committed(tmp_path):
    """A dial change must not brick a store that never committed a proof or a transition.

    The contract digests bind COMMITTED graduation evidence (monotonicity proofs, transitions) to the
    config/code that produced it. With neither table populated they attest to nothing, and raw
    observations are config-independent facts — so a re-theorised dial rebinds (loudly) instead of
    making the runtime unbootable. The moment evidence exists the digest is load-bearing again.
    """
    path = tmp_path / "rebind.sqlite3"
    key = CellKey("A_pullback_swing", "trend", Side.LONG, "swing")
    store = calibration.SqliteCalibrationStore(path, config=_config())
    store.refresh_from_shadow_fills(
        StaticShadowFillReader(_closed_position_fills(), []),
        as_of=NOW + timedelta(seconds=2),
    )
    retheorised = calibration.CalibrationConfig(
        prior_net_r=0.0,
        shrinkage_k=150.0,
        minimum_cell_n_eff=100.0,
        band_a_min=0.20,
        band_b_min=0.10,
        band_c_min=0.0,
        model_version="test-calibration-rebound-v1",
    )

    rebound = calibration.SqliteCalibrationStore(path, config=retheorised)

    with sqlite3.connect(path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM calibration_observations"
        ).fetchone()[0] == 1

    rebound.record_monotonicity_verification(
        key,
        verified=True,
        data_as_of=NOW + timedelta(seconds=2),
        observed_at=NOW + timedelta(seconds=3),
        evidence_digest="rebind-locks-here",
    )
    with pytest.raises(ValueError, match="config digest mismatch"):
        calibration.SqliteCalibrationStore(path, config=_config())


# ── 비용 꼬리(cost_r_tail) — 평균이 아니라 상위 분위 ────────────────────────────────


def _cost_skewed_fills(costs, *, net_r: float = 0.5):
    """One closed position per entry in ``costs``, each paying ``cost * 100`` in exit fees.

    ``initial_risk_cash`` is the default 100, and the store computes ``cost_r = exit fees /
    total_risk_cash``, so the cell's realized cost sample is exactly ``costs``.
    """
    fills = []
    for index, cost in enumerate(costs):
        opened = NOW + timedelta(seconds=index * 2)
        position_id = f"cost-{index}:leg1:BTCUSDT:LONG"
        fills.append(
            _fill(
                f"entry-{index}",
                OrderAction.ENTRY,
                1.0,
                opened,
                net_r=None,
                position_id=position_id,
            )
        )
        fills.append(
            _fill(
                f"close-{index}",
                OrderAction.PROTECT,
                1.0,
                opened + timedelta(seconds=1),
                net_r=net_r,
                position_id=position_id,
                fee_quote=cost * 100.0,
            )
        )
    return tuple(fills)


def _cost_statistics(tmp_path, costs):
    path = tmp_path / f"cost-tail-{len(costs)}.sqlite3"
    key = CellKey("A_pullback_swing", "trend", Side.LONG, "swing")
    store = calibration.SqliteCalibrationStore(path, config=_config())
    fills = _cost_skewed_fills(costs)
    cut = max(fill.observed_at for fill in fills)
    assert store.refresh_from_shadow_fills(
        StaticShadowFillReader(fills, []), as_of=cut
    ) == len(costs)
    with store._connect() as connection:
        observations = store._observations(connection, key, cut)
    return store, key, cut, store._statistics(observations)


def test_upper_order_statistic_never_interpolates_below_an_observed_cost():
    """The q90 tail is an ORDER statistic: it is always a cost that was actually paid."""
    skewed = [0.1, 0.1, 0.1, 0.1, 0.9]

    assert calibration._upper_order_statistic(skewed, 0.9) == 0.9
    assert calibration._upper_order_statistic([0.4], 0.9) == 0.4  # n=1 -> the sample itself
    assert calibration._upper_order_statistic([0.1, 0.3], 0.9) == 0.3
    # Every returned value is a member of the sample (no interpolated in-between value).
    for size in range(1, 12):
        sample = [index / 10.0 for index in range(size)]
        assert calibration._upper_order_statistic(sample, 0.9) in sample


def test_cost_tail_is_the_upper_quantile_not_the_mean(tmp_path):
    """S: a mean cost published as ``cost_r_tail`` understates what the tail branch prices."""
    _, _, _, stats = _cost_statistics(tmp_path, [0.1, 0.1, 0.1, 0.1, 0.9])

    assert stats is not None
    assert stats.mean_cost_r == pytest.approx(0.26)
    assert stats.cost_r_tail == pytest.approx(0.9)
    assert stats.cost_r_tail > stats.mean_cost_r


def test_cost_tail_is_floored_at_the_mean_so_the_edge_identity_cannot_break(tmp_path):
    """A heavy tail can put the q90 ORDER statistic below the arithmetic mean.

    costs = eight 0.0, then 1.0 and 1000.0 -> mean 100.1 but sorted[8] = 1.0. Publishing 1.0 as the
    "tail" would claim the pessimistic branch is CHEAPER than the average trade, and it would break
    ``EdgeEstimate``'s ``net_r_lcb <= net_r_mean`` invariant. The floor keeps both honest.
    """
    costs = [0.0] * 8 + [1.0, 1000.0]
    _, _, _, stats = _cost_statistics(tmp_path, costs)

    assert stats is not None
    assert calibration._upper_order_statistic(costs, 0.9) == 1.0
    assert stats.mean_cost_r == pytest.approx(100.1)
    assert stats.cost_r_tail == pytest.approx(100.1)  # floored at the mean, not 1.0


def test_published_edge_prices_the_cost_tail_in_its_lower_bound(tmp_path):
    """``lookup`` publishes the tail and keeps every ``EdgeEstimate`` invariant exact."""
    store, key, cut, stats = _cost_statistics(tmp_path, [0.1, 0.1, 0.1, 0.1, 0.9])
    store.record_monotonicity_verification(
        key,
        verified=True,
        data_as_of=cut,
        observed_at=cut + timedelta(seconds=1),
        evidence_digest="cost-tail-proof-v1",
    )

    edge = _lookup(store, key, cut + timedelta(seconds=2))

    assert edge.graduated is True
    assert stats is not None
    assert edge.cost_r == pytest.approx(stats.mean_cost_r)
    assert edge.cost_r_tail == pytest.approx(stats.cost_r_tail)
    assert edge.cost_r_tail > edge.cost_r
    # The dataclass already enforces these; asserting them here documents WHICH pair of fields the
    # tail was allowed to move (net_r_lcb down, gross_r_lcb untouched).
    assert edge.gross_r_lcb == pytest.approx(stats.shrunk_lcb + stats.mean_cost_r)
    assert edge.net_r_lcb == pytest.approx(edge.gross_r_lcb - edge.cost_r_tail)
    assert edge.net_r_lcb < stats.shrunk_lcb  # the tail premium bit
    assert edge.net_r_lcb <= edge.net_r_mean


# ── U2-1: 표본 단위 = 캠페인 에피소드 (분할 불변) ─────────────────────────────


@dataclass
class CampaignShadowFillReader(StaticShadowFillReader):
    """A fill reader that ALSO carries the recorded campaign relation (the effect store does)."""

    campaigns: tuple[dict, ...] = ()

    def read_trade_campaigns(self, *, as_of: datetime):
        return self.campaigns


def _closed_position(
    position_id: str,
    *,
    opened_at: datetime,
    closed_at: datetime,
    net_r: float,
    risk_cash: float,
    cost_r: float = 0.02,
) -> tuple[ShadowFillRecord, ...]:
    """One fully closed position: a funded ENTRY and the REDUCE that realizes it."""
    return (
        _fill(
            f"{position_id}-entry",
            OrderAction.ENTRY,
            1.0,
            opened_at,
            net_r=None,
            position_id=position_id,
            initial_risk_cash=risk_cash,
        ),
        _fill(
            f"{position_id}-exit",
            OrderAction.REDUCE,
            1.0,
            closed_at,
            net_r=net_r,
            position_id=position_id,
            initial_risk_cash=risk_cash,
            fee_quote=cost_r * risk_cash,
        ),
    )


def _cell_statistics(tmp_path, name, fills, campaigns=()):
    store = calibration.SqliteCalibrationStore(
        tmp_path / f"{name}.sqlite3", config=_config()
    )
    reader = CampaignShadowFillReader(tuple(fills), [], tuple(campaigns))
    store.refresh_from_shadow_fills(reader, as_of=NOW)
    key = CellKey("A_pullback_swing", "trend", Side.LONG, "swing")
    with store._connect() as connection:
        observations = store._observations(connection, key, NOW)
    return store, observations


def _profit_factor(episodes):
    """PF on the SAME grain the cell samples: sum of winning R over |sum of losing R|."""
    wins = sum(episode.net_r for episode in episodes if episode.net_r > 0)
    losses = -sum(episode.net_r for episode in episodes if episode.net_r < 0)
    return wins / losses if losses > 0 else None


def _split_campaign_fills(*, legs: int, opened_at: datetime, closed_at: datetime):
    """One winning campaign legged into ``legs`` equal-R positions spanning [opened, closed]."""
    span = (closed_at - opened_at) / legs
    fills: list[ShadowFillRecord] = []
    position_ids: list[str] = []
    for index in range(legs):
        position_id = f"camp-win-{index:03d}:leg1:BTCUSDT:LONG"
        position_ids.append(position_id)
        leg_open = opened_at + span * index
        fills.extend(
            _closed_position(
                position_id,
                opened_at=leg_open,
                closed_at=leg_open + span,
                net_r=1.0,
                risk_cash=100.0 / legs,
            )
        )
    campaign = {
        "trade_campaign_id": "camp-win",
        "layers": [
            {"parent_position_id": position_id} for position_id in position_ids
        ],
    }
    return tuple(fills), (campaign,)


def test_campaign_split_moves_the_cell_mean_when_rows_are_the_sample_unit(tmp_path):
    """The defect this slice closes, made executable (U2-1, reviewer counter-example).

    Three independent outcomes -1R, -1R, +1R average -0.333R. Legging the WINNER into 100 equal-R
    positions changes no cash whatsoever, yet a mean taken over position ROWS reports +0.961R — the
    cell's measured edge becomes a function of how the campaign happened to be cut. Without the
    campaign relation there is nothing to group by, so this is what the row grain still produces.
    """
    losers = (
        _closed_position(
            "lossA:leg1:BTCUSDT:LONG",
            opened_at=NOW - timedelta(hours=9),
            closed_at=NOW - timedelta(hours=8),
            net_r=-1.0,
            risk_cash=100.0,
        )
        + _closed_position(
            "lossB:leg1:BTCUSDT:LONG",
            opened_at=NOW - timedelta(hours=7),
            closed_at=NOW - timedelta(hours=6),
            net_r=-1.0,
            risk_cash=100.0,
        )
    )
    split, _campaigns = _split_campaign_fills(
        legs=100,
        opened_at=NOW - timedelta(hours=5),
        closed_at=NOW - timedelta(hours=4),
    )

    _store, ungrouped = _cell_statistics(tmp_path, "ungrouped", losers + split)
    store = _store
    stats = store._statistics(ungrouped)

    assert len(ungrouped) == 102
    assert stats is not None
    assert stats.raw_net_r == pytest.approx(98.0 / 102.0)  # +0.9608, not -0.3333


def test_campaign_episode_grain_is_invariant_to_how_the_campaign_was_legged(tmp_path):
    """Same cash, 1 position or 100: expectancy, PF, variance-fed LCB and n_eff must not move.

    The winning campaign is the SAME +100 quote on the SAME 100 risk over the SAME interval; only
    the number of rows it arrived in differs. Every statistic is asserted, not just the mean,
    because the LCB (variance) and ``n_eff`` are what the graduation gates actually read.
    """
    losers = (
        _closed_position(
            "lossA:leg1:BTCUSDT:LONG",
            opened_at=NOW - timedelta(hours=9),
            closed_at=NOW - timedelta(hours=8),
            net_r=-1.0,
            risk_cash=100.0,
        )
        + _closed_position(
            "lossB:leg1:BTCUSDT:LONG",
            opened_at=NOW - timedelta(hours=7),
            closed_at=NOW - timedelta(hours=6),
            net_r=-1.0,
            risk_cash=100.0,
        )
    )
    whole = _closed_position(
        "camp-win-000:leg1:BTCUSDT:LONG",
        opened_at=NOW - timedelta(hours=5),
        closed_at=NOW - timedelta(hours=4),
        net_r=1.0,
        risk_cash=100.0,
    )
    split, campaigns = _split_campaign_fills(
        legs=100,
        opened_at=NOW - timedelta(hours=5),
        closed_at=NOW - timedelta(hours=4),
    )

    unsplit_store, unsplit_rows = _cell_statistics(
        tmp_path, "unsplit", losers + whole
    )
    split_store, split_rows = _cell_statistics(
        tmp_path, "split", losers + split, campaigns
    )

    assert len(unsplit_rows) == 3 and len(split_rows) == 102
    unsplit_episodes = unsplit_store._episodes(unsplit_rows)
    split_episodes = split_store._episodes(split_rows)
    assert len(unsplit_episodes) == 3 and len(split_episodes) == 3

    unsplit_stats = unsplit_store._statistics(unsplit_rows)
    split_stats = split_store._statistics(split_rows)
    assert unsplit_stats is not None and split_stats is not None

    # Expectancy: the honest -1/3, unchanged by the legging.
    assert unsplit_stats.raw_net_r == pytest.approx(-1.0 / 3.0)
    assert split_stats.raw_net_r == pytest.approx(unsplit_stats.raw_net_r)
    # Cost, the variance-fed lower bound, the shrunk point estimate and n_eff all follow.
    assert split_stats.mean_cost_r == pytest.approx(unsplit_stats.mean_cost_r)
    assert split_stats.cost_r_tail == pytest.approx(unsplit_stats.cost_r_tail)
    assert split_stats.shrunk_net_r == pytest.approx(unsplit_stats.shrunk_net_r)
    assert split_stats.shrunk_lcb == pytest.approx(unsplit_stats.shrunk_lcb)
    assert split_stats.n_eff == pytest.approx(unsplit_stats.n_eff)
    # PF on the same grain: +1R of wins against 2R of losses either way.
    assert _profit_factor(split_episodes) == pytest.approx(
        _profit_factor(unsplit_episodes)
    )
    assert _profit_factor(unsplit_episodes) == pytest.approx(0.5)


def test_split_campaign_episode_carries_every_member_row_in_the_proof_digest(tmp_path):
    """Aggregating the VALUE must not erase WHICH rows produced it.

    A re-legged campaign is a different sample even when its aggregate is identical, so the episode
    keeps every member ``position_id`` and the data digest — what a monotonicity proof binds to —
    differs between the two leggings even though the statistics do not.
    """
    opened_at, closed_at = NOW - timedelta(hours=5), NOW - timedelta(hours=4)
    whole = _closed_position(
        "camp-win-000:leg1:BTCUSDT:LONG",
        opened_at=opened_at,
        closed_at=closed_at,
        net_r=1.0,
        risk_cash=100.0,
    )
    split, campaigns = _split_campaign_fills(
        legs=4, opened_at=opened_at, closed_at=closed_at
    )

    unsplit_store, unsplit_rows = _cell_statistics(
        tmp_path, "digest-unsplit", whole
    )
    split_store, split_rows = _cell_statistics(
        tmp_path, "digest-split", split, campaigns
    )

    (episode,) = split_store._episodes(split_rows)
    assert episode.episode_id == "camp-win"
    assert len(episode.position_ids) == 4
    assert episode.net_r == pytest.approx(1.0)
    assert episode.opened_at == unsplit_rows[0]["opened_at"]
    assert episode.observed_at == unsplit_rows[0]["observed_at"]
    assert split_store._data_digest(split_rows) != unsplit_store._data_digest(
        unsplit_rows
    )


def test_legacy_rows_without_a_recorded_risk_denominator_stay_position_episodes(tmp_path):
    """No campaign relation (and no ``risk_cash``) → the pre-slice grain, byte-for-byte."""
    store, rows = _cell_statistics(
        tmp_path,
        "legacy",
        _closed_position(
            "solo:leg1:BTCUSDT:LONG",
            opened_at=NOW - timedelta(hours=3),
            closed_at=NOW - timedelta(hours=2),
            net_r=0.5,
            risk_cash=100.0,
        ),
    )
    with store._connect() as connection:
        connection.execute(
            "UPDATE calibration_observations SET risk_cash = NULL, episode_id = NULL"
        )
        connection.commit()
        legacy = store._observations(connection, CellKey(
            "A_pullback_swing", "trend", Side.LONG, "swing"
        ), NOW)

    (episode,) = store._episodes(legacy)
    assert episode.episode_id == "solo:leg1:BTCUSDT:LONG"
    assert episode.position_ids == ("solo:leg1:BTCUSDT:LONG",)
    assert episode.net_r == pytest.approx(0.5)
