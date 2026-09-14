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
from typing import Optional, Tuple

from auto_trade.strategies.models import Side


@dataclass(frozen=True)
class RoundTripCostRates:
    """한 거래가 무는 다리별 요율 (무차원 fraction).

    * ``fee_leg_fraction`` — 다리당 수수료(taker). 왕복 수수료의 절반.
    * ``latency_leg_fraction`` — 다리당 지연 슬리피지. 섀도우가 **양 다리 모두**에 청구한다.
    * ``entry_latency_realized`` — 진입 지연이 이미 좌표(체결가)에 실현됐는가. 계획 시점은
      ``False``(양 다리 λ), 체결 후 재검은 ``True``(청산 다리 λ 만).
    * ``entry_fee_leg_fraction`` — **진입 다리만의** 수수료 요율(S12 경로 인지 축).
      ``None`` = 진입도 ``fee_leg_fraction``(taker) = 종전과 byte-identical. maker 로 안착한
      진입은 이 자리에 maker 요율이 들어온다. **청산 다리는 언제나** ``fee_leg_fraction``
      이다 — 보호 STOP/TP 는 시장가 taker 이므로 경로가 갈리지 않는다.
    """

    fee_leg_fraction: float
    latency_leg_fraction: float
    entry_latency_realized: bool = False
    entry_fee_leg_fraction: Optional[float] = None

    def __post_init__(self) -> None:
        for name in ("fee_leg_fraction", "latency_leg_fraction"):
            value = getattr(self, name)
            if isinstance(value, bool) or not math.isfinite(value) or not 0 <= value < 1:
                # 음수면 비용이 **수익**이 되어 손익분기선을 조용히 낮춘다.
                raise ValueError(f"{name} must be finite and within [0, 1)")
        if not isinstance(self.entry_latency_realized, bool):
            raise ValueError("entry_latency_realized must be a bool")
        entry_fee = self.entry_fee_leg_fraction
        if entry_fee is not None and (
            isinstance(entry_fee, bool)
            or not math.isfinite(entry_fee)
            or not 0 <= entry_fee < 1
        ):
            raise ValueError("entry_fee_leg_fraction must be finite and within [0, 1)")

    @classmethod
    def from_round_trip(
        cls,
        *,
        round_trip_fee_fraction: float,
        latency_leg_fraction: float,
        entry_latency_realized: bool = False,
        entry_fee_leg_fraction: Optional[float] = None,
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
            entry_fee_leg_fraction=entry_fee_leg_fraction,
        )

    def as_maker_entry(self, maker_fee_leg_fraction: float) -> "RoundTripCostRates":
        """같은 거래를 **maker 로 안착한 진입**의 요율로 다시 읽는다 (S12).

        두 가지가 동시에 바뀐다: 진입 수수료가 maker 요율이 되고, 진입 지연 λ 가 사라진다
        (``entry_latency_realized=True``) — resting 지정가는 **선언된 가격에서만** 체결되므로
        "결정→집행 사이의 불리한 mid 이동"이라는 λ 의 정의가 성립하지 않는다(섀도우도 maker
        체결에는 λ 를 청구하지 않는다: ``app/entry_execution._record_passive_delta`` 는 전량
        ``limit_price`` 로 기록한다). 청산 다리는 손대지 않는다.
        """
        return RoundTripCostRates(
            fee_leg_fraction=self.fee_leg_fraction,
            latency_leg_fraction=self.latency_leg_fraction,
            entry_latency_realized=True,
            entry_fee_leg_fraction=maker_fee_leg_fraction,
        )

    @property
    def entry_fee_leg_rate(self) -> float:
        """진입 다리가 실제로 무는 수수료 요율 (미선언이면 청산과 같은 taker 요율)."""
        return (
            self.fee_leg_fraction
            if self.entry_fee_leg_fraction is None
            else self.entry_fee_leg_fraction
        )

    @property
    def entry_latency_leg_fraction(self) -> float:
        """진입 다리가 **아직** 물지 않은 지연(실현됐으면 0)."""
        return 0.0 if self.entry_latency_realized else self.latency_leg_fraction

    @property
    def entry_multiplier(self) -> float:
        """진입 다리의 현금 배수 — LONG 은 지불측(> 1), SHORT 은 수취측(< 1)에서 쓴다."""
        return (1.0 + self.entry_fee_leg_rate) * (1.0 + self.entry_latency_leg_fraction)

    @property
    def entry_credit_multiplier(self) -> float:
        """SHORT 진입(매도)이 실제로 받는 배수."""
        return (1.0 - self.entry_fee_leg_rate) * (1.0 - self.entry_latency_leg_fraction)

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


