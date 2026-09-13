"""S07: the correlation-aware JOINT ALLOCATION at 04 admission (R4 §2-c).

This file used to lock two PRE-SELECTION MEMBERSHIP rules — a three-symbol universe and a fixed
2R/2R/3R directional budget. R4 §2-c item 5 retired both ("BTC bias·RS는 조건부 수익분포의 입력으로
사용하며 3심볼 사전 배제 규칙을 대체합니다"), so what is locked here now is the allocation that
replaced them and — just as deliberately — the properties that keep the replacement from becoming a
new way to starve the book:

  * every candidate is PRICED before it is judged (the retired rule refused symbols before assembly,
    which is how the book\'s only armed leg could be deleted unseen for 3.5h);
  * an UNMEASURED cell is not read as a losing one — the 2026-09-04 fix must not become the
    supply-to-zero regression 대표님 forbade ("핑계 금지"), and R4 §15.4 separates "미측정" from
    "측정된 음의 엣지" explicitly;
  * every degraded path (no view, stale view, inactive view, no covariance, unreadable book, a
    solver fault) RELEASES the narrowing rather than failing closed — 06, the arbiter and the
    reservation cap are the fail-CLOSED gates, and this stage is not one of them;
  * the market view still reaches the gate, but only as a CONDITIONAL-DISTRIBUTION input.

The candidate builder is stubbed, exactly as ``tests/auto_trade/app/test_opportunity_gate.py``
does: these are admission-policy contracts, and the real producer assembly is covered by the
shadow e2e smoke.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from auto_trade.app.opportunity_gate import (
    DEFER_ALLOCATION_BOOK,
    DEFER_ALLOCATION_CAPITAL,
    DEFER_ALLOCATION_SOLVER,
    DEFER_ALLOCATION_ZERO_WEIGHT,
    DEFER_ARBITER,
    DEFER_STRATEGY_NOT_ENTERING,
    ArbiterOpportunityGate,
    PendingEntryIntent,
)
from auto_trade.observe.market_view import (
    BIAS_UP,
    MarketView,
    MarketViewHolder,
)
from auto_trade.risk.heat import HeatBudget
from auto_trade.risk.joint_allocation import (
    AllocationBindingHolder,
    CovarianceEstimate,
    JointAllocationPolicy,
    absent_covariance,
    solve_allocation,
)
from auto_trade.risk.models import ReservationState
from auto_trade.scenario.models import PriceBand
from auto_trade.scenario.arbiter import (
    ArbitrationAction,
    ArbitrationDecision,
    OpportunityCandidate,
)
from auto_trade.strategy.models import Side

from tests.auto_trade.scenario.test_edge_arbiter import _edge, _feasibility

NOW = datetime(2026, 9, 5, 12, 0, tzinfo=timezone.utc)
EQUITY = 10_000.0
#: One R = one unit trade\'s risk as a fraction of equity (the book\'s base day R). The allocation
#: counts unit trades, not equity fractions — the same unit the retired budget used.
UNIT_R = 0.01


def _r(units: float) -> float:
    """Risk cash worth ``units`` R at this fixture\'s equity and unit (1R = 100 USDT)."""
    return units * EQUITY * UNIT_R


# ── fixtures ────────────────────────────────────────────────────────────────────────────


def _pending(
    scenario_id,
    *,
    leg_id="leg-1",
    symbol="BTCUSDT",
    side=Side.LONG,
    strategy_id="B_breakout_day",
    allocation_frac=1.0,
):
    return PendingEntryIntent(
        scenario_id=scenario_id,
        leg_id=leg_id,
        intent=SimpleNamespace(
            scenario_id=scenario_id,
            leg_id=leg_id,
            symbol=symbol,
            side=side,
            strategy_id=strategy_id,
            allocation_frac=allocation_frac,
            intent_id=f"int-{scenario_id}-{leg_id}",
            # S07 검수 R2: the gate prices each allocation column's R denominator off the intent's
            # DECLARED geometry (``|사이징 좌표 − 무장 스톱| / 좌표``), so the stand-in carries the
            # two coordinates that fix it — 1% for a long band at 100 with its stop at 99.
            entry_band=PriceBand(99.5, 100.0, 100.0)
            if side is Side.LONG
            else PriceBand(100.0, 100.5, 100.0),
            invalidation=SimpleNamespace(
                boundary=99.0 if side is Side.LONG else 101.0
            ),
        ),
    )


