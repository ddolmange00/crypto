"""V-3 / V-4: the cross-symbol universe rule and the directional R budget at 04 admission.

These lock the two things the 2026-09-04 book had no defence against — five simultaneous alt
LONGs that were one BTC long levered five times — plus the property that matters more than
either of them: NEITHER RULE MAY EVER TURN SUPPLY OFF WHEN IT CANNOT SEE. Both are narrowing
rules, so every degraded path (no view, stale view, inactive view, unreadable exposure) must
RELEASE them, never fail closed.

The candidate builder is stubbed, exactly as ``tests/auto_trade/app/test_opportunity_gate.py``
does: these are admission-policy contracts, and the real producer assembly is covered by the
shadow e2e smoke.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from auto_trade.app.opportunity_gate import (
    DEFER_ARBITER,
    DEFER_MARKET_VIEW_EXPOSURE,
    DEFER_MARKET_VIEW_NOT_SELECTED,
    DEFER_STRATEGY_NOT_ENTERING,
    ArbiterOpportunityGate,
    PendingEntryIntent,
)
from auto_trade.observe.market_view import (
    BIAS_NEUTRAL,
    BIAS_UP,
    MarketView,
    MarketViewHolder,
)
from auto_trade.risk.heat import HeatBudget
from auto_trade.risk.models import ReservationState
from auto_trade.scenario.arbiter import (
    ArbitrationAction,
    ArbitrationDecision,
    OpportunityCandidate,
)
from auto_trade.strategy.models import Side

from tests.auto_trade.scenario.test_edge_arbiter import _edge, _feasibility

NOW = datetime(2026, 9, 5, 12, 0, tzinfo=timezone.utc)
EQUITY = 10_000.0
#: One R = one unit trade's risk as a fraction of equity (the book's base day R). The budget
#: counts unit trades, not equity fractions — see ``observe/market_view.side_exposure``.
UNIT_R = 0.01


def _r(units: float) -> float:
    """Risk cash worth ``units`` R at this fixture's equity and unit (1R = 100 USDT)."""
    return units * EQUITY * UNIT_R


# ── fixtures ────────────────────────────────────────────────────────────────────────────


def _pending(
    scenario_id,
    *,
    symbol="BTCUSDT",
    side=Side.LONG,
    leg_id="leg-1",
    strategy_id="B_breakout_day",
):
    return PendingEntryIntent(
        scenario_id=scenario_id,
        leg_id=leg_id,
        intent=SimpleNamespace(
            scenario_id=scenario_id,
            symbol=symbol,
            side=side,
            allocation_frac=0.5,
            strategy_id=strategy_id,
        ),
    )


def _candidate(scenario_id, *, symbol="BTCUSDT", side=Side.LONG, risk_cash=100.0):
    """A candidate with an EXPLICIT provisional risk so the R arithmetic is readable."""
    return OpportunityCandidate(
        scenario_id=scenario_id,
        symbol=symbol,
        side=side,
        thesis_key=f"{symbol}:strategy:{side.value}",
        correlation_cluster="crypto-majors",
        liquidity_pool=symbol,
        provisional_risk_cash=risk_cash,
        capacity_claim_fraction=0.3,
        edge=_edge(scenario_id, side=side),
        feasibility=_feasibility(scenario_id),
    )


def _position(symbol, side, risk_cash):
    """Only the members ``_base_side_exposure`` reads (mark-based risk + side)."""
    return SimpleNamespace(symbol=symbol, side=side, risk_cash=risk_cash)


def _reservation(symbol, side, risk_cash, state=ReservationState.RESERVED):
    return SimpleNamespace(symbol=symbol, side=side, risk_cash=risk_cash, state=state)


class _SelectAll:
    def __init__(self):
        self.batches: list[tuple] = []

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


