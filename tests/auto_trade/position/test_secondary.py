"""P2-M6 — one resolver for SAME / OPPOSITE / CORRELATED fresh-scenario relations.

Drives :mod:`auto_trade.position.secondary`: the single classifier that relates the CURRENT open
position to a FRESH ``ScenarioCandidate`` projection, the SAME-only ``SECONDARY_SIGNAL_SUPPORTS``
producer (evidence digest / freshness / dedup preserved), and the secondary-OWN add geometry +
leg ownership. LONG/SHORT symmetric; every missing / unrelated / lookahead read abstains.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.position.charter import MANAGE_TIMEFRAME
from auto_trade.market_data.models import timeframe_seconds

from auto_trade.position.adds import AddConfig
from auto_trade.position.models import Situation
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.market_data.models import CandleBar
from auto_trade.position.secondary import (
    SECONDARY_LEG_PREFIX,
    FreshScenarioRead,
    SecondaryRelation,
    classify_secondary_relation,
    classify_secondary_situations,
    secondary_add_band,
    secondary_add_cap_reached,
    secondary_chase_beyond_band,
    secondary_permission,
    secondary_units_on,
)
from auto_trade.strategies.models import Side

NOW = datetime(2026, 7, 26, 12, 0, tzinfo=timezone.utc)
#: U9-c: 확인 창 다이얼은 **초**이고 봉 수는 관리 cadence 로 파생한다 — 구 테스트의
#: "1봉 창"은 이제 그 cadence 의 1봉치 초다(값 동일).
_ONE_MANAGE_BAR_SECONDS = timeframe_seconds(MANAGE_TIMEFRAME)
CLUSTERS = {"BTCUSDT": "majors", "ETHUSDT": "majors", "XRPUSDT": "alts"}
#: Sentinel so ``_read(target_near_edge=None)`` (an explicit "no objective") stays distinguishable
#: from "use the side-aware default".
_DEFAULT_TARGET = object()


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
    # ADD-1 S3: the fresh scenario's own reward objective, on the GAIN side of its band (LONG above
    # the high / SHORT below the low). Defaulted (side-aware) so the fixture exercises the ALLOW path;
    # the refusal on a missing objective is its own test. Pass ``None`` explicitly to drop it.
    target_near_edge: float | None = _DEFAULT_TARGET,
) -> FreshScenarioRead:
    if target_near_edge is _DEFAULT_TARGET:
        target_near_edge = (
            entry_band[1] + 3.5 if side is Side.LONG else entry_band[0] - 3.5
        )
    return FreshScenarioRead(
        scenario_id=scenario_id,
        strategy_id=strategy_id,
        symbol=symbol,
        side=side,
        available_at=available_at,
        entry_band=entry_band,
        invalidation_price=invalidation_price,
        evidence_digest=evidence_digest,
        target_near_edge=target_near_edge,
    )


def _confirm_bar(
    *, side: Side = Side.LONG, band: tuple[float, float] = (99.0, 100.5)
) -> CandleBar:
    """A dip-hold-resume 확인봉 inside ``band`` (ADD-1 S2 — the LADDER discipline, now on SECONDARY).

    LONG: wicks below the band floor, closes INSIDE the band, closes green. SHORT mirrors.
    """
    low, high = band
    if side is Side.LONG:
        return CandleBar(
            open_time=NOW - timedelta(minutes=15),
            close_time=NOW,
            open=low + 0.1,
            high=high,
            low=low - 0.2,
            close=high - 0.2,
            volume=10.0,
        )
    return CandleBar(
        open_time=NOW - timedelta(minutes=15),
        close_time=NOW,
        open=high - 0.1,
        high=high + 0.2,
        low=low,
        close=low + 0.2,
        volume=10.0,
    )


def _permission(read=None, *, frame=None, consumed=frozenset(), candles=None, config=None):
    """``secondary_permission`` with the ADD-1 inputs defaulted to the ALLOW path."""
    resolved_read = _read() if read is None else read
    return secondary_permission(
        _frame() if frame is None else frame,
        resolved_read,
        consumed_rung_ids=consumed,
        config=config or AddConfig(),
        candles=(_confirm_bar(band=resolved_read.entry_band),) if candles is None else candles,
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
    permission = _permission()
    assert permission is not None
    assert permission.leg_id == f"{SECONDARY_LEG_PREFIX}:scenario-fresh"
    # The band travels with the permission so 06 re-approves the SECONDARY geometry, not a ladder.
    assert permission.band == (99.0, 100.5)
    # ADD-1 S3: and so does the fresh scenario's OWN objective, which is what turns on 06's
    # ``target_reward_under_fee_floor`` for this family. ``ladder_entry_near_edge`` stays None (this
    # rung has no LEG1 of its own to prove a marginal-fee benefit against).
    assert permission.target_near_edge == 104.0
    assert permission.ladder_entry_near_edge is None


def test_secondary_permission_is_refused_once_its_rung_is_consumed() -> None:
    consumed = frozenset({f"{SECONDARY_LEG_PREFIX}:scenario-fresh"})
    assert _permission(consumed=consumed) is None


def test_secondary_permission_is_refused_without_a_usable_band() -> None:
    read = _read(entry_band=(90.0, 95.0), invalidation_price=88.0, target_near_edge=99.0)
    assert _permission(read) is None


# ------------------------------------------------------- B6 F-2 근접 핀 (체결 좌표 = 시장가 mark)


def test_secondary_permission_refuses_a_mark_that_ran_past_the_rung() -> None:
    """눌림 확인 후 가격이 밴드에서 2폭 밖으로 달아났다 — 이 계열은 **시장가 @ mark** 로 체결되므로
    그건 스케일인이 아니라 추격이다(구 코드의 유일한 상한은 체결시 risk-drift 1.8배뿐)."""
    read = _read(entry_band=(99.0, 100.5))  # 폭 1.5 -> 허용 상한 = 100.5 + 1.0x1.5 = 102.0
    assert _permission(read, frame=_frame(mark_price=103.6)) is None
    assert (
        secondary_chase_beyond_band(
            _frame(mark_price=103.6), read, config=AddConfig()
        )
        is True
    )


def test_secondary_permission_allows_a_mark_within_one_band_width() -> None:
    """핀 안(1폭 이내)이면 종전대로 허용 — 눌림 스케일인을 굶기지 않는다."""
    read = _read(entry_band=(99.0, 100.5))
    permission = _permission(read, frame=_frame(mark_price=101.9))
    assert permission is not None and permission.band == (99.0, 100.5)
    assert (
        secondary_chase_beyond_band(
            _frame(mark_price=101.9), read, config=AddConfig()
        )
        is False
    )


def test_secondary_chase_pin_is_short_symmetric() -> None:
    read = _read(
        side=Side.SHORT, entry_band=(99.5, 101.0), invalidation_price=103.0
    )  # 폭 1.5 -> 허용 하한 = 99.5 − 1.5 = 98.0
    near = _frame(side=Side.SHORT, mark_price=98.6)
    far = _frame(side=Side.SHORT, mark_price=97.4)
    candles = (_confirm_bar(side=Side.SHORT, band=(99.5, 101.0)),)
    assert _permission(read, frame=near, candles=candles) is not None
    assert _permission(read, frame=far, candles=candles) is None
    assert secondary_chase_beyond_band(far, read, config=AddConfig()) is True


def test_secondary_chase_pin_widens_with_its_dial() -> None:
    """다이얼이 실제 판정을 움직인다(뮤테이션) — 기본 1.0 이 거부한 mark 를 2.0 은 허용한다."""
    read = _read(entry_band=(99.0, 100.5))
    frame = _frame(mark_price=102.9)
    assert _permission(read, frame=frame) is None
    widened = AddConfig(secondary_max_chase_band_widths=2.0)
    assert _permission(read, frame=frame, config=widened) is not None


def test_secondary_chase_predicate_does_not_claim_an_unprovable_band() -> None:
    """밴드 자체가 증명 불가(부모 스톱 너머)면 그건 '추격'이 아니라 다른 거부다 — 센서스 오염 방지."""
    read = _read(entry_band=(90.0, 95.0), invalidation_price=88.0, target_near_edge=99.0)
    assert secondary_add_band(_frame(), read) is None
    assert secondary_chase_beyond_band(_frame(), read, config=AddConfig()) is False


def test_secondary_leg_namespace_is_disjoint_from_ladder_and_pyramid() -> None:
    from auto_trade.position.adds import PYRAMID_LEG_PREFIX

    assert SECONDARY_LEG_PREFIX != PYRAMID_LEG_PREFIX
    permission = _permission()
    assert permission is not None
    assert not permission.leg_id.startswith(f"{PYRAMID_LEG_PREFIX}:")


# --------------------------------------------------------------------------- service wiring (①②)


def test_the_service_emits_the_support_fact_and_owns_its_geometry() -> None:
    """P2-M6 ①②: run_manage_tick must (a) surface the fact and (b) use the SECONDARY band.

    Locks the two things a reviewer would most want proven about the wiring: the elected read reaches
    the lattice, and the geometry/leg the add lane would use is the SECONDARY one — never the
    parent's ladder rung.
    """
    from auto_trade.position.service import _add_band_candidate, _elected_add_permission
    from auto_trade.position.adds import AddConfig, PlannedAddLeg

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

    secondary_leg = _permission(read, frame=frame)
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
    from auto_trade.position.service import _add_band_candidate
    from auto_trade.position.adds import AddConfig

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

    Its base action is HOLD, so ``degree_permits_alternate=False`` (the pre-#4 default every other
    caller uses) must yield nothing, and ``True`` must yield the ADD — proving the lane requires the
    conviction alternate rather than firing a support add unconditionally.
    """
    from datetime import datetime as _dt

    from auto_trade.position.adds import AddConfig
    from auto_trade.position.lifecycle import LifecycleState, LifecycleTransition
    from auto_trade.position.service import _assemble_augmentation_add_intent
    from auto_trade.setup.edge import CellKey

    frame = _frame()
    read = _read()
    facts = classify_secondary_situations(
        frame,
        reads=(read,),
        correlation_clusters=CLUSTERS,
        consumed_secondary_ids=frozenset(),
    )
    assert facts
    leg = _permission(read, frame=frame)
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
        facts, frame, frame.position, lifecycle, degree_permits_alternate=False, **kwargs
    )
    assert without is None  # HOLD base -> no add without conviction

    picture_only = _assemble_augmentation_add_intent(
        facts, frame, frame.position, lifecycle, degree_permits_alternate=True, **kwargs
    )
    # S10 lock (3채널 REFUTE): a risk-INCREASING alternate needs live conviction AS WELL as the
    # picture — the degree alone must not put new risk on.
    assert picture_only is None

    with_conviction = _assemble_augmentation_add_intent(
        facts, frame, frame.position, lifecycle,
        degree_permits_alternate=True, risk_increase_conviction_permits=True, **kwargs
    )
    assert with_conviction is not None
    # the SECONDARY band and the SECONDARY rung, never the ladder's
    assert with_conviction.add_band == (99.0, 100.5)
    assert isinstance(with_conviction.created_at, _dt)