def _candidate(
    scenario_id,
    *,
    symbol="BTCUSDT",
    side=Side.LONG,
    risk_cash=None,
    graduated=True,
    net_lcb=0.3,
):
    """A candidate whose edge is GRADUATED by default — i.e. its ``mu`` is a measurement.

    ``graduated=False`` makes it an exploration cell, which the allocator must not optimize away
    (see :func:`test_an_unmeasured_cell_is_not_deleted_as_if_it_were_a_losing_one`).
    """
    return OpportunityCandidate(
        scenario_id=scenario_id,
        symbol=symbol,
        side=side,
        thesis_key=f"{symbol}:strat:{side.value}",
        correlation_cluster="crypto-majors",
        liquidity_pool=symbol,
        provisional_risk_cash=_r(1.0) if risk_cash is None else risk_cash,
        capacity_claim_fraction=0.3,
        edge=_edge(
            scenario_id,
            side=side,
            graduated=graduated,
            net_lcb=net_lcb,
            # An ungraduated cell carries no calibration band by contract — the band IS the
            # graduation. Passing one would be a fixture that could not exist in the runtime.
            **({} if graduated else {"calibration_band": None}),
        ),
        feasibility=_feasibility(scenario_id),
    )


def _position(symbol, side, risk_cash, *, mark_price=100.0, stop_price=99.0):
    """Only the members the incumbent reader touches.

    Mark-based risk + side + symbol, plus the ARMED STOP that fixes this incumbent column's own R
    denominator (S07 검수 R2: a symbol no column can price is dropped from the covariance).
    """
    return SimpleNamespace(
        symbol=symbol,
        side=side,
        risk_cash=risk_cash,
        mark_price=mark_price,
        stop_price=stop_price,
    )


def _reservation(
    symbol, side, risk_cash, state=ReservationState.RESERVED, *, notional=None
):
    return SimpleNamespace(
        symbol=symbol,
        side=side,
        risk_cash=risk_cash,
        state=state,
        # risk_cash / notional = |entry - stop| / entry — the same R denominator, already on the row.
        notional=(risk_cash * 100.0) if notional is None else notional,
    )


class _SelectAll:
    def __init__(self):
        self.batches: list = []

    def decide(self, candidates, *, now, heat_budget):
        del now, heat_budget
        ids = tuple(item.scenario_id for item in candidates)
        self.batches.append(ids)
        return ArbitrationDecision(
            ArbitrationAction.SELECT_SET if len(ids) != 1 else ArbitrationAction.SELECT_ONE,
            ids,
            (),
            "stub",
        )


def _view(*, bias=BIAS_UP, active=True, tick_as_of=NOW, ranks=None):
    return MarketView(
        tick_as_of=tick_as_of,
        anchor_symbol="BTCUSDT",
        btc_bias=bias,
        rs_rank={"ETHUSDT": 1, "XRPUSDT": 2} if ranks is None else ranks,
        inputs_active=active,
        reasons=("anchor_structure_up",) if active else ("inputs_inactive",),
        revision=1,
    )


def _gate(
    monkeypatch,
    *,
    arbiter,
    build,
    view=None,
    positions=(),
    reservations=(),
    demoted=None,
    market_view_max_age=None,
    heat_cash=1e9,
    covariance_source=None,
    policy=None,
):
    portfolio = SimpleNamespace(
        equity=EQUITY,
        correlation_clusters={},
        positions=tuple(positions),
        reservations=tuple(reservations),
    )
    holder = MarketViewHolder()
    if view is not None:
        holder.publish(view)
    bindings = AllocationBindingHolder()
    gate = ArbiterOpportunityGate(
        book_source=SimpleNamespace(),
        portfolio_port=SimpleNamespace(current=lambda now: portfolio),
        calibration_store=SimpleNamespace(),
        limits=SimpleNamespace(
            max_symbol_notional_fraction=0.3,
            max_trade_risk_fraction=0.02,
            max_fill_risk_drift=1.8,
        ),
        depth_limit=100,
        feasibility_ttl=timedelta(seconds=30),
        ready_intent_reader=lambda: (),
        arbiter=arbiter,
        # Explicit holder per gate — never the process-wide default, so one test cannot
        # publish readings another test then silently conditions on.
        market_view_reader=holder.latest,
        exposure_unit_r_fraction=UNIT_R,
        demoted_strategy_ids=demoted,
        covariance_source=covariance_source,
        allocation_policy=policy,
        # Same isolation for the allocation binding seam.
        allocation_binding_publisher=bindings.publish,
        **(
            {}
            if market_view_max_age is None
            else {"market_view_max_age": market_view_max_age}
        ),
    )
    gate._test_bindings = bindings
    monkeypatch.setattr(
        "auto_trade.app.opportunity_gate.project_heat",
        lambda snapshot, limits: HeatBudget(
            portfolio_remaining_cash=heat_cash,
            cluster_remaining_cash={},
            unknown_reason=None,
        ),
    )
    monkeypatch.setattr(gate, "_build_candidate", build)
    return gate


