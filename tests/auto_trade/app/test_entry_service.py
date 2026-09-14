from __future__ import annotations

from dataclasses import dataclass
import sqlite3

import pytest

from auto_trade.app.entry_service import EntryPreparationAction, EntryPreparationService
from auto_trade.entry.execution_policy import EntryExecutionPlan, EntryExecutionRoute
from auto_trade.execution.approval import ApprovalConflict
from auto_trade.storage.effect_store import (
    BindingTelemetryRecord,
    EffectOutcome,
    EffectState,
    ReservationCapExceeded,
    SqliteEffectStore,
)
from auto_trade.risk.models import RiskLimits
from auto_trade.research.learn.capture_completeness import SqliteCaptureCompletenessManifest
from auto_trade.research.learn.risk_decisions import RiskVerdict, SqliteRiskDecisionStore
from tests.auto_trade.risk.test_engine import (
    NOW,
    _bracket,
    _edge,
    _feasibility,
    _intent,
    _portfolio,
)


@dataclass
class EffectStoreSpy:
    calls: list[tuple[object, object, object]]
    telemetry: list[object]

    def prepare(self, order, reservation):
        binding_telemetry = BindingTelemetryRecord(
            order.cell_key,
            "approve",
            order.constraint_bindings,
            order.arming_state,
            order.approved_at,
        )
        self.calls.append((order, reservation, binding_telemetry))
        self.telemetry.append(binding_telemetry)
        return EffectOutcome(True, EffectState.READY, "prepared")

    def append_binding_telemetry(self, record):
        self.telemetry.append(record)


@dataclass
class CalibrationStoreSpy:
    edge: object
    calls: list[tuple[object, ...]]

    def lookup(
        self,
        cell_key,
        now,
        *,
        scenario_id,
        liquidity_state,
        expires_at,
        capacity_notional,
    ):
        self.calls.append(
            (
                cell_key,
                now,
                scenario_id,
                liquidity_state,
                expires_at,
                capacity_notional,
            )
        )
        return self.edge


def _service(store, *, edge=None):
    return EntryPreparationService(
        effect_store=store,
        calibration_store=CalibrationStoreSpy(edge or _edge(), []),
    )


@pytest.mark.parametrize("limit", [100.0, 1000.0])
def test_cost_resolution_uses_sized_quantity_before_effect_and_rechecks_final_route(limit):
    store = EffectStoreSpy([], [])
    seen = []

    def resolve(quantity):
        assert store.calls == []
        seen.append(quantity)
        return EntryExecutionPlan(EntryExecutionRoute.PASSIVE_THEN_TAKER, limit, 120, ())

    result = _service(store).prepare(
        intent=_intent(), feasibility=_feasibility(), portfolio=_portfolio(),
        bracket=_bracket(), limits=RiskLimits(), now=NOW,
        execution_plan_resolver=resolve,
    )
    assert len(seen) == 1 and seen[0] > 0
    if limit == 100:
        assert result.action is EntryPreparationAction.PREPARED
        assert result.order.quantity == seen[0]
        assert result.execution_plan.limit_price == limit
        assert len(store.calls) == 1
    else:
        assert result.action is EntryPreparationAction.RISK_DENIED
        assert result.decision.reasons == ("passive_limit_outside_entry_region",)
        assert store.calls == []


def test_entry_service_is_the_typed_05_to_06_to_07_prepare_path() -> None:
    store = EffectStoreSpy([], [])
    service = _service(store)

    result = service.prepare(
        intent=_intent(),
        feasibility=_feasibility(),
        portfolio=_portfolio(),
        bracket=_bracket(),
        limits=RiskLimits(),
        now=NOW,
    )

    assert result.action is EntryPreparationAction.PREPARED
    assert result.decision.allowed
    assert result.order is not None
    assert result.order.intent_id == _intent().intent_id
    assert result.order.client_order_id.startswith("v3e-")
    assert len(store.calls) == 1
    assert store.calls[0][:2] == (result.order, result.decision.reservation)
    assert store.calls[0][2].decision == "approve"
    assert service._calibration_store.calls == [
        (
            _intent().cell_key,
            NOW,
            _intent().scenario_id,
            _feasibility().liquidity_state,
            min(_intent().expires_at, _feasibility().expires_at),
            _feasibility().capacity_notional,
        )
    ]


