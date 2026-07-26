"""2차 진입이 실제로 발화하는지 end-to-end 증명 (대표님 2026-07-22, "해결 전까지 안 잔다").

라이브 상태: ``add1`` leg 이 499건 계획돼 ``waiting`` 인데 ``PLANNED_LADDER_READY`` 는 0건이었다.
실측으로 원인은 "가격이 아직 rung 에 안 왔음"이었지만(BTC 0.075% / ETH 0.521% 남음), 그것만으로는
**닿으면 정말 발화하는가**를 증명하지 못한다. 라이브에서 가격을 기다릴 수 없으므로 여기서 잠근다.

특히 라이브에서 매 tick 관측된 조합을 그대로 재현한다:
    situation=healthy_pullback action=tighten_stop
HEALTHY_PULLBACK 은 P4, PLANNED_LADDER_READY 는 P5 라 격자상 P4 가 이긴다. 그래서 "되돌림이 rung 에
닿아도 P4 가 2차를 눌러버리는 것 아닌가"가 실제 우려였다 — 이 파일이 그 우려를 반증한다:
augmentation lane(42i-g)이 elect 가 HOLD/TIGHTEN_STOP 일 때 ADD 를 **함께** 조립하기 때문에,
보호 스톱 인상과 2차 진입이 같은 tick 에 공존한다(Turtle 계보).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.levels.models import LevelBook, LevelBookQuality
from auto_trade.manage.adds import PlannedAddLeg
from auto_trade.manage.conviction import Conviction
from auto_trade.manage.models import ManageAction, Situation
from auto_trade.manage.payoff import PayoffConfig
from auto_trade.manage.ports import ManageFrame, PositionSnapshot
from auto_trade.manage.service import run_manage_tick
from auto_trade.observe.models import CandleBar, MarketRegime
from auto_trade.scenario.edge import CellKey
from auto_trade.strategy.models import Side

NOW = datetime(2026, 7, 22, 12, 0, tzinfo=timezone.utc)
_CONFIG = PayoffConfig()
_TTL = 300.0
_NEUTRAL = Conviction(delta=0.0, n_groups=0)

# LONG 셋업: 진입 100, 무효화 96, rung [98.0, 98.6] (진입~무효화 갭 안).
ENTRY = 100.0
INVALIDATION = 96.0
RUNG = (98.0, 98.6)


def _book() -> LevelBook:
    return LevelBook(
        symbol="BTCUSDT", frame_id="lb-1", as_of=NOW, watermark=NOW,
        config_fingerprint="fp-1", supports=(), resistances=(), nodes=(),
        quality=LevelBookQuality.UNUSABLE,
    )


def _dip_hold_resume_bar() -> CandleBar:
    """rung 에 딥 → 밴드 안에서 종가 → 상승 마감. adds.py 의 확정 조건 그대로."""
    return CandleBar(
        open_time=NOW - timedelta(minutes=15),
        close_time=NOW,
        open=98.2,
        high=98.7,
        low=97.9,    # rung 바닥(98.0)을 살짝 뚫는 wick — 실제 확정봉의 모습
        close=98.5,  # 밴드 안 + 상승 마감(resume)
        volume=10.0,
    )


def _position(
    *,
    current_stop=94.0,
    open_quantity=1.0,
    initial_quantity=1.0,
    invalidation_judgment_price=None,
):
    return PositionSnapshot(
        position_id="pos-1",
        position_version=3,
        symbol="BTCUSDT",
        side=Side.LONG,
        entry_price=ENTRY,
        open_quantity=open_quantity,
        scenario_id="scenario-1",
        leg_id="leg-1",
        current_stop=current_stop,
        liquidation_guard_price=90.0,
        invalidation_price=INVALIDATION,
        invalidation_judgment_price=invalidation_judgment_price,
        initial_quantity=initial_quantity,
    )


def _tick(position, *, mark_price, favorable_r, max_favorable_r, momentum_value=None):
    return run_manage_tick(
        ManageFrame(
            frame_id="frame-1",
            observed_at=NOW,
            mark_price=mark_price,
            kill_exit_required=False,
            protected_quantity=position.open_quantity,
            position=position,
        ),
        candles=(_dip_hold_resume_bar(),),
        level_book=_book(),
        conviction=_NEUTRAL,
        config=_CONFIG,
        now=NOW,
        directive_ttl_sec=_TTL,
        has_unknown_orders=False,
        favorable_r=favorable_r,
        max_favorable_r=max_favorable_r,
        bars_held=5,
        planned_add_leg=PlannedAddLeg(leg_id="add1", band=RUNG),
        cell_key=CellKey(strategy_id="C1", regime="trend", side=Side.LONG, style="swing"),
        current_regime=MarketRegime.RANGE,
        momentum_value=momentum_value,
    )


def test_a_dip_into_the_rung_actually_produces_a_2nd_entry() -> None:
    """THE PROOF: 되돌림이 rung 에 닿고 확정되면 ADD 인텐트가 실제로 조립된다.

    라이브에서 ``PLANNED_LADDER_READY`` 가 0건인 이유가 "발화 경로가 죽어서"가 아니라
    "가격이 아직 안 와서"임을 증명하는 잠금.
    """
    plan = _tick(_position(), mark_price=98.4, favorable_r=0.1, max_favorable_r=0.8)

    assert plan.add_intent is not None, "rung 도달·확정인데 2차가 조립되지 않았다"
    assert plan.add_intent.add_band == RUNG


def test_the_cushion_bound_never_touches_an_underwater_ladder_rung() -> None:
    """PYR-1 (quant S1) 회귀: 쿠션 바운드는 *증명된* 포지션의 유닛 크기만 묶는다.

    LADDER 는 본질적으로 수중(favorable_r <= proof)에서 발화하므로 바운드가 적용되면 2차 진입이
    통째로 죽는다. 미증명 포지션은 애초에 잃을 proof 가 없으므로 바운드 = None 이어야 한다.
    """
    plan = _tick(_position(), mark_price=98.4, favorable_r=0.1, max_favorable_r=0.8)

    assert plan.add_intent is not None
    assert plan.add_intent.max_add_quantity is None, "수중 rung 에 쿠션 바운드가 잘못 걸렸다"


def test_a_proven_position_carries_the_cushion_bound_on_the_add_intent() -> None:
    """증명된 포지션(fav 0.8R, Q=1.0)의 ADD 인텐트는 q_max = Q·(0.8/0.5−1) = 0.6 을 싣는다."""
    plan = _tick(_position(), mark_price=98.4, favorable_r=0.8, max_favorable_r=0.8)

    assert plan.add_intent is not None
    assert plan.add_intent.max_add_quantity == pytest.approx(0.6, rel=1e-6)


def test_at_exactly_the_proof_gate_the_cushion_affords_no_unit_so_no_add_is_assembled() -> None:
    """fav = 0.5R 이면 q_max = 0 — 06 이 거부할 수밖에 없는 인텐트를 만들지 않고 조립 자체를 보류한다."""
    plan = _tick(_position(), mark_price=98.4, favorable_r=0.5, max_favorable_r=0.8)

    assert plan.add_intent is None


def test_a_pullback_elect_does_not_suppress_the_2nd_entry() -> None:
    """라이브에서 매 tick 관측된 조합 재현 — P4 elect 와 P5 ADD 가 공존해야 한다.

    HEALTHY_PULLBACK(P4) 이 TIGHTEN_STOP 을 elect 해도 augmentation lane 이 ADD 를 함께 조립한다.
    이게 아니면 되돌림이 rung 에 닿는 순간 2차가 영원히 억눌린다.
    """
    plan = _tick(
        _position(), mark_price=98.4, favorable_r=0.3, max_favorable_r=0.9,
        momentum_value=-0.2,  # 모멘텀 약화 + 구조 유지 = 눌림목
    )

    assert plan.decision.action in (ManageAction.HOLD, ManageAction.TIGHTEN_STOP)
    assert plan.add_intent is not None, "P4 elect 가 P5 2차를 억눌렀다"


def test_invalidation_judgment_zone_can_hold_and_still_assemble_confirmed_second_entry() -> None:
    plan = _tick(
        _position(invalidation_judgment_price=98.5),
        mark_price=98.4,
        favorable_r=0.1,
        max_favorable_r=0.1,
    )

    assert plan.decision.situation is Situation.INVALIDATION_ZONE_APPROACHED
    assert plan.decision.action is ManageAction.HOLD
    assert plan.add_intent is not None


def test_a_price_that_never_reaches_the_rung_produces_no_2nd_entry() -> None:
    """음성 대조군: rung 위에 머무르면 2차는 조립되지 않는다(터치≠확정 규율)."""
    far = CandleBar(
        open_time=NOW - timedelta(minutes=15), close_time=NOW,
        open=99.8, high=100.2, low=99.5, close=100.0, volume=10.0,
    )
    plan = run_manage_tick(
        ManageFrame(
            frame_id="frame-1", observed_at=NOW, mark_price=100.0,
            kill_exit_required=False, protected_quantity=1.0, position=_position(),
        ),
        candles=(far,), level_book=_book(), conviction=_NEUTRAL, config=_CONFIG,
        now=NOW, directive_ttl_sec=_TTL, has_unknown_orders=False,
        favorable_r=0.1, max_favorable_r=0.8, bars_held=5,
        planned_add_leg=PlannedAddLeg(leg_id="add1", band=RUNG),
        cell_key=CellKey(strategy_id="C1", regime="trend", side=Side.LONG, style="swing"),
        current_regime=MarketRegime.RANGE,
    )

    assert plan.add_intent is None


def test_the_stop_does_not_take_the_position_out_on_the_confirming_bar() -> None:
    """확정봉이 rung 바닥(98.0)을 97.9 까지 뚫어도 스톱에 안 걸려야 2차가 성립한다.

    스톱은 rung 캡 때문에 무효화(96) 위로 못 올라간다 — 확정봉 저가 97.9 > 96.
    """
    plan = _tick(_position(), mark_price=98.4, favorable_r=0.1, max_favorable_r=0.8)

    stop = None
    if plan.directive is not None and getattr(plan.directive, "approval", None) is not None:
        stop = getattr(plan.directive.approval, "stop_price", None)
    effective_stop = stop if stop is not None else 94.0  # 미이동이면 기존 스톱
    assert effective_stop <= INVALIDATION
    assert _dip_hold_resume_bar().low > effective_stop