def _builder(record=None, **candidate_kwargs):
    def build(intent, portfolio, now, **kwargs):
        if record is not None:
            record.append((intent.scenario_id, intent.symbol, intent.side))
        return (
            _candidate(
                intent.scenario_id,
                symbol=intent.symbol,
                side=intent.side,
                **candidate_kwargs,
            ),
            now,
        )

    return build


def _equicorrelated(symbols, rho, *, variance=1.0):
    size = len(symbols)
    matrix = tuple(
        tuple(variance if i == j else rho * variance for j in range(size))
        for i in range(size)
    )
    return CovarianceEstimate(
        symbols=tuple(symbols),
        matrix=matrix,
        sample_count=240,
        n_eff=120.0,
        shrinkage=0.05,
        window_start=NOW - timedelta(days=3),
        window_end=NOW,
        source="normal",
    )


# ── the replacement: every candidate is priced, then jointly allocated ──────────────────


def test_every_candidate_is_priced_before_it_is_judged(monkeypatch):
    """The retired universe rule refused symbols BEFORE assembly to save two public GETs.

    That cheapness was the defect: an unpriced candidate cannot enter an allocation vector at all,
    and "we never looked" is exactly how the book\'s only armed leg was deleted unseen. Every
    surviving candidate now reaches the pricer.
    """
    assembled: list = []
    arbiter = _SelectAll()
    gate = _gate(monkeypatch, arbiter=arbiter, build=_builder(assembled), view=_view())
    report = gate.admit(
        [
            _pending("scn-eth", symbol="ETHUSDT"),
            _pending("scn-sol", symbol="SOLUSDT"),
            _pending("scn-xrp", symbol="XRPUSDT"),
        ],
        now=NOW,
    )
    assert sorted(entry[1] for entry in assembled) == ["ETHUSDT", "SOLUSDT", "XRPUSDT"]
    assert report.admitted == {
        ("scn-eth", "leg-1"),
        ("scn-sol", "leg-1"),
        ("scn-xrp", "leg-1"),
    }


def test_a_symbol_outside_the_old_three_is_admitted_on_its_own_economics(monkeypatch):
    """The substance of R4 §2-c item 5: membership is gone.

    Under the retired rule a LONG on the third-ranked alt was refused outright regardless of its
    edge. It now competes — bias and rank only tilt its ``mu``, and with the tilt unmeasured
    (coefficient 0.0) they do not even do that yet.
    """
    gate = _gate(monkeypatch, arbiter=_SelectAll(), build=_builder(), view=_view())
    report = gate.admit([_pending("scn-sol", symbol="SOLUSDT")], now=NOW)
    assert report.admitted == {("scn-sol", "leg-1")}
    assert report.deferred == {}


def test_the_wrong_side_of_the_bias_is_no_longer_a_refusal(monkeypatch):
    gate = _gate(monkeypatch, arbiter=_SelectAll(), build=_builder(), view=_view(bias=BIAS_UP))
    report = gate.admit(
        [_pending("scn-eth-short", symbol="ETHUSDT", side=Side.SHORT)], now=NOW
    )
    assert report.admitted == {("scn-eth-short", "leg-1")}


def test_an_unmeasured_cell_is_not_deleted_as_if_it_were_a_losing_one(monkeypatch):
    """R4 §15.4: "미측정 / 측정됐지만 불확실 / 측정된 음의 엣지 / 탐색 가치" are four states.

    An ungraduated cell\'s edge LCB is negative BECAUSE nothing has been measured. Feeding that to
    the optimizer as ``mu`` would zero every unmeasured setup — which is the entire live roster —
    and turn the joint allocation into the supply-to-zero rule this slice exists to remove.
    """
    gate = _gate(
        monkeypatch,
        arbiter=_SelectAll(),
        build=_builder(graduated=False, net_lcb=-0.4),
        view=None,
    )
    report = gate.admit([_pending("scn-btc")], now=NOW)
    assert report.admitted == {("scn-btc", "leg-1")}
    assert report.deferred == {}