def test_risk_denial_cannot_create_an_effect_record() -> None:
    store = EffectStoreSpy([], [])
    service = _service(store)

    result = service.prepare(
        intent=_intent(),
        feasibility=_feasibility(),
        portfolio=_portfolio(kill=True),
        bracket=_bracket(),
        limits=RiskLimits(),
        now=NOW,
    )

    assert result.action is EntryPreparationAction.RISK_DENIED
    assert "kill_entries" in result.decision.reasons
    assert result.order is None
    assert store.calls == []
    assert tuple(item.decision for item in store.telemetry) == ("deny",)


def test_exact_replay_uses_the_same_client_order_identity() -> None:
    class ReplayStore(EffectStoreSpy):
        def prepare(self, order, reservation):
            binding_telemetry = BindingTelemetryRecord(
                order.cell_key,
                "approve",
                order.constraint_bindings,
                order.arming_state,
                order.approved_at,
            )
            self.calls.append((order, reservation, binding_telemetry))
            acquired = len(self.calls) == 1
            if acquired:
                self.telemetry.append(binding_telemetry)
            return EffectOutcome(acquired, EffectState.READY, "prepared" if acquired else "replay")

    store = ReplayStore([], [])
    service = _service(store)
    values = dict(
        intent=_intent(),
        feasibility=_feasibility(),
        portfolio=_portfolio(),
        bracket=_bracket(),
        limits=RiskLimits(),
        now=NOW,
    )

    first = service.prepare(**values)
    replay = service.prepare(**values)

    assert first.order.client_order_id == replay.order.client_order_id
    assert replay.action is EntryPreparationAction.REPLAY
    assert tuple(item.decision for item in store.telemetry) == ("approve",)


def test_atomic_capacity_contention_returns_typed_risk_denial() -> None:
    class ContendedStore(EffectStoreSpy):
        def prepare(self, order, reservation):
            binding_telemetry = BindingTelemetryRecord(
                order.cell_key,
                "approve",
                order.constraint_bindings,
                order.arming_state,
                order.approved_at,
            )
            self.calls.append((order, reservation, binding_telemetry))
            raise ReservationCapExceeded("reservation portfolio risk cap exceeded")

    store = ContendedStore([], [])
    result = _service(store).prepare(
        intent=_intent(),
        feasibility=_feasibility(),
        portfolio=_portfolio(),
        bracket=_bracket(),
        limits=RiskLimits(),
        now=NOW,
    )

    assert result.action is EntryPreparationAction.RISK_DENIED
    assert result.decision.reasons == ("reservation_contention",)
    assert result.order is None
    # Contention deny is durable and carries the observation clock.
    assert tuple(item.decision for item in store.telemetry) == ("deny",)
    assert store.telemetry[0].observed_at == NOW


def test_integrity_abort_writes_durable_deny_before_reraising() -> None:
    class IntegrityAbortStore(EffectStoreSpy):
        def prepare(self, order, reservation):
            raise ApprovalConflict("approval or client order payload conflict")

    store = IntegrityAbortStore([], [])
    service = _service(store)

    # 구조확정 5: an integrity abort must surface AS ApprovalConflict (not a
    # TypeError from a mis-built deny record) and leave a durable deny first.
    with pytest.raises(ApprovalConflict, match="payload conflict"):
        service.prepare(
            intent=_intent(),
            feasibility=_feasibility(),
            portfolio=_portfolio(),
            bracket=_bracket(),
            limits=RiskLimits(),
            now=NOW,
        )

    assert tuple(item.decision for item in store.telemetry) == ("deny",)
    assert store.telemetry[0].reasons == ("approval_conflict",)
    assert store.telemetry[0].observed_at == NOW