# ── S12: 진입 다리의 maker/taker 총비용 비교 ────────────────────────────────────────────
#
# 새 MODEL 표본은 모든 비용을 결정 mid로 정규화한다. legacy 표본만 limit 기준
# wait 상한 대용치를 유지한다. 두 계약의 cohort는 생산/저장 소비자가 분리해야 한다.
#
#     E[cost_taker] = (반대편 터치 − mid) + 진입다리 수수료·지연 + book-walk 임팩트
#     E[cost_maker] = p·[(limit − mid) + maker 수수료 + 역선택] + (1 − p)·[E[cost_taker] + 대기손실]
#
# 정리하면 passive 는 ``p·(절감 − 역선택) > (1 − p)·대기손실`` 일 때만 싸다.
#
# **미측정 항의 방향은 언제나 maker 에 불리하다**(설계 요구): maker 쪽 세 항(체결확률 p ·
# 역선택 · 대기손실)은 원장 실측이 없으면 통째로 ``None`` 이고, 그때 이 비교는 판정을 내지
# 않는다(``passive_is_cheaper=False``) — 데이터가 없으면 현행 taker 가 유지되고, 표본이
# 쌓이면 같은 코드가 자동으로 maker 를 연다. taker 쪽 임팩트가 없으면 0 으로 두는데 그것도
# 같은 방향이다(taker 를 싸게 보이게 = maker 에 불리).

_BPS_PER_UNIT: float = 10_000.0


