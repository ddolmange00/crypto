from __future__ import annotations

from dataclasses import dataclass

from auto_trade.app.entry_service import EntryPreparationAction, EntryPreparationService
from auto_trade.execute.approval import ApprovalConflict
from auto_trade.infra.effect_store import EffectOutcome, EffectState
from auto_trade.risk.models import RiskLimits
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
    calls: list[tuple[object, object]]

    def prepare(self, order, reservation):
        self.calls.append((order, reservation))
        return EffectOutcome(True, EffectState.READY, "prepared")


def test_entry_service_is_the_typed_05_to_06_to_07_prepare_path() -> None:
    store = EffectStoreSpy([])
    service = EntryPreparationService(effect_store=store)

    result = service.prepare(
        intent=_intent(),
        edge=_edge(),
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
    assert store.calls[0] == (result.order, result.decision.reservation)


def test_risk_denial_cannot_create_an_effect_record() -> None:
    store = EffectStoreSpy([])
    service = EntryPreparationService(effect_store=store)

    result = service.prepare(
        intent=_intent(),
        edge=_edge(),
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


def test_exact_replay_uses_the_same_client_order_identity() -> None:
    class ReplayStore(EffectStoreSpy):
        def prepare(self, order, reservation):
            self.calls.append((order, reservation))
            acquired = len(self.calls) == 1
            return EffectOutcome(acquired, EffectState.READY, "prepared" if acquired else "replay")

    store = ReplayStore([])
    service = EntryPreparationService(effect_store=store)
    values = dict(
        intent=_intent(),
        edge=_edge(),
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


def test_atomic_capacity_contention_returns_typed_risk_denial() -> None:
    class ContendedStore(EffectStoreSpy):
        def prepare(self, order, reservation):
            self.calls.append((order, reservation))
            raise ApprovalConflict("reservation portfolio risk cap exceeded")

    result = EntryPreparationService(effect_store=ContendedStore([])).prepare(
        intent=_intent(),
        edge=_edge(),
        feasibility=_feasibility(),
        portfolio=_portfolio(),
        bracket=_bracket(),
        limits=RiskLimits(),
        now=NOW,
    )

    assert result.action is EntryPreparationAction.RISK_DENIED
    assert result.decision.reasons == ("reservation_contention",)
    assert result.order is None