def test_a_measured_negative_edge_receives_no_allocation(monkeypatch):
    """The other half of the same distinction: a MEASURED loser is refused, and says so."""
    gate = _gate(
        monkeypatch,
        arbiter=_SelectAll(),
        build=_builder(graduated=True, net_lcb=-0.4),
        view=None,
    )
    report = gate.admit([_pending("scn-neg")], now=NOW)
    assert report.admitted == frozenset()
    assert report.deferred == {("scn-neg", "leg-1"): DEFER_ALLOCATION_ZERO_WEIGHT}


def test_exploration_claims_are_rationed_pro_rata_rather_than_deleted(monkeypatch):
    """Which candidate WINS is the arbiter\'s question; the allocator only sizes."""
    gate = _gate(
        monkeypatch,
        arbiter=_SelectAll(),
        build=_builder(graduated=False),  # exploration claims, each 1R
        view=None,
        heat_cash=_r(2.0),  # only 2R of shared capital for three 1R claims
    )
    report = gate.admit(
        [
            _pending("scn-a", symbol="BTCUSDT"),
            _pending("scn-b", symbol="ETHUSDT"),
            _pending("scn-c", symbol="SOLUSDT"),
        ],
        now=NOW,
    )
    assert report.admitted == {
        ("scn-a", "leg-1"),
        ("scn-b", "leg-1"),
        ("scn-c", "leg-1"),
    }


def test_zero_shared_capital_defers_with_an_allocation_code(monkeypatch):
    gate = _gate(
        monkeypatch,
        arbiter=_SelectAll(),
        build=_builder(),
        view=None,
        heat_cash=0.0,
    )
    report = gate.admit([_pending("scn-btc")], now=NOW)
    assert report.admitted == frozenset()
    assert set(report.deferred.values()) <= {
        DEFER_ALLOCATION_CAPITAL,
        DEFER_ALLOCATION_ZERO_WEIGHT,
    }


# ── correlation actually reaches the decision ───────────────────────────────────────────


def test_a_correlated_incumbent_book_shrinks_a_new_candidate(monkeypatch):
    """The 2026-09-04 lesson as an assertion, now continuous instead of a membership verdict.

    A candidate on an empty book and the same candidate beside a large, highly-correlated position
    are not worth the same amount of risk. The allocation expresses that as a SIZE, so the second
    case receives strictly less than the first.
    """
    estimate = _equicorrelated(("BTCUSDT", "ETHUSDT"), 0.95)
    captured: list = []

    class _Capture(JointAllocationPolicy):
        def allocate(self, opportunities, covariance, *, capital_r, **kwargs):
            result = solve_allocation(opportunities, covariance, capital_r=capital_r)
            captured.append(result.weight_for("scn-eth"))
            return result

    for positions in ((), (_position("BTCUSDT", Side.LONG, _r(3.0)),)):
        gate = _gate(
            monkeypatch,
            arbiter=_SelectAll(),
            build=_builder(),
            view=None,
            covariance_source=lambda now: estimate,
            positions=positions,
            policy=_Capture(),
        )
        gate.admit([_pending("scn-eth", symbol="ETHUSDT")], now=NOW)

    on_empty_book, beside_correlated_book = captured
    assert beside_correlated_book < on_empty_book


def test_two_legs_of_one_setup_share_one_allocation_column(monkeypatch):
    """R4 §2-c item 4: one thesis split into legs is still ONE bet, not two."""
    gate = _gate(monkeypatch, arbiter=_SelectAll(), build=_builder(), view=None)
    report = gate.admit(
        [
            _pending("scn-a", leg_id="leg-1", allocation_frac=0.5),
            _pending("scn-a", leg_id="leg-2", allocation_frac=0.5),
        ],
        now=NOW,
    )
    assert report.admitted == {("scn-a", "leg-1"), ("scn-a", "leg-2")}


# ── fail-open: the allocation releases whenever it cannot see ───────────────────────────


def test_no_published_view_still_allocates(monkeypatch):
    gate = _gate(monkeypatch, arbiter=_SelectAll(), build=_builder(), view=None)
    report = gate.admit([_pending("scn-sol", symbol="SOLUSDT")], now=NOW)
    assert report.admitted == {("scn-sol", "leg-1")}