@dataclass(frozen=True)
class PassiveEntrySample:
    """진입 비용 표본 한 건. 실행 사실과 MODEL 대안을 혼동하지 않는 값 계약.

    ``execute.passive_measurement`` 생산분은 실제 tape/book을 X7/X6로 평가한 **MODEL**
    이며 주문·수익·edge calibration 표본이 아니다. context/model/provenance는 그 측정
    spec과 durable census가 소유한다. 소비자는 같은 계약만 집계해야 한다.
    새 세 필드가 모두 None이면 legacy: limit 기준 wait 상한 대용치를 명시 유지한다.
    하나라도 선언되면 정규화 계약이며 누락 필드를 legacy 계산으로 대체하지 않는다.

    * ``requested_quantity`` / ``filled_quantity`` — 체결확률의 분모·분자(수량 가중).
      유한한 숫자이며 ``requested > 0``, ``0 <= filled <= requested`` 이어야 한다.
      위반하면 생성 시 ``ValueError`` 이며, 초과체결·음수·비유한 수량을 clamp 하지 않는다.
    * ``worst_markout_bps`` — 체결 이후 관측된 worst-adverse markout(부호: 음수 = 불리).
      ``execute.queue_model.advance_passive_fill`` 이 체결분에 대해서만 채운다(미체결은
      ``None``) → 역선택은 실제 체결량으로 가중한다. 양의 체결량마다 유한한 관측이 필요하다.
    * ``limit_price`` — 우리가 기다린 가격.
    * ``fallback_taker_price`` — legacy 체결가 또는 MODEL 잔량 X6 VWAP(없으면 ``None``).
      대기손실은 잔량 ``requested - filled`` 로 가중하며, 양의 잔량마다 유한한 관측이 필요하다.
      어느 주문이든 필요한 비용이 없거나 비유한이면 전체 통계는 미측정이다. 노출이 0 인
      비용 필드는 무시한다(전량체결의 wait · 전량미체결의 역선택).
    """

    client_order_id: str
    side: Side
    requested_quantity: float
    filled_quantity: float
    limit_price: float
    worst_markout_bps: Optional[float]
    fallback_taker_price: Optional[float]
    decision_mid_price: Optional[float] = None
    initial_taker_price: Optional[float] = None
    taker_fee_rate: Optional[float] = None

    def __post_init__(self) -> None:
        for name in ("requested_quantity", "filled_quantity"):
            value = getattr(self, name)
            try:
                valid = (
                    not isinstance(value, bool)
                    and isinstance(value, (int, float))
                    and math.isfinite(value)
                    and value >= 0
                )
            except OverflowError:
                valid = False
            if not valid:
                raise ValueError(f"{name} must be finite and non-negative")
        if self.requested_quantity <= 0:
            raise ValueError("requested_quantity must be positive")
        if self.filled_quantity > self.requested_quantity:
            raise ValueError("filled_quantity must not exceed requested_quantity")

    @property
    def cost_basis(self) -> str:
        """Unit contract only; MODEL provenance/context live on the originating spec."""
        return (
            "legacy_limit_upper_proxy"
            if all(value is None for value in (
                self.decision_mid_price, self.initial_taker_price, self.taker_fee_rate
            ))
            else "decision_mid_incremental"
        )

    @property
    def adverse_selection_bps(self) -> Optional[float]:
        """Positive adverse cost; X7 limit-bps converted to decision-mid bps for MODEL."""
        if self.filled_quantity == 0:
            return None
        markout = self.worst_markout_bps
        if not _finite_sample_number(markout):
            return None
        adverse = max(0.0, -markout)
        if self.cost_basis != "legacy_limit_upper_proxy":
            if not all(_finite_sample_number(p, positive=True) for p in (
                self.limit_price, self.decision_mid_price
            )):
                return None
            adverse *= self.limit_price / self.decision_mid_price
        return adverse if math.isfinite(adverse) else None

    @property
    def realized_wait_loss_bps(self) -> Optional[float]:
        """Additional taker cost in decision-mid bps, or explicit legacy upper proxy.

        MODEL: max(0, sign*(fallback-initial) + fee*(fallback-initial))/mid*10000.
        Both VWAPs already include X6 latency; charge no latency a second time.
        The fallback book is captured at/after the deadline, so operational delay is included.

        정직 표기 — 이 값은 대기 중 가격 이탈분에 **폴백이 어차피 냈을 스프레드**를 포함한
        상한이다(결정 시점의 반대편 터치가 passive row 에 저장되지 않아 분리할 수 없다).
        비교식의 taker 항에 더하면 touch-to-limit 가격 이동이 중복될 수 있고, 이 값의 bps
        분모는 limit 인 반면 진입 다리 비교의 분모는 결정 시점 mid 이다. 따라서 정확히 같은
        기준의 추가 shortfall 이 아니라 maker 에 불리한 방향의 **상한 대용치**로 사용한다.
        잔량이 0 이거나 가격·계산 결과가 유효하지 않으면 ``None`` 이다.
        """
        if self.filled_quantity == self.requested_quantity:
            return None
        taker_price = self.fallback_taker_price
        if self.cost_basis != "legacy_limit_upper_proxy":
            if not all(_finite_sample_number(p, positive=True) for p in (
                taker_price, self.initial_taker_price, self.decision_mid_price
            )):
                return None
            if not _finite_sample_number(self.taker_fee_rate) or not 0 <= self.taker_fee_rate < 1:
                return None
            if not isinstance(self.side, Side):
                return None
            difference = taker_price - self.initial_taker_price
            signed = difference if self.side is Side.LONG else -difference
            loss = max(0.0, signed + self.taker_fee_rate * difference)
            loss = loss / self.decision_mid_price * _BPS_PER_UNIT
            return loss if math.isfinite(loss) else None
        for price in (self.limit_price, taker_price):
            if (
                isinstance(price, bool)
                or not isinstance(price, (int, float))
                or not math.isfinite(price)
                or price <= 0
            ):
                return None
        if self.side is Side.LONG:
            drift = taker_price - self.limit_price
        else:
            drift = self.limit_price - taker_price
        loss = max(0.0, drift) / self.limit_price * _BPS_PER_UNIT
        return loss if math.isfinite(loss) else None


def _finite_sample_number(value: object, *, positive: bool = False) -> bool:
    try:
        return (
            not isinstance(value, bool)
            and isinstance(value, (int, float))
            and math.isfinite(value)
            and (not positive or value > 0)
        )
    except OverflowError:
        return False


