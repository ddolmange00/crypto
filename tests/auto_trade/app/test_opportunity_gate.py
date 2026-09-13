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
from auto_trade.scenario.models import PriceBand
from auto_trade.strategy.models import Side
from auto_trade.scenario.arbiter import (
    ArbitrationAction,
    ArbitrationDecision,
    OpportunityArbiter,
)

from tests.auto_trade.scenario.test_edge_arbiter import NOW as ARBITER_NOW
from tests.auto_trade.scenario.test_edge_arbiter import _candidate as _arb_candidate

NOW = datetime(2026, 8, 5, 12, 0, tzinfo=timezone.utc)


def _pending(
    scenario_id: str, leg_id: str = "leg-1", *, symbol: str = "BTCUSDT"
) -> PendingEntryIntent:
    # ``_build_candidate`` is stubbed in these tests, but the gate itself reads the intent's
    # DECLARED GEOMETRY to price its allocation column's R denominator (S07 검수 R2) — so the
    # stand-in carries those coordinates too, and stays light in every other respect.
    return PendingEntryIntent(
        scenario_id=scenario_id,
        leg_id=leg_id,
        intent=SimpleNamespace(
            scenario_id=scenario_id,
            symbol=symbol,
            allocation_frac=0.5,
            side=Side.LONG,
            entry_band=PriceBand(99.0, 101.0, 100.0),
            invalidation=SimpleNamespace(boundary=95.0),
        ),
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


def _gate(
    monkeypatch,
    *,
    arbiter,
    build=None,
    portfolio_fault=False,
    ready=(),
    book_source=None,
    heat_budget=None,
):
    portfolio = SimpleNamespace(
        equity=10_000.0, correlation_clusters={}, positions=(), reservations=()
    )

    class _Port:
        def current(self, now):
            if portfolio_fault:
                raise RuntimeError("portfolio truth unavailable")
            return portfolio

    gate = ArbiterOpportunityGate(
        book_source=SimpleNamespace() if book_source is None else book_source,
        portfolio_port=_Port(),
        calibration_store=SimpleNamespace(),
        limits=SimpleNamespace(
            max_symbol_notional_fraction=0.3,
            max_trade_risk_fraction=0.02,
            # S03: 점유 판정의 R 분모(스톱 후보 거리)가 이 요율을 읽는다 — 진입 레인과 같은 자.
            round_trip_fee_fraction=0.0010,
            # the exposure budget's R unit is derived from here when not injected
            style_base_r={"scalp": 0.005, "day": 0.01},
        ),
        depth_limit=100,
        feasibility_ttl=timedelta(seconds=30),
        ready_intent_reader=lambda: ready,
        arbiter=arbiter,
    )
    budget = heat_budget or HeatBudget(
        portfolio_remaining_cash=1e9, cluster_remaining_cash={}, unknown_reason=None
    )
    monkeypatch.setattr(
        "auto_trade.app.opportunity_gate.project_heat",
        lambda snapshot, limits: budget,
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


# ── 공유 자본 (S04): 두 심볼의 동시 후보가 한 예산을 두 번 쓰지 못한다 ──────────────
def test_two_symbols_contend_for_one_shared_heat_budget_at_the_arbiter(
    monkeypatch,
) -> None:
    """BTC·ETH 동시 후보 → **실제 arbiter** 가 하나의 예산에서 차감하며 순차 선별한다.

    이 파일의 다른 테스트는 stub arbiter 를 쓰고 그 stub 이 ``heat_budget`` 을 버리므로
    (``_SelectingArbiter.decide`` 의 ``del ... heat_budget``), 게이트가 계산한 공유 예산이
    실제로 배분에 쓰이는지는 어느 테스트도 보지 않았다 — 다중 심볼 리플레이(S04)에서 그것이
    바로 "한 자본을 두 심볼이 다툰다"의 유일한 실차감 지점이다.

    예산 = 후보 하나치(100)의 1.5배, 두 후보는 같은 상관 클러스터(라이브의 ``crypto-majors``)
    → 하나만 선택되고 나머지는 arbiter 사유로 밀린다(순위는 결정론: net LCB → 이름).
    """
    def build(intent, portfolio, now, **kw):
        return (
            _arb_candidate(
                intent.scenario_id,
                symbol=intent.symbol,
                correlation_cluster="crypto-majors",
                liquidity_pool="binance-usdm",
            ),
            now,
        )

    gate = _gate(
        monkeypatch,
        arbiter=OpportunityArbiter(),
        build=build,
        heat_budget=HeatBudget(
            portfolio_remaining_cash=150.0,
            cluster_remaining_cash={"crypto-majors": 1e9},
            unknown_reason=None,
        ),
    )
    pending = [
        _pending("scn-btc", symbol="BTCUSDT"),
        _pending("scn-eth", symbol="ETHUSDT"),
    ]
    report = gate.admit(pending, now=ARBITER_NOW)

    assert len(report.admitted) == 1
    assert list(report.deferred.values()) == [DEFER_ARBITER]
    # 남은 예산으로는 두 번째가 서지 않는다 = 같은 100 을 두 심볼이 나눠 쓰지 못한다.
    assert {key[0] for key in report.admitted} | set(
        scenario for scenario, _ in report.deferred
    ) == {"scn-btc", "scn-eth"}

    # 예산을 두 후보치로 넓히면 둘 다 선다 — 위 기각이 예산 때문이었음을 증명한다.
    wide = _gate(
        monkeypatch,
        arbiter=OpportunityArbiter(),
        build=build,
        heat_budget=HeatBudget(
            portfolio_remaining_cash=250.0,
            cluster_remaining_cash={"crypto-majors": 1e9},
            unknown_reason=None,
        ),
    )
    assert len(wide.admit(pending, now=ARBITER_NOW).admitted) == 2


def test_the_shared_cluster_budget_is_charged_across_symbols(monkeypatch) -> None:
    """포트폴리오 예산이 넉넉해도 **같은 클러스터**의 두 심볼은 클러스터 예산을 나눠 쓴다.

    BTC·ETH 는 라이브에서 한 클러스터(``bootstrap`` 의 ``crypto-majors``)라 상관 리스크가
    합산된다 — 심볼별 독립 계좌 합산 백테스트로는 절대 보이지 않는 제약이다.
    """
    def build(intent, portfolio, now, **kw):
        return (
            _arb_candidate(
                intent.scenario_id,
                symbol=intent.symbol,
                correlation_cluster="crypto-majors",
                liquidity_pool="binance-usdm",
            ),
            now,
        )

    gate = _gate(
        monkeypatch,
        arbiter=OpportunityArbiter(),
        build=build,
        heat_budget=HeatBudget(
            portfolio_remaining_cash=1e9,
            cluster_remaining_cash={"crypto-majors": 150.0},
            unknown_reason=None,
        ),
    )
    report = gate.admit(
        [_pending("scn-btc", symbol="BTCUSDT"), _pending("scn-eth", symbol="ETHUSDT")],
        now=ARBITER_NOW,
    )

    assert len(report.admitted) == 1
    assert list(report.deferred.values()) == [DEFER_ARBITER]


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
        ready=(_outstanding_intent(),),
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
        ready=(_outstanding_intent(symbol="ETHUSDT"),),
    )
    gate.admit([_pending("scn-btc")], now=NOW)  # BTC 후보 — ETH READY 와 비점유 관계
    # 기본 stub 예산 1e9 에서 0.5 x 10,000 x 0.02 = 100 차감
    assert seen["heat"].portfolio_remaining_cash == pytest.approx(1e9 - 100.0)


def _reservation(intent_id, *, risk_cash, symbol="BTCUSDT", cluster="btc"):
    """astra 반례의 예약 행 — PARTIALLY_CONSUMED 이므로 ``risk_cash`` 는 **잔여**다."""
    from auto_trade.risk.models import ReservationState, RiskReservation

    return RiskReservation(
        reservation_id=f"res-{intent_id}",
        group_id=f"grp-{intent_id}",
        intent_id=intent_id,
        intent_payload_digest="digest",
        portfolio_version=1,
        version=1,
        symbol=symbol,
        side=Side.LONG,
        correlation_cluster=cluster,
        risk_cash=risk_cash,
        notional=risk_cash * 10.0,
        initial_margin=risk_cash,
        state=ReservationState.PARTIALLY_CONSUMED,
        created_at=NOW - timedelta(minutes=5),
        expires_at=NOW + timedelta(minutes=5),
    )


def _filled_position(*, risk_cash, symbol="BTCUSDT", cluster="btc"):
    """이미 체결된 부분 — ``risk_cash = quantity x |mark - stop|`` 로 정확히 맞춘다."""
    from auto_trade.risk.models import PositionRisk

    return PositionRisk(
        position_id=f"pos-{symbol}",
        symbol=symbol,
        side=Side.LONG,
        quantity=1.0,
        entry_price=200.0,
        mark_price=200.0,
        stop_price=200.0 - risk_cash,
        leverage=10,
        correlation_cluster=cluster,
        position_version=1,
    )


def _snapshot(*, positions=(), reservations=()):
    from auto_trade.risk.models import PortfolioRiskSnapshot

    return PortfolioRiskSnapshot(
        version=1,
        as_of=NOW,
        equity=10_000.0,
        available_balance=10_000.0,
        daily_pnl=0.0,
        drawdown_fraction=0.0,
        positions=tuple(positions),
        reservations=tuple(reservations),
        kill_entries=False,
        kill_epoch=0,
        allowed_symbols=frozenset({"BTCUSDT", "ETHUSDT"}),
        bracket_version="b1",
        health_version="h1",
        correlation_clusters={"BTCUSDT": "btc", "ETHUSDT": "eth"},
    )


def _partially_filled_ready_case():
    """astra A7b S1 의 반례 그대로.

    equity 10,000 · BTC 체결분 open risk 100 · **같은** READY 의 PARTIALLY_CONSUMED 예약
    risk_cash 100(=잔여) · READY claim 200(=1.0 x 10,000 x 0.02) · 클러스터 cap 400.
    기준 예산은 손으로 적지 않고 **실제 project_heat** 로 만든다: 포트폴리오
    0.06 x 10,000 - 200 = 400, 클러스터 0.04 x 10,000 - 200 = 200 — 반례의 400/200 이 그것이다.
    """
    from auto_trade.risk.heat import project_heat
    from auto_trade.risk.models import RiskLimits

    ready = (
        replace_ns(_outstanding_intent(), intent_id="intent-a", allocation_frac=1.0),
    )
    portfolio = _snapshot(
        positions=(_filled_position(risk_cash=100.0),),
        reservations=(_reservation("intent-a", risk_cash=100.0),),
    )
    base = project_heat(portfolio, RiskLimits())
    assert base.portfolio_remaining_cash == pytest.approx(400.0)
    assert base.cluster_remaining_cash["btc"] == pytest.approx(200.0)
    return ready, portfolio, base


def _add_candidate(scenario_id, risk_cash):
    from dataclasses import replace as dc_replace

    return dc_replace(
        _arb_candidate(scenario_id, correlation_cluster="btc"),
        provisional_risk_cash=risk_cash,
    )


def test_a_partially_filled_ready_intent_is_not_charged_twice(monkeypatch) -> None:
    """A7b S1 (검수자 반례): 예약이 있는 READY 는 **이미 보이는** 위험이다.

    U3b 는 ``claim 200 - 잔여예약 100`` = 100 을 더 물려 300/100 을 만들었다. 그 100 은
    **체결분**이고, 체결분은 이미 포지션 open risk 로 heat 에서 빠져 있다 — 같은 위험의
    두 번째 청구다. 예약이 존재하는 순간 그 intent 의 미래 위험은 전부 (체결분=포지션)
    + (잔여=예약) 으로 포트폴리오 진실에 들어와 있으므로 추가 청구는 0 이어야 한다.
    """
    ready, portfolio, base = _partially_filled_ready_case()
    gate = _gate(monkeypatch, arbiter=_SelectingArbiter(()), ready=ready)

    charged, incumbents = gate._ready_claim(portfolio, ready, NOW, heat_budget=base)
    assert charged.portfolio_remaining_cash == pytest.approx(400.0)
    assert charged.cluster_remaining_cash["btc"] == pytest.approx(200.0)
    # 같은 규칙이 상관 열에도 적용된다 — position:/reservation: 열이 이미 싣고 있다.
    columns = {item.key: item.fixed_r for item in incumbents}
    assert "intent:BTCUSDT:long" not in columns
    unit_cash = 10_000.0 * max(0.005, 0.01)
    assert columns["reservation:BTCUSDT:long"] == pytest.approx(100.0 / unit_cash)
    assert columns["position:BTCUSDT:long"] == pytest.approx(100.0 / unit_cash)


def test_an_unreserved_ready_intent_is_still_charged_in_full(monkeypatch) -> None:
    """반대 방향 잠금: 예약이 **없는** READY 는 포트폴리오 진실에 안 보이므로 전액 청구된다.

    이 테스트가 없으면 위 수정은 "READY heat 청구를 없앤다"로 퇴화할 수 있다.
    """
    ready = (
        replace_ns(_outstanding_intent(), intent_id="intent-a", allocation_frac=1.0),
    )
    gate = _gate(monkeypatch, arbiter=_SelectingArbiter(()), ready=ready)
    portfolio = _snapshot()
    base = HeatBudget(
        portfolio_remaining_cash=1e9, cluster_remaining_cash={"btc": 400.0},
        unknown_reason=None,
    )
    charged, incumbents = gate._ready_claim(portfolio, ready, NOW, heat_budget=base)
    assert charged.portfolio_remaining_cash == pytest.approx(1e9 - 200.0)
    assert charged.cluster_remaining_cash["btc"] == pytest.approx(200.0)
    assert {c.key: c.fixed_r for c in incumbents}["intent:BTCUSDT:long"] == pytest.approx(
        1.0 * 0.02 / 0.01
    )


def test_the_recovered_budget_is_what_the_real_arbiter_decides_on(monkeypatch) -> None:
    """반례의 소비자 쪽 — 스텁이 아니라 ``scenario/arbiter.OpportunityArbiter`` 그대로.

    astra 가 적은 ADD claim 50 은 300/100 에서도 통과하므로 **판정을 가르지 못한다**(그
    주장은 검수자 스스로 REJECTED 했다). 판정이 갈리는 수는 150 이다: 400/200 에서는
    선택되고 300/100(U3b)·200/0(pre-U3 전액 청구)에서는 클러스터 잔여에 걸려 defer 된다.
    두 수를 다 적어 둔다 — 50 은 반례의 원문, 150 은 이 수정의 뮤테이션 검출기다.
    """
    from auto_trade.scenario.arbiter import OpportunityArbiter

    ready, portfolio, base = _partially_filled_ready_case()
    gate = _gate(monkeypatch, arbiter=_SelectingArbiter(()), ready=ready)
    charged, _ = gate._ready_claim(portfolio, ready, NOW, heat_budget=base)

    for scenario_id, risk_cash in (("scn-add-50", 50.0), ("scn-add-150", 150.0)):
        decision = OpportunityArbiter().decide(
            (_add_candidate(scenario_id, risk_cash),),
            now=ARBITER_NOW,
            heat_budget=charged,
        )
        assert decision.action is ArbitrationAction.SELECT_ONE, scenario_id
        assert decision.selected_scenario_ids == (scenario_id,)

    # 대조군: U3b 가 만들던 300/100 에서는 150 이 defer 된다(이 테스트가 무엇을 재는지의 증거).
    understated = HeatBudget(
        portfolio_remaining_cash=300.0, cluster_remaining_cash={"btc": 100.0},
        unknown_reason=None,
    )
    overcharged = OpportunityArbiter().decide(
        (_add_candidate("scn-add-150", 150.0),), now=ARBITER_NOW, heat_budget=understated
    )
    assert overcharged.action is ArbitrationAction.DEFER
    assert overcharged.reason == "portfolio_or_capacity_conflict"


def test_the_management_lane_sees_the_same_recovered_budget(monkeypatch) -> None:
    """같은 반례를 **관리 레인**에서 다시 잰다 — 한쪽 레인만 고치면 예산이 또 갈라진다."""
    ready, portfolio, base = _partially_filled_ready_case()
    gate = _gate(
        monkeypatch, arbiter=_SelectingArbiter(()), ready=ready, heat_budget=base
    )
    seen = {}
    original = gate._ready_claim

    def _recording(portfolio_snapshot, outstanding, now, *, heat_budget):
        result = original(portfolio_snapshot, outstanding, now, heat_budget=heat_budget)
        seen["heat"] = result[0]
        return result

    def _stop(*args, **kwargs):
        raise _ReadyClaimProbe()

    monkeypatch.setattr(gate, "_ready_claim", _recording)
    monkeypatch.setattr(gate, "_capture_exposure_basis", _stop)
    gate._exposure_targets_store = SimpleNamespace(
        clock=lambda: NOW, recover_latest=lambda: None, path="unused"
    )
    with pytest.raises(_ReadyClaimProbe):
        gate.allocate_management_intents((), portfolio, now=NOW)
    assert seen["heat"].portfolio_remaining_cash == pytest.approx(400.0)
    assert seen["heat"].cluster_remaining_cash["btc"] == pytest.approx(200.0)


class _ReadyClaimProbe(Exception):
    """Raised from the first management step AFTER the READY claim, to prove it ran."""


def test_both_allocation_lanes_charge_the_same_ready_claim(monkeypatch) -> None:
    """U3 / A1-10: 진입 레인만 READY heat 를 차감하고 관리 레인은 안 하던 불일치의 봉합.

    반례였던 사실: 잔여 heat 100 · 미예약 READY 청구 80 인 틱에서 진입 후보는 20 으로,
    같은 틱의 관리 ADD 는 100 으로 읽었다(관리 레인은 ``project_heat`` 원값을 그대로 썼다).
    이제 두 레인 모두 ``_ready_claim`` 하나를 통과하므로 한쪽만 건너뛰는 것이 불가능하다.
    """
    ready = (_outstanding_intent(symbol="ETHUSDT"),)
    gate = _gate(monkeypatch, arbiter=_SelectingArbiter(()), ready=ready)
    portfolio = SimpleNamespace(
        equity=10_000.0, correlation_clusters={}, positions=(), reservations=(),
        as_of=NOW, version=1,
    )
    base = HeatBudget(
        portfolio_remaining_cash=1e9, cluster_remaining_cash={}, unknown_reason=None
    )

    charged, incumbents = gate._ready_claim(portfolio, ready, NOW, heat_budget=base)
    # The conservative upper bound is unchanged: 0.5 x 10,000 x 0.02 = 100.
    assert charged.portfolio_remaining_cash == pytest.approx(1e9 - 100.0)
    # The same call also produces the correlation column, so the two inputs cannot diverge.
    assert [item.key for item in incumbents] == ["intent:ETHUSDT:long"]

    # WIRING: the management lane must reach that exact function. Fail this and the two lanes
    # have drifted apart again (the pre-U3 state), whatever the numbers above say.
    seen = {}
    original = gate._ready_claim

    def _recording(portfolio_snapshot, outstanding, now, *, heat_budget):
        result = original(portfolio_snapshot, outstanding, now, heat_budget=heat_budget)
        seen["heat"] = result[0]
        return result

    def _stop(*args, **kwargs):
        raise _ReadyClaimProbe()

    monkeypatch.setattr(gate, "_ready_claim", _recording)
    monkeypatch.setattr(gate, "_capture_exposure_basis", _stop)
    gate._exposure_targets_store = SimpleNamespace(
        clock=lambda: NOW, recover_latest=lambda: None, path="unused"
    )
    with pytest.raises(_ReadyClaimProbe):
        gate.allocate_management_intents((), portfolio, now=NOW)
    assert seen["heat"].portfolio_remaining_cash == pytest.approx(1e9 - 100.0)


# ── E-2 (2026-09-03 실가동 부검): 점유는 intent 가 아직 자기 영역 안에 있을 때만 ──


def replace_ns(namespace, **changes):
    """A SimpleNamespace stand-in updated in place-free fashion (fixtures are not frozen)."""
    values = dict(vars(namespace))
    values.update(changes)
    return SimpleNamespace(**values)


def _outstanding_intent(
    *, low=99.0, high=101.0, reference=100.0, boundary=95.0, symbol="BTCUSDT"
):
    """READY outbox 에 남아 있는 진입 intent 의 점유 판정에 필요한 좌표만 실은 대역."""
    return SimpleNamespace(
        symbol=symbol,
        allocation_frac=0.5,
        side=Side.LONG,
        entry_band=PriceBand(low, high, reference),
        invalidation=SimpleNamespace(boundary=boundary),
        trigger_evidence=SimpleNamespace(confirmed_beyond_band=False),
    )


def _book_at(mid: float):
    return SimpleNamespace(
        book_ticker=lambda symbol: SimpleNamespace(
            bid_price=mid - 0.05, ask_price=mid + 0.05
        )
    )


def test_a_drifted_outstanding_intent_stops_occupying_its_symbol(monkeypatch) -> None:
    """라이브 결함: 밴드 밖으로 간 시장 때문에 보류된 intent 가 TTL 15분 동안 심볼을
    점유해 다른 시나리오를 전부 defer 시켰다(band_drifted 1,176건 · 0/N admitted 98건).
    선언 영역에 시장이 없는 intent 는 그 심볼의 살아 있는 기회가 아니다 — 경쟁 후보를
    막지 않는다."""
    arbiter = _SelectingArbiter(("scn-btc",))
    gate = _gate(
        monkeypatch,
        arbiter=arbiter,
        build=lambda intent, portfolio, now, **kw: (_arb_candidate(intent.scenario_id), now),
        ready=(_outstanding_intent(),),
        book_source=_book_at(150.0),  # 밴드 [99,101] 밖으로 달아난 시장
    )
    report = gate.admit([_pending("scn-btc")], now=NOW)
    assert report.admitted == {("scn-btc", "leg-1")}
    assert report.deferred == {}


def test_an_in_band_outstanding_intent_still_occupies_its_symbol(monkeypatch) -> None:
    """08-05 계약은 그대로다: 자기 영역 안에 있는 intent 는 여전히 심볼 하나를 잡는다
    (같은 북에 상충 주문 2건 금지)."""
    arbiter = _SelectingArbiter(("scn-btc",))
    gate = _gate(
        monkeypatch,
        arbiter=arbiter,
        build=lambda intent, portfolio, now, **kw: (_arb_candidate(intent.scenario_id), now),
        ready=(_outstanding_intent(),),
        book_source=_book_at(100.0),  # 밴드 한가운데 — 곧 체결될 수 있다
    )
    report = gate.admit([_pending("scn-btc")], now=NOW)
    assert report.admitted == frozenset()
    assert report.deferred == {("scn-btc", "leg-1"): DEFER_OUTBOX_CONFLICT}
    assert arbiter.batches == []


def test_an_unreadable_book_keeps_the_symbol_occupied(monkeypatch) -> None:
    """fail-closed: 점유 여부를 못 읽으면 이 메서드가 없던 시절과 같이 잡아 둔다."""
    def _boom(symbol):
        raise RuntimeError("book unavailable")

    arbiter = _SelectingArbiter(("scn-btc",))
    gate = _gate(
        monkeypatch,
        arbiter=arbiter,
        build=lambda intent, portfolio, now, **kw: (_arb_candidate(intent.scenario_id), now),
        ready=(_outstanding_intent(),),
        book_source=SimpleNamespace(book_ticker=_boom),
    )
    report = gate.admit([_pending("scn-btc")], now=NOW)
    assert report.deferred == {("scn-btc", "leg-1"): DEFER_OUTBOX_CONFLICT}


def test_occupancy_is_not_probed_for_symbols_no_candidate_wants(monkeypatch) -> None:
    """B6 F-6: 점유 판정은 **경쟁 중인 심볼**에만 필요하다(아래 defer 판정이 그 집합만 읽는다).
    그런데 판정 1건 = 라이브 ``book_ticker`` GET 1건이라, 대기 후보가 없는 심볼의 outstanding
    intent 는 watch 틱마다 아무도 묻지 않는 질문에 네트워크 왕복을 사왔다."""
    probed: list[str] = []

    def _counting_book_ticker(symbol):
        probed.append(symbol)
        return SimpleNamespace(bid_price=99.95, ask_price=100.05)

    eth_intent = _outstanding_intent()
    eth_intent.symbol = "ETHUSDT"  # 대기 후보(BTC)와 겹치지 않는 심볼
    gate = _gate(
        monkeypatch,
        arbiter=_SelectingArbiter(("scn-btc",)),
        build=lambda intent, portfolio, now, **kw: (_arb_candidate(intent.scenario_id), now),
        ready=(eth_intent,),
        book_source=SimpleNamespace(book_ticker=_counting_book_ticker),
    )

    report = gate.admit([_pending("scn-btc")], now=NOW)

    assert probed == []  # ETH 점유 여부는 이 틱의 판정에 쓰이지 않는다
    assert report.admitted == {("scn-btc", "leg-1")}


def test_occupancy_is_still_probed_for_a_contested_symbol(monkeypatch) -> None:
    """반대 방향 잠금: 경쟁 심볼이면 종전대로 판정하고(GET 1회) 점유 계약이 유지된다."""
    probed: list[str] = []

    def _counting_book_ticker(symbol):
        probed.append(symbol)
        return SimpleNamespace(bid_price=99.95, ask_price=100.05)

    gate = _gate(
        monkeypatch,
        arbiter=_SelectingArbiter(("scn-btc",)),
        build=lambda intent, portfolio, now, **kw: (_arb_candidate(intent.scenario_id), now),
        ready=(_outstanding_intent(),),
        book_source=SimpleNamespace(book_ticker=_counting_book_ticker),
    )

    report = gate.admit([_pending("scn-btc")], now=NOW)

    assert probed == ["BTCUSDT"]
    assert report.deferred == {("scn-btc", "leg-1"): DEFER_OUTBOX_CONFLICT}


def test_a_drifted_intent_still_claims_its_heat(monkeypatch) -> None:
    """심볼은 놓아도 예산은 놓지 않는다 — 밴드로 돌아오는 순간 체결될 수 있다."""
    gate = _gate(
        monkeypatch,
        arbiter=_SelectingArbiter(()),
        ready=(_outstanding_intent(),),
        book_source=_book_at(150.0),
    )
    portfolio = SimpleNamespace(
        equity=10_000.0, correlation_clusters={}, positions=(), reservations=()
    )
    budget = HeatBudget(
        portfolio_remaining_cash=1_000.0, cluster_remaining_cash={}, unknown_reason=None
    )
    charged = gate._deduct_outstanding_heat(
        budget, (_outstanding_intent(),), portfolio, NOW
    )
    # 0.5 x 10,000 x 0.02 = 100 이 여전히 차감된다.
    assert charged.portfolio_remaining_cash == pytest.approx(900.0)


# ── E-5: outbox 점유 기각의 관측 갭 봉합 ─────────────────────────────────────────────


def _occupancy_lines(caplog):
    return [r.message for r in caplog.records if "symbol held by" in r.message]


def test_an_outbox_only_defer_is_logged_once_per_state(monkeypatch, caplog) -> None:
    """라이브 관측 갭(2026-09-03): 후보가 **전부** outbox 점유로 기각되면 조립 목록이
    비어 ``if not candidates:`` 에서 조기 반환하므로 기존 요약 로그 라인에 닿지 못했다 —
    즉 그 기각은 로그가 0줄이었다. 상태가 바뀔 때만 1줄 남긴다(틱마다 홍수 금지)."""
    import logging

    arbiter = _SelectingArbiter(("scn-btc",))
    gate = _gate(
        monkeypatch,
        arbiter=arbiter,
        build=lambda intent, portfolio, now, **kw: (_arb_candidate(intent.scenario_id), now),
        ready=(_outstanding_intent(),),
        book_source=_book_at(100.0),  # 밴드 안 = 점유 유지
    )
    with caplog.at_level(logging.INFO, logger="auto_trade.app.opportunity_gate"):
        first = gate.admit([_pending("scn-btc")], now=NOW)
        assert first.deferred == {("scn-btc", "leg-1"): DEFER_OUTBOX_CONFLICT}
        assert arbiter.batches == []  # 조립조차 안 했다 = 기존 요약 로그는 못 닿는다
        lines = _occupancy_lines(caplog)
        assert len(lines) == 1
        assert "BTCUSDT" in lines[0] and "scn-btc" in lines[0]

        # 같은 상태의 다음 틱들은 조용하다.
        gate.admit([_pending("scn-btc")], now=NOW + timedelta(seconds=5))
        gate.admit([_pending("scn-btc")], now=NOW + timedelta(seconds=10))
        assert len(_occupancy_lines(caplog)) == 1


def test_a_changed_occupancy_state_logs_again(monkeypatch, caplog) -> None:
    """상태가 바뀌면(다른 시나리오가 밀림) 다시 1줄 — 침묵이 사실을 덮지 않는다."""
    import logging

    gate = _gate(
        monkeypatch,
        arbiter=_SelectingArbiter(()),
        build=lambda intent, portfolio, now, **kw: (_arb_candidate(intent.scenario_id), now),
        ready=(_outstanding_intent(),),
        book_source=_book_at(100.0),
    )
    with caplog.at_level(logging.INFO, logger="auto_trade.app.opportunity_gate"):
        gate.admit([_pending("scn-a")], now=NOW)
        gate.admit([_pending("scn-b")], now=NOW + timedelta(seconds=5))
    assert len(_occupancy_lines(caplog)) == 2


def test_no_outbox_conflict_logs_nothing_and_clears_the_state(monkeypatch, caplog) -> None:
    """점유가 풀린 틱은 조용하고, 그 다음 재점유는 다시 기록된다(래치 잔류 금지)."""
    import logging

    gate = _gate(
        monkeypatch,
        arbiter=_SelectingArbiter(("scn-btc",)),
        build=lambda intent, portfolio, now, **kw: (_arb_candidate(intent.scenario_id), now),
        ready=(_outstanding_intent(),),
        book_source=_book_at(100.0),
    )
    with caplog.at_level(logging.INFO, logger="auto_trade.app.opportunity_gate"):
        gate.admit([_pending("scn-btc")], now=NOW)
        assert len(_occupancy_lines(caplog)) == 1
        gate._book_source = _book_at(150.0)  # 시장이 밴드 밖 = 점유 해제
        released = gate.admit([_pending("scn-btc")], now=NOW + timedelta(seconds=5))
        assert released.admitted == {("scn-btc", "leg-1")}
        assert len(_occupancy_lines(caplog)) == 1  # 새 줄 없음
        gate._book_source = _book_at(100.0)  # 재점유
        gate.admit([_pending("scn-btc")], now=NOW + timedelta(seconds=10))
        assert len(_occupancy_lines(caplog)) == 2
