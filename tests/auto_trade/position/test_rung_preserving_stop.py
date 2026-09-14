"""스톱이 계획된 2차 진입 구간을 침범하지 못하게 (대표님 2026-07-22).

대표님 설계: *"2차 진입할 구간을 설정해두고 ... 바로 본절 나가게 스탑 가격을 바로 올리는 게 아니라
2차 가격 구간 밑으로만 스탑 올려두고 계속 보다가 안정적 수익권이면 익절할지 본절로 올릴지"*

푸는 모순: 사다리는 되돌림을 **사려고** 기다리는데 이익보호는 수익 나면 스톱을 **올린다**. 둘을 같이
돌리면 스톱이 먼저 닿아, 사려던 딥에서 자기 스톱에 털린다 — 2차는 영원히 체결 불가.

캡이 rung 밴드가 아니라 **무효화 경계**인 이유: rung 확정은 종가 봉(dip-hold-resume)이고 그 봉의
wick 은 rung 바닥을 예사로 뚫는다(실측: 밴드 바닥 99.0 인데 저가 98.9). rung 바닥에 스톱을 두면
2차를 채워줄 바로 그 봉이 스톱을 때린다. 정상 되돌림이 절대 안 뚫는 유일한 선은 무효화 경계다.
"""

from __future__ import annotations

import pytest

from auto_trade.position.payoff import rung_preserving_stop
from auto_trade.strategies.models import Side

ENTRY = 100.0
LONG_INVALIDATION = 96.0   # 롱 무효화는 진입 아래
SHORT_INVALIDATION = 104.0


def test_a_long_tighten_is_capped_at_the_invalidation() -> None:
    """본절(100)로 올리려 해도 무효화(96)까지만 — rung 과 그 확정 wick 아래로 유지된다."""
    capped = rung_preserving_stop(
        Side.LONG, ENTRY, 85.0, True, LONG_INVALIDATION
    )
    assert capped == pytest.approx(LONG_INVALIDATION)


def test_a_short_tighten_is_capped_at_the_invalidation() -> None:
    capped = rung_preserving_stop(
        Side.SHORT, ENTRY, 115.0, True, SHORT_INVALIDATION
    )
    assert capped == pytest.approx(SHORT_INVALIDATION)


def test_a_candidate_already_outside_the_zone_passes_through() -> None:
    """캡은 상한일 뿐 — 이미 무효화보다 보수적인 후보는 그대로 통과한다."""
    assert rung_preserving_stop(
        Side.LONG, 94.0, 85.0, True, LONG_INVALIDATION
    ) == pytest.approx(94.0)


def test_no_planned_rung_means_full_management_resumes() -> None:
    """rung 이 체결/취소/무효화되면 본절·익절 관리가 정상 재개된다(캡 없음).

    대표님 "계속 보다가 안정적 수익권이면 익절할지 본절로 올릴지" — 계획이 죽으면 제한도 죽는다.
    """
    assert rung_preserving_stop(
        Side.LONG, ENTRY, 85.0, False, LONG_INVALIDATION
    ) == pytest.approx(ENTRY)


def test_the_cap_never_retreats_an_existing_stop() -> None:
    """NO-RETREAT: 이미 무효화보다 타이트한 스톱이 있으면 밖으로 밀지 않고 abstain."""
    assert rung_preserving_stop(Side.LONG, ENTRY, 98.0, True, LONG_INVALIDATION) is None
    assert (
        rung_preserving_stop(Side.SHORT, ENTRY, 102.0, True, SHORT_INVALIDATION) is None
    )


def test_a_missing_invalidation_abstains_rather_than_guessing() -> None:
    """FAIL-SAFE: 무효화를 모르면 어떤 상향도 fill 존 밖임을 증명할 수 없다 → 기존 스톱 유지."""
    assert rung_preserving_stop(Side.LONG, ENTRY, 85.0, True, None) is None
    assert rung_preserving_stop(Side.LONG, ENTRY, 85.0, True, float("nan")) is None


def test_an_absent_candidate_stays_absent() -> None:
    assert rung_preserving_stop(Side.LONG, None, 85.0, True, LONG_INVALIDATION) is None


def test_breakout_retest_scenario_end_to_end() -> None:
    """대표님이 든 예: 돌파매수 후 지지선 되돌림에서 2차.

    돌파 진입(100) → 상승 → 이익보호가 본절을 원함 → 그러나 2차가 계획돼 있으므로 스톱은 무효화(96)
    까지만. 이후 지지선 되돌림(확정 봉 저가 98.9)이 와도 스톱에 안 털리고 2차 매수가 성립한다.
    """
    stop = rung_preserving_stop(Side.LONG, ENTRY, 92.0, True, LONG_INVALIDATION)
    assert stop == pytest.approx(96.0)

    confirming_bar_low = 98.9  # rung 바닥(99.0)을 뚫는 확정 봉 wick — 실측값
    assert confirming_bar_low > stop, "확정 봉이 스톱을 건드리지 않아야 2차가 가능하다"