def _view(
    *,
    long_symbols=("BTCUSDT", "ETHUSDT"),
    short_symbols=(),
    bias=BIAS_UP,
    active=True,
    tick_as_of=NOW,
):
    return MarketView(
        tick_as_of=tick_as_of,
        anchor_symbol="BTCUSDT",
        btc_bias=bias,
        rs_rank={"ETHUSDT": 1, "XRPUSDT": 2},
        long_symbols=long_symbols,
        short_symbols=short_symbols,
        selection_active=active,
        reasons=("anchor_structure_up",) if active else ("selection_inactive",),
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
        # publish a universe another test then silently selects on.
        market_view_reader=holder.latest,
        exposure_unit_r_fraction=UNIT_R,
        demoted_strategy_ids=demoted,
        **(
            {}
            if market_view_max_age is None
            else {"market_view_max_age": market_view_max_age}
        ),
    )
    monkeypatch.setattr(
        "auto_trade.app.opportunity_gate.project_heat",
        lambda snapshot, limits: HeatBudget(
            portfolio_remaining_cash=1e9, cluster_remaining_cash={}, unknown_reason=None
        ),
    )
    monkeypatch.setattr(gate, "_build_candidate", build)
    return gate


def _builder(record=None):
    def build(intent, portfolio, now, **kwargs):
        if record is not None:
            record.append((intent.scenario_id, intent.symbol, intent.side))
        return (
            _candidate(intent.scenario_id, symbol=intent.symbol, side=intent.side),
            now,
        )

    return build


# ── V-3 universe membership ─────────────────────────────────────────────────────────────


def test_a_symbol_outside_the_universe_is_deferred_before_it_is_even_priced(monkeypatch):
    """The 09-04 failure in one assertion: the 4th correlated alt long never gets assembled."""
    assembled: list = []
    arbiter = _SelectAll()
    gate = _gate(
        monkeypatch,
        arbiter=arbiter,
        build=_builder(assembled),
        view=_view(long_symbols=("BTCUSDT", "ETHUSDT")),
    )
    report = gate.admit(
        [
            _pending("scn-eth", symbol="ETHUSDT"),
            _pending("scn-sol", symbol="SOLUSDT"),
            _pending("scn-xrp", symbol="XRPUSDT"),
        ],
        now=NOW,
    )
    assert report.admitted == {("scn-eth", "leg-1")}
    assert report.deferred == {
        ("scn-sol", "leg-1"): DEFER_MARKET_VIEW_NOT_SELECTED,
        ("scn-xrp", "leg-1"): DEFER_MARKET_VIEW_NOT_SELECTED,
    }
    # Not merely rejected — never assembled, so it costs no live public GET either.
    assert [entry[1] for entry in assembled] == ["ETHUSDT"]
    assert arbiter.batches == [("scn-eth",)]


def test_the_wrong_side_of_a_selected_symbol_is_also_outside_the_universe(monkeypatch):
    gate = _gate(
        monkeypatch,
        arbiter=_SelectAll(),
        build=_builder(),
        view=_view(long_symbols=("BTCUSDT", "ETHUSDT"), short_symbols=()),
    )
    report = gate.admit(
        [_pending("scn-eth-short", symbol="ETHUSDT", side=Side.SHORT)], now=NOW
    )
    assert report.deferred == {
        ("scn-eth-short", "leg-1"): DEFER_MARKET_VIEW_NOT_SELECTED
    }


def test_a_neutral_bias_admits_both_directions_of_the_selected_pair(monkeypatch):
    gate = _gate(
        monkeypatch,
        arbiter=_SelectAll(),
        build=_builder(),
        view=_view(
            bias=BIAS_NEUTRAL,
            long_symbols=("BTCUSDT", "ETHUSDT"),
            short_symbols=("BTCUSDT", "XRPUSDT"),
        ),
    )
    report = gate.admit(
        [
            _pending("scn-long", symbol="ETHUSDT", side=Side.LONG),
            _pending("scn-short", symbol="XRPUSDT", side=Side.SHORT),
        ],
        now=NOW,
    )
    assert report.admitted == {("scn-long", "leg-1"), ("scn-short", "leg-1")}
    assert report.deferred == {}


# ── V-3 fail-open: the rule releases whenever it cannot see ─────────────────────────────


def test_no_published_view_applies_no_selection(monkeypatch):
    gate = _gate(monkeypatch, arbiter=_SelectAll(), build=_builder(), view=None)
    report = gate.admit([_pending("scn-sol", symbol="SOLUSDT")], now=NOW)
    assert report.admitted == {("scn-sol", "leg-1")}
    assert DEFER_MARKET_VIEW_NOT_SELECTED not in set(report.deferred.values())