def test_a_stale_view_drops_the_tilt_but_not_the_allocation(monkeypatch):
    """A dead scan lane must not keep a frozen reading alive past its shelf life."""
    gate = _gate(
        monkeypatch,
        arbiter=_SelectAll(),
        build=_builder(),
        view=_view(tick_as_of=NOW - timedelta(hours=1)),
    )
    report = gate.admit([_pending("scn-sol", symbol="SOLUSDT")], now=NOW)
    assert report.admitted == {("scn-sol", "leg-1")}


def test_an_inactive_view_drops_the_tilt_but_not_the_allocation(monkeypatch):
    gate = _gate(monkeypatch, arbiter=_SelectAll(), build=_builder(), view=_view(active=False))
    report = gate.admit([_pending("scn-sol", symbol="SOLUSDT")], now=NOW)
    assert report.admitted == {("scn-sol", "leg-1")}


def test_a_view_reader_that_raises_drops_the_tilt_but_not_the_allocation(monkeypatch):
    def _boom():
        raise RuntimeError("holder exploded")

    gate = _gate(monkeypatch, arbiter=_SelectAll(), build=_builder(), view=None)
    gate._market_view_reader = _boom
    report = gate.admit([_pending("scn-sol", symbol="SOLUSDT")], now=NOW)
    assert report.admitted == {("scn-sol", "leg-1")}


def _raise_estimator(now):
    raise RuntimeError("estimator exploded")


@pytest.mark.parametrize(
    "source",
    [
        None,
        lambda now: None,
        _raise_estimator,
        lambda now: "not a covariance",
        lambda now: absent_covariance("no_observations"),
    ],
    ids=["unwired", "not_produced", "raises", "wrong_type", "declared_absent"],
)
def test_every_degraded_covariance_path_still_supplies(monkeypatch, source):
    """측정 부재는 공급 중단이 아니라 **보수적 상관**으로 처리된다(§3-M②·핑계 금지).

    부재의 방향만 뒤집혔다: 독립(0)이 아니라 최대로 위험을 더하는 쪽
    (``joint_allocation.solve_allocation`` 의 미측정 교차항). 단일 후보는 교차항이 없으므로
    종전과 같은 크기로 입장한다 — 관측 레인이 눈을 감아도 책이 굶지 않는다.
    """
    gate = _gate(
        monkeypatch, arbiter=_SelectAll(), build=_builder(), view=None,
        covariance_source=source,
    )
    report = gate.admit([_pending("scn-btc")], now=NOW)
    assert report.admitted == {("scn-btc", "leg-1")}


def test_a_solver_fault_defers_the_batch_instead_of_publishing_unallocated_risk(monkeypatch):
    """S07 검수 item 12 (safety F9): 해가 없는데 발행하는 것은 완화이지 공급이 아니다.

    S07 초안은 solver 예외를 삼키고 "기존 게이트만으로" 배치를 통과시켰다. 그 경로에서 배분은
    아무 것도 좁히지 않으므로, 산술 버그 하나가 상관 규율 전체를 조용히 꺼버린다. **측정 부재**와
    달리(그건 보수적 상수로 대체 가능하다) 예외는 **상태를 모르는** 것이라 보류가 맞다 — 소비도
    아니고 은퇴도 아니라, 다음 tick 에 다시 경쟁한다.
    """

    class _Exploding:
        conditional_tilt_r = 0.0

        def allocate(self, opportunities, covariance, *, capital_r, **kwargs):
            raise RuntimeError("solver exploded")

    gate = _gate(monkeypatch, arbiter=_SelectAll(), build=_builder(), view=None)
    gate._allocation_policy = _Exploding()
    report = gate.admit([_pending("scn-btc")], now=NOW)
    assert report.admitted == frozenset()
    assert report.deferred == {("scn-btc", "leg-1"): DEFER_ALLOCATION_SOLVER}


def test_a_position_without_a_stop_is_skipped_rather_than_crashing_the_gate(monkeypatch):
    """``risk_cash is None`` already makes project_heat defer the batch upstream."""
    gate = _gate(
        monkeypatch,
        arbiter=_SelectAll(),
        build=_builder(),
        view=None,
        positions=(_position("BTCUSDT", Side.LONG, None),),
    )
    report = gate.admit([_pending("scn-btc")], now=NOW)
    assert report.admitted == {("scn-btc", "leg-1")}