# ── 2차 체결 직후 즉시 손절 방지 (대표님 "2차 체결하고나서 바로 0.001퍼만에 손절나가지 않도록") ──

from datetime import datetime, timedelta, timezone  # noqa: E402

from auto_trade.position.payoff import PayoffConfig, scaling_cap_active  # noqa: E402
from auto_trade.market_data.models import CandleBar  # noqa: E402

_CFG = PayoffConfig()
_BASE = datetime(2026, 7, 22, tzinfo=timezone.utc)


def _flat_candles(price: float, count: int = 40):
    return [
        CandleBar(
            open_time=_BASE + timedelta(minutes=i),
            close_time=_BASE + timedelta(minutes=i + 1),
            open=price, high=price + 0.01, low=price - 0.01, close=price, volume=1.0,
        )
        for i in range(count)
    ]


class _Pos:
    def __init__(self, *, open_quantity, initial_quantity, entry_price, side=Side.LONG):
        self.side = side
        self.open_quantity = open_quantity
        self.initial_quantity = initial_quantity
        self.entry_price = entry_price
        self.current_stop = None


class _Frm:
    def __init__(self, position, mark_price):
        self.position = position
        self.mark_price = mark_price


def test_a_just_filled_2nd_entry_keeps_the_stop_capped() -> None:
    """THE LOCK 대표님 asked for: 2차가 체결된 직후에는 스톱이 무효화 밖으로 못 나간다.

    R/MFE 앵커가 최초 진입에 고정돼 있어 1차가 벌어놓은 피크가 확대된 포지션까지 "증명됨"으로
    통과시킨다. 그 상태로 캡이 풀리면 스톱이 무효화(96)에서 방금 체결된 2차 가격(99) 코앞까지
    점프해, 작은 흔들림 하나에 1·2차가 통째로 털린다.
    """
    # 1차 1.0 @100 + 2차 1.0 @99 → 평단 99.5, 현재가 99 (아직 평단 아래 = 미증명)
    frame = _Frm(_Pos(open_quantity=2.0, initial_quantity=1.0, entry_price=99.5), 99.0)

    assert scaling_cap_active(frame, _flat_candles(99.0), _CFG, rung_planned=False) is True


def test_the_cap_releases_once_the_enlarged_position_is_safely_in_profit() -> None:
    """대표님 "안정적 수익권이면" — 새 평단에서 노이즈 밴드 밖으로 벌면 정상 관리 재개."""
    frame = _Frm(_Pos(open_quantity=2.0, initial_quantity=1.0, entry_price=99.5), 101.0)

    assert scaling_cap_active(frame, _flat_candles(101.0), _CFG, rung_planned=False) is False


def test_a_position_that_never_added_is_unaffected() -> None:
    """2차가 없었던 포지션의 거동은 완전히 그대로다."""
    frame = _Frm(_Pos(open_quantity=1.0, initial_quantity=1.0, entry_price=100.0), 100.5)

    assert scaling_cap_active(frame, _flat_candles(100.5), _CFG, rung_planned=False) is False


def test_an_unknown_initial_quantity_keeps_the_old_behaviour() -> None:
    """구 스냅샷(정보 없음)은 "추가 없음"으로 보수적으로 취급 — 기존 거동 불변."""
    frame = _Frm(_Pos(open_quantity=2.0, initial_quantity=None, entry_price=99.5), 99.0)

    assert scaling_cap_active(frame, _flat_candles(99.0), _CFG, rung_planned=False) is False


def test_a_short_add_mirrors() -> None:
    # 숏: 1차 @100 + 2차 @101 → 평단 100.5. 현재가 100.5 = 평단 = 미증명.
    frame = _Frm(
        _Pos(open_quantity=2.0, initial_quantity=1.0, entry_price=100.5, side=Side.SHORT),
        100.5,
    )
    assert scaling_cap_active(frame, _flat_candles(100.5), _CFG, rung_planned=False) is True

    # 숏이 유리하게(아래로) 충분히 가면 해제.
    moved = _Frm(
        _Pos(open_quantity=2.0, initial_quantity=1.0, entry_price=100.5, side=Side.SHORT),
        98.0,
    )
    assert scaling_cap_active(moved, _flat_candles(98.0), _CFG, rung_planned=False) is False


