"""왕복 집행 비용의 **정확식** — 다리마다 자기 요율·자기 명목가 (S03 교정 2차, 2026-09-08).

## 왜 층 밖(top-level)에 있나

이 계약을 읽어야 하는 층이 **둘**이다: 04 목표 선택·검증(``scenario.geometry_primitives.
structural_target`` · ``scenario.geometry``)과 06/07 승인·체결(``risk.economic_geometry``).
그런데 ``scenario -> risk`` import 는 실제로 순환이다(``auto_trade.risk.__init__`` →
``risk.engine`` → ``entry.idempotency`` → ``entry.models`` → ``scenario.models`` — 2026-09-08
실측 ``ImportError: partially initialized module``). 그래서 **어느 층도 아닌 자리**에 값 계약만
둔다: 이 모듈은 ``strategy.models.Side`` 외에 아무것도 import 하지 않으므로 04 도 06 도
같은 함수를 부르고, 두 층이 다른 산술로 같은 거래를 재는 이원화가 구조적으로 불가능하다.

## 정확식 (합산 φ 폐기 — Codex REFUTE R2 항목 2·3)

섀도우 체결(``execute.shadow``)은 다리마다 **지연 슬리피지 λ 를 가격에** 적용한 뒤 그 체결
명목가에 **수수료 f** 를 문다. 즉 두 비용은 더해지는 것이 아니라 **곱해진다**. 첫 판은
``φ = f + λ`` 로 합산하고 ``net = (1−φ)T − (1+φ)e`` 를 썼는데, 그것은 곱항
``f·λ`` 를 버린 근사이고 **체결 후**에는 진입 λ 를 한 번 더 청구하는 오류였다(진입가에 이미
실현돼 있다).

    LONG  : net = (1 − f)(1 − λ_out)·T − (1 + f)(1 + λ_in)·e
    SHORT : net = (1 − f)(1 − λ_in)·e − (1 + f)(1 + λ_out)·T

``entry_latency_realized`` 는 λ_in 을 0 으로 만든다 — 체결 후 재검(07)의 좌표에서는 진입
지연이 **이미 체결가 e_f 안에 있으므로** 다시 물리면 같은 비용을 두 번 계상한다.

Codex 반례(기본 요율 f=0.0005 · λ=0.0001, 체결 후):

* LONG  e_f 100.01 · T 100.125 → 합산식 **−0.005081**(거부) · 정확식 **+0.004925006**(통과)
* SHORT e_f 99.99  · T 99.875  → 합산식 **−0.004919**(거부) · 정확식 **+0.005075006**(통과)

## 방향은 대칭이 아니다

같은 수익률이라도 LONG 과 SHORT 의 손익분기 수익률은 다르다 — LONG 은 비싼 쪽(진입)이
분모이고 SHORT 은 그 반대다. 그래서 :func:`min_cost_recovery_reward_fraction` 은 **방향을
받는다**. 첫 판은 LONG 식 ``2φ/(1−φ)`` 하나를 SHORT 에도 적용해, 06 이 순보상 +0.000072 로
통과시키는 SHORT(진입 100 · 목표 99.88)를 04 가 ``target_inside_cost_floor`` 로 죽였다.

**미반영(정직):** funding · 부분청산 비중 · 청산(강제) 비용은 여기 없다. 펀딩은 엣지 LCB
(``scenario.edge.EdgeEstimate.funding_r``)가 따로 소유한다.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from auto_trade.strategy.models import Side


@dataclass(frozen=True)
class RoundTripCostRates:
    """한 거래가 무는 다리별 요율 (무차원 fraction).

    * ``fee_leg_fraction`` — 다리당 수수료(taker). 왕복 수수료의 절반.
    * ``latency_leg_fraction`` — 다리당 지연 슬리피지. 섀도우가 **양 다리 모두**에 청구한다.
    * ``entry_latency_realized`` — 진입 지연이 이미 좌표(체결가)에 실현됐는가. 계획 시점은
      ``False``(양 다리 λ), 체결 후 재검은 ``True``(청산 다리 λ 만).
    """

    fee_leg_fraction: float
    latency_leg_fraction: float
    entry_latency_realized: bool = False

    def __post_init__(self) -> None:
        for name in ("fee_leg_fraction", "latency_leg_fraction"):
            value = getattr(self, name)
            if isinstance(value, bool) or not math.isfinite(value) or not 0 <= value < 1:
                # 음수면 비용이 **수익**이 되어 손익분기선을 조용히 낮춘다.
                raise ValueError(f"{name} must be finite and within [0, 1)")
        if not isinstance(self.entry_latency_realized, bool):
            raise ValueError("entry_latency_realized must be a bool")

    @classmethod
    def from_round_trip(
        cls,
        *,
        round_trip_fee_fraction: float,
        latency_leg_fraction: float,
        entry_latency_realized: bool = False,
    ) -> "RoundTripCostRates":
        """왕복 수수료(양 다리 합)와 다리당 지연에서 조립한다 — 소비자가 쥔 형태 그대로.

        ``RiskLimits.round_trip_fee_fraction`` · ``StructuralTargetPolicy.round_trip_fee_fraction``
        이 둘 다 "양 다리 합"이므로 절반이 다리당 요율이다.
        """
        if (
            isinstance(round_trip_fee_fraction, bool)
            or not math.isfinite(round_trip_fee_fraction)
            or not 0 <= round_trip_fee_fraction < 2
        ):
            raise ValueError("round_trip_fee_fraction must be finite and within [0, 2)")
        return cls(
            fee_leg_fraction=round_trip_fee_fraction / 2.0,
            latency_leg_fraction=latency_leg_fraction,
            entry_latency_realized=entry_latency_realized,
        )

    @property
    def entry_latency_leg_fraction(self) -> float:
        """진입 다리가 **아직** 물지 않은 지연(실현됐으면 0)."""
        return 0.0 if self.entry_latency_realized else self.latency_leg_fraction

    @property
    def entry_multiplier(self) -> float:
        """진입 다리의 현금 배수 — LONG 은 지불측(> 1), SHORT 은 수취측(< 1)에서 쓴다."""
        return (1.0 + self.fee_leg_fraction) * (1.0 + self.entry_latency_leg_fraction)

    @property
    def entry_credit_multiplier(self) -> float:
        """SHORT 진입(매도)이 실제로 받는 배수."""
        return (1.0 - self.fee_leg_fraction) * (1.0 - self.entry_latency_leg_fraction)

    @property
    def exit_multiplier(self) -> float:
        """청산 다리(매수)의 지불 배수 — SHORT 청산."""
        return (1.0 + self.fee_leg_fraction) * (1.0 + self.latency_leg_fraction)

    @property
    def exit_credit_multiplier(self) -> float:
        """청산 다리(매도)가 실제로 받는 배수 — LONG 청산."""
        return (1.0 - self.fee_leg_fraction) * (1.0 - self.latency_leg_fraction)


def _price(value: float, name: str) -> float:
    if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be finite and positive")
    return float(value)


def entry_leg_cost_quote(
    *, side: Side, entry_price: float, rates: RoundTripCostRates
) -> float:
    """진입 다리가 자기 명목가에 무는 비용(quote) — 아직 실현되지 않은 부분만."""
    price = _price(entry_price, "entry_price")
    if side is Side.LONG:
        return price * (rates.entry_multiplier - 1.0)
    return price * (1.0 - rates.entry_credit_multiplier)


def exit_leg_cost_quote(
    *, side: Side, exit_price: float, rates: RoundTripCostRates
) -> float:
    """청산 다리가 **자기** 명목가에 무는 비용(quote). 진입 명목가로 근사하지 않는다."""
    price = _price(exit_price, "exit_price")
    if side is Side.LONG:
        return price * (1.0 - rates.exit_credit_multiplier)
    return price * (rates.exit_multiplier - 1.0)


def round_trip_cost_quote(
    *,
    side: Side,
    entry_price: float,
    exit_price: Optional[float],
    rates: RoundTripCostRates,
) -> float:
    """왕복 비용(quote) = 진입 다리 비용 + 청산 다리 비용.

    ``exit_price`` 가 ``None`` 이면 청산 명목가를 모르므로 진입 명목가로 근사한다(기록값 전용 —
    배제 조건은 목표가 있을 때만 성립한다).
    """
    entry_cost = entry_leg_cost_quote(side=side, entry_price=entry_price, rates=rates)
    exit_cost = exit_leg_cost_quote(
        side=side,
        exit_price=entry_price if exit_price is None else exit_price,
        rates=rates,
    )
    return entry_cost + exit_cost


def net_reward_quote(
    *,
    side: Side,
    entry_price: float,
    target_price: float,
    rates: RoundTripCostRates,
) -> float:
    """비용을 뺀 순보상(quote). ``> 0`` 이 이 거래의 **유일한 산술적 필요조건**이다.

    LONG ``(1−f)(1−λ_out)T − (1+f)(1+λ_in)e`` · SHORT ``(1−f)(1−λ_in)e − (1+f)(1+λ_out)T``.
    """
    entry = _price(entry_price, "entry_price")
    target = _price(target_price, "target_price")
    if side is Side.LONG:
        return target * rates.exit_credit_multiplier - entry * rates.entry_multiplier
    return entry * rates.entry_credit_multiplier - target * rates.exit_multiplier


def min_cost_recovery_reward_fraction(
    *, side: Side, rates: RoundTripCostRates
) -> float:
    """목표가 왕복 비용을 정확히 갚는 **수익률 하한**(진입가 대비 분수, 방향별).

    :func:`net_reward_quote` ``> 0`` 을 ``(보상 거리)/진입가`` 로 푼 것과 **같은 부등식**이다 —
    이 값이 04 의 거부·선택 하한이고 06 의 배제 조건이 같은 산술을 쓴다.

    * LONG : ``T/e > entry_mult / exit_credit_mult`` → 하한 ``entry_mult/exit_credit_mult − 1``
    * SHORT: ``T/e < entry_credit_mult / exit_mult`` → 하한 ``1 − entry_credit_mult/exit_mult``

    합산 근사(``2φ/(1∓φ)``)는 곱항을 버린 값이라 여기서 쓰지 않는다.
    """
    if side is Side.LONG:
        return rates.entry_multiplier / rates.exit_credit_multiplier - 1.0
    return 1.0 - rates.entry_credit_multiplier / rates.exit_multiplier


__all__ = [
    "RoundTripCostRates",
    "entry_leg_cost_quote",
    "exit_leg_cost_quote",
    "min_cost_recovery_reward_fraction",
    "net_reward_quote",
    "round_trip_cost_quote",
]