def test_an_unreadable_book_defers_instead_of_allocating_against_an_empty_one(monkeypatch):
    """S07 검수 item 12 (safety F9): 못 읽은 책을 **빈 책**으로 배분하지 않는다.

    빈 incumbent 벡터는 살아있는 포지션이 걸어야 할 상관 할인을 전부 지운다 — 책 판독 실패가
    상관 없는 5다리 적재의 허가증이 되는 경로(2026-09-04 실패의 에러 경로 재입장)다.
    """
    gate = _gate(monkeypatch, arbiter=_SelectAll(), build=_builder(), view=None)
    gate._portfolio_port = SimpleNamespace(
        # ``positions``/``reservations`` 는 실제 ``PortfolioState`` 의 필수 필드다 — 빠지면 게이트가
        # AttributeError 로 fail-closed 해서 이 테스트가 보려는 **책 판독 실패** 사유 대신
        # ``opportunity_gate_error`` 가 나온다(위 ``_gate`` 의 스텁과 같은 모양으로 맞춘다).
        current=lambda now: SimpleNamespace(
            equity=EQUITY, correlation_clusters={}, positions=(), reservations=()
        )
    )
    report = gate.admit([_pending("scn-btc")], now=NOW)
    assert report.admitted == frozenset()
    assert report.deferred == {("scn-btc", "leg-1"): DEFER_ALLOCATION_BOOK}


def test_active_reservations_are_incumbents_and_released_ones_are_not(monkeypatch):
    """One definition of "a live claim" — the same population ``project_heat`` sums."""
    estimate = _equicorrelated(("BTCUSDT",), 1.0)
    seen: list = []

    class _Capture(JointAllocationPolicy):
        def allocate(self, opportunities, covariance, *, capital_r, **kwargs):
            seen.append(
                round(sum(item.fixed_r for item in opportunities if item.is_incumbent), 6)
            )
            return solve_allocation(opportunities, covariance, capital_r=capital_r)

    for reservation in (
        _reservation("BTCUSDT", Side.LONG, _r(1.9)),
        _reservation("BTCUSDT", Side.LONG, _r(1.9), state=ReservationState.RELEASED),
    ):
        gate = _gate(
            monkeypatch,
            arbiter=_SelectAll(),
            build=_builder(),
            view=None,
            reservations=(reservation,),
            covariance_source=lambda now: estimate,
            policy=_Capture(),
        )
        gate.admit([_pending("scn-a")], now=NOW)
    assert seen == [pytest.approx(1.9), 0.0]


# ── the approval binding (R4 §2-c) ──────────────────────────────────────────────────────


def test_the_allocation_binding_is_published_for_the_entry_lane_to_stamp(monkeypatch):
    """R4 binds ``(portfolio version, allocation version, distribution digest, ...)`` to approvals.

    06 approves on a LATER tick than this solve, so the identity is published here for that lane
    to stamp — and, at fill time, to compare against.
    """
    gate = _gate(monkeypatch, arbiter=_SelectAll(), build=_builder(), view=None)
    assert gate._test_bindings.latest() is None
    gate.admit([_pending("scn-btc")], now=NOW)
    binding = gate._test_bindings.latest()
    assert binding is not None and binding.recorded


def test_a_changed_book_produces_a_different_allocation_identity(monkeypatch):
    """The binding must actually TRACK the solve — a constant would make the fill re-check inert."""
    first = _gate(monkeypatch, arbiter=_SelectAll(), build=_builder(), view=None)
    first.admit([_pending("scn-btc")], now=NOW)

    second = _gate(
        monkeypatch,
        arbiter=_SelectAll(),
        build=_builder(),
        view=None,
        positions=(_position("BTCUSDT", Side.LONG, _r(2.0)),),
    )
    second.admit([_pending("scn-btc")], now=NOW)

    assert (
        first._test_bindings.latest().allocation_version
        != second._test_bindings.latest().allocation_version
    )


# ── the allocation only ever REDUCES ────────────────────────────────────────────────────


def test_allocation_never_overrides_the_arbiter(monkeypatch):
    """An allocated candidate the arbiter rejects is still deferred."""

    class _RejectAll:
        def decide(self, candidates, *, now, heat_budget):
            del now, heat_budget
            return ArbitrationDecision(
                ArbitrationAction.DEFER,
                (),
                tuple(item.scenario_id for item in candidates),
                "stub_reject",
            )

    gate = _gate(monkeypatch, arbiter=_RejectAll(), build=_builder(), view=_view())
    report = gate.admit([_pending("scn-eth", symbol="ETHUSDT")], now=NOW)
    assert report.admitted == frozenset()
    assert report.deferred == {("scn-eth", "leg-1"): DEFER_ARBITER}