def test_a_view_two_cadences_old_is_still_applied_under_the_default_shelf_life(monkeypatch):
    """The view is stamped at tick START and published at tick END, so two missed publications
    are ~3 cadences from the stamp (safety REFUTE S2-3): a 100s-old view at the 45s default is
    still the live universe, not a stale one."""
    gate = _gate(
        monkeypatch,
        arbiter=_SelectAll(),
        build=_builder(),
        view=_view(long_symbols=("BTCUSDT",), tick_as_of=NOW - timedelta(seconds=100)),
    )
    report = gate.admit([_pending("scn-sol", symbol="SOLUSDT")], now=NOW)
    assert report.deferred == {("scn-sol", "leg-1"): DEFER_MARKET_VIEW_NOT_SELECTED}


def test_the_shelf_life_follows_the_injected_cadence(monkeypatch):
    """Bootstrap injects 3 x the CONFIGURED scan interval; a slower scan must not switch the rule
    off by making every view look stale."""
    gate = _gate(
        monkeypatch,
        arbiter=_SelectAll(),
        build=_builder(),
        view=_view(long_symbols=("BTCUSDT",), tick_as_of=NOW - timedelta(seconds=500)),
        market_view_max_age=timedelta(seconds=3 * 200),
    )
    report = gate.admit([_pending("scn-sol", symbol="SOLUSDT")], now=NOW)
    assert report.deferred == {("scn-sol", "leg-1"): DEFER_MARKET_VIEW_NOT_SELECTED}


def test_a_stale_view_applies_no_selection(monkeypatch):
    """A dead scan lane must not keep a frozen universe alive past its shelf life."""
    gate = _gate(
        monkeypatch,
        arbiter=_SelectAll(),
        build=_builder(),
        view=_view(long_symbols=("BTCUSDT",), tick_as_of=NOW - timedelta(hours=1)),
    )
    report = gate.admit([_pending("scn-sol", symbol="SOLUSDT")], now=NOW)
    assert report.admitted == {("scn-sol", "leg-1")}


def test_an_inactive_view_applies_no_selection(monkeypatch):
    gate = _gate(
        monkeypatch,
        arbiter=_SelectAll(),
        build=_builder(),
        view=_view(long_symbols=(), short_symbols=(), active=False),
    )
    report = gate.admit([_pending("scn-sol", symbol="SOLUSDT")], now=NOW)
    assert report.admitted == {("scn-sol", "leg-1")}


def test_a_reader_that_raises_applies_no_selection(monkeypatch):
    def _boom():
        raise RuntimeError("holder exploded")

    gate = _gate(monkeypatch, arbiter=_SelectAll(), build=_builder(), view=None)
    gate._market_view_reader = _boom
    report = gate.admit([_pending("scn-sol", symbol="SOLUSDT")], now=NOW)
    assert report.admitted == {("scn-sol", "leg-1")}


def test_selection_never_overrides_the_arbiter(monkeypatch):
    """Membership only REDUCES: a selected symbol the arbiter rejects is still deferred."""

    class _RejectAll:
        def decide(self, candidates, *, now, heat_budget):
            del now, heat_budget
            return ArbitrationDecision(
                ArbitrationAction.DEFER,
                (),
                tuple(item.scenario_id for item in candidates),
                "stub_reject",
            )

    gate = _gate(
        monkeypatch,
        arbiter=_RejectAll(),
        build=_builder(),
        view=_view(long_symbols=("BTCUSDT", "ETHUSDT")),
    )
    report = gate.admit([_pending("scn-eth", symbol="ETHUSDT")], now=NOW)
    assert report.admitted == frozenset()
    assert report.deferred == {("scn-eth", "leg-1"): DEFER_ARBITER}


# ── roster defence-in-depth: a demoted weapon's leftover scenario never enters ───────────