@dataclass(frozen=True)
class PassiveFillStatistics:
    """원장의 maker 항 3종에 대한 경험적 점추정 + 종결 주문 건수.

    p = 총체결량/총요청량, 역선택 = 체결량 가중 평균, wait = 잔량 가중 평균이다.
    생산자 ``learn.effective_n.passive_fill_statistics`` 는 모든 양의 노출에 필요한 비용을
    요구하며, 누락·비유한 관측을 0 으로 채우지 않는다. 노출이 전혀 없는 항만 비교식에서
    곱해지는 비중이 0 이므로 0 으로 표현한다(관측된 무비용이라는 뜻이 아니다).

    ``sample_count`` 는 유효 독립 표본 수가 아니다. 기존 최소 건수
    ``ceil(log2(1/alpha))`` 는 운영상 하한만 유지한 것으로, 종속 주문·부분체결·실수 비용에
    alpha 신뢰도나 독립성을 확립하지 못한다. 이 객체의 존재도 신뢰구간·통계적 보장을 뜻하지
    않는다. 생산자는 하한 미달이면 ``None`` 을 반환한다.

    비교식 경계 의미(T = taker 비용, M = 체결 시 maker 기본 비용):
    * p=0: 기대비용은 T+wait 이며 AS 는 무관하다. maker 가 엄격히 싸질 수 없고 wait=0 만 동률.
    * p=1: 기대비용은 M+AS 이며 wait 는 무관하다. wait 예산 ``None`` 은 잔량 제약이 없다는
      뜻이며 maker 가 싸다는 보장은 아니다.
    * p<1: ``net_edge = p*(T-M-AS)`` 에서 wait 예산은 ``max(0, net_edge/(1-p))``.
      net_edge<0 이면 wait=0 에도 maker 가 비싸다. net_edge=0 이면 wait=0 만 동률이다.
      예산 0 은 maker 선택 승인이 아니다. 판정에는 기대비용 비교가 필요하다.
    * 엄격한 이득은 ``passive_is_cheaper`` (<), 동률 포함은 ``passive_is_not_worse`` (<=).
      resolver 는 동률에서만 PASSIVE_PREFERRED 를 허용하고 ADAPTIVE 는 taker 를 유지한다.
      동률은 계산된 float 의 정확 비교이며 허용오차는 없다. 점추정의 반올림 때문에 수학적으로
      같은 비용이 계산 결과에서는 동률이 아닐 수 있다.
    """

    fill_probability: float
    adverse_selection_bps: float
    wait_loss_bps: float
    sample_count: int

    def __post_init__(self) -> None:
        if not math.isfinite(self.fill_probability) or not 0 <= self.fill_probability <= 1:
            raise ValueError("fill_probability must be in [0, 1]")
        for name in ("adverse_selection_bps", "wait_loss_bps"):
            value = getattr(self, name)
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and non-negative")
        if self.sample_count <= 0:
            raise ValueError("sample_count must be positive")


@dataclass(frozen=True)
class EntryExecutionCostComparison:
    """비교의 **전 항**과 판정 — durable census 가 이 값들로 재현된다."""

    taker_cost_bps: float
    maker_filled_cost_bps: float
    #: taker − maker(체결 시). 스프레드 포획 + 수수료 delta + 임팩트 + 지연.
    saving_bps: float
    #: 미측정 항이 있으면 ``None``.
    expected_maker_cost_bps: Optional[float]
    passive_is_cheaper: bool
    #: 이 비교가 여전히 passive 를 지지하는 **대기손실 한계**(bps). 미측정이면 ``None``.
    wait_loss_budget_bps: Optional[float]
    unmeasured_terms: Tuple[str, ...]
    #: 수락 시 고정할 단위수량당 quote 가격 거리 = budget_bps * 결정 시점 mid / 10_000.
    #: None = 미측정 또는 p=1(유한한 잔량 예산 없음). 이후 호가·통계로 재계산하지 않는다.
    wait_loss_budget_quote: Optional[float] = None

    @property
    def passive_is_not_worse(self) -> bool:
        """동률 허용 판정 — ``PASSIVE_PREFERRED`` 선언만 이 완화를 쓴다(설계 §④ tie-break)."""
        return (
            self.expected_maker_cost_bps is not None
            and self.expected_maker_cost_bps <= self.taker_cost_bps
        )

    @property
    def basis(self) -> Tuple[str, ...]:
        """census 용 항별 문자열 — 미측정은 값이 아니라 ``unmeasured`` 로 남는다."""
        rows = [
            f"taker_cost_bps={self.taker_cost_bps:.4f}",
            f"maker_filled_cost_bps={self.maker_filled_cost_bps:.4f}",
            f"saving_bps={self.saving_bps:.4f}",
            (
                "expected_maker_cost_bps=unmeasured"
                if self.expected_maker_cost_bps is None
                else f"expected_maker_cost_bps={self.expected_maker_cost_bps:.4f}"
            ),
            (
                "wait_loss_budget_bps=unmeasured"
                if self.wait_loss_budget_bps is None
                else f"wait_loss_budget_bps={self.wait_loss_budget_bps:.4f}"
            ),
        ]
        rows.extend(f"unmeasured:{name}" for name in self.unmeasured_terms)
        return tuple(rows)


