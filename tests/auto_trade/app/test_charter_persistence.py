"""S1 — the entry fill resolves and persists the charter; nothing changes its behaviour.

Three obligations of a measurement-only slice, all end-to-end against the REAL durable stores:

1. the charter exists exactly when it can (stamped with the fill, in the fill's own transaction) and
   is IMMUTABLE afterwards (the marker's first-write-wins);
2. an existing database — a row created before the columns existed — opens, migrates, and keeps
   reading as an uncharted position;
3. behaviour diff ZERO: the manage decision taken with a charter present is identical to the one
   taken without it, and the journal row differs only by the census keys.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import replace
from types import SimpleNamespace

import pytest

from auto_trade.storage.effect_store import SqliteEffectStore
from auto_trade.storage.scenario_store import SqliteScenarioStore
from auto_trade.position.payoff import PayoffConfig
from auto_trade.position.charter import (
    CharterBook,
    charter_digest,
    charter_payload,
    deserialize_charter,
    resolve_management_charter,
    serialize_charter,
)
from auto_trade.setup.models import ExitStyle, ManagementCharterSpec, ThesisKind
from tests.auto_trade.app.test_entry_execution import _build
from tests.auto_trade.entry.test_models_idempotency import _scenario
from tests.auto_trade.risk.test_engine import NOW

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

_SPEC = ManagementCharterSpec(
    thesis_kind=ThesisKind.CONTINUATION,
    exit_style=ExitStyle.SWING,
    kind_giveback_mult=1.4,
    add_units=3,
    add_size_ratios=(1.0, 0.5, 0.25),
    thesis_timeframe="1h",
    thesis_atr=1.5,
    atr_period=14,
    birth_regime="trend",
    max_holding_seconds=14400,
)


def _seed_scenario(
    path, *, spec: ManagementCharterSpec | None = _SPEC
) -> ManagementCharterSpec | None:
    """Persist the intent's scenario row so the fill lane can read its charter declaration.

    Every store the harness opens on this file runs on the fixture's virtual clock
    (``_build``: "wall-clock scenario INSERTs cannot be visible to an evaluation in
    historical NOW"), so this second writer must too — a wall-clock receipt here parks the
    durable visibility fence in the future and the pipeline's own writes are then refused.
    """
    candidate = replace(_scenario(), charter_spec=spec)
    SqliteScenarioStore(path, knowledge_clock=lambda: NOW).write_candidate(candidate)
    return candidate.charter_spec


def _charter_row(path) -> tuple:
    with sqlite3.connect(path) as connection:
        return connection.execute(
            "SELECT charter_json, charter_digest FROM shadow_account_positions"
        ).fetchone()


def _reader() -> SimpleNamespace:
    """The manage lane's charter-reading collaborators, without assembling the whole pipeline.

    S2 made ``_position_charter`` an instance method because the reader-side invariant gate needs the
    SAME ATR multiple the writer was given (``PayoffConfig.min_stop_atr_mult`` — the field the
    composition root feeds into ``CharterBook``) and a per-process refusal log-once set. Those three
    attributes are its entire dependency surface, so the real method is exercised against them.
    """
    return SimpleNamespace(
        _payoff_config=PayoffConfig(),
        _rejected_charters=set(),
        _position_id=lambda position: f"{position.scenario_id}:{position.leg_id}",
    )


def _read_charter(position):
    from auto_trade.app.manage_execution import ManageExecutionPipeline

    return ManageExecutionPipeline._position_charter(_reader(), position)


def test_the_entry_fill_persists_the_resolved_charter(tmp_path) -> None:
    harness = _build(tmp_path, charter_book=_BOOK)
    _seed_scenario(harness.path)

    report = harness.pipeline.run_once(NOW)
    assert report.filled == 1

    document, digest = _charter_row(harness.path)
    assert document is not None
    charter = deserialize_charter(document)
    assert digest == hashlib.sha256(document.encode()).hexdigest()
    assert digest == charter_digest(charter)
    # The charter was resolved against the geometry the position actually opened with — the fill's
    # average price and 06's approved per-unit risk (the SAME R denominator the manage lane divides
    # by), not the intent's reference band.
    account = harness.effect_store.read_shadow_account()
    (position,) = account.open_positions
    unit_risk = harness.effect_store.read_approved_unit_risk(harness.client_order_id)
    assert charter.entry_price == pytest.approx(position.average_entry_price)
    assert charter.stop_distance == pytest.approx(unit_risk)
    assert charter.kappa == pytest.approx(unit_risk / _SPEC.thesis_atr)
    assert charter.thesis_kind is ThesisKind.CONTINUATION


def test_the_persisted_charter_matches_a_direct_resolution(tmp_path) -> None:
    harness = _build(tmp_path, charter_book=_BOOK)
    stored_spec = _seed_scenario(harness.path)
    harness.pipeline.run_once(NOW)

    document, _ = _charter_row(harness.path)
    (position,) = harness.effect_store.read_shadow_account().open_positions
    expected = resolve_management_charter(
        stored_spec,
        _BOOK,
        entry_price=position.average_entry_price,
        stop_distance=harness.effect_store.read_approved_unit_risk(
            harness.client_order_id
        ),
        invalidation_boundary=harness.intent.invalidation.boundary,
    )
    assert document == serialize_charter(expected)


def test_the_stored_charter_reaches_the_manage_lane_reader(tmp_path) -> None:
    # Producer-to-consumer: the durable column must actually arrive at the layer that journals it, not
    # merely exist in the table (a producer wired to nobody is the failure this checks for).
    harness = _build(tmp_path, charter_book=_BOOK)
    _seed_scenario(harness.path)
    harness.pipeline.run_once(NOW)
    document, digest = _charter_row(harness.path)

    (position,) = harness.effect_store.read_open_protective_positions()

    assert position.charter_json == document
    assert position.charter_digest == digest
    charter = _read_charter(position)
    assert charter is not None
    assert charter_digest(charter) == digest


def test_an_uncharted_position_reaches_the_manage_lane_as_absent(tmp_path) -> None:
    harness = _build(tmp_path)
    _seed_scenario(harness.path)
    harness.pipeline.run_once(NOW)

    (position,) = harness.effect_store.read_open_protective_positions()

    assert position.charter_json is None
    assert _read_charter(position) is None


def test_no_charter_book_leaves_the_position_uncharted(tmp_path) -> None:
    # The degenerate arm: an unwired composition opens exactly the position it opens today.
    harness = _build(tmp_path)
    _seed_scenario(harness.path)

    assert harness.pipeline.run_once(NOW).filled == 1
    assert _charter_row(harness.path) == (None, None)


def test_a_scenario_without_a_declaration_leaves_the_position_uncharted(tmp_path) -> None:
    harness = _build(tmp_path, charter_book=_BOOK)
    _seed_scenario(harness.path, spec=None)

    assert harness.pipeline.run_once(NOW).filled == 1
    assert _charter_row(harness.path) == (None, None)


def test_a_reaped_scenario_row_does_not_fail_the_fill(tmp_path) -> None:
    # The scenario row is reaper-eligible; a missing declaration must cost the census, never the entry.
    harness = _build(tmp_path, charter_book=_BOOK)

    assert harness.pipeline.run_once(NOW).filled == 1
    assert _charter_row(harness.path) == (None, None)


def test_the_charter_is_immutable_once_written(tmp_path) -> None:
    # First-write-wins by MECHANISM: re-presenting the marker (a crash-retry, or any later write of a
    # different document for the same position) cannot move the stored charter.
    harness = _build(tmp_path, charter_book=_BOOK)
    _seed_scenario(harness.path)
    harness.pipeline.run_once(NOW)
    first_document, first_digest = _charter_row(harness.path)

    from auto_trade.storage.effect_store import PositionMarker

    (position,) = harness.effect_store.read_shadow_account().open_positions
    forged = resolve_management_charter(
        replace(_SPEC, thesis_atr=_SPEC.thesis_atr * 10),
        _BOOK,
        entry_price=position.average_entry_price,
        stop_distance=1.0,
        invalidation_boundary=harness.intent.invalidation.boundary,
    )
    with sqlite3.connect(harness.path) as connection:
        SqliteEffectStore._apply_position_marker(
            connection,
            PositionMarker(
                position.position_id, "charter", NOW, text=serialize_charter(forged)
            ),
        )

    assert _charter_row(harness.path) == (first_document, first_digest)


def test_a_database_created_before_the_columns_exist_migrates_and_reads(tmp_path) -> None:
    path = tmp_path / "legacy.sqlite3"
    # A pre-slice shadow position table + row, exactly as an older build wrote it.
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE shadow_account_positions (
                position_id TEXT PRIMARY KEY,
                symbol TEXT NOT NULL,
                side TEXT NOT NULL,
                quantity REAL NOT NULL,
                average_entry_price REAL NOT NULL,
                position_version INTEGER NOT NULL DEFAULT 0,
                peak_favorable_price REAL,
                tp1_consumed_at TEXT,
                tp1_residual_floor REAL
            );
            INSERT INTO shadow_account_positions
                (position_id, symbol, side, quantity, average_entry_price)
            VALUES ('scenario-1:leg1:BTCUSDT:long', 'BTCUSDT', 'long', 1.0, 100.0);
            """
        )

    SqliteEffectStore(path)  # opening the store runs the migration

    with sqlite3.connect(path) as connection:
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(shadow_account_positions)")
        }
        row = connection.execute(
            "SELECT charter_json, charter_digest, quantity FROM shadow_account_positions"
        ).fetchone()
    assert {"charter_json", "charter_digest"} <= columns
    assert row == (None, None, 1.0)  # legacy row untouched: NULL charter, data intact


