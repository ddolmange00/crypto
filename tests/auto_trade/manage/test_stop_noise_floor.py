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

from auto_trade.manage.payoff import (
    PayoffConfig,
    noise_floor_distance,
    noise_floored_stop,
)
from auto_trade.observe.models import CandleBar
from auto_trade.strategy.models import Side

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
    def __init__(self, side: Side, current_stop: Optional[float], entry_price: float) -> None:
        self.side = side
        self.current_stop = current_stop
        self.entry_price = entry_price
        self.open_quantity = 1.0
        self.position_version = 1


class _Frame:
    """진전 게이트를 통과한 상태가 기본값 — 하한(클램프) 자체를 검사하는 테스트를 위해.

    ``earned=False`` 면 진입 직후(진전 0) 상태가 되어 진전 게이트를 검사한다.
    """

    def __init__(
        self,
        side: Side,
        current_stop: Optional[float],
        *,
        earned: bool = True,
        mark: float = MARK,
    ) -> None:
        # 유리한 방향으로 넉넉히 움직인 진입가(진전 = 10 노이즈 단위) vs 방금 진입(진전 0).
        moved = _WON_PROGRESS if earned else 0.0
        entry = mark - moved if side is Side.LONG else mark + moved
        self.position = _Position(side, current_stop, entry)
        self.mark_price = mark


def _floor() -> float:
    return noise_floor_distance(MARK, _candles(), CONFIG)


def test_fee_floor_binds_when_volatility_is_tiny() -> None:
    """실사고 국면: ATR 이 아주 작아도 수수료 하한이 스톱을 밀어낸다."""
    fee_floor = MARK * CONFIG.round_trip_fee_fraction * CONFIG.min_stop_fee_mult
    assert _floor() == pytest.approx(fee_floor)
    # 수수료 하한은 mark 의 0.24% — 실사고의 0.032% 스톱보다 7배 이상 넓다.
    assert fee_floor / MARK == pytest.approx(0.0024)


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

    floored = noise_floored_stop(frame, _candles(), CONFIG, inside)

    assert floored is not None
    distance = abs(MARK - floored)
    assert distance == pytest.approx(_floor())
    assert distance > abs(MARK - inside)  # 원래 후보보다 반드시 멀어진다


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
def test_candidate_outside_the_band_passes_through_untouched(side: Side) -> None:
    """하한은 최소치일 뿐 — 이미 충분히 넓은 정상 트레일은 건드리지 않는다."""
    outside = MARK * (1 - 0.01) if side is Side.LONG else MARK * (1 + 0.01)
    frame = _Frame(side, current_stop=None)

    assert noise_floored_stop(frame, _candles(), CONFIG, outside) == pytest.approx(outside)


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
def test_the_floor_becomes_a_condition_based_grace(side: Side) -> None:
    """대표님 지시(2026-07-21)의 구현: 가격이 안 움직였으면 넓은 진입 스톱이 **그대로 유지**된다.

    진입 스톱이 1% 인데 트레일이 0.03% 를 제안하면, 하한 클램프 후에도 0.24% 라 1% 스톱을 개선하지
    못한다 → abstain. 타이머가 아니라 가격·변동성 조건이 유예를 만든다.
    """
    entry_stop = MARK * (1 - 0.01) if side is Side.LONG else MARK * (1 + 0.01)
    greedy = MARK * (1 - 0.0003) if side is Side.LONG else MARK * (1 + 0.0003)
    frame = _Frame(side, current_stop=entry_stop, earned=False)

    assert noise_floored_stop(frame, _candles(), CONFIG, greedy) is None


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
def test_a_genuine_move_still_tightens(side: Side) -> None:
    """유예가 마비가 되면 안 된다 — 가격이 실제로 유리하게 가면 스톱은 정상적으로 조여진다."""
    entry_stop = MARK * (1 - 0.01) if side is Side.LONG else MARK * (1 + 0.01)
    earned = MARK * (1 - 0.005) if side is Side.LONG else MARK * (1 + 0.005)
    frame = _Frame(side, current_stop=entry_stop)

    tightened = noise_floored_stop(frame, _candles(), CONFIG, earned)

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

    assert noise_floored_stop(frame, _candles(), CONFIG, inside) is None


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

    frame = _Frame(Side.LONG, current_stop=entry_stop, mark=mark)
    frame.position.entry_price = entry

    assert noise_floored_stop(frame, _candles(), CONFIG, incident_stop) is None


def test_missing_atr_falls_back_to_the_fee_floor() -> None:
    """ATR 을 못 구해도(캔들 갭) 수수료 하한은 언제나 성립 — 보호를 얼려버리지 않는다.

    수수료 하한만으로도 실사고(수수료 위반)는 잡힌다. ATR 항은 있으면 더해지는 보너스일 뿐이고,
    캔들 일시 갭에 전 스톱 이동을 마비시키는 fail-closed 는 그 자체가 보호 박탈이다.
    """
    fee_only = noise_floor_distance(MARK, [], CONFIG)
    assert fee_only == pytest.approx(MARK * CONFIG.round_trip_fee_fraction * CONFIG.min_stop_fee_mult)
    # 캔들이 없어도 넉넉히 넓은 후보(1%, 진전 게이트 통과)는 정상 통과한다.
    frame = _Frame(Side.LONG, current_stop=None)
    assert noise_floored_stop(frame, [], CONFIG, MARK * 0.99) == pytest.approx(MARK * 0.99)


def test_invalid_mark_returns_none() -> None:
    assert noise_floor_distance(0.0, _candles(), CONFIG) is None
    assert noise_floor_distance(float("nan"), _candles(), CONFIG) is None


def test_none_candidate_stays_none() -> None:
    frame = _Frame(Side.LONG, current_stop=None)
    assert noise_floored_stop(frame, _candles(), CONFIG, None) is None


@pytest.mark.parametrize(
    "field", ["min_stop_atr_mult", "min_stop_fee_mult", "round_trip_fee_fraction"]
)
@pytest.mark.parametrize("bad", [0.0, -1.0, float("nan"), True])
def test_config_rejects_a_malformed_floor(field: str, bad) -> None:
    """하한을 0/음수/NaN 으로 설정해 무력화할 수 없다 — fail-closed 구성."""
    with pytest.raises(ValueError):
        PayoffConfig(**{field: bad})