def compare_entry_execution_cost(
    *,
    side: Side,
    bid_price: float,
    ask_price: float,
    limit_price: float,
    rates: RoundTripCostRates,
    maker_fee_leg_fraction: float,
    taker_impact_quote: Optional[float],
    statistics: Optional[PassiveFillStatistics],
) -> EntryExecutionCostComparison:
    """진입 다리의 maker vs taker **총비용**을 결정 시점 mid 기준으로 비교한다 (pure).

    ``rates`` 는 06/04 가 읽는 그 값 계약이고 진입 다리 요율만 경로별로 갈린다
    (:meth:`RoundTripCostRates.as_maker_entry`) — 두 층이 다른 산술로 같은 거래를 재는
    이원화가 구조적으로 불가능하다.

    ``taker_impact_quote`` = 04 feasibility 의 book-walk(touch→VWAP) 거리(quote). ``None``
    이면 임팩트 **미측정**이고 0 으로 둔다 — taker 를 싸게 보이게 하므로 maker 에 불리한
    쪽(요구된 보수 방향)이다.
    """
    mid = (bid_price + ask_price) / 2.0
    if not math.isfinite(mid) or mid <= 0:
        raise ValueError("mid price must be finite and positive")
    taker_price = ask_price if side is Side.LONG else bid_price
    taker_touch = (
        taker_price - mid if side is Side.LONG else mid - taker_price
    )
    maker_touch = limit_price - mid if side is Side.LONG else mid - limit_price
    impact = 0.0 if taker_impact_quote is None else max(0.0, float(taker_impact_quote))
    # X6 applies latency to the entire depth VWAP, then fees to that execution
    # notional. Charging them only on touch omits (or overstates for SHORT) the
    # impact cross-terms and can reverse a close maker/taker comparison.
    taker_vwap = taker_price + impact if side is Side.LONG else taker_price - impact
    maker_rates = rates.as_maker_entry(maker_fee_leg_fraction)
    taker_cost_quote = (
        taker_touch
        + entry_leg_cost_quote(side=side, entry_price=taker_vwap, rates=rates)
        + impact
    )
    maker_cost_quote = maker_touch + entry_leg_cost_quote(
        side=side, entry_price=limit_price, rates=maker_rates
    )
    taker_cost_bps = taker_cost_quote / mid * _BPS_PER_UNIT
    maker_cost_bps = maker_cost_quote / mid * _BPS_PER_UNIT
    saving_bps = taker_cost_bps - maker_cost_bps

    unmeasured: Tuple[str, ...] = ()
    if taker_impact_quote is None:
        unmeasured += ("taker_impact_quote",)
    if statistics is None:
        return EntryExecutionCostComparison(
            taker_cost_bps=taker_cost_bps,
            maker_filled_cost_bps=maker_cost_bps,
            saving_bps=saving_bps,
            expected_maker_cost_bps=None,
            passive_is_cheaper=False,
            wait_loss_budget_bps=None,
            unmeasured_terms=unmeasured
            + ("fill_probability", "adverse_selection_bps", "wait_loss_bps"),
        )
    p = statistics.fill_probability
    expected = p * (
        maker_cost_bps + statistics.adverse_selection_bps
    ) + (1.0 - p) * (taker_cost_bps + statistics.wait_loss_bps)
    net_edge = p * (saving_bps - statistics.adverse_selection_bps)
    # 무차별 한계: 이 이상 기다려서 잃으면 passive 를 고른 전제가 자기 산술로 반증된다.
    # p == 1 이면 폴백 자체가 관측된 적이 없다는 뜻이므로 한계는 없다(``None``).
    budget = None if p >= 1.0 else max(0.0, net_edge / (1.0 - p))
    return EntryExecutionCostComparison(
        taker_cost_bps=taker_cost_bps,
        maker_filled_cost_bps=maker_cost_bps,
        saving_bps=saving_bps,
        expected_maker_cost_bps=expected,
        passive_is_cheaper=expected < taker_cost_bps,
        wait_loss_budget_bps=budget,
        unmeasured_terms=unmeasured,
        wait_loss_budget_quote=None if budget is None else budget * (mid / _BPS_PER_UNIT),
    )


__all__ = [
    "EntryExecutionCostComparison",
    "PassiveEntrySample",
    "PassiveFillStatistics",
    "RoundTripCostRates",
    "compare_entry_execution_cost",
    "entry_leg_cost_quote",
    "exit_leg_cost_quote",
    "min_cost_recovery_reward_fraction",
    "net_reward_quote",
    "round_trip_cost_quote",
]