def test_a_second_open_of_a_migrated_database_is_idempotent(tmp_path) -> None:
    path = tmp_path / "twice.sqlite3"
    SqliteEffectStore(path)
    SqliteEffectStore(path)

    with sqlite3.connect(path) as connection:
        columns = [
            row[1] for row in connection.execute("PRAGMA table_info(shadow_account_positions)")
        ]
    assert columns.count("charter_json") == 1
    assert columns.count("charter_digest") == 1


def _protected_position(document):
    from auto_trade.storage.effect_store import OpenProtectedPosition

    return OpenProtectedPosition(
        entry_client_order_id="coid-1",
        entry_projection=None,
        scenario_id="scenario-1",
        leg_id="leg1",
        symbol="BTCUSDT",
        position_side=None,
        open_quantity=1.0,
        average_entry_price=100.0,
        entry_leverage=1,
        position_version=0,
        peak_favorable_price=None,
        tp1_consumed=False,
        initial_risk_cash=None,
        initial_quantity=None,
        first_fill_at=None,
        protective_legs=(),
        protected_quantity=0.0,
        charter_json=document,
    )


def test_a_charter_document_written_by_a_future_build_degrades_to_uncharted(caplog) -> None:
    # The manage lane must read a charter it cannot parse as ABSENT (book thresholds), never crash the
    # tick that has to keep protecting the position — and never do it SILENTLY (S2 FIX-2).
    position = _protected_position(json.dumps({"version": 99, "unknown": True}))

    with caplog.at_level("WARNING"):
        assert _read_charter(position) is None

    assert "refusing management charter" in caplog.text
    assert "BOOK thresholds" in caplog.text