def test_a_scenario_from_a_weapon_that_lost_entering_rights_is_held_not_priced(monkeypatch):
    """The materializer guards NEW candidates only; a durable scenario written before a weapon was
    demoted to PASSIVE_OBSERVE would otherwise enter through its READY intents until its TTL
    (safety REFUTE S2-7). Held before assembly — it costs no live GET either.

    The rule is a DENY-list of demoted ids (fail-open for anything the arsenal never named): an
    id outside the runtime's arsenal — a harness's pinned fixture weapon — still enters."""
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


# ── V-4 directional exposure budget ─────────────────────────────────────────────────────


def test_a_candidate_that_fits_the_budget_is_admitted(monkeypatch):
    """Book at 0.9R long + a 1R candidate = 1.9R — inside both the side and gross ceilings."""
    gate = _gate(
        monkeypatch,
        arbiter=_SelectAll(),
        build=_builder(),  # risk_cash = 100.0 = exactly 1R at 10,000 equity x 1% unit
        view=None,
        positions=(_position("BTCUSDT", Side.LONG, _r(0.9)),),
    )
    report = gate.admit([_pending("scn-btc")], now=NOW)
    assert report.admitted == {("scn-btc", "leg-1")}
    assert report.deferred == {}


def test_the_side_ceiling_defers_the_candidate_that_would_cross_it(monkeypatch):
    """Long book at 1.9R + a 0.2R candidate = 2.1R > the 2R side ceiling."""
    gate = _gate(
        monkeypatch,
        arbiter=_SelectAll(),
        build=lambda intent, portfolio, now, **kw: (
            _candidate(intent.scenario_id, symbol=intent.symbol, side=intent.side,
                       risk_cash=_r(0.2)),
            now,
        ),
        view=None,
        positions=(_position("BTCUSDT", Side.LONG, _r(1.9)),),
    )
    report = gate.admit([_pending("scn-btc")], now=NOW)
    assert report.admitted == frozenset()
    assert report.deferred == {("scn-btc", "leg-1"): DEFER_MARKET_VIEW_EXPOSURE}


def test_the_opposite_side_is_admitted_against_the_same_lopsided_book(monkeypatch):
    """The budget bounds the IMBALANCE — it must not block the trade that reduces it."""
    gate = _gate(
        monkeypatch,
        arbiter=_SelectAll(),
        build=lambda intent, portfolio, now, **kw: (
            _candidate(intent.scenario_id, symbol=intent.symbol, side=intent.side,
                       risk_cash=_r(0.2)),
            now,
        ),
        view=None,
        positions=(_position("BTCUSDT", Side.LONG, _r(1.9)),),
    )
    report = gate.admit(
        [_pending("scn-eth", symbol="ETHUSDT", side=Side.SHORT)], now=NOW
    )
    assert report.admitted == {("scn-eth", "leg-1")}


def test_active_reservations_are_charged_and_released_ones_are_not(monkeypatch):
    """One definition of "a live claim" — the same population ``project_heat`` sums."""
    build = lambda intent, portfolio, now, **kw: (  # noqa: E731 — table-style stub
        _candidate(intent.scenario_id, symbol=intent.symbol, side=intent.side,
                   risk_cash=_r(0.2)),
        now,
    )
    charged = _gate(
        monkeypatch,
        arbiter=_SelectAll(),
        build=build,
        view=None,
        reservations=(_reservation("BTCUSDT", Side.LONG, _r(1.9)),),
    )
    assert charged.admit([_pending("scn-a")], now=NOW).deferred == {
        ("scn-a", "leg-1"): DEFER_MARKET_VIEW_EXPOSURE
    }

    released = _gate(
        monkeypatch,
        arbiter=_SelectAll(),
        build=build,
        view=None,
        reservations=(
            _reservation(
                "BTCUSDT", Side.LONG, _r(1.9), state=ReservationState.RELEASED
            ),
        ),
    )
    assert released.admit([_pending("scn-a")], now=NOW).admitted == {("scn-a", "leg-1")}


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


def test_an_unreadable_portfolio_shape_releases_the_budget_instead_of_deferring(monkeypatch):
    gate = _gate(monkeypatch, arbiter=_SelectAll(), build=_builder(), view=None)
    gate._portfolio_port = SimpleNamespace(
        current=lambda now: SimpleNamespace(equity=EQUITY, correlation_clusters={})
    )
    report = gate.admit([_pending("scn-btc")], now=NOW)
    assert report.admitted == {("scn-btc", "leg-1")}


