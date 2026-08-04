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
    DEFER_OUTBOX_CONFLICT,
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
        intent=SimpleNamespace(scenario_id=scenario_id, symbol="BTCUSDT", allocation_frac=0.5),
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


def _gate(monkeypatch, *, arbiter, build=None, portfolio_fault=False, ready=()):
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
        limits=SimpleNamespace(max_symbol_notional_fraction=0.3, max_trade_risk_fraction=0.02),
        depth_limit=100,
        feasibility_ttl=timedelta(seconds=30),
        ready_intent_reader=lambda: ready,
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
    def build(intent, portfolio, now, **kw):
        if intent.scenario_id == "scn-bad":
            raise RuntimeError("book unavailable")
        return _arb_candidate(intent.scenario_id), now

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
        build=lambda intent, portfolio, now, **kw: (_arb_candidate(intent.scenario_id), now),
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
        build=lambda intent, portfolio, now, **kw: (_arb_candidate(intent.scenario_id), now),
    )
    report = gate.admit([_pending("scn-win"), _pending("scn-lose")], now=NOW)
    assert report.admitted == {("scn-win", "leg-1")}
    assert report.deferred == {("scn-lose", "leg-1"): DEFER_ARBITER}


def test_one_scenario_many_legs_is_one_candidate_and_all_legs_follow_it(monkeypatch) -> None:
    arbiter = _SelectingArbiter(("scn-multi",))
    gate = _gate(
        monkeypatch,
        arbiter=arbiter,
        build=lambda intent, portfolio, now, **kw: (_arb_candidate(intent.scenario_id), now),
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


# ── codex Phase-2 REFUTE 반영 (2026-08-05 — S1·S2 잠금) ──


def test_outstanding_ready_intent_on_the_symbol_defers_the_candidate(monkeypatch) -> None:
    """codex S1: 앞선 틱의 READY outbox 는 아직 position/reservation 이 아니라 portfolio
    truth 에 안 보인다 — 같은 심볼 후보를 또 발행하면 상충 주문 2건이 outbox 에 공존한다."""
    arbiter = _SelectingArbiter(("scn-other",))
    gate = _gate(
        monkeypatch,
        arbiter=arbiter,
        build=lambda intent, portfolio, now, **kw: (_arb_candidate(intent.scenario_id), now),
        ready=(SimpleNamespace(symbol="BTCUSDT", allocation_frac=0.5),),
    )
    pending = [_pending("scn-btc")]  # _pending 의 intent.symbol = BTCUSDT
    report = gate.admit(pending, now=NOW)
    assert report.admitted == frozenset()
    assert report.deferred == {("scn-btc", "leg-1"): DEFER_OUTBOX_CONFLICT}
    assert arbiter.batches == []  # 점유 심볼 후보는 조립조차 하지 않는다


def test_ready_outbox_unreadable_defers_the_whole_batch(monkeypatch) -> None:
    def _boom():
        raise RuntimeError("outbox unreadable")

    gate = _gate(
        monkeypatch,
        arbiter=_SelectingArbiter(()),
        build=lambda intent, portfolio, now, **kw: (_arb_candidate(intent.scenario_id), now),
    )
    gate._ready_intent_reader = _boom
    report = gate.admit([_pending("scn-a")], now=NOW)
    assert report.admitted == frozenset()
    assert set(report.deferred.values()) == {DEFER_GATE_ERROR}


def test_decision_clock_is_the_latest_evidence_receive_time(monkeypatch) -> None:
    """codex S0: 틱 now 이후 수신된 depth 를 as_of=now 로 재표기하면 나중 증거가 이른
    결정 시각으로 세탁된다 — 결정 시계는 배치 내 최신 증거 수신 시각(>= now)이어야 한다."""
    later = NOW + timedelta(seconds=2)
    seen = {}

    class _ClockArbiter:
        def decide(self, candidates, *, now, heat_budget):
            seen["now"] = now
            return ArbitrationDecision(
                ArbitrationAction.SELECT_ONE, tuple(c.scenario_id for c in candidates)[:1], (), "stub"
            )

    gate = _gate(
        monkeypatch,
        arbiter=_ClockArbiter(),
        build=lambda intent, portfolio, now, **kw: (_arb_candidate(intent.scenario_id), later),
    )
    gate.admit([_pending("scn-a")], now=NOW)
    assert seen["now"] == later  # 증거 수신 시각이 결정 시계를 지배


def test_allocation_frac_scales_the_provisional_heat_claim() -> None:
    """codex S1: 06 은 leg allocation x style risk 로 사이징한다 — full-risk 청구는 heat
    를 2배로 계산해 06 이 허용할 후보를 아비터가 굶긴다."""
    full = _arb_candidate("scn-a")
    import auto_trade.risk.edge_policy as edge_policy
    from auto_trade.risk.models import RiskLimits

    scaled = edge_policy.build_risk_budgeted_candidate(
        scenario_id="scn-a",
        symbol=full.symbol,
        side=full.side,
        thesis_key=full.thesis_key,
        correlation_cluster=full.correlation_cluster,
        liquidity_pool=full.liquidity_pool,
        capacity_claim_fraction=full.capacity_claim_fraction,
        edge=full.edge,
        feasibility=full.feasibility,
        equity=10_000.0,
        limits=RiskLimits(),
        allocation_frac=0.5,
    )
    assert scaled.provisional_risk_cash == pytest.approx(
        full.provisional_risk_cash * 0.5
    )
    with pytest.raises(ValueError, match="allocation_frac"):
        edge_policy.build_risk_budgeted_candidate(
            scenario_id="scn-a",
            symbol=full.symbol,
            side=full.side,
            thesis_key=full.thesis_key,
            correlation_cluster=full.correlation_cluster,
            liquidity_pool=full.liquidity_pool,
            capacity_claim_fraction=full.capacity_claim_fraction,
            edge=full.edge,
            feasibility=full.feasibility,
            equity=10_000.0,
            limits=RiskLimits(),
            allocation_frac=0.0,
        )


# ── grok Phase-2 REFUTE 반영 (2026-08-05 — S2 잠금) ──


def test_multi_leg_scenario_claims_the_summed_allocation(monkeypatch) -> None:
    """grok S2: 같은 틱에 LEG1+LEG2 가 함께 발화하면 청구는 두 leg 배분의 합이어야 한다
    — items[0] 몫만 청구하면 경쟁 시나리오가 과대 admit 된다."""
    seen = {}

    def build(intent, portfolio, now, *, allocation_frac=None):
        seen["allocation"] = allocation_frac
        return _arb_candidate(intent.scenario_id), now

    gate = _gate(monkeypatch, arbiter=_SelectingArbiter(("scn-m",)), build=build)
    gate.admit([_pending("scn-m", "leg-1"), _pending("scn-m", "leg-2")], now=NOW)
    assert seen["allocation"] == pytest.approx(1.0)  # 0.5 + 0.5


def test_outstanding_ready_heat_is_deducted_from_the_batch_budget(monkeypatch) -> None:
    """grok S2: 다른 심볼의 outstanding READY 는 portfolio truth 에 안 보인다 — 그 몫을
    보수적 상한(allocation x equity x max_trade_risk_fraction)으로 heat 에서 차감해야
    배치 간 과소청구가 없다."""
    seen = {}

    class _HeatArbiter:
        def decide(self, candidates, *, now, heat_budget):
            seen["heat"] = heat_budget
            return ArbitrationDecision(ArbitrationAction.FLAT, (), (), "stub")

    gate = _gate(
        monkeypatch,
        arbiter=_HeatArbiter(),
        build=lambda intent, portfolio, now, **kw: (
            _arb_candidate(intent.scenario_id), now
        ),
        ready=(SimpleNamespace(symbol="ETHUSDT", allocation_frac=0.5),),
    )
    gate.admit([_pending("scn-btc")], now=NOW)  # BTC 후보 — ETH READY 와 비점유 관계
    # 기본 stub 예산 1e9 에서 0.5 x 10,000 x 0.02 = 100 차감
    assert seen["heat"].portfolio_remaining_cash == pytest.approx(1e9 - 100.0)