def test_a_parseable_but_incoherent_charter_is_refused_at_the_reader(caplog) -> None:
    # This document decodes and every field passes its own validator, but a derived threshold no
    # longer matches the proof bar. V3 deliberately permits a scenario-declared breakeven R, so the
    # old be_earn_r/proof_r relation is not a coherence invariant anymore.
    charter = resolve_management_charter(
        _SPEC, _BOOK, entry_price=100.0, stop_distance=5.0, invalidation_boundary=95.0
    )
    payload = charter_payload(charter)
    payload["barrier_bank_min_favorable_r"] = 9.0
    position = _protected_position(json.dumps(payload, sort_keys=True))

    with caplog.at_level("WARNING"):
        assert _read_charter(position) is None

    assert "barrier_bank_threshold_not_derived_from_proof" in caplog.text


def test_a_refusal_is_announced_once_per_position_and_reason(caplog) -> None:
    # Announced, not repeated: the verdict on a durable document is deterministic, so re-logging it on
    # every manage tick would bury the notice under its own repetition.
    from auto_trade.app.manage_execution import ManageExecutionPipeline

    reader = _reader()
    position = _protected_position(json.dumps({"version": 99, "unknown": True}))

    with caplog.at_level("WARNING"):
        for _ in range(5):
            assert ManageExecutionPipeline._position_charter(reader, position) is None

    assert caplog.text.count("refusing management charter") == 1