def test_an_unmeasurable_noise_floor_stays_capped() -> None:
    """FAIL-SAFE: 노이즈 밴드를 못 재면 "안전한 수익권"임을 증명할 수 없으므로 캡 유지."""
    frame = _Frm(_Pos(open_quantity=2.0, initial_quantity=1.0, entry_price=99.5), 0.0)

    assert scaling_cap_active(frame, _flat_candles(99.0), _CFG, rung_planned=False) is True


def test_plan_has_ladder_rung_excludes_permission_only_pyramid() -> None:
    # #1-body S1 lock (quant REFUTE 2026-07-23): the profit-stop cap (scaling_cap_active) must treat a
    # permission-only PYRAMID plan (band None — present on EVERY MOM/CONT tick) as NO rung, or it pins
    # every stop at birth invalidation and defeats the #2 breakeven/trail ratchet for 11/18 weapons.
    from auto_trade.position.adds import PlannedAddLeg
    from auto_trade.position.service import _plan_has_ladder_rung

    assert _plan_has_ladder_rung(None) is False
    assert _plan_has_ladder_rung(PlannedAddLeg(leg_id="pyramid:scn", band=None)) is False  # permission
    assert _plan_has_ladder_rung(PlannedAddLeg(leg_id="rung-1", band=(90.0, 95.0))) is True  # real rung


def test_s5_partial_then_add_keeps_the_cap_via_has_filled_add() -> None:
    """S5 (⑧-2, B1 잔여 S2 해소): partial이 open을 initial 아래로 줄인 뒤 ADD가 다시 채우면
    ``open <= initial``이라 구 판정은 캡을 아예 못 깨웠다(무효화 캡 부재, noise floor만 backstop).
    durable ``has_filled_add``가 phase-2를 대신 점화하고, 해제는 같은 blended-수익 판정이 지배한다."""
    pos = _Pos(open_quantity=0.9, initial_quantity=1.0, entry_price=99.5)
    pos.has_filled_add = True  # partial-then-add: open < initial 인데 ADD 체결 이력 존재
    frame = _Frm(pos, 99.0)  # blended 평단 아래 = 미증명 -> 캡 유지
    assert scaling_cap_active(frame, _flat_candles(99.0), _CFG, rung_planned=False) is True
    # blended 평단에서 노이즈 밴드 밖 수익권 -> 해제 (기존 phase-2와 동일 판정)
    frame_profit = _Frm(pos, 101.0)
    assert (
        scaling_cap_active(frame_profit, _flat_candles(101.0), _CFG, rung_planned=False)
        is False
    )
    # ADD 이력이 없는 partial-only 포지션은 종전 그대로 캡 비활성 (byte-identical).
    plain = _Pos(open_quantity=0.9, initial_quantity=1.0, entry_price=100.0)
    assert (
        scaling_cap_active(_Frm(plain, 99.0), _flat_candles(99.0), _CFG, rung_planned=False)
        is False
    )



# ── U15: 시장이 떠나버린 계획은 스탑을 더 붙잡지 못한다 (2026-09-14 원장 추적) ──────────────
#
# phase 1(rung 계획만 있고 체결 전)에는 **해제 조건이 아예 없었다** — rung 이 체결되거나 만료될
# 때까지 스탑이 태생 무효화에 고정된다. 라이브: ``no_stop_candidate:rung_preserved`` 가 give-back
# 코호트 최대 차단 사유였고(BNBUSDT 숏 1건이 24,109틱 중 18,605틱 = 77%, 피크 +6.47R -> -0.31R),
# rung-지배 패자 6건 중 **5건은 ADD 체결이 0건**이라 phase 1 말고는 원인이 불가능하다.
#
# 해제 기준이 "수익이 났나"가 **아닌** 이유: 이 파일 위쪽 guard 케이스처럼 **현재가가 rung 밴드
# 안에 있으면** 2차는 곧 체결될 참이고, 그 상태에서 계획을 은퇴시키면 사려던 바로 그 딥에서 털리는
# 2026-07-22 결함이 되살아난다. 계획을 죽이는 것은 수익이 아니라 **거리**다.

from auto_trade.position.service import _planned_rung_is_live  # noqa: E402
from auto_trade.position.charter import PositionManagementCharter  # noqa: E402
from auto_trade.position.ports import ManageFrame, PositionSnapshot  # noqa: E402
from datetime import datetime as _dt, timezone as _tz  # noqa: E402

_GIVEBACK_CAP = 0.5  # 이 틱의 giveback 허용치(charter LeBeau 사다리) — 신규 상수 아님


def _leg(band):
    class _Leg:
        pass

    leg = _Leg()
    leg.leg_id = "ladder-rung-1"
    leg.band = band
    return leg


