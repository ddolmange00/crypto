"""P2-M6 — one resolver for SAME / OPPOSITE / CORRELATED fresh-scenario relations.

Drives :mod:`auto_trade.manage.secondary`: the single classifier that relates the CURRENT open
position to a FRESH ``ScenarioCandidate`` projection, the SAME-only ``SECONDARY_SIGNAL_SUPPORTS``
producer (evidence digest / freshness / dedup preserved), and the secondary-OWN add geometry +
leg ownership. LONG/SHORT symmetric; every missing / unrelated / lookahead read abstains.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.manage.models import Situation
from auto_trade.manage.ports import ManageFrame, PositionSnapshot
from auto_trade.manage.secondary import (
    SECONDARY_LEG_PREFIX,
    FreshScenarioRead,
    SecondaryRelation,
    classify_secondary_relation,
    classify_secondary_situations,
    secondary_add_band,
    secondary_permission,
)
from auto_trade.strategy.models import Side

NOW = datetime(2026, 7, 26, 12, 0, tzinfo=timezone.utc)
CLUSTERS = {"BTCUSDT": "majors", "ETHUSDT": "majors", "XRPUSDT": "alts"}


def _position(*, side: Side = Side.LONG, entry_price: float = 100.0) -> PositionSnapshot:
    return PositionSnapshot(
        position_id="pos-1",
        position_version=3,
        symbol="BTCUSDT",
        side=side,
        entry_price=entry_price,
        open_quantity=1.0,
        scenario_id="scenario-birth",
        leg_id="leg-1",
        current_stop=96.0 if side is Side.LONG else 104.0,
    )


def _frame(
    *, side: Side = Side.LONG, mark_price: float = 101.0, observed_at: datetime = NOW
) -> ManageFrame:
    return ManageFrame(
        frame_id="frame-1",
        observed_at=observed_at,
        mark_price=mark_price,
        kill_exit_required=False,
        protected_quantity=1.0,
        position=_position(side=side),
    )


def _read(
    *,
    scenario_id: str = "scenario-fresh",
    symbol: str = "BTCUSDT",
    side: Side = Side.LONG,
    available_at: datetime = NOW - timedelta(seconds=30),
    entry_band: tuple[float, float] = (99.0, 100.5),
    invalidation_price: float = 96.5,
    evidence_digest: str = "digest-fresh",
    strategy_id: str = "A5_pullback_long_day",
) -> FreshScenarioRead:
    return FreshScenarioRead(
        scenario_id=scenario_id,
        strategy_id=strategy_id,
        symbol=symbol,
        side=side,
        available_at=available_at,
        entry_band=entry_band,
        invalidation_price=invalidation_price,
        evidence_digest=evidence_digest,
    )


# --------------------------------------------------------------------------- read validation


def test_read_rejects_naive_available_at() -> None:
    with pytest.raises(ValueError, match="available_at"):
        _read(available_at=datetime(2026, 7, 26, 12, 0))


def test_read_rejects_unordered_entry_band() -> None:
    with pytest.raises(ValueError, match="entry_band"):
        _read(entry_band=(101.0, 100.0))


def test_read_rejects_invalidation_on_the_profit_side() -> None:
    # A LONG scenario whose invalidation sits ABOVE its entry band is malformed geometry: it would
    # invert every side comparison downstream, so it is rejected at the boundary.
    with pytest.raises(ValueError, match="invalidation_price"):
        _read(entry_band=(99.0, 100.5), invalidation_price=101.0)


def test_read_rejects_blank_evidence_digest() -> None:
    with pytest.raises(ValueError, match="evidence_digest"):
        _read(evidence_digest="   ")


# --------------------------------------------------------------------------- relation resolver


def test_same_symbol_same_side_is_same() -> None:
    assert (
        classify_secondary_relation(
            _position(), _read(side=Side.LONG), correlation_clusters=CLUSTERS
        )
        is SecondaryRelation.SAME
    )


def test_same_symbol_opposite_side_is_opposite() -> None:
    assert (
        classify_secondary_relation(
            _position(), _read(side=Side.SHORT, entry_band=(99.0, 100.5), invalidation_price=103.0),
            correlation_clusters=CLUSTERS,
        )
        is SecondaryRelation.OPPOSITE
    )


def test_short_position_mirrors_the_relation_axis() -> None:
    position = _position(side=Side.SHORT)
    short_read = _read(side=Side.SHORT, invalidation_price=103.0)
    long_read = _read(side=Side.LONG)
    assert (
        classify_secondary_relation(position, short_read, correlation_clusters=CLUSTERS)
        is SecondaryRelation.SAME
    )
    assert (
        classify_secondary_relation(position, long_read, correlation_clusters=CLUSTERS)
        is SecondaryRelation.OPPOSITE
    )


def test_other_symbol_in_the_same_cluster_is_correlated() -> None:
    read = _read(symbol="ETHUSDT")
    assert (
        classify_secondary_relation(_position(), read, correlation_clusters=CLUSTERS)
        is SecondaryRelation.CORRELATED
    )


def test_other_symbol_in_another_cluster_is_unrelated() -> None:
    read = _read(symbol="XRPUSDT")
    assert (
        classify_secondary_relation(_position(), read, correlation_clusters=CLUSTERS)
        is None
    )


def test_unknown_cluster_abstains_instead_of_fabricating_correlation() -> None:
    # 결측 = 발화 없음: an unmapped symbol is NOT silently declared correlated (that would let an
    # unrelated symbol's signal support an add on this position).
    read = _read(symbol="DOGEUSDT")
    assert (
        classify_secondary_relation(_position(), read, correlation_clusters=CLUSTERS)
        is None
    )


def test_correlated_ignores_side_because_it_is_a_symbol_axis() -> None:
    for side in (Side.LONG, Side.SHORT):
        read = _read(
            symbol="ETHUSDT",
            side=side,
            invalidation_price=96.5 if side is Side.LONG else 103.0,
        )
        assert (
            classify_secondary_relation(_position(), read, correlation_clusters=CLUSTERS)
            is SecondaryRelation.CORRELATED
        )


# --------------------------------------------------------------------------- SAME-only producer


def test_same_relation_emits_secondary_signal_supports_with_provenance() -> None:
    read = _read()
    facts = classify_secondary_situations(
        _frame(), reads=(read,), correlation_clusters=CLUSTERS, consumed_secondary_ids=frozenset()
    )
    assert len(facts) == 1
    fact = facts[0]
    assert fact.situation is Situation.SECONDARY_SIGNAL_SUPPORTS
    assert fact.observed_at == NOW
    joined = " ".join(fact.evidence_refs)
    # evidence digest + freshness + the secondary scenario identity are all preserved (contract 1).
    assert "secondary_scenario:scenario-fresh" in joined
    assert "evidence_digest:digest-fresh" in joined
    assert "relation:same" in joined
    assert "age_seconds:30.0" in joined


def test_opposite_relation_never_emits_a_support_fact() -> None:
    read = _read(side=Side.SHORT, invalidation_price=103.0)
    assert (
        classify_secondary_situations(
            _frame(),
            reads=(read,),
            correlation_clusters=CLUSTERS,
            consumed_secondary_ids=frozenset(),
        )
        == ()
    )


def test_correlated_relation_never_emits_a_support_fact() -> None:
    read = _read(symbol="ETHUSDT")
    assert (
        classify_secondary_situations(
            _frame(),
            reads=(read,),
            correlation_clusters=CLUSTERS,
            consumed_secondary_ids=frozenset(),
        )
        == ()
    )


def test_the_positions_own_birth_scenario_is_not_a_secondary_signal() -> None:
    # A SECONDARY signal is by definition a DIFFERENT scenario than the one that opened the
    # position; re-reading the birth scenario is not fresh support.
    read = _read(scenario_id="scenario-birth")
    assert (
        classify_secondary_situations(
            _frame(),
            reads=(read,),
            correlation_clusters=CLUSTERS,
            consumed_secondary_ids=frozenset(),
        )
        == ()
    )


def test_a_future_dated_read_is_rejected_as_lookahead() -> None:
    read = _read(available_at=NOW + timedelta(seconds=1))
    assert (
        classify_secondary_situations(
            _frame(),
            reads=(read,),
            correlation_clusters=CLUSTERS,
            consumed_secondary_ids=frozenset(),
        )
        == ()
    )


def test_an_already_consumed_secondary_scenario_is_deduped() -> None:
    read = _read()
    consumed = frozenset({f"{SECONDARY_LEG_PREFIX}:scenario-fresh"})
    assert (
        classify_secondary_situations(
            _frame(),
            reads=(read,),
            correlation_clusters=CLUSTERS,
            consumed_secondary_ids=consumed,
        )
        == ()
    )


def test_duplicate_evidence_digests_collapse_to_one_fact() -> None:
    # Two scenario ids carrying the SAME evidence digest are ONE observation (the scan re-emitted
    # the same read); the resolver must not stack two supports on one piece of evidence.
    reads = (
        _read(scenario_id="scenario-a"),
        _read(scenario_id="scenario-b"),
    )
    facts = classify_secondary_situations(
        _frame(), reads=reads, correlation_clusters=CLUSTERS, consumed_secondary_ids=frozenset()
    )
    assert len(facts) == 1


def test_multiple_distinct_supports_collapse_to_the_freshest_single_fact() -> None:
    # The lattice takes ONE action per tick, so the producer emits at most ONE support fact — the
    # freshest (latest available_at) distinct read wins, deterministically.
    older = _read(
        scenario_id="scenario-old",
        evidence_digest="digest-old",
        available_at=NOW - timedelta(seconds=120),
    )
    newer = _read(
        scenario_id="scenario-new",
        evidence_digest="digest-new",
        available_at=NOW - timedelta(seconds=10),
    )
    for ordering in ((older, newer), (newer, older)):
        facts = classify_secondary_situations(
            _frame(),
            reads=ordering,
            correlation_clusters=CLUSTERS,
            consumed_secondary_ids=frozenset(),
        )
        assert len(facts) == 1
        assert "secondary_scenario:scenario-new" in " ".join(facts[0].evidence_refs)


def test_no_reads_abstains() -> None:
    assert (
        classify_secondary_situations(
            _frame(),
            reads=(),
            correlation_clusters=CLUSTERS,
            consumed_secondary_ids=frozenset(),
        )
        == ()
    )


# --------------------------------------------------------------------------- secondary geometry


def test_secondary_add_band_is_the_fresh_scenarios_own_declared_band() -> None:
    # Contract 2: the secondary add geometry comes from the SECONDARY signal's own declared entry
    # band — never the parent's ladder rung and never the pyramid swing band.
    frame = _frame(mark_price=101.0)
    band = secondary_add_band(frame, _read(entry_band=(99.0, 100.5)))
    assert band == (99.0, 100.5)


def test_secondary_add_band_is_clipped_at_the_protective_stop_for_a_long() -> None:
    # A band reaching THROUGH the parent's protective stop would place the rung already past the
    # stop (exactly the geometry 06 F3 ``add_band_crosses_stop`` denies), so it is clipped.
    frame = _frame(mark_price=101.0)
    band = secondary_add_band(frame, _read(entry_band=(94.0, 100.5), invalidation_price=92.0))
    assert band is not None
    assert band[0] > frame.position.current_stop
    assert band[1] == 100.5


def test_secondary_add_band_is_clipped_at_the_protective_stop_for_a_short() -> None:
    frame = _frame(side=Side.SHORT, mark_price=99.0)
    read = _read(side=Side.SHORT, entry_band=(99.5, 106.0), invalidation_price=107.0)
    band = secondary_add_band(frame, read)
    assert band is not None
    assert band[1] < frame.position.current_stop
    assert band[0] == 99.5


def test_secondary_add_band_abstains_when_the_whole_band_is_past_the_stop() -> None:
    frame = _frame(mark_price=101.0)
    read = _read(entry_band=(90.0, 95.0), invalidation_price=88.0)
    assert secondary_add_band(frame, read) is None


def test_secondary_add_band_abstains_without_a_protective_stop() -> None:
    # 결측 = 발화 없음: with no known stop the clip cannot be proven, so no risk-increasing band
    # is fabricated.
    position = PositionSnapshot(
        position_id="pos-1",
        position_version=3,
        symbol="BTCUSDT",
        side=Side.LONG,
        entry_price=100.0,
        open_quantity=1.0,
        scenario_id="scenario-birth",
        leg_id="leg-1",
        current_stop=None,
    )
    frame = ManageFrame(
        frame_id="frame-1",
        observed_at=NOW,
        mark_price=101.0,
        kill_exit_required=False,
        protected_quantity=1.0,
        position=position,
    )
    assert secondary_add_band(frame, _read()) is None


def test_secondary_add_band_rejects_a_cross_symbol_read() -> None:
    with pytest.raises(ValueError, match="symbol"):
        secondary_add_band(_frame(), _read(symbol="ETHUSDT"))


def test_secondary_add_band_rejects_an_opposite_side_read() -> None:
    with pytest.raises(ValueError, match="side"):
        secondary_add_band(_frame(), _read(side=Side.SHORT, invalidation_price=103.0))


# --------------------------------------------------------------------------- leg ownership


def test_secondary_permission_owns_its_own_leg_namespace() -> None:
    permission = secondary_permission(
        _frame(), _read(), consumed_rung_ids=frozenset()
    )
    assert permission is not None
    assert permission.leg_id == f"{SECONDARY_LEG_PREFIX}:scenario-fresh"
    # The band travels with the permission so 06 re-approves the SECONDARY geometry, not a ladder.
    assert permission.band == (99.0, 100.5)


def test_secondary_permission_is_refused_once_its_rung_is_consumed() -> None:
    consumed = frozenset({f"{SECONDARY_LEG_PREFIX}:scenario-fresh"})
    assert (
        secondary_permission(_frame(), _read(), consumed_rung_ids=consumed) is None
    )


def test_secondary_permission_is_refused_without_a_usable_band() -> None:
    read = _read(entry_band=(90.0, 95.0), invalidation_price=88.0)
    assert secondary_permission(_frame(), read, consumed_rung_ids=frozenset()) is None


def test_secondary_leg_namespace_is_disjoint_from_ladder_and_pyramid() -> None:
    from auto_trade.manage.adds import PYRAMID_LEG_PREFIX

    assert SECONDARY_LEG_PREFIX != PYRAMID_LEG_PREFIX
    permission = secondary_permission(_frame(), _read(), consumed_rung_ids=frozenset())
    assert permission is not None
    assert not permission.leg_id.startswith(f"{PYRAMID_LEG_PREFIX}:")


# --------------------------------------------------------------------------- service wiring (①②)


def test_the_service_emits_the_support_fact_and_owns_its_geometry() -> None:
    """P2-M6 ①②: run_manage_tick must (a) surface the fact and (b) use the SECONDARY band.

    Locks the two things a reviewer would most want proven about the wiring: the elected read reaches
    the lattice, and the geometry/leg the add lane would use is the SECONDARY one — never the
    parent's ladder rung.
    """
    from auto_trade.manage.service import _add_band_candidate, _elected_add_permission
    from auto_trade.manage.adds import AddConfig, PlannedAddLeg

    frame = _frame()
    read = _read(entry_band=(99.0, 100.5))
    ladder = PlannedAddLeg(leg_id="ladder-rung-1", band=(90.0, 95.0))

    band = _add_band_candidate(
        Situation.SECONDARY_SIGNAL_SUPPORTS,
        frame,
        ladder,
        (),
        AddConfig(),
        secondary_read=read,
    )
    assert band == (99.0, 100.5)  # the fresh scenario's own zone, NOT the ladder's (90, 95)

    secondary_leg = secondary_permission(frame, read, consumed_rung_ids=frozenset())
    elected = _elected_add_permission(
        Situation.SECONDARY_SIGNAL_SUPPORTS, ladder, secondary_leg
    )
    assert elected is secondary_leg
    assert elected.leg_id.startswith(f"{SECONDARY_LEG_PREFIX}:")
    # and the ladder/pyramid modes still own theirs
    assert (
        _elected_add_permission(Situation.PLANNED_LADDER_READY, ladder, secondary_leg)
        is ladder
    )


def test_the_secondary_band_is_none_for_a_non_secondary_situation() -> None:
    from auto_trade.manage.service import _add_band_candidate
    from auto_trade.manage.adds import AddConfig

    # A LADDER election with no planned leg must not borrow the secondary read's band.
    assert (
        _add_band_candidate(
            Situation.PLANNED_LADDER_READY,
            _frame(),
            None,
            (),
            AddConfig(),
            secondary_read=_read(),
        )
        is None
    )


# --------------------------------------------------------------------------- #4 augmentation lane


def test_the_augmentation_lane_can_assemble_a_secondary_add() -> None:
    """#4: SECONDARY rides the SAME augmentation lane, but only under LIVE conviction.

    Its base action is HOLD, so ``conviction_permits_alternate=False`` (the pre-#4 default every other
    caller uses) must yield nothing, and ``True`` must yield the ADD — proving the lane requires the
    conviction alternate rather than firing a support add unconditionally.
    """
    from datetime import datetime as _dt

    from auto_trade.manage.adds import AddConfig
    from auto_trade.manage.lifecycle import LifecycleState, LifecycleTransition
    from auto_trade.manage.service import _assemble_augmentation_add_intent
    from auto_trade.scenario.edge import CellKey

    frame = _frame()
    read = _read()
    facts = classify_secondary_situations(
        frame,
        reads=(read,),
        correlation_clusters=CLUSTERS,
        consumed_secondary_ids=frozenset(),
    )
    assert facts
    leg = secondary_permission(frame, read, consumed_rung_ids=frozenset())
    lifecycle = LifecycleTransition(
        before=None, after=LifecycleState.PROOF, transition_reason="no_prior"
    )
    cell_key = CellKey(
        strategy_id="A5_pullback_long_day",
        regime="trend",
        side=Side.LONG,
        style="day",
    )
    kwargs = dict(
        cell_key=cell_key,
        planned_add_leg=leg,
        candles=(),
        config=AddConfig(),
        pyramid_target_near_edge=None,
        now=NOW,
        directive_ttl_sec=300.0,
        secondary_read=read,
    )

    without = _assemble_augmentation_add_intent(
        facts, frame, frame.position, lifecycle, conviction_permits_alternate=False, **kwargs
    )
    assert without is None  # HOLD base -> no add without conviction

    with_conviction = _assemble_augmentation_add_intent(
        facts, frame, frame.position, lifecycle, conviction_permits_alternate=True, **kwargs
    )
    assert with_conviction is not None
    # the SECONDARY band and the SECONDARY rung, never the ladder's
    assert with_conviction.add_band == (99.0, 100.5)
    assert isinstance(with_conviction.created_at, _dt)


def test_the_support_lane_reasons_exist_for_measurement() -> None:
    # §3-N①: the non-firing outcomes are named constants so the journal can be grouped on them and
    # the lane's firing RATE is measurable after the fact.
    from auto_trade.manage.service import (
        REASON_SECONDARY_ADD_BLOCKED_BY_CONTEXT,
        REASON_SECONDARY_ADD_NO_PERMISSION,
        REASON_SECONDARY_ADD_NOT_ASSEMBLED,
    )

    reasons = {
        REASON_SECONDARY_ADD_NOT_ASSEMBLED,
        REASON_SECONDARY_ADD_NO_PERMISSION,
        REASON_SECONDARY_ADD_BLOCKED_BY_CONTEXT,
    }
    assert len(reasons) == 3
    assert all(r.startswith("secondary_add_") for r in reasons)