def test_approve_and_deny_binding_telemetry_is_append_only_and_durable(tmp_path) -> None:
    path = tmp_path / "binding-telemetry.sqlite3"
    store = SqliteEffectStore(path)
    service = _service(store)

    denied = service.prepare(
        intent=_intent(),
        feasibility=_feasibility(),
        portfolio=_portfolio(kill=True),
        bracket=_bracket(),
        limits=RiskLimits(),
        now=NOW,
    )
    approved = service.prepare(
        intent=_intent(),
        feasibility=_feasibility(),
        portfolio=_portfolio(),
        bracket=_bracket(),
        limits=RiskLimits(),
        now=NOW,
    )

    assert denied.action is EntryPreparationAction.RISK_DENIED
    assert approved.action is EntryPreparationAction.PREPARED
    records = SqliteEffectStore(path).read_binding_telemetry()
    assert tuple(record.decision for record in records) == ("deny", "approve")
    assert "kill_entries" in records[0].reasons
    assert set(records[1].reasons) == set(approved.decision.approval.constraint_bindings)
    assert all(record.cell_key == _intent().cell_key for record in records)
    assert all(record.arming_state == "armed_tiered" for record in records)
    assert all(record.observed_at == NOW for record in records)

    replay = service.prepare(
        intent=_intent(),
        feasibility=_feasibility(),
        portfolio=_portfolio(),
        bracket=_bracket(),
        limits=RiskLimits(),
        now=NOW,
    )
    assert replay.action is EntryPreparationAction.REPLAY
    assert len(SqliteEffectStore(path).read_binding_telemetry()) == 2


@pytest.mark.parametrize("case", ["preview_deny", "final_deny", "raises", "wrong_type"])
def test_quantity_resolver_failures_do_not_persist_preview_approval(tmp_path, case):
    effect_path = tmp_path / "effects.sqlite3"
    capture_path = tmp_path / "capture.sqlite3"
    effects = SqliteEffectStore(effect_path)
    manifest = SqliteCaptureCompletenessManifest(capture_path, knowledge_clock=lambda: NOW)
    risk_path = tmp_path / "risk.sqlite3"
    risk = SqliteRiskDecisionStore(
        risk_path, capture_manifest=manifest, capture_runtime_id="quantity-resolution-test",
    )
    service = EntryPreparationService(
        effect_store=effects, calibration_store=CalibrationStoreSpy(_edge(), []),
        risk_decision_store=risk,
    )
    quantities = []

    def assert_no_capture_or_effect():
        assert risk.count() == 0
        with sqlite3.connect(capture_path) as connection:
            assert connection.execute("SELECT COUNT(*) FROM capture_expectations").fetchone()[0] == 0
        with sqlite3.connect(effect_path) as connection:
            for table in ("effect_approvals", "effect_outbox", "execution_order_facts", "risk_reservations"):
                assert connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
        assert effects.read_binding_telemetry() == ()

    def resolve(quantity):
        assert_no_capture_or_effect()
        quantities.append(quantity)
        if case == "raises":
            raise RuntimeError("cost callback failed")
        if case == "wrong_type":
            return "not an EntryExecutionPlan"
        return EntryExecutionPlan(EntryExecutionRoute.PASSIVE_THEN_TAKER, 1000.0, 120, ())

    try:
        arguments = dict(
            intent=_intent(), feasibility=_feasibility(),
            portfolio=_portfolio(kill=case == "preview_deny"),
            bracket=_bracket(), limits=RiskLimits(), now=NOW,
            execution_plan_resolver=resolve,
        )
        if case in ("raises", "wrong_type"):
            error = RuntimeError if case == "raises" else TypeError
            message = "cost callback failed" if case == "raises" else "must return EntryExecutionPlan"
            with pytest.raises(error, match=message):
                service.prepare(**arguments)
            assert_no_capture_or_effect()
        else:
            result = service.prepare(**arguments)
            assert result.action is EntryPreparationAction.RISK_DENIED
            assert result.order is None and result.decision.approval is None
            rows = SqliteRiskDecisionStore(risk_path).records()
            assert len(rows) == 1
            assert rows[0].verdict is RiskVerdict.DENY
            assert rows[0].reasons == result.decision.reasons
            assert rows[0].quantity is None and rows[0].approval_id is None
            expected_reason = "kill_entries" if case == "preview_deny" else "passive_limit_outside_entry_region"
            assert expected_reason in rows[0].reasons
            with sqlite3.connect(capture_path) as connection:
                # Only the final DENY gets an expectation; preview ALLOWED is never captured.
                scopes = connection.execute("SELECT scope_key FROM capture_expectations").fetchall()
            assert scopes == [(rows[0].row_digest,)]
            assert tuple(row.decision for row in effects.read_binding_telemetry()) == ("deny",)

        assert len(quantities) == (0 if case == "preview_deny" else 1)
        assert all(quantity > 0 for quantity in quantities)
        with sqlite3.connect(effect_path) as connection:
            for table in ("effect_approvals", "effect_outbox", "execution_order_facts", "risk_reservations"):
                assert connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    finally:
        manifest.close()