def test_both_rules_compose_selection_first_then_budget(monkeypatch):
    gate = _gate(
        monkeypatch,
        arbiter=_SelectAll(),
        build=lambda intent, portfolio, now, **kw: (
            _candidate(intent.scenario_id, symbol=intent.symbol, side=intent.side,
                       risk_cash=_r(0.2)),
            now,
        ),
        view=_view(long_symbols=("BTCUSDT", "ETHUSDT")),
        positions=(_position("BTCUSDT", Side.LONG, _r(1.9)),),
    )
    report = gate.admit(
        [
            _pending("scn-eth", symbol="ETHUSDT"),  # selected, but over budget
            _pending("scn-sol", symbol="SOLUSDT"),  # not selected at all
        ],
        now=NOW,
    )
    assert report.admitted == frozenset()
    assert report.deferred == {
        ("scn-eth", "leg-1"): DEFER_MARKET_VIEW_EXPOSURE,
        ("scn-sol", "leg-1"): DEFER_MARKET_VIEW_NOT_SELECTED,
    }


# ── V-3 membership rejections leave a (latched) trace ─────────────────────────────────────


def _universe_lines(caplog):
    return [r.message for r in caplog.records if "outside market view" in r.message]


def test_a_not_selected_only_batch_is_logged_once_per_state(monkeypatch, caplog):
    """2026-09-06 실사고: the book's ONLY armed leg (A6 XRPUSDT long) was ``not_selected`` on every
    5s tick for 3.5h — the branch ``continue``s before assembly and the summary line sits behind
    ``if not candidates``, so the hold produced ZERO log lines. Same latch as E-5: one line per
    state change, silence while the same set stays held."""
    import logging

    arbiter = _SelectAll()
    gate = _gate(
        monkeypatch,
        arbiter=arbiter,
        build=_builder(),
        view=_view(long_symbols=("BTCUSDT", "BNBUSDT"), short_symbols=("BTCUSDT", "XRPUSDT")),
    )
    pending = [_pending("scn-xrp", symbol="XRPUSDT", strategy_id="A6_breakdown_short_swing")]
    with caplog.at_level(logging.INFO, logger="auto_trade.app.opportunity_gate"):
        first = gate.admit(pending, now=NOW)
        assert first.deferred == {("scn-xrp", "leg-1"): DEFER_MARKET_VIEW_NOT_SELECTED}
        assert arbiter.batches == []  # never assembled = the summary line could not have fired
        lines = _universe_lines(caplog)
        assert len(lines) == 1
        assert "XRPUSDT/long" in lines[0] and "A6_breakdown_short_swing" in lines[0]
        assert "scn-xrp" in lines[0] and "BNBUSDT" in lines[0]

        gate.admit(pending, now=NOW + timedelta(seconds=5))
        gate.admit(pending, now=NOW + timedelta(seconds=10))
        assert len(_universe_lines(caplog)) == 1


def test_a_changed_not_selected_set_logs_again_and_release_clears_the_latch(monkeypatch, caplog):
    import logging

    gate = _gate(
        monkeypatch,
        arbiter=_SelectAll(),
        build=_builder(),
        view=_view(long_symbols=("BTCUSDT", "BNBUSDT")),
    )
    with caplog.at_level(logging.INFO, logger="auto_trade.app.opportunity_gate"):
        gate.admit([_pending("scn-xrp", symbol="XRPUSDT")], now=NOW)
        gate.admit([_pending("scn-sol", symbol="SOLUSDT")], now=NOW + timedelta(seconds=5))
        assert len(_universe_lines(caplog)) == 2
        # An admitted-only tick is quiet and clears the latch; the next hold logs again.
        gate.admit([_pending("scn-bnb", symbol="BNBUSDT")], now=NOW + timedelta(seconds=10))
        assert len(_universe_lines(caplog)) == 2
        gate.admit([_pending("scn-xrp", symbol="XRPUSDT")], now=NOW + timedelta(seconds=15))
        assert len(_universe_lines(caplog)) == 3
