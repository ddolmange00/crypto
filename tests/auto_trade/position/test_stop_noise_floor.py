"""보호 스톱 노이즈 하한 — 트레일이 스톱을 수수료 안쪽으로 조이지 못하게 (2026-07-22 실사고).

실사고(라이브, 01:04~01:12): 진입 스톱은 고쳐서 −1.027% 로 넓게 깔렸는데, 관리층 트레일이 몇 분 만에
−0.032% 까지 조여버렸다. 왕복 수수료가 0.08% 이므로 **스톱이 수수료보다 안쪽**이었고, 스윙 포지션이
5~8분 만에 gross 이익 / net 손실로 죽었다(BNB gross +0.73 → net −1.05, BTC gross +1.52 → net −1.93).

여기서 잠그는 것은 두 가지다:
1. 어떤 tighten 후보도 노이즈 밴드(max(1×ATR, 3×왕복수수료)) 안쪽에 앉을 수 없다.
2. 그 결과로 **조건 기반 유예**가 성립한다 — 가격이 실제로 유리하게 움직이기 전에는 후보가 하한에 걸려
   기존 넓은 스톱을 개선하지 못하고, 스톱은 그대로 유지된다(타이머 없음, 대표님 2026-07-21 지시).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

import pytest

from auto_trade.position.payoff import (
    PayoffConfig,
    noise_floor_distance,
    noise_floored_stop,
)
from auto_trade.market_data.models import CandleBar
from auto_trade.strategies.models import Side

BASE = datetime(2026, 7, 22, tzinfo=timezone.utc)
CONFIG = PayoffConfig()
MARK = 66_600.0
# 15 flat-ish bars with a known true range so ATR is exactly 10.0 (mark 대비 0.015%).
# 이렇게 ATR 을 작게 두면 **수수료 하한이 구속**되는 국면을 테스트한다 — 실사고와 같은 국면.
_ATR = 10.0
# 진전 게이트를 확실히 통과시키는 유리한 이동폭(하한의 10배).
_WON_PROGRESS = MARK * 0.024


def _candles(true_range: float = _ATR, count: int = 40) -> list[CandleBar]:
    bars = []
    for index in range(count):
        close = MARK
        bars.append(
            CandleBar(
                open_time=BASE + timedelta(minutes=index),
                close_time=BASE + timedelta(minutes=index + 1),
                open=close,
                high=close + true_range / 2,
                low=close - true_range / 2,
                close=close,
                volume=1.0,
            )
        )
    return bars


class _Position:
    def __init__(
        self,
        side: Side,
        current_stop: Optional[float],
        entry_price: float,
        charter=None,
    ) -> None:
        self.side = side
        self.current_stop = current_stop
        self.entry_price = entry_price
        self.open_quantity = 1.0
        self.position_version = 1
        # S2: the earned-progress gate reads the position's management charter (its own proof bar);
        # ``None`` = the legacy/no-charter path these clamp tests exercise = the book's min_proven_r.
        self.charter = charter


class _Frame:
    def __init__(
        self,
        side: Side,
        current_stop: Optional[float],
        *,
        mark: float = MARK,
        entry: Optional[float] = None,
    ) -> None:
        if entry is None:
            entry = mark - _WON_PROGRESS if side is Side.LONG else mark + _WON_PROGRESS
        self.position = _Position(side, current_stop, entry)
        self.mark_price = mark


# 이 포지션은 이미 스스로를 증명했다(피크 >= min_proven_r) — 클램프 자체를 보는 테스트의 기본값.
PROVEN = 1.0
# 아직 증명 못 한 포지션(진입 직후) — 유예 게이트를 보는 테스트용.
UNPROVEN = 0.03


def _floor() -> float:
    return noise_floor_distance(MARK, _candles(), CONFIG)


def test_fee_floor_binds_when_volatility_is_tiny() -> None:
    """실사고 국면: ATR 이 아주 작아도 비용 하한이 스톱을 밀어낸다."""
    fee_floor = MARK * CONFIG.round_trip_cost() * CONFIG.min_stop_fee_mult
    assert _floor() == pytest.approx(fee_floor)
    # 06 진입 게이트(max_entry_cost_r=0.33)와 정확히 같은 불변식: fee/stop <= 0.33 → stop >= fee/0.33.
    from auto_trade.risk.models import RiskLimits

    entry_gate_min_stop = CONFIG.round_trip_fee_fraction / RiskLimits().max_entry_cost_r
    assert fee_floor / MARK == pytest.approx(entry_gate_min_stop)
    # 실사고의 0.032% 스톱보다 7배 이상 넓다.
    assert fee_floor / MARK > 0.00032 * 7  # 실사고 스톱 0.032%


def test_the_cost_floor_includes_latency_not_only_the_fee() -> None:
    """FEE-1: 하한은 왕복 **비용**(수수료 + 양 레그 지연)으로 잰다 — 수수료만으로는 부족하다.

    수수료만 덮는 스톱은 체결에서 지연 슬리피지를 두 번 더 치르므로, 맞고 나가면 확정 손실이다.
    """
    with_latency = PayoffConfig(round_trip_fee_fraction=0.0010, round_trip_cost_fraction=0.0012)
    fee_only = PayoffConfig(round_trip_fee_fraction=0.0010)

    wider = noise_floor_distance(MARK, _candles(), with_latency)
    narrower = noise_floor_distance(MARK, _candles(), fee_only)
    assert wider is not None and narrower is not None
    assert wider > narrower
    assert wider == pytest.approx(MARK * 0.0012 * with_latency.min_stop_fee_mult)
    # 지연 미주입 = 수수료로 degrade(0 아님) — 하한이 조용히 사라지지 않는다.
    assert narrower == pytest.approx(MARK * 0.0010 * fee_only.min_stop_fee_mult)


def test_volatility_floor_binds_when_atr_is_large() -> None:
    """변동성이 크면 ATR 하한이 이긴다 — 둘 중 더 센 쪽이 구속."""
    wide = _candles(true_range=500.0)
    atr_floor = noise_floor_distance(MARK, wide, CONFIG)
    assert atr_floor is not None and atr_floor > MARK * 0.0024


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
def test_candidate_inside_the_band_is_pushed_back_out(side: Side) -> None:
    """THE LOCK: 실사고에서 실제로 설치된 −0.032% 스톱은 이제 하한 밖으로 밀려난다."""
    inside = MARK * (1 - 0.00032) if side is Side.LONG else MARK * (1 + 0.00032)
    frame = _Frame(side, current_stop=None)

    floored = noise_floored_stop(frame, _candles(), CONFIG, inside, PROVEN)

    assert floored is not None
    distance = abs(MARK - floored)
    assert distance == pytest.approx(_floor())
    assert distance > abs(MARK - inside)  # 원래 후보보다 반드시 멀어진다


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
def test_candidate_outside_the_band_passes_through_untouched(side: Side) -> None:
    """하한은 최소치일 뿐 — 이미 충분히 넓은 정상 트레일은 건드리지 않는다."""
    outside = MARK * (1 - 0.01) if side is Side.LONG else MARK * (1 + 0.01)
    frame = _Frame(side, current_stop=None)

    assert noise_floored_stop(frame, _candles(), CONFIG, outside, PROVEN) == pytest.approx(outside)


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
def test_the_floor_becomes_a_condition_based_grace(side: Side) -> None:
    """대표님 지시(2026-07-21)의 구현: 가격이 안 움직였으면 넓은 진입 스톱이 **그대로 유지**된다.

    진입 스톱이 1% 인데 트레일이 0.03% 를 제안하면, 하한 클램프 후에도 0.24% 라 1% 스톱을 개선하지
    못한다 → abstain. 타이머가 아니라 가격·변동성 조건이 유예를 만든다.
    """
    entry_stop = MARK * (1 - 0.01) if side is Side.LONG else MARK * (1 + 0.01)
    greedy = MARK * (1 - 0.0003) if side is Side.LONG else MARK * (1 + 0.0003)
    frame = _Frame(side, current_stop=entry_stop)

    assert noise_floored_stop(frame, _candles(), CONFIG, greedy, UNPROVEN) is None


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
def test_a_genuine_move_still_tightens(side: Side) -> None:
    """유예가 마비가 되면 안 된다 — 가격이 실제로 유리하게 가면 스톱은 정상적으로 조여진다."""
    entry_stop = MARK * (1 - 0.01) if side is Side.LONG else MARK * (1 + 0.01)
    earned = MARK * (1 - 0.005) if side is Side.LONG else MARK * (1 + 0.005)
    frame = _Frame(side, current_stop=entry_stop)

    tightened = noise_floored_stop(frame, _candles(), CONFIG, earned, PROVEN)

    assert tightened == pytest.approx(earned)


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
def test_clamping_can_never_loosen_an_existing_stop(side: Side) -> None:
    """NO-RETREAT 불변식: 클램프는 스톱을 넓히는 방향이므로, 기존 스톱을 후퇴시킬 수 있는지 명시 확인.

    기존 스톱이 이미 하한보다 타이트하면(과거에 설치된 것) 클램프 결과는 그것을 개선하지 못하므로
    ``None`` 이어야 한다 — 절대로 기존 스톱을 밖으로 밀어내지 않는다.
    """
    tight_existing = MARK * (1 - 0.0005) if side is Side.LONG else MARK * (1 + 0.0005)
    inside = MARK * (1 - 0.0003) if side is Side.LONG else MARK * (1 + 0.0003)
    frame = _Frame(side, current_stop=tight_existing)

    assert noise_floored_stop(frame, _candles(), CONFIG, inside, PROVEN) is None


def test_the_live_incident_cannot_recur() -> None:
    """실사고 재현 잠금 — 2026-07-22 01:09 BTCUSDT LONG 의 실제 수치를 그대로 넣는다.

    진입 66629.86 / 진입 스톱 65945.9(−1.027%) / 관리층이 설치한 스톱 66609.1(−0.032%).
    당시 mark 는 진입 대비 +0.035% 에 불과했다(청산가 66653.28). 진전이 하한(0.24%)의
    2배는커녕 1/13 수준이므로, 이제는 **아무것도 조여지지 않고** 넓은 진입 스톱이 그대로 선다.
    """
    entry = 66_629.86
    mark = 66_653.28  # 진입 대비 +0.035%
    entry_stop = 65_945.9  # −1.027%
    incident_stop = 66_609.1  # 관리층이 실제로 설치했던 −0.032%

    frame = _Frame(Side.LONG, current_stop=entry_stop, mark=mark, entry=entry)
    # 피크가 진입 스톱 1.027% 대비 +0.035% = 0.034R — min_proven_r(0.5R) 에 한참 못 미친다.
    peak_r = (mark - entry) / (entry - entry_stop)

    assert peak_r < CONFIG.min_proven_r
    assert noise_floored_stop(frame, _candles(), CONFIG, incident_stop, peak_r) is None


def test_a_proven_runner_giving_back_can_still_tighten() -> None:
    """THE EXHAUSTION REGRESSION LOCK (2-lens 검수 finding #1).

    이 게이트의 첫 판은 **현재** 진전으로 판정해서, 피크에서 되돌아온 러너의 트레일을 막아버렸다 —
    EXHAUSTION_GIVEBACK 은 정의상 "증명된 러너가 피크에서 되돌린" 상태라 현재 진전이 낮거나 음수다.
    즉 이익을 잠그라고 만든 바로 그 트레일을 막는 정반대 동작이었다. 이제는 **피크**로 판정하므로,
    현재 손실 구간이어도 한 번 증명된 포지션은 스톱을 조일 수 있다.
    """
    entry_stop = MARK * (1 - 0.01)
    # 현재는 진입 아래(손실 중)지만 피크는 3R 였던 포지션.
    frame = _Frame(Side.LONG, current_stop=entry_stop, mark=MARK, entry=MARK * 1.002)
    candidate = MARK * (1 - 0.005)

    assert noise_floored_stop(frame, _candles(), CONFIG, candidate, 3.0) == pytest.approx(candidate)


def test_unevaluable_peak_abstains() -> None:
    """결측=발화없음 — 피크를 못 구하면 조이지 않는다(giveback soft fact 와 동일 규율)."""
    frame = _Frame(Side.LONG, current_stop=MARK * 0.99)
    for bad in (None, float("nan")):
        assert noise_floored_stop(frame, _candles(), CONFIG, MARK * 0.995, bad) is None


def test_the_gate_is_style_invariant_because_it_is_denominated_in_r() -> None:
    """첫 판의 가격분율 임계는 day 스톱엔 0.48R, scalp 스톱엔 0.96R 로 의미가 달라졌다(finding #3).

    R 단위로 판정하면 스톱 폭과 무관하게 동일한 "증명" 기준이 된다.
    """
    proven = CONFIG.min_proven_r + 0.01
    # 세 폭 모두 **비용 하한(0.303%)보다 넓다** — 하한이 아니라 증명 게이트만 보는 테스트이므로,
    # 하한에 걸려 abstain 하는 행이 섞이면 측정 대상이 바뀐다(FEE-1 로 하한이 0.242%→0.303%).
    for stop_fraction in (0.02, 0.01, 0.005):  # day / scalp / tight
        entry = MARK * (1 + stop_fraction * 0.1)
        frame = _Frame(Side.LONG, current_stop=MARK * (1 - stop_fraction), mark=MARK, entry=entry)
        assert (
            noise_floored_stop(frame, _candles(), CONFIG, MARK * (1 - stop_fraction / 2), proven)
            is not None
        )


def test_missing_atr_falls_back_to_the_fee_floor() -> None:
    """ATR 을 못 구해도(캔들 갭) 수수료 하한은 언제나 성립 — 보호를 얼려버리지 않는다.

    수수료 하한만으로도 실사고(수수료 위반)는 잡힌다. ATR 항은 있으면 더해지는 보너스일 뿐이고,
    캔들 일시 갭에 전 스톱 이동을 마비시키는 fail-closed 는 그 자체가 보호 박탈이다.
    """
    fee_only = noise_floor_distance(MARK, [], CONFIG)
    assert fee_only == pytest.approx(MARK * CONFIG.round_trip_cost() * CONFIG.min_stop_fee_mult)
    # 캔들이 없어도 넉넉히 넓은 후보(1%, 진전 게이트 통과)는 정상 통과한다.
    frame = _Frame(Side.LONG, current_stop=None)
    assert noise_floored_stop(frame, [], CONFIG, MARK * 0.99, PROVEN) == pytest.approx(MARK * 0.99)


def test_invalid_mark_returns_none() -> None:
    assert noise_floor_distance(0.0, _candles(), CONFIG) is None
    assert noise_floor_distance(float("nan"), _candles(), CONFIG) is None


def test_none_candidate_stays_none() -> None:
    frame = _Frame(Side.LONG, current_stop=None)
    assert noise_floored_stop(frame, _candles(), CONFIG, None, PROVEN) is None


@pytest.mark.parametrize(
    "field", ["min_stop_atr_mult", "min_stop_fee_mult", "round_trip_fee_fraction", "min_proven_r"]
)
@pytest.mark.parametrize("bad", [0.0, -1.0, float("nan"), True])
def test_config_rejects_a_malformed_floor(field: str, bad) -> None:
    """하한을 0/음수/NaN 으로 설정해 무력화할 수 없다 — fail-closed 구성."""
    with pytest.raises(ValueError):
        PayoffConfig(**{field: bad})


def test_exit_substitute_tighten_is_not_blocked_by_the_gate() -> None:
    """검수 finding #2 잠금 — 마감 지난 포지션은 유예 대상이 아니다.

    SCENARIO_EXPIRED / TIME_BUDGET_EXHAUSTED 는 FULL_EXIT 가 트레일로 **완화**된 것이라,
    트레일이 abstain 하면 청산도 래칫도 없이 그냥 HOLD 로 떨어진다(정책이 의도한 어느 쪽보다 나쁨).
    유예 게이트는 "어린 포지션을 조르지 말라"는 것이고 마감 지난 포지션은 어리지 않으므로 적용 제외.
    """
    from auto_trade.position.priority import Situation, is_exit_substitute_tighten

    # 청산이 완화된 상황 = 게이트 면제. 순수 이익보호 트레일 = 게이트 적용.
    assert is_exit_substitute_tighten(Situation.SCENARIO_EXPIRED) is True
    assert is_exit_substitute_tighten(Situation.TIME_BUDGET_EXHAUSTED) is True
    assert is_exit_substitute_tighten(Situation.EXHAUSTION_GIVEBACK) is False
    assert is_exit_substitute_tighten(Situation.TREND_ALIVE) is False


# ── M1-1 (2026-09-03): 트레일 전용 proof 문턱 분리 ────────────────────────────────────────────
#
# 라이브 실측(manage 저널 3,582행): tighten abstain 1위가 ``no_stop_candidate:below_proof`` 491건.
# 러너 스톱이 **0.5R 을 아직 못 찍었다는 이유로** 전혀 전진하지 못했고, 손실 8건 중 7건이 최초
# 넓은 스톱에서의 스톱아웃(``premature_stop``)이었다. 0.5R 은 원래 **리스크 증가**(피라미드)와
# **실현**(신호 축소)의 증거 바인데, 리스크를 **줄이는** 보호 이동까지 같은 바에 묶여 있었다.


def test_the_trail_arms_below_the_shared_proof_bar() -> None:
    """M1-1 핵심: 피크가 0.2R~0.5R 구간이면 이제 트레일이 무장한다(예전엔 below_proof abstain).

    이 구간은 "리스크를 늘려도 되나"(0.5R)의 답은 아직 NO 지만, "보호 스톱을 노이즈 하한 밖으로
    옮겨도 되나"의 답은 이미 YES 다 — 하한 클램프가 있는 한 이른 래칫이 코인플립 청산이 될 수 없다.
    """
    entry_stop = MARK * (1 - 0.01)
    frame = _Frame(Side.LONG, current_stop=entry_stop)
    candidate = MARK * (1 - 0.005)  # 하한(0.303%) 밖 = 하한이 구속하지 않는 정상 후보
    mid_peak = 0.3  # trail_proof_r(0.2) 이상, min_proven_r(0.5) 미만

    assert CONFIG.trail_proof_r < mid_peak < CONFIG.min_proven_r
    assert noise_floored_stop(frame, _candles(), CONFIG, candidate, mid_peak) == pytest.approx(
        candidate
    )
    # 문턱 아래는 여전히 abstain — 게이트가 사라진 것이 아니라 **낮아졌을 뿐**이다.
    assert noise_floored_stop(
        frame, _candles(), CONFIG, candidate, CONFIG.trail_proof_r - 0.01
    ) is None


def test_the_lower_trail_bar_never_glues_the_stop_to_the_mark() -> None:
    """문턱을 낮춘 대가를 하한이 받는다 — 0.2R 짜리 어린 러너도 스톱이 마크에 붙지 않는다.

    2026-07-22 실사고(스톱 −0.032%, 왕복비용 안쪽)의 재발 방지는 proof 게이트가 아니라
    ``noise_floor_distance`` 다. 게이트를 낮췄으니 그 사실을 여기서 명시적으로 잠근다.
    """
    frame = _Frame(Side.LONG, current_stop=None)
    glued = MARK * (1 - 0.00032)  # 실사고가 실제로 설치했던 −0.032%

    floored = noise_floored_stop(frame, _candles(), CONFIG, glued, CONFIG.trail_proof_r)

    assert floored is not None
    assert abs(MARK - floored) == pytest.approx(_floor())
    assert floored < glued  # 마크에서 **멀어지는** 방향으로만 교정된다


def test_the_risk_increasing_proof_bars_are_untouched_by_the_split() -> None:
    """분리의 경계: 리스크를 **늘리거나 실현하는** 두 소비자는 0.5R 그대로다(§7-6 상수 포크 방지)."""
    from auto_trade.position.adds import AddConfig
    from auto_trade.position.signal_exit import SignalExitConfig

    assert AddConfig().pyramid_proof_r == pytest.approx(CONFIG.min_proven_r)
    assert SignalExitConfig().min_scale_favorable_r == pytest.approx(CONFIG.min_proven_r)
    assert CONFIG.trail_proof_r < CONFIG.min_proven_r


def test_the_trail_bar_may_never_be_stricter_than_the_shared_one() -> None:
    """역전 금지: 보호(리스크 감소)가 불타기(리스크 증가)보다 늦게 열리는 구성은 부팅에서 거부."""
    PayoffConfig(trail_proof_r=0.5)  # 동률은 허용(= 분리 이전 거동)
    with pytest.raises(ValueError):
        PayoffConfig(trail_proof_r=0.51)


# ── U15: 비용 하한은 본절선 위에서 구속을 멈춘다 (2026-09-14 원장 추적) ──────────────────────
#
# 비용 하한의 헌장은 "제 나갈 값도 못 하는 스톱은 스톱이 아니다"이고, 그 근거가 된 07-22 실사고는
# **진입 대비** −0.032% 로 짓눌린 스톱이었다 — 즉 ENTRY 기준 속성이다. 그런데 하한은 ``mark - stop``
# 으로 재므로 유리한 이동폭 전체를 시험에 얹어, 스톱이 자기 나갈 값을 이미 버는 지점까지 계속 구속한다.
# 실측(U15 audit §2, n=79): 비용 하한만으로 중앙 1.04R(p75 1.37R), 79건 중 41건이 자기 리스크 단위보다
# 넓다 → give-back 패자 18건 중 16건이 본절 도달 산술적 불가. 본절선을 넘은 스톱은 정의상 제 나갈 값을
# 벌므로 그 지점부터는 **변동성 하한만** 구속한다.

_GIVEBACK_ENTRY = 66_500.0  # mark 66,600 대비 +100 = 비용 하한(242)보다 훨씬 작은 유리 이동


def _giveback_frame(current_stop):
    return _Frame(Side.LONG, current_stop, mark=MARK, entry=_GIVEBACK_ENTRY)


def test_giveback_repro_the_cost_floor_made_breakeven_unreachable() -> None:
    """국면 재현: 비용 하한(242)이 유리 이동(100)보다 넓어 최선의 스톱도 진입 아래였다."""
    from auto_trade.position.payoff import net_breakeven_price

    cost_floor = MARK * CONFIG.round_trip_cost() * CONFIG.min_stop_fee_mult
    net_be = net_breakeven_price(Side.LONG, _GIVEBACK_ENTRY, CONFIG)
    assert cost_floor > (MARK - _GIVEBACK_ENTRY), "하한이 유리 이동보다 넓다 = 잠금 불가 국면"
    assert MARK - cost_floor < net_be, "비용 하한만 따르면 최선의 스톱조차 본절 아래"


def test_a_self_financing_candidate_reaches_breakeven_and_stops_there() -> None:
    """수리: 후보가 본절선을 넘으면 비용 하한이 그것을 손실권으로 되밀지 못한다 — 딱 본절까지."""
    from auto_trade.position.payoff import net_breakeven_price

    net_be = net_breakeven_price(Side.LONG, _GIVEBACK_ENTRY, CONFIG)
    candidate = net_be + 5.0  # 구조가 만들어 준, 본절을 넘긴 후보
    cost_floor = MARK * CONFIG.round_trip_cost() * CONFIG.min_stop_fee_mult
    assert MARK - cost_floor < net_be, "구 거동이었다면 손실권으로 클램프되던 국면"

    floored = noise_floored_stop(
        _giveback_frame(66_300.0), _candles(), CONFIG, candidate, PROVEN
    )

    assert floored == pytest.approx(net_be), "완화는 본절선까지이고 그 너머로 가지 않는다"
    assert MARK - floored >= _ATR * CONFIG.min_stop_atr_mult, "변동성 밴드는 여전히 구속"


def test_a_losing_candidate_still_takes_the_full_floor() -> None:
    """07-22 실사고 분기는 그대로: 본절 아래 후보는 전체 하한 밖으로 도로 밀린다."""
    from auto_trade.position.payoff import net_breakeven_price

    net_be = net_breakeven_price(Side.LONG, _GIVEBACK_ENTRY, CONFIG)
    crushed = MARK - 100.0  # 노이즈 안쪽이면서 본절 아래인 압착 스톱
    assert crushed < net_be

    floored = noise_floored_stop(
        _giveback_frame(66_300.0), _candles(), CONFIG, crushed, PROVEN
    )

    cost_floor = MARK * CONFIG.round_trip_cost() * CONFIG.min_stop_fee_mult
    assert floored == pytest.approx(MARK - cost_floor), "수수료 안쪽 스톱은 여전히 불가"
    assert floored < crushed, "마크에서 **멀어지는** 방향으로만 교정된다"


def test_the_relaxation_needs_a_real_volatility_measure() -> None:
    """FAIL-SAFE: ATR 을 못 재면(하한 0) 비용 하한을 놓지 않는다 — 노이즈 척도 없이 완화 금지."""
    from auto_trade.position.payoff import net_breakeven_price

    net_be = net_breakeven_price(Side.LONG, _GIVEBACK_ENTRY, CONFIG)
    candidate = net_be + 5.0
    flat = _candles(true_range=0.0)  # ATR 판정 불가 → atr_floor 0.0

    floored = noise_floored_stop(_giveback_frame(66_300.0), flat, CONFIG, candidate, PROVEN)

    cost_floor = MARK * CONFIG.round_trip_cost() * CONFIG.min_stop_fee_mult
    assert floored == pytest.approx(MARK - cost_floor)


def test_the_relaxation_can_never_glue_the_stop_to_the_mark() -> None:
    """07-22 교훈의 나머지 절반: 본절선이 마크 코앞이어도 변동성 밴드가 스톱을 떼어놓는다."""
    from auto_trade.position.payoff import net_breakeven_price

    near_entry = MARK - 2.0  # 본절선이 마크에서 2~3 포인트 — ATR 하한(5.0) 안쪽
    net_be = net_breakeven_price(Side.LONG, near_entry, CONFIG)
    atr_floor = _ATR * CONFIG.min_stop_atr_mult
    assert MARK - net_be < atr_floor, "본절선이 노이즈 밴드 안에 있는 국면"

    floored = noise_floored_stop(
        _Frame(Side.LONG, None, mark=MARK, entry=near_entry),
        _candles(),
        CONFIG,
        net_be + 1.0,
        PROVEN,
    )

    assert floored is not None
    assert MARK - floored >= atr_floor, "어떤 경우에도 마크에 붙지 않는다"


def test_the_relaxation_never_loosens_and_never_retreats() -> None:
    """불변식 2개: 완화된 클램프는 전체 클램프보다 **타이트**하고, no-retreat 은 그대로다."""
    from auto_trade.position.payoff import net_breakeven_price
    from auto_trade.position.stops import apply_stop_update

    net_be = net_breakeven_price(Side.LONG, _GIVEBACK_ENTRY, CONFIG)
    candidate = net_be + 5.0
    cost_floor = MARK * CONFIG.round_trip_cost() * CONFIG.min_stop_fee_mult

    relaxed = noise_floored_stop(
        _giveback_frame(66_300.0), _candles(), CONFIG, candidate, PROVEN
    )
    assert relaxed >= MARK - cost_floor, "완화는 보호 방향으로만(롱=더 높은 스톱)"

    # 이미 더 타이트한 스톱이 있으면 abstain — 완화가 스톱을 되돌리지 못한다.
    assert (
        noise_floored_stop(
            _giveback_frame(candidate + 10.0), _candles(), CONFIG, candidate, PROVEN
        )
        is None
    )
    # CAS 깔때기도 같은 답: 후퇴는 no_improvement 로 거절.
    outcome = apply_stop_update(
        Side.LONG,
        current_stop=candidate + 10.0,
        proposed_stop=candidate,
        position_version=1,
        expected_position_version=1,
    )
    assert outcome.accepted is False and outcome.reason == "no_improvement"


def test_the_earned_progress_gate_is_untouched_by_the_relaxation() -> None:
    """완화는 '어느 하한이 구속하나'만 바꾼다 — 아직 증명 못 한 포지션은 여전히 below_proof."""
    from auto_trade.position.payoff import (
        STOP_ABSTAIN_BELOW_PROOF,
        net_breakeven_price,
        noise_floored_stop_outcome,
    )

    net_be = net_breakeven_price(Side.LONG, _GIVEBACK_ENTRY, CONFIG)
    outcome = noise_floored_stop_outcome(
        _giveback_frame(66_300.0), _candles(), CONFIG, net_be + 5.0, UNPROVEN
    )
    assert outcome.stop is None and outcome.reason == STOP_ABSTAIN_BELOW_PROOF


def test_noise_floor_distance_value_is_unchanged_for_every_other_consumer() -> None:
    """계약 보존: 하한 **값**은 손대지 않았다(charter.floor_r·levels·scaling_cap 이 읽는 그것)."""
    cost_floor = MARK * CONFIG.round_trip_cost() * CONFIG.min_stop_fee_mult
    atr_floor = _ATR * CONFIG.min_stop_atr_mult
    assert noise_floor_distance(MARK, _candles(), CONFIG) == pytest.approx(
        max(cost_floor, atr_floor)
    )
    big_atr = _candles(true_range=MARK * 0.02)
    assert noise_floor_distance(MARK, big_atr, CONFIG) == pytest.approx(
        MARK * 0.02 * CONFIG.min_stop_atr_mult
    )
