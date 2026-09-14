"""ADD-1 S1/S2/S3 end-to-end at the pure tick: what a SECONDARY add must now reference.

The 15-add DOGE / 10-add ETH chains happened because this family referenced NO plan — its trigger was
"a fresh same-side scenario exists" and its permission identity was that scenario's id, which the
scanner re-mints every scan. This file drives the WHOLE pure tick (``run_manage_tick``) and pins both
directions, because a gate that silently kills the lane is as wrong as no gate at all:

* ONE allow case — every plan element present -> the add intent is assembled, carrying the fresh
  scenario's OWN band and objective;
* the block cases, one element removed at a time — no 확인봉 / a chase zone / no objective / the frame
  already spent / the position's unit budget spent.

Shaped after ``test_ladder_fires_end_to_end`` (the same compact whole-tick harness) so the two add
families are proven the same way.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from auto_trade.structure.models import (
    Level,
    LevelBook,
    LevelBookQuality,
    LevelEvidence,
    LevelKind,
    LevelProvenance,
    LevelRole,
)
from auto_trade.position.conviction import Conviction
from auto_trade.position.models import ManageAction, Situation
from auto_trade.position.payoff import PayoffConfig
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.position.secondary import SECONDARY_LEG_PREFIX, FreshScenarioRead
from auto_trade.position.service import run_manage_tick
from auto_trade.market_data.models import CandleBar, MarketRegime
from auto_trade.setup.edge import CellKey
from auto_trade.strategies.models import Side

NOW = datetime(2026, 7, 27, 12, 0, tzinfo=timezone.utc)
_CONFIG = PayoffConfig()
_TTL = 300.0
# A LIVE conviction (n_groups > 0, alive) — the SECONDARY fact's base action is HOLD and the ADD is
# only its conviction ALTERNATE, so without this the lane must produce nothing (asserted below).
_LIVE_CONVICTION = Conviction(delta=0.4, n_groups=3)
_DEAD_CONVICTION = Conviction(delta=0.0, n_groups=0)

ENTRY = 100.0
INVALIDATION = 96.0
# The FRESH scenario's own entry zone + its own objective (beyond the zone in the gain direction).
FRESH_ZONE = (98.0, 98.6)
FRESH_TARGET = 103.0
CLUSTERS = {"BTCUSDT": "majors"}


def _structural_support(lo: float, mid: float, hi: float) -> Level:
    """An H1 VPVR HVN support — a MAJOR structural level at the structure horizon (H1 floor)."""
    return Level(
        id=f"lvl-support-{lo}",
        symbol="BTCUSDT",
        role=LevelRole.SUPPORT,
        kind=LevelKind.VPVR_HVN,
        lo=lo,
        mid=mid,
        hi=hi,
        base_strength=0.8,
        uncertainty=0.1,
        evidence=LevelEvidence(),
        provenance=(
            LevelProvenance(
                source="vpvr",
                timeframe="1h",
                observed_at=NOW,
                confirmed_at=NOW,
                input_frame_id="lb-1",
            ),
        ),
    )


def _book(*, supports=None) -> LevelBook:
    return LevelBook(
        symbol="BTCUSDT",
        frame_id="lb-1",
        as_of=NOW,
        watermark=NOW,
        config_fingerprint="fp-1",
        # M2-2: SECONDARY's structure precondition is the PULLBACK room — a structural level BEHIND
        # the position for the scale-in to land on — NOT the continuation lane's forward runway
        # (``barrier_room_ok``), which is what it used to be gated on and which this fixture used to
        # satisfy with an EMPTY book (no barrier ahead = clear runway). "Every plan element present"
        # therefore now includes a real support under the mark (97.2/97.5/97.8, below the 98.4 mark
        # and the 98.0-98.6 rung).
        supports=(_structural_support(97.2, 97.5, 97.8),) if supports is None else supports,
        resistances=(),
        nodes=(),
        # Fail-closed on an UNUSABLE/unjudged structure, so the allow case needs a READABLE book.
        quality=LevelBookQuality.VALID,
    )


def _confirm_bar() -> CandleBar:
    """Dipped into the fresh zone, CLOSED inside it, closed green — the 확인봉 (터치≠확정)."""
    return CandleBar(
        open_time=NOW - timedelta(minutes=15),
        close_time=NOW,
        open=98.2,
        high=98.7,
        low=97.9,
        close=98.5,
        volume=10.0,
    )


def _no_resume_bar() -> CandleBar:
    """Same dip, but a RED close — no resume, so no add (a falling knife, not a pullback)."""
    return CandleBar(
        open_time=NOW - timedelta(minutes=15),
        close_time=NOW,
        open=98.5,
        high=98.7,
        low=97.9,
        close=98.1,
        volume=10.0,
    )


def _position(*, invalidation_judgment_price: float | None = None) -> PositionSnapshot:
    return PositionSnapshot(
        position_id="pos-1",
        position_version=3,
        symbol="BTCUSDT",
        side=Side.LONG,
        entry_price=ENTRY,
        open_quantity=1.0,
        scenario_id="scenario-birth",
        leg_id="leg-1",
        current_stop=94.0,
        liquidation_guard_price=90.0,
        invalidation_price=INVALIDATION,
        initial_quantity=1.0,
        invalidation_judgment_price=invalidation_judgment_price,
    )


def _fresh_read(
    *,
    scenario_id: str = "scenario-fresh-1",
    entry_band: tuple[float, float] = FRESH_ZONE,
    target_near_edge: float | None = FRESH_TARGET,
) -> FreshScenarioRead:
    return FreshScenarioRead(
        scenario_id=scenario_id,
        strategy_id="A5_pullback_long_day",
        symbol="BTCUSDT",
        side=Side.LONG,
        available_at=NOW - timedelta(seconds=30),
        entry_band=entry_band,
        invalidation_price=95.0,
        evidence_digest=f"digest-{scenario_id}",
        target_near_edge=target_near_edge,
    )


def _tick(
    *,
    mark_price: float = 98.4,
    reads=None,
    candles=None,
    consumed=frozenset(),
    latched: bool = False,
    conviction: Conviction = _LIVE_CONVICTION,
    frame_id: str = "frame-1",
    book=None,
    invalidation_judgment_price: float | None = None,
):
    position = _position(invalidation_judgment_price=invalidation_judgment_price)
    return run_manage_tick(
        ManageFrame(
            frame_id=frame_id,
            observed_at=NOW,
            mark_price=mark_price,
            kill_exit_required=False,
            protected_quantity=position.open_quantity,
            position=position,
        ),
        candles=(_confirm_bar(),) if candles is None else candles,
        level_book=_book() if book is None else book,
        conviction=conviction,
        config=_CONFIG,
        now=NOW,
        directive_ttl_sec=_TTL,
        has_unknown_orders=False,
        favorable_r=0.1,
        max_favorable_r=0.1,
        bars_held=5,
        # NO ladder/pyramid plan: the primary add lane produces nothing, so anything assembled here is
        # the SECONDARY family and nothing else.
        planned_add_leg=None,
        cell_key=CellKey(
            strategy_id="A5_pullback_long_day", regime="trend", side=Side.LONG, style="day"
        ),
        current_regime=MarketRegime.RANGE,
        momentum_value=0.2,
        secondary_reads=(_fresh_read(),) if reads is None else reads,
        correlation_clusters=CLUSTERS,
        consumed_secondary_ids=consumed,
        secondary_add_latched=latched,
    )


# ───────────────────────────────── the ALLOW case ─────────────────────────────


def test_a_fully_planned_secondary_signal_still_produces_an_add() -> None:
    """The gates must not kill the lane: with every plan element present the add IS assembled.

    Plan elements referenced here: the fresh scenario's own ZONE (its declared entry band), the
    CONFIRMATION (a dip-hold-resume closed bar inside that zone), its own OBJECTIVE (target), a live
    conviction, an unspent unit budget and an unspent observation window.
    """
    plan = _tick()
    assert plan.add_intent is not None
    intent = plan.add_intent
    assert intent.planned_add_leg_id == f"{SECONDARY_LEG_PREFIX}:scenario-fresh-1"
    assert intent.add_band[1] == FRESH_ZONE[1]  # the FRESH scenario's zone, not the parent's plan
    assert intent.target_near_edge == FRESH_TARGET  # 06's fee floor now has something to price
    assert intent.ladder_entry_near_edge is None   # not a ladder rung: claims no ladder proof
    # The support fact is what upgraded to an ADD (its base action is HOLD).
    assert any(
        entry.situation == Situation.SECONDARY_SIGNAL_SUPPORTS.value
        and entry.action == ManageAction.ADD_PARTIAL.value
        for entry in plan.journal_entries
    )


def test_the_add_still_requires_a_live_conviction() -> None:
    # Unchanged pre-ADD-1 contract (the ADD is the fact's conviction ALTERNATE, never its base).
    assert _tick(conviction=_DEAD_CONVICTION).add_intent is None


def test_s1x_secondary_none_declaration_blocks_the_whole_tick() -> None:
    from dataclasses import replace
    from auto_trade.position.adds import AddConfig
    from auto_trade.position.charter import CharterBook, resolve_management_charter
    from auto_trade.position.secondary import secondary_permission
    from auto_trade.setup.models import ManagementCharterSpec, ThesisKind, ExitStyle

    charter = resolve_management_charter(
        ManagementCharterSpec(
            ThesisKind.CONTINUATION, ExitStyle.SWING, 1.0, 1, (1.0,),
            "3m", 3.0, 14, "trend", 3600, second_entry="NONE",
        ),
        CharterBook(0.5, 0.5, 1.0, 3, 0.5, 1.0 / 0.33, 0.001, 180),
        entry_price=97.0, stop_distance=3.0, invalidation_boundary=94.0,
    )
    position = replace(_position(), entry_price=97.0, invalidation_price=94.0, charter=charter)
    frame = ManageFrame(
        frame_id="frame-1", observed_at=NOW, mark_price=98.4,
        kill_exit_required=False, protected_quantity=1.0, position=position,
    )
    favorable_r = (frame.mark_price - position.entry_price) / charter.stop_distance
    kwargs = dict(
        candles=(_confirm_bar(),), level_book=_book(), conviction=_LIVE_CONVICTION,
        config=_CONFIG, now=NOW, directive_ttl_sec=_TTL, has_unknown_orders=False,
        favorable_r=favorable_r, max_favorable_r=favorable_r, bars_held=5,
        planned_add_leg=None,
        cell_key=CellKey(strategy_id="A5_pullback_long_day", regime="trend", side=Side.LONG, style="day"),
        current_regime=MarketRegime.RANGE, momentum_value=0.2,
        secondary_reads=(_fresh_read(),), correlation_clusters=CLUSTERS,
    )
    plan = run_manage_tick(frame, **kwargs)
    assert plan.add_intent is None
    assert any(
        entry.situation == Situation.SECONDARY_SIGNAL_SUPPORTS.value
        and entry.reason == "second_entry_not_permitted"
        for entry in plan.journal_entries
    )
    assert secondary_permission(
        frame, _fresh_read(), consumed_rung_ids=frozenset(), config=AddConfig(),
        candles=(_confirm_bar(),),
    ) is None
    permitted = replace(frame, position=replace(position, charter=replace(charter, second_entry="PULLBACK_ADD")))
    assert run_manage_tick(permitted, **kwargs).add_intent is not None


# ───────────────────────────── the BLOCK cases, one at a time ─────────────────


def test_a_touch_without_a_resume_bar_produces_no_add() -> None:
    """S2: 터치≠확정 — the discipline ``adds`` documents, now applied to this family."""
    assert _tick(candles=(_no_resume_bar(),)).add_intent is None
    # ... and with no closed bar at all there is nothing to confirm.
    assert _tick(candles=()).add_intent is None


def test_a_zone_beyond_the_mark_is_a_chase_and_produces_no_add() -> None:
    """S2: a LONG rung entirely above the mark is chasing, not scaling in."""
    assert _tick(mark_price=97.0).add_intent is None


def test_a_fresh_scenario_without_its_own_objective_produces_no_add() -> None:
    """S3: no declared target = 06's fee floor cannot price it = no add.

    This is the gate that was structurally dead before ADD-1: the permission hard-coded a ``None``
    target, so ``target_reward_under_fee_floor`` skipped every secondary add.
    """
    assert _tick(reads=(_fresh_read(target_near_edge=None),)).add_intent is None


def test_no_structure_behind_the_position_refuses_the_scale_in() -> None:
    """M2-2: the SECONDARY structure gate is the PULLBACK room, and it fails closed.

    The book is otherwise identical to the allow case (VALID, no abstained window, no barrier ahead
    — i.e. the CONTINUATION lane's ``barrier_room_ok`` still reads True on it) but carries no
    structural support under the mark, so the scale-in would land in air. It is refused, and the
    journal names the structure gate rather than folding into the generic "no permission" bucket.
    """
    airless = _tick(book=_book(supports=()))
    assert airless.add_intent is None
    assert "secondary_add_no_barrier_room" in {
        entry.reason for entry in airless.journal_entries
    }


def test_the_invalidation_judgment_zone_blocks_the_discretionary_scale_in() -> None:
    """M2-3: price sitting inside the thesis's own invalidation judgment zone forbids ENLARGING.

    INVALIDATION_ZONE_APPROACHED is P4/HOLD, so neither the <=P2 production gate nor the
    benign-elect gate can catch it — a P4 HOLD *is* the benign elect the augmentation lane rides.
    Joining ``_PYRAMID_BLOCK_SITUATIONS`` is what closes that hole for the two DISCRETIONARY
    families. (The PLANNED LADDER rung is deliberately untouched — see
    ``test_ladder_fires_end_to_end.py::test_invalidation_judgment_zone_can_hold_and_still_assemble_
    confirmed_second_entry``.)
    """
    in_zone = _tick(invalidation_judgment_price=98.5)  # mark 98.4 <= 98.5 -> the fact fires
    # The fact FIRED even though another P4 won the election — which is exactly the shape that made
    # this gap invisible: an elected-situation check would never have seen it.
    assert Situation.INVALIDATION_ZONE_APPROACHED in (
        *in_zone.decision.suppressed_situations,
        in_zone.decision.situation,
    )
    assert in_zone.add_intent is None
    assert "secondary_add_blocked_by_adverse_context" in {
        entry.reason for entry in in_zone.journal_entries
    }
    # Control: the SAME tick one tick away from the zone still adds (the block is the zone, not the
    # fixture).
    assert _tick(invalidation_judgment_price=97.0).add_intent is not None


def test_a_latched_observation_window_produces_no_add_but_keeps_the_fact() -> None:
    """S1: one unit per (position, frame) — and the SUPPORT FACT still fires.

    Keeping the fact is deliberate: the journal's denominator for this lane must stay honest (the
    signal DID fire; what was refused is the add), which is how the refusal rate stays measurable.
    """
    latched = _tick(latched=True)
    assert latched.add_intent is None
    reasons = {entry.reason for entry in latched.journal_entries}
    assert "secondary_add_frame_latched" in reasons
    assert any(
        entry.situation == Situation.SECONDARY_SIGNAL_SUPPORTS.value
        for entry in latched.journal_entries
    )


def test_a_spent_unit_budget_produces_no_add_and_names_the_cap() -> None:
    """ADD-1 cap: three filled secondary rungs close the position, whatever new id arrives.

    The ids differ from the incoming one — exactly the live shape (a new scenario id per scan), which
    the pre-ADD-1 per-signal identity could not bound.
    """
    spent = frozenset(
        {
            f"{SECONDARY_LEG_PREFIX}:scenario-a",
            f"{SECONDARY_LEG_PREFIX}:scenario-b",
            f"{SECONDARY_LEG_PREFIX}:scenario-c",
        }
    )
    capped = _tick(consumed=spent)
    assert capped.add_intent is None
    assert "secondary_add_cap_reached" in {
        entry.reason for entry in capped.journal_entries
    }


def test_the_next_observation_window_re_opens_the_lane() -> None:
    # The latch is a per-WINDOW bound, not a permanent one: a genuinely new frame adds again (subject
    # to the unit cap), which is what keeps a legitimate multi-unit scale-in possible.
    assert _tick(frame_id="frame-2", latched=False).add_intent is not None
