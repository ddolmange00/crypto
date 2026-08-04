"""04-6 Phase 2 ArbiterOpportunityGate — admit() orchestration contracts.

The REAL producer assembly (public book -> feasibility, calibration -> edge, 06 provisional
sizing, project_heat) is exercised end-to-end by ``test_shadow_e2e_smoke`` with the
bootstrap-composed production gate. THIS file locks the orchestration policies around it:
portfolio-fault batch defer, per-candidate assembly isolation, selection mapping, and the
scenario-unit grouping — with the candidate builder stubbed so each policy is reachable
deterministically.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from auto_trade.app.opportunity_gate import (
    DEFER_ARBITER,
    DEFER_ASSEMBLY_ERROR,
    DEFER_GATE_ERROR,
    AdmitAllGate,
    ArbiterOpportunityGate,
    PendingEntryIntent,
)
from auto_trade.risk.heat import HeatBudget
from auto_trade.scenario.arbiter import ArbitrationAction, ArbitrationDecision

from tests.auto_trade.scenario.test_edge_arbiter import _candidate as _arb_candidate

NOW = datetime(2026, 8, 5, 12, 0, tzinfo=timezone.utc)


def _pending(scenario_id: str, leg_id: str = "leg-1") -> PendingEntryIntent:
    # The intent is only consulted by _build_candidate (stubbed in these tests) — a light
    # stand-in keeps each orchestration policy independently reachable.
    return PendingEntryIntent(
        scenario_id=scenario_id,
        leg_id=leg_id,
        intent=SimpleNamespace(scenario_id=scenario_id, symbol="BTCUSDT"),
    )


class _SelectingArbiter:
    """Stub arbiter selecting a fixed scenario set (records its call for grouping asserts)."""

    def __init__(self, selected: tuple) -> None:
        self._selected = selected
        self.batches: list[tuple] = []

    def decide(self, candidates, *, now, heat_budget):
        del now, heat_budget
        self.batches.append(tuple(c.scenario_id for c in candidates))
        return ArbitrationDecision(
            ArbitrationAction.SELECT_SET if len(self._selected) != 1 else ArbitrationAction.SELECT_ONE,
            self._selected,
            tuple(),
            "stub",
        )


def _gate(monkeypatch, *, arbiter, build=None, portfolio_fault=False):
    portfolio = SimpleNamespace(equity=10_000.0, correlation_clusters={})

    class _Port:
        def current(self, now):
            if portfolio_fault:
                raise RuntimeError("portfolio truth unavailable")
            return portfolio

    gate = ArbiterOpportunityGate(
        book_source=SimpleNamespace(),
        portfolio_port=_Port(),
        calibration_store=SimpleNamespace(),
        limits=SimpleNamespace(max_symbol_notional_fraction=0.3),
        depth_limit=100,
        feasibility_ttl=timedelta(seconds=30),
        arbiter=arbiter,
    )
    monkeypatch.setattr(
        "auto_trade.app.opportunity_gate.project_heat",
        lambda snapshot, limits: HeatBudget(
            portfolio_remaining_cash=1e9, cluster_remaining_cash={}, unknown_reason=None
        ),
    )
    if build is not None:
        monkeypatch.setattr(gate, "_build_candidate", build)
    return gate


def test_empty_batch_is_a_noop(monkeypatch) -> None:
    gate = _gate(monkeypatch, arbiter=_SelectingArbiter(()))
    report = gate.admit([], now=NOW)
    assert report.admitted == frozenset() and report.deferred == {}


def test_portfolio_fault_defers_the_whole_batch(monkeypatch) -> None:
    gate = _gate(monkeypatch, arbiter=_SelectingArbiter(()), portfolio_fault=True)
    pending = [_pending("scn-a"), _pending("scn-b")]
    report = gate.admit(pending, now=NOW)
    assert report.admitted == frozenset()
    assert set(report.deferred.values()) == {DEFER_GATE_ERROR}
    assert set(report.deferred) == {item.key for item in pending}


def test_assembly_fault_isolates_the_candidate_and_the_rest_proceed(monkeypatch) -> None:
    def build(intent, portfolio, now):
        if intent.scenario_id == "scn-bad":
            raise RuntimeError("book unavailable")
        return _arb_candidate(intent.scenario_id)

    arbiter = _SelectingArbiter(("scn-ok",))
    gate = _gate(monkeypatch, arbiter=arbiter, build=build)
    report = gate.admit([_pending("scn-bad"), _pending("scn-ok")], now=NOW)
    assert report.admitted == {("scn-ok", "leg-1")}
    assert report.deferred == {("scn-bad", "leg-1"): DEFER_ASSEMBLY_ERROR}
    assert arbiter.batches == [("scn-ok",)]  # the broken candidate never reaches decide


def test_every_assembly_failing_skips_the_arbiter_entirely(monkeypatch) -> None:
    def build(intent, portfolio, now):
        raise RuntimeError("all books down")

    arbiter = _SelectingArbiter(("scn-a",))
    gate = _gate(monkeypatch, arbiter=arbiter, build=build)
    report = gate.admit([_pending("scn-a")], now=NOW)
    assert report.admitted == frozenset()
    assert report.deferred == {("scn-a", "leg-1"): DEFER_ASSEMBLY_ERROR}
    assert arbiter.batches == []


def test_arbiter_fault_defers_the_whole_batch(monkeypatch) -> None:
    class _BoomArbiter:
        def decide(self, candidates, *, now, heat_budget):
            raise RuntimeError("rank blew up")

    gate = _gate(
        monkeypatch,
        arbiter=_BoomArbiter(),
        build=lambda intent, portfolio, now: _arb_candidate(intent.scenario_id),
    )
    pending = [_pending("scn-a"), _pending("scn-b")]
    report = gate.admit(pending, now=NOW)
    assert report.admitted == frozenset()
    assert set(report.deferred.values()) == {DEFER_GATE_ERROR}


def test_non_selected_scenarios_are_deferred_with_the_arbiter_code(monkeypatch) -> None:
    arbiter = _SelectingArbiter(("scn-win",))
    gate = _gate(
        monkeypatch,
        arbiter=arbiter,
        build=lambda intent, portfolio, now: _arb_candidate(intent.scenario_id),
    )
    report = gate.admit([_pending("scn-win"), _pending("scn-lose")], now=NOW)
    assert report.admitted == {("scn-win", "leg-1")}
    assert report.deferred == {("scn-lose", "leg-1"): DEFER_ARBITER}


def test_one_scenario_many_legs_is_one_candidate_and_all_legs_follow_it(monkeypatch) -> None:
    arbiter = _SelectingArbiter(("scn-multi",))
    gate = _gate(
        monkeypatch,
        arbiter=arbiter,
        build=lambda intent, portfolio, now: _arb_candidate(intent.scenario_id),
    )
    pending = [_pending("scn-multi", "leg-1"), _pending("scn-multi", "leg-2")]
    report = gate.admit(pending, now=NOW)
    assert arbiter.batches == [("scn-multi",)]  # candidate unit = scenario, not leg
    assert report.admitted == {("scn-multi", "leg-1"), ("scn-multi", "leg-2")}


def test_admit_all_gate_admits_everything() -> None:
    pending = [_pending("scn-a"), _pending("scn-b", "leg-2")]
    report = AdmitAllGate().admit(pending, now=NOW)
    assert report.admitted == {("scn-a", "leg-1"), ("scn-b", "leg-2")}
    assert report.deferred == {}