def test_the_support_lane_reasons_exist_for_measurement() -> None:
    # §3-N①: the non-firing outcomes are named constants so the journal can be grouped on them and
    # the lane's firing RATE is measurable after the fact.
    from auto_trade.position.service import (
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


# ═══════════════ ADD-1 (2026-07-27) — the discipline profile this lane lacked ═══════════════
#
# Live defect (durable ledger, ``execution_order_facts`` action='add' joined to filled projections):
# ONE DOGEUSDT position absorbed 15 secondary adds and two ETHUSDT positions 10 each, notionals down
# to $0.003, while the pyramid family sat at its cap of 3. Root cause was NOT sizing: this lane
# referenced no plan at all — its permission identity was the fresh SCENARIO id, and the scanner
# mints a new one every scan. Four bounds, one test group each.


def test_the_position_unit_cap_refuses_the_fourth_secondary_add() -> None:
    """THE 15-ADD REPRODUCTION: three filled secondary rungs exhaust the position's unit budget.

    Each add carries a DIFFERENT scenario id (that is exactly how the chain happened — a new id per
    scan), so the pre-ADD-1 per-signal dedup let every one of them through. The count is read off the
    durable consumed-rung set, so the 4th is refused no matter which new id arrives.
    """
    consumed = frozenset(
        {
            f"{SECONDARY_LEG_PREFIX}:scenario-a",
            f"{SECONDARY_LEG_PREFIX}:scenario-b",
            f"{SECONDARY_LEG_PREFIX}:scenario-c",
        }
    )
    assert secondary_units_on(consumed) == 3
    assert secondary_add_cap_reached(consumed, AddConfig()) is True
    # A brand-new scenario id (never consumed) is still refused — the bound is the POSITION's.
    assert _permission(_read(scenario_id="scenario-d"), consumed=consumed) is None
    # ... and the third one was still allowed (the cap binds AT 3, not before).
    two_spent = frozenset(list(consumed)[:2])
    assert secondary_add_cap_reached(two_spent, AddConfig()) is False
    assert _permission(_read(scenario_id="scenario-d"), consumed=two_spent) is not None


def test_the_unit_cap_counts_only_its_own_namespace() -> None:
    # Ladder rungs and pyramid units are bounded by their OWN rules; they must not spend the
    # secondary budget (nor be spent by it).
    from auto_trade.position.adds import PYRAMID_LEG_PREFIX

    foreign = frozenset(
        {
            f"{PYRAMID_LEG_PREFIX}:scenario-birth:0",
            f"{PYRAMID_LEG_PREFIX}:scenario-birth:1",
            f"{PYRAMID_LEG_PREFIX}:scenario-birth:2",
            "add-leg-2",
        }
    )
    assert secondary_units_on(foreign) == 0
    assert secondary_add_cap_reached(foreign, AddConfig()) is False
    assert _permission(consumed=foreign) is not None


def test_the_unit_cap_is_durable_across_a_restart() -> None:
    """The cap survives a restart because it reads the DURABLE consumed-rung set, not a counter.

    Simulated the only honest way at this layer: a fresh process has no in-memory state at all, so
    handing the SAME durably-read set to a brand-new evaluation must reproduce the same refusal. (The
    set's producer is ``EffectStore.filled_add_rung_ids``, whose own durability is covered in the
    effect-store tests.)
    """
    durable = frozenset(
        {
            f"{SECONDARY_LEG_PREFIX}:scenario-a",
            f"{SECONDARY_LEG_PREFIX}:scenario-b",
            f"{SECONDARY_LEG_PREFIX}:scenario-c",
        }
    )
    before_restart = _permission(_read(scenario_id="scenario-x"), consumed=durable)
    after_restart = _permission(_read(scenario_id="scenario-y"), consumed=durable)
    assert before_restart is None and after_restart is None


def test_the_unit_cap_is_an_operator_dial() -> None:
    consumed = frozenset({f"{SECONDARY_LEG_PREFIX}:scenario-a"})
    tight = AddConfig(secondary_max_adds_per_position=1)
    assert secondary_add_cap_reached(consumed, tight) is True
    assert _permission(_read(scenario_id="scenario-b"), consumed=consumed, config=tight) is None
    assert _permission(_read(scenario_id="scenario-b"), consumed=consumed) is not None


# ── S2 trigger quality: 확인봉 + pullback zone (the LADDER discipline, now here) ──


def test_a_bare_fresh_signal_without_a_confirmed_bar_grants_no_permission() -> None:
    """터치≠확정. The pre-ADD-1 lane fired on "a fresh same-side scenario exists" alone.

    No closed bar at all (the empty-candles default of the pure API) must refuse: with nothing
    confirmed there is nothing to add into.
    """
    assert _permission(candles=()) is None


def test_a_bar_that_dipped_then_reclaimed_above_the_band_now_grants_permission() -> None:
    # M2-1: closing ABOVE the (99.0, 100.5) band after dipping into it used to be refused as "a
    # breakout, not a rung resume". On a band this narrow that clause was the needle that made this
    # lane fire once in 4,352 support signals. It is a HOLD, and it confirms — the rung is still the
    # resting fill coordinate, so a runaway cannot fill at a chase price.
    reclaim = CandleBar(
        open_time=NOW - timedelta(minutes=15),
        close_time=NOW,
        open=100.0,
        high=102.0,
        low=99.2,
        close=101.8,  # above the (99.0, 100.5) band
        volume=10.0,
    )
    assert _permission(candles=(reclaim,)) is not None


def test_a_close_below_the_band_voids_the_secondary_confirmation_window() -> None:
    # The discipline that replaced the in-band-close clause: an ADVERSE close past the rung is the
    # structure being LOST, and it voids the window even though the last bar resumes (이탈 ≠ 눌림).
    lost = CandleBar(
        open_time=NOW - timedelta(minutes=18),
        close_time=NOW - timedelta(minutes=15),
        open=99.5, high=99.8, low=97.5, close=98.0,  # close 98.0 < band low 99.0
        volume=10.0,
    )
    resumed = CandleBar(
        open_time=NOW - timedelta(minutes=15),
        close_time=NOW,
        open=99.1, high=100.2, low=99.0, close=100.0,
        volume=10.0,
    )
    assert _permission(candles=(lost, resumed)) is None
    # Same last bar, window shortened past the breakdown -> the confirmation stands again.
    assert (
        _permission(
            candles=(lost, resumed),
            config=AddConfig(add_confirm_window_seconds=_ONE_MANAGE_BAR_SECONDS),
        )
        is not None
    )


def test_a_red_bar_inside_the_band_grants_no_permission() -> None:
    # Dipped in and closed inside, but closed DOWN — no resume, so no add (a falling knife).
    no_resume = CandleBar(
        open_time=NOW - timedelta(minutes=15),
        close_time=NOW,
        open=100.4,
        high=100.5,
        low=98.8,
        close=99.2,  # inside the band but bearish
        volume=10.0,
    )
    assert _permission(candles=(no_resume,)) is None


def test_a_band_beyond_the_mark_is_a_chase_and_grants_no_permission() -> None:
    """A LONG rung entirely ABOVE the mark is chasing, not scaling in.

    This is the boundary the module's docstring used to declare out of scope ("06 will price it") —
    which was measurably wrong, because 06's two add fee-floor gates were both inert for this family.
    """
    frame = _frame(mark_price=98.0)  # mark BELOW the whole (99.0, 100.5) rung
    assert _permission(frame=frame) is None
    # The same read IS a pullback once the mark is above the rung floor (the allow control).
    assert _permission(frame=_frame(mark_price=101.0)) is not None


def test_the_short_mirror_of_the_trigger_gates() -> None:
    # LONG/SHORT symmetry: a SHORT position, a SHORT fresh scenario, a bearish 확인봉 inside the rung.
    frame = _frame(side=Side.SHORT, mark_price=99.0)
    read = _read(side=Side.SHORT, entry_band=(99.5, 101.0), invalidation_price=103.0)
    allowed = _permission(read, frame=frame, candles=(_confirm_bar(side=Side.SHORT, band=(99.5, 101.0)),))
    assert allowed is not None
    assert allowed.band[0] >= 99.5  # the fresh scenario's own zone (clipped at the parent stop)
    # A bullish bar in the same zone is no resume for a SHORT.
    bullish = CandleBar(
        open_time=NOW - timedelta(minutes=15),
        close_time=NOW,
        open=99.6,
        high=101.2,
        low=99.5,
        close=100.9,
        volume=10.0,
    )
    assert _permission(read, frame=frame, candles=(bullish,)) is None


# ── S3 fee-provable objective ──


def test_a_fresh_scenario_with_no_objective_grants_no_permission() -> None:
    """No declared target = nothing for 06's fee floor to price = no add.

    Before ADD-1 the permission hard-coded ``target_near_edge=None``, so BOTH of 06's add fee-floor
    gates (``target_reward_under_fee_floor`` / ``add_rung_reward_under_fee_floor``) were skipped for
    every secondary add: LADDER cleared two, PYRAMID one, SECONDARY zero.
    """
    assert _permission(_read(target_near_edge=None)) is None


def test_the_objective_reaches_the_intent_so_06_can_price_it() -> None:
    """End of the wire: the objective travels permission -> geometry -> ManageIntent.

    ``ManageIntent.target_near_edge`` is exactly the field 06 reads to run
    ``target_reward_under_fee_floor``, so a non-None value here IS the gate being live.
    """
    from auto_trade.position.adds import AddConfig as _AddConfig
    from auto_trade.position.lifecycle import LifecycleState, LifecycleTransition
    from auto_trade.position.service import _assemble_augmentation_add_intent
    from auto_trade.setup.edge import CellKey

    frame = _frame()
    read = _read()
    facts = classify_secondary_situations(
        frame,
        reads=(read,),
        correlation_clusters=CLUSTERS,
        consumed_secondary_ids=frozenset(),
    )
    intent = _assemble_augmentation_add_intent(
        facts,
        frame,
        frame.position,
        LifecycleTransition(
            before=None, after=LifecycleState.PROOF, transition_reason="no_prior"
        ),
        cell_key=CellKey(
            strategy_id="A5_pullback_long_day", regime="trend", side=Side.LONG, style="day"
        ),
        planned_add_leg=_permission(read, frame=frame),
        candles=(),
        config=_AddConfig(),
        pyramid_target_near_edge=None,
        now=NOW,
        directive_ttl_sec=30.0,
        degree_permits_alternate=True,
        risk_increase_conviction_permits=True,
        secondary_read=read,
    )
    assert intent is not None
    assert intent.target_near_edge == read.target_near_edge
    # The LADDER-only economics reference stays absent (this rung has no LEG1 of its own).
    assert intent.ladder_entry_near_edge is None


def test_every_add_1_refusal_reason_is_a_named_constant() -> None:
    # §3-N①: the new refusal causes must be groupable in the journal, not folded into a generic one.
    from auto_trade.position.service import (
        REASON_SECONDARY_ADD_BLOCKED_BY_CONTEXT,
        REASON_SECONDARY_ADD_CAP_REACHED,
        REASON_SECONDARY_ADD_CHASE_BEYOND_BAND,
        REASON_SECONDARY_ADD_FRAME_LATCHED,
        REASON_SECONDARY_ADD_NO_PERMISSION,
        REASON_SECONDARY_ADD_NOT_ASSEMBLED,
        _secondary_no_attempt_reason,
    )

    reasons = {
        REASON_SECONDARY_ADD_NOT_ASSEMBLED,
        REASON_SECONDARY_ADD_NO_PERMISSION,
        REASON_SECONDARY_ADD_BLOCKED_BY_CONTEXT,
        REASON_SECONDARY_ADD_CAP_REACHED,
        REASON_SECONDARY_ADD_FRAME_LATCHED,
        REASON_SECONDARY_ADD_CHASE_BEYOND_BAND,
    }
    assert len(reasons) == 6  # all distinct
    spent = frozenset(
        {
            f"{SECONDARY_LEG_PREFIX}:scenario-a",
            f"{SECONDARY_LEG_PREFIX}:scenario-b",
            f"{SECONDARY_LEG_PREFIX}:scenario-c",
        }
    )
    # Precedence: adverse context -> frame latch -> unit cap -> generic.
    assert (
        _secondary_no_attempt_reason(True, True, spent, AddConfig())
        == REASON_SECONDARY_ADD_BLOCKED_BY_CONTEXT
    )
    assert (
        _secondary_no_attempt_reason(False, True, spent, AddConfig())
        == REASON_SECONDARY_ADD_FRAME_LATCHED
    )
    assert (
        _secondary_no_attempt_reason(False, False, spent, AddConfig())
        == REASON_SECONDARY_ADD_CAP_REACHED
    )
    assert (
        _secondary_no_attempt_reason(False, False, frozenset(), AddConfig())
        == REASON_SECONDARY_ADD_NO_PERMISSION
    )
    # B6 F-2: the chase pin is its own bucket, ranked below the cap and above the generic.
    assert (
        _secondary_no_attempt_reason(
            False, False, frozenset(), AddConfig(), chase_beyond_band=True
        )
        == REASON_SECONDARY_ADD_CHASE_BEYOND_BAND
    )
    assert (
        _secondary_no_attempt_reason(
            False, False, spent, AddConfig(), chase_beyond_band=True
        )
        == REASON_SECONDARY_ADD_CAP_REACHED
    )


def test_the_support_fact_is_independent_of_every_add_1_gate() -> None:
    """The FACT is an observation; only the PERMISSION is gated (ADD-1).

    A fresh same-side scenario really did appear, so the support fact fires even when the add is
    refused — that is what keeps the lane's refusal RATE measurable instead of looking like an absent
    signal. The whole-tick behaviour of each gate (allow + block) lives in
    ``test_secondary_fires_end_to_end.py``; the frame latch's state machine lives in the app tests.
    """
    frame = _frame(mark_price=98.0)  # a CHASE zone: the permission below refuses
    read = _read(target_near_edge=None)  # ... and no objective either
    facts = classify_secondary_situations(
        frame,
        reads=(read,),
        correlation_clusters=CLUSTERS,
        consumed_secondary_ids=frozenset(),
    )
    assert len(facts) == 1
    assert facts[0].situation is Situation.SECONDARY_SIGNAL_SUPPORTS
    assert _permission(read, frame=frame) is None


# ==================== S5 — MR 금지 승격 · 통합 예산 ====================


def _with_policy(frame, kind):
    from dataclasses import replace as dc_replace

    from auto_trade.setup.models import ExitPolicy, ExitStyle

    policy = ExitPolicy(
        thesis_kind=kind, style=ExitStyle.SWING, runner_fraction=0.5, structural_ceiling=None
    )
    return dc_replace(frame, position=dc_replace(frame.position, exit_policy=policy))


def test_s5_secondary_refuses_a_mean_reversion_position():
    # F5 판정 3 (선언 승격): the pyramid family already refuses MR; the secondary family now shares
    # the discipline — a fade banks on the trip TO the mean, so enlarging it mid-trip is the
    # adverse late-chase. CONTINUATION keeps the permission; exit_policy=None (legacy) is unchanged.
    from auto_trade.setup.models import ThesisKind

    assert _permission(frame=_with_policy(_frame(), ThesisKind.MEAN_REVERSION)) is None
    assert _permission(frame=_with_policy(_frame(), ThesisKind.CONTINUATION)) is not None
    assert _permission(frame=_frame()) is not None  # legacy: no policy -> pre-S5 behavior


def test_s5_unified_budget_counts_both_families_for_secondary():
    from auto_trade.position.secondary import secondary_add_cap_reached

    cfg = AddConfig()
    mixed = frozenset({"pyramid:scn-1:0", "pyramid:scn-1:1", "secondary:a"})
    # Legacy per-family cap: only 1 secondary unit on -> not reached (3 allowed).
    assert secondary_add_cap_reached(mixed, cfg) is False
    # Chartered unified budget 3: the pool (2 pyramid + 1 secondary) is spent.
    assert secondary_add_cap_reached(mixed, cfg, unit_budget=3) is True
    assert secondary_add_cap_reached(mixed, cfg, unit_budget=4) is False


def test_s5_mr_refusal_survives_a_reaped_scenario_row():
    # safety REFUTE F3: the MR rule keys on the DURABLE charter's thesis_kind, so a reaped/absent
    # scenario row (exit_policy=None on the snapshot) cannot fail the gate open.
    from dataclasses import replace as dc_replace

    from tests.auto_trade.position.test_charter_thresholds import _charter
    from auto_trade.setup.models import ThesisKind

    mr_charter = _charter(kind=ThesisKind.MEAN_REVERSION)
    frame = _frame()
    frame = dc_replace(
        frame,
        position=dc_replace(frame.position, exit_policy=None, charter=mr_charter),
    )
    assert _permission(frame=frame) is None
