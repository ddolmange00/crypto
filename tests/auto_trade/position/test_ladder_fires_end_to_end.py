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

from auto_trade.structure.models import LevelBook, LevelBookQuality
from auto_trade.position.adds import PlannedAddLeg
from auto_trade.position.conviction import Conviction
from auto_trade.position.models import ManageAction, Situation
from auto_trade.position.payoff import PayoffConfig
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.position.service import run_manage_tick
from auto_trade.market_data.models import CandleBar, MarketRegime
from auto_trade.setup.edge import CellKey
from auto_trade.strategies.models import Side
from tests.auto_trade.position.test_service import _management_charter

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
        charter=_management_charter(second_entry="PULLBACK_ADD"),
    )


def _tick(
    position, *, mark_price, favorable_r, max_favorable_r, momentum_value=1.0, **extra
):
    """``extra`` = 이 픽스처를 다른 축(예: ``manage_mode``)으로 재사용하기 위한 통과 인자."""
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
        current_regime=MarketRegime.TREND,
        momentum_value=momentum_value,
        **extra,
    )


def test_a_dip_into_the_rung_actually_produces_a_2nd_entry() -> None:
    """THE PROOF: 되돌림이 rung 에 닿고 확정되면 ADD 인텐트가 실제로 조립된다.

    라이브에서 ``PLANNED_LADDER_READY`` 가 0건인 이유가 "발화 경로가 죽어서"가 아니라
    "가격이 아직 안 와서"임을 증명하는 잠금.
    """
    plan = _tick(_position(), mark_price=98.4, favorable_r=0.1, max_favorable_r=0.6)

    assert plan.add_intent is not None, "rung 도달·확정인데 2차가 조립되지 않았다"
    assert plan.add_intent.add_band == RUNG


def test_the_cushion_bound_never_touches_an_underwater_ladder_rung() -> None:
    """PYR-1 회귀 + quant S3 기전 정정: 이 픽스처(fav 0.1, peak 0.6)는 *미증명*이 아니라
    **증명된 러너의 최대 허용 되돌림**이다 — None 은 "잃을 proof 가 없어서"가 아니라 peak축 일반식의
    분모 ``proof+fav−peak = 0.5+0.1−0.6 = 0`` 에서 나온다: peak 보다 ≥proof 아래에서 체결되는
    유닛은 자기 자신이 proof 이상의 peak 헤드룸을 실으므로 희석이 proof 아래로 못 끌어내린다.
    LADDER rung 의 정상 상태가 바로 이 구간이라 2차 진입이 죽지 않는 것은 동일하다.
    """
    plan = _tick(_position(), mark_price=98.4, favorable_r=0.1, max_favorable_r=0.6)

    assert plan.add_intent is not None
    assert plan.add_intent.max_add_quantity is None, "수중 rung 에 쿠션 바운드가 잘못 걸렸다"


def test_a_proven_position_carries_the_cushion_bound_on_the_add_intent() -> None:
    """증명된 포지션(fav 0.8R, Q=1.0)의 ADD 인텐트는 q_max = Q·(0.8/0.5−1) = 0.6 을 싣는다."""
    plan = _tick(_position(), mark_price=98.4, favorable_r=0.8, max_favorable_r=0.8)

    assert plan.add_intent is not None
    assert plan.add_intent.max_add_quantity == pytest.approx(0.6, rel=1e-6)


def test_at_exactly_the_proof_gate_the_cushion_affords_no_unit_so_no_add_is_assembled() -> None:
    """fav = 0.5R 이면 q_max = 0 — 06 이 거부할 수밖에 없는 인텐트를 만들지 않고 조립 자체를 보류한다.

    safety S1-1 합성 잠금: fav ≥ proof 구간은 peak(0.8)가 더 높아도 레거시 fav-only 해를 유지한다
    (정확 peak해는 이 구간에서 순완화 + 슬립 여유 0 — 채택 기각). 이 픽스처가 그 등가성의 경계 핀."""
    plan = _tick(_position(), mark_price=98.4, favorable_r=0.5, max_favorable_r=0.8)

    assert plan.add_intent is None


def test_a_proven_runner_mid_pullback_carries_a_finite_cushion_bound() -> None:
    """B5 감사 F-2 잠금: peak ≥ proof > fav(증명된 러너의 되돌림 구간)는 구 fav-only 판정에서
    None(무제한 — 트레일은 peak 로 무장돼 있는데 캡만 빠지는 S1)이었다. peak축 일반식은 유한
    바운드를 싣는다: Q=1, peak=0.8, fav=0.4, proof=0.5 ⇒ q ≤ (0.8−0.5)/(0.5+0.4−0.8) = 3.0,
    경계 q=3 에서 peak_post = [0.8 + 3·(0.8−0.4)]/4 = 0.5 — 정확히 proof 착지(불변식 등호)."""
    plan = _tick(_position(), mark_price=98.4, favorable_r=0.4, max_favorable_r=0.8)

    assert plan.add_intent is not None
    assert plan.add_intent.max_add_quantity == pytest.approx(3.0, rel=1e-6)


