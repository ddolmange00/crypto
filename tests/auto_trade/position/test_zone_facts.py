from __future__ import annotations

from datetime import datetime, timezone

import pytest

from auto_trade.position.models import Situation
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.position.zone_facts import classify_judgment_zone_situations
from auto_trade.setup.models import ExitPolicy, ExitStyle, PriceBand, ThesisKind
from auto_trade.strategies.models import Side


NOW = datetime(2026, 7, 26, 12, 0, tzinfo=timezone.utc)


def _frame(
    side: Side,
    mark: float,
    *,
    policy: ExitPolicy | None = None,
    invalidation_judgment_price: float | None = None,
) -> ManageFrame:
    entry = 100.0
    position = PositionSnapshot(
        position_id=f"pos-{side.value}",
        position_version=1,
        symbol="BTCUSDT",
        side=side,
        entry_price=entry,
        open_quantity=1.0,
        scenario_id="scn-1",
        leg_id="leg-1",
        current_stop=95.0 if side is Side.LONG else 105.0,
        liquidation_guard_price=90.0 if side is Side.LONG else 110.0,
        invalidation_price=94.0 if side is Side.LONG else 106.0,
        invalidation_judgment_price=invalidation_judgment_price,
        exit_policy=policy,
    )
    return ManageFrame(
        frame_id="frame-1",
        observed_at=NOW,
        mark_price=mark,
        kill_exit_required=False,
        protected_quantity=1.0,
        position=position,
    )


def _policy(side: Side) -> ExitPolicy:
    band = (
        PriceBand(low=110.0, high=112.0, reference=111.0)
        if side is Side.LONG
        else PriceBand(low=88.0, high=90.0, reference=89.0)
    )
    return ExitPolicy(
        thesis_kind=ThesisKind.CONTINUATION,
        style=ExitStyle.SWING,
        runner_fraction=0.3,
        structural_ceiling=band,
    )


@pytest.mark.parametrize(
    ("side", "mark", "expected"),
    (
        (Side.LONG, 110.0, True),
        (Side.LONG, 109.99, False),
        (Side.SHORT, 90.0, True),
        (Side.SHORT, 90.01, False),
    ),
)
def test_target_zone_uses_the_conservative_near_edge(side, mark, expected) -> None:
    situations = {
        fact.situation
        for fact in classify_judgment_zone_situations(
            _frame(side, mark, policy=_policy(side))
        )
    }
    assert (Situation.TARGET_ZONE_REACHED in situations) is expected


@pytest.mark.parametrize(
    ("side", "mark", "judgment", "expected"),
    (
        (Side.LONG, 96.0, 96.0, True),
        (Side.LONG, 96.01, 96.0, False),
        (Side.SHORT, 104.0, 104.0, True),
        (Side.SHORT, 103.99, 104.0, False),
    ),
)
def test_invalidation_zone_is_an_approach_fact_not_the_hard_boundary(
    side, mark, judgment, expected
) -> None:
    situations = {
        fact.situation
        for fact in classify_judgment_zone_situations(
            _frame(side, mark, invalidation_judgment_price=judgment)
        )
    }
    assert (Situation.INVALIDATION_ZONE_APPROACHED in situations) is expected


def test_missing_judgment_coordinates_abstain() -> None:
    assert classify_judgment_zone_situations(_frame(Side.LONG, 100.0)) == ()
