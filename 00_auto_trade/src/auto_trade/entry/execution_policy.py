"""Entry tick execution resolver — 04 선언을 집행 계획으로 해석하는 05 pure 층 (maker E).

설계 SSOT(01_flow_V3/07_execute/MAKER_WIRING_DESIGN.md §④) 소유권 사슬:
04 는 *의미*만 선언(``EntryExecutionPreference``) → **05(이 모듈)가 entry tick 의 freshest
book·스프레드·잔여 TTL 로 maker/taker 를 해석** → 06 이 그 resolved plan 의 비용·capacity 를
승인(reservation TTL 포함) → 07 은 승인 payload 를 기계적으로 집행한다. 전략 ID 분기 금지 —
판정 입력은 선언·기하·시장 상태뿐이다(strategy_id 가 달라도 같은 입력이면 같은 결과).

순수함수 계약: I/O 없음, 시계·store 접근 없음 — 모든 입력은 호출자(entry tick)가 이미 손에
쥔 값이다. 그래서 결정론적이고 crash-resume 와 무관하다(계획은 승인 payload 에 digest 로
바인딩되어 durable 해진다 — execute/models 의 ``execution_route`` 축).

AGGRESSIVE_REQUIRED 는 **무조건 첫 분기에서 taker** 다: 기존 전 무기(로스터 전부 기본값)의
현행 거동이 이 한 줄로 byte-identical 하게 보존된다.

S12(2026-09-09) — 이 층은 더 이상 "조건이 맞으면 passive" 표가 아니다. 하드 거절을 통과한
뒤에는 **진입 다리의 총비용을 실제로 계산해** 더 싼 쪽을 고른다(``execution_costs.
compare_entry_execution_cost``). maker 쪽 항(체결확률·역선택·대기손실)은 원장 실측
(``learn.effective_n.passive_fill_statistics``)으로만 들어오고, 없으면 비교는 판정을 내지
않는다 — 미측정 = 현행 taker 유지. 무조건 maker-first 도, 전략 ID 분기도 여기 없다.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Optional, Tuple

from auto_trade.execution_costs import (
    EntryExecutionCostComparison,
    PassiveFillStatistics,
    RoundTripCostRates,
    compare_entry_execution_cost,
)
from auto_trade.scenario.models import EntryExecutionPreference, PriceBand
from auto_trade.strategy.models import Side

#: Passive resting 기본 예산(초) — engineering default (설계 SSOT §③ "passive max-wait").
#: 근거: entry tick 5s·collector poll 10s(설계 §② 기본) 기준 24 tick/12 poll 의 큐 체류 —
#: fade/touch 논지가 "밴드로 와야 유효"인 시간 척도(분 단위)를 담으면서 intent TTL(15분,
#: entry/idempotency._INTENT_FRESHNESS)의 1/7.5 라 resolver 의 잔여-TTL 게이트와 양립한다.
#: 실측 튜닝 대상(paper 성적으로 보정) — 다이얼 = ``execution.passive_max_wait_seconds``.
DEFAULT_PASSIVE_MAX_WAIT_SECONDS: float = 120.0
#: Passive 후보의 최소 스프레드(bps) 게이트 기본값 = 0.0(게이트 무발동). 근거: maker 절감은
#: (taker−maker 수수료 delta)+반스프레드로 **항상 양수**라 0-floor 가 경제적으로 정직한
#: 기본이다 — 근거 없는 임계 발명(0-A) 대신 무발동으로 두고 실측 후 올린다. 다이얼 =
#: ``execution.passive_min_spread_bps`` (bounds lower-EXCLUSIVE 라 파일로 0 재설정은 불가 —
#: 0 이 필요하면 키를 생략한다).
DEFAULT_PASSIVE_MIN_SPREAD_BPS: float = 0.0

_BPS_PER_UNIT: float = 10_000.0


class EntryExecutionRoute(str, Enum):
    """Resolved 집행 경로 — 승인 payload digest 에 바인딩되는 실행 의미 축.

    * ``TAKER`` — 현행 X6 단발 MARKET. 기본이자 폴백의 종착지.
    * ``PASSIVE_THEN_TAKER`` — post-only maker 로 안착(resting)했다가, 만료 시 fresh gate
      재검증을 통과하면 **같은 logical plan** 안에서 잔여를 taker 로 채운다(신규 client id·
      신규 reservation 금지 — 설계 §③ Taker fallback).
    """

    TAKER = "taker"
    PASSIVE_THEN_TAKER = "passive_then_taker"


@dataclass(frozen=True)
class PassiveExecutionCandidate:
    """Eligible passive alternative retained even when current cost evidence selects taker.

    This is measurement input only; it cannot authorize an order or change its route.
    """

    limit_price: float
    max_wait_seconds: float

    def __post_init__(self) -> None:
        for name in ("limit_price", "max_wait_seconds"):
            value = getattr(self, name)
            if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"passive candidate {name} must be finite and positive")


@dataclass(frozen=True)
class EntryExecutionPlan:
    """Resolver 의 산출 — 06 승인·07 집행이 소비하는 집행 계획.

    ``reasons`` 는 관측 전용(왜 이 경로인가)이며 digest 재료가 아니다 — digest 에 실리는
    실행 의미는 route·limit_price·post_only 로 승인 payload 가 이미 소유한다.
    """

    route: EntryExecutionRoute
    #: PASSIVE_THEN_TAKER 전용 post-only join 가격(entry band 내부 보장). TAKER 는 None.
    limit_price: Optional[float]
    #: PASSIVE_THEN_TAKER 전용 resting 예산(초). TAKER 는 None.
    max_wait_seconds: Optional[float]
    reasons: Tuple[str, ...]
    #: S12 총비용 비교의 **전 항**(미측정 표기 포함). 하드 거절(선언·호가 퇴화·TTL·스프레드
    #: 하한·post-only 교차)에서 끝난 계획은 비교 자체가 없었으므로 ``None`` 이다. 07 이 이 값을
    #: 승인 사실(``execution_order_facts.execution_cost_basis``)에 찍어 census 를 만든다.
    comparison: Optional[EntryExecutionCostComparison] = None
    passive_candidate: Optional[PassiveExecutionCandidate] = None

    def __post_init__(self) -> None:
        if self.route is EntryExecutionRoute.TAKER:
            if self.limit_price is not None or self.max_wait_seconds is not None:
                raise ValueError("taker plan carries no limit price or wait budget")
            return
        if self.limit_price is None or not math.isfinite(self.limit_price) or self.limit_price <= 0:
            raise ValueError("passive plan requires a finite positive limit price")
        if (
            self.max_wait_seconds is None
            or not math.isfinite(self.max_wait_seconds)
            or self.max_wait_seconds <= 0
        ):
            raise ValueError("passive plan requires a finite positive wait budget")


def _taker(
    *reasons: str,
    comparison: Optional[EntryExecutionCostComparison] = None,
    passive_candidate: Optional[PassiveExecutionCandidate] = None,
) -> EntryExecutionPlan:
    return EntryExecutionPlan(
        EntryExecutionRoute.TAKER, None, None, tuple(reasons), comparison, passive_candidate
    )


@dataclass(frozen=True)
class EntryExecutionCostInputs:
    """총비용 비교의 **측정된 입력** 묶음 — resolver 를 순수하게 유지하는 주입 형태 (S12).

    * ``rates`` — 06/04 가 읽는 그 값 계약(``RiskLimits.cost_rates``). 진입 다리 요율만
      경로별로 갈리고 청산 다리는 손대지 않는다.
    * ``maker_fee_leg_fraction`` — ``app.fees`` 가 한 번 해석한 maker 요율(이원화 금지).
    * ``taker_impact_quote`` — 04 feasibility 의 book-walk(touch→VWAP) 거리(quote).
      ``None`` = 임팩트 미측정(비교는 0 으로 두어 maker 에 불리하게 간다).
    * ``statistics`` — 원장에서 측정된 maker 항 3종. ``None`` = 미측정이고 그때 passive 는
      **선택되지 않는다**(데이터가 없으면 현행 taker 유지).
    """

    rates: RoundTripCostRates
    maker_fee_leg_fraction: float
    taker_impact_quote: Optional[float]
    statistics: Optional[PassiveFillStatistics]
    unmeasured_reason: Optional[str] = None


def resolve_entry_execution(
    *,
    preference: EntryExecutionPreference,
    side: Side,
    entry_band: PriceBand,
    bid_price: float,
    ask_price: float,
    now: datetime,
    intent_expires_at: datetime,
    min_spread_bps: float = DEFAULT_PASSIVE_MIN_SPREAD_BPS,
    max_wait_seconds: float = DEFAULT_PASSIVE_MAX_WAIT_SECONDS,
    region: Optional[EntryRegionVerdict] = None,
    cost_inputs: Optional[EntryExecutionCostInputs] = None,
) -> EntryExecutionPlan:
    """선언 + freshest quote + 잔여 TTL + **총비용 비교** → 집행 계획 (pure, 전략 ID 무관).

    S12 이전의 이 함수는 5분기 표였고 **비용을 한 번도 계산하지 않았다** — 조건만 맞으면
    passive 였다. 이제 판정은 두 단계다.

    **1단계 — 하드 거절(비교 이전, 무조건 taker).** 어느 것도 비용으로 뒤집을 수 없다:

    1. ``AGGRESSIVE_REQUIRED`` → TAKER. 무조건·최우선(무조건 maker-first 금지의 구조적 근거).
    2. quote 가 퇴화(비유한/비양수/crossed) → TAKER (fail-closed to 현행 거동).
    3. passive 예산이 비정상 → TAKER.
    4. 잔여 intent TTL ≤ passive 예산 → TAKER. **소멸 속도 축은 여기다** — 돌파형이 빨리
       죽는다는 사실은 전략 ID 가 아니라 그 무기가 선언한 짧은 TTL 로 들어온다.
    5. 스프레드(bps) < 최소 스프레드 게이트 → TAKER.
    6. post-only join 가격(같은 편 최우선 호가를 **유효 가격 영역**으로 클램프)이 반대편
       호가를 교차 → TAKER.

    **2단계 — 총비용 비교(``execution_costs.compare_entry_execution_cost``).**
    ``E[cost_maker] < E[cost_taker]`` 일 때만 passive 다. 측정 안 된 항이 있으면 비교는
    판정을 내지 않고(=maker 이득 0) taker 가 이긴다 — 데이터가 없으면 현행이 유지되고,
    원장이 쌓이면 **같은 코드가** maker 를 연다. ``PASSIVE_PREFERRED`` 만 동률(``<=``)에서
    maker 를 고른다(선언의 유일한 차이 — 분기표는 하나다).

    join 가격 = 같은 편 최우선 호가를 **유효 가격 영역**으로 클램프한 값 — LONG 은
    ``max(bid, region.low)``, SHORT 는 ``min(ask, region.high)``.

    S03 DOC-LOCK 봉합: 구 코드는 그 영역을 **밴드 그 자체**로 하드코딩했고("mid in band"
    가정), 그 가정은 closed-reclaim 확정 intent 에서 **거짓**이다 — 그런 intent 의 유효
    영역은 밴드를 확정 방향으로 넓힌 상위집합이라(``entry_region_verdict``), 밴드로 클램프하면
    ①이미 지나간 밴드 안쪽에 post-only 를 걸어 논지가 죽은 자리에서 체결되거나 ②그 가격이
    반대편 호가를 교차해 taker 로 굴러떨어졌다. 이제 호출자가 자기 트리거 선언으로 계산한
    ``region`` 을 넘기고(``None`` = 밴드 = mark-inside-band 트리거의 영역), 클램프는 그
    영역을 쓴다.
    """
    if preference is EntryExecutionPreference.AGGRESSIVE_REQUIRED:
        return _taker("aggressive_required")
    if (
        not math.isfinite(bid_price)
        or not math.isfinite(ask_price)
        or bid_price <= 0
        or ask_price <= bid_price
    ):
        return _taker("quote_unusable")
    if not math.isfinite(max_wait_seconds) or max_wait_seconds <= 0:
        return _taker("passive_wait_unconfigured")
    remaining_ttl = (intent_expires_at - now).total_seconds()
    if remaining_ttl <= max_wait_seconds:
        return _taker("ttl_shorter_than_passive_wait")
    mid = (bid_price + ask_price) / 2.0
    spread_bps = (ask_price - bid_price) / mid * _BPS_PER_UNIT
    if spread_bps < min_spread_bps:
        return _taker("spread_below_passive_floor")
    region_low = entry_band.low if region is None else region.low
    region_high = entry_band.high if region is None else region.high
    if side is Side.LONG:
        limit_price = max(bid_price, region_low)
        crossed = limit_price >= ask_price or limit_price > region_high
    else:
        limit_price = min(ask_price, region_high)
        crossed = limit_price <= bid_price or limit_price < region_low
    if crossed:
        return _taker("post_only_would_cross")
    candidate = PassiveExecutionCandidate(limit_price, float(max_wait_seconds))
    if cost_inputs is None:
        # 비교 입력이 주입되지 않았다 = 이 호출자는 비용을 재지 않는다. 발명값으로 비교를
        # 흉내내지 않고 현행(taker)을 유지한다.
        return _taker("cost_inputs_unavailable", passive_candidate=candidate)
    comparison = compare_entry_execution_cost(
        side=side,
        bid_price=bid_price,
        ask_price=ask_price,
        limit_price=limit_price,
        rates=cost_inputs.rates,
        maker_fee_leg_fraction=cost_inputs.maker_fee_leg_fraction,
        taker_impact_quote=cost_inputs.taker_impact_quote,
        statistics=cost_inputs.statistics,
    )
    passive_wins = (
        comparison.passive_is_not_worse
        if preference is EntryExecutionPreference.PASSIVE_PREFERRED
        else comparison.passive_is_cheaper
    )
    if not passive_wins:
        return _taker(
            "passive_terms_unmeasured"
            if comparison.expected_maker_cost_bps is None
            else "taker_cost_cheaper",
            *((cost_inputs.unmeasured_reason,) if cost_inputs.unmeasured_reason else ()),
            comparison=comparison,
            passive_candidate=candidate,
        )
    reason = (
        "passive_preferred_resolved"
        if preference is EntryExecutionPreference.PASSIVE_PREFERRED
        else "adaptive_resolved"
    )
    return EntryExecutionPlan(
        EntryExecutionRoute.PASSIVE_THEN_TAKER,
        limit_price,
        float(max_wait_seconds),
        (reason,),
        comparison,
        candidate,
    )


@dataclass(frozen=True)
class EntryRegionVerdict:
    """진입 허용 영역 판정 — ``acceptable`` + 로그용 영역 좌표·라벨."""

    acceptable: bool
    low: float
    high: float
    label: str


def entry_region_verdict(
    *,
    side: Side,
    entry_band: PriceBand,
    stop_price: float,
    risk_per_unit: float,
    region_span_mult: float,
    confirmed_beyond_band: bool,
    mid_price: float,
    crossing_price: Optional[float] = None,
) -> EntryRegionVerdict:
    """"시장이 아직 트리거가 선언한 자리에 있는가" 의 **단일 정의** (pure).

    영역의 모양은 트리거 자신의 선언(``TriggerEvidence.confirmed_beyond_band``)이 정한다:

    * mark-inside-band 트리거 → 허용 영역 = 밴드 그 자체.
    * closed-reclaim 트리거 → 밴드를 **확정 방향으로 넓힌 상위집합**(근단 = 밴드,
      원단 = 밴드 끝 또는 ``region_span_mult`` 천장 중 더 먼 쪽). 근단을 stop 에 두면
      되돌파가 반증된 구간이 통째로 열리고, 원단에 ``max`` 가 없으면 얇은 경계에서 천장이
      밴드 안으로 들어와 선언된 영역을 통째로 배제한다.

    ``crossing_price`` = 테이커가 **실제로 지불할** 가격(지연 보정 포함). 원단만 이 값으로
    재고, 근단은 mid 로 잰다(안에서 교차해 나오는 테이커는 정당하게 반스프레드를 낸다).
    ``None`` 이면 mid 로 대체되는데 이는 **더 관대한** 쪽이라, 이 판정을 "차단"이 아니라
    "관측"(예: 04 게이트의 심볼 점유 판단)으로 쓰는 호출자에게 fail-safe 인 기본값이다.

    호출자 4곳(entry tick 의 pre-claim 게이트 · fill-time band fence · 04 기회 게이트의 점유
    판정 · 06 의 maker resting 가격 검사)이 이 한 함수를 공유한다 — 사본이 갈라지면 한 지점이
    통과시킨 진입을 다른 지점이 terminal 로 버리는 이원화가 된다.

    ``region_span_mult`` (S03) — 원단 천장의 스팬 배수. 구 코드는 이 스팬을
    ``RiskLimits.max_fill_risk_drift`` 에서 **빌려** 썼기 때문에, 그 다이얼을 기준값으로
    강등하면 진입 허용영역이 조용히 바뀌었다. 이제 별도 이름의 기하 파라미터
    (``risk.economic_geometry.EntryGeometryPolicy.reclaim_region_span_mult``)가 소유한다.
    """
    crossing = mid_price if crossing_price is None else crossing_price
    if confirmed_beyond_band:
        span = region_span_mult * risk_per_unit
        if side is Side.LONG:
            low = entry_band.low
            high = max(entry_band.high, stop_price + span)
            acceptable = low <= mid_price and crossing <= high
        else:
            high = entry_band.high
            low = min(entry_band.low, stop_price - span)
            acceptable = mid_price <= high and crossing >= low
        return EntryRegionVerdict(
            acceptable, low, high, "post-reclaim band..drift-ceiling"
        )
    low, high = entry_band.low, entry_band.high
    return EntryRegionVerdict(low <= mid_price <= high, low, high, "entry band")


__all__ = [
    "DEFAULT_PASSIVE_MAX_WAIT_SECONDS",
    "DEFAULT_PASSIVE_MIN_SPREAD_BPS",
    "EntryExecutionCostInputs",
    "EntryExecutionPlan",
    "EntryExecutionRoute",
    "EntryRegionVerdict",
    "PassiveExecutionCandidate",
    "entry_region_verdict",
    "resolve_entry_execution",
]