# ── roster defence-in-depth: a demoted weapon\'s leftover scenario never enters ───────────


def test_a_scenario_from_a_weapon_that_lost_entering_rights_is_held_not_priced(monkeypatch):
    """The materializer guards NEW candidates only; a durable scenario written before a weapon was
    demoted to PASSIVE_OBSERVE would otherwise enter through its READY intents until its TTL
    (safety REFUTE S2-7). Held before assembly — it costs no live GET either.

    The rule is a DENY-list of demoted ids (fail-open for anything the arsenal never named): an
    id outside the runtime\'s arsenal — a harness\'s pinned fixture weapon — still enters."""
    assembled: list = []
    gate = _gate(
        monkeypatch,
        arbiter=_SelectAll(),
        build=_builder(assembled),
        view=None,
        demoted=frozenset({"L2_orderblock_retest_day", "C1_range_fade_swing"}),
    )
    report = gate.admit(
        [
            _pending("scn-b", strategy_id="B_breakout_day"),
            _pending("scn-l2", symbol="ETHUSDT", strategy_id="L2_orderblock_retest_day"),
            _pending("scn-fx", symbol="XRPUSDT", strategy_id="fixture_only_strat"),
        ],
        now=NOW,
    )
    assert report.admitted == {("scn-b", "leg-1"), ("scn-fx", "leg-1")}
    assert report.deferred == {("scn-l2", "leg-1"): DEFER_STRATEGY_NOT_ENTERING}
    assert sorted(item[0] for item in assembled) == ["scn-b", "scn-fx"]


def test_without_an_injected_roster_the_gate_applies_no_roster_rule(monkeypatch):
    gate = _gate(monkeypatch, arbiter=_SelectAll(), build=_builder(), view=None, demoted=None)
    report = gate.admit(
        [_pending("scn-l2", strategy_id="L2_orderblock_retest_day")], now=NOW
    )
    assert report.admitted == {("scn-l2", "leg-1")}


# ── allocation refusals leave a (latched) trace ─────────────────────────────────────────


def _allocation_lines(caplog):
    return [r.message for r in caplog.records if "deferred by joint allocation" in r.message]


def test_a_refused_only_batch_is_logged_once_per_state(monkeypatch, caplog):
    """2026-09-06 실사고, inherited: the book\'s ONLY armed leg was held on every 5s tick for 3.5h
    with ZERO log lines, because the retired rule\'s branch continued before assembly while the
    summary line sat behind ``if not candidates``. Same latch as E-5: one line per state change,
    silence while the same set stays held."""
    import logging

    gate = _gate(
        monkeypatch,
        arbiter=_SelectAll(),
        build=_builder(graduated=True, net_lcb=-0.4),
        view=None,
    )
    pending = [_pending("scn-xrp", symbol="XRPUSDT", strategy_id="A6_breakdown_short_swing")]
    with caplog.at_level(logging.INFO, logger="auto_trade.app.opportunity_gate"):
        first = gate.admit(pending, now=NOW)
        assert first.admitted == frozenset()
        lines = _allocation_lines(caplog)
        assert len(lines) == 1
        assert "XRPUSDT/long" in lines[0] and "A6_breakdown_short_swing" in lines[0]
        assert "scn-xrp" in lines[0]

        gate.admit(pending, now=NOW + timedelta(seconds=5))
        gate.admit(pending, now=NOW + timedelta(seconds=10))
        assert len(_allocation_lines(caplog)) == 1


def test_a_changed_refusal_set_logs_again(monkeypatch, caplog):
    import logging

    gate = _gate(
        monkeypatch,
        arbiter=_SelectAll(),
        build=_builder(graduated=True, net_lcb=-0.4),
        view=None,
    )
    with caplog.at_level(logging.INFO, logger="auto_trade.app.opportunity_gate"):
        gate.admit([_pending("scn-xrp", symbol="XRPUSDT")], now=NOW)
        gate.admit([_pending("scn-sol", symbol="SOLUSDT")], now=NOW + timedelta(seconds=5))
        assert len(_allocation_lines(caplog)) == 2