def test_the_trail_bar_bounds_the_add_where_the_pyramid_bar_is_still_unproven() -> None:
    """B6 F-1 배선 잠금(§3-O 소비자까지): M1-1 이 트레일 무장 바를 0.5R -> 0.2R 로 분리한 뒤,
    peak ∈ [0.2, 0.5) 구간은 **트레일은 무장됐는데 캡은 꺼진** 상태였다(구 판정 = None = 무제한).
    그 구간의 ADD 는 peak 를 트레일 바 아래로 희석해 러너 SL 을 원 광폭 스톱에 얼려버린다.
    서비스가 트레일 바를 실제로 넘기는지 여기서 확인한다(peak 0.35 → 0.75Q, 착지 0.2R)."""
    plan = _tick(_position(), mark_price=98.4, favorable_r=0.35, max_favorable_r=0.35)

    assert plan.add_intent is not None
    cap = plan.add_intent.max_add_quantity
    assert cap == pytest.approx(0.75, rel=1e-6)
    # 체결이 mark 에서 나도 peak_R_post 는 트레일 바 위에 남는다 = 트레일이 계속 무장된다.
    assert 0.35 * 1.0 / (1.0 + cap) >= _CONFIG.trail_proof_r


def test_a_pullback_elect_does_not_suppress_the_2nd_entry() -> None:
    """라이브에서 매 tick 관측된 조합 재현 — P4 elect 와 P5 ADD 가 공존해야 한다.

    HEALTHY_PULLBACK(P4) 이 TIGHTEN_STOP 을 elect 해도 augmentation lane 이 ADD 를 함께 조립한다.
    이게 아니면 되돌림이 rung 에 닿는 순간 2차가 영원히 억눌린다.
    """
    plan = _tick(
        _position(), mark_price=98.4, favorable_r=0.3, max_favorable_r=0.8,
        momentum_value=0.2,  # 추세와 같은 방향의 약한 모멘텀 = ADD 동적 게이트 통과
    )

    assert plan.decision.action in (ManageAction.HOLD, ManageAction.TIGHTEN_STOP)
    assert plan.add_intent is not None, "P4 elect 가 P5 2차를 억눌렀다"


def test_invalidation_judgment_zone_does_not_block_confirmed_second_entry() -> None:
    """M2-3 scope lock: the invalidation zone blocks the DISCRETIONARY adds, never the PLANNED rung.

    ``INVALIDATION_ZONE_APPROACHED`` joined ``service._PYRAMID_BLOCK_SITUATIONS`` (so pyramid and
    secondary abstain here — see ``test_secondary_fires_end_to_end.py::
    test_the_invalidation_judgment_zone_blocks_the_discretionary_scale_in``), and this test is the
    other half of that contract: a declared ladder BUYS exactly this pullback, its rung is a
    pre-approved split of one scenario's risk rather than a new unit, and blocking it would make the
    tick both sell and buy the same coordinate — the contradiction ``priority.py`` refuses.
    """
    plan = _tick(
        _position(invalidation_judgment_price=98.5),
        mark_price=98.4,
        favorable_r=0.1,
        max_favorable_r=0.1,
    )

    assert plan.decision.situation is Situation.TREND_ALIVE
    assert plan.decision.action is ManageAction.TIGHTEN_STOP
    assert Situation.INVALIDATION_ZONE_APPROACHED in plan.decision.suppressed_situations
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
        favorable_r=0.1, max_favorable_r=0.6, bars_held=5,
        planned_add_leg=PlannedAddLeg(leg_id="add1", band=RUNG),
        cell_key=CellKey(strategy_id="C1", regime="trend", side=Side.LONG, style="swing"),
        current_regime=MarketRegime.RANGE,
    )

    assert plan.add_intent is None


def test_the_stop_does_not_take_the_position_out_on_the_confirming_bar() -> None:
    """확정봉이 rung 바닥(98.0)을 97.9 까지 뚫어도 스톱에 안 걸려야 2차가 성립한다.

    스톱은 rung 캡 때문에 무효화(96) 위로 못 올라간다 — 확정봉 저가 97.9 > 96.
    """
    plan = _tick(_position(), mark_price=98.4, favorable_r=0.1, max_favorable_r=0.6)

    stop = None
    if plan.directive is not None and getattr(plan.directive, "approval", None) is not None:
        stop = getattr(plan.directive.approval, "stop_price", None)
    effective_stop = stop if stop is not None else 94.0  # 미이동이면 기존 스톱
    assert effective_stop <= INVALIDATION
    assert _dip_hold_resume_bar().low > effective_stop