def _charter_with(stop_distance):
    class _Ch(PositionManagementCharter):
        pass

    obj = object.__new__(PositionManagementCharter)
    object.__setattr__(obj, "stop_distance", stop_distance)
    return obj


def _live_frame(*, side, entry_price, charter, mark=100.0):
    position = PositionSnapshot(
        position_id="pos-u15",
        position_version=1,
        symbol="BNBUSDT",
        side=side,
        entry_price=entry_price,
        open_quantity=1.0,
        scenario_id="scn-u15",
        leg_id="leg1",
        charter=charter,
    )
    return ManageFrame(
        frame_id="frame-u15",
        observed_at=_dt(2026, 9, 14, tzinfo=_tz.utc),
        mark_price=mark,
        kill_exit_required=False,
        protected_quantity=1.0,
        position=position,
    )


def test_a_rung_the_price_is_still_near_stays_live() -> None:
    """guard 케이스 보존: 되돌림이 giveback 허용치 안이면 계획은 살아 있다(캡 유지)."""
    frame = _live_frame(side=Side.LONG, entry_price=100.0, charter=_charter_with(1.0))
    # rung 근접 edge 101 -> rung_favorable_r = +1.0R. 피크 1.4R -> 되돌림 0.4R <= 0.5R 허용치.
    assert _planned_rung_is_live(_leg((99.0, 101.0)), frame, 1.4, _GIVEBACK_CAP) is True


def test_a_rung_the_market_has_left_behind_is_retired() -> None:
    """실측 서명(BNBUSDT 숏 피크 +6.47R): rung 복귀에 6R 넘는 반납이 필요하면 계획은 죽었다."""
    frame = _live_frame(side=Side.SHORT, entry_price=721.04, charter=_charter_with(10.0))
    # rung 근접 edge 719 -> rung_favorable_r = +0.204R. 피크 6.47R -> 되돌림 6.27R > 0.5R.
    assert _planned_rung_is_live(_leg((719.0, 723.0)), frame, 6.47, _GIVEBACK_CAP) is False


def test_the_boundary_is_the_giveback_cap_itself_not_a_new_constant() -> None:
    """경계는 그 틱의 giveback 허용치 — 정확히 같으면 살아 있고, 넘어야 죽는다."""
    frame = _live_frame(side=Side.LONG, entry_price=100.0, charter=_charter_with(1.0))
    leg = _leg((99.0, 101.0))  # rung_favorable_r = 1.0R
    assert _planned_rung_is_live(leg, frame, 1.5, _GIVEBACK_CAP) is True   # 되돌림 0.5R == 허용치
    assert _planned_rung_is_live(leg, frame, 1.51, _GIVEBACK_CAP) is False  # 0.51R > 허용치


def test_every_missing_input_keeps_the_rung_live() -> None:
    """FAIL-SAFE: charter 부재·밴드 부재·피크 부재·허용치 부재 = 계획 유지(U15 이전과 동일)."""
    charted = _live_frame(side=Side.LONG, entry_price=100.0, charter=_charter_with(1.0))
    uncharted = _live_frame(side=Side.LONG, entry_price=100.0, charter=None)
    leg = _leg((99.0, 101.0))

    assert _planned_rung_is_live(leg, uncharted, 6.47, _GIVEBACK_CAP) is True  # 레거시 행
    assert _planned_rung_is_live(None, charted, 6.47, _GIVEBACK_CAP) is True
    assert _planned_rung_is_live(_leg(None), charted, 6.47, _GIVEBACK_CAP) is True
    assert _planned_rung_is_live(leg, charted, None, _GIVEBACK_CAP) is True
    assert _planned_rung_is_live(leg, charted, 6.47, None) is True
    assert _planned_rung_is_live(leg, charted, float("nan"), _GIVEBACK_CAP) is True
    assert _planned_rung_is_live(leg, charted, 6.47, 0.0) is True
    bad_r_unit = _live_frame(side=Side.LONG, entry_price=100.0, charter=_charter_with(0.0))
    assert _planned_rung_is_live(leg, bad_r_unit, 6.47, _GIVEBACK_CAP) is True


def test_the_near_edge_is_used_so_the_rung_stays_live_as_long_as_possible() -> None:
    """보수적 선택: 되돌림이 먼저 닿는 밴드 edge(롱=천장/숏=바닥)로 재므로 계획이 오래 산다."""
    frame = _live_frame(side=Side.LONG, entry_price=100.0, charter=_charter_with(1.0))
    wide = _leg((90.0, 101.0))  # 먼 edge(90)로 쟀다면 되돌림 11R -> 즉시 은퇴했을 것
    assert _planned_rung_is_live(wide, frame, 1.4, _GIVEBACK_CAP) is True
